"""The Scout: counts from public moves, parallel reads, and reads that change the solver's model. Stubs only."""

import asyncio
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

import app as server
import coach
import scout
from poker import spot
from poker.engine import HUMAN, Table
from tests.stub_model import ScriptedModel


def played(styles, hands, seed=3, mystery=True):
    table = Table(styles, seed=seed, mystery=mystery)
    for _ in range(hands):
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            table.act(HUMAN, "call")
            table.run_bots()
    return table


def test_counts_come_from_public_moves_and_tell_the_styles_apart():
    table = played(["tight", "station"], 120)
    tight, station = scout.stats(table)
    assert (tight["seat"], tight["opponent"], tight["hands"]) == (1, "Seat 2", 120)
    assert set(tight) == {"seat", "opponent", "hands", "played_pct", "raised_pct", "bet_pct", "folded_to_bet_pct",
                          "raised_bet_pct"}
    assert tight["played_pct"] < 35 < 60 < station["played_pct"]  # the station plays most hands
    assert 0 <= tight["folded_to_bet_pct"] <= 100 and 0 <= station["bet_pct"] <= 100
    # Hand-check one count against the move log.
    raised = sum(any(s == 1 and sit.street == 0 and kind == "raise" for s, sit, kind in h.decisions) for h in table.history)
    assert tight["raised_pct"] == round(100 * raised / 120, 1)
    assert scout.stats(Table(["tight"], seed=1))[0]["played_pct"] is None  # nothing seen yet


def test_every_bot_is_read_in_parallel_and_never_from_cards():
    table = played(["tight", "station", "bluffer"], 40)
    running = peak = 0
    models = []

    class Slow(ScriptedModel):
        async def get_response(self, *args, **kwargs):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.02)
            running -= 1
            return await super().get_response(*args, **kwargs)

    def make(name):
        models.append(Slow([{"style": "tight", "reason": "They rarely play."}]))
        return models[-1]

    reads = asyncio.run(scout.scout_table(table, make))
    assert set(reads) == {1, 2, 3} and peak == 3  # three Scout runs at the same moment
    assert reads[1] == {"seat": 1, "style": "tight", "reason": "They rarely play.", "model": coach.FAST_MODEL}
    shown = "\n".join(c["input"] + c["system"] for m in models for c in m.calls)
    assert "played_pct" in shown and "run_sql" not in shown
    for h in table.history:  # no card any bot was ever dealt is in what the Scout saw
        for seat, cards in h.hole.items():
            if seat != HUMAN:
                assert not any(re.search(rf"\b{c}\b", shown) for c in cards)


def test_a_reason_with_a_made_up_number_is_dropped_but_the_read_is_kept():
    table = played(["station"], 20)
    row = scout.stats(table)[0]
    good = {"style": "station", "reason": f"They played {row['played_pct']}% of hands."}
    bad = {"style": "station", "reason": "They called 97.3% of river bets."}
    for answer, reason in ((good, good["reason"]), (bad, None)):
        reads = asyncio.run(scout.scout_table(table, lambda name: ScriptedModel([answer])))
        assert reads[1]["style"] == "station" and reads[1]["reason"] == reason


def test_too_few_hands_or_a_failing_model_means_no_read():
    assert asyncio.run(scout.scout_table(played(["station"], scout.MIN_HANDS - 1), lambda name: ScriptedModel([]))) == {}
    table = played(["station"], 20)
    assert asyncio.run(scout.scout_table(table, lambda name: ScriptedModel([RuntimeError("429")]))) == {}
    nonsense = {"style": "maniac", "reason": "x"}  # not one of the five styles: the output type refuses it
    assert asyncio.run(scout.scout_table(table, lambda name: ScriptedModel([nonsense]))) == {}


def test_a_read_changes_the_style_the_solver_assumes():
    table = played(["station"], 20)
    table.start_hand()
    table.run_bots()
    while table.actor != HUMAN:
        table.start_hand()
        table.run_bots()
    rows = scout.stats(table)
    assumed = spot.build(table, samples=300)
    read = spot.build(table, samples=300, scouting=[{**rows[0], "read": "station"}])
    assert assumed.info.opponents[0].style == "balanced" and read.info.opponents[0].style == "station"
    assert read.info.opponents[0].label == "unknown"  # the player still isn't told a style as fact
    assert read.con.execute("SELECT read, hands FROM scouting").fetchall() == [("station", rows[0]["hands"])]
    # At a normal table the styles are known, so a read is ignored.
    known = played(["station"], 3, mystery=False)
    known.start_hand(), known.run_bots()
    if known.actor == HUMAN:
        assert spot.build(known, samples=200, scouting=[{**rows[0], "read": "tight"}]).info.opponents[0].style == "station"


