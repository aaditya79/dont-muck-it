"""Spot builder checks. Each expected number is worked out by hand in a comment.

Most spots here are built by hand with a known opponent range, so the right
answer doesn't depend on the range model or on luck in the sampling.
"""

import random

import pytest

from poker import bots, spot
from poker.engine import BIG_BLIND, HUMAN, Table
from poker.spot import Opponent, Spot, SpotInfo, hero_winnings, modeled_range, uniform_range
from poker.strength import hand_class, strength

BOARD = ("Kc", "8d", "4s", "2h", "7c")  # no flush or straight is possible with QQ, JJ, AA or AQ


def combos(cls: str, dead: set[str]) -> list[tuple[str, str]]:
    return [h for h in uniform_range(dead) if hand_class(*h) == cls]


def river_spot(hero, shares: dict[str, float], to_call=1000, can_raise=False, style="tight") -> Spot:
    """Heads-up on the river. Each player put in 5 BB earlier, then the bot bet `to_call` chips.

    `shares` gives the bot's range: hand class -> share of the range.
    """
    dead = set(hero) | set(BOARD)
    rng = {h: share / len(combos(cls, dead)) for cls, share in shares.items() for h in combos(cls, dead)}
    bot = Opponent(seat=1, name="Bot", style=style, label=style, position="BB",
                   stack=9500 - to_call, bet=to_call, paid=500 + to_call, range=rng)
    return Spot(SpotInfo(
        hand=1, street=3, board=BOARD, hero=hero, position="BTN", stack=9500, bet=0, paid=500,
        to_call=to_call, min_raise_to=max(2 * to_call, 100) if can_raise else None,
        max_raise_to=9500 if can_raise else None, raises_this_street=1 if to_call else 0,
        opponents=[bot],
    ))


def action(s: Spot, move: str, size: str | None = None) -> dict:
    return next(a for a in s.actions if a["move"] == move and a["size"] == size)


def test_drawing_dead_folds():
    # QQ against a range of only AA can never win. Pot is 5 + 5 + 10 = 20 BB, calling costs 10 BB.
    # Call = 0% x 30 - 10 = -10 BB. Fold = 0. So fold is best and calling loses exactly 10 BB.
    s = river_spot(("Qs", "Qh"), {"AA": 1.0})
    row = s.con.execute("SELECT pot_bb, to_call_bb, pot_odds_pct, equity_pct FROM spot").fetchone()
    assert row == (20.0, 10.0, 33.3, 0.0)  # pot odds: 10 / (20 + 10)
    assert action(s, "call")["ev_bb"] == -10.0
    assert action(s, "call")["equity_when_called"] == 0.0 and action(s, "fold")["equity_when_called"] is None
    assert s.best["move"] == "fold"
    assert s.grade("call").bb_lost == 10.0


def test_the_nuts_never_folds():
    # QQ against only JJ always wins. Call = 100% x 30 - 10 = +20 BB, so folding throws away 20 BB.
    s = river_spot(("Qs", "Qh"), {"JJ": 1.0})
    assert s.con.execute("SELECT equity_pct FROM equity").fetchone()[0] == 100.0
    assert action(s, "call")["ev_bb"] == 20.0
    assert s.best["move"] == "call"
    graded = s.grade("fold")
    assert graded.bb_lost == 20.0 and graded.best_move == "call" and graded.hero_move == "fold"


@pytest.mark.parametrize("ahead, expected_ev, best", [
    (0.25, -2.5, "fold"),   # 25% x 30 - 10 = -2.5 BB: below the 33.3% the pot odds need
    (0.75, 12.5, "call"),   # 75% x 30 - 10 = +12.5 BB
])
def test_pot_odds_decide_a_call(ahead, expected_ev, best):
    s = river_spot(("Qs", "Qh"), {"JJ": ahead, "AA": 1 - ahead})
    equity = s.con.execute("SELECT equity_pct FROM spot").fetchone()[0]
    assert equity == pytest.approx(100 * ahead, abs=2.5)       # sampled: 4,000 deals
    assert action(s, "call")["ev_bb"] == pytest.approx(expected_ev, abs=0.75)
    assert s.best["move"] == best


