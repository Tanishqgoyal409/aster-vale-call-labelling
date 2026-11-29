"""Score predictions against the gold labels the way the assignment does: per-field accuracy, the 70-point label
score and whole-record exact match. Lists every wrong record.

    python score.py --pred predictions.jsonl [--split dev|holdout]
"""
import argparse
import json
import sys

if sys.version_info < (3, 10):  # before the aster_vale imports, which need 3.10 ("X | None")
    raise SystemExit(f"Python 3.10 or newer is needed (this is {sys.version.split()[0]}).")

from aster_vale.rules import is_valid_pair

WEIGHTS = {"disposition": 15, "sub_disposition": 20, "lead_quality": 15, "next_call_at": 20}


def load_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def correct(field: str, gold: dict, pred: dict) -> bool:
    if field == "sub_disposition":  # credit only with the right parent and a valid pair
        return (pred.get("disposition") == gold["disposition"] and pred.get(field) == gold[field]
                and is_valid_pair(pred["disposition"], pred[field]))
    return field in pred and pred[field] == gold[field]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred", required=True)
    ap.add_argument("--gold", default="data/labeled_50.jsonl")
    ap.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
    args = ap.parse_args()

    gold = {g["transcript_id"]: g for g in load_jsonl(args.gold)}
    if args.split != "all":
        with open("data/split.json", encoding="utf-8") as f:
            gold = {i: gold[i] for i in json.load(f)[args.split]}
    preds = load_jsonl(args.pred)
    ids = [p["transcript_id"] for p in preds]
    preds = {p["transcript_id"]: p for p in preds if ids.count(p["transcript_id"]) == 1}  # duplicates score 0

    n, hits, exact, wrong = len(gold), dict.fromkeys(WEIGHTS, 0), 0, []
    for i, g in sorted(gold.items()):
        p = preds.get(i, {})
        bad = [f for f in WEIGHTS if not correct(f, g, p)]
        for f in WEIGHTS:
            hits[f] += f not in bad
        exact += not bad
        if bad:
            wrong.append((i, bad, g, p))

    print(f"{args.pred}  split={args.split}  records={n}  missing={len(set(gold) - set(preds))}\n")
    for f, w in WEIGHTS.items():
        print(f"{f:<16} {hits[f]:>3}/{n}  {hits[f] / n:6.1%}  {w * hits[f] / n:5.1f}/{w}")
    print(f"{'label score':<16} {'':>14} {sum(w * hits[f] / n for f, w in WEIGHTS.items()):5.1f}/70")
    print(f"{'exact match':<16} {exact:>3}/{n}  {exact / n:6.1%}")

    for i, bad, g, p in wrong:
        print(f"\n{i}")
        for f in bad:
            print(f"  {f:<16} gold={g[f]!s:<28} pred={p.get(f, 'MISSING')!s}")


if __name__ == "__main__":
    main()
