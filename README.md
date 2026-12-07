# Don't Muck It

A play-money No-Limit Hold'em table in the browser. You play against 1 to 5 rule-based bots and an
AI coach helps: a hint before you move (Hint mode) or a review after (Review mode).

The idea behind it: the coach is not allowed to do poker math. Code solves every decision and puts
the numbers in DuckDB tables. The coach can only get a number by writing SQL against those tables,
and a flow guard in code checks everything it says before you see it.

**Deployed app:** https://dont-muck-it-929001279438.us-east1.run.app

IEOR E4570 (Agentic AI) capstone, Fall 2026. Aaditya Pai.

A hint on the live site: code's best move and the bars appear at once, the coach's checked explanation follows (the wait is shown sped up 4×), then the move is played.

![Hint mode on a close preflop spot with queen-five suited on the button: the Best move pill (Raise to 2 BB), a bar for each legal move and the price meter ("Close: players still to act · your share if you call 46.5% vs need 38.4%") appear at once; skeleton lines and a "sped up 4×" label show the coach working; then a quick answer arrives with checked claims including "Raising to 2 BB gains 0.42 BB compared with folding" (actions.ev_bb) and "You win 35.1% at showdown against their range" (spot.equity_pct); the player raises to 2 BB, the 2 BB bet sits above their cards, and the bots fold.](docs/media/hint.gif)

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

Each row leads with the concept's name on the course's concept menu, then what we built.

| Concept (course menu name) | What we built | Where | Checked how |
|---|---|---|---|
| Text2SQL | The coach writes its own DuckDB queries through the `run_sql` tool and answers only from the rows they return | `coach.py` (`run_sql`), tables in `poker/spot.py` (`TABLES`) | live |
| Permissions on your data access | `hole_cards` (the bots' real cards) is a blocked source: every query is parsed before it runs and must be one SELECT on the allowed tables | `flow_guard.py` (`check_sql`, `BLOCKED`) | live |
| Structured output | Answers are typed claims, each a sentence plus the cell it cites (value, table, column, row) | `coach.py` (`Advice`, `Answer`), `flow_guard.py` (`Claim`) | live |
| Guardrails (output) | The flow guard checks each claim against its exact cell, column and row, the move against the best move code computed, and blocks overclaiming; a blocked answer is retried, then trimmed or replaced by a template written by code | `flow_guard.py` (`check_claim`, `check_row`), `coach.py` (`flow_guardrail`, `_guarded`) | live |
| Guardrails (input) | `gate` turns away empty, overlong, off-topic and rule-changing questions in code, before any model call | `flow_guard.py` (`gate`), called from `coach.py` (`answer_question`) | tests only |
| Dynamic instructions | The prompt is built per turn from the spot: street, bet or raise wording, a held-back all in, unknown opponent styles, a remembered habit | `coach.py` (`instructions`, `ask_instructions`) | live |
| Router pattern; Dynamic reasoning effort | `pick_route`: flash-lite for clear spots, flash at low reasoning effort for close ones (gap under 1 BB) | `coach.py` (`pick_route`, `CLOSE_EFFORT`) | live |
| Slow-model fallback (not on the menu) | A close spot on flash that passes 20 s is cancelled and answered by flash-lite, still guarded, shown as a quick answer | `coach.py` (`_guarded_in_time`) | live (fired on Dec 3 when flash took 56 to 198 s) |
| Rate-limit handling (not on the menu) | 3 model calls at a time, backoff, fallback model | `coach.py` (`_run_agent`) | live (one 429 backed off in an eval run) |
| Parallel fan-out | At mystery tables, one Scout run per bot, all at once (`asyncio.gather`) | `scout.py` (`scout_table`), `app.py` (`_maybe_scout`) | live |
| Inbox + background agents | Film study: every 12 hands a background task reviews the stretch and posts verified notes to the player's inbox | `coach.py` (`film_study`), `app.py` (`_maybe_film`, `_inbox`) | tests only |
| Memory across sessions | Leaks from a player's earlier sessions are merged into a `leaks` table; code writes a one-line note and the coach adds a cited claim when a spot fits a past habit | `leaks.py`, `storage.py`, `coach.py` (`remembered`, `memory_note`) | tests only |
| Tracing (Langfuse); menu name: "Tracing w/ OpenTelemetry or another standard hooked into an observability tool like Langfuse" | OpenTelemetry spans exported to Langfuse: one trace per coach turn, with the model and `run_sql` calls, each SQL check and each guard verdict | `tracing.py` | live |
| An offline eval suite; pass@1, pass@k, pass^k | Gold set (60 clear spots) and close set (10 spots), 3 runs per spot; we report pass@1 and pass^3 (not pass@k) | `evals/gold.py`, `evals/run.py`, `evals/scout_eval.py`, `evals/results/` | live |

"live" means it has run against the real model. "tests only" means it is covered by tests with a
scripted model and has not been checked against the real one.

## Evals

Each run has its own folder under `evals/results/` with every record, a summary and a report. A run's
name ends with the commit of the code that produced it, and every number below names its run.

**Full system at the deployed commit** (`aa5bff8`, Dec 6, 2026), 3 runs per spot, routed as shipped:
clear spots go to gemini-3.5-flash-lite, close spots to gemini-3.5-flash at low reasoning effort (after
20 s a close spot gets a quick answer from flash-lite). A run passes when the flow guard blocks nothing
in its first draft.

| Set | Run | pass@1 | pass^3 | Blocked first drafts | Wrong moves | Time: median / p90 / max | Cost |
|---|---|---|---|---|---|---|---|
| Gold: 60 spots | `20261206-041435-aa5bff8` | 175 of 180 (97%) | 55 of 60 (92%) | 5 | 0 of 180 | 3.6 / 5.8 / 9.0 s | $0.75 |
| Close: 10 spots | `20261206-041851-aa5bff8` | 28 of 30 (93%) | 9 of 10 (90%) | 2 | 0 of 30 | 9.5 / 12.0 / 16.1 s | $0.66 |

- **Gold set**: 60 decisions where the best move wins by 1 BB or more and a second sampling seed
  agrees (`evals/gold_spots.json`); all 60 are clear spots. **Close set**: 10 spots where the top
  two moves are close (`evals/close_spots.json`).
- The 7 blocked first drafts: 5 cited a cell whose number the sentence doesn't state (an expected
  value of 0 BB for a fold 3 times, a rank twice), 1 added a raise size (285.5 BB) that isn't in the
  cited row, and 1 stated 48.8% for a cell that holds 28.2%. After the one retry, 3 passed and 4 were
  shown with only their verified claims. No answer fell back to the code-written template.
