"""Visitor caps: a ceiling on coach turns that call a model, so a public link can't run up a bill.

Two limits per day (UTC): one per visitor and one for everybody together. Both are off unless
set (VISITOR_CAP, DAILY_CAP), so nothing changes locally or in tests. The counts live in memory,
which is enough for one instance; a restart starts the day's count again.

Over the limit the game still works: the best move and its numbers come from code, without a model.
"""

import os
import time
from collections import Counter

VISITOR_OVER = "You've reached today's limit for coach explanations. The best move and its numbers still come from code."
DAILY_OVER = "The coach has reached today's limit for all visitors. The best move and its numbers still come from code."
REASONS = (VISITOR_OVER, DAILY_OVER)

_day, _used = "", Counter()


def _limit(name: str) -> int:
    return int(os.environ.get(name) or 0)


def take(visitor: str | None) -> str | None:
    """Count one coach turn for this visitor. Returns why not, if a limit has been reached."""
    global _day
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if today != _day:
        _day = today
        _used.clear()
    if _limit("DAILY_CAP") and _used[None] >= _limit("DAILY_CAP"):
        return DAILY_OVER
    if visitor and _limit("VISITOR_CAP") and _used[visitor] >= _limit("VISITOR_CAP"):
        return VISITOR_OVER
    _used[None] += 1
    if visitor:
        _used[visitor] += 1
    return None
