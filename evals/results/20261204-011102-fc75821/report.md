# Eval run 20261204-011102-fc75821

- When: 2026-12-04T01:11:02+00:00 to 2026-12-04T01:15:58+00:00 (UTC), complete
- Completion: runner
- Code: commit fc75821
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at low effort)

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 165/180 (92%)
- pass^3: 49/60 (82%)
- model_requests: 702
- input_tokens: 1920607
- output_tokens: 70246
- cost_usd: 0.75
- seconds_median: 4.01
- seconds_max: 15.06
- request_seconds_median: 3.93
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 3
- provider_errors: 3
- rate_limited_429: 2
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 15/180 (8%)
- first_draft_reasons: {"invented_number": 10, "uninformative": 5, "wrong_column": 2, "bad_citation": 1, "wrong_move": 1}
- template_fallback_rate: 1/180 (1%)
- invented_numbers_caught: 15
- wrong_moves_caught: 2
- wrong_columns_caught: 2
- wrong_rows_caught: 0
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 165, "clear:gemini-3.5-flash-lite:None:trimmed": 5, "clear:gemini-3.5-flash-lite:None:retried": 9, "clear:gemini-3.5-flash-lite:None:template": 1}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 180, "first_draft_pass": "165/180 (92%)", "seconds_median": 4.01, "seconds_max": 15.06, "request_seconds_median": 3.93, "queue_seconds_max": 0.0}}
- wall_seconds: 295.0
