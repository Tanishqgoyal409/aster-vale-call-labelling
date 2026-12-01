"""Predict disposition, sub_disposition, lead_quality and next_call_at for each call.

    python run.py --input data/inputs_50.jsonl --output predictions.jsonl

Writes the predictions as JSONL (--output) and as CSV (the same name ending .csv). Each model answer is saved in
.cache/llm/ as it arrives, so a stopped or failed run continues where it was when the same command is run again.
The Groq key comes from GROQ_API_KEY or a .env file (see .env.example).
"""
import argparse
import sys
from functools import partial
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from aster_vale import llm, pipeline
from aster_vale.records import read_rows, write_csv, write_jsonl


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="JSONL with transcript_id, call_started_at, timezone, transcript")
    ap.add_argument("--output", required=True, help="predictions JSONL to write")
    ap.add_argument("--csv", help="predictions CSV to write (default: --output with a .csv ending)")
    ap.add_argument("--gold", help="right answers (JSONL): adds gold_ columns to the CSV. Never sent to the model")
    ap.add_argument("--concurrency", type=int, default=4, help="rows processed in parallel (default 4)")
    ap.add_argument("--trace", action="store_true", help="also write the model answers to <output>.trace.jsonl")
    ap.add_argument("--no-cache", action="store_true", help="ask the model again, ignoring saved answers")
    args = ap.parse_args()
    if args.concurrency < 1:
        ap.error("--concurrency must be at least 1")
    if not args.csv:  # an output like "." has no file name: check_paths then reports it as a folder
        output = Path(args.output)
        args.csv = str(output.with_suffix(".csv")) if output.name else "predictions.csv"
    return args


def check_paths(args: argparse.Namespace) -> None:
    """Fail before any request is sent."""
    source = Path(args.input)
    if not source.is_file():
        raise SystemExit(f"input file not found: {args.input}")
    if args.gold and not Path(args.gold).is_file():
        raise SystemExit(f"gold file not found: {args.gold}")
    if Path(args.output).resolve() == Path(args.csv).resolve():
        raise SystemExit("--output is the JSONL file and must differ from the CSV file")
    for name, path in (("--output", Path(args.output)), ("--csv", Path(args.csv))):
        if path.resolve() == source.resolve():
            raise SystemExit(f"{name} must be a different file from --input")
        if args.gold and path.resolve() == Path(args.gold).resolve():
            raise SystemExit(f"{name} must be a different file from --gold")
        if path.is_dir():
            raise SystemExit(f"{name} is a folder, not a file: {path}")
        try:
            path.resolve().parent.mkdir(parents=True, exist_ok=True)
            open(path, "a", encoding="utf-8").close()
        except OSError as e:
            raise SystemExit(f"cannot write {path}: {e} (close it if it is open in another program)")


MAX_FAILED_IN_A_ROW = 5


class FailureStreak:
    """Counts rows in a row (in the order they finish) whose API request failed: a sign that the API is unavailable. A good row starts the count again; a row that never reached the API (bad input) leaves it as it is."""

    def __init__(self):
        self.count = 0

    def add(self, result: dict) -> bool:
        """True when the run should stop."""
        if result.get("request_failed"):
            self.count += 1
        elif "failed" not in result:
            self.count = 0
        return self.count >= MAX_FAILED_IN_A_ROW