def test_bluff_works_when_the_bot_folds():
    # We hold nothing (king high from the board). The tight bot holds AQ: ace high, which wins
    # a showdown but is far below the 0.55 strength it needs to call any bet.
    # With a hand that weak it folds unless it bluff-raises: fold chance = 1 - 0.03 / 2 = 98.5%.
    # It can't raise an all-in, so it always folds to one.
    # The pot is 10 BB and we can never win at showdown, so:
    #   check          = 0
    #   bet 5 BB       = 0.985 x 10 - 0.015 x 5  = +9.78 BB
    #   bet 10 BB      = 0.985 x 10 - 0.015 x 10 = +9.70 BB
    #   all in (95 BB) = 1.0 x 10                 = +10 BB
    assert strength(("Ah", "Qd"), BOARD) < 0.55
    s = river_spot(("3d", "5h"), {"AQo": 1.0}, to_call=0, can_raise=True)
    assert [r[0] for r in s.con.execute("SELECT fold_pct FROM fold_chance").fetchall()] == [98.5, 98.5, 100.0]
    assert action(s, "check")["ev_bb"] == 0.0
    assert action(s, "raise", "half pot")["ev_bb"] == pytest.approx(9.78, abs=0.1)
    assert action(s, "raise", "pot")["ev_bb"] == pytest.approx(9.70, abs=0.15)
    assert action(s, "raise", "all in")["ev_bb"] == 10.0
    # All in has the top number, but only by 0.22 BB, so the margin rule recommends the 5 BB bet.
    assert spot.describe(s.best) == "bet 5 BB" and action(s, "raise", "all in")["rank"] == 2
    assert not s.is_best("check") and not s.is_best("raise", 95.0) and s.is_best("raise", 5.0)
    assert s.grade("check").bb_lost == pytest.approx(9.78, abs=0.1)
    assert s.grade("raise", 9500).bb_lost == 0.0  # the all in is not the recommendation, and not a mistake


def test_equity_when_called_is_not_equity_against_the_whole_range():
    # We hold QQ and bet the river. The tight bot's range is half AA (beats us, never folds)
    # and half AQ (loses to us, folds 98.5% of the time).
    # Against the whole range we win 50%. But when the bot stays in it is nearly always AA:
    #   P(AQ and stays) = 0.5 x 0.015 = 0.0075,  P(AA and stays) = 0.5
    #   chance to win when called = 0.0075 / 0.5075 = 1.5%
    s = river_spot(("Qs", "Qh"), {"AA": 0.5, "AQo": 0.5}, to_call=0, can_raise=True)
    assert s.con.execute("SELECT equity_pct FROM spot").fetchone()[0] == pytest.approx(50, abs=2.5)
    assert action(s, "check")["equity_when_called"] == pytest.approx(50, abs=2.5)  # nobody can fold to a check
    for size in ("half pot", "pot"):
        assert action(s, "raise", size)["equity_when_called"] == pytest.approx(1.5, abs=1.0)
    # AQ can't bluff-raise an all-in, so only AA stays in.
    assert action(s, "raise", "all in")["equity_when_called"] == 0.0
    # Betting 5 BB: 0.4925 x 10 (AQ folds) + 0.0075 x 15 (AQ stays, we win) - 0.5 x 5 (AA) = +2.54 BB.
    # Checking: 50% x 10 = +5 BB. The bet only folds out the hands we beat, so check is best.
    assert action(s, "raise", "half pot")["ev_bb"] == pytest.approx(2.54, abs=0.4)
    assert s.best["move"] == "check" and s.gap_bb == pytest.approx(2.46, abs=0.6)


def test_bluff_fails_against_a_hand_that_calls():
    # Same bluff, but the bot holds AA and never folds: every bet is just lost.
    s = river_spot(("3d", "5h"), {"AA": 1.0}, to_call=0, can_raise=True)
    assert [r[0] for r in s.con.execute("SELECT fold_pct FROM fold_chance").fetchall()] == [0.0] * 3
    assert s.best["move"] == "check"
    assert action(s, "raise", "pot")["ev_bb"] == -10.0


