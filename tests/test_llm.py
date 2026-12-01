"""The model requests with a fake client (no API calls): retries, rate limits and the saved-answer checkpoints."""
import json
import threading
from pathlib import Path

import httpx2  # the HTTP library this openai SDK version is built on
import openai
import pytest

from aster_vale import llm, pipeline
from aster_vale.llm import retry_wait
from helpers import FakeClient, answer, mark_of, reply

REC = {"transcript_id": "T1", "call_started_at": "2026-11-09T14:00:00+05:30", "timezone": "Asia/Kolkata",
       "transcript": "Agent: Hello.\nCustomer: Hi."}


def rate_limit(headers=None, message="Rate limit reached"):
    request = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx2.Response(429, request=request, headers=headers or {})
    return openai.RateLimitError(message, response=response, body=None)


def path_for(call, rec=REC):
    return pipeline.checkpoint_path(rec, call, pipeline.build_messages(rec, call))


# --- retries and rate limits ---
def test_retry_after_formats():
    for header, wait in (("7.66s", 8.66), ("1m59.5s", 120.5), ("450ms", 1.45), ("12", 13)):
        assert retry_wait(rate_limit({"retry-after": header})) == pytest.approx(wait)
    assert retry_wait(rate_limit({"retry-after": "soon"})) == llm.RATE_LIMIT_DEFAULT_S + 1  # unreadable: default


def test_retry_wait_uses_header_or_message():
    assert retry_wait(rate_limit({"retry-after": "8"})) == 9
    assert retry_wait(rate_limit(message="Please try again in 1m2.5s.")) == 63.5
    assert retry_wait(rate_limit(message="Please try again in 3h10m.")) is None


def test_rate_limit_is_waited_out_then_answered(no_sleep):
    client = FakeClient(rate_limit({"retry-after": "5"}), reply(answer("timing", "yes")))
    result, p, c = pipeline.extract(client, REC, "timing")
    assert mark_of(result) == "yes" and client.calls == 2 and no_sleep == [7.5]


def test_long_wait_is_not_waited_out():
    client = FakeClient(rate_limit(message="Please try again in 2h5m."))
    with pytest.raises(openai.RateLimitError):
        pipeline.extract(client, REC, "timing")
    assert not path_for("timing").exists()  # a failure is never saved


def test_empty_reply_bad_json_and_incomplete_answer_are_retried():
    client = FakeClient(reply(None), reply("{not json"), reply({"evidence": ["x"]}), reply(answer("outcome", "1")))
    assert mark_of(pipeline.extract(client, REC, "outcome")[0]) == "1" and client.calls == 4


def test_a_rejected_answer_is_sent_back_with_the_reason():
    sent = []
    client = FakeClient(reply({"evidence": ["x"]}), reply(answer("outcome", "1")))
    original = client.chat.completions.create
    client.chat.completions.create = lambda **kw: sent.append(kw["messages"]) or original(**kw)
    assert mark_of(pipeline.extract(client, REC, "outcome")[0]) == "1"
    first, second = sent
    assert second[:len(first)] == first and second[-2]["role"] == "assistant"
    assert "rejected" in second[-1]["content"] and "missing" in second[-1]["content"]
    assert path_for("outcome").exists()  # saved under the original request, so the next run reuses it


def test_gives_up_after_attempts():
    client = FakeClient(*[reply(None)] * llm.ATTEMPTS)
    with pytest.raises(RuntimeError, match="no answer from the model"):
        pipeline.extract(client, REC, "outcome")


# --- the answer cache ---
def test_identical_request_is_answered_from_the_cache():
    client = FakeClient(reply(answer("timing", "1")))
    first = pipeline.extract(client, REC, "timing")
    second = pipeline.extract(client, REC, "timing")
    assert first[1:] == (10, 5) and second == (first[0], 0, 0)  # reused: no tokens spent
    assert client.calls == 1 and pipeline.STATS == {"requested": 1, "reused": 1}


def test_changed_transcript_or_call_is_not_reused():
    client = FakeClient(*[reply(answer(c)) for c in ("timing", "timing", "outcome")])
    pipeline.extract(client, REC, "timing")
    pipeline.extract(client, {**REC, "transcript": "Agent: Hi.\nCustomer: Bye."}, "timing")
    pipeline.extract(client, REC, "outcome")
    assert client.calls == 3


def test_no_cache_asks_again_but_still_saves_the_new_answer():
    client = FakeClient(reply(answer("timing", "1")), reply(answer("timing", "2")))
    assert mark_of(pipeline.extract(client, REC, "timing", use_cache=False)[0]) == "1"
    assert mark_of(pipeline.extract(client, REC, "timing", use_cache=False)[0]) == "2"
    assert client.calls == 2 and mark_of(json.loads(path_for("timing").read_text(encoding="utf-8"))) == "2"


def test_a_blank_answer_is_retried_and_never_saved():
    empty = {**answer("outcome"), "evidence": []}
    client = FakeClient(*[reply(empty)] * llm.BLANK_TRIES)
    assert pipeline.extract(client, REC, "outcome")[0]["evidence"] == []
    assert client.calls == llm.BLANK_TRIES and not path_for("outcome").exists()


def test_a_cut_off_reply_is_retried():
    client = FakeClient(reply(None, finish="length"), reply(answer("timing", "full")))
    assert mark_of(pipeline.extract(client, REC, "timing")[0]) == "full" and client.calls == 2


def test_the_checkpoint_name_shows_the_call_and_cannot_leave_the_folder():
    path = path_for("timing", {**REC, "transcript_id": "../../evil id"})
    assert path.parent == pipeline.CHECKPOINT_DIR and path.name.startswith("_evil_id-timing-")


