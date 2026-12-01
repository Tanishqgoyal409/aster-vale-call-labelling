"""run.py end to end without API calls: input, outputs, failures and checkpoint recovery."""
import csv
import json

import httpx2
import openai
import pytest

import run
from aster_vale import llm, pipeline
from aster_vale.records import OUTPUT_KEYS, read_rows
from helpers import FakeClient, answer, reply

ROW = {"transcript_id": "T1", "call_started_at": "2026-11-09T14:00:00+05:30", "timezone": "Asia/Kolkata",
       "transcript": "Agent: Hello.\nCustomer: I'll see.", "disposition": "gold label that must not be sent"}
REQUEST = httpx2.Request("POST", llm.GROQ_URL)


def bad_key():
    return openai.AuthenticationError("Invalid API key", response=httpx2.Response(401, request=REQUEST), body=None)


def good(n=1):
    return [reply(answer(call)) for _ in range(n) for call in ("outcome", "timing")]


def write_input(tmp_path, rows):
    path = tmp_path / "in.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def run_main(monkeypatch, tmp_path, client, rows=(ROW,), *extra):
    """Run the command line with a fake model, one row at a time."""
    monkeypatch.setattr(llm, "make_client", lambda: client)
    source, out = write_input(tmp_path, rows), tmp_path / "pred.jsonl"
    monkeypatch.setattr("sys.argv", ["run.py", "--input", str(source), "--output", str(out), "--concurrency", "1",
                                     *extra])
    run.main()
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_writes_jsonl_and_csv_with_exactly_the_five_columns(monkeypatch, tmp_path):
    preds = run_main(monkeypatch, tmp_path, FakeClient(*good()))
    assert list(preds[0]) == OUTPUT_KEYS and preds[0]["sub_disposition"] == "Vague Deferral"
    assert read_csv(tmp_path / "pred.csv") == [preds[0]]


def test_an_unreadable_call_time_still_labels_the_call_but_leaves_next_call_at_empty(monkeypatch, tmp_path):
    preds = run_main(monkeypatch, tmp_path, FakeClient(*good()), [{**ROW, "call_started_at": "not a time"}])
    assert preds[0]["sub_disposition"] == "Vague Deferral" and preds[0]["next_call_at"] is None
    assert read_csv(tmp_path / "pred.csv")[0]["next_call_at"] == "null"


def test_only_the_four_input_fields_reach_the_model():
    assert set(pipeline.input_record(ROW)) == set(pipeline.INPUT_KEYS)
    user = pipeline.build_messages(pipeline.input_record(ROW), "outcome")[1]["content"]
    assert "gold label" not in user


def test_line_endings_reach_the_model_as_numbered_lines():
    user = pipeline.build_messages({**ROW, "transcript": "Agent: Hi.\r\nCustomer: Bye.\rAgent: Ok."}, "outcome")
    assert "L1: Agent: Hi.\nL2: Customer: Bye.\nL3: Agent: Ok." in user[1]["content"]


def test_a_stopped_run_continues_from_the_saved_answers(monkeypatch, tmp_path):
    rows = [ROW, {**ROW, "transcript_id": "T2"}]
    stops_on_second_row = FakeClient(*good(), bad_key())
    with pytest.raises(SystemExit, match="stopped: AuthenticationError"):
        run_main(monkeypatch, tmp_path, stops_on_second_row, rows)
    assert len(list(pipeline.CHECKPOINT_DIR.glob("T1-*.json"))) == 2  # the first row's answers are on disk
    again = FakeClient(*good())  # answers for the second row only
    preds = run_main(monkeypatch, tmp_path, again, rows)
    assert [p["transcript_id"] for p in preds] == ["T1", "T2"] and again.calls == 2


