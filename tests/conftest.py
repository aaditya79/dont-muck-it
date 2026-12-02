"""Shared test setup: no test may reach a live model."""

import pytest

import coach
import tracing


@pytest.fixture(autouse=True)
def no_live_models(monkeypatch, tmp_path):
    monkeypatch.delenv("SESSIONS_BUCKET", raising=False)       # never the real bucket
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))
    def refuse(name):
        raise AssertionError(f"A test tried to build the live model {name}.")
    monkeypatch.setattr(coach, "litellm_model", refuse)
    monkeypatch.setattr(coach, "BACKOFF_SECONDS", (0, 0))
    monkeypatch.setattr(tracing, "setup", lambda provider=None: False)  # the app never traces in tests
    monkeypatch.delenv("COACH", raising=False)
    monkeypatch.delenv("COACH_LOG", raising=False)
