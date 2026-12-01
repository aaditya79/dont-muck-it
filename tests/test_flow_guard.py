"""Flow guard checks: no model involved, just the rules."""

import pytest

from flow_guard import Ledger, Refused, check_advice, check_sql, spelled_numbers, unsourced_numbers
from poker import spot
from poker.engine import HUMAN, Table


@pytest.fixture(scope="module")
def live_spot():
    table = Table(["bluffer"], seed=3)
    table.start_hand()
    table.run_bots()
    assert table.actor == HUMAN
    return spot.build(table, samples=500), table


@pytest.mark.parametrize("sql", [
    "SELECT * FROM hole_cards",
    'SELECT card1 FROM "HOLE_CARDS" WHERE seat = 1',
    "SELECT * FROM spot, (SELECT card1 FROM hole_cards) h",
    "WITH h AS (SELECT * FROM hole_cards) SELECT * FROM h",
    "SELECT (SELECT max(card1) FROM main.hole_cards) FROM spot",
    "SELECT * FROM actions UNION ALL SELECT * FROM hole_cards",
    "SELECT * FROM query_table('hole_' || 'cards')",   # the name never appears in the text
    "SELECT * FROM query_table('ho' || 'le_ca' || 'rds')",
    "SUMMARIZE hole_cards",
])
def test_hidden_cards_are_a_blocked_source(sql, live_spot):
    with pytest.raises(Refused):
        check_sql(sql)
    q = Ledger(live_spot[0].con).run(sql)
    assert q.refused and q.rows == [] and q.for_model().startswith("REFUSED")


@pytest.mark.parametrize("sql", [
    "DROP TABLE actions",
    "UPDATE actions SET ev_bb = 99",
    "INSERT INTO history VALUES (1, 'flop', 'BTN', 'AA', 'call', 'call', 0, 0)",
    "SELECT 1; SELECT 2",
    "COPY actions TO 'out.csv'",
    "ATTACH 'other.db'",
    "PRAGMA table_info('spot')",
    "SHOW TABLES",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM 'secrets.csv'",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM duckdb_tables()",
    "SELECT * FROM somewhere_else",
])
def test_only_selects_on_known_tables(sql):
    with pytest.raises(Refused):
        check_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM actions ORDER BY rank",
    "SELECT a.move, f.opponent, f.fold_pct FROM actions a JOIN fold_chance f ON f.action_id = a.id",
    "WITH top AS (SELECT * FROM actions WHERE rank = 1) SELECT move, ev_bb FROM top",
    "SELECT opponent, sum(range_pct) FROM ranges WHERE hand_class IN ('AA', 'KK') GROUP BY 1",
    "SELECT avg(bb_lost) FROM history WHERE hero_class = (SELECT hero_class FROM spot)",
    "SELECT 1 + 1",
])
def test_normal_queries_run(sql, live_spot):
    q = Ledger(live_spot[0].con).run(sql)
    assert q.refused is None and q.error is None


def test_external_access_is_off_in_the_database_too(live_spot):
    """Even if a query got past the parser, DuckDB itself won't read files."""
    import duckdb
    with pytest.raises(duckdb.Error):
        live_spot[0].con.execute("SELECT * FROM read_csv('/etc/passwd')")


def test_ledger_numbers_rows_and_keeps_failures(live_spot):
    ledger = Ledger(live_spot[0].con)
    ok = ledger.run("SELECT move, ev_bb FROM actions ORDER BY rank")
    bad = ledger.run("SELECT nope FROM actions")
    assert ok.id == "q1" and '"row": "q1.r1"' in ok.for_model()
    assert bad.error and bad.for_model().startswith("SQL error")
    assert ledger.row_ids() == {f"q1.r{i}" for i in range(1, len(ok.rows) + 1)}


class FakeLedger(Ledger):
    def __init__(self, rows):
        from flow_guard import Query
        self.queries = [Query("q1", "", rows=rows)]


LEDGER = FakeLedger([
    {"move": "raise", "raise_to_bb": 3.0, "ev_bb": 1.03, "equity_pct": 47.8, "is_best": True},
    {"move": "raise", "size": "half pot", "raise_to_bb": 100.0, "ev_bb": -4.89, "hero_class": "77", "hero_cards": "7h 7d"},
])


