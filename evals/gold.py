"""Gold spots: decisions where the best move is clear, saved so they can be replayed exactly.

A gold spot is a recipe, not a snapshot: the bots at the table, the table's seed, and every
move the player made before the spot. Replaying it rebuilds the whole session, including the
things the bots remember (how often the player has shoved), so the solver sees the same spot
it saw when the spot was chosen. `expect` holds what the replay must reproduce; if the bots
or the solver change, replay fails and the set has to be made again.

A spot qualifies when the best move wins by 1 BB or more AND a second sampling seed picks
the same best move.

    uv run python evals/gold.py        # writes evals/gold_spots.json (no model calls, a few minutes)
"""

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from poker import bots, spot  # noqa: E402
from poker.engine import BIG_BLIND, HUMAN, STREETS, Table  # noqa: E402

PATH = Path(__file__).parent / "gold_spots.json"
CLOSE_PATH = Path(__file__).parent / "close_spots.json"  # the opposite kind: top two moves under 1 BB apart
MIN_GAP_BB = 1.0
SECOND_SEED = "second seed"
PER_TABLE_SIZE, HANDS_PER_TABLE, TABLES_PER_SIZE = 12, 30, 4


class Changed(Exception):
    """The replay didn't reproduce the saved spot: the bots or the solver have changed."""


def best_kind(s: spot.Spot) -> str:
    return "all in" if s.best["size"] == "all in" else s.best["move"]


def expected(table: Table, s: spot.Spot) -> dict:
    """What a replay has to reproduce. The session-dependent parts are here on purpose."""
    return {
        "hand": s.info.hand, "street": STREETS[s.info.street], "hero": list(s.info.hero),
        "board": list(s.info.board), "pot_bb": spot.bb(s.info.pot), "to_call_bb": spot.bb(s.info.to_call),
        "stacks": [seat.stack for seat in table.seats],
        "shove_hands": list(table.shove_hands), "hero_shove_rate": round(s.info.hero_shove_rate, 4),
        "best_move": spot.describe(s.best), "best_kind": best_kind(s), "gap_bb": s.gap_bb,
    }


def replay(gold: dict) -> Table:
    """Rebuild the session up to the spot. No solving, so it takes milliseconds."""
    table, moves = Table(gold["bots"], seed=gold["seed"], mystery=gold["mystery"]), list(gold["moves"])
    while True:
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            if not moves:
                return table
            action, amount = moves.pop(0)
            table.act(HUMAN, action, amount)
            table.run_bots()


def solve(gold: dict) -> tuple[Table, spot.Spot]:
    """Replay, solve, and check that the spot is the one that was saved."""
    table = replay(gold)
    s = spot.build(table)
    now, then = expected(table, s), gold["expect"]
    different = {k: (then[k], now[k]) for k in then if k != "gap_bb" and then[k] != now[k]}
    if different or abs(now["gap_bb"] - then["gap_bb"]) > 0.01:
        raise Changed(f"{gold['id']}: saved and replayed spots differ: {different or (then['gap_bb'], now['gap_bb'])}. "
                      "Make the set again with `uv run python evals/gold.py`.")
    return table, s


def load(which: str = "gold") -> list[dict]:
    return json.loads((CLOSE_PATH if which == "close" else PATH).read_text())


# ---- making the set ----------------------------------------------------------------

def _hero_move(s: spot.Spot, legal: dict, rng: random.Random) -> tuple[str, int | None]:
    """Mostly the best move, with enough calling, folding and shoving that sessions differ."""
    pick = rng.random()
    if pick < 0.10 and legal["can_raise"]:
        return "raise", legal["max_raise_to"]
    if pick < 0.20 and legal["can_fold"]:
        return "fold", None
    if pick < 0.40:
        return "call", None
    best = s.best
    return best["move"], int(best["raise_to_bb"] * BIG_BLIND) if best["raise_to_bb"] else None


