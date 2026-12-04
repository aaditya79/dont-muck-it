# Eval run 20261204-011559-fc75821

- When: 2026-12-04T01:15:59+00:00 to 2026-12-04T01:18:22+00:00 (UTC), complete
- Completion: runner
- Code: commit fc75821
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at low effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 30/30 (100%)
- pass^3: 10/10 (100%)
- model_requests: 103
- input_tokens: 272738
- output_tokens: 22586
- cost_usd: 0.52
- seconds_median: 12.21
- seconds_max: 27.24
- request_seconds_median: 10.28
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 3
- provider_errors: 4
- rate_limited_429: 4
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 0/30 (0%)
- first_draft_reasons: {}
- template_fallback_rate: 0/30 (0%)
- invented_numbers_caught: 0
- wrong_moves_caught: 0
- wrong_columns_caught: 0
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:low:passed": 25, "close:gemini-3.5-flash-lite:None:passed": 5}
- latency_by_route: {"close:gemini-3.5-flash:low": {"runs": 25, "first_draft_pass": "25/25 (100%)", "seconds_median": 11.22, "seconds_max": 20.0, "request_seconds_median": 10.44, "queue_seconds_max": 0.0}, "close:gemini-3.5-flash-lite:None": {"runs": 5, "first_draft_pass": "5/5 (100%)", "seconds_median": 24.48, "seconds_max": 27.24, "request_seconds_median": 9.09, "queue_seconds_max": 0.0}}
- wall_seconds: 143.3
