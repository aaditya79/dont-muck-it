"""Badges: milestones decided by code from graded decisions and saved sessions. No model.

Most badges are earned inside one session. Each of those has a measure that only grows
as the session goes on (a longest streak, a best total), so a badge never disappears
once it shows up. The measures are saved with the session's summary, so later sessions
know what was earned before. Two badges count across sessions: hands played, and
sessions of 10 hands or more.
"""

from dataclasses import dataclass

import leaks

STREAK, SHARP_DECISIONS, SHARP_RATE, PLUG_CHANCES = 10, 30, 0.8, 5
AHEAD_BB, AHEAD_AFTER, TABLE_HANDS, CENTURY, REGULAR_SESSIONS = 20, 10, 10, 100, 3


@dataclass(frozen=True)
class Badge:
    key: str
    name: str
    goal: str
    target: float


BADGES = [
    Badge("first_hand", "First hand", "Finish a hand.", 1),
    Badge("clean_ten", "Clean ten", f"Find the best move {STREAK} times in a row.", STREAK),
    Badge("sharp", "Sharp session", f"Find the best move on {SHARP_RATE:.0%} of your decisions, "
                                    f"over {SHARP_DECISIONS} decisions or more in one session.", SHARP_RATE),
    Badge("plugged", "Leak plugged", f"Get {PLUG_CHANCES} chances in a session to repeat a leak from an "
                                     "earlier session, and avoid it every time.", PLUG_CHANCES),
    Badge("ahead", "Up 20", f"Be {AHEAD_BB} BB or more ahead after {AHEAD_AFTER} hands or more.", AHEAD_BB),
    Badge("full_table", "Full table", f"Play {TABLE_HANDS} hands against five bots.", TABLE_HANDS),
    Badge("mystery", "Mystery solved", f"Play {TABLE_HANDS} hands at a mystery table.", TABLE_HANDS),
    Badge("century", "Hundred hands", f"Play {CENTURY} hands across your sessions.", CENTURY),
    Badge("regular", "Regular", f"Play {TABLE_HANDS} hands or more in {REGULAR_SESSIONS} sessions.", REGULAR_SESSIONS),
]
BY_KEY = {b.key: b for b in BADGES}
ACROSS_SESSIONS = {"century", "regular"}


def _good(d: dict) -> bool:
    return d["bb_lost"] <= leaks.MIN_BB


def _streak(decisions: list[dict]) -> int:
    best = run = 0
    for d in decisions:
        run = run + 1 if _good(d) else 0
        best = max(best, run)
    return best


def _sharp(decisions: list[dict]) -> float:
    """The best share of good decisions at any point after the first SHARP_DECISIONS."""
    best, good = 0.0, 0
    for i, d in enumerate(decisions, 1):
        good += _good(d)
        if i >= SHARP_DECISIONS:
            best = max(best, good / i)
    return round(best, 3)


def _plugged(decisions: list[dict], memory: list[dict]) -> int:
    """The most chances any one earlier leak had before the player first repeated it."""
    chances, stopped = {}, set()
    for d in decisions:
        for r in leaks.in_play(memory, d["street"], d["best_move"]):
            key = r["leak"], r["street"]
            if key not in stopped:
                chances[key] = chances.get(key, 0) + 1
        hit = leaks.repeated(memory, d)
        if hit:
            key = hit["leak"], hit["street"]
            stopped.add(key)
            chances[key] = chances.get(key, 1) - 1  # the chance it was repeated on doesn't count
    return max(chances.values(), default=0)


def _ahead(results_bb: list[float]) -> float:
    """The best running total at any hand from the AHEAD_AFTER-th on (0 before that)."""
    best, total = 0.0, 0.0
    for i, r in enumerate(results_bb, 1):
        total += r
        if i >= AHEAD_AFTER:
            best = max(best, total)
    return round(best, 2)


def measure(decisions: list[dict], results_bb: list[float], bots: int, mystery: bool, memory: list[dict]) -> dict:
    """One session's measures, one per session badge. `results_bb` is the player's result per finished hand."""
    hands = len(results_bb)
    return {"first_hand": hands, "clean_ten": _streak(decisions), "sharp": _sharp(decisions),
            "plugged": _plugged(decisions, memory), "ahead": _ahead(results_bb),
            "full_table": hands if bots == 5 else 0, "mystery": hands if mystery else 0}


def _totals(earlier: list[dict], now: dict, hands_now: int) -> dict:
    """The two across-session counts, from earlier session summaries plus this session."""
    hands = [e.get("hands", 0) for e in earlier] + [hands_now]
    return {"century": sum(hands), "regular": sum(h >= TABLE_HANDS for h in hands)}


def earned(earlier: list[dict], now: dict) -> set[str]:
    """Badge keys earned so far. `earlier` are saved session summaries; `now` is this session's measures."""
    keys = {k for e in earlier for k in e.get("badges", [])}
    values = {**now, **_totals(earlier, now, now["first_hand"])}
    return keys | {k for k, v in values.items() if v >= BY_KEY[k].target}


def session_badges(now: dict) -> list[str]:
    """The badges this session's own measures earn (saved with its summary)."""
    return [k for k, v in now.items() if v >= BY_KEY[k].target]


def board(earlier: list[dict], now: dict, decisions: int = 0) -> list[dict]:
    """Every badge, earned or not, with how close the player is. Earned ones first.

    `decisions`: this session's graded decisions, to show how close a sharp session is (display only).
    """
    have = earned(earlier, now)
    best = {k: max([now[k], *(e.get("measures", {}).get(k, 0) for e in earlier)]) for k in now}
    best.update(_totals(earlier, now, now["first_hand"]))
    rows = []
    for b in BADGES:
        v = best[b.key]
        fraction = round(min(1.0, v / b.target), 3) if v > 0 else 0.0
        if b.key == "sharp":
            if v:
                progress = f"Best so far: {v:.0%}"
            else:  # no rate yet: count the decisions toward the 30 a rate needs
                progress, fraction = f"{min(decisions, SHARP_DECISIONS)} of {SHARP_DECISIONS} decisions", round(min(decisions, SHARP_DECISIONS) / SHARP_DECISIONS, 3)
        elif b.key == "ahead":
            progress = f"Best so far: +{v:g} BB" if v > 0 else f"Not ahead after {AHEAD_AFTER} hands yet"
        else:
            progress = f"{min(v, b.target):g} of {b.target:g}"
        rows.append({"key": b.key, "name": b.name, "goal": b.goal, "earned": b.key in have,
                     "progress": progress, "fraction": fraction})
    return sorted(rows, key=lambda r: not r["earned"])
