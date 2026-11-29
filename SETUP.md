# Setup

You need Python 3.10 or newer (tested on 3.12) and a [Groq API key](https://console.groq.com/keys). A full run is 100 requests.

## Install

Run these in the project folder:

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Put your key in `.env` (git-ignored), or set it as an environment variable:

```text
GROQ_API_KEY=gsk_your_key_here
```

## Run

```bash
python run.py --input data/inputs_50.jsonl --output predictions.jsonl
```

This writes `predictions.jsonl` and `predictions.csv`.

| Option | Effect |
|---|---|
| `--gold data/labeled_50.jsonl` | adds the right answers to the CSV |
| `--csv path` | names the CSV file |
| `--trace` | also saves every model answer |
| `--no-cache` | asks the model again instead of reusing saved answers |
| `--concurrency N` | calls processed in parallel (default 4) |

**Input:** one JSON object per line. Only these four fields are sent to the model:

```json
{"transcript_id": "CALL-1", "call_started_at": "2026-11-09T14:00:00+05:30", "timezone": "Asia/Kolkata", "transcript": "Agent: Hello.\nCustomer: Hi."}
```

## Score and test

```bash
python score.py --pred predictions.jsonl                   # all 50 calls
python score.py --pred predictions.jsonl --split holdout   # the 15 held-out calls
python -m pytest tests                                     # 132 tests, no key needed
```

## Rebuild the data (optional)

`data/` is already included. To rebuild it from the "50 Labeled Calls" CSV export:

```bash
python scripts/csv_to_jsonl.py --csv "path/to/50 Labeled Calls.csv"
```
