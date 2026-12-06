# Eval run 20261206-041851-aa5bff8

- When: 2026-12-06T04:18:51+00:00 to 2026-12-06T04:20:33+00:00 (UTC), complete
- Completion: runner
- Code: commit aa5bff8
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at low effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 28/30 (93%)
- pass^3: 9/10 (90%)
- model_requests: 102
- input_tokens: 283165
- output_tokens: 25586
- cost_usd: 0.66
- seconds_median: 9.5
- seconds_max: 16.08
- request_seconds_median: 9.42
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 2/30 (7%)
- first_draft_reasons: {"invented_number": 2}
- template_fallback_rate: 0/30 (0%)
- invented_numbers_caught: 3
- wrong_moves_caught: 0
- wrong_columns_caught: 0
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:low:passed": 28, "close:gemini-3.5-flash:low:retried": 1, "close:gemini-3.5-flash:low:trimmed": 1}
- latency_by_route: {"close:gemini-3.5-flash:low": {"runs": 30, "first_draft_pass": "28/30 (93%)", "seconds_median": 9.5, "seconds_max": 16.08, "request_seconds_median": 9.42, "queue_seconds_max": 0.0}}
- wall_seconds: 101.7
