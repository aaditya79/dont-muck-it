"""Does the solver's best move actually beat the bots? No model calls.

A player who always takes the solver's best move plays each bot style heads-up,
100 BB deep every hand, for 3 seeds x 500 hands. Prints BB won per 100 hands.

    uv run python evals/solver_check.py            # all five styles, about 15 minutes
    uv run python evals/solver_check.py tight
"""

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from poker import bots, spot  # noqa: E402
from poker.engine import BIG_BLIND, HUMAN, STARTING_BB, Table  # noqa: E402

SEEDS, HANDS, SAMPLES = (11, 12, 13), 500, 500


def play(style: str) -> list[float]:
    results = []
    for seed in SEEDS:
        table = Table([style], seed=seed)
        for _ in range(HANDS):
            for seat in table.seats:
                seat.stack = STARTING_BB * BIG_BLIND
            table.start_hand()
            table.run_bots()
            while table.actor == HUMAN:
                best = spot.Spot(spot.read_table(table), samples=SAMPLES).best
                table.act(HUMAN, best["move"], int(best["raise_to_bb"] * BIG_BLIND) if best["raise_to_bb"] else None)
                table.run_bots()
            results.append(table.hand.result["payoffs"][HUMAN] / BIG_BLIND)
    return results


if __name__ == "__main__":
    for style in sys.argv[1:] or bots.STYLES:
        won = play(style)
        error = 100 * statistics.pstdev(won) / len(won) ** 0.5
        print(f"{style:9s} {100 * statistics.mean(won):+5.0f} BB per 100 hands, standard error {error:.0f}", flush=True)
