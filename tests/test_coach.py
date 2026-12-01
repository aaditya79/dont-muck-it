"""Coach checks with a scripted model. No live model calls."""

import asyncio
import re

import pytest

import coach
from poker import spot
from poker.engine import HUMAN, Table
from tests.stub_model import ScriptedModel

READ_ACTIONS = "SELECT move, size, raise_to_bb, ev_bb, hero_chose, bb_lost FROM actions ORDER BY rank"
READ_SPOT = "SELECT equity_pct, pot_odds_pct FROM spot"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(coach, "BACKOFF_SECONDS", (0, 0))


@pytest.fixture
def table():
    t = Table(["bluffer", "tight"], seed=5)
    t.start_hand()
    t.run_bots()
    assert t.actor == HUMAN and t.hand.number == 1
    return t


def good_answer(s: spot.Spot) -> dict:
    """What a careful model would say after READ_ACTIONS and READ_SPOT."""
    best = s.best
    equity = s.con.execute("SELECT equity_pct FROM spot").fetchone()[0]
    return {
        "move": best["move"], "raise_to_bb": best["raise_to_bb"],
        "headline": f"Against these bots, assuming no more betting, the best move is to {spot.describe(best)}.",
        "reasons": [f"It gains {best['ev_bb']} BB compared with folding.", f"You win {equity}% of the time."],
        "cited_rows": ["q1.r1", "q2.r1"],
    }


def run(s, steps, mode="hint", fallback_steps=()):
    models = [ScriptedModel(steps), ScriptedModel(fallback_steps)]
    return asyncio.run(coach.advise(s, mode, models)), models


def test_a_sourced_answer_passes(table):
    s = spot.build(table, samples=500)
    result, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, good_answer(s)])
    assert result.status == "passed" and result.blocked == []
    assert result.advice.move == s.best["move"]
    assert [q.sql for q in result.queries] == [READ_ACTIONS, READ_SPOT]
    system = model.calls[0]["system"]
    assert "about to act" in system and "actions(" in system
    assert "assuming no more betting" in system and "as digits" in system
    assert result.record() == {
        "hand": 1, "street": "preflop", "mode": "hint", "seconds": result.info["seconds"],
        "model_requests": 3, "input_tokens": 0, "output_tokens": 0,
        "status": "passed", "first_draft_blocked": False, "first_draft_reasons": [], "blocked_answers": 0,
        "template": False, "invented_numbers_caught": 0, "spelled_numbers_caught": 0, "wrong_moves_caught": 0,
        "overclaims_caught": 0, "bad_citations_caught": 0, "queries": 2, "refused_queries": 0,
        "sql_errors": 0, "error": None,
    }
    assert "hole_cards(" not in system  # the blocked table isn't in the schema the coach is given


def test_an_invented_number_is_blocked_then_fixed(table):
    s = spot.build(table, samples=500)
    invented = dict(good_answer(s), reasons=["You win 93.7% of the time."], cited_rows=["q1.r1"])
    result, (model, _) = run(s, [READ_ACTIONS, invented, READ_SPOT, good_answer(s)])
    assert result.status == "retried"
    assert [(p.reason, p.detail) for p in result.blocked[0]] == [
        ("invented_number", "The number 93.7 is not in any query result from this turn.")]
    record = result.record()
    assert record["first_draft_blocked"] and record["first_draft_reasons"] == ["invented_number"]
    assert record["invented_numbers_caught"] == 1 and not record["template"]
    assert "93.7 is not in any query result" in model.calls[-1]["input"]  # the retry is told why


def test_a_wrong_move_twice_falls_back_to_the_template(table):
    s = spot.build(table, samples=500)
    worst = max(s.actions, key=lambda a: a["rank"])
    wrong = dict(good_answer(s), move=worst["move"], raise_to_bb=worst["raise_to_bb"])
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, wrong, READ_ACTIONS, wrong])
    assert result.status == "template" and len(result.blocked) == 2
    record = result.record()
    assert record["template"] and record["wrong_moves_caught"] == 2 and record["blocked_answers"] == 2
    assert "assuming no more betting" in result.advice.headline
    assert result.advice.move == s.best["move"] and result.advice.raise_to_bb == s.best["raise_to_bb"]
    assert spot.describe(s.best) in result.advice.headline


