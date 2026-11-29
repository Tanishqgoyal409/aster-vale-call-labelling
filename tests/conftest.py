import pytest

from aster_vale import llm, pipeline


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    monkeypatch.setattr(llm.random, "uniform", lambda low, high: (low + high) / 2)  # jitter at its midpoint
    return waits


@pytest.fixture(autouse=True)
def temp_checkpoints(monkeypatch, tmp_path):
    """Each test gets its own empty checkpoint folder, never the real .cache/llm/."""
    monkeypatch.setattr(pipeline, "CHECKPOINT_DIR", tmp_path / "llm")
    monkeypatch.setattr(pipeline, "STATS", {"requested": 0, "reused": 0})
    monkeypatch.setattr(pipeline, "KEY_LOCKS", {})
