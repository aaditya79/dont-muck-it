"""Coach checks with a scripted model. No live model calls (tests/conftest.py blocks them)."""

import asyncio
import json
import re

import pytest

import coach
from poker import spot
from poker.engine import HUMAN, Table
from tests.stub_model import ScriptedModel
from tests.test_spot import river_spot

READ_ACTIONS = "SELECT * FROM actions ORDER BY rank"  # q1.r1 is the best move
READ_SPOT = "SELECT * FROM spot"                      # q2.r1


@pytest.fixture
def table():
    t = Table(["bluffer", "tight"], seed=5)
    t.start_hand()
    t.run_bots()
    assert t.actor == HUMAN and t.hand.number == 1
    return t


def claim(text, value, table, column, row_id) -> dict:
    return {"text": text, "value": value, "table": table, "column": column, "row_id": row_id}


def gain_claim(s: spot.Spot) -> dict:
    best = s.best
    return claim(f"The move '{spot.describe(best)}' gains {best['ev_bb']} BB compared with folding.",
                 best["ev_bb"], "actions", "ev_bb", "q1.r1")


def equity_claim(s: spot.Spot) -> dict:
    equity = s.con.execute("SELECT equity_pct FROM spot").fetchone()[0]
    return claim(f"You win {equity}% of the time against their range.", equity, "spot", "equity_pct", "q2.r1")


def answer(s: spot.Spot, *claims: dict) -> dict:
    """What a careful model would say after READ_ACTIONS and READ_SPOT."""
    return {"move": s.best["move"], "raise_to_bb": s.best["raise_to_bb"],
            "claims": list(claims) or [gain_claim(s), equity_claim(s)]}


def run(s, steps, mode="hint", other_steps=()):
    """Coach the spot with scripted models: `steps` for the route's first model, `other_steps` for its fallback."""
    first, other = coach.pick_route(s).models
    models = {first: ScriptedModel(steps), other: ScriptedModel(other_steps)}
    result = asyncio.run(coach.advise(s, mode, models.__getitem__))
    return result, (models[first], models[other])


def test_a_sourced_answer_passes(table):
    s = spot.build(table, samples=500)
    result, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed" and result.blocked == []
    assert (result.move, result.raise_to_bb) == (s.best["move"], s.best["raise_to_bb"])
    assert result.headline == f"Best move {coach.ASSUMPTION}: {spot.describe(s.best)}."
    assert [c.column for c in result.claims] == ["ev_bb", "equity_pct"]
    assert [q.sql for q in result.queries] == [READ_ACTIONS, READ_SPOT]
    system = model.calls[0]["system"]
    assert "about to act" in system and "actions(" in system and "assuming no more betting" in system
    assert "only actions.equity_when_called" in system  # the column rules come from the guard's own map
    assert "hole_cards(" not in system                  # the blocked table isn't in the schema the coach is given
    route = coach.pick_route(s)
    assert result.record() == {
        "hand": 1, "street": "preflop", "mode": "hint", "route": route.kind, "gap_bb": route.gap_bb, "quick": False,
        "model": route.models[0], "effort": route.effort, "seconds": result.info["seconds"],
        "model_requests": 3, "input_tokens": 0, "output_tokens": 0, "provider_errors": 0, "rate_limited": 0,
        "request_seconds": result.info["request_seconds"], "queue_seconds": 0, "backoff_seconds": 0,
        "status": "passed", "first_draft_blocked": False, "first_draft_reasons": [], "blocked_answers": 0,
        "template": False, "claims_shown": 2, "invented_numbers_caught": 0, "wrong_columns_caught": 0, "wrong_rows_caught": 0, "uninformative_caught": 0, "blocked_details": [],
        "spelled_numbers_caught": 0, "wrong_moves_caught": 0, "overclaims_caught": 0,
        "bad_citations_caught": 0, "queries": 2, "refused_queries": 0, "sql_errors": 0, "error": None, "memory_note": False,
    }