def test_the_coach_never_sees_bot_cards(table):
    s = spot.build(table, samples=500)
    everything = [f"SELECT * FROM {name}" for name in spot.TABLES]  # hole_cards included
    sneaky = ["SELECT * FROM query_table('hole_' || 'cards')", "SUMMARIZE hole_cards"]
    result, (model, _) = run(s, [*everything, *sneaky, good_answer(s)])
    refused = [q for q in result.queries if q.refused]
    assert len(refused) == 3 and all(q.rows == [] for q in refused)
    results = "\n".join(c["input"] for c in model.calls)  # every tool result the model was given
    assert "REFUSED: blocked source" in results
    for seat in (1, 2):  # first hand, so no card of theirs has ever been public
        for card in table.hand.hole[seat]:
            assert not re.search(rf"\b{card}\b", results)  # \b: the card Ks is not the class AKs
    assert re.search(rf"\b{table.hand.hole[HUMAN][0]}\b", results)  # our own cards are there


def test_review_mode_grades_the_move(table):
    s = spot.build(table, samples=500)
    worst = max(s.actions, key=lambda a: a["rank"])
    graded = s.grade(worst["move"], int(worst["raise_to_bb"] * 100) if worst["raise_to_bb"] else None)
    assert graded.bb_lost > 0
    answer = dict(good_answer(s), headline=f"That lost {graded.bb_lost} BB.")
    result, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer], mode="review")
    assert result.status == "passed"
    assert "has just moved" in model.calls[0]["system"] and "about to act" not in model.calls[0]["system"]

    fallback = coach.template(s, "review")
    assert fallback.headline == (f"You chose {graded.hero_move}. The best move against these bots, "
                                 f"assuming no more betting, was {graded.best_move}.")
    assert fallback.reasons[0] == f"Your move lost {graded.bb_lost:g} BB."


def test_instructions_change_with_the_spot():
    def system_for(styles, mystery):
        t = Table(styles, seed=8, mystery=mystery)
        t.start_hand()
        t.run_bots()
        while t.actor != HUMAN:
            t.start_hand()
            t.run_bots()
        s = spot.build(t, samples=200)
        _, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, good_answer(s)])
        return model.calls[0]["system"]

    assert "styles are unknown" in system_for(["loose", "station"], mystery=True)
    assert "styles are unknown" not in system_for(["loose", "station"], mystery=False)


def test_model_errors_move_to_the_fallback_model(table):
    s = spot.build(table, samples=500)
    down = [RuntimeError("429 RESOURCE_EXHAUSTED")] * 3
    result, (main, fallback) = run(s, down, fallback_steps=[READ_ACTIONS, READ_SPOT, good_answer(s)])
    assert result.status == "passed" and len(main.calls) == 3 and len(fallback.calls) == 3


def test_everything_down_still_gives_the_best_move(table):
    s = spot.build(table, samples=500)
    down = [RuntimeError("429 RESOURCE_EXHAUSTED")] * 3
    result, _ = run(s, down, fallback_steps=[RuntimeError("503")])
    assert result.status == "template" and "503" in result.error
    assert result.advice.move == s.best["move"]
    # The template's own numbers pass the number check against the tables it read.
    ledger = coach.Ledger(s.con)
    ledger.run("SELECT ev_bb, raise_to_bb FROM actions")
    ledger.run("SELECT equity_pct FROM spot")
    assert coach.flow_guard.unsourced_numbers(result.advice.text(), ledger) == []


def test_a_spelled_out_number_is_blocked_and_every_turn_is_logged(table, tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("COACH_LOG", str(tmp_path / "turns.jsonl"))
    s = spot.build(table, samples=500)
    spelled = dict(good_answer(s), reasons=["You win about sixty percent of the time."])
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, spelled, good_answer(s)])
    assert result.status == "retried"
    run(s, [RuntimeError("down")] * 3, fallback_steps=[RuntimeError("down")])
    first, second = [json.loads(line) for line in (tmp_path / "turns.jsonl").read_text().splitlines()]
    assert first["first_draft_reasons"] == ["spelled_number"] and first["spelled_numbers_caught"] == 1
    assert second["template"] and not second["first_draft_blocked"] and second["refused_queries"] == 0
