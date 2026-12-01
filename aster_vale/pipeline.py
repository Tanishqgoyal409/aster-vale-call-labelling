"""One call record -> two model requests (each checkpointed) -> the four labels."""
import hashlib
import json
import sys
import threading
from datetime import timedelta

from . import checkpoint, llm
from .rules import UNABLE_TO_ASSESS, label_call
from .schema import OUTCOME_SCHEMA, TIMING_SCHEMA, is_blank
from .timeparse import parse_call_time

INPUT_KEYS = ["transcript_id", "call_started_at", "timezone", "transcript"]
PROMPTS = llm.PROJECT / "prompts"
CHECKPOINT_DIR = llm.PROJECT / ".cache" / "llm"
USER_TEMPLATE = (PROMPTS / "user.md").read_text(encoding="utf-8").strip()
CALLS = {  # request type -> (system prompt, answer format)
    "outcome": ((PROMPTS / "outcome_system.md").read_text(encoding="utf-8").strip(), OUTCOME_SCHEMA),
    "timing": ((PROMPTS / "timing_system.md").read_text(encoding="utf-8").strip(), TIMING_SCHEMA),
}
# Changes whenever a prompt, schema, model or setting changes, so a run can be matched to its version.
FINGERPRINT = hashlib.sha256(json.dumps([CALLS, USER_TEMPLATE, llm.MODEL, llm.SETTINGS,
                                         llm.REASONING_EFFORT]).encode()).hexdigest()[:12]
CALENDAR_DAYS = 35
# The assignment's labels for a call with no dialogue at all
NO_DIALOGUE = {"disposition": UNABLE_TO_ASSESS, "sub_disposition": "Incomplete Conversation",
               "lead_quality": "Not Assessable", "next_call_at": None}

STATS = {"requested": 0, "reused": 0}
KEY_LOCKS, LOCKS_GUARD = {}, threading.Lock()


def build_messages(rec: dict, call: str) -> list[dict]:
    """The 4 input fields, with transcript lines numbered so evidence can cite them, plus a 35-day calendar so the
    model can read 'Wednesday' or 'the 18th'. An unreadable call time leaves out the weekday and the calendar."""
    call_dt = read_call_time(rec["call_started_at"])
    day_names = {0: " (today)", 1: " (tomorrow)", 2: " (day after tomorrow)"}
    days = [call_dt.date() + timedelta(days=i) for i in range(CALENDAR_DAYS)] if call_dt else []
    lines = rec["transcript"].replace("\r\n", "\n").replace("\r", "\n").split("\n")
    user = USER_TEMPLATE.format(
        transcript_id=rec["transcript_id"],
        call_started_at=rec["call_started_at"],
        call_weekday=call_dt.strftime("%A") if call_dt else "weekday unknown",
        timezone=rec.get("timezone") or "Asia/Kolkata",
        calendar="\n".join(f"- {d.strftime('%A')} {d.isoformat()}{day_names.get(i, '')}" for i, d in enumerate(days))
        or "- unknown: the call time could not be read",
        transcript="\n".join(f"L{i}: {line}" for i, line in enumerate(lines, 1)),
    )
    return [{"role": "system", "content": CALLS[call][0]}, {"role": "user", "content": user}]


def checkpoint_path(rec: dict, call: str, messages: list[dict]):
    parts = [llm.GROQ_URL, llm.MODEL, llm.SETTINGS, llm.REASONING_EFFORT, call, CALLS[call][1], messages]
    return checkpoint.file_for(CHECKPOINT_DIR, rec["transcript_id"], call, parts)


def count(stat: str) -> None:
    with LOCKS_GUARD:
        STATS[stat] += 1


def extract(client, rec: dict, call: str, use_cache: bool = True) -> tuple[dict, int, int]:
    """The answer to one request ('outcome' or 'timing') as (answer, prompt_tokens, completion_tokens). A saved answer
    is reused; use_cache=False asks again but still saves the new answer. Failed and blank answers are never saved."""
    messages, schema = build_messages(rec, call), CALLS[call][1]
    path = checkpoint_path(rec, call, messages)
    with LOCKS_GUARD:  # one lock per request, so two threads needing the identical request send it once
        lock = KEY_LOCKS.setdefault(path.name, threading.Lock())
    with lock:
        cached = (lambda: checkpoint.load(path, schema)) if use_cache else (lambda: None)
        if (answer := cached()) is not None:
            count("reused")
            return answer, 0, 0
        answer, p_tok, c_tok, from_disk = llm.request(client, messages, call, schema, cached)
        if from_disk:
            count("reused")
        else:
            if not is_blank(answer):
                checkpoint.save(path, answer)
            count("requested")
        return answer, p_tok, c_tok


def input_record(row: dict) -> dict:
    """Only the four input fields, as text. A missing value becomes ''."""
    rec = {k: "" if row.get(k) is None else str(row[k]) for k in INPUT_KEYS}
    return {k: v if k == "transcript" else v.strip() for k, v in rec.items()}


def read_call_time(call_started_at: str):
    """The call time, or None if it cannot be read."""
    try:
        return parse_call_time(call_started_at)
    except (ValueError, TypeError):
        return None


def predict(row: dict, client, use_cache: bool = True) -> dict:
    """Labels for one row, plus the model answers, tokens, where each label came from (`source`) and what went wrong
    (`problems`). Never raises for a bad row or a failed request (only for a fatal error such as a wrong key).
    Nothing is guessed: a label that cannot be settled is left empty (None)."""
    rec = input_record(row)
    tid = rec["transcript_id"]
    out = {"transcript_id": tid, "tokens": [0, 0]}
    problems = []

    def finish(labels, source):
        out.update(labels=labels, source=source)
        if problems:
            out["problems"] = problems
            print(f"{tid}: " + " | ".join(problems), file=sys.stderr)
        return out

    call_dt = read_call_time(rec["call_started_at"])
    if call_dt is None:
        problems.append(f"call_started_at could not be read: {rec['call_started_at']!r}")
    transcript = row.get("transcript")
    if transcript is None or (isinstance(transcript, str) and not transcript.strip()):
        problems.append("the transcript is empty: no dialogue, so Unable to Assess")
        return finish(dict(NO_DIALOGUE), dict.fromkeys(NO_DIALOGUE, "rules"))
    if not isinstance(transcript, str):
        problems.append("the transcript is not text")
        out["failed"] = True
        return finish(dict.fromkeys(NO_DIALOGUE), dict.fromkeys(NO_DIALOGUE, "empty"))

    try:
        outcome, p1, c1 = extract(client, rec, "outcome", use_cache)
    except Exception as e:
        if llm.is_fatal(e):
            raise
        problems.append(f"outcome request failed: {type(e).__name__}: {str(e)[:200]}")
        out.update(failed=True, request_failed=not llm.is_too_large(e))
        return finish(dict.fromkeys(NO_DIALOGUE), dict.fromkeys(NO_DIALOGUE, "empty"))
    timing, p2, c2 = None, 0, 0
    try:
        timing, p2, c2 = extract(client, rec, "timing", use_cache)
    except Exception as e:
        if llm.is_fatal(e):
            raise
        problems.append(f"timing request failed: {type(e).__name__}: {str(e)[:200]}")
        out.update(timing_failed=True, request_failed=not llm.is_too_large(e))
    out.update(answer={"outcome": outcome, "timing": timing}, tokens=[p1 + p2, c1 + c2])
    labels, source, label_problems = label_call(outcome, timing, call_dt)
    problems.extend(label_problems)
    return finish(labels, source)
