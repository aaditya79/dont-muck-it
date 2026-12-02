# Eval run 20261202-173558-9df1d43

- When: 2026-12-02T17:35:58+00:00 to 2026-12-02T17:39:56+00:00 (UTC), complete
- Completion: runner
- Code: commit 9df1d43
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 171/180 (95%)
- pass^3: 52/60 (87%)
- model_requests: 701
- input_tokens: 1818083
- output_tokens: 66822
- cost_usd: 0.71
- seconds_median: 3.48
- seconds_max: 11.83
- request_seconds_median: 3.46
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 9/180 (5%)
- first_draft_reasons: {"invented_number": 4, "wrong_move": 1, "wrong_column": 4, "uninformative": 2}
- template_fallback_rate: 0/180 (0%)
- invented_numbers_caught: 6
- wrong_moves_caught: 1
- wrong_columns_caught: 5
- wrong_rows_caught: 0
- by_route: {"clear:gemini-3.5-flash-lite:None:retried": 5, "clear:gemini-3.5-flash-lite:None:passed": 171, "clear:gemini-3.5-flash-lite:None:trimmed": 4}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 180, "first_draft_pass": "171/180 (95%)", "seconds_median": 3.48, "seconds_max": 11.83, "request_seconds_median": 3.46, "queue_seconds_max": 0.0}}
- wall_seconds: 238.4
