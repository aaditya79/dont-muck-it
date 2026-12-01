"""Shared test setup: no test may reach a live model."""

import pytest

import coach


@pytest.fixture(autouse=True)
def no_live_models(monkeypatch):
    def refuse(name):
        raise AssertionError(f"A test tried to build the live model {name}.")
    monkeypatch.setattr(coach, "litellm_model", refuse)
    monkeypatch.setattr(coach, "BACKOFF_SECONDS", (0, 0))
    monkeypatch.delenv("COACH", raising=False)
    monkeypatch.delenv("COACH_LOG", raising=False)
