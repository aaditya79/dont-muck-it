"""The gold set replays exactly, and the three eval arms count the right things. Scripted models only."""

import asyncio
import copy
import subprocess
import sys

import pytest

import coach
from evals import gold, run
from poker import spot
from tests.stub_model import ScriptedModel
from tests.test_coach import READ_ACTIONS, READ_SPOT, answer, claim

GOLD = gold.load()


def test_the_set_is_what_was_asked_for():
    assert len(GOLD) == 60 and len({g["id"] for g in GOLD}) == 60
    assert all(g["expect"]["gap_bb"] >= gold.MIN_GAP_BB for g in GOLD)
    assert {len(g["bots"]) for g in GOLD} == {1, 2, 3, 4, 5}
    assert {g["expect"]["best_kind"] for g in GOLD} == {"fold", "check", "call", "raise", "all in"}
    # Session-dependent state is stored with each spot, and most spots do depend on it.
    assert all({"shove_hands", "hero_shove_rate", "stacks"} <= set(g["expect"]) for g in GOLD)
    assert sum(g["expect"]["hero_shove_rate"] > 0 for g in GOLD) >= 30


@pytest.mark.parametrize("g", GOLD[::6], ids=lambda g: g["id"])
def test_a_gold_spot_replays_to_the_same_spot(g):
    table, s = gold.solve(g)  # raises gold.Changed if anything differs
    assert list(table.shove_hands) == g["expect"]["shove_hands"]
    assert spot.describe(s.best) == g["expect"]["best_move"] and s.gap_bb >= gold.MIN_GAP_BB
    again = spot.Spot(s.info, seed=gold.SECOND_SEED)  # the same best move under a second seed
    assert spot.describe(again.best) == g["expect"]["best_move"]


def test_every_gold_spot_replays_its_session():
    for g in GOLD:  # no solving here, so all 60 take about a second
        table = gold.replay(g)
        e = g["expect"]
        assert (table.hand.number, list(table.hand.hole[0]), list(table.shove_hands)) == (e["hand"], e["hero"], e["shove_hands"])
        assert [seat.stack for seat in table.seats] == e["stacks"]


def test_a_changed_spot_is_noticed():
    g = copy.deepcopy(next(g for g in GOLD if g["expect"]["shove_hands"][0] > 0))
    g["expect"]["shove_hands"][0] -= 1  # as if the bots had counted differently
    with pytest.raises(gold.Changed, match="shove_hands"):
        gold.solve(g)
    g = copy.deepcopy(GOLD[0])
    g["expect"]["best_move"] = "something else"
    with pytest.raises(gold.Changed, match="best_move"):
        gold.solve(g)


# ---- the arms --------------------------------------------------------------------------

SPOT = GOLD[0]


def models(*scripts):
    made = [ScriptedModel(steps) for steps in scripts]
    queue = list(made)
    return made, lambda name: queue.pop(0)


def solved():
    return gold.solve(SPOT)


def wrong_pick(s):
    worst = max(s.actions, key=lambda a: a["rank"])
    return {"move": worst["move"], "raise_to_bb": worst["raise_to_bb"]}


def test_alone_sees_words_and_no_tables():
    table, s = solved()
    right = {"move": s.best["move"], "raise_to_bb": s.best["raise_to_bb"],
             "reasons": [f"The pot is {spot.bb(s.info.pot)} BB.", "You win 61.5% of the time here."]}
    made, make = models([right], [{**wrong_pick(s), "reasons": ["It feels right."]}])
    first, second = asyncio.run(run.run_arm("alone", [SPOT, SPOT], make, "some-model"))
    assert first["wrong_move"] is False and first["unsourced_numbers"] == 1 and first["answers_with_unsourced_numbers"]
    assert second["wrong_move"] is True and second["unsourced_numbers"] == 0
    shown = made[0].calls[0]["input"]
    assert " ".join(s.info.hero) in shown and "Your legal moves: " in shown
    assert str(s.best["ev_bb"]) not in shown and "ev_bb" not in shown and "run_sql" not in made[0].calls[0]["system"]
    for seat, cards in table.hand.hole.items():
        if seat:
            assert not any(f" {card}" in shown for card in cards if card not in s.info.board)
    summary = run.summarize("alone", [first, second])
    assert summary["wrong_move_rate"] == "1/2 (50%)" and summary["answers_with_unsourced_numbers"] == "1/2 (50%)"
    assert summary["wrong_move_by_best_kind"] == {SPOT["expect"]["best_kind"]: "1/2 (50%)"}


def test_text2sql_counts_what_the_guard_would_have_blocked_but_does_not_block():
    _, s = solved()
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    bad = {**answer(s, invented), **wrong_pick(s)}
    made, make = models([READ_ACTIONS, READ_SPOT, answer(s)], [READ_ACTIONS, READ_SPOT, bad])
    good, wrong = asyncio.run(run.run_arm("text2sql", [SPOT, SPOT], make, "some-model"))
    assert (good["wrong_move"], good["would_be_blocked"], good["claims_that_fail"]) == (False, False, 0)
    assert wrong["wrong_move"] and wrong["would_be_blocked"] and wrong["move"] == bad["move"]  # the wrong move got through
    assert wrong["reasons"] == {"wrong_move": 1, "invented_number": 1} and wrong["claims_that_fail"] == 1
    assert len(made[1].calls) == 3  # no retry: nothing told the model it was wrong
    summary = run.summarize("text2sql", [good, wrong])
    assert summary["wrong_move_rate"] == "1/2 (50%)" and summary["answers_the_guard_would_block"] == "1/2 (50%)"
    assert summary["reasons"] == {"wrong_move": 1, "invented_number": 1}


def test_full_never_shows_a_wrong_move_and_reports_what_it_blocked():
    _, s = solved()
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    bad = {**answer(s), **wrong_pick(s)}
    scripts = {  # by model name, so the route's fallback model is never needed
        "clean": [READ_ACTIONS, READ_SPOT, answer(s)],
        "retry": [READ_ACTIONS, READ_SPOT, answer(s, invented), answer(s)],
        "stuck": [READ_ACTIONS, READ_SPOT, bad, bad],
    }
    records = []
    for steps in scripts.values():
        model = ScriptedModel(steps)
        records += asyncio.run(run.run_arm("full", [SPOT], lambda name: model))
    assert [r["status"] for r in records] == ["passed", "retried", "template"]
    assert not any(r["wrong_move"] for r in records)
    summary = run.summarize("full", records)
    assert summary["wrong_moves_shown"] == "0/3 (0%)" and summary["first_draft_block_rate"] == "2/3 (67%)"
    assert summary["first_draft_reasons"] == {"invented_number": 1, "wrong_move": 1}
    assert summary["template_fallback_rate"] == "1/3 (33%)"
    assert (summary["invented_numbers_caught"], summary["wrong_moves_caught"]) == (1, 2)
    assert "wrong_move_rate" not in summary  # not compared: it is 0 by construction


def test_a_model_failure_is_recorded_not_raised():
    made, make = models([RuntimeError("429")] * 3)
    (record,) = asyncio.run(run.run_arm("alone", [SPOT], make, "some-model"))
    assert record["answered"] is False and record["error"].startswith("RuntimeError: 429")
    assert run.summarize("alone", [record])["answered"] == 0


def test_the_runner_calls_nothing_without_live():
    out = subprocess.run([sys.executable, "evals/run.py", "--limit", "5"], capture_output=True, text=True, check=True).stdout
    assert "5 gold spots x 3 arm(s) = 15 coach runs" in out and "Nothing was called" in out
