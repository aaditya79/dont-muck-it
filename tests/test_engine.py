"""Engine checks: many random hands at every table size, with no model calls."""

import random

import pytest

from poker import bots
from poker.engine import BIG_BLIND, HUMAN, STARTING_BB, Table
from poker.strength import board_strength_table, hand_class, preflop_strength, strength

ALL = list(bots.STYLES)


def play_random_hand(table: Table, rng: random.Random) -> None:
    table.start_hand()
    table.run_bots()
    while table.actor == HUMAN:
        lg = table.legal()
        pick = rng.random()
        if lg["can_raise"] and pick < 0.2:
            table.act(HUMAN, "raise", rng.randint(lg["min_raise_to"], lg["max_raise_to"]))
        elif lg["can_fold"] and pick < 0.4:
            table.act(HUMAN, "fold")
        else:
            table.act(HUMAN, "call")
        table.run_bots()
    assert table.hand.result is not None


@pytest.mark.parametrize("n_bots", [1, 2, 3, 4, 5])
def test_chips_are_conserved(n_bots):
    rng = random.Random(n_bots)
    table = Table([ALL[i % len(ALL)] for i in range(n_bots)], seed=n_bots)
    for _ in range(150):
        play_random_hand(table, rng)
        assert sum(table.hand.result["payoffs"].values()) == 0
        # rebuys happen before the deal, so compare with the stacks the hand started with
        assert sum(s.stack for s in table.seats) == sum(table.hand.start_stacks.values())
        for s in table.seats:
            assert s.stack >= 0


def test_seeded_tables_repeat():
    a, b = Table(["tight", "bluffer"], seed=7), Table(["tight", "bluffer"], seed=7)
    for _ in range(20):
        play_random_hand(a, random.Random(1))
        play_random_hand(b, random.Random(1))
        assert a.hand.hole == b.hand.hole and a.hand.board == b.hand.board
        assert a.hand.result["payoffs"] == b.hand.result["payoffs"]


def test_view_never_shows_live_bot_cards():
    table = Table(["tight", "loose", "station"], seed=3)
    for _ in range(50):
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            view = table.view()
            for seat in view["seats"]:
                if seat["seat"] != HUMAN:
                    assert seat["cards"] is None
            table.act(HUMAN, "call")
            table.run_bots()


def test_button_moves_and_positions():
    table = Table(["tight", "loose"], seed=1)
    table.start_hand()
    first = table.button
    assert sorted(table.hand.positions.values()) == ["BB", "BTN", "SB"]
    table.run_bots()
    while table.actor == HUMAN:
        table.act(HUMAN, "fold")
        table.run_bots()
    table.start_hand()
    assert table.button == (first + 1) % 3


def test_heads_up_button_posts_small_blind():
    table = Table(["balanced"], seed=2)
    table.start_hand()
    btn = table.button
    assert table.hand.positions[btn] == "BTN"
    assert table.actor == btn  # the button acts first preflop heads-up


def test_bust_player_rebuys():
    table = Table(["bluffer"], seed=5)
    table.seats[HUMAN].stack = 0
    table.start_hand()
    assert table.seats[HUMAN].rebuys == 1
    assert table.hand.start_stacks[HUMAN] == STARTING_BB * BIG_BLIND


def test_strength_tables():
    assert hand_class("Ah", "Kh") == "AKs" and hand_class("9c", "Td") == "T9o"
    assert preflop_strength("As", "Ad") == 1.0
    assert preflop_strength("7c", "2d") < 0.05
    board = ("Ah", "Kd", "7c")
    assert len(board_strength_table(board)) == 1176  # C(49, 2)
    assert strength(("As", "Ac"), board) > strength(("Qs", "Jd"), board) > strength(("3s", "2d"), board)