def candidates(styles: list[str], seed: int, close: bool = False) -> list[dict]:
    """Play one table and keep every decision that qualifies.

    With `close`, keep the opposite kind instead: spots where the top two moves are under 1 BB
    apart. Those can't be scored right or wrong, but they send the coach down its close-spot route.
    """
    table, rng, moves, found = Table(styles, seed=seed), random.Random(seed), [], []
    while len(table.history) < HANDS_PER_TABLE:
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            s = spot.build(table)
            if close and s.gap_bb is not None and 0.1 < s.gap_bb < MIN_GAP_BB:
                found.append({"bots": styles, "mystery": False, "seed": seed, "moves": [list(m) for m in moves],
                              "expect": expected(table, s)})
            elif not close and s.gap_bb is not None and s.gap_bb >= MIN_GAP_BB:
                again = spot.Spot(s.info, seed=SECOND_SEED)
                if (again.best["move"], again.best["raise_to_bb"]) == (s.best["move"], s.best["raise_to_bb"]):
                    found.append({"bots": styles, "mystery": False, "seed": seed, "moves": [list(m) for m in moves],
                                  "expect": expected(table, s)})
            move = _hero_move(s, table.legal(), rng)
            moves.append(move)
            table.act(HUMAN, *move)
            table.run_bots()
    return found


def choose(found: list[dict], n: int, rng: random.Random) -> list[dict]:
    """Pick n spots, spread over kinds of best move and streets, so no one easy kind fills the set."""
    groups = defaultdict(list)
    for g in found:
        groups[g["expect"]["best_kind"], g["expect"]["street"] == "preflop"].append(g)
    for group in groups.values():
        rng.shuffle(group)
    chosen, keys = [], sorted(groups)
    while len(chosen) < n and any(groups.values()):
        for key in keys:
            if groups[key] and len(chosen) < n:
                chosen.append(groups[key].pop())
    return chosen


def make() -> list[dict]:
    styles, gold = list(bots.STYLES), []
    for size in (1, 2, 3, 4, 5):
        rng, found = random.Random(size), []
        for i in range(TABLES_PER_SIZE):
            at_table = [styles[(i + j * (i + 1) + size) % len(styles)] for j in range(size)]
            found += candidates(at_table, seed=1000 * size + i)
        picked = choose(found, PER_TABLE_SIZE, rng)
        print(f"{size} bot(s): {len(found)} spots qualify, kept {len(picked)}", flush=True)
        gold += picked
    for i, g in enumerate(gold, 1):
        g["id"] = f"g{i:02d}"
    return [{"id": g["id"], **{k: v for k, v in g.items() if k != "id"}} for g in gold]


def make_close(per_size: int = 2) -> list[dict]:
    """10 close spots, 2 per table size."""
    styles, out = list(bots.STYLES), []
    for size in (1, 2, 3, 4, 5):
        found = candidates([styles[(j + size) % len(styles)] for j in range(size)], seed=2000 + size, close=True)
        out += choose(found, per_size, random.Random(size))
    return [{"id": f"c{i:02d}", **g} for i, g in enumerate(out, 1)]


if __name__ == "__main__":
    if sys.argv[1:] == ["close"]:
        close = make_close()
        CLOSE_PATH.write_text(json.dumps(close, indent=1) + "\n")
        print(f"wrote {len(close)} close spots to {CLOSE_PATH}; gaps:", [g["expect"]["gap_bb"] for g in close])
        sys.exit()
    gold = make()
    PATH.write_text(json.dumps(gold, indent=1) + "\n")
    count = lambda key: dict(Counter(key(g["expect"]) for g in gold))  # noqa: E731
    print(f"wrote {len(gold)} spots to {PATH}")
    print("best move:", count(lambda e: e["best_kind"]), "| street:", count(lambda e: e["street"]))
    print("player had shoved before:", sum(g["expect"]["shove_hands"][0] > 0 for g in gold),
          "| hands deep:", sorted(g["expect"]["hand"] for g in gold)[::10])
