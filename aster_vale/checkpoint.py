"""Checkpoints: every model answer is saved to disk the moment it arrives, one file per request, so a run that stops
for any reason continues from where it was. The file name holds the call ID, the request type and a hash of everything
that shapes the answer, so a changed prompt, setting or transcript is asked again."""
import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path

from .schema import is_blank, schema_error


def file_for(folder: Path, transcript_id: str, call: str, request_parts: list) -> Path:
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", transcript_id)[:60]  # an ID is never allowed to choose the folder
    digest = hashlib.sha256(json.dumps(request_parts, sort_keys=True).encode()).hexdigest()[:24]
    return folder / f"{name}-{call}-{digest}.json"


def load(path: Path, schema: dict) -> dict | None:
    """The saved answer, or None if there is none or it is unusable (unreadable, not JSON, wrong shape, or blank)."""
    try:
        answer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if schema_error(answer, schema) or is_blank(answer):
        return None
    return answer


def save(path: Path, answer: dict) -> None:
    """Save in one step (temporary file, flush, rename), so a crash never leaves half a file. A failed save only
    prints a warning: the answer is still used."""
    tmp = path.with_name(f"{uuid.uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(answer, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except OSError as e:
        print(f"warning: could not save the answer to {path.name}: {e}", file=sys.stderr)
        tmp.unlink(missing_ok=True)
