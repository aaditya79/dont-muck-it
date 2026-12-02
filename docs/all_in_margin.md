# Why all in needs a 3 BB lead

The solver scores each move one step ahead: the bots respond, then there is no more betting.
That is exact for an all in, because nothing can happen after it. It is too low for every move
that keeps the hand going, because the player still gets to act well on later streets.

## What was measured

A player who always takes the solver's top move played 1,200 hands on each of six tables (the five
bot styles heads-up, and one table with three bots), 100 BB deep, 800 samples per decision. No
model calls. For every decision we kept the solver's number for the move and what the hand
actually went on to make from that point, compared with folding there.

| Move taken | Decisions | Solver's number (BB) | What it went on to make (BB) |
|---|---|---|---|
| All in | 1,866 | +13.59 | +11.67 (SE 1.22) |
| Raise or bet | 5,996 | +3.25 | +6.57 (SE 0.42) |
| Call | 1,530 | +3.57 | +7.84 (SE 1.21) |
| Check | 1,627 | +4.04 | +5.70 (SE 0.54) |

So a normal raise is worth about 3 BB more than its number, and an all in about 2 BB less.

## The rule

All in is recommended only when its number leads the best other move by 3 BB or more
(`ALL_IN_MARGIN_BB` in `poker/spot.py`). Otherwise the best move that keeps the hand going is
recommended. Folding ends the hand, so it never replaces an all in this way.

The same player with the rule at different margins, same tables and seeds:

| Margin | All in recommended | Preflop | After the flop | BB won per 100 hands (SE) |
|---|---|---|---|---|
| none (before) | 14.8% | 16.8% | 11.8% | +204 (34) |
| 1 BB | 7.5% | 5.2% | 10.6% | +245 (33) |
| 3 BB (chosen) | 6.0% | 3.2% | 9.4% | +264 (34) |
| 10 BB | 3.0% | 1.1% | 5.2% | +267 (33) |

The win rates are within noise of each other. Every style stayed positive at every margin.

Where the rule changed the move, the move it chose did at least as well as the all in's number:

| All in led by | Decisions | All in's number (BB) | What the other move went on to make (BB) |
|---|---|---|---|
| under 1 BB | 1,064 | +4.29 | +5.38 (SE 1.04) |
| 1 to 3 BB | 313 | +11.96 | +16.70 (SE 3.27) |
| 3 to 10 BB (margin 10 run) | 482 | +31.80 | +31.19 (SE 3.27) |

Above 3 BB there is no measured gain from switching, which is why the margin stops there.

## Known limit

The rule only moves all in. It does not change calls. A call with a weak hand that will be hard
to play later (for example 7h4h against a raise and a call) can still be rated a good move,
because the solver gives it its full chance to win at showdown. Calls as a whole are not
overrated (the table above shows the opposite), so there is no blanket discount on calls.
