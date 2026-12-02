"""Visitor caps: over the limit no model is called, and the game still gives the best move from code."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import app as server
import caps
import coach
from poker import spot
from poker.engine import HUMAN, Table


@pytest.fixture(autouse=True)
def fresh_counts(monkeypatch):
    caps._used.clear()
    yield
    caps._used.clear()


def test_no_limits_unless_set():
    assert all(caps.take("ann") is None for _ in range(500))


def test_each_visitor_has_a_limit_and_so_does_everybody_together(monkeypatch):
    monkeypatch.setenv("VISITOR_CAP", "2")
    monkeypatch.setenv("DAILY_CAP", "5")
    assert [caps.take("ann") for _ in range(3)] == [None, None, caps.VISITOR_OVER]
    assert [caps.take("bob") for _ in range(2)] == [None, None]
    assert caps.take("cy") is None                       # the fifth turn of the day
    assert caps.take("dee") == caps.DAILY_OVER and caps.take("ann") == caps.DAILY_OVER


def test_the_count_starts_again_the_next_day(monkeypatch):
    monkeypatch.setenv("VISITOR_CAP", "1")
    assert caps.take("ann") is None and caps.take("ann") == caps.VISITOR_OVER
    monkeypatch.setattr(caps, "_day", "2000-01-01")
    assert caps.take("ann") is None


def solved_spot():
    table = Table(["station"], seed=3)
    table.start_hand(); table.run_bots()
    assert table.actor == HUMAN
    return spot.build(table, samples=300)


def test_over_the_limit_the_hint_comes_from_code_with_no_model_call(monkeypatch):
    monkeypatch.setenv("VISITOR_CAP", "1")
    s = solved_spot()
    assert caps.take("ann") is None
    result = asyncio.run(coach.advise(s, "hint", lambda name: pytest.fail("no model over the limit"), visitor="ann"))
    assert result.status == "template" and result.error == caps.VISITOR_OVER
    assert result.move == s.best["move"] and result.claims and result.info["model_requests"] == 0
    answer = asyncio.run(coach.answer_question(s.con, "How am I doing?", "", s,
                                               lambda name: pytest.fail("no model over the limit"), visitor="ann"))
    assert answer.headline == caps.VISITOR_OVER and answer.claims == []


def test_the_server_counts_turns_per_player(monkeypatch):
    monkeypatch.setenv("VISITOR_CAP", "1")
    player = "cap-player-0123456789"
    assert caps.take(player) is None                     # this player's one turn for today
    monkeypatch.setattr(coach, "litellm_model", lambda name: pytest.fail("no model over the limit"))
    with TestClient(server.app) as client:
        sid = client.post("/api/table", json={"bots": ["station"], "mode": "hint", "player_id": player}).json()["session_id"]
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while not data["view"]["legal"]:
            data = client.post(f"/api/table/{sid}/deal", json={}).json()
        hint = client.get(f"/api/table/{sid}/coach/hint").json()
        assert (hint["status"], hint["notice"]) == ("template", caps.VISITOR_OVER) and hint["claims"]
        assert data["best"]["move"] == hint["move"]       # the move itself never depended on the model
        answer = client.post(f"/api/table/{sid}/ask", json={"question": "How am I doing?"}).json()
        assert answer["headline"] == caps.VISITOR_OVER