def test_a_new_raise_size_gets_scored():
    s = river_spot(("3d", "5h"), {"AA": 1.0}, to_call=0, can_raise=True)
    graded = s.grade("raise", 700)  # not one of the listed sizes: 7 BB lost for sure
    assert graded.hero_move == "bet 7 BB" and graded.bb_lost == 7.0  # nobody had bet: a bet, not a raise
    row = s.con.execute("SELECT size, ev_bb, bb_lost FROM actions WHERE hero_chose").fetchone()
    assert row == ("yours", -7.0, 7.0)


def test_side_pots():
    # A is all in for 50 with the best hand, we have 100 in with the second best, B has 100 in.
    # Main pot 3 x 50 = 150 goes to A. Side pot 50 + 50 = 100 goes to us.
    assert hero_winnings(100, 2, [(50, 1), (100, 3)]) == 100
    # A tie with B for a 200 pot: half each.
    assert hero_winnings(100, 2, [(100, 2)]) == 100
    # B folded after putting in 100, we bet 300: we get our 300 back plus B's 100.
    assert hero_winnings(300, 9, [(100, None)]) == 400
    # We are all in for 50 and win: we collect 50 from each of two players who put in more.
    assert hero_winnings(50, 1, [(200, 2), (120, None)]) == 150


@pytest.mark.parametrize("hero, known", [
    (("As", "Ad"), 85.2), (("Ah", "Kh"), 67.0), (("7c", "2d"), 34.6),
])
def test_preflop_equity_matches_published_numbers(hero, known):
    """All-in equity against a random hand, from standard preflop tables."""
    bot = Opponent(1, "Bot", "balanced", "balanced", "BB", 9900, 100, 100, uniform_range(set(hero)))
    s = Spot(SpotInfo(1, 0, (), hero, "BTN", 9950, 50, 50, 50, 200, 10000, 0, [bot]))
    assert s.con.execute("SELECT equity_pct FROM spot").fetchone()[0] == pytest.approx(known, abs=2.0)


def test_a_raise_narrows_the_range():
    # A tight bot that opens always raises AA, and raises 72o only as a rare bluff (0.03 / 2 = 1.5%,
    # lifted to the 2% floor). So after a raise each AA combo is 1 / 0.02 = 50 times as likely.
    opened = [(bots.Situation(0, 50, 150, 0, True), "raise")]
    rng = modeled_range("tight", {"Qs", "Qh"}, (), opened)
    assert rng[("Ac", "Ad")] / rng[("2c", "7d")] == pytest.approx(50)
    assert sum(rng.values()) == pytest.approx(1)


def play_to_human_turn(table: Table) -> None:
    table.start_hand()
    table.run_bots()
    while table.actor != HUMAN:
        table.start_hand()
        table.run_bots()


def test_bot_cards_never_change_the_numbers():
    table = Table(["tight", "bluffer", "station"], seed=11)
    play_to_human_turn(table)
    before = spot.build(table)
    used = set(table.hand.hole[HUMAN]) | set(table.hand.board)
    for seat in (1, 2, 3):  # give every bot different cards and solve again
        table.hand.hole[seat] = next(h for h in uniform_range(used) if h != table.hand.hole[seat])
        used |= set(table.hand.hole[seat])
    after = spot.build(table)
    for name in set(spot.TABLES) - {"hole_cards"}:
        query = f"SELECT * FROM {name}"
        assert before.con.execute(query).fetchall() == after.con.execute(query).fetchall(), name
    assert before.con.execute("SELECT * FROM hole_cards").fetchall() != \
        after.con.execute("SELECT * FROM hole_cards").fetchall()