def test_an_invented_number_is_blocked_then_fixed(table):
    s = spot.build(table, samples=500)
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    result, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer(s, gain_claim(s), invented), answer(s)])
    assert result.status == "retried" and len(result.claims) == 2
    assert {p.reason for p in result.blocked[0]} == {"invented_number"} and result.blocked[0][0].claim == 1
    assert "Claim 2: value 93.7 is not the cell spot.equity_pct" in model.calls[-1]["input"]  # the retry is told why
    record = result.record()
    assert record["first_draft_blocked"] and record["first_draft_reasons"] == ["invented_number"]
    assert record["invented_numbers_caught"] == 1 and not record["template"]


def test_the_live_failure_is_blocked_and_only_verified_claims_are_shown(table):
    """Range equity said as "if they call". The model repeats it, so that claim is dropped."""
    s = spot.build(table, samples=500)
    equity = s.con.execute("SELECT equity_pct FROM spot").fetchone()[0]
    misused = claim(f"If they call, your equity is {equity}%.", equity, "spot", "equity_pct", "q2.r1")
    stubborn = answer(s, gain_claim(s), misused)
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, stubborn, stubborn])
    assert result.status == "trimmed"
    assert [c.text for c in result.claims] == [gain_claim(s)["text"]]
    assert all("If they call" not in c.text for c in result.claims)
    record = result.record()
    assert record["first_draft_reasons"] == ["wrong_column"] and record["wrong_columns_caught"] == 2
    assert record["claims_shown"] == 1 and not record["template"]


def test_a_wrong_move_twice_falls_back_to_the_template(table):
    s = spot.build(table, samples=500)
    worst = max(s.actions, key=lambda a: a["rank"])
    wrong = dict(answer(s), move=worst["move"], raise_to_bb=worst["raise_to_bb"])
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, wrong, wrong])
    assert result.status == "template" and len(result.blocked) == 2
    assert (result.move, result.raise_to_bb) == (s.best["move"], s.best["raise_to_bb"])
    assert spot.describe(s.best) in result.headline and "assuming no more betting" in result.headline
    assert [c.row_id for c in result.claims] == ["code", "code"]
    record = result.record()
    assert record["template"] and record["wrong_moves_caught"] == 2
    assert record["model"] == coach.pick_route(s).models[0] and record["model_requests"] > 0  # blocked twice, but a model did answer


def test_the_coach_never_sees_bot_cards(table):
    s = spot.build(table, samples=500)
    reads = [READ_ACTIONS, "SELECT * FROM spot", "SELECT * FROM equity", "SELECT * FROM hole_cards"]
    sneaky = ["SELECT * FROM query_table('hole_' || 'cards')", "SUMMARIZE hole_cards"]
    result, (model, _) = run(s, [*reads, *sneaky, answer(s, gain_claim(s))])
    assert result.status == "passed"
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
    chosen_row = f"q1.r{worst['rank']}"
    lost = claim(f"Your move lost {graded.bb_lost} BB.", graded.bb_lost, "actions", "bb_lost", chosen_row)
    result, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer(s, lost, equity_claim(s))], mode="review")
    assert result.status == "passed"
    assert result.headline == (f"You chose {graded.hero_move}. The best move {coach.ASSUMPTION}, "
                               f"was {graded.best_move}. Your move was {graded.bb_lost:g} BB worse in expected value.")
    assert "has just moved" in model.calls[0]["system"] and "about to act" not in model.calls[0]["system"]

    s.grade(s.best["move"], int(s.best["raise_to_bb"] * 100) if s.best["raise_to_bb"] else None)
    assert coach.headline(s, "review").startswith("Good move: ")


def test_instructions_change_with_the_spot():
    def system_for(styles, mystery):
        t = Table(styles, seed=8, mystery=mystery)
        t.start_hand()
        t.run_bots()
        while t.actor != HUMAN:
            t.start_hand()
            t.run_bots()
        s = spot.build(t, samples=200)
        _, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
        return model.calls[0]["system"]

    assert "styles are unknown" in system_for(["loose", "station"], mystery=True)
    assert "styles are unknown" not in system_for(["loose", "station"], mystery=False)


# ---- which model answers ---------------------------------------------------------------

def clear_spot() -> spot.Spot:
    # QQ against only JJ, facing a bet: call gains 20 BB and fold gains 0, so the gap is 20 BB.
    return river_spot(("Qs", "Qh"), {"JJ": 1.0})


