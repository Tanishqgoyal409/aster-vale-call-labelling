"""One call record -> two model requests (each checkpointed) -> the four labels."""
import hashlib
import json
import sys
import threading
from datetime import timedelta

from . import checkpoint, llm
from .rules import FOLLOW_UP_REQUIRED, decide_labels
from .schema import OUTCOME_SCHEMA, TIMING_SCHEMA, is_blank
from .timeparse import days_later_at_11, format_ts, parse_call_time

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

STATS = {"requested": 0, "reused": 0}
KEY_LOCKS, LOCKS_GUARD = {}, threading.Lock()


def build_messages(rec: dict, call: str) -> list[dict]:
    """The 4 input fields, with transcript lines numbered so evidence can cite them, plus a 35-day calendar so the
    model can read 'Wednesday' or 'the 18th'."""
    call_dt = parse_call_time(rec["call_started_at"])
    day_names = {0: " (today)", 1: " (tomorrow)", 2: " (day after tomorrow)"}
    days = [call_dt.date() + timedelta(days=i) for i in range(CALENDAR_DAYS)]
    lines = rec["transcript"].replace("\r\n", "\n").replace("\r", "\n").split("\n")
    user = USER_TEMPLATE.format(
        transcript_id=rec["transcript_id"],
        call_started_at=rec["call_started_at"],
        call_weekday=call_dt.strftime("%A"),
        timezone=rec.get("timezone") or "Asia/Kolkata",
        calendar="\n".join(f"- {d.strftime('%A')} {d.isoformat()}{day_names.get(i, '')}" for i, d in enumerate(days)),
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


def predict(row: dict, client, use_cache: bool = True) -> dict:
    """Labels for one row, plus the model answers and tokens behind them. Never raises for a bad row or a failed
    request (only for a fatal error such as a wrong key): the row gets a safe default and is marked."""
    rec = input_record(row)
    out = {"transcript_id": rec["transcript_id"], "tokens": [0, 0]}
    call_dt = None
    requesting = False  # True while an API request could be what fails
    try:
        call_dt = parse_call_time(rec["call_started_at"])
        if not isinstance(row.get("transcript"), str) or not rec["transcript"].strip():
            raise ValueError("transcript is empty or not text")
        requesting = True
        outcome, p1, c1 = extract(client, rec, "outcome", use_cache)
        timing, p2, c2 = None, 0, 0
        try:
            timing, p2, c2 = extract(client, rec, "timing", use_cache)
        except Exception as e:
            if llm.is_fatal(e):
                raise
            # keep the labels; only next_call_at falls back to "nothing agreed"
            print(f"{rec['transcript_id']}: timing request failed ({type(e).__name__}: {str(e)[:200]})", file=sys.stderr)
            out["timing_fallback"] = True
            out["request_failed"] = not llm.is_too_large(e)
        requesting = False
        out.update(answer={"outcome": outcome, "timing": timing}, tokens=[p1 + p2, c1 + c2],
                   labels=decide_labels(outcome, timing, call_dt))
    except Exception as e:
        if llm.is_fatal(e):
            raise
        print(f"{rec['transcript_id']}: {type(e).__name__}: {str(e)[:300]} -> fallback", file=sys.stderr)
        out["labels"] = {  # the most common answer, so the ID can still score
            "disposition": FOLLOW_UP_REQUIRED, "sub_disposition": "Further Discussion", "lead_quality": "Medium",
            "next_call_at": format_ts(days_later_at_11(call_dt, 1)) if call_dt else None}
        out["fallback"] = True
        out["request_failed"] = requesting and not llm.is_too_large(e)
    return out
