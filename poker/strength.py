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


# ---- the label under the player's cards ------------------------------------------------------

_PLURAL = {"T": "10s", "J": "Jacks", "Q": "Queens", "K": "Kings", "A": "Aces"}
_HIGH = {"T": "10", "J": "Jack", "Q": "Queen", "K": "King", "A": "Ace"}


def _plural(rank: str) -> str:
    return _PLURAL.get(rank, rank + "s")


def _straight_ranks(values: set[int]) -> bool:
    """Five in a row among rank values 0..12 (2..A); the ace also plays low."""
    vals = values | ({-1} if 12 in values else set())
    return any(all(v + k in vals for k in range(5)) for v in range(-1, 9))


def _straight_outs(hole: list[str], board: list[str]) -> int:
    """How many ranks would complete a straight that uses at least one of the player's cards."""
    ranks = {RANKS.index(c[0]) for c in hole + board}
    board_ranks = {RANKS.index(c[0]) for c in board}
    if _straight_ranks(ranks):
        return 0
    return sum(1 for r in range(13) if r not in ranks
               and _straight_ranks(ranks | {r}) and not _straight_ranks(board_ranks | {r}))


def hand_label(hole: list[str], board: list[str]) -> str:
    """What the player holds, in words, for the label under their cards: "Pair of Queens · flush draw"."""
    if not board:
        a, b = sorted(hole, key=lambda c: RANKS.index(c[0]), reverse=True)
        if a[0] == b[0]:
            return f"Pocket {_plural(a[0])}"
        return f"{_HIGH.get(a[0], a[0])} high" + (" · suited" if a[1] == b[1] else "")
    cards = hole + board
    rank = _EVAL.evaluate([Card.new(c) for c in board], [Card.new(c) for c in hole])
    name = _EVAL.class_to_string(_EVAL.get_rank_class(rank))
    counts = {r: sum(c[0] == r for c in cards) for r in RANKS}
    by_count = lambda n: sorted((r for r in RANKS if counts[r] >= n), key=RANKS.index, reverse=True)
    on_board = lambda r: sum(c[0] == r for c in board) >= 2 and not any(c[0] == r for c in hole)
    if name == "High Card":
        top = max(cards, key=lambda c: RANKS.index(c[0]))[0]
        label = f"{_HIGH.get(top, top)} high"
    elif name == "Pair":
        r = by_count(2)[0]
        label = f"Pair of {_plural(r)}" + (" on the board" if on_board(r) else "")
    elif name == "Two Pair":
        hi, lo = by_count(2)[:2]
        label = f"Two pair, {_plural(hi)} and {_plural(lo)}"
    elif name == "Three of a Kind":
        label = f"Three {_plural(by_count(3)[0])}"
    elif name == "Four of a Kind":
        label = f"Four {_plural(by_count(4)[0])}"
    else:  # straight, flush, full house, straight flush, royal flush
        label = name[0] + name[1:].lower()
    if len(board) < 5 and name in ("High Card", "Pair", "Two Pair", "Three of a Kind"):
        draws = []
        for suit in SUITS:
            if sum(c[1] == suit for c in cards) == 4 and any(c[1] == suit for c in hole):
                draws.append("flush draw")
        outs = _straight_outs(hole, board)
        if outs >= 2:
            draws.append("straight draw")
        elif outs == 1:
            draws.append("inside straight draw")
        label += "".join(f" · {d}" for d in draws)
    return label


def best_five(hole: list[str], board: list[str]) -> list[str]:
    """The five cards that make the hand, from hole cards and a full board (for the showdown highlight)."""
    cards = list(hole) + list(board)
    if len(cards) <= 5:
        return cards
    def strength(five: tuple[str, ...]) -> int:  # treys: lower is stronger
        return _EVAL.evaluate([Card.new(c) for c in five[:3]], [Card.new(c) for c in five[3:]])
    return list(min(combinations(cards, 5), key=strength))
