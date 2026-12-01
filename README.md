# Aster Vale call labelling

This project reads a phone call between a pain clinic's agent and a customer, and fills in four labels:

- **disposition**: where the customer stands at the end of the call (booked, needs a follow-up, not interested, ...)
- **sub_disposition**: the reason behind it (for example "Travel Constraint" or "Cost Concern")
- **lead_quality**: how ready the customer is to book (High, Medium, Low, ...)
- **next_call_at**: when to call the customer again, as a timestamp (or `null`)

**To install and run it, follow [SETUP.md](SETUP.md).** In short:

```bash
pip install -r requirements.txt
cp .env.example .env            # then paste your Groq key into .env
python run.py --input data/inputs_50.jsonl --output predictions.jsonl
python score.py --pred predictions.jsonl
```

The run writes `predictions.jsonl` and the same rows as `predictions.csv`. Add `--gold data/labeled_50.jsonl` to put the
right answers beside each prediction in the CSV.

## Score on the 50 example calls

| Label | Correct | Points |
|---|---|---|
| disposition | 50 / 50 | 15.0 / 15 |
| sub_disposition | 45 / 50 | 18.0 / 20 |
| lead_quality | 50 / 50 | 15.0 / 15 |
| next_call_at | 49 / 50 | 19.6 / 20 |
| **Score** | | **67.6 / 70** |
| All four right | 44 / 50 calls | |

| Part | disposition | sub_disposition | lead_quality | next_call_at | Score | All four right |
|---|---|---|---|---|---|---|
| Development (35) | 35/35 | 33/35 | 35/35 | 34/35 | 68.3 / 70 | 32/35 |
| Held out (15) | 15/15 | 12/15 | 15/15 | 15/15 | 66.0 / 70 | 12/15 |

**How this score was measured. Read this before relying on it.**

- `predictions.jsonl` was built from saved model answers, with a new request.
- Those answers came from `openai/gpt-oss-120b` Groq, with a limit of 4,000 output tokens.

- **These 50 calls were used to improve the prompts.** The system prompt also quotes some transcript lines as examples
  (AVT-020 and AVT-034, and a few short phrases from other calls). AVT-034 is a held-out call, so the 15 held-out calls
  are not unseen. Expect a lower score on new calls.

**Why out of 70:** the assignment is marked out of 100, and 70 of those points come from the labels (disposition 15,
sub_disposition 20, lead_quality 15, next_call_at 20).

## What still goes wrong

Six of the 50 calls have one error each. Each is explained below so it can be followed without the transcript. Quotes are
the English wording in the transcripts; the reasons are our reading, as the model's own reasoning is not visible.

### AVT-013: wrong next call time

**Call:** Thursday 15 October 2026, 08:17. A son is asking about his mother's knee pain.

- **What happened:** he asked about Saturday timings. The agent said the doctor's schedule is only fixed "tomorrow", and
  that if he committed to a time now and it changed, "I will have to call you". No time was booked. He ended with "send
  me the location and I'll see", then asked for the doctors' details.
- **Right:** call on Sunday 18 October at 11:00 (3 days later, as he put it off). **We said:** Friday 16 October.
- **Why we missed:** "tomorrow" and "call you" appear together, so it was taken as an agreed callback. It was only about
  what would happen if a booked slot had to change.

### AVT-015: a question read as a doubt

**Call:** Thursday 15 October 2026, 19:12. A son is asking about his mother's leg and back pain.

- **What happened:** he said money spent on earlier medicines had not reduced the pain, asked about fees and insurance,
  asked whether relief would last "for a lifetime", then whether the treatment is herbal. The agent answered, and the
  line dropped while the agent was asking when he would visit.
- **Right:** Further Discussion (nothing is blocking yet). **We said:** Treatment Concern.
- **Why we missed:** "it hasn't reduced" and "for a lifetime?" sound like doubt, but he was asking, got answers and moved on.

### AVT-032: a price question read as a money worry

**Call:** Thursday 15 October 2026, 10:09. A 45-year-old is asking about their own knee pain.

- **What happened:** after many questions about the procedure, they said they "have to see how expensive it is" and
  wanted to know the process and package. Their last answer about visiting was "I'll see, I need some time".
