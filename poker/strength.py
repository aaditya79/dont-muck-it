"""Hand strength numbers that the bots use to decide.

Strength is a number from 0 to 1. It means "what share of possible
hands I beat right now", so 0.9 is a top-10% hand.

- Preflop it comes from the Chen formula, ranked over all 1,326
  starting hands.
- After the flop it comes from ranking every possible two-card hand
  on this board, so one board costs about 1,000 evaluations and every
  hand on it gets its number from the same table. The spot builder
  relies on that later to work out how a bot reacts with each hand
  it could hold.
"""

from functools import lru_cache
from itertools import combinations

from treys import Card, Evaluator

RANKS = "23456789TJQKA"
SUITS = "cdhs"
DECK = [r + s for r in RANKS for s in SUITS]
_EVAL = Evaluator()


def hand_class(c1: str, c2: str) -> str:
    """'AhKh' -> 'AKs', 'Td9c' -> 'T9o', '8s8d' -> '88'."""
    r1, r2 = c1[0], c2[0]
    if RANKS.index(r1) < RANKS.index(r2):
        r1, r2 = r2, r1
    if r1 == r2:
        return r1 + r2
    return r1 + r2 + ("s" if c1[1] == c2[1] else "o")


def chen_score(cls: str) -> float:
    """Bill Chen's preflop formula for a hand class like 'AKs'."""
    points = {"A": 10, "K": 8, "Q": 7, "J": 6, "T": 5}
    high, low = cls[0], cls[1]
    score = points.get(high, int(high) / 2 if high.isdigit() else 0)
    if high == low:  # pocket pair: double, at least 5
        return max(score * 2, 5)
    if cls.endswith("s"):
        score += 2
    gap = RANKS.index(high) - RANKS.index(low) - 1
    score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and RANKS.index(high) < RANKS.index("Q"):
        score += 1  # small connectors can make straights
    return score


@lru_cache(maxsize=1)
def preflop_percentiles() -> dict[str, float]:
    """Hand class -> share of all 1,326 starting hands it is at least as good as."""
    weights = {}
    for c1, c2 in combinations(DECK, 2):
        cls = hand_class(c1, c2)
        weights[cls] = weights.get(cls, 0) + 1
    ordered = sorted(weights, key=chen_score)
    total = sum(weights.values())
    out, below = {}, 0
    for cls in ordered:
        below += weights[cls]
        out[cls] = below / total
    return out


def preflop_strength(c1: str, c2: str) -> float:
    return preflop_percentiles()[hand_class(c1, c2)]


def _draw_bonus(hole: tuple[str, str], board: tuple[str, ...]) -> float:
    """Flush and straight draws are worth something before the river."""
    if len(board) >= 5:
        return 0.0
    cards = list(hole) + list(board)
    bonus = 0.0
    for suit in SUITS:
        if sum(c[1] == suit for c in cards) == 4 and any(c[1] == suit for c in hole):
            bonus = max(bonus, 0.12)
    values = {RANKS.index(c[0]) for c in cards} | ({-1} if any(c[0] == "A" for c in cards) else set())
    for start in range(-1, 9):
        window = set(range(start, start + 5))
        if len(window & values) == 4:
            bonus = max(bonus, 0.08)
    return bonus


@lru_cache(maxsize=256)
def board_strength_table(board: tuple[str, ...]) -> dict[tuple[str, str], float]:
    """Every two-card hand on this board -> share of hands it beats or ties, plus draw bonus."""
    board_ints = [Card.new(c) for c in board]
    live = [c for c in DECK if c not in board]
    scored = []
    for c1, c2 in combinations(live, 2):
        rank = _EVAL.evaluate([Card.new(c1), Card.new(c2)], board_ints)  # lower is better
        scored.append(((c1, c2), rank))
    scored.sort(key=lambda x: -x[1])  # worst first
    n = len(scored)
    table: dict[tuple[str, str], float] = {}
    i = 0
    while i < n:  # equal ranks share a percentile
        j = i
        while j < n and scored[j][1] == scored[i][1]:
            j += 1
        pct = j / n
        for k in range(i, j):
            hole = scored[k][0]
            table[hole] = min(1.0, pct + _draw_bonus(hole, board))
        i = j
    return table


_MADE = {"High Card": "high card", "Pair": "a pair", "Two Pair": "two pair", "Three of a Kind": "three of a kind",
         "Straight": "a straight", "Flush": "a flush", "Full House": "a full house", "Four of a Kind": "four of a kind",
         "Straight Flush": "a straight flush", "Royal Flush": "a royal flush"}


def made_hand(hole: list[str], board: list[str]) -> str:
    """The name of the best five-card hand, for the result line ("a pair", "two pair", "a flush")."""
    rank = _EVAL.evaluate([Card.new(c) for c in board], [Card.new(c) for c in hole])
    name = _EVAL.class_to_string(_EVAL.get_rank_class(rank))
    return _MADE.get(name, name.lower())


def strength(hole: tuple[str, str], board: tuple[str, ...]) -> float:
    if not board:
        return preflop_strength(*hole)
    table = board_strength_table(tuple(board))
    return table.get(hole) or table[(hole[1], hole[0])]
