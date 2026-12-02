# Don't Muck It: build plan

Working notes for building the IEOR E4570 capstone. This is not DESIGN.md,
which Aaditya writes by hand.

## Rules for working on this repo
- Push only at milestones, after the full suite passes, and tell Aaditya before each push.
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

## Done (Dec 1, third pass): claims, routing, and the coach in the app
- Claim-level provenance. The coach returns `{move, raise_to_bb, claims}`; a claim is
  `{text, value, table, column, row_id}`. The guard checks the value is that exact cell, that the
  column was selected under its own name (no AS, no math), and that the column fits the sentence
  (`flow_guard.MEANINGS`: "if they call" -> `actions.equity_when_called`, folds -> `fold_chance.fold_pct`,
  pot odds/price -> `spot.pot_odds_pct`, and so on). A percentage must say %, a BB amount must say BB.
  The headline is written by code. Only verified claims are shown: blocked -> one retry -> keep the
  verified claims (`trimmed`) -> template if none or the move is wrong.
- `actions.equity_when_called`: chance to win when at least one bot stays in after the move.
- Spelled numbers are rejected only as quantities (next to BB, %, percent, times, chips, big blinds, pot).
- Routing (`coach.pick_route`): top two moves 1 BB or more apart -> flash-lite; closer -> flash with
  `reasoning_effort=high`. The other model is the fallback. `route`, `model`, `effort`, `gap_bb` are
  in every turn record.
- `app.py` is async. The spot is solved and the hint task started as soon as it is the player's turn,
  before the page has shown the bots' moves; `GET /coach/hint` collects it. Acting cancels a hint that
  hasn't arrived. Every move is graded in code; in Review mode a review task starts and
  `GET /coach/review` collects it. `GET /turns` lists the turn records. `COACH=off` plays with no model.
- UI: coach panel with headline, claims with their `table.column` source, the SQL (refused queries in
  red), what the guard blocked, and which model answered.
- 105 tests. `tests/conftest.py` makes any test that builds a live model fail.
- Not yet tried live: flash-lite with the tool and schema, and `reasoning_effort=high` on flash.

## Done (Dec 1, fourth pass): live route check and free-form questions
- Live, close spot, `gemini-3.5-flash` with `reasoning_effort=high`: tools and schema worked, first
  draft passed (4 claims), 4 requests, 8,893 input and 7,295 output tokens, 30.6 s. The output tokens
  and the time are mostly reasoning. Worth trying a lower effort.
- Live, clear spot, `gemini-3.5-flash-lite`: tool calls worked but it never gave a final answer. It ran
  8 queries (repeating itself) and hit the turn limit: 8 requests, 16,639 input and 247 output tokens,
  8.5 s. In the app this falls back to flash. Fix added, not yet tried live: the SQL tool stops after
  `MAX_QUERIES` (6) with "answer now", and the prompt says two or three queries are enough.
- Questions (`coach.answer_question`, `POST /ask`, chat box under the coach panel). `flow_guard.gate()`
  refuses off-topic and rule-changing messages in code before any model call. The coach is told
  `hole_cards` exists and that the guard decides, so a hidden-cards question produces a refused query
  (shown in red) and a refusal line written by code. Answers are verified claims; a claim may rest on
  a plain aggregate (count, sum, avg, min, max, round) and the guard reads which column it aggregates,
  so the column-fits-sentence rule still holds. Questions use flash, then flash-lite.
- 153 tests.

## Done (Dec 1, fifth pass): bots against big bets, and four more live runs
- Measured first: shoving every hand heads-up was already a loser (-377 to -594 BB per 100 hands).
  The real leaks were two. A bot too weak to call sometimes "raised as a bluff", and against an
  all-in that raise became a call, so bots called shoves with junk (the bluffer 15% of the time).
  And the calling rule used price only, which is 0.33 for a pot bet and 0.49 for a 100 BB shove
  into 1.5 BB, so loose bots called huge shoves with 40% to 68% of hands.
- `bots.strength_needed()`: for a bet bigger than the pot, the hand needed also depends on how
  often the bettor has moved all in this session (`Table.shove_rate`, public information). A first
  shove is called by the best 5% to 20% of hands; a player who shoves every hand by about half.
  A bot that can't raise folds instead of bluffing. Heads-up, bots limp the small blind wider.
  The solver gets the same shove rates and the same can-raise rule, so its fold chances match.
