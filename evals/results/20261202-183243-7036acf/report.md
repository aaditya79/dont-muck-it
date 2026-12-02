# Eval run 20261202-183243-7036acf

- When: 2026-12-02T18:32:43+00:00 to 2026-12-02T18:36:31+00:00 (UTC), complete
- Completion: runner
- Code: commit 7036acf
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash-lite for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## text2sql

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 180/180 (100%)
- pass^3: 60/60 (100%)
- model_requests: 649
- input_tokens: 1664194
- output_tokens: 61619
- cost_usd: 0.65
- seconds_median: 3.57
- seconds_max: 7.38
- request_seconds_median: 3.36
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_move_rate: 0/180 (0%)
- wrong_move_rate_natural_mix: 0%
- wrong_move_by_best_kind: {"all in": "0/60 (0%)", "call": "0/42 (0%)", "check": "0/21 (0%)", "fold": "0/33 (0%)", "raise": "0/24 (0%)"}
- answers_the_guard_would_block: 2/180 (1%)
- reasons: {"invented_number": 2, "wrong_column": 1}
- wall_seconds: 228.3