- **Right:** Vague Deferral (put off with no clear reason). **We said:** Cost Concern.
- **Why we missed:** the word "expensive" was taken as a worry. They never said they could not afford it.

### AVT-034: distance first, family talk later

**Call:** Monday 12 October 2026, 16:47. A husband is asking about his wife's knee pain.

- **What happened:** no clinic is in his area, and he said the other branches "will be far". Later he asked for the
  details on WhatsApp and said "then I will talk at home".
- **Right:** Family Discussion. **We said:** Travel Constraint.
- **Why we missed:** both are reasons, and the later one should count here. We kept the earlier distance remark.

### AVT-047: health history against doubt about being accepted

**Call:** Thursday 15 October 2026, 14:11. A patient with a compressed nerve in the lower back is asking for treatment.

- **What happened:** they said they live far away. Then they said they had an angioplasty last year, and that another
  centre checked their reports and "won't be able to take my case". The call ended with them agreeing to send reports so
  the doctor can say whether they can be treated.
- **Right:** Treatment Concern (can the clinic take the case?). **We said:** Current Treatment (another health problem).
- **Why we missed:** our instructions contradict each other. One says a history the clinic may not accept counts as a
  health matter; another says doubt about whether the clinic can take the case is Treatment Concern.

### AVT-049: office approval against family talk

**Call:** Friday 16 October 2026, 12:49. A 72-year-old retired officer is asking about back pain. The transcript often
swaps the "Agent" and "Customer" labels.

- **What happened:** they said they will not pay from their own pocket and asked how the medical claim works. At the end:
  "I will just speak to my office first and I will discuss it at home as well." A call was agreed for the 21st.
- **Right:** Cost Concern (the office has to sort out the claim). **We said:** Family Discussion.
- **Why we missed:** office and home are in the same sentence. One instruction says employer or insurer approval wins,
  another says a later family talk is the reason, and we followed the second.

## The idea

A language model is good at reading a conversation, but bad at date maths and at following strict rule orders. So the
work is split in two:

1. **The model reads the call** and checks each possible outcome and reason separately, quoting the line behind it.
2. **Python turns those answers into the four labels**: which outcome wins, which combinations are allowed, and the exact
   callback date and time.

```mermaid
flowchart LR
    A["Call record<br/>transcript_id, call_started_at,<br/>timezone, transcript"] --> B["Prompt builder<br/>numbers the transcript lines,<br/>adds a 35-day calendar"]
    B --> C["Request 1: outcome<br/>disposition checks, reason checks,<br/>readiness checks"]
    B --> D["Request 2: timing<br/>callback talk, next step,<br/>booked slot"]
    C --> E["Python rules<br/>rules.py + timeparse.py"]
    D --> E
    E --> F["Prediction<br/>disposition, sub_disposition,<br/>lead_quality, next_call_at"]
```

## What the model is asked

**Request 1: outcome** (`prompts/outcome_system.md`, `OUTCOME_SCHEMA`)

| Part | What it holds |
|---|---|
| `evidence`, `final_state_summary` | the key lines of the whole call, with each customer reason marked `REASON:`, then where the customer ends up |
| `disposition_checks` | invalid lead, final refusal (and whether it is waiting on the agent), do-not-contact, confirmed slot, meaningful dialogue |
| `sub_checks` | nine Follow-up reasons, each judged on its own with a note: family, cost, travel, current treatment, treatment concern, callback, material requested, vague deferral, further discussion |
| `quality_checks` | disputes that it is pain, rejects the treatment, only enquiring, delay over a month |
| `direct_...` | the model's own three labels |

**Request 2: timing** (`prompts/timing_system.md`, `TIMING_SCHEMA`)

| Part | What it holds |
|---|---|
| `callback_check` | the last talk about calling again: agreed or not, tied to an event or not, the exact timing words, day and time |
| `deferral_check` | what the customer says they will do next, and whether it names one day |
| `booking_check` | the day of a confirmed consultation slot |

Days and times come back as the words that were said ("tomorrow", "next week", "4 pm"), never as a calculated date.

## How Python decides the labels

All of this is in `aster_vale/rules.py`.

**disposition**, in this order: Invalid Lead (needs a quoted line, or the model's own label agreeing), Not Interested (a
final refusal that is not waiting on the agent, with no pain dispute), Appointment Scheduled, Follow-up Required,
Unable to Assess.