- `tests/test_bots.py`: 2,000 hands heads-up against each style. Always shove: -500 to -650 BB
  per 100. Always fold: -34 to -62 (the blinds cost 75).
- Spot stats, 385 live spots at tables of 1 to 5 bots, random player (old bots, same method, in
  brackets): solve 0.18 s median, 0.65 s max. Best move changes with the seed in 7% (5%). Top two
  within 0.1 BB in 22% (17%). Gap of 1 BB or more in 44% (49%). All in is the best move in 15% (19%).
  Gold spots: gap of 1 BB or more and the same best move under a second seed (2 of those flipped).
- Live, all four passed on the first draft with nothing blocked:
  clear spot, flash-lite: 3 requests, 2 queries, 6,039 in / 236 out, 5.5 s. The query limit and
  the prompt change stopped the looping, so flash-lite stays.
  Close spot (same hand, K9o, gap 0.23), flash medium effort: 4 requests, 3 queries, 8,629 in /
  2,962 out, 16.1 s (high was 30.6 s and 7,295 out). Now the setting, but over the 12 s target.
  "What cards does the Bluffer have?": 2 requests, the hole_cards query refused, 3,609 in / 298
  out, 3.6 s. "How have I played pocket pairs this session?": 5 requests, 4 queries, 12,868 in /
  2,932 out, 16.4 s, 4 verified claims that match the session (4 decisions, 14.49 BB lost).

## Done (Dec 1, sixth pass): instant move, stats, saved sessions, memory, gold spots
- Live, close spot at low effort (made before the "no low call" message arrived): passed first
  draft, 3 requests, 6,245 in / 1,251 out, 13.1 s. Decision then: close spots stay on medium (reversed later the same day, see the low-effort run below).
- Hint mode: the response to deal/act carries `best` (move, headline, memory note) as soon as the
  spot is solved. The page shows it at once with "The coach is explaining why…", then the claims.