def test_the_coach_can_cite_scouting_counts():
    import flow_guard
    table = played(["tight", "station"], 60)
    rows = [{**r, "read": "station"} for r in scout.stats(table)]
    con = spot.session_database(table, [], scouting=rows)
    ledger = flow_guard.Ledger(con)
    ledger.run("SELECT * FROM scouting WHERE seat = 2")
    row = ledger.queries[0].rows[0]
    assert row["folded_to_bet_pct"] is not None
    ok = flow_guard.Claim(text=f"Seat 3 has folded to {row['folded_to_bet_pct']}% of bets so far.",
                          value=row["folded_to_bet_pct"], table="scouting", column="folded_to_bet_pct", row_id="q1.r1")
    wrong = flow_guard.Claim(text=f"Seat 3 folds {row['played_pct']}% of the time.", value=row["played_pct"],
                             table="scouting", column="played_pct", row_id="q1.r1")
    assert flow_guard.check_answer(ledger, [ok]).clean
    assert [p.reason for p in flow_guard.check_answer(ledger, [wrong]).problems] == ["wrong_column"]


def test_the_server_scouts_mystery_tables_in_the_background(monkeypatch):
    made = []
    monkeypatch.setattr(coach, "litellm_model", lambda name: made.append(name) or ScriptedModel(
        [{"style": "station", "reason": "They play most hands."}]))
    monkeypatch.setattr(coach, "advise", lambda *a, **k: asyncio.sleep(3600))  # hints aren't under test here
    with TestClient(server.app) as client:
        sid = client.post("/api/table", json={"bots": ["station", "tight"], "mode": "review", "mystery": True}).json()["session_id"]
        s = server._sessions[sid]
        data = {}
        while len(s.table.history) < scout.SCOUT_EVERY or (s.table.hand and not s.table.hand.result):
            data = client.post(f"/api/table/{sid}/deal", json={}).json()
            while data["view"]["legal"]:
                data = client.post(f"/api/table/{sid}/act", json={"action": "fold"}).json()
        deadline = time.time() + 3
        while len(s.reads) < 2:
            assert time.time() < deadline, "the Scout never reported"
            time.sleep(0.01)
        assert len(made) == 2 and {r["style"] for r in s.reads.values()} == {"station"}
        state = client.get(f"/api/table/{sid}").json()
        assert state["reads"] == [{"seat": 1, "style": "Calling Station", "reason": "They play most hands."},
                                  {"seat": 2, "style": "Calling Station", "reason": "They play most hands."}]
        assert all(seat["style"] is None for seat in state["view"]["seats"])  # still a mystery table
        stats = client.get(f"/api/table/{sid}/stats").json()  # and the reads reach the tables
        assert server._scouting(s)[0]["read"] == "station" and stats["hands"] >= scout.SCOUT_EVERY

        # A normal table is never scouted.
        made.clear()
        sid2 = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
        for _ in range(scout.SCOUT_EVERY):
            data = client.post(f"/api/table/{sid2}/deal", json={}).json()
            while data["view"]["legal"]:
                data = client.post(f"/api/table/{sid2}/act", json={"action": "fold"}).json()
        assert made == [] and server._sessions[sid2].reads == {}


def test_the_scout_is_told_each_styles_usual_counts_for_this_table_size():
    heads_up, full = scout.instructions(1), scout.instructions(5)
    assert "a table with 1 bot " in heads_up and "a table with 5 bots " in full
    usual = scout.PROFILES["5"]["station"]
    assert f"- station: played_pct {usual['played_pct']:g}, raised_pct {usual['raised_pct']:g}" in full
    assert f"folded_to_bet_pct {usual['folded_to_bet_pct']:g}, raised_bet_pct {usual['raised_bet_pct']:g}" in full
    # Heads-up everyone plays more hands, which is why one fixed table of numbers would mislead.
    assert scout.PROFILES["1"]["tight"]["played_pct"] > scout.PROFILES["5"]["tight"]["played_pct"] + 15


def test_the_code_yardstick_names_the_nearest_style():
    for n in ("1", "3", "5"):
        for style, usual in scout.PROFILES[n].items():
            assert scout.closest(dict(usual), int(n)) == style
    # Counts that haven't come up yet are left out of the comparison.
    row = dict(scout.PROFILES["3"]["station"], bet_pct=None, raised_bet_pct=None)
    assert scout.closest(row, 3) == "station"
