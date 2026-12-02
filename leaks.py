"""Leaks: the player's costly habits, found by code from graded decisions.

Every decision the player makes is graded against the best move. A leak
groups the decisions that lost chips by what went wrong (for example
"called when folding was best") and where (before or after the flop).
The same rows fill the stats page, the `leaks` table the coach can query,
and the memory that carries from one session to the next.
"""

from collections import defaultdict

MIN_BB = 0.1  # a move this close to the best one is not a mistake (same as the solver's tie rule)

FOLDED = "folded when staying in was best"
PASSIVE = "checked or called when betting or raising was best"
CALLED = "called when folding was best"
AGGRESSIVE = "bet or raised when checking, calling or folding was best"
SIZE = "bet or raised the wrong size"

# Which best moves give each habit a chance to show up again.
_SHOWS_UP_WHEN_BEST_IS = {
    FOLDED: {"check", "call", "raise"}, PASSIVE: {"raise"}, CALLED: {"fold"},
    AGGRESSIVE: {"fold", "check", "call"}, SIZE: {"raise"},
}


def _kind(move: str) -> str:
    kind = move.split()[0]  # "raise to 3 BB" -> "raise"
    return "raise" if kind == "bet" else kind  # "bet 3 BB" is the same move when nobody has bet yet


def habit(hero_move: str, best_move: str) -> str | None:
    """What kind of mistake it is to play `hero_move` when `best_move` was best."""
    hero, best = _kind(hero_move), _kind(best_move)
    if hero == "fold":
        return FOLDED if best != "fold" else None
    if hero == "raise":
        return SIZE if best == "raise" else AGGRESSIVE
    if best == "raise":
        return PASSIVE
    return CALLED if best == "fold" else None


def where(street: str) -> str:
    return "preflop" if street == "preflop" else "after the flop"


def summarize(decisions: list[dict]) -> list[dict]:
    """One row per (leak, where), costliest first. `decisions` are rows of the history table."""
    groups = defaultdict(lambda: [0, 0.0])
    for d in decisions:
        leak = habit(d["hero_move"], d["best_move"])
        if leak and d["bb_lost"] > MIN_BB:
            group = groups[leak, where(d["street"])]
            group[0] += 1
            group[1] += d["bb_lost"]
    return _rows({key: (1, n, lost) for key, (n, lost) in groups.items()})


def merge(sessions: list[list[dict]]) -> list[dict]:
    """Add up the leak rows of several sessions."""
    groups = defaultdict(lambda: [0, 0, 0.0])
    for rows in sessions:
        for r in rows:
            group = groups[r["leak"], r["street"]]
            group[0] += 1
            group[1] += r["decisions"]
            group[2] += r["bb_lost"]
    return _rows(groups)


def _rows(groups: dict) -> list[dict]:
    rows = [{"leak": leak, "street": street, "sessions": sessions, "decisions": n,
             "bb_lost": round(lost, 2), "bb_lost_per_decision": round(lost / n, 2)}
            for (leak, street), (sessions, n, lost) in groups.items()]
    return sorted(rows, key=lambda r: -r["bb_lost"])


def in_play(rows: list[dict], street: str, best_move: str) -> list[dict]:
    """Earlier leaks that this spot gives a chance to repeat: same part of the hand, and a best
    move that the habit gets wrong."""
    return [r for r in rows if r["street"] == where(street)
            and _kind(best_move) in _SHOWS_UP_WHEN_BEST_IS[r["leak"]]]


def repeated(rows: list[dict], decision: dict) -> dict | None:
    """The earlier leak this decision just repeated, if any."""
    leak = habit(decision["hero_move"], decision["best_move"])
    if not leak or decision["bb_lost"] <= MIN_BB:
        return None
    return next((r for r in rows if r["leak"] == leak and r["street"] == where(decision["street"])), None)