@pytest.mark.parametrize("n_bots", [1, 3, 5])
def test_live_tables_always_have_a_legal_best_move(n_bots):
    table = Table(list(bots.STYLES)[:n_bots], seed=20 + n_bots, mystery=n_bots == 3)
    decisions = []
    for _ in range(12):
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            s = spot.build(table, decisions, samples=500)
            ranked = sorted(s.actions, key=lambda a: a["rank"])
            assert [a["rank"] for a in ranked] == list(range(1, len(ranked) + 1))
            # The recommended move has the top number, unless an all in was held back by the margin rule.
            held = [a for a in ranked if a["_held_back"]]
            assert [a["recommended"] for a in ranked] == [True] + [False] * (len(ranked) - 1) and s.best is ranked[0]
            assert all(a["ev_bb"] <= s.best["ev_bb"] for a in ranked if a not in held)
            assert all(a["size"] == "all in" and 0 <= a["ev_bb"] - s.best["ev_bb"] < spot.ALL_IN_MARGIN_BB
                       and a["rank"] == 2 and s.best["move"] != "fold" for a in held) and len(held) <= 1
            # Showdowns come only from hands that are over.
            hands = [r[0] for r in s.con.execute("SELECT hand FROM showdowns").fetchall()]
            assert all(h < table.hand.number for h in hands)
            if table.mystery:
                assert s.con.execute("SELECT DISTINCT style FROM equity").fetchall() == [("unknown",)]
            for a in s.actions:  # the price meter never disagrees with the sign of the call's ev
                if a["_meter"]:
                    assert_meter_agrees(a)
            best = s.best
            decisions.append(s.grade(best["move"], int(best["raise_to_bb"] * 100) if best["raise_to_bb"] else None))
            assert decisions[-1].bb_lost == 0
            table.act(HUMAN, best["move"], int(best["raise_to_bb"] * 100) if best["raise_to_bb"] else None)
            table.run_bots()
    s_count = len(decisions)
    table.start_hand()
    table.run_bots()
    if table.actor == HUMAN:
        s = spot.build(table, decisions, samples=200)
        assert s.con.execute("SELECT count(*), count(hand_result_bb) FROM history").fetchone() == (s_count, s_count)


def all_in_raise_spot(shares: dict[str, float]) -> Spot:
    """River. We bet 12 BB, the Calling Station raised all in to 13 BB, and it is 1 BB to call.
    The pot is 12 + 13 = 25 BB, so a call needs 1 / 26 = 3.8% equity (the "4%" on screen)."""
    hero = ("Ah", "3d")  # ace high: no pair on the K-8-4-2-7 board
    dead = set(hero) | set(BOARD)
    rng = {h: share / len(combos(cls, dead)) for cls, share in shares.items() for h in combos(cls, dead)}
    bot = Opponent(seat=1, name="Bot", style="station", label="station", position="BB",
                   stack=0, bet=1300, paid=1300, range=rng)
    return Spot(SpotInfo(hand=1, street=3, board=BOARD, hero=hero, position="BTN", stack=8800, bet=1200, paid=1200,
                         to_call=100, min_raise_to=None, max_raise_to=None, raises_this_street=2, opponents=[bot]))


def test_ace_high_folds_to_a_station_all_in_even_at_a_tiny_price():
    # A Calling Station that raises all in on the river almost always has a strong hand.
    # Give it KK (beats us) 98% of the time and QJ (queen high, we win) 2% of the time.
    #   call = 2% x 26 - 1 = -0.48 BB.  fold = 0.  We need 3.8% and have 2%, so fold is right.
    s = all_in_raise_spot({"KK": 0.98, "QJo": 0.02})
    assert s.con.execute("SELECT pot_bb, to_call_bb, pot_odds_pct FROM spot").fetchone() == (25.0, 1.0, 3.8)
    assert s.con.execute("SELECT equity_pct FROM spot").fetchone()[0] == pytest.approx(2.0, abs=0.7)
    assert action(s, "call")["ev_bb"] == pytest.approx(-0.48, abs=0.2)
    assert s.best["move"] == "fold" and s.grade("call").bb_lost == pytest.approx(0.48, abs=0.2)

    # The price is the whole story: with 10% bluffs the same call makes 10% x 26 - 1 = +1.6 BB.
    s = all_in_raise_spot({"KK": 0.90, "QJo": 0.10})
    assert action(s, "call")["ev_bb"] == pytest.approx(1.6, abs=0.4) and s.best["move"] == "call"


