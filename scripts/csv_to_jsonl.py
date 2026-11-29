"""Convert the "50 Labeled Calls" CSV export to data/labeled_50.jsonl and data/inputs_50.jsonl, and freeze a
stratified 35 dev / 15 holdout split in data/split.json.

    python scripts/csv_to_jsonl.py --csv "50 Labeled Calls.csv"
"""
import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aster_vale.rules import LEAD_QUALITIES, is_valid_pair  # noqa: E402

INPUT_KEYS = ["transcript_id", "call_started_at", "timezone", "transcript"]
KEYS = INPUT_KEYS + ["disposition", "sub_disposition", "lead_quality", "next_call_at"]


def read_csv(path: Path) -> list[dict]:
    csv.field_size_limit(10_000_000)  # transcripts are long multiline cells
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if any((v or "").strip() for v in r.values())]
    records = []
    for row in rows:
        rec = {k: row[k] if k == "transcript" else row[k].strip() for k in KEYS}
        rec["next_call_at"] = None if rec["next_call_at"] == "null" else rec["next_call_at"]  # sheet null -> JSON null
        bad = not is_valid_pair(rec["disposition"], rec["sub_disposition"]) or rec["lead_quality"] not in LEAD_QUALITIES
        if bad or not rec["transcript_id"] or not rec["transcript"].strip():
            raise SystemExit(f"bad row: {rec['transcript_id']!r}")
        records.append(rec)
    if len({r["transcript_id"] for r in records}) != len(records):
        raise SystemExit("duplicate transcript_id")
    return records


def stratified_holdout(records: list[dict], size: int, seed: int) -> list[str]:
    """A proportional share of each (disposition, sub_disposition) group, rounded by largest remainder."""
    groups = defaultdict(list)
    for r in records:
        groups[(r["disposition"], r["sub_disposition"])].append(r["transcript_id"])
    keys = sorted(groups)
    exact = {k: len(groups[k]) * size / len(records) for k in keys}
    take = {k: int(exact[k]) for k in keys}
    leftover = size - sum(take.values())
    for k in sorted(keys, key=lambda k: (-(exact[k] - take[k]), -len(groups[k]), k))[:leftover]:
        take[k] += 1
    rng, holdout = random.Random(seed), []
    for k in keys:
        ids = sorted(groups[k])
        rng.shuffle(ids)
        holdout += ids[: take[k]]
    return sorted(holdout)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True, type=Path)
    ap.add_argument("--out-dir", default=Path("data"), type=Path)
    ap.add_argument("--holdout", default=15, type=int)
    ap.add_argument("--seed", default=7, type=int)
    args = ap.parse_args()

    records = read_csv(args.csv)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out_dir / "labeled_50.jsonl", records)
    write_jsonl(args.out_dir / "inputs_50.jsonl", [{k: r[k] for k in INPUT_KEYS} for r in records])
    holdout = stratified_holdout(records, args.holdout, args.seed)
    dev = sorted(r["transcript_id"] for r in records if r["transcript_id"] not in holdout)
    split = {"seed": args.seed, "holdout": holdout, "dev": dev}
    (args.out_dir / "split.json").write_text(json.dumps(split, indent=2) + "\n", encoding="utf-8")
    print(f"records: {len(records)}  dev: {len(dev)}  holdout: {len(holdout)}")


if __name__ == "__main__":
    main()
