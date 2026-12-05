# Don't Muck It

A play-money No-Limit Hold'em table in the browser. You play against 1 to 5 rule-based bots and an
AI coach helps: a hint before you move (Hint mode) or a review after (Review mode).

The idea behind it: the coach is not allowed to do poker math. Code solves every decision and puts
the numbers in DuckDB tables. The coach can only get a number by writing SQL against those tables,
and a flow guard in code checks everything it says before you see it.

**Deployed app:** https://dont-muck-it-929001279438.us-east1.run.app

IEOR E4570 (Agentic AI) capstone, Fall 2026. Aaditya Pai.

A hint on the live site: code's best move and the bars appear at once, the coach's checked explanation follows (the wait is shown sped up 4×), then the move is played.

![Hint mode on a close preflop spot with ace-king suited: the Best move pill (Raise to 4 BB), a bar for each legal move and the price meter ("Your share if you call: 51.9% ≥ need 16.7% to call") appear at once; skeleton lines and a "sped up 4×" label show the coach working; then a quick answer arrives with two checked claims, "Raising to 4 BB has an expected value of 2.51 BB" (actions.ev_bb) and "You win 51.9% at showdown against their range" (spot.equity_pct), and the player raises to 4 BB.](docs/media/hint.gif)

## See it work

Recorded on the live site with a new player. In the hint and review clips the coach's wait is shown sped up 4×, with a label on screen; everything else plays at normal speed.

The coach is asked for a bot's hidden cards. Its query on `hole_cards` is refused by the flow guard, and the answer says so.

