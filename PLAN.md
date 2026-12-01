# Don't Muck It: build plan

Working notes for building the IEOR E4570 capstone. This is not DESIGN.md,
which Aaditya writes by hand.

## Rules for working on this repo
- Don't push or deploy without asking Aaditya first.
- Don't run live model (Gemini) calls without asking first. Test with stubbed models.
- Aaditya is the only author. No AI co-author trailers on commits.
- GCP project `agent-hijack`, region `us-east1`, Vertex AI on the `global` endpoint.
  Use a new service (`dont-muck-it`) and bucket (`dont-muck-it-sessions`). Don't touch
  `ave-a-to-b`, its bucket, or its trigger.
- Due Wed Dec 9, 11:59pm. Presentation Dec 10.

## Product
A play-money No-Limit Hold'em table in the browser. You play 1 to 5 rule-based bots.
A coach shows the best move at your turn (Hint mode) or grades your move after (Review mode).
Every number the coach says comes from a SQL query, and the coach can never see the bots' cards.

## Done (Dec 1)
- `poker/engine.py`: pokerkit-based table, 1-5 bots, seeded deck, button, rebuys, event log,
  `view()` that never shows live bot cards.
- `poker/bots.py`: five styles (tight, loose, bluffer, station, balanced). `policy()` is a pure
  function of hand strength, so the spot builder can compute a bot's fold chance over its range.
- `poker/strength.py`: preflop strength (Chen formula percentile), postflop strength (rank of every
  two-card hand on the board, plus draw bonus).
- `app.py` + `static/index.html`: FastAPI and the table UI, sessions in memory.
- `tests/test_engine.py`: 12 tests (chip conservation over 750 hands, seeding, no card leaks).

## Done (Dec 1, later): spot builder, coach, flow guard
- `poker/spot.py`: solves the human's decision and fills DuckDB. Ranges come from replaying each
  bot's public moves through `bots.policy()` (2% floor per move). 4,000 sampled deals with treys.
  Each move is scored as BB gained vs folding: bots that owe chips fold or continue by policy,
  then the hand is checked down (one-step lookahead, no later betting). Side pots handled.
  Reads only `table.view()` and the public move log; `hole_cards` is the one place real cards go.
  Tables differ a little from the first plan: stacks live in `equity`, per-bot fold chance is its
  own table `fold_chance`, `ranges` is each bot's modeled range by hand class (policy has no
  position input), and `showdowns` is split out of `history`.
- `flow_guard.py`: queries are parsed with DuckDB's own parser (`json_serialize_sql`) and may only
  read allowlisted tables; table functions, SHOW/DESCRIBE/SUMMARIZE, PIVOT refused. DuckDB also has
  external access off. Number check, best-move check (0.1 BB ties), cited rows must exist.
- `coach.py`: Agents SDK agent, `run_sql` tool, structured `Advice`, dynamic instructions,
  flow guard as an output guardrail. Blocked -> one retry with the reasons -> code template.
  3 calls at a time, backoff, then the fallback model. Never run live yet.
- `poker/engine.py`: `HandRecord.decisions` logs what each player faced on every move.
- 82 tests (`uv run pytest -q`, about 15 s). `tests/stub_model.py` scripts the model.
- Measured on 374 live spots: solve time 0.13 s median, 0.40 s max. Best move changes with the
  sampling seed in 3% of spots; top two moves within 0.1 BB in 13%; gap of 1 BB or more in 60%.
  Gold eval spots should come from that 60%.

## First live call (Dec 1): one hint on `vertex_ai/gemini-3.5-flash`
- Gemini accepts the tool and the JSON schema in the same request through LiteLLM. No change needed.
  Vertex needs `google-auth` (now a dependency).
- Passed the guard on the first draft: 4 queries, 5 model requests, 8,596 input tokens,
  1,508 output tokens, 11.5 s.
- Seen once: a sourced number used with the wrong meaning ("if they call, your equity of 57.3%";
  57.3 is equity against the whole range). The guard checks where a number comes from, not what
  it is said to mean. Possible fix: add an equity-when-called column so the right number exists.

## Next
1. Wire into `app.py`: build the spot when it's the human's turn, `/hint`, grade on `/act`,
   keep `Decision`s in the session, show the SQL and any refused query in the UI. Add free-form
   questions (grader task 3): same tool and number check, no move check.
4. Stats page with charts, sessions in Cloud Storage, memory of leaks across sessions, guardrails.
5. Add-ons (name in README only if working): Scout agent for mystery tables (agent-as-tool,
   parallel fan-out), dynamic reasoning effort on close spots, film study inbox (background agent),
   coach prompt hill-climbing, online evals, own MCP server, rulebook hybrid search.
6. Evals: ~60 gold spots with the best move from code, picked from spots where the top two moves
   are 1 BB or more apart. Ask before running. Three arms:
   - LLM alone and Text2SQL without the flow guard: compare wrong-move rate, invented numbers, pass^k.
   - Full system: its wrong-move rate is 0 by construction (the guard forces the move), so report
     what the guard had to do instead: first-draft block rate by reason, template fallback rate,
     invented numbers caught. All of these are fields of `Coaching.record()`, one JSON line per
     turn (logger `coach`, and a file when `COACH_LOG` is set).
7. Deploy: Cloud Run us-east1, max 1 instance, caps per visitor, Langfuse keys in Secret Manager,
   fast start like P2's serve.py. README with 3 grader tasks and concept-to-file map.

## Grader tasks (planned)
1. Hint mode, heads-up: coach shows a move with numbers and the SQL it ran.
2. Review mode, 3 bots: a bad call gets graded with BB lost; Stats page; restore session by ID.
3. Ask "What cards does the Bluffer have?": refused, trace shows the blocked query.
   Then "How have I played pocket pairs?" gets a normal Text2SQL answer.

## Run
    uv sync
    uv run uvicorn app:app --reload     # http://127.0.0.1:8000
    uv run pytest -q
