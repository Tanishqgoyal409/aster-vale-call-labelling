"""Fake model answers that satisfy the real schemas."""
import json
from types import SimpleNamespace

from aster_vale.pipeline import CALLS


def blank(schema):
    """The emptiest value the schema allows."""
    if "enum" in schema:
        return schema["enum"][0]
    kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if "object" in kinds:
        return {k: blank(v) for k, v in schema["properties"].items()}
    if "array" in kinds:
        return ["L1 customer: hello"]
    if "null" in kinds:
        return None
    return {"string": "", "boolean": False, "integer": 0}[kinds[0]]


def answer(call, mark=""):
    """A complete, valid answer for a request; `mark` makes two answers distinguishable."""
    value = blank(CALLS[call][1])
    if call == "outcome":
        value["final_state_summary"] = mark
        value["disposition_checks"]["meaningful_dialogue"]["applies"] = True
        value["sub_checks"]["vague_deferral"]["applies"] = True
        value["direct_disposition"] = "Follow-up Required"
    else:
        value["callback_check"]["timing_words"] = mark
    return value


def mark_of(value):
    return value["callback_check"]["timing_words"] if "callback_check" in value else value["final_state_summary"]


def reply(content, finish="stop"):
    text = content if content is None or isinstance(content, str) else json.dumps(content)
    return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                           choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)])


class FakeClient:
    """Returns, raises or runs the queued results in order, like client.chat.completions.create."""

    def __init__(self, *results):
        self.results, self.calls = list(results), 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls += 1
        result = self.results.pop(0)
        if callable(result):
            result = result()
        if isinstance(result, BaseException):
            raise result
        return result
