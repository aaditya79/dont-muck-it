# Eval run 20261205-040255-a4659d9

- When: 2026-12-05T04:02:55+00:00 to 2026-12-05T04:05:01+00:00 (UTC), complete
- Completion: runner
- Code: commit a4659d9
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at low effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 29/30 (97%)
- pass^3: 9/10 (90%)
- model_requests: 114
- input_tokens: 314339
- output_tokens: 18813
- cost_usd: 0.52
- seconds_median: 10.84
- seconds_max: 26.09
- request_seconds_median: 9.31
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 1/30 (3%)
- first_draft_reasons: {"invented_number": 1}
- template_fallback_rate: 0/30 (0%)
- invented_numbers_caught: 2
- wrong_moves_caught: 0
- wrong_columns_caught: 0
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:low:passed": 23, "close:gemini-3.5-flash-lite:None:passed": 6, "close:gemini-3.5-flash:low:trimmed": 1}
- latency_by_route: {"close:gemini-3.5-flash:low": {"runs": 24, "first_draft_pass": "23/24 (96%)", "seconds_median": 9.33, "seconds_max": 16.47, "request_seconds_median": 9.31, "queue_seconds_max": 0.0}, "close:gemini-3.5-flash-lite:None": {"runs": 6, "first_draft_pass": "6/6 (100%)", "seconds_median": 23.95, "seconds_max": 26.09, "request_seconds_median": 10.76, "queue_seconds_max": 0.0}}
- wall_seconds: 126.1
