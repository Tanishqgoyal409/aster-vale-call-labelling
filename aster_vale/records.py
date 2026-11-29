"""Reading the input rows and writing the predictions (JSONL and CSV)."""
import csv
import io
import json
import sys
import uuid
from pathlib import Path

OUTPUT_KEYS = ["transcript_id", "disposition", "sub_disposition", "lead_quality", "next_call_at"]


def decode_lines(data: bytes):
    """Text lines of the file. Handles a UTF-8 or UTF-16 byte order mark (PowerShell's '>' writes UTF-16)."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        yield from data.decode("utf-16", errors="replace").split("\n")
        return
    for n, raw in enumerate(data.removeprefix(b"\xef\xbb\xbf").split(b"\n"), 1):
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError:
            print(f"line {n}: not valid UTF-8, unreadable characters replaced", file=sys.stderr)
            yield raw.decode("utf-8", errors="replace")


def read_rows(path: str) -> list[dict]:
    """The JSONL rows. A line that is not a JSON object, a row without a transcript_id and a repeated transcript_id
    are skipped with a warning, so one bad line never stops the run."""
    rows = {}
    for n, line in enumerate(decode_lines(Path(path).read_bytes()), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError) as e:
            print(f"line {n}: not valid JSON ({e}), skipped", file=sys.stderr)
            continue
        if not isinstance(row, dict):
            print(f"line {n}: not a JSON object, skipped", file=sys.stderr)
            continue
        tid = "" if row.get("transcript_id") is None else str(row["transcript_id"]).strip()
        if not tid:
            print(f"line {n}: no transcript_id, skipped", file=sys.stderr)
        elif tid in rows:
            print(f"line {n}: duplicate transcript_id {tid}, skipped", file=sys.stderr)
        else:
            rows[tid] = row
    return list(rows.values())


def write_text(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    """Replace the file in one step, so a crash never leaves a half-written output."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(text.encode(encoding, errors="replace"))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_jsonl(path: str | Path, rows: list[dict]) -> None:
    write_text(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def write_csv(path: str | Path, rows: list[dict], gold: dict | None = None) -> None:
    """The five output columns. With `gold` (right answers by transcript_id), each label is followed by its gold_
    column; a call with no right answer leaves those cells empty. An empty next_call_at is written as 'null', as in the
    assignment's sheet."""
    columns = OUTPUT_KEYS[:1] + [c for k in OUTPUT_KEYS[1:] for c in ((k, f"gold_{k}") if gold is not None else (k,))]

    def cell(record: dict, key: str) -> str:
        if key not in record:
            return ""
        return "null" if record[key] is None else record[key]

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        answers = (gold or {}).get(row["transcript_id"], {})
        writer.writerow({c: cell(answers, c[5:]) if c.startswith("gold_") else cell(row, c) for c in columns})
    write_text(path, buffer.getvalue(), encoding="utf-8-sig")  # the byte order mark lets Excel read UTF-8
