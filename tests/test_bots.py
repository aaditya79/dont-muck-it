"""The bots can't be beaten by a player who doesn't look at their cards."""

import pytest

from poker import bots
from poker.engine import BIG_BLIND, HUMAN, STARTING_BB, Table

HANDS = 2000


def bb_per_100(style: str, hero_move) -> float:
    """Play 2,000 hands heads-up against one bot, 100 BB deep every hand."""
    table, won = Table([style], seed=7), 0
    for _ in range(HANDS):
        for seat in table.seats:
            seat.stack = STARTING_BB * BIG_BLIND
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            hero_move(table)
            table.run_bots()
        won += table.hand.result["payoffs"][HUMAN]
    return 100 * won / HANDS / BIG_BLIND


def shove(table: Table) -> None:
    legal = table.legal()
    table.act(HUMAN, "raise", legal["max_raise_to"]) if legal["can_raise"] else table.act(HUMAN, "call")


def fold(table: Table) -> None:
    table.act(HUMAN, "fold")  # the table turns this into a check when checking is free


@pytest.mark.parametrize("style", bots.STYLES)
def test_shoving_every_hand_does_not_win(style):
    # Measured: between -500 and -650 BB per 100 hands. The bots notice the shoving within
    # a few hands and start calling with about half of their hands.
    assert bb_per_100(style, shove) < 10


def overbet(after_the_flop_only: bool):
    """Bet or raise five times the pot whenever possible, without looking at the cards."""
    def move(table: Table) -> None:
        legal, view = table.legal(), table.view()
        if not legal["can_raise"] or (after_the_flop_only and view["street"] == "preflop"):
            return table.act(HUMAN, "call")
        to = max(s["bet"] for s in view["seats"]) + legal["to_call"] + 5 * (view["pot"] + legal["to_call"])
        table.act(HUMAN, "raise", max(legal["min_raise_to"], min(legal["max_raise_to"], int(to // 50 * 50))))
    return move


@pytest.mark.parametrize("style", bots.STYLES)
@pytest.mark.parametrize("after_the_flop_only", [False, True])
def test_betting_five_times_the_pot_every_time_does_not_win(style, after_the_flop_only):
    # A single big bet does fold out most hands, as it should against a player who never did it
    # before. Doing it every time loses: measured between -158 and -1,258 BB per 100 hands.
    assert bb_per_100(style, overbet(after_the_flop_only)) < -100


@pytest.mark.parametrize("style", bots.STYLES)
def test_folding_every_hand_loses_about_the_blinds(style):
    # Heads-up the blinds cost 0.75 BB a hand, so 75 BB per 100 hands is the most this can lose.
    # It loses less because the bot folds its small blind with its worst hands, and because some
    # limped pots are checked down and won.
    assert -75 <= bb_per_100(style, fold) <= -25


def test_a_bot_never_calls_an_all_in_with_a_hand_too_weak_to_call():
    # Too weak to call, a bot folds or sometimes raises as a bluff. It can't raise an all-in.
    for style in bots.STYLES.values():
        facing_all_in = bots.Situation(street=3, to_call=9500, pot=10500, raises_this_street=1, can_raise=False)
        assert bots.policy(style, 0.05, facing_all_in) == {"fold": 1.0, "call": 0.0, "raise": 0.0}
        assert bots.policy(style, 0.999, facing_all_in)["call"] == 1.0


def test_big_bets_are_judged_by_who_makes_them():
    shove_into_blinds = dict(street=0, to_call=9900, pot=10050, raises_this_street=1, can_raise=False, opponents=1)
    for style in bots.STYLES.values():
        first_time = bots.strength_needed(style, bots.Situation(**shove_into_blinds))
        often = bots.strength_needed(style, bots.Situation(**shove_into_blinds, shove_rate=0.5))
        always = bots.strength_needed(style, bots.Situation(**shove_into_blinds, shove_rate=1.0))
        assert first_time > often > always
        assert first_time >= 0.80   # a first shove is called by the best fifth of hands at most
        assert always <= 0.60       # a player who always shoves is called by 40% of hands or more
    # A bet of the pot or less is judged as before: by its price only.
    pot_bet = dict(street=2, to_call=1000, pot=2000, raises_this_street=1, can_raise=True)
    tight = bots.STYLES["tight"]
    assert bots.strength_needed(tight, bots.Situation(**pot_bet)) == pytest.approx(0.55 + 0.60 / 3)
    assert bots.strength_needed(tight, bots.Situation(**pot_bet, shove_rate=1.0)) == pytest.approx(0.55 + 0.60 / 3)


def test_the_table_counts_shoves():
    table = Table(["station"], seed=3)
    for _ in range(12):
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            shove(table)
            table.run_bots()
    shoved = sum(1 for h in table.history if any(e.get("all_in") and e["seat"] == HUMAN and e["action"] in ("bet", "raise") for e in h.events))
    assert table.shove_hands[HUMAN] == shoved >= 8
    table.start_hand()
    assert table.shove_rate(HUMAN) == pytest.approx(shoved / (12 + 8))  # 8 earlier hands without a shove are assumed
    assert table.shove_rate(None) == 0.0
