"""Leaks, saved sessions, memory across sessions, and the stats numbers. No cloud, no model."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import app as server
import coach
import leaks
import storage
from poker import spot
from poker.engine import HUMAN, Table
from tests.stub_model import ScriptedModel
from tests.test_coach import READ_ACTIONS, READ_SPOT, answer, claim, clear_spot

PLAYER = "player-0123456789abcdef"


def decision(hero_move, best_move, bb_lost, street="preflop", hand=1):
    return {"hand": hand, "street": street, "position": "BTN", "hero_class": "77",
            "hero_move": hero_move, "best_move": best_move, "bb_lost": bb_lost}


# ---- leaks -----------------------------------------------------------------------------

@pytest.mark.parametrize("hero, best, leak", [
    ("fold", "call", leaks.FOLDED), ("fold", "raise to 3 BB", leaks.FOLDED), ("fold", "fold", None),
    ("call", "raise to 3 BB", leaks.PASSIVE), ("check", "raise to 5 BB", leaks.PASSIVE),
    ("call", "fold", leaks.CALLED), ("call", "call", None), ("check", "check", None),
    ("raise to 9 BB", "fold", leaks.AGGRESSIVE), ("raise to 9 BB", "check", leaks.AGGRESSIVE),
    ("raise to 9 BB", "raise to 3 BB", leaks.SIZE),
])
def test_what_kind_of_mistake(hero, best, leak):
    assert leaks.habit(hero, best) == leak


def test_leaks_are_grouped_and_sorted_by_cost():
    rows = leaks.summarize([
        decision("call", "fold", 2.0), decision("call", "fold", 1.5), decision("call", "fold", 3.0, "river"),
        decision("fold", "call", 0.4, "flop"), decision("fold", "call", 0.05),  # 0.05 BB is a tie, not a mistake
        decision("call", "call", 0.0),
    ])
    assert rows == [
        {"leak": leaks.CALLED, "street": "preflop", "sessions": 1, "decisions": 2, "bb_lost": 3.5, "bb_lost_per_decision": 1.75},
        {"leak": leaks.CALLED, "street": "after the flop", "sessions": 1, "decisions": 1, "bb_lost": 3.0, "bb_lost_per_decision": 3.0},
        {"leak": leaks.FOLDED, "street": "after the flop", "sessions": 1, "decisions": 1, "bb_lost": 0.4, "bb_lost_per_decision": 0.4},
    ]
    merged = leaks.merge([rows, rows[:1]])
    assert merged[0] == {"leak": leaks.CALLED, "street": "preflop", "sessions": 2, "decisions": 4,
                         "bb_lost": 7.0, "bb_lost_per_decision": 1.75}
    assert [r["sessions"] for r in merged] == [2, 1, 1]


def test_which_leaks_a_spot_can_repeat():
    rows = leaks.summarize([decision("call", "fold", 2.0), decision("call", "raise to 3 BB", 1.0),
                            decision("call", "fold", 5.0, "turn")])
    assert [r["leak"] for r in leaks.in_play(rows, "preflop", "fold")] == [leaks.CALLED]
    assert [r["leak"] for r in leaks.in_play(rows, "preflop", "raise to 9 BB")] == [leaks.PASSIVE]
    assert leaks.in_play(rows, "preflop", "call") == []
    assert leaks.repeated(rows, decision("call", "fold", 0.8))["bb_lost"] == 2.0
    assert leaks.repeated(rows, decision("call", "fold", 0.8, "flop"))["bb_lost"] == 5.0
    assert leaks.repeated(rows, decision("fold", "fold", 0.0)) is None
    assert leaks.repeated(rows, decision("fold", "call", 0.8)) is None  # a mistake, but not one made before


# ---- storage ---------------------------------------------------------------------------

def test_the_local_store(tmp_path, monkeypatch):
    store = storage.open_store()
    assert isinstance(store, storage.LocalStore) and str(store.root).startswith(str(tmp_path))
    assert store.get("sessions/none.json") is None and store.keys("players/p/") == []
    store.put("players/p/b.json", {"n": 2})
    store.put("players/p/a.json", {"n": 1})
    store.put("players/q/c.json", {"n": 3})
    assert store.keys("players/p/") == ["players/p/a.json", "players/p/b.json"]
    assert store.get("players/p/a.json") == {"n": 1}
    store.put("players/p/a.json", {"n": 9})
    assert store.get("players/p/a.json") == {"n": 9} and not list(store.root.rglob("*.tmp"))


def test_a_table_can_be_saved_and_restored():
    table = Table(["bluffer", "station"], seed=4)
    for _ in range(12):
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            lg = table.legal()
            table.act(HUMAN, "raise", lg["max_raise_to"]) if lg["can_raise"] else table.act(HUMAN, "call")
            table.run_bots()
    doc = table.snapshot()
    back = Table.restore(doc)
    assert back.snapshot() == doc
    assert [s.stack for s in back.seats] == [s.stack for s in table.seats]
    assert back.shove_hands == table.shove_hands and sum(back.shove_hands) > 0
    back.start_hand(), table.start_hand()
    assert (back.hand.number, back.button) == (table.hand.number, table.button) == (13, back.button)
    assert back.shove_rate(HUMAN) == table.shove_rate(HUMAN) > 0  # the bots still remember the shoving
    old, new = spot.session_database(table, []), spot.session_database(back, [])
    assert old.execute("SELECT * FROM showdowns").fetchall() == new.execute("SELECT * FROM showdowns").fetchall() != []


# ---- memory in the coach ---------------------------------------------------------------

def test_the_coach_is_told_about_a_habit_that_fits_the_spot():
    s = clear_spot()  # the best move is call, facing a bet on the river
    memory = leaks.summarize([decision("fold", "call", 6.0, "river"), decision("fold", "call", 2.5, "turn"),
                              decision("call", "fold", 9.0, "flop")])
    spot.write_rows(s.con, "leaks", memory)
    note = ("A habit to watch here: in earlier sessions you folded when staying in was best after the flop "
            "2 times, which cost 8.5 BB.")
    assert coach.memory_note(s, "hint") == note
    cost = claim("That habit lost 8.5 BB in earlier sessions.", 8.5, "leaks", "bb_lost", "q3.r2")
    first, other = coach.pick_route(s).models
    models = {first: ScriptedModel([READ_ACTIONS, READ_SPOT, "SELECT * FROM leaks", answer(s, cost)]), other: ScriptedModel([])}
    result = asyncio.run(coach.advise(s, "hint", models.__getitem__))
    assert result.status == "passed" and result.note == note and result.record()["memory_note"]
    system = models[first].calls[0]["system"]
    assert "Memory, found by code from earlier sessions: this player has folded when staying in was best" in system
    assert "leaks(leak TEXT" in system and "8.5" not in system  # the number has to come from a query

    # Review: the habit is named only when the player has just repeated it.
    s.grade("fold")
    assert coach.memory_note(s, "review").startswith("You've done this before: in earlier sessions you folded")
    s.grade("call")
    assert coach.memory_note(s, "review") is None

    wrong = claim("That habit lost 9 BB in earlier sessions.", 9.0, "leaks", "bb_lost", "q3.r2")  # the other leak's cost
    models = {first: ScriptedModel([READ_ACTIONS, READ_SPOT, "SELECT * FROM leaks", answer(s, wrong), answer(s, wrong)]),
              other: ScriptedModel([])}
    result = asyncio.run(coach.advise(s, "hint", models.__getitem__))
    assert result.status == "template" and result.record()["invented_numbers_caught"] == 2


def test_no_memory_means_no_note():
    s = clear_spot()
    assert coach.memory_note(s, "hint") is None
    spot.write_rows(s.con, "leaks", leaks.summarize([decision("call", "fold", 9.0, "flop")]))
    assert coach.memory_note(s, "hint") is None  # best move here is call: "called when folding was best" doesn't fit


# ---- through the server ----------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("COACH", "off")
    with TestClient(server.app) as c:
        yield c


def play_hands(client, sid, hands, action="fold"):
    for _ in range(hands):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            data = client.post(f"/api/table/{sid}/act", json={"action": action}).json()
    return data


def saved(sid):
    deadline = time.time() + 3
    while True:
        s = server._sessions[sid]
        doc = storage.open_store().get(f"sessions/{sid}.json")
        if not s.saves and doc and len(doc["table"]["hands"]) == len(s.table.history):
            return doc
        assert time.time() < deadline, "the session was not saved"
        time.sleep(0.01)


def test_the_best_move_is_in_the_response_before_the_coach_answers(client):
    sid = client.post("/api/table", json={"bots": ["station"], "mode": "hint"}).json()["session_id"]
    data = client.post(f"/api/table/{sid}/deal", json={}).json()
    while not data["view"]["legal"]:
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
    best = data["best"]
    assert best["hand"] == data["view"]["hand"] and best["move"] in ("fold", "check", "call", "raise")
    assert best["headline"].startswith(f"Best move {coach.ASSUMPTION}: ")
    hint = client.get(f"/api/table/{sid}/coach/hint").json()
    assert (hint["move"], hint["raise_to_bb"], hint["headline"]) == (best["move"], best["raise_to_bb"], best["headline"])
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "review"}).json()["best"] is None  # not in Review mode


def test_sessions_are_saved_restored_and_remembered(client):
    first = client.post("/api/table", json={"bots": ["station", "bluffer"], "mode": "review", "player_id": PLAYER}).json()
    sid = first["session_id"]
    assert first["player_id"] == PLAYER
    play_hands(client, sid, 25)  # folding everything: some of those folds are mistakes
    doc = saved(sid)
    assert doc["player"] == PLAYER and len(doc["table"]["hands"]) == 25 and doc["mode"] == "review"
    summary = storage.open_store().get(f"players/{PLAYER}/{sid}.json")
    assert summary["hands"] == 25 and leaks.FOLDED in [r["leak"] for r in summary["leaks"]]
    stats = client.get(f"/api/table/{sid}/stats").json()
    turns = client.get(f"/api/table/{sid}/turns").json()

    # The server restarts: nothing in memory. The session comes back from the store.
    server._sessions.clear()
    again = client.get(f"/api/table/{sid}").json()
    assert again["mode"] == "review" and again["view"]["street"] == "waiting"
    assert again["hands_played"] == 25  # the view says hand 0 until the next deal; the resume card says 25
    assert [s["stack"] for s in again["view"]["seats"]] == doc["table"]["stacks"]
    assert client.get(f"/api/table/{sid}/stats").json() == stats
    assert client.get(f"/api/table/{sid}/turns").json() == turns
    # The hand log comes back too: every hand, with its moves and how it ended.
    assert [h["hand"] for h in again["log"]] == list(range(1, 26)) == [h["hand"] for h in doc["log"]]
    assert all(h["result"]["payoffs"] and h["names"][0] == "You" for h in again["log"])
    mine = [st for h in again["log"] for st in h["steps"] if "n" in st]
    assert [st["n"] for st in mine] == list(range(len(mine))) and all("graded" in st for st in mine)
    assert play_hands(client, sid, 1)["view"]["hand"] == 26
    assert client.get("/api/table/../../etc/passwd").status_code == 404
    assert client.get("/api/table/no-such-session-0000").status_code == 404

    # A new session for the same player starts with the first one's leaks as memory.
    saved(sid)  # hand 26 is written before the next session reads the player's history
    second = client.post("/api/table", json={"bots": ["station"], "mode": "hint", "player_id": PLAYER}).json()
    memory = server._sessions[second["session_id"]].memory
    assert memory == leaks.merge([saved(sid) and storage.open_store().get(f"players/{PLAYER}/{sid}.json")["leaks"]])
    assert client.get(f"/api/table/{second['session_id']}/stats").json()["earlier"] == memory
    con = spot.session_database(server._sessions[second["session_id"]].table, [], memory)
    assert con.execute("SELECT leak, sessions FROM leaks ORDER BY bb_lost DESC").fetchone() == (memory[0]["leak"], 1)

    # Another player has no memory, and a bad player ID is refused.
    other = client.post("/api/table", json={"bots": ["station"]}).json()
    assert other["player_id"] != PLAYER and server._sessions[other["session_id"]].memory == []
    assert client.post("/api/table", json={"bots": ["station"], "player_id": "../x"}).status_code == 422


def test_stats_come_from_history(client):
    sid = client.post("/api/table", json={"bots": ["tight"], "mode": "review"}).json()["session_id"]
    empty = client.get(f"/api/table/{sid}/stats").json()
    assert (empty["hands"], empty["decisions"], empty["bb_lost"], empty["by_hand"], empty["leaks"]) == (0, 0, 0, [], [])
    play_hands(client, sid, 20, action="call")
    stats = client.get(f"/api/table/{sid}/stats").json()
    decisions = server._sessions[sid].decisions
    assert stats["hands"] == 20 and stats["decisions"] == len(decisions) > 0
    assert stats["bb_lost"] == pytest.approx(sum(d.bb_lost for d in decisions), abs=0.01)
    assert stats["best_moves"] == sum(d.bb_lost <= 0.1 for d in decisions)
    assert sum(s["decisions"] for s in stats["by_street"]) == len(decisions)
    assert [s["street"] for s in stats["by_street"]] == [s for s in ("preflop", "flop", "turn", "river")
                                                          if any(d.street == s for d in decisions)]
    assert stats["result_bb"] == pytest.approx(sum(h["result_bb"] for h in stats["by_hand"]), abs=0.01)
    assert sum(r["bb_lost"] for r in stats["leaks"]) <= stats["bb_lost"] + 0.01


def test_a_mystery_table_comes_back_with_its_log_reads_and_last_explanation(client, monkeypatch):
    async def fake_scout(table, make_model=None):  # the Scout's answer without a model
        return {1: {"seat": 1, "style": "station", "reason": "They played 70.0% of hands."}}
    monkeypatch.setenv("SCOUT", "on")
    monkeypatch.setattr(server.scout, "scout_table", fake_scout)
    sid = client.post("/api/table", json={"bots": ["station", "tight"], "mode": "review", "mystery": True}).json()["session_id"]
    play_hands(client, sid, server.scout.SCOUT_EVERY)   # the Scout is sent after this hand, in the background
    s = server._sessions[sid]
    deadline = time.time() + 3
    while not s.reads:
        assert time.time() < deadline, "the Scout's read never arrived"
        time.sleep(0.01)
    said = {"kind": "review", "headline": "Your move was 0.4 BB worse in expected value.", "claims": [], "queries": [], "blocked": [], "status": "passed"}
    s.explained["review:0"] = said
    play_hands(client, sid, 1)
    doc = saved(sid)
    assert doc["reads"]["1"]["style"] == "station" and doc["explained"]["review:0"] == said

    server._sessions.clear()  # the server restarts
    again = client.get(f"/api/table/{sid}").json()
    assert again["reads"] == [{"seat": 1, "style": "Calling Station", "reason": "They played 70.0% of hands."}]
    assert [h["hand"] for h in again["log"]] == list(range(1, server.scout.SCOUT_EVERY + 2)) and not again["log_missing"]
    assert again["explained"] == doc["explained"]  # what the coach said about each move, the last one included
    assert [seat["name"] for seat in again["view"]["seats"]] == ["You", "Seat 2", "Seat 3"]

    # A session saved by an older version has no hand log: the page is told so, instead of showing an empty log.
    del doc["log"]
    storage.open_store().put(f"sessions/{sid}.json", doc)
    server._sessions.clear()
    old = client.get(f"/api/table/{sid}").json()
    assert old["log"] == [] and old["log_missing"] and old["log_since"] == server.LOG_SINCE


def test_a_save_in_the_middle_of_a_hand_keeps_only_finished_hands(client):
    sid = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
    play_hands(client, sid, 2)
    data = client.post(f"/api/table/{sid}/deal", json={}).json()
    while not data["view"]["legal"]:
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
    s = server._sessions[sid]
    done = len(s.table.history) - 1
    s.unsaved = None
    client.post(f"/api/table/{sid}/mode", json={"mode": "review"})  # any request; then save by hand, as a late Scout read would
    import asyncio
    doc = None
    def build():
        nonlocal doc
        async def go():
            server._save(s); await asyncio.gather(*s.saves)
        asyncio.run(go())
        doc = storage.open_store().get(f"sessions/{sid}.json")
    build()
    assert [h["hand"] for h in doc["log"]] == [h.number for h in s.table.history if h.result] and len(doc["log"]) == done