@pytest.mark.parametrize("text", [
    "Raise to 3 BB. It gains 1.03 BB.",
    "You win about 48% of the time.",          # 47.8 rounded the way the text rounds
    "You win 47.8% of the time.",
    "Shoving loses 4.89 BB.",                  # the sign may be said in words
    "It gains about 1 BB.",
    "With 77 you are ahead (q1.r2).",          # hand class from a text cell, and a row citation
    "Holding 7h 7d against AKs or T9o, a 3-bet works.",
    "A raise to 100 BB is too much.",
])
def test_sourced_numbers_pass(text):
    assert unsourced_numbers(text, LEDGER) == []


@pytest.mark.parametrize("text, invented", [
    ("You win 62% of the time.", ["62"]),
    ("You win 47.3% of the time.", ["47.3"]),  # close, but not what the result says
    ("It gains 1.5 BB against 2 opponents.", ["1.5", "2"]),
    ("The pot is 1,250 chips.", ["1250"]),
    ("With 88 you are ahead.", ["88"]),        # the player holds 77
])
def test_invented_numbers_are_caught(text, invented):
    assert unsourced_numbers(text, LEDGER) == invented


@pytest.mark.parametrize("text, words", [
    ("You win about sixty percent here.", ["sixty"]),
    ("Only one opponent is left, and two cards are still to come.", ["one", "two"]),
    ("This one wins half the time.", ["one"]),          # 'half' is in a result as the label 'half pot'
    ("Twenty-five BB is a third of the pot, a hundred is too much.", ["Twenty", "five", "hundred"]),
    ("A half pot raise to 3 BB is best against this opponent.", []),
    ("Someone will call; none of them fold often.", []),  # no number hides inside these words
])
def test_spelled_out_numbers_are_rejected(text, words):
    assert spelled_numbers(text, LEDGER) == words


def test_advice_must_match_the_best_move_and_cite_real_rows(live_spot):
    s, _ = live_spot
    ledger = Ledger(s.con)
    ledger.run("SELECT move, raise_to_bb, ev_bb FROM actions ORDER BY rank")
    best, worst = s.best, max(s.actions, key=lambda a: a["rank"])
    text = f"It gains {best['ev_bb']} BB."
    assert check_advice(s, ledger, best["move"], best["raise_to_bb"], text, ["q1.r1"]) == []

    reasons = lambda *args: [p.reason for p in check_advice(s, ledger, *args)]
    assert reasons(worst["move"], worst["raise_to_bb"], text, ["q1.r1"]) == ["wrong_move"]
    assert reasons(best["move"], best["raise_to_bb"], "You win 99.9% here.", ["q7.r1"]) == ["invented_number", "bad_citation"]
    assert reasons(best["move"], best["raise_to_bb"], text, []) == ["bad_citation"]
    assert reasons(best["move"], best["raise_to_bb"], "You win nine times in ten.", ["q1.r1"]) == ["spelled_number"] * 2
    # The math looks one step ahead, so the coach may not claim more than that.
    assert reasons(best["move"], best["raise_to_bb"], "This is the GTO play and the optimal line.", ["q1.r1"]) == ["overclaim"] * 2
    assert reasons(best["move"], best["raise_to_bb"],
                   "This is the best move against these bots, assuming no more betting.", ["q1.r1"]) == []


def test_ties_within_a_tenth_of_a_big_blind_count_as_best(live_spot):
    s, _ = live_spot
    top = s.best
    near = dict(top, id=99, move="raise", size="near", raise_to_bb=7.77, ev_bb=round(top["ev_bb"] - 0.1, 2), rank=2)
    far = dict(near, id=100, raise_to_bb=8.88, ev_bb=round(top["ev_bb"] - 0.11, 2))
    s.actions += [near, far]
    try:
        assert s.is_best("raise", 7.77) and not s.is_best("raise", 8.88)
        assert not s.is_best("raise", None)  # a raise needs its size
    finally:
        del s.actions[-2:]
