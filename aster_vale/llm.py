"""Talking to the model on Groq: the client, the settings and one request with its retries."""
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import openai

from .schema import is_blank, schema_error

PROJECT = Path(__file__).resolve().parent.parent
GROQ_URL = "https://api.groq.com/openai/v1"
MODEL = "openai/gpt-oss-120b"
PRICE_PER_M_TOKENS = (0.15, 0.60)  # USD on Groq: input, output
SETTINGS = {"temperature": 0, "top_p": 1, "seed": 7, "max_completion_tokens": 6000}
REASONING_EFFORT = "medium"
TIMEOUT_S, MAX_RETRIES = 90, 4  # the SDK itself retries timeouts, connection errors, 429 and 5xx
ATTEMPTS = 5  # tries for replies the SDK does not retry (empty, bad JSON, wrong shape), 2-16 s apart
BLANK_TRIES = 3
# Rate limits: wait as long as Groq asks, up to MAX_WAIT_S.
RATE_LIMIT_WAITS, MAX_WAIT_S, RATE_LIMIT_DEFAULT_S = 10, 120, 20
# Jitter spreads retries out over time.
BACKOFF_JITTER = (0.5, 1.5)  # each 2-16 s backoff is multiplied by a random factor in this range
RATE_LIMIT_JITTER_S = 3  # up to this many random seconds on top of a rate-limit wait (never shorter than asked)


def make_client() -> openai.OpenAI:
    """A Groq client. The key comes from the GROQ_API_KEY environment variable, or else from a .env file in the
    project folder (copy .env.example to .env and paste the key there)."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    env_file = PROJECT / ".env"
    if not key and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "GROQ_API_KEY":
                key = value.strip().strip('"').strip("'")
    if not key:
        raise SystemExit("No Groq API key: set GROQ_API_KEY, or put GROQ_API_KEY=... in a .env file (see .env.example).")
    return openai.OpenAI(base_url=GROQ_URL, api_key=key, timeout=TIMEOUT_S, max_retries=MAX_RETRIES)


def is_fatal(err: BaseException) -> bool:
    """An error that would hit every call (wrong key, no credit, no access, unknown model): stop the run."""
    return isinstance(err, (openai.AuthenticationError, openai.PermissionDeniedError, openai.NotFoundError)) \
        or getattr(err, "status_code", None) == 402


def is_too_large(err: BaseException) -> bool:
    """An oversized request fails the same way every time, and says nothing about other calls."""
    text = str(err).lower()
    return getattr(err, "status_code", None) == 413 or "context length" in text or "context_length" in text \
        or "request too large" in text


def retry_wait(err: Exception) -> float | None:
    """Seconds to wait before retrying a rate-limited (429) request: Groq's retry-after header, or the 'try again in
    ...' in its message, else a default. None if the wait is too long to sit out."""
    def seconds(text: str) -> float | None:
        text = (text or "").strip().lower()
        if re.fullmatch(r"\d+(\.\d+)?", text):
            return float(text)
        parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text)
        return sum(float(n) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[u] for n, u in parts) if parts else None

    headers = getattr(getattr(err, "response", None), "headers", None) or {}
    wait = seconds(headers.get("retry-after", ""))
    if wait is None:
        m = re.search(r"try again in ([\dhms.]+)", str(err), re.I)
        wait = (seconds(m.group(1)) if m else None) or RATE_LIMIT_DEFAULT_S
    return wait + 1 if wait <= MAX_WAIT_S else None


def request(client: openai.OpenAI, messages: list[dict], call: str, schema: dict, cached):
    """Send one request with retries. Before every retry `cached()` is checked, so an answer saved meanwhile by another
    run is used instead of paying again. A rejected answer (bad JSON or wrong shape) is sent back on the next try with
    the reason, so the model can fix it. Returns (answer, prompt_tokens, completion_tokens, came_from_disk)."""
    p_tok = c_tok = 0
    attempt = rate_waits = blanks = 0
    correction = []  # the last rejected answer and why it was rejected
    while True:
        if (attempt or rate_waits) and (answer := cached()) is not None:
            return answer, p_tok, c_tok, True
        content = None
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=messages + correction,
                response_format={"type": "json_schema",
                                 "json_schema": {"name": call, "strict": True, "schema": schema}},
                **SETTINGS,
                reasoning_effort=REASONING_EFFORT,
                extra_body={"include_reasoning": False},  # the model's hidden thinking is not sent back
            )
            if resp.usage:
                p_tok, c_tok = p_tok + resp.usage.prompt_tokens, c_tok + resp.usage.completion_tokens
            if not resp.choices or not resp.choices[0].message.content:
                reason = resp.choices[0].finish_reason if resp.choices else getattr(resp, "error", None)
                raise RuntimeError(f"no answer from the model ({call} call): {reason}")
            content = resp.choices[0].message.content
            answer = json.loads(content)
            if error := schema_error(answer, schema):
                raise ValueError(error)
            if is_blank(answer):
                blanks += 1
                print(f"warning: blank answer ({call} call), try {blanks} of {BLANK_TRIES}", file=sys.stderr)
                if blanks < BLANK_TRIES:  # after the last try, use it rather than fail the whole call
                    continue
            return answer, p_tok, c_tok, False
        except openai.RateLimitError as e:
            wait = retry_wait(e)
            if wait is None or rate_waits >= RATE_LIMIT_WAITS:
                raise
            rate_waits += 1
            time.sleep(wait + random.uniform(0, RATE_LIMIT_JITTER_S))
        except Exception as e:
            if is_fatal(e) or is_too_large(e):
                raise
            attempt += 1
            if attempt >= ATTEMPTS:
                raise
            if content is not None and isinstance(e, ValueError):  # bad JSON or wrong shape: say what to fix
                correction = [{"role": "assistant", "content": content},
                              {"role": "user", "content": f"That answer was rejected: {str(e)[:300]}. Send the "
                                                          "complete answer again, as JSON that follows the schema."}]
            time.sleep(2 ** attempt * random.uniform(*BACKOFF_JITTER))