**sub_disposition**

- It always belongs to the disposition, and comes from the checks behind that disposition, even if the model's own
  label disagrees.
- For Follow-up Required, a blocker (family, cost, travel, current treatment, treatment concern) beats a callback, which
  beats a request for material, then a vague deferral, then further discussion.
- If several blockers are flagged, the model's own choice is used when it is one of them; otherwise the first in that
  order.

**lead_quality**

| Situation | Lead quality |
|---|---|
| Invalid Lead | Not Qualified |
| Unable to Assess | Not Assessable |
| Not Interested | Low |
| Booked, slot within 6 days (or day unclear) | High |
| Booked, slot 7 or more days away | Medium |
| Follow-up, says it is not pain | Not Assessable |
| Follow-up, rejects the treatment / only enquiring with no money worry / delay over a month | Low |
| Any other Follow-up | Medium |

**next_call_at**

| Situation | Next call |
|---|---|
| Invalid Lead, Not Interested, Unable to Assess | `null` |
| An agreed callback with a day or time, not waiting on an event | that day and time (11:00 if no time was said) |
| Booked consultation, no callback | `null` |
| The customer put it off, or the callback waits on an event | 3 days later at 11:00 |
| Otherwise | the next day at 11:00 |

## Input and output

- **Input:** a JSONL file, one call per line, with `transcript_id`, `call_started_at`, `timezone`, `transcript`. Only
  these four fields are sent to the model.
- **Output:** one line per call with exactly five keys: `transcript_id`, `disposition`, `sub_disposition`,
  `lead_quality`, `next_call_at`. `next_call_at` is JSON `null` or a time like `2026-10-20T11:00:00+05:30`.
- **Timezone:** all times are read and written in Asia/Kolkata (+05:30). The clinic is in India, every input is
  Asia/Kolkata, and the output contract requires +05:30. The `timezone` field is shown to the model but not used in the
  time calculations.
- **CSV copy:** the same rows and columns are written next to the JSONL file with a `.csv` ending (`--csv` to name it).
  An empty `next_call_at` appears as `null`. It opens directly in Excel.
- **Right answers in the CSV:** with `--gold`, each label is followed by `gold_disposition`, `gold_sub_disposition`,
  `gold_lead_quality` or `gold_next_call_at`. The file is read only after predicting, is never sent to the model, and
  does not change the JSONL.

## Checkpoint recovery

Every model answer is saved in `.cache/llm/` as soon as it arrives, one file per request, named like
`AVT-001-outcome-<hash>.json`. The disk is checked before every request and every retry.

- **A run that stops for any reason** (network, rate limit, wrong key, Ctrl+C, power cut) continues where it was: run
  the same command again and only the missing answers are requested.
- A call whose timing request failed keeps its saved outcome answer; only the timing request is repeated.
- Failed and blank answers are never saved, so they are asked again.
- The hash covers the provider, model, settings, answer format and messages, so a changed prompt, setting or transcript
  is a new request.
- Files are written in one step. A damaged or incomplete file is ignored and replaced.
- `--no-cache` ignores saved answers and asks again; the new answers are still saved.
- `.cache/` is git-ignored. Deleting it means every answer is requested again.

## Edge cases handled