def test_policy_never_folds_for_free():
    for style in bots.STYLES.values():
        for s in (0.0, 0.3, 0.9):
            dist = bots.policy(style, s, bots.Situation(1, 0, 400, 0, True))
            assert dist["fold"] == 0
            assert abs(sum(dist.values()) - 1) < 1e-6


def test_a_showdown_result_names_each_shown_hand():
    from poker.strength import made_hand
    assert made_hand(["Ah", "Kd"], ["As", "7c", "2d", "9h", "Js"]) == "a pair"
    assert made_hand(["Ah", "Kh"], ["2h", "7h", "9h", "Jc", "Js"]) == "a flush"
    assert made_hand(["3c", "4d"], ["As", "7c", "2d", "9h", "Js"]) == "high card"


def test_a_challenge_table_deals_the_same_cards_whatever_the_player_does():
    """Same deal seed, different heroes (one folds, one calls, one raises all in): every hand has the
    same hole cards for every seat, the same deck order behind them, the same button and 100 BB stacks."""
    def play(hero, restart_at=None):
        table, seen = Table(["bluffer", "station", "loose"], deal_seed=99), []
        for n in range(1, 13):
            if n == restart_at:  # a server restart in the middle: restored from the saved snapshot
                table = Table.restore(table.snapshot())
            hand = table.start_hand()
            seen.append((hand.button, dict(hand.hole), tuple(table.deck), tuple(hand.start_stacks.values())))
            table.run_bots()
            while table.actor == HUMAN:
                legal = table.legal()
                if hero == "raise" and legal["can_raise"]:
                    table.act(HUMAN, "raise", legal["max_raise_to"])
                elif hero == "fold" and legal["to_call"]:
                    table.act(HUMAN, "fold")
                else:
                    table.act(HUMAN, "call" if legal["to_call"] else "check")
                table.run_bots()
            assert hand.result
        return seen, [h.result["payoffs"][HUMAN] for h in table.history]

    (fold, fold_won), (call, call_won), (shove, shove_won) = play("fold"), play("call"), play("raise")
    assert fold == call == shove
    assert all(stacks == (10000,) * 4 for _, _, _, stacks in fold)
    assert len({tuple(fold_won), tuple(call_won), tuple(shove_won)}) == 3  # the play did differ
    assert play("call", restart_at=7)[0] == call      # and a restore mid-challenge keeps the deals
    assert play("call") == (call, call_won)            # the same hero repeats exactly, bots included
    other = Table(["bluffer", "station", "loose"], deal_seed=100)
    assert dict(other.start_hand().hole) != fold[0][1]


def test_a_second_bot_of_a_style_is_numbered_in_order():
    from poker.engine import bot_names
    assert [s.name for s in Table(["station", "tight", "station", "station"]).seats[1:]] == \
        ["Station Sam", "Nit Nick", "Station Sam 2", "Station Sam 3"]
    assert bot_names(["station", "station"], mystery=True) == ["Seat 2", "Seat 3"]


def test_a_restored_table_deals_an_unfinished_hand_again_exactly():
    """The table is saved between hands. If the server restarts mid-hand, the restored table deals that hand again:
    with the session's seed it gets the same cards and the bots make the same moves, so a restore can't re-deal it."""
    from poker.engine import Table
    first = Table(["station", "bluffer", "tight"])
    for _ in range(3):  # a few finished hands, then the save
        first.start_hand()
        while first.actor is not None:
            first.act(HUMAN, "fold") if first.actor == HUMAN else first.bot_move()
    saved = first.snapshot()
    first.start_hand()
    events = []
    while first.actor is not None and first.actor != HUMAN:
        events.append(first.bot_move())
    again = Table.restore(saved)
    again.start_hand()
    replay = []
    while again.actor is not None and again.actor != HUMAN:
        replay.append(again.bot_move())
    assert again.view()["seats"][HUMAN]["cards"] == first.view()["seats"][HUMAN]["cards"]
    assert again.hand.hole == first.hand.hole and replay == events
