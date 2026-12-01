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

## Next
1. Spot builder (`poker/spot.py`): at each human decision, fill DuckDB tables:
   - `spot` (street, board, hero cards, pot, to_call, stacks, position)
   - `equity` (hero win chance vs each active bot's modeled range, Monte Carlo with treys)
   - `actions` (each legal move with expected gain in BB; fold chance per bot from `policy()`)
   - `ranges` (style starting hands by position)
   - `history` (past hands, hero move, best move, BB lost)
   - `hole_cards` (bots' real cards, BLOCKED)
2. Coach (`coach.py`): OpenAI Agents SDK + LiteLLM, `vertex_ai/gemini-3.5-flash`. Writes SQL,
   returns structured output {move, size, reasons, cited_rows}.
3. Flow guard (`flow_guard.py`), source/sink rules in code:
   - SELECT only; any query touching `hole_cards` refused before it runs.
   - Every number in the coach's message must match a value in a result row from this turn.
     Otherwise block, retry once, then fall back to a template.
   - Recommended move must equal the top row of `actions` (ties within 0.1 BB allowed).
   - Showdown cards enter `history` only after the hand ends.
4. Stats page with charts, sessions in Cloud Storage, memory of leaks across sessions, guardrails.
5. Add-ons (name in README only if working): Scout agent for mystery tables (agent-as-tool,
   parallel fan-out), dynamic reasoning effort on close spots, film study inbox (background agent),
   coach prompt hill-climbing, online evals, own MCP server, rulebook hybrid search.
6. Evals: ~60 gold spots with best move from code. Three arms: LLM alone, Text2SQL without
   flow guard, full system. Metrics: wrong-move rate, invented numbers, pass^k. Ask before running.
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
