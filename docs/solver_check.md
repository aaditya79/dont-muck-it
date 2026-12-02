# Solver check: does the best move beat the bots?

Run on Dec 1, 2026 with `uv run python evals/solver_check.py` (no model calls).

A player who always takes the solver's best move plays one bot heads-up, 100 BB deep
every hand. 1,500 hands per style (3 seeds x 500 hands), 500 samples per decision.

| Bot style | BB won per 100 hands | Standard error |
|---|---|---|
| Tight | +134 | 32 |
| Loose | +245 | 65 |
| Bluffer | +246 | 78 |
| Calling Station | +512 | 88 |
| Balanced | +121 | 54 |

The best-move player wins against every style, by 2.2 standard errors or more.

For comparison, from `tests/test_bots.py` (2,000 hands per style, same setup): a player
who moves all in every hand loses 500 to 650 BB per 100 hands, and a player who folds
every hand loses 34 to 62 (the blinds cost 75).

What this does and doesn't show:
- "Best move" means best against these bots, looking one step ahead (the bots respond,
  then no more betting). The table shows that this move wins in real play against the
  same bots. It doesn't show the move is the best possible one.
- The results are raw chips, so all-in luck is in the standard errors.
- A 400-hand run is too short: one against the bluffer came out at -197 by chance.
