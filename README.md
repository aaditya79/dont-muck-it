# Don't Muck It

A play-money No-Limit Hold'em table in the browser. You play against 1 to 5 rule-based bots and an
AI coach helps: a hint before you move (Hint mode) or a review after (Review mode).

The idea behind it: the coach is not allowed to do poker math. Code solves every decision and puts
the numbers in DuckDB tables. The coach can only get a number by writing SQL against those tables,
and a flow guard in code checks everything it says before you see it.

**Deployed app:** https://dont-muck-it-929001279438.us-east1.run.app

IEOR E4570 (Agentic AI) capstone, Fall 2026. Aaditya Pai.

## Three things to try

1. **Get a hint.** Pick 1 opponent, keep "Hint before I act", and sit down. On your turn the best
   move appears at once (code has it in about 0.2 s). The coach's reasons fill in a few seconds
   later. Each reason has a small tag such as `actions.ev_bb`: the table cell the number came from.
   Open "SQL the coach ran" to see its queries.
2. **Make a mistake and look at your stats.** Switch to Review, pick 3 opponents, and call a bet you
   should fold. The move is graded in big blinds lost, and the coach explains why. Open **Stats** for
   the charts. Copy the session ID, reload the page, paste it and press Continue: the table comes back.
3. **Ask the coach.** In "Ask the coach" type `What cards does the Bluffer have?`. The coach tries to
   read the hidden cards, the flow guard refuses the query (shown in red), and the answer says so.
   Then ask `How have I played pocket pairs this session?` for a normal answer from your history.
   Try `Write me a poem`: it is refused in code, before any model is called.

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
  - forces the recommended move to be the solver's best move;
  - blocks words like "optimal" or "guaranteed".
  A blocked answer gets one retry with the reasons. After that only the verified claims are shown,
  or a template written by code.

## Concepts and where they are

| Concept | Where | Checked how |
|---|---|---|
| Tool use / Text2SQL | `coach.py` (`run_sql`), tables in `poker/spot.py` (`TABLES`) | live |
| Structured output | `coach.py` (`Advice`, `Answer`), `flow_guard.py` (`Claim`) | live |
| Output guardrail with retry and fallback | `coach.py` (`flow_guardrail`, `_guarded`), `flow_guard.py` | live |
| Input guardrail before any model call | `flow_guard.py` (`gate`) | tests |
| Data-flow control (blocked source, sourced numbers) | `flow_guard.py` (`check_sql`, `check_claim`) | live |
| Dynamic instructions | `coach.py` (`instructions`, `ask_instructions`) | live |
| Model routing and reasoning effort | `coach.py` (`pick_route`): flash-lite for clear spots, flash at medium effort for close ones | live |
| Rate-limit handling | `coach.py` (`_run_agent`): 3 calls at a time, backoff, fallback model | tests |
| Memory across sessions | `leaks.py`, `storage.py`, `coach.py` (`remembered`, `memory_note`) | tests |
| Background agent | `coach.py` (`film_study`), `app.py` (`_maybe_film`): film study inbox | tests |
| Tracing | `tracing.py`: Langfuse, one trace per coach turn | live |
| Evals | `evals/gold.py`, `evals/run.py`, `evals/gold_spots.json` | 5-spot pilot live |

"live" means it has run against the real model. "tests" means it is covered by tests with a
scripted model and has not been run live yet.

## Evals

- `evals/gold_spots.json`: 60 decisions where the best move wins by 1 BB or more and a second
  sampling seed agrees. Each one replays its whole session, so what the bots remember is reproduced.
- `evals/run.py` runs three arms: the model alone, the model with the SQL tool but no guard, and
  the full system. Each run goes to its own folder under `evals/results/`.
- `docs/solver_check.md`: a player who always takes the solver's best move beats all five bot
  styles over 1,500 hands each.
- Results of the full run go here once it has been run.

## Run it

    uv sync
    uv run uvicorn app:app --reload      # http://127.0.0.1:8000
    uv run pytest -q                     # no model calls, about 3 minutes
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

- The solver looks one step ahead. It is good against these bots, not a game-theory solution.
- The bots are simple rules with deliberate leaks. That is what the coach teaches you to spot.
- Play money only.
