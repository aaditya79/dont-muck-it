# Eval run 20261206-041435-aa5bff8

- When: 2026-12-06T04:14:35+00:00 to 2026-12-06T04:18:48+00:00 (UTC), complete
- Completion: runner
- Code: commit aa5bff8
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at low effort)

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 175/180 (97%)
- pass^3: 55/60 (92%)
- model_requests: 692
- input_tokens: 1943764
- output_tokens: 68103
- cost_usd: 0.75
- seconds_median: 3.57
- seconds_max: 8.95
- request_seconds_median: 3.51
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 5/180 (3%)
- first_draft_reasons: {"invented_number": 5, "wrong_column": 2}
- template_fallback_rate: 0/180 (0%)
- invented_numbers_caught: 5
- wrong_moves_caught: 0
- wrong_columns_caught: 2
- wrong_rows_caught: 0
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 175, "clear:gemini-3.5-flash-lite:None:retried": 2, "clear:gemini-3.5-flash-lite:None:trimmed": 3}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 180, "first_draft_pass": "175/180 (97%)", "seconds_median": 3.57, "seconds_max": 8.95, "request_seconds_median": 3.51, "queue_seconds_max": 0.0}}
- wall_seconds: 253.5