def assert_meter_agrees(call: dict) -> None:
    m = call["_meter"]
    assert m["ahead"] == (m["win_pct"] >= m["need_pct"]) or m["win_pct"] == m["need_pct"]  # rounding can tie them
    assert (call["ev_bb"] <= 0 or m["ahead"]) and (call["ev_bb"] >= 0 or not m["ahead"])


def side_pot_spot(hero_stack: int, to_call: int) -> Spot:
    """River, K-8-4-2-7. We have QQ and put in 10 BB earlier; a folded player left 5 BB.
    A has KK (a set: beats us) and is all in for 20 BB in total; B has JJ (we beat it) and is all in for 60 BB."""
    a = Opponent(seat=1, name="A", style="station", label="station", position="SB",
                 stack=0, bet=1000, paid=2000, range={("Kd", "Kh"): 1.0})
    b = Opponent(seat=2, name="B", style="station", label="station", position="BB",
                 stack=0, bet=5000, paid=6000, range={("Js", "Jh"): 1.0})
    return Spot(SpotInfo(hand=1, street=3, board=BOARD, hero=("Qs", "Qh"), position="BTN", stack=hero_stack, bet=0,
                         paid=1000, to_call=to_call, min_raise_to=None, max_raise_to=None, raises_this_street=1,
                         opponents=[a, b], dead=[500]), samples=200)


def test_a_multiway_all_in_with_side_pots_matches_the_hand_count():
    # We call 50 BB, 60 BB in all.
    #   Main pot (up to A's 20 BB): 20 us + 20 A + 20 B + 5 dead = 65 BB. A's set wins it.
    #   Side pot (20 to 60 BB):     40 us + 40 B                   = 80 BB. Our QQ beats JJ: we win it.
    #   Call = 80 - 50 = +30 BB. We can win at most 65 + 80 = 145 BB.
    # Meter: we collect 80 / 145 = 55.2% of what we could win, and the call costs 50 / 145 = 34.5%.
    # The old numbers said the opposite: equity against everyone 0% (A always has us), pot odds 34.5%.
    s = side_pot_spot(hero_stack=9000, to_call=5000)
    call = action(s, "call")
    assert call["ev_bb"] == 30.0 and s.best["move"] == "call"
    assert call["_meter"] == {"win_pct": 55.2, "need_pct": 34.5, "ahead": True, "close": False}
    assert s.con.execute("SELECT equity_pct, pot_odds_pct FROM spot").fetchone() == (0.0, 34.5)
    assert call["equity_when_called"] == 0.0  # best hand of everyone left: never, though the call makes money


def test_a_short_call_wins_only_the_layers_it_covers():
    # We have 30 BB left and B bet 50: calling puts us all in for 40 BB in total.
    #   Main pot: 65 BB to A, as above. Side pot (20 to 40 BB): 20 us + 20 B = 40 BB, ours.
    #   B's last 20 BB is never ours to win. Call = 40 - 30 = +10 BB; at most 65 + 40 = 105 BB.
    # Meter: 40 / 105 = 38.1% against 30 / 105 = 28.6%.
    s = side_pot_spot(hero_stack=3000, to_call=3000)
    call = action(s, "call")
    assert call["ev_bb"] == 10.0
    assert call["_meter"] == {"win_pct": 38.1, "need_pct": 28.6, "ahead": True, "close": False}
    assert_meter_agrees(call)


def test_the_meter_turns_red_exactly_when_calling_loses():
    # The hand-built river spots: QQ against AA loses 10 BB to call; against JJ wins 20 BB.
    lose, win = action(river_spot(("Qs", "Qh"), {"AA": 1.0}), "call"), action(river_spot(("Qs", "Qh"), {"JJ": 1.0}), "call")
    assert lose["_meter"] == {"win_pct": 0.0, "need_pct": 33.3, "ahead": False, "close": False} and lose["ev_bb"] < 0
    assert win["_meter"] == {"win_pct": 100.0, "need_pct": 33.3, "ahead": True, "close": False} and win["ev_bb"] > 0
    for shares in ({"KK": 0.98, "QJo": 0.02}, {"KK": 0.90, "QJo": 0.10}):
        assert_meter_agrees(action(all_in_raise_spot(shares), "call"))


