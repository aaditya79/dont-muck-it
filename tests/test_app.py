"""Server checks: the coach starts in the background, never blocks a move, and no model is called."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import app as server
import coach
from poker.spot import Spot


@pytest.fixture
def client():
    with TestClient(server.app) as c:  # one event loop for the whole test, so background tasks live on
        yield c


def sit_down(client, mode, bots=("station",)) -> tuple[str, dict]:
    """Start a table and deal until it's our turn."""
    sid = client.post("/api/table", json={"bots": list(bots), "mode": mode}).json()["session_id"]
    while True:
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        if data["view"]["legal"]:
            return sid, data
        assert data["view"]["street"] == "over"


def wait_for(condition, seconds=2.0):
    deadline = time.time() + seconds
    while not condition():
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def slow_coach(monkeypatch):
    """A coach that waits until told to answer, and records every run that was started."""
    runs = []

    async def advise(sp: Spot, mode: str = "hint", make_model=None, session_id=None, visitor=None):
        run = {"mode": mode, "hand": sp.info.hand, "street": sp.info.street, "state": "running"}
        runs.append(run)
        try:
            while not run.get("release"):
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            run["state"] = "cancelled"
            raise
        run["state"] = "done"
        monkeypatch.setenv("COACH", "off")  # answer with the template, without any model
        return await real_advise(sp, mode)

    real_advise = coach.advise
    monkeypatch.setattr(coach, "advise", advise)
    return runs


def test_the_hint_starts_as_soon_as_it_is_our_turn(client, slow_coach):
    sid, data = sit_down(client, "hint")
    # The deal has already returned (the page is showing bot moves) and the coach is running.
    assert data["coach_pending"] == ["hint"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert slow_coach[-1]["mode"] == "hint" and slow_coach[-1]["hand"] == data["view"]["hand"]
    slow_coach[-1]["release"] = True
    hint = client.get(f"/api/table/{sid}/coach/hint").json()
    assert hint["kind"] == "hint" and hint["hand"] == data["view"]["hand"]
    assert "assuming no more betting" in hint["headline"]
    assert hint["move"] in ("fold", "check", "call", "raise") and len(hint["claims"]) == 2
    assert set(hint["claims"][0]) == {"text", "value", "table", "column", "row_id"}
    # A second read returns the same finished answer; it doesn't start another run.
    assert client.get(f"/api/table/{sid}/coach/hint").json() == hint and len(slow_coach) == 1


def test_moving_before_the_hint_arrives_cancels_it(client, slow_coach):
    sid, data = sit_down(client, "hint")
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    first = slow_coach[-1]
    after = client.post(f"/api/table/{sid}/act", json={"action": "call"}).json()  # doesn't wait for the coach
    wait_for(lambda: first["state"] == "cancelled")
    assert after["graded"]["hero_move"] in ("call", "check")
    if after["view"]["legal"]:  # still our turn later in the hand: a new hint is already running
        wait_for(lambda: slow_coach[-1] is not first and slow_coach[-1]["state"] == "running")
        assert after["coach_pending"] == ["hint"]
    else:
        assert client.get(f"/api/table/{sid}/coach/hint").status_code == 404


def test_review_mode_grades_in_code_and_reviews_in_the_background(client, slow_coach):
    sid, data = sit_down(client, "review")
    assert data["coach_pending"] == [] and slow_coach == []            # no hint in Review mode
    assert client.get(f"/api/table/{sid}/coach/hint").status_code == 404
    after = client.post(f"/api/table/{sid}/act", json={"action": "fold"}).json()
    graded = after["graded"]
    assert set(graded) == {"hand", "street", "position", "hero_class", "hero_move", "best_move", "bb_lost"}
    assert graded["bb_lost"] >= 0 and after["coach_pending"] == ["review"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert slow_coach[-1]["mode"] == "review" and slow_coach[-1]["hand"] == graded["hand"]
    slow_coach[-1]["release"] = True
    review = client.get(f"/api/table/{sid}/coach/review").json()
    assert review["kind"] == "review" and review["hand"] == graded["hand"]
    if graded["bb_lost"] > 0.1:
        assert review["headline"].startswith(f"You chose {graded['hero_move']}.")
        assert f"Your move lost {graded['bb_lost']:g} BB." in review["headline"]
    else:
        assert review["headline"].startswith("Good move")
    turns = client.get(f"/api/table/{sid}/turns").json()
    assert [t["mode"] for t in turns] == ["review"] and turns[0]["template"]


def test_switching_modes_starts_and_stops_the_hint(client, slow_coach):
    sid, _ = sit_down(client, "review")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "hint"}).json()["coach_pending"] == ["hint"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "review"}).json()["coach_pending"] == []
    wait_for(lambda: slow_coach[-1]["state"] == "cancelled")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "loud"}).status_code == 422


def test_a_whole_session_with_the_coach_off(client, monkeypatch):
    """Play 15 hands in Hint mode following the hint. The real advise() runs, with no model."""
    monkeypatch.setenv("COACH", "off")
    sid = client.post("/api/table", json={"bots": ["tight", "bluffer", "station"], "mode": "hint"}).json()["session_id"]
    hints = 0
    for _ in range(15):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            hint = client.get(f"/api/table/{sid}/coach/hint").json()
            assert hint["status"] == "template" and hint["hand"] == data["view"]["hand"]
            amount = int(hint["raise_to_bb"] * 100) if hint["raise_to_bb"] else None
            data = client.post(f"/api/table/{sid}/act", json={"action": hint["move"], "amount": amount}).json()
            assert data["graded"]["bb_lost"] == 0  # we did what the coach said
            hints += 1
        assert data["view"]["street"] == "over"
    turns = client.get(f"/api/table/{sid}/turns").json()
    assert len(turns) == hints > 0 and all(t["model_requests"] == 0 for t in turns)
    assert client.get("/api/table/nope/coach/hint").status_code == 404
    assert client.post(f"/api/table/{sid}/act", json={"action": "call"}).status_code == 409