| Case | What happens |
|---|---|
| A line that is not a JSON object, no `transcript_id`, or a repeated ID | skipped with a warning |
| UTF-16 input (PowerShell's `>`), a byte order mark, or bad characters | read; bad characters are replaced with a warning |
| Empty transcript | no request; Unable to Assess / Incomplete Conversation / Not Assessable, the rule for no dialogue |
| Non-text transcript | no request; all four labels left empty (`null`) and the call is marked as failed |
| Unreadable `call_started_at` | the call is still labelled; `next_call_at` is left empty, and a booking's High/Medium comes from the model's own label |
| Wrong key, no credit, no access or unknown model | the run stops at once; no predictions are written |
| Rate limits, timeouts, server errors, empty, cut-off or badly shaped replies | retried; a badly shaped reply is sent back to the model with the reason it was rejected |
| One call that still fails | its labels are left empty (`null`), never guessed; the others continue, and running the command again retries it |
| A label the rules cannot settle (e.g. a booking with no mode or no readable day) | the model's own label for that field if it is a valid one, otherwise empty; the trace records each label's `source` and the `problems` |
| 5 calls in a row fail on the API (such as an outage) | the run stops; no predictions are written, so earlier outputs stay; saved answers are reused next time |
| Every call failing | outputs are written and the command exits with code 1 |
| An impossible number from the model (such as "in 999999999999 days") | ignored as a time, without crashing |
| Output equal to the input, a folder, or a file that cannot be written | refused before any request |
| A crash while writing the outputs | the previous file stays whole |

## Model and settings

| Setting | Value |
|---|---|
| Model | `openai/gpt-oss-120b` on Groq (`https://api.groq.com/openai/v1`) |
| Temperature / top_p / seed | 0 / 1 / 7 |
| Max output tokens | 6000 |
| Reasoning effort | medium (the hidden thinking is not returned) |
| Answer format | strict JSON schema, read with `json.loads`, then checked against the schema |
| Timeout | 90 seconds per request |
| Retries | waits carry random jitter so parallel workers do not retry together (backoff 2-16 s, each times 0.5-1.5; rate limits get 0-3 s on top); rate limits are waited out (up to 2 minutes per wait); a broken or empty answer is tried up to 5 times; a blank answer up to 3 times |
| If a call still fails | if only the timing request fails, the labels are kept and the next call is set as "nothing agreed". If the outcome request fails, the call gets **Follow-up Required / Further Discussion / Medium / the next day at 11:00**. Both are counted in the run summary |
| Bad input | a line that is not valid JSON, a row without a `transcript_id`, or a repeated ID is skipped with a warning |
| API key | `GROQ_API_KEY` from the environment, or from a `.env` file |
| Parallel requests | 4 |
| Packages | `openai==3.59.0`, `pytest==9.2.0` (tests only) |
| Tested on | Windows 11, Python 3.12.10 |

## Runtime, tokens and cost

- A run is 100 requests for 50 calls (2 per call).
- Measured on the outcome request (30 requests during development): about 9,800 input and 3,800 output tokens each. At
  Groq's prices ($0.15 / $0.60 per million) that is about $0.19 for 50 calls, **before** the timing requests.
- Tokens for the timing request and the runtime of a full run have not been measured for this version.

## Changes made along the way

What helped:

- Requiring the model to mark every reason across the whole call, not only at the end.
- Saying what does **not** count for each reason, which fixed most Travel Constraint and Family Discussion mix-ups.
- Small Python guards: an invalid lead needs a quoted line; a "no" that waits on the agent is not a refusal.

What did not: adding very narrow rules or extra example phrases often changed answers on unrelated calls.

## Next steps

Give sub_disposition its own request, since most of the remaining errors are there:

1. **Outcome:** collects the evidence and decides the disposition.
2. **Sub-disposition (new, Follow-up calls only):** gets the transcript, the evidence and the flagged reasons, and picks
   the main one.
3. **Timing:** when to call back (already separate).

Shorter, focused instructions should confuse the model less. It costs more requests and tokens, and it has not been
tested yet.

## Files

| File | What it is |
|---|---|
| `SETUP.md` | step-by-step setup and run guide |
| `run.py` | the command line: checks the paths, runs all rows, writes JSONL and CSV |
| `score.py` | scores predictions against the right answers |
| `aster_vale/pipeline.py` | one call: build the messages, two requests, four labels |
| `aster_vale/llm.py` | the Groq client, settings and retries |
| `aster_vale/checkpoint.py` | saves and reloads each answer |
| `aster_vale/records.py` | reads the input, writes JSONL and CSV |
| `aster_vale/rules.py` | the Python rules that turn the answers into the four labels |
| `aster_vale/timeparse.py` | the date maths for `next_call_at` |
| `aster_vale/schema.py` | the exact answer format of both requests, and the checks on an answer |
| `prompts/outcome_system.md`, `prompts/timing_system.md` | instructions for the two requests |
| `prompts/user.md` | how each call is passed in (the 4 fields + a 35-day calendar) |
| `predictions.jsonl`, `predictions.csv` | the predictions for the 50 example calls |
| `tests/` | 132 tests, no API calls |
| `scripts/csv_to_jsonl.py` | turns the CSV export into the JSONL files in `data/` |
| `data/` | the 50 example calls, their right answers, and the 35 / 15 split |