def test_a_failed_timing_request_keeps_the_labels_and_is_retried_next_time(monkeypatch, tmp_path, capsys):
    broken = FakeClient(reply(answer("outcome")), *[reply(None)] * llm.ATTEMPTS)
    preds = run_main(monkeypatch, tmp_path, broken)
    assert preds[0]["sub_disposition"] == "Vague Deferral" and preds[0]["next_call_at"] is None  # not guessed
    assert "timing requests failed: 1" in capsys.readouterr().err
    again = FakeClient(reply(answer("timing")))
    run_main(monkeypatch, tmp_path, again)
    assert again.calls == 1  # the outcome answer was not asked again


def test_five_failed_rows_in_a_row_stop_the_run_and_keep_the_old_output(monkeypatch, tmp_path):
    rows = [{**ROW, "transcript_id": f"T{i}"} for i in range(20)]
    client = FakeClient(*[reply(None)] * (llm.ATTEMPTS * 20))
    (tmp_path / "pred.jsonl").write_text("an earlier good result\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="5 rows in a row failed"):
        run_main(monkeypatch, tmp_path, client, rows)
    assert (tmp_path / "pred.jsonl").read_text(encoding="utf-8") == "an earlier good result\n"
    assert client.calls < llm.ATTEMPTS * 20  # the remaining rows were not all tried


def test_only_api_failures_in_a_row_count_towards_stopping():
    failed, good_row = {"failed": True, "request_failed": True}, {}
    bad_input = {"failed": True, "request_failed": False}
    streak = run.FailureStreak()
    assert not any(streak.add(r) for r in [failed] * 4 + [good_row] + [failed] * 4 + [bad_input] * 9)
    assert streak.add({"timing_failed": True, "request_failed": True})  # the fifth


def test_which_failures_are_marked_as_api_failures():
    down = pipeline.predict(ROW, FakeClient(*[reply(None)] * llm.ATTEMPTS))
    assert down["request_failed"]
    assert not pipeline.predict({**ROW, "transcript": ""}, FakeClient()).get("request_failed")
    too_large = openai.APIStatusError("Request too large", response=httpx2.Response(413, request=REQUEST), body=None)
    assert not pipeline.predict({**ROW, "transcript_id": "T9"}, FakeClient(too_large))["request_failed"]


def test_one_failing_row_does_not_stop_the_others_and_is_left_empty(monkeypatch, tmp_path):
    client = FakeClient(*[reply(None)] * llm.ATTEMPTS, *good())
    preds = run_main(monkeypatch, tmp_path, client, [ROW, {**ROW, "transcript_id": "T2"}])
    assert [p["sub_disposition"] for p in preds] == [None, "Vague Deferral"]  # nothing guessed for the failed row
    assert all(preds[0][k] is None for k in OUTPUT_KEYS[1:])


@pytest.mark.parametrize("empty", [{"transcript": "  "}, {"transcript": None}])
def test_an_empty_transcript_is_unable_to_assess_without_a_request(empty):
    client = FakeClient()
    out = pipeline.predict({**ROW, **empty}, client)
    assert out["labels"] == pipeline.NO_DIALOGUE and "failed" not in out and client.calls == 0


def test_a_transcript_that_is_not_text_is_left_empty_without_a_request():
    client = FakeClient()
    out = pipeline.predict({**ROW, "transcript": ["a"]}, client)
    assert out["failed"] and set(out["labels"].values()) == {None} and client.calls == 0


def test_bad_input_lines_are_skipped_not_fatal(tmp_path, capsys):
    path = tmp_path / "in.jsonl"
    path.write_bytes(b"\n".join([b"\xef\xbb\xbf" + json.dumps(ROW).encode(), b"not json", b"[1, 2]",
                                 json.dumps(ROW).encode(), json.dumps({**ROW, "transcript_id": ""}).encode(),
                                 json.dumps({**ROW, "transcript_id": 0}).encode(), b'{"transcript_id": "\xff"}']))
    assert [str(r["transcript_id"]) for r in read_rows(str(path))] == ["T1", "0", "\ufffd"]
    err = capsys.readouterr().err
    for warning in ("not valid JSON", "not a JSON object", "duplicate", "no transcript_id", "not valid UTF-8"):
        assert warning in err


def test_a_utf16_input_file_is_read(tmp_path):
    path = tmp_path / "in.jsonl"
    path.write_text(json.dumps(ROW) + "\r\n", encoding="utf-16")
    assert [r["transcript_id"] for r in read_rows(str(path))] == ["T1"]


def test_an_empty_input_writes_empty_outputs(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, FakeClient(), []) == []
    assert read_csv(tmp_path / "pred.csv") == []


@pytest.mark.parametrize("output, extra", [("in.jsonl", []), (".", []), ("pred.csv", []),
                                           ("pred.jsonl", ["--csv", "in.jsonl"])])
def test_bad_paths_are_refused_before_any_request(monkeypatch, tmp_path, output, extra):
    monkeypatch.chdir(tmp_path)
    source = write_input(tmp_path, [ROW])
    monkeypatch.setattr(llm, "make_client", lambda: pytest.fail("no client may be made"))
    monkeypatch.setattr("sys.argv", ["run.py", "--input", "in.jsonl", "--output", output, *extra])
    with pytest.raises(SystemExit):
        run.main()
    assert source.read_text(encoding="utf-8").startswith("{")


def test_ctrl_c_stops_and_says_how_to_continue(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match=r"stopped by Ctrl\+C"):
        run_main(monkeypatch, tmp_path, FakeClient(KeyboardInterrupt()))


def test_the_client_is_groq_and_needs_a_key(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "PROJECT", tmp_path)
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    client = llm.make_client()
    assert str(client.base_url).startswith(llm.GROQ_URL) and client.api_key == "test-key"
    monkeypatch.delenv("GROQ_API_KEY")
    (tmp_path / ".env").write_text('GROQ_API_KEY="from-dot-env"\n', encoding="utf-8")
    assert llm.make_client().api_key == "from-dot-env"
    (tmp_path / ".env").unlink()
    with pytest.raises(SystemExit, match="No Groq API key"):
        llm.make_client()


def test_gold_answers_are_added_to_the_csv_only(monkeypatch, tmp_path):
    right = {"transcript_id": "T1", "disposition": "Follow-up Required", "sub_disposition": "Cost Concern",
             "lead_quality": "Medium", "next_call_at": None}
    gold = tmp_path / "gold.jsonl"
    gold.write_text(json.dumps(right) + "\n", encoding="utf-8")
    client = FakeClient(*good(2))
    sent = []
    original = client.chat.completions.create
    client.chat.completions.create = lambda **kw: sent.append(str(kw["messages"])) or original(**kw)
    preds = run_main(monkeypatch, tmp_path, client, [ROW, {**ROW, "transcript_id": "T2"}], "--gold", str(gold))
    first, second = read_csv(tmp_path / "pred.csv")
    assert list(preds[0]) == OUTPUT_KEYS  # the JSONL keeps exactly the five keys
    assert list(first)[:5] == ["transcript_id", "disposition", "gold_disposition", "sub_disposition",
                               "gold_sub_disposition"]
    assert first["gold_sub_disposition"] == "Cost Concern" and first["gold_next_call_at"] == "null"
    assert second["gold_disposition"] == ""  # no right answer for this call
    expected = [str(pipeline.build_messages(pipeline.input_record({**ROW, "transcript_id": tid}), call))
                for tid in ("T1", "T2") for call in pipeline.CALLS]
    assert sent == expected  # the requests are built from the input fields alone


@pytest.mark.parametrize("extra", [["--gold", "nope.jsonl"], ["--gold", "pred.jsonl"]])
def test_a_missing_or_overwritten_gold_file_is_refused(monkeypatch, tmp_path, extra):
    monkeypatch.chdir(tmp_path)
    write_input(tmp_path, [ROW])
    (tmp_path / "pred.jsonl").write_text("keep", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["run.py", "--input", "in.jsonl", "--output", "pred.jsonl", *extra])
    with pytest.raises(SystemExit):
        run.main()
    assert (tmp_path / "pred.jsonl").read_text(encoding="utf-8") == "keep"