@pytest.mark.parametrize("bad", ["", "{not json", "[1, 2]", json.dumps({"evidence": ["x"]})])
def test_unusable_saved_file_is_replaced(bad):
    path = path_for("timing")
    path.parent.mkdir(parents=True)
    path.write_text(bad, encoding="utf-8")
    client = FakeClient(reply(answer("timing", "1")))
    assert mark_of(pipeline.extract(client, REC, "timing")[0]) == "1" and client.calls == 1
    assert mark_of(json.loads(path.read_text(encoding="utf-8"))) == "1"  # overwritten with the good answer


def test_answer_saved_by_another_run_during_a_retry_is_used():
    path = path_for("timing")

    def other_run_saves_it_then_this_reply_is_bad():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(answer("timing", "other run")), encoding="utf-8")
        return reply(None)

    client = FakeClient(other_run_saves_it_then_this_reply_is_bad)
    result, _, _ = pipeline.extract(client, REC, "timing")
    assert mark_of(result) == "other run" and client.calls == 1  # no second request
    assert pipeline.STATS == {"requested": 0, "reused": 1}


def test_failed_save_still_returns_the_answer(monkeypatch, capsys):
    def refuse(self, target):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", refuse)
    client = FakeClient(reply(answer("timing", "1")))
    assert mark_of(pipeline.extract(client, REC, "timing")[0]) == "1"
    assert "could not save" in capsys.readouterr().err
    assert not list((pipeline.CHECKPOINT_DIR).glob("*.tmp"))  # no temporary file left behind


def test_two_threads_with_the_same_request_send_it_once():
    started, release = threading.Event(), threading.Event()

    def slow_reply():
        started.set()
        release.wait(2)
        return reply(answer("timing", "1"))

    client = FakeClient(slow_reply, reply(answer("timing", "2")))
    results = []
    threads = [threading.Thread(target=lambda: results.append(pipeline.extract(client, REC, "timing"))) for _ in range(2)]
    threads[0].start()
    started.wait(2)
    threads[1].start()
    release.set()
    for t in threads:
        t.join(5)
    assert client.calls == 1 and [mark_of(r[0]) for r in results] == ["1", "1"]
    assert pipeline.STATS == {"requested": 1, "reused": 1}


def status_error(status, message):
    request = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    cls = {400: openai.BadRequestError, 413: openai.APIStatusError}[status]
    return cls(message, response=httpx2.Response(status, request=request), body=None)


@pytest.mark.parametrize("err", [
    lambda: status_error(413, "Request too large"),
    lambda: status_error(400, "This model's maximum context length is 131072 tokens"),
])
def test_too_large_request_is_not_retried(err):
    client = FakeClient(err())
    with pytest.raises(openai.APIStatusError):
        pipeline.extract(client, REC, "outcome")
    assert client.calls == 1


def test_schema_rejection_400_is_still_retried():
    client = FakeClient(status_error(400, "json_validate_failed: output did not match schema"),
                        reply(answer("outcome", "1")))
    assert mark_of(pipeline.extract(client, REC, "outcome")[0]) == "1" and client.calls == 2


# --- network problems the SDK has already retried: tried again, then answered ---
REQUEST = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


@pytest.mark.parametrize("err", [
    lambda: openai.APITimeoutError(request=REQUEST),
    lambda: openai.APIConnectionError(request=REQUEST),
    lambda: openai.InternalServerError("Bad gateway", response=httpx2.Response(502, request=REQUEST), body=None),
])
def test_timeouts_connection_errors_and_server_errors_are_retried(err, no_sleep):
    client = FakeClient(err(), err(), reply(answer("timing", "1")))
    assert mark_of(pipeline.extract(client, REC, "timing")[0]) == "1" and client.calls == 3
    assert no_sleep == [2, 4]  # waits 2 s, then 4 s


def test_a_request_that_keeps_timing_out_gives_up_and_is_not_saved():
    client = FakeClient(*[openai.APITimeoutError(request=REQUEST) for _ in range(llm.ATTEMPTS)])
    with pytest.raises(openai.APITimeoutError):
        pipeline.extract(client, REC, "timing")
    assert client.calls == llm.ATTEMPTS and not path_for("timing").exists()


@pytest.mark.parametrize("status", [401, 402, 403, 404])
def test_errors_that_would_hit_every_call_are_fatal(status):
    err = openai.APIStatusError("no", response=httpx2.Response(status, request=REQUEST), body=None)
    if status != 402:
        cls = {401: openai.AuthenticationError, 403: openai.PermissionDeniedError, 404: openai.NotFoundError}[status]
        err = cls("no", response=httpx2.Response(status, request=REQUEST), body=None)
    client = FakeClient(err)
    with pytest.raises(openai.APIStatusError):
        pipeline.extract(client, REC, "timing")
    assert llm.is_fatal(err) and client.calls == 1


@pytest.mark.parametrize("end, wait", [(0, 6), (1, 9)])  # the jitter at its lowest and highest
def test_rate_limit_jitter_only_adds_to_the_asked_wait(monkeypatch, no_sleep, end, wait):
    monkeypatch.setattr(llm.random, "uniform", lambda *bounds: bounds[end])
    pipeline.extract(FakeClient(rate_limit({"retry-after": "5"}), reply(answer("timing"))), REC, "timing")
    assert no_sleep == [wait]


@pytest.mark.parametrize("end, waits", [(0, [1, 2]), (1, [3, 6])])
def test_backoff_jitter_spreads_each_retry_wait(monkeypatch, no_sleep, end, waits):
    monkeypatch.setattr(llm.random, "uniform", lambda *bounds: bounds[end])
    pipeline.extract(FakeClient(reply(None), reply(None), reply(answer("timing"))), REC, "timing")
    assert no_sleep == waits