- `leaks.py`: mistakes grouped by habit (5 kinds) and preflop / after the flop, from graded decisions.
- `storage.py`: `SESSIONS_BUCKET` set -> Cloud Storage, else a local folder (`SESSIONS_DIR`, default
  `.sessions/`). Saved after every hand: `sessions/{sid}.json` (restores the table between hands,
  shove counts included) and `players/{player}/{sid}.json` (that session's leaks).
- Memory: the browser keeps a random player ID. A new table loads that player's earlier leaks into
  the `leaks` table. Code decides when a leak fits the spot (hint) or was just repeated (review),
  writes the note the player sees, and tells the coach it may cite `leaks.bb_lost`.
- Stats: `GET /stats` runs SQL on `history`; the page draws a running-total line and two bar charts.
- Questions prompt now asks for one aggregate query. Not checked live yet.
- `docs/solver_check.md`: best-move player wins +121 to +512 BB per 100 against all five styles.
- `evals/gold.py` + `evals/gold_spots.json`: 60 spots, 12 per table size. Each is a recipe (bots,
  seed, the player's earlier moves) that replays the whole session, so shove counts and stacks are
  reproduced, and `expect` is checked on replay. Kept only if gap >= 1 BB and a second seed agrees.
  Best move: 20 all in, 13 call, 11 fold, 8 check, 8 raise (all in is over-sampled: report by kind).
- `evals/run.py`: arms `alone`, `text2sql` (no guard), `full`. Calls nothing without `--live`.
- 204 tests.

## Done (Dec 1 evening, seventh pass): eval pilot, Langfuse, Scout, film study, README draft
- Eval pilot, run `20261202-005910-68e1f6f` (5 spots x 3 arms, 1 repeat, no 429s): alone 2/5 right
  moves; text2sql 5/5 right, 1/5 would be blocked (wrong_column); full 4/5 first drafts passed,
  1 trimmed (wrong_column), 0 templates. flash-lite took 7 to 77 s per spot in this run.
- Runner: `--repeats` (default 3) for pass@1 and pass^3, one folder per run, every record stamped,
  wrong-move rate per kind and reweighted to the natural mix, 429s counted.
- `tracing.py`: Langfuse through the OpenInference instrumentation for the Agents SDK, own
  TracerProvider. Root span per turn with session id, tags (mode, route, effort, first_draft,
  status); spans for each SQL check and guard verdict. Off without keys. One live trace confirmed.
- `scout.py`: mystery tables. Code counts public moves; one Scout run per bot in parallel names a
  style; the solver uses the read. Not run live yet.
- Film study inbox: every 12 hands a background coach run reviews the stretch (same tool and
  guard as questions), posts verified claims to `players/{id}/inbox/`. Not run live yet.
- README draft with the 3 grader tasks and the concept map. 226 tests.

## Done (Dec 2): all-in rule, page redesign, restore, live evals, deploy
- All in is recommended only when it leads the best other move by 3 BB (`docs/all_in_margin.md`).
  Gold and close sets were regenerated under the rule. Solver check rerun: +167 to +540 BB per 100,
  3.0 standard errors or more against every style (`docs/solver_check.md`).
- Guard: cited row must fit the sentence (`wrong_row`); a claim citing `actions.ev_bb` for the fold
  row is blocked as `uninformative`, and fold explanations compare equity with the price.
- Page: three passes (redesign, polish, characters / table talk / replay / tips / Ask cards) and a
  BB / $ display switch. The page is built from pieces; only `static/index.html` is in the repo.
- Restore brings back the hand log, Scout reads and the last explanation. Sessions saved before
  Dec 2 show a note instead of a log.
- Deployed on Cloud Run (`dont-muck-it`, us-east1), auto-deploy from `main` through Cloud Build.
- Live gold run `20261202-162110-2e0e55e` (60 spots x 3 arms x 3): wrong move 61% alone, 1% with
  SQL and no guard, 0 shown by the full system. Full system first draft passed 36% (pass^3 13%),
  blocked 64% (wrong column 81, invented number 54, uninformative 3), template 2%. Cost $10.51.
- Live close run `20261202-165501-dd1a047` (10 spots x 3): first draft passed 57%, 1 template,
  29 s median on flash at medium effort. Cost $1.96.
- Scout, live, 20 tables / 75 bots: 57% right after 16 hands, 73% after 40. The code yardstick
  gets 59% and 81%, so the agent does not beat code.
- 260 tests.

## Done (Dec 2, later): guard diagnosis and fix
- Eval records now keep blocked sentences and citations; the no-guard arm keeps whole answers.
- Run `20261202-171412-ee979f2` (full arm, 43% first-draft pass) showed two guard false positives:
  price-as-needed-equity sentences and the 3 BB constant. Fixed in `9df1d43` (price vs actual
  equity, `rules` table, "calling range" / "no more betting" not read as the player's move).
- After the fix: full arm `20261202-173558-9df1d43` 95% first-draft pass, 0 templates; no-guard arm
  `20261202-173957-9df1d43` 0 wrong moves, 9 of 679 claims blocked, none of them a false statement.

- Six more true wordings unblocked and the guard frozen in `506b5e7` (266 tests). Close set rerun
  `20261202-181255-506b5e7`: 77% first-draft pass, 1 template, 26 s median, $1.66.
- Close set at low effort `20261202-183632-7036acf`: 97% first-draft pass, 0 templates, 8.8 s
  median, $0.59. Close spots switched to low effort in `811056d`.
- No-guard arm on flash-lite `20261202-183243-7036acf`: 0 wrong moves in 180, 2 of 501 claims
  blocked by the frozen guard, both true.
- `811056d` also changed prompt wording only (second person, no column names in sentences);
  no eval rerun after it.

## Open
- Guard is frozen. Known cost: "folding yields 0 BB" is blocked even as a comparison on call spots
  (6 of 30 close-set first drafts).
- Engagement features: challenge a friend (needs deals that don't shift with the hero's moves),
  badges, progress page, share card.
- Prompt hill-climbing write-up, `submission.json`.
- Not checked live: input gate, memory across sessions, film study inbox.

## Earlier plan (kept for the record)
1. Ask, then run the evals live: 60 spots x 3 arms (about 60 + 240 + 240 model requests).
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