- Wrong moves: none. No first draft proposed a move other than code's, and the guard forces
  code's move anyway.
- No provider errors, no rate limits (429) and no quick answers in either run.
- The hint and review prompts are byte-identical to those of the previous run at `a4659d9`
  (`tests/test_prompt_freeze.py`); the changes since then touch only the film study and Ask.

**What the tools and the guard add** (Dec 2, 2026, earlier commits, gold set, 3 runs per spot;
not rerun since):

| Arm | Run | Wrong move | Other |
|---|---|---|---|
| Model alone (no tools) | `20261202-162110-2e0e55e` | 110 of 180 (61%) | 45% of answers state numbers with no source |
| Model with the SQL tool, no guard (flash) | `20261202-173957-9df1d43` | 0 of 180 (2 of 180 in the earlier run `20261202-162110-2e0e55e`) | 9 of 679 claims would be blocked |
| Model with the SQL tool, no guard (flash-lite) | `20261202-183243-7036acf` | 0 of 180 | 2 of 501 claims would be blocked |

- Hand check of the no-guard arm on flash (`20261202-173957-9df1d43`): all 9 blocked claims were
  true sentences citing the right cell; 6 were blocked by too strict a wording rule and 3 by design
  (two "folding gains 0 BB", one number from another row). So with the SQL tool flash rarely
  states a wrong number; the guard's measurable work is forcing the move, refusing hidden cards,
  and catching flash-lite's slips.
- Close spots run at low effort because medium passed fewer first drafts and took three times as
  long: 23 of 30 at 25.8 s median (`20261202-181255-506b5e7`) against 29 of 30 at 8.8 s
  (`20261202-183632-7036acf`).

Earlier full-system runs, kept for the record: `20261202-173558-9df1d43`, `20261202-181255-506b5e7`,
`20261202-183632-7036acf`, `20261204-011102-fc75821` and `20261204-011559-fc75821`.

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
- Close decisions take 9.5 s to explain at the median (eval run `20261206-041851-aa5bff8`); on the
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