def close_spot() -> spot.Spot:
    # A bluff where going all in (+10) and betting 5 BB (+9.78) are 0.22 BB apart.
    return river_spot(("3d", "5h"), {"AQo": 1.0}, to_call=0, can_raise=True)


def test_a_clear_spot_goes_to_the_fast_model():
    s = clear_spot()
    assert coach.pick_route(s) == coach.Route("clear", 20.0, (coach.FAST_MODEL, coach.MODEL), None)
    result, (fast, strong) = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed" and strong.calls == []
    assert {c["effort"] for c in fast.calls} == {None}
    assert (result.info["route"], result.info["model"], result.info["effort"]) == ("clear", coach.FAST_MODEL, None)


def test_a_close_spot_goes_to_the_strong_model_with_more_reasoning():
    s = close_spot()
    route = coach.pick_route(s)
    assert route.kind == "close" and route.gap_bb < 1 and route.models == (coach.MODEL, coach.FAST_MODEL)
    result, (strong, fast) = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed" and fast.calls == []
    assert {c["effort"] for c in strong.calls} == {coach.CLOSE_EFFORT} == {"low"}
    record = result.record()
    assert (record["route"], record["model"], record["effort"], record["gap_bb"]) == ("close", coach.MODEL, "low", route.gap_bb)