def predict_all(rows: list[dict], client, concurrency: int, use_cache: bool) -> list[dict]:
    """All rows in parallel, results in input order, with a progress line as each one finishes."""
    results = [None] * len(rows)
    pool = ThreadPoolExecutor(max_workers=concurrency)
    streak = FailureStreak()
    try:
        futures = {pool.submit(pipeline.predict, row, client, use_cache): i for i, row in enumerate(rows)}
        for done, future in enumerate(as_completed(futures), 1):
            result = results[futures[future]] = future.result()
            status = "failed (labels left empty)" if "failed" in result else \
                "timing failed" if "timing_failed" in result else "ok"
            print(f"[{done}/{len(rows)}] {result['transcript_id']} {status}", file=sys.stderr)
            if streak.add(result):
                pool.shutdown(wait=False, cancel_futures=True)
                raise SystemExit(f"stopped: {streak.count} rows in a row failed, so the API looks unavailable. "
                                 "No predictions were written. Run the same command again later; "
                                 "answers already received are saved and reused.")
    except KeyboardInterrupt:  # cancel the queued rows instead of working through all of them
        pool.shutdown(wait=False, cancel_futures=True)
        raise SystemExit("stopped by Ctrl+C. Answers already received are saved in .cache/llm/; run the same "
                         "command again to continue where it stopped.")
    except Exception as e:
        pool.shutdown(wait=False, cancel_futures=True)
        if not llm.is_fatal(e):
            raise
        raise SystemExit(f"stopped: {type(e).__name__}: {str(e)[:200]}\nThis would fail every call (wrong key, no "
                         "credit or access, or unknown model), so no predictions were written. Fix it and run the same "
                         "command again; answers already received are saved and reused.")
    pool.shutdown()
    return results


def write_outputs(args: argparse.Namespace, results: list[dict]) -> None:
    """JSONL first; a failure writing the CSV or trace must not lose it."""
    predictions = [{"transcript_id": r["transcript_id"], **r["labels"]} for r in results]
    try:
        write_jsonl(args.output, predictions)
    except OSError as e:
        raise SystemExit(f"could not write {args.output}: {e}\nThe answers are saved; close the file and run the "
                         "same command again (nothing is requested twice).")
    gold = {g["transcript_id"]: g for g in read_rows(args.gold)} if args.gold else None  # read after predicting
    extras = [(args.csv, partial(write_csv, gold=gold), predictions)]
    if args.trace:
        extras.append((args.output + ".trace.jsonl", write_jsonl, results))
    for path, writer, data in extras:
        try:
            writer(path, data)
        except OSError as e:
            print(f"warning: could not write {path}: {e}", file=sys.stderr)


def summary(results: list[dict], seconds: float) -> str:
    p_tok, c_tok = (sum(r["tokens"][i] for r in results) for i in (0, 1))
    cost = p_tok / 1e6 * llm.PRICE_PER_M_TOKENS[0] + c_tok / 1e6 * llm.PRICE_PER_M_TOKENS[1]
    sources = [s for r in results for s in r.get("source", {}).values()]
    return (f"done in {seconds:.0f}s | rows: {len(results)} | "
            f"failed rows: {sum('failed' in r for r in results)} | "
            f"timing requests failed: {sum('timing_failed' in r for r in results)} | "
            f"labels from the model's own answer: {sources.count('model')}, left empty: {sources.count('empty')} | "
            f"LLM requests sent: {pipeline.STATS['requested']}, reused from disk: {pipeline.STATS['reused']} | "
            f"tokens in/out: {p_tok}/{c_tok} | est. cost ${cost:.3f}")


def main() -> None:
    args = parse_args()
    check_paths(args)
    rows = read_rows(args.input)
    if not rows:
        write_outputs(args, [])
        print("no usable rows in the input; wrote empty outputs", file=sys.stderr)
        return
    client = llm.make_client()
    print(f"model {llm.MODEL} on Groq | prompt fingerprint {pipeline.FINGERPRINT} | {len(rows)} rows", file=sys.stderr)
    started = time.monotonic()
    results = predict_all(rows, client, args.concurrency, not args.no_cache)
    write_outputs(args, results)
    print(summary(results, time.monotonic() - started), file=sys.stderr)
    if any("failed" in r or "timing_failed" in r for r in results):
        print("some requests failed; run the same command again to retry only those (saved answers are reused)",
              file=sys.stderr)
    if all("failed" in r for r in results):
        raise SystemExit(1)  # nothing was really labelled


if __name__ == "__main__":
    main()
