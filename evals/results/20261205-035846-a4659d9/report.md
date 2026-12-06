# Eval run 20261205-035846-a4659d9

- When: 2026-12-05T03:58:46+00:00 to 2026-12-05T04:02:55+00:00 (UTC), complete
- Completion: runner
- Code: commit a4659d9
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
- model_requests: 718
- input_tokens: 2029858
- output_tokens: 68174
- cost_usd: 0.78
- seconds_median: 3.58
- seconds_max: 8.2
- request_seconds_median: 3.53
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 5/180 (3%)
- first_draft_reasons: {"invented_number": 4, "uninformative": 1, "wrong_column": 1}
- template_fallback_rate: 0/180 (0%)
- invented_numbers_caught: 4
- wrong_moves_caught: 0
- wrong_columns_caught: 1
- wrong_rows_caught: 0
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 175, "clear:gemini-3.5-flash-lite:None:retried": 4, "clear:gemini-3.5-flash-lite:None:trimmed": 1}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 180, "first_draft_pass": "175/180 (97%)", "seconds_median": 3.58, "seconds_max": 8.2, "request_seconds_median": 3.53, "queue_seconds_max": 0.0}}
- wall_seconds: 248.4