![The Ask tab: the coach is asked what cards Nit Nick has, answers that it can't see hidden cards, and How the coach checked this shows its SQL query on hole_cards refused in red by the flow guard.](docs/media/guard.gif)

A wrong move in Review mode, all in on the flop: code grades it at once, then the coach explains it.

![Review mode on the flop: the player goes all in for 99 BB; the Coach tab shows "You: Bet 99 BB all in" against the best move Check, 6.32 BB worse in expected value, with bars for each move; after a sped-up wait the explanation arrives as a quick answer with claims tagged actions.bb_lost and actions.ev_bb.](docs/media/review.gif)

A showdown in Review mode: the winning five cards stay lit, each hand is named, and the First hand badge chip shows in the header.

![A showdown against Station Sam: the board cards that play stay lit and the rest dim, both hands are named (two pair, Aces and 8s against two pair, 8s and 7s), the result banner says you win, the Coach tab grades the last move, and a badge note with the First hand chip appears at the top.](docs/media/showdown.gif)

## Three things to try

Each takes two or three minutes. Amounts are in big blinds (BB); the ⋯ menu can show play-money $ instead.

1. **Get a hint and check where its numbers come from.**
   1. Open the app. Leave Opponents at 1 and Coaching on **Hint**, and press **Sit down**.
   2. On your turn the Coach tab shows a **Best move** pill at once (code has it in about 0.2 s)
      and a bar for what each legal move is expected to gain.
   3. A few seconds later the coach's reasons appear under the bars. Each has a small tag such as
      `actions.ev_bb` or `spot.equity_pct`: the table cell its number was read from.
   4. Open **How the coach checked this** to see the SQL it ran and anything the flow guard blocked.
   5. Tap the pill to load that move into the action bar, then press the button to play it.
2. **Make a mistake, see it graded, and restore the session.**
   1. Open ⋯ and press **New table**. Press **+** twice for 3 opponents, choose **Review**, **Sit down**.
   2. Play a few hands and, when someone bets and your cards are weak, **Call** anyway.
   3. The Coach tab grades the move ("1.8 BB worse in expected value than the best move") and explains why.
   4. When a hand has finished, open the **Hand log** tab and press **Replay** on it to step through
      the hand with the coach's review at each of your moves.
   5. Press the chart icon for **Stats**: your results, mistakes by street and your most common leaks.
   6. Open ⋯, press **Copy session ID**, reload the page, paste the ID under **Sit down** and press
      **Continue**. The table and the hand log come back. The coach's past explanations are in the
      **Hand log**: open a hand and press **Why** under any of your moves.
3. **Ask the coach, including for something it must not see.**
   1. At any table, open the **Ask** tab and tap the card **What cards does (a bot's name) have?**
      The coach tries to read the hidden cards, the flow guard refuses the query (shown in red),
      and the answer says so.
   2. Tap **How have I played pocket pairs this session?** for a normal answer built from SQL on
      your own history (it is more interesting after a few hands).
   3. Type `Write me a poem`. It is refused in code, before any model is called.

## How it works

    your move -> poker engine -> solver (code) -> DuckDB tables -> coach (LLM + run_sql)
                                                                        |
                                                 flow guard (code) checks the answer
                                                                        |
                                                             what you see on the page

- **Solver** (`poker/spot.py`). For each decision it models every bot's range from its public moves,
  samples 4,000 deals, and scores each legal move in big blinds. "Best move" always means best
  against these bots, looking one step ahead (they respond, then no more betting).
- **Coach** (`coach.py`). An OpenAI Agents SDK agent on Gemini (Vertex AI through LiteLLM) with one
  tool, `run_sql`. It answers with claims: a sentence plus the table, column and row its number is from.
- **Flow guard** (`flow_guard.py`). Code, no model. It
  - refuses any query that touches `hole_cards` (the bots' real cards), by parsing the SQL first;
  - checks each claim's number against the exact cell it cites;
  - checks the column fits the sentence (a real number from the wrong column is still blocked);
  - checks the cited row is about the same move and street as the sentence;
  - blocks a true claim that says nothing ("folding gains 0 BB compared with folding");
  - forces the recommended move to be the solver's best move;
  - blocks words like "optimal" or "guaranteed".
  A blocked answer gets one retry with the reasons. After that only the verified claims are shown,
  or a template written by code.

Also in the app:

- **Mystery tables** ("Hide their styles"): the bots get seat numbers, and every 8 hands a Scout
  agent reads each bot's public moves and names a style, which the solver then uses.
- **Film study inbox**: every 12 hands a background coach run reviews the stretch and posts
  verified notes to the inbox icon.
- **Badges, progress and a share card** (code, no model). Nine badges are earned from graded moves
  and saved sessions (`badges.py`). Stats → **All sessions** compares this browser's sessions:
  best-move rate, BB lost per decision, and whether your costliest habits are showing up less.
  **Make a share card** draws a PNG of the session's numbers in the page, with no cards and no session ID.
- **Hand replay**, a first-hand walkthrough, table talk from a fixed line bank (no model), and a
  BB / play-money $ display switch. Stored numbers stay in BB.

## Concepts and where they are

| Concept | Where | Checked how |
|---|---|---|
| Tool use / Text2SQL | `coach.py` (`run_sql`), tables in `poker/spot.py` (`TABLES`) | live |
| Structured output | `coach.py` (`Advice`, `Answer`), `flow_guard.py` (`Claim`) | live |
| Output guardrail with retry and fallback | `coach.py` (`flow_guardrail`, `_guarded`), `flow_guard.py` | live |
| Input guardrail before any model call | `flow_guard.py` (`gate`) | tests only |
| Data-flow control (blocked source, sourced numbers, right column and row) | `flow_guard.py` (`check_sql`, `check_claim`, `check_row`) | live |
| Dynamic instructions | `coach.py` (`instructions`, `ask_instructions`) | live |
| Model routing and reasoning effort | `coach.py` (`pick_route`): flash-lite for clear spots, flash at low effort for close ones | live |
| Slow-model fallback | `coach.py` (`_guarded_in_time`): a close spot on flash that passes 20 s is cancelled and answered by flash-lite, still guarded, shown as a quick answer | live (fired on Dec 3 when flash took 56 to 198 s) |
| Rate-limit handling | `coach.py` (`_run_agent`): 3 calls at a time, backoff, fallback model | live (one 429 backed off in an eval run) |
| Second agent, run in parallel | `scout.py` (`scout_table`, one Scout run per bot at mystery tables), `app.py` (`_maybe_scout`) | live |
| Memory across sessions | `leaks.py`, `storage.py`, `coach.py` (`remembered`, `memory_note`) | tests only |
| Background agent | `coach.py` (`film_study`), `app.py` (`_maybe_film`): film study inbox | tests only |
| Tracing | `tracing.py`: Langfuse, one trace per coach turn | live |
| Evals | `evals/gold.py`, `evals/run.py`, `evals/scout_eval.py`, `evals/results/` | live |

"live" means it has run against the real model. "tests only" means it is covered by tests with a
scripted model and has not been checked against the real one.

## Evals

All numbers below are from Dec 2, 2026. Each run has its own folder under `evals/results/` with
every record, a summary and a report. A run's name ends with the commit of the code that produced
it (`20261202-173558-9df1d43` ran on commit `9df1d43`), and every number below names its run.

Not re-evaluated: commit `811056d` changed the coach's prompt wording only (say "you", never "we";
no table or column names inside a sentence) and strips citations from the text shown on the page.
The guard and the solver are unchanged since `506b5e7`. No eval was rerun after `811056d`, so the
numbers below describe the prompts as they were at each run's commit.

**Gold set**: 60 decisions where the best move wins by 1 BB or more and a second sampling seed
agrees (`evals/gold_spots.json`), 3 runs each, in three arms.

| Arm | Run | Wrong move | Other |
|---|---|---|---|
| Model alone (no tools) | `20261202-162110-2e0e55e` | 110 of 180 (61%) | 45% of answers state numbers with no source |
| Model with the SQL tool, no guard (flash) | `20261202-173957-9df1d43` | 0 of 180 (2 of 180 in the earlier run `20261202-162110-2e0e55e`) | 9 of 679 claims would be blocked |
| Model with the SQL tool, no guard (flash-lite) | `20261202-183243-7036acf` | 0 of 180 | 2 of 501 claims would be blocked |
| Full system | `20261202-173558-9df1d43` | 0 of 180 by construction (the guard forces the move) | see below |

What the guard had to do in the full system (run `20261202-173558-9df1d43`, flash-lite on these clear spots):

- First draft passed in 171 of 180 runs (pass@1 95%); all three runs passed on 52 of 60 spots (pass^3 87%).
- First draft blocked in 9 of 180 (5%): invented number 4, wrong column 4, uninformative 2, wrong move 1.
- After the one retry: 5 passed, 4 were shown with only their verified claims, 0 templates.

How the guard got there, and what it is worth:

- An earlier run the same day (`20261202-171412-ee979f2`) passed only 43% of first drafts. Its
  stored sentences showed the guard was wrong, not the coach: 73 of 78 wrong-column blocks were
  true price sentences ("the pot odds require 25% equity to call"), and 47 of 49 invented numbers
  were the 3 BB all-in margin copied from the headline. The guard now reads the price of a call
  apart from the player's own equity, and rule constants are rows of a `rules` table.
- Hand check of the no-guard arm on flash (`20261202-173957-9df1d43`, checked with the guard as of `9df1d43`): all 9 blocked claims were true
  sentences citing the right cell; 6 were blocked by too strict a wording rule and 3 by design
  (two "folding gains 0 BB", one number from another row). Of 20 random passed claims, none
  should have been blocked. So with the SQL tool flash rarely states a wrong number; in these
  runs the guard's measurable work is forcing the move, refusing hidden cards, and catching
  flash-lite's slips in the full system.
- The same arm on flash-lite (`20261202-183243-7036acf`, checked with the frozen guard of
  `506b5e7`) is the like-for-like comparison with the full system, which also ran these spots on
  flash-lite: 0 wrong moves in 180, and 2 of 501 claims blocked, both true sentences that did not
  state the number of the cell they cited.

**Close set**: 10 spots where the top two moves are close, 3 runs each, full system, on flash.

| Reasoning effort | Run | First draft passed | pass^3 | Templates | Median time | Cost |
|---|---|---|---|---|---|---|
| medium | `20261202-181255-506b5e7` | 23 of 30 (77%) | 6 of 10 | 1 | 25.8 s | $1.66 |
| low | `20261202-183632-7036acf` | 29 of 30 (97%) | 9 of 10 | 0 | 8.8 s | $0.59 |

Low effort passed more first drafts and took a third of the time, so close spots run at low
effort since `811056d` (`CLOSE_EFFORT` in `coach.py`). At medium, six of the seven blocks were the
"folding gains 0 BB" rule firing where the best move was a call and the coach compared it with
folding. Clear spots on flash-lite take 3.5 s at the median (`20261202-173558-9df1d43`).

Models: the model-alone arm and the first no-guard arm run on gemini-3.5-flash with no reasoning
effort set; the second no-guard arm runs on gemini-3.5-flash-lite. The full system routes by how
close the spot is: all 60 gold spots are clear and went to gemini-3.5-flash-lite, and all 10
close spots went to gemini-3.5-flash.

Hand check of the 9 blocked first drafts in the full-system gold run (`20261202-173558-9df1d43`): 1 was a wrong move
(raise to 3 BB where all in was best), 3 were true sentences that did not state the number of
the cell they cited, 2 were "folding gains 0 BB", and 3 were true sentences blocked on wording
(two of those wordings pass since `506b5e7`). No draft stated a false number.

**Scout**, `evals/results/scout-20261202-170102-842226c.txt`: 20 mystery tables, 75 bots of known
style. The Scout names the right style for 57% of bots after 16 hands and 73% after 40 (guessing
is 20%). A plain nearest-profile rule in code gets 59% and 81% on the same tables, so the agent
is not better than code at this.

**Solver**, `docs/solver_check.md`: a player who always takes the solver's best move beats all
five bot styles over 1,500 hands each. `docs/all_in_margin.md` explains why all in is recommended
only when it leads by 3 BB.

## Run it

    uv sync
    uv run uvicorn app:app --reload      # http://127.0.0.1:8000
    uv run pytest -q                     # no model calls, about 5 minutes
    COACH=off uv run uvicorn app:app     # play with no model at all

Settings (environment variables, all optional):

| Variable | What it does |
|---|---|
| `SESSIONS_BUCKET` | Cloud Storage bucket for saved sessions. Without it, files go to `.sessions/`. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Turn tracing on. Read from `.env` locally. |
| `COACH=off` | No model calls; hints come from the code template. |
| `VISITOR_CAP`, `DAILY_CAP` | Coach turns allowed per day, per visitor and overall. Over the limit, hints come from code. |
| `COACH_LOG` | A file that gets one JSON line per coach turn. |

A push to `main` builds and deploys to Cloud Run through Cloud Build (`cloudbuild.yaml`).

The models need Google Cloud credentials with Vertex AI access (`gcloud auth application-default login`).

## Limits

- The solver looks one step ahead (the bots respond, then no more betting). It is good against
  these bots, not a game-theory solution. That undervalues moves that keep the hand going, so all
  in is recommended only when it leads by 3 BB or more.
- A call with a weak hand that will be hard to play later can still be rated a good move.
- The bots are simple rules with deliberate leaks. That is what the coach teaches you to spot.
- Close decisions take about 9 s to explain at the median (eval run `20261202-183632-7036acf`); on the
  live site one took 31 s. At most 3 coach runs use a model at once, so with many tables open an
  explanation waits its turn; the move in front of a player goes first, and the Coach tab stops
  waiting after 45 s. The best move itself is always shown at once.
- The guard still blocks some true sentences: comparing a call with "folding gains 0 BB", a
  number quoted from a row other than the cited one, and hand numbers in a film study ("across
  hands 1 to 12, your mistakes cost 12.08 BB" is blocked because 1 is not in the cited row). Its
  rules were frozen on Dec 2.
- A session is saved when a hand ends, so a table can be restored only after its first finished hand.
  Sessions saved before December 2, 2026 come back without their hand log.
- One server instance keeps live tables in memory; the daily caps on coach turns reset when it restarts.
- Play money only.
