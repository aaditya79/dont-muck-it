"""Badges: each rule, told once, saved with the session, and carried to the next one. No model."""

import pytest
from fastapi.testclient import TestClient

import app as server
import badges
import leaks
import storage
from tests.test_memory import decision, play_hands, saved

PLAYER = "player-badges-0123456789"
GOOD, BAD = decision("call", "call", 0.0), decision("call", "fold", 2.0)


@pytest.fixture
def client():
    with TestClient(server.app) as c:
        yield c


def measure(decisions=(), results=(), bots=1, mystery=False, memory=()):
    return badges.measure(list(decisions), list(results), bots, mystery, list(memory))


def test_the_longest_run_of_best_moves_counts():
    assert measure([GOOD] * 4 + [BAD] + [GOOD] * 6)["clean_ten"] == 6
    assert measure([GOOD] * 9 + [decision("fold", "call", 0.1)])["clean_ten"] == 10  # within 0.1 BB is a tie


def test_a_sharp_session_needs_thirty_decisions():
    assert measure([GOOD] * 29)["sharp"] == 0  # too few to count
    m = measure([BAD] * 6 + [GOOD] * 24)  # 24 of 30
    assert m["sharp"] == 0.8 and "sharp" in badges.session_badges(m)
    assert measure([GOOD] * 24 + [BAD] * 6 + [BAD] * 10)["sharp"] == 0.8  # the best point stays


def test_a_leak_is_plugged_after_five_clean_chances():
    memory = leaks.summarize([BAD])  # called when folding was best, preflop
    fold = decision("fold", "fold", 0.0)
    assert measure([fold] * 4, memory=memory)["plugged"] == 4
    assert measure([fold] * 5, memory=memory)["plugged"] == 5
    assert measure([fold] * 3 + [BAD] + [fold] * 5, memory=memory)["plugged"] == 3  # repeated: counting stops
    assert measure([decision("fold", "fold", 0.0, street="river")] * 9, memory=memory)["plugged"] == 0  # not that leak's street
    assert measure([fold] * 9)["plugged"] == 0  # no earlier leaks, nothing to plug


def test_up_twenty_counts_from_the_tenth_hand():
    assert measure(results=[25] + [0] * 8)["ahead"] == 0  # only 9 hands
    assert measure(results=[25] + [0] * 9)["ahead"] == 25
    assert measure(results=[25] + [0] * 9 + [-30])["ahead"] == 25  # a later loss doesn't take it away


def test_table_badges_and_the_ones_that_count_across_sessions():
    m = measure(results=[0] * 10, bots=5, mystery=True)
    assert {"first_hand", "full_table", "mystery"} <= badges.earned([], m)
    assert not {"full_table", "mystery"} & badges.earned([], measure(results=[0] * 10, bots=4))
    earlier = [{"hands": 40}, {"hands": 45}, {"hands": 3}]
    assert badges.earned(earlier, measure(results=[0] * 14)) >= {"century", "regular"}
    assert not {"century", "regular"} & badges.earned(earlier, measure(results=[0] * 9))
    assert "sharp" in badges.earned([{"badges": ["sharp"]}], measure())  # earned before stays earned


def test_the_board_lists_every_badge_earned_first():
    rows = badges.board([{"hands": 30, "measures": {"clean_ten": 7}}], measure([GOOD] * 3, results=[1, 2]))
    assert len(rows) == len(badges.BADGES) and [r["earned"] for r in rows] == sorted((r["earned"] for r in rows), reverse=True)
    by = {r["key"]: r for r in rows}
    assert by["first_hand"]["earned"] and by["clean_ten"]["progress"] == "7 of 10"  # best of any session
    assert by["century"]["progress"] == "32 of 100" and by["century"]["fraction"] == 0.32
    assert by["sharp"]["progress"] == "0 of 30 decisions" and by["sharp"]["fraction"] == 0
    sharp = {r["key"]: r for r in badges.board([], measure([GOOD] * 3), decisions=12)}["sharp"]
    assert (sharp["progress"], sharp["fraction"]) == ("12 of 30 decisions", 0.4)