def test_the_spot_table_the_meter_and_the_ev_agree_on_the_price_of_a_call():
    # 50 call decisions from random play at 1 to 5 bots, at least 15 of them multiway and 5 with a side pot
    # (someone all in, or the player short of the call). The spot table's pot_odds_pct is the meter's need_pct,
    # and both match the call's EV: ev = winnable × (win% − need%), so the call gains exactly when win% ≥ need%.
    rng, seen, multiway, side_pots = random.Random(5), 0, 0, 0
    for t in range(400):
        if seen >= 50 and multiway >= 15 and side_pots >= 5:
            break
        table = Table([rng.choice(list(bots.STYLES)) for _ in range(1 + t % 5)], seed=300 + t)
        for _ in range(6):
            table.start_hand()
            table.run_bots()
            while table.actor == HUMAN:
                lg = table.legal()
                if lg["to_call"]:
                    s = spot.build(table, [], samples=200)
                    call = next(a for a in s.actions if a["move"] == "call")
                    meter, info = call["_meter"], s.info
                    price = s.con.execute("SELECT pot_odds_pct FROM spot").fetchone()[0]
                    if meter:
                        assert price == meter["need_pct"], (price, meter)
                        winnable = call["_add"] / meter["need_pct"] * 100 / BIG_BLIND
                        assert call["ev_bb"] == pytest.approx(winnable * (meter["win_pct"] - meter["need_pct"]) / 100, abs=0.002 * winnable + 0.02)
                        assert meter["ahead"] == (call["ev_bb"] >= -0.005) or abs(call["ev_bb"]) < 0.02
                        seen += 1
                        multiway += len(info.opponents) >= 2
                        side_pots += info.stack <= info.to_call or any(o.stack == 0 for o in info.opponents)
                # mostly call, sometimes move all in, so stacks get short and side pots happen
                if lg["can_raise"] and rng.random() < 0.15:
                    table.act(HUMAN, "raise", lg["max_raise_to"])
                elif lg["to_call"] and rng.random() < 0.2:
                    table.act(HUMAN, "fold")
                else:
                    table.act(HUMAN, "call" if lg["to_call"] else "check")
                table.run_bots()
    assert seen >= 50 and multiway >= 15 and side_pots >= 5, (seen, multiway, side_pots)


def test_the_meter_says_close_where_equity_and_the_call_ev_point_different_ways():
    # The 45 call spots (from tests/close_meter_play.py) where "you win X% but need Y%" from showdown equity points
    # the other way from the call's EV: each is flagged close, so the meter shows neither green nor red. Two
    # spots from the same play where they agree are not.
    import json
    from pathlib import Path

    from tests.close_meter_play import call_spots

    recorded = json.loads((Path(__file__).parent / "data" / "close_meter_spots.json").read_text())
    want = {(r["table"], r["call"]) for r in recorded} | {(0, 0), (1, 0)}
    seen = {}
    for t, k, s in call_spots(want):
        if s is not None:
            seen[(t, k)] = s
        if len(seen) == len(want):
            break
    assert len(recorded) == 45
    for r in recorded:
        s = seen[(r["table"], r["call"])]
        call = next(a for a in s.actions if a["move"] == "call")
        equity, price = s.con.execute("SELECT equity_pct, pot_odds_pct FROM spot").fetchone()
        assert (equity, price, call["ev_bb"]) == (r["equity_pct"], r["pot_odds_pct"], r["ev_bb"])  # the same spot
        assert (equity >= price) != (call["ev_bb"] >= 0) and call["_meter"]["close"]
    for key in [(0, 0), (1, 0)]:
        if key in {(r["table"], r["call"]) for r in recorded}:
            continue
        call = next(a for a in seen[key].actions if a["move"] == "call")
        assert call["_meter"]["close"] is False
