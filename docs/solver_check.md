# Solver check: does the best move beat the bots?

Run on Dec 1, 2026 with `uv run python evals/solver_check.py` (no model calls), at commit `f7fbbb1`.
The best move here follows the all-in margin rule: all in is recommended only when it leads the
best other move by 3 BB or more (`docs/all_in_margin.md`).

A player who always takes the solver's best move plays one bot heads-up, 100 BB deep
every hand. 1,500 hands per style (3 seeds x 500 hands), 500 samples per decision.

| Bot style | BB won per 100 hands | Standard error | Before the all-in rule |
|---|---|---|---|
| Tight | +167 | 29 | +134 (32) |
| Loose | +394 | 67 | +245 (65) |
| Bluffer | +242 | 79 | +246 (78) |
| Calling Station | +540 | 82 | +512 (88) |
| Balanced | +197 | 52 | +121 (54) |

The best-move player wins against every style, by 3.0 standard errors or more (the bluffer is the
closest). The last column is the same check before the rule, with its standard error in brackets:
four styles went up and the bluffer stayed the same. Each difference on its own is within about
two standard errors, so the table shows the rule did no harm, not that it helps against a given style.

For comparison, from `tests/test_bots.py` (2,000 hands per style, same setup): a player
who moves all in every hand loses 500 to 650 BB per 100 hands, and a player who folds
every hand loses 34 to 62 (the blinds cost 75).

What this does and doesn't show:
- "Best move" means best against these bots, looking one step ahead (the bots respond,
  then no more betting). The table shows that this move wins in real play against the
  same bots. It doesn't show the move is the best possible one.
- The results are raw chips, so all-in luck is in the standard errors.
- A 400-hand run is too short: one against the bluffer came out at -197 by chance.
