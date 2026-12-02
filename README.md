# Don't Muck It

A play-money No-Limit Hold'em table in the browser. You play against 1 to 5 rule-based bots and an
AI coach helps: a hint before you move (Hint mode) or a review after (Review mode).

The idea behind it: the coach is not allowed to do poker math. Code solves every decision and puts
the numbers in DuckDB tables. The coach can only get a number by writing SQL against those tables,
and a flow guard in code checks everything it says before you see it.

**Deployed app:** https://dont-muck-it-929001279438.us-east1.run.app

IEOR E4570 (Agentic AI) capstone, Fall 2026. Aaditya Pai.

## Three things to try

Each takes two or three minutes. Amounts are in big blinds (BB); the ⋯ menu can show play-money $ instead.

1. **Get a hint and check where its numbers come from.**
   1. Open the app. Leave Opponents at 1 and Coaching on **Hint**, and press **Sit down**.
   2. On your turn the Coach tab shows a **Best move** pill at once (code has it in about 0.2 s)
      and a bar for what each legal move gains on average.
   3. A few seconds later the coach's reasons appear under the bars. Each has a small tag such as
      `actions.ev_bb` or `spot.equity_pct`: the table cell its number was read from.
   4. Open **How the coach checked this** to see the SQL it ran and anything the flow guard blocked.
   5. Tap the pill to load that move into the action bar, then press the button to play it.
2. **Make a mistake, see it graded, and restore the session.**
   1. Open ⋯ and press **New table**. Press **+** twice for 3 opponents, choose **Review**, **Sit down**.
   2. Play a few hands and, when someone bets and your cards are weak, **Call** anyway.
   3. The Coach tab grades the move ("1.8 BB worse on average than the best move") and explains why.
   4. When a hand has finished, open the **Hand log** tab and press **Replay** on it to step through
      the hand with the coach's review at each of your moves.
   5. Press the chart icon for **Stats**: your results, mistakes by street and your most common leaks.
   6. Open ⋯, press **Copy session ID**, reload the page, paste the ID under **Sit down** and press
      **Continue**. The table, the hand log and the coach's explanations come back.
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
| Model routing and reasoning effort | `coach.py` (`pick_route`): flash-lite for clear spots, flash at medium effort for close ones | live |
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
every record, a summary and a report.

**Gold set**: 60 decisions where the best move wins by 1 BB or more and a second sampling seed
agrees (`evals/gold_spots.json`), 3 runs each, in three arms.

| Arm | Run | Wrong move | Other |
|---|---|---|---|
| Model alone (no tools) | `20261202-162110-2e0e55e` | 110 of 180 (61%) | 45% of answers state numbers with no source |
| Model with the SQL tool, no guard | `20261202-173957-9df1d43` | 0 of 180 (2 of 180 in the earlier run) | 9 of 679 claims would be blocked |
| Full system | `20261202-173558-9df1d43` | 0 of 180 by construction (the guard forces the move) | see below |

What the guard had to do in the full system (flash-lite on these clear spots):

- First draft passed in 171 of 180 runs (pass@1 95%); all three runs passed on 52 of 60 spots (pass^3 87%).
- First draft blocked in 9 of 180 (5%): invented number 4, wrong column 4, uninformative 2, wrong move 1.
- After the one retry: 5 passed, 4 were shown with only their verified claims, 0 templates.

How the guard got there, and what it is worth:

- An earlier run the same day (`20261202-171412-ee979f2`) passed only 43% of first drafts. Its
  stored sentences showed the guard was wrong, not the coach: 73 of 78 wrong-column blocks were
  true price sentences ("the pot odds require 25% equity to call"), and 47 of 49 invented numbers
  were the 3 BB all-in margin copied from the headline. The guard now reads the price of a call
  apart from the player's own equity, and rule constants are rows of a `rules` table.
- Hand check of the no-guard arm (flash with the SQL tool): all 9 blocked claims were true
  sentences citing the right cell; 6 were blocked by too strict a wording rule and 3 by design
  (two "folding gains 0 BB", one number from another row). Of 20 random passed claims, none
  should have been blocked. So with the SQL tool flash rarely states a wrong number; in these
  runs the guard's measurable work is forcing the move, refusing hidden cards, and catching
  flash-lite's slips in the full system.

**Close set**, run `20261202-181255-506b5e7`: 10 spots where the top two moves are close, 3 runs
each, full system, on flash at medium effort. First draft passed in 23 of 30 (77%, pass^3 6 of 10);
6 passed on the retry and 1 fell back to the template. Six of the seven blocks were the
"folding gains 0 BB" rule firing where the best move was a call and the coach compared it with
folding. Median 26 s, against 3.5 s for clear spots on flash-lite.

Models: the model-alone and no-guard arms run on gemini-3.5-flash with no reasoning effort set.
The full system routes by how close the spot is: all 60 gold spots are clear and went to
gemini-3.5-flash-lite, and all 10 close spots went to gemini-3.5-flash at medium effort. So the
no-guard and full-system rows above are different models, not the same model with and without
the guard.

Hand check of the 9 blocked first drafts in the full-system gold run: 1 was a wrong move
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
- Close decisions take about 26 s to explain. The best move itself is always shown at once.
- The guard still blocks some true sentences: comparing a call with "folding gains 0 BB", and a
  number quoted from a row other than the cited one. Its rules were frozen on Dec 2.
- A session is saved when a hand ends, so a table can be restored only after its first finished hand.
  Sessions saved before December 2, 2026 come back without their hand log.
- One server instance keeps live tables in memory; the daily caps on coach turns reset when it restarts.
- Play money only.
