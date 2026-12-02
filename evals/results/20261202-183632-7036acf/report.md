# Eval run 20261202-183632-7036acf

- When: 2026-12-02T18:36:32+00:00 to 2026-12-02T18:38:07+00:00 (UTC), complete
- Completion: runner
- Code: commit 7036acf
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
- model_requests: 100
- input_tokens: 255155
- output_tokens: 23337
- cost_usd: 0.59
- seconds_median: 8.82
- seconds_max: 28.97
- request_seconds_median: 8.66
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 1/30 (3%)
- first_draft_reasons: {"invented_number": 1}
- template_fallback_rate: 0/30 (0%)
- invented_numbers_caught: 1
- wrong_moves_caught: 0
- wrong_columns_caught: 0
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:low:passed": 29, "close:gemini-3.5-flash:low:retried": 1}
- latency_by_route: {"close:gemini-3.5-flash:low": {"runs": 30, "first_draft_pass": "29/30 (97%)", "seconds_median": 8.82, "seconds_max": 28.97, "request_seconds_median": 8.66, "queue_seconds_max": 0.0}}
- wall_seconds: 94.9