def test_model_errors_move_to_the_other_model():
    s = close_spot()
    down = [RuntimeError("429 RESOURCE_EXHAUSTED")] * 3
    result, (strong, fast) = run(s, down, other_steps=[READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed" and len(strong.calls) == 3 and len(fast.calls) == 3
    assert {c["effort"] for c in fast.calls} == {None}  # the extra reasoning is only for the strong model
    assert (result.info["model"], result.info["effort"]) == (coach.FAST_MODEL, None)


def test_everything_down_still_gives_the_best_move():
    s = clear_spot()
    result, _ = run(s, [RuntimeError("429 RESOURCE_EXHAUSTED")] * 3, other_steps=[RuntimeError("503")])
    assert result.status == "template" and result.error == "RuntimeError: 503"
    assert result.move == "call" and result.headline.endswith(": call.")
    assert [c.text for c in result.claims] == ["It gains 20 BB compared with folding.",
                                              "You win 100% at showdown against their range."]


def test_the_coach_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("COACH", "off")
    s = clear_spot()
    result, (fast, strong) = run(s, [])
    assert result.status == "template" and fast.calls == strong.calls == []
    assert result.record()["model_requests"] == 0


def test_every_turn_is_logged(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_LOG", str(tmp_path / "turns.jsonl"))
    s = clear_spot()
    spelled = claim("Calling gains twenty BB, which is 20 BB.", 20.0, "actions", "ev_bb", "q1.r1")
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, answer(s, spelled), answer(s)])
    assert result.status == "retried"
    run(s, [RuntimeError("down")] * 3, other_steps=[RuntimeError("down")])
    first, second = [json.loads(line) for line in (tmp_path / "turns.jsonl").read_text().splitlines()]
    assert first["first_draft_reasons"] == ["spelled_number"] and first["spelled_numbers_caught"] == 1
    assert first["model"] == coach.FAST_MODEL and first["route"] == "clear"
    assert second["template"] and not second["first_draft_blocked"] and second["model"] is None


def test_claims_are_shown_without_raw_citations():
    """Sentences the live coach wrote on Dec 2. The chip beside a claim already shows its source."""
    shown = {
        "Folding is less profitable, yielding an expected value of 0 BB (actions.ev_bb, q2.r1).": "Folding is less profitable, yielding an expected value of 0 BB.",
        "Folding is our next best option, which yields an expected value of 0 BB (row q2.r1, actions, ev_bb).": "Folding is our next best option, which yields an expected value of 0 BB.",
        "We only need 9.8% equity to make a profitable call based on spot.pot_odds_pct (row q1.r1).": "We only need 9.8% equity to make a profitable call.",
        "Folding is a worse option, yielding an expected value of 0.0 BB in actions.ev_bb (row q2.r1).": "Folding is a worse option, yielding an expected value of 0.0 BB.",
        "Calling gains 1.62 BB, as shown in actions.ev_bb row q1.r1.": "Calling gains 1.62 BB.",
        # nothing else is touched: numbers, the assumption in brackets, hands and sizes
        "Calling gains 1.62 BB against these bots, assuming no more betting (all in only if it wins by 3 BB or more).":
            "Calling gains 1.62 BB against these bots, assuming no more betting (all in only if it wins by 3 BB or more).",
        "With A9s you win 46.6% of the time (against 2 opponents).": "With A9s you win 46.6% of the time (against 2 opponents).",
        "Raising to 3.5 BB gains 0.24 BB.": "Raising to 3.5 BB gains 0.24 BB.",
    }
    for said, seen in shown.items():
        assert coach.display_text(said) == seen


def test_the_coach_is_told_to_say_you_and_we_is_flagged(table):
    s = spot.build(table, samples=500)
    _, (model, _) = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert 'Never "we", "our" or "us"' in model.calls[0]["system"]
    assert coach.says_we("Our hand beats 91.1% of all possible hands.") and coach.says_we("If we raise, he folds 49.9% of the time.")
    assert not coach.says_we("You win 46.6% of the time.") and not coach.says_we("The house wins; use your stack.")
    assert not any(coach.says_we(c.text) for c in coach.template_claims(s))


def test_the_prompts_name_the_best_move_and_a_question_answers_once_it_has_the_number(table):
    s = spot.build(table, samples=200)
    ctx = coach.CoachContext(s, "hint", coach.Ledger(s.con))
    ask = coach.CoachContext(None, "ask", coach.Ledger(s.con))
    wrap = lambda c: type("Wrapper", (), {"context": c})()  # what the SDK passes: an object with .context
    for text in (coach.instructions(wrap(ctx), None), coach.ask_instructions(ask)):
        assert 'call it "the best move". Never "optimal"' in text
    assert "Once a query returns the numbers the question needs, answer with them." in coach.ask_instructions(ask)
    assert '0 is an answer too' in coach.ask_instructions(ask)


# ---- model slots --------------------------------------------------------------------------

def _slot_order(*tickets, size=1):
    """Fill the slots, queue `tickets` in order, free one slot at a time; return the order they got in."""
    async def go():
        slots, got = coach.Slots(size), []
        for _ in range(size):
            await slots.acquire(coach.Ticket())

        async def wait(name, t):
            try:
                await slots.acquire(t)
                got.append(name)
            except coach.CoachDropped:
                got.append(f"{name} dropped")
        tasks = [asyncio.create_task(wait(name, t)) for name, t in tickets]
        await asyncio.sleep(0)
        return slots, got, tasks
    return go


def test_a_free_slot_goes_to_the_current_move_then_questions_then_film_studies():
    async def go():
        slots, got, tasks = await _slot_order(("film", coach.Ticket(2)), ("question", coach.Ticket(1)),
                                              ("review", coach.Ticket(0)), ("hint", coach.Ticket(0)))()
        for _ in tasks:
            slots.release(); await asyncio.sleep(0)
        await asyncio.gather(*tasks)
        return got
    assert asyncio.run(go()) == ["review", "hint", "question", "film"]  # equal priority: first come, first served


def test_a_queued_run_for_an_earlier_move_is_dropped_but_a_running_one_finishes():
    async def go():
        old, new = coach.Ticket(0), coach.Ticket(0)
        slots, got, tasks = await _slot_order(("old review", old), ("new review", new))()
        coach.Slots.drop(slots, old); await asyncio.sleep(0)
        slots.release(); await asyncio.gather(*tasks)
        running = coach.Ticket(0); slots2 = coach.Slots(1)
        await slots2.acquire(running); slots2.drop(running)  # already holding a slot: nothing happens to it
        return got, slots.free, slots2.free
    got, free, free2 = asyncio.run(go())
    assert got == ["old review dropped", "new review"] and free == 0 and free2 == 0


def test_a_stale_run_still_takes_a_slot_nobody_is_waiting_for():
    async def go():
        slots, t = coach.Slots(1), coach.Ticket(0)
        t.stale = True
        await slots.acquire(t)  # free: no reason to skip it
        late = coach.Ticket(0); late.stale = True
        try:
            await slots.acquire(late)
        except coach.CoachDropped:
            return "dropped", slots.free
    assert asyncio.run(go()) == ("dropped", 0)


def test_a_run_cancelled_as_it_is_handed_a_slot_passes_the_slot_on():
    async def go():
        slots = coach.Slots(1)
        await slots.acquire(coach.Ticket())
        a, b = coach.Ticket(0), coach.Ticket(0)
        ta, tb = asyncio.create_task(slots.acquire(a)), asyncio.create_task(slots.acquire(b))
        await asyncio.sleep(0)
        slots.release()  # a is handed the slot...
        ta.cancel()      # ...and cancelled before it runs: b must get it
        await asyncio.gather(ta, return_exceptions=True)
        await asyncio.wait_for(tb, 1)
        return slots.free
    assert asyncio.run(go()) == 0


class SlowModel(ScriptedModel):
    """The stronger model on a slow day: every request takes longer than the wait allows."""

    async def get_response(self, *args, **kwargs):
        await asyncio.sleep(5)
        return await super().get_response(*args, **kwargs)


def test_a_slow_close_spot_is_answered_quickly_by_the_fast_model(monkeypatch):
    monkeypatch.setattr(coach, "SLOW_SECONDS", 0.3)
    s = close_spot()
    slow, fast = SlowModel([READ_ACTIONS, READ_SPOT, answer(s)]), ScriptedModel([READ_ACTIONS, READ_SPOT, answer(s)])
    models = {coach.MODEL: slow, coach.FAST_MODEL: fast}
    result = asyncio.run(coach.advise(s, "hint", models.__getitem__))
    assert result.status == "passed" and result.info["quick"] is True
    assert (result.info["model"], result.info["effort"]) == (coach.FAST_MODEL, None)
    assert slow.calls == [] and len(fast.calls) == 3                  # cancelled inside its first request
    assert [q.sql for q in result.queries] == [READ_ACTIONS, READ_SPOT]  # only the quick run's rows can be cited
    assert result.record()["quick"] is True


def test_the_quick_answer_is_still_checked_by_the_guard(monkeypatch):
    monkeypatch.setattr(coach, "SLOW_SECONDS", 0.3)
    s = close_spot()
    made_up = answer(s, {"text": "Betting gains 999 BB.", "value": 999, "table": "spot", "column": "ev_bb", "row_id": "q1.r1"})
    models = {coach.MODEL: SlowModel([READ_SPOT]), coach.FAST_MODEL: ScriptedModel([READ_SPOT, made_up, READ_SPOT, made_up])}
    result = asyncio.run(coach.advise(s, "review", models.__getitem__))
    assert result.info["quick"] is True and result.status == "template" and len(result.blocked) == 2
    assert all("999" not in c.text for c in result.claims)


def test_a_clear_spot_and_a_quick_close_spot_never_wait_on_the_clock(monkeypatch):
    monkeypatch.setattr(coach, "SLOW_SECONDS", 0.3)
    s = clear_spot()  # already on the fast model: no clock, nothing to fall back to
    result, _ = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed" and result.info["quick"] is False


def test_cancelled_slow_runs_give_back_every_model_slot(monkeypatch):
    # 30 close spots at once on a slow day: each is cancelled (running, or still queued for a slot) and
    # re-run on the fast model. Afterwards all 3 slots must be free and nothing left waiting.
    monkeypatch.setattr(coach, "SLOW_SECONDS", 0.2)
    s = close_spot()

    def models(name):
        steps = [READ_ACTIONS, READ_SPOT, answer(s)]
        return SlowModel(steps) if name == coach.MODEL else ScriptedModel(steps)

    async def many():
        return await asyncio.gather(*(coach.advise(s, "hint", models) for _ in range(30)))

    results = asyncio.run(many())
    assert all(r.status == "passed" and r.info["quick"] for r in results)
    assert coach._slots.free == 3 and not any(t.waiter and not t.waiter.done() for *_, t in coach._slots.queue)


def test_template_claims_say_equity_is_at_showdown_against_their_range(table):
    """Code's own claims for spot.equity_pct use the same wording the prompt asks of the model, so neither reads
    as the price meter's number ("Your share if you call")."""
    s = spot.build(table, samples=500)
    texts = [c.text for c in coach.template_claims(s) if c.column == "equity_pct"]
    assert texts and all("at showdown against their range" in t for t in texts), texts
    assert "at showdown against their range" in coach.VOICE
