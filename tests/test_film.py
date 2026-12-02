"""Film study: a background review of a stretch of hands, guarded, posted to the player's inbox. Stubs only."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import app as server
import coach
import storage
from poker.spot import new_database, write_rows
from tests.stub_model import ScriptedModel

WORST = "SELECT * FROM history WHERE hand BETWEEN 1 AND 12 ORDER BY bb_lost DESC LIMIT 3"
TOTAL = "SELECT count(*) AS mistakes, round(sum(bb_lost), 2) AS total_lost FROM history WHERE bb_lost > 0.1"


@pytest.fixture
def con():
    db = new_database()
    rows = [(3, "flop", "BB", "77", "call", "fold", 4.2), (5, "preflop", "BTN", "AKs", "fold", "raise to 3 BB", 2.0),
            (9, "river", "BTN", "QJs", "check", "raise to 6 BB", 1.1), (11, "preflop", "BB", "T9o", "fold", "fold", 0.0)]
    names = ("hand", "street", "position", "hero_class", "hero_move", "best_move", "bb_lost")
    write_rows(db, "history", [{**dict(zip(names, r)), "hand_result_bb": -1.0} for r in rows])
    return db


def study(con, steps):
    model = ScriptedModel(steps)
    return asyncio.run(coach.film_study(con, 1, 12, "You (seat 0)", lambda name: model)), model


def test_a_film_study_is_made_of_verified_claims(con):
    answer = {"claims": [
        {"text": "On hand 3 (flop) you called with 77 when folding was best, which lost 4.2 BB.", "value": 4.2,
         "table": "history", "column": "bb_lost", "row_id": "q1.r1"},
        {"text": "Your mistakes in this stretch lost 7.3 BB in total.", "value": 7.3,
         "table": "history", "column": "total_lost", "row_id": "q2.r1"}]}
    result, model = study(con, [WORST, TOTAL, answer])
    assert result.status == "passed" and result.headline == "Film study: hands 1 to 12" and len(result.claims) == 2
    assert (result.info["mode"], result.info["route"], result.info["model"]) == ("film", "film", coach.MODEL)
    system = model.calls[0]["system"]
    assert "You are writing a film study" in system and "history(hand INT" in system
    assert "Write the film study for hands 1 to 12." in model.calls[0]["input"]


def test_a_made_up_number_never_reaches_the_inbox(con):
    wrong = {"claims": [{"text": "Your mistakes lost 19.5 BB in total.", "value": 19.5,
                         "table": "history", "column": "total_lost", "row_id": "q1.r1"}]}
    result, _ = study(con, [TOTAL, wrong, TOTAL, wrong])
    assert result.claims == [] and result.status == "template" and result.record()["invented_numbers_caught"] == 2


def test_a_film_study_cannot_read_hidden_cards(con):
    write_rows(con, "hole_cards", [{"seat": 1, "name": "Bo", "card1": "Ah", "card2": "Kd"}])
    result, model = study(con, ["SELECT * FROM hole_cards", {"claims": []}])
    assert result.queries[0].refused and "Ah" not in model.calls[-1]["input"].replace("Ah, T9s", "")


# ---- through the server ----------------------------------------------------------------

PLAYER = "film-player-0123456789"


def play(client, sid, hands):
    for _ in range(hands):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            data = client.post(f"/api/table/{sid}/act", json={"action": "call"}).json()
    return data


def wait(condition, seconds=4):
    deadline = time.time() + seconds
    while not condition():
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)


def test_the_server_posts_a_study_every_few_hands(monkeypatch):
    made = []

    def model(name):
        s = next(iter(server._sessions.values()))
        lost = round(sum(d.bb_lost for d in s.decisions if d.hand <= server.FILM_EVERY), 2)
        made.append(name)
        return ScriptedModel(["SELECT round(sum(bb_lost), 2) AS total_lost FROM history WHERE hand <= 12",
                              {"claims": [{"text": f"Your moves in this stretch lost {lost} BB in total.", "value": lost,
                                           "table": "history", "column": "total_lost", "row_id": "q1.r1"}]}])

    monkeypatch.setattr(coach, "litellm_model", model)
    server._sessions.clear()
    with TestClient(server.app) as client:
        first = client.post("/api/table", json={"bots": ["station", "tight"], "mode": "review", "player_id": PLAYER}).json()
        sid = first["session_id"]
        assert first["inbox"] == 0 and client.get(f"/api/table/{sid}/inbox").json() == []
        monkeypatch.setattr(coach, "advise", lambda *a, **k: asyncio.sleep(3600))  # reviews aren't under test
        play(client, sid, server.FILM_EVERY - 1)
        assert made == []                                    # not yet
        play(client, sid, 1)
        s = server._sessions[sid]
        wait(lambda: s.inbox == 1)
        (note,) = client.get(f"/api/table/{sid}/inbox").json()
        assert note["headline"] == "Film study: hands 1 to 12" and note["hands"] == [1, 12] and note["session_id"] == sid
        assert note["status"] == "passed" and note["claims"][0]["column"] == "total_lost" and note["kind"] == "film"
        assert client.get(f"/api/table/{sid}").json()["inbox"] == 1
        assert [t["mode"] for t in client.get(f"/api/table/{sid}/turns").json()] == ["film"]
        assert storage.open_store().keys(f"players/{PLAYER}/inbox/") == [f"players/{PLAYER}/inbox/{sid}-12.json"]
        assert len(storage.open_store().keys(f"players/{PLAYER}/")) == 1  # the inbox is not mistaken for a session
        play(client, sid, 3)
        assert len(made) == 1 and s.filmed == 12             # one study per stretch

        # The inbox belongs to the player: a later session starts with it.
        later = client.post("/api/table", json={"bots": ["station"], "player_id": PLAYER}).json()
        assert later["inbox"] == 1 and client.get(f"/api/table/{later['session_id']}/inbox").json() == [note]
        other = client.post("/api/table", json={"bots": ["station"]}).json()
        assert other["inbox"] == 0


def test_nothing_is_posted_when_the_guard_blocks_or_the_coach_is_off(monkeypatch):
    wrong = {"claims": [{"text": "You lost 999 BB.", "value": 999, "table": "history", "column": "bb_lost", "row_id": "q1.r1"}]}
    monkeypatch.setattr(coach, "litellm_model", lambda name: ScriptedModel(["SELECT * FROM history LIMIT 1", wrong, wrong]))
    monkeypatch.setattr(coach, "advise", lambda *a, **k: asyncio.sleep(3600))
    with TestClient(server.app) as client:
        sid = client.post("/api/table", json={"bots": ["station", "tight"], "mode": "review"}).json()["session_id"]
        play(client, sid, server.FILM_EVERY)
        s = server._sessions[sid]
        wait(lambda: s.filming is None or s.filming.done())
        assert s.inbox == 0 and client.get(f"/api/table/{sid}/inbox").json() == []
        if s.filming:  # the study ran and was blocked twice
            assert [t["status"] for t in s.turns if t["mode"] == "film"] == ["template"]

        monkeypatch.setenv("COACH", "off")
        monkeypatch.setattr(coach, "litellm_model", lambda name: pytest.fail("no model when the coach is off"))
        sid = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
        play(client, sid, server.FILM_EVERY)
        assert server._sessions[sid].filming is None