def test_a_new_badge_is_told_once_saved_and_not_told_again(client):
    first = client.post("/api/table", json={"bots": ["station"], "mode": "review", "player_id": PLAYER}).json()
    sid = first["session_id"]
    assert first["new_badges"] == []
    told = []
    for _ in range(3):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        told += data["new_badges"]
        while data["view"]["legal"]:
            data = client.post(f"/api/table/{sid}/act", json={"action": "fold"}).json()
            told += data["new_badges"]
    assert [b["name"] for b in told] == ["First hand"]
    assert client.get(f"/api/table/{sid}").json()["new_badges"] == []
    board = {r["key"]: r for r in client.get(f"/api/table/{sid}/badges").json()}
    assert board["first_hand"]["earned"] and not board["clean_ten"]["earned"]

    saved(sid)
    summary = storage.open_store().get(f"players/{PLAYER}/{sid}.json")
    assert summary["measures"]["first_hand"] == 3 and summary["badges"] == ["first_hand"]
    assert summary["result_bb"] == pytest.approx(sum(server._results_bb(server._sessions[sid].table)), abs=0.01)

    server._sessions.clear()  # a restored session doesn't tell its badges again
    assert client.get(f"/api/table/{sid}").json()["new_badges"] == []
    second = client.post("/api/table", json={"bots": ["station"], "player_id": PLAYER}).json()
    assert second["new_badges"] == []  # nor does the player's next session
    assert {r["key"]: r for r in client.get(f"/api/table/{second['session_id']}/badges").json()}["first_hand"]["earned"]
    play_hands(client, second["session_id"], 1)


# ---- progress across sessions ------------------------------------------------------------

def test_progress_lists_earlier_sessions_then_this_one(client):
    store = storage.open_store()
    old = {"session_id": "old-session-0000000000", "saved_at": 1.0, "hands": 20, "decisions": 40,
           "leaks": leaks.summarize([BAD] * 10)}  # saved before the best-move count was kept
    store.put(f"players/{PLAYER}/{old['session_id']}.json", old)
    newer = {**old, "session_id": "newer-session-00000000", "saved_at": 2.0, "decisions": 50, "best_moves": 30,
             "bb_lost": 25.0, "result_bb": -4.5, "leaks": leaks.summarize([BAD] * 5)}
    store.put(f"players/{PLAYER}/{newer['session_id']}.json", newer)
    store.put(f"players/{PLAYER}/empty-session-00000000.json", {**newer, "session_id": "empty-session-00000000", "decisions": 0})

    sid = client.post("/api/table", json={"bots": ["station"], "mode": "review", "player_id": PLAYER}).json()["session_id"]
    empty = client.get(f"/api/table/{sid}/progress").json()
    assert [r["session"] for r in empty["sessions"]] == ["old-sess", "newer-se"]  # nothing decided here yet
    play_hands(client, sid, 6, action="call")
    p = client.get(f"/api/table/{sid}/progress").json()
    first, second, this = p["sessions"]
    assert (first["best_pct"], first["bb_lost_per_decision"], first["result_bb"]) == (None, None, None)
    assert (second["best_pct"], second["bb_lost_per_decision"], second["result_bb"]) == (60.0, 0.5, -4.5)
    decisions = server._sessions[sid].decisions
    assert this["this"] and this["hands"] == 6 and this["decisions"] == len(decisions)
    assert this["best_pct"] == round(100 * sum(d.bb_lost <= leaks.MIN_BB for d in decisions) / len(decisions), 1)
    called = next(h for h in p["habits"] if (h["leak"], h["street"]) == (leaks.CALLED, "preflop"))
    assert called["before"] == round(100 * 15 / 90, 1)  # 15 times in 90 earlier decisions
    mine = sum(1 for d in decisions if leaks.habit(d.hero_move, d.best_move) == leaks.CALLED
               and d.street == "preflop" and d.bb_lost > leaks.MIN_BB)
    assert called["now"] == round(100 * mine / len(decisions), 1)
    assert len(p["habits"]) <= 3
