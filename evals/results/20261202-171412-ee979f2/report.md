# Eval run 20261202-171412-ee979f2

- When: 2026-12-02T17:14:12+00:00 to 2026-12-02T17:19:45+00:00 (UTC), complete
- Completion: runner
- Code: commit ee979f2
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 78/180 (43%)
- pass^3: 12/60 (20%)
- model_requests: 975
- input_tokens: 2441070
- output_tokens: 91708
- cost_usd: 0.96
- seconds_median: 5.75
- seconds_max: 12.6
- request_seconds_median: 5.72
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 102/180 (57%)
- first_draft_reasons: {"invented_number": 43, "wrong_column": 77, "wrong_row": 3, "bad_citation": 1, "uninformative": 3}
- template_fallback_rate: 1/180 (1%)
- invented_numbers_caught: 73
- wrong_moves_caught: 1
- wrong_columns_caught: 142
- wrong_rows_caught: 3
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 78, "clear:gemini-3.5-flash-lite:None:retried": 31, "clear:gemini-3.5-flash-lite:None:trimmed": 70, "clear:None:None:template": 1}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 179, "first_draft_pass": "78/179 (44%)", "seconds_median": 5.75, "seconds_max": 11.53, "request_seconds_median": 5.69, "queue_seconds_max": 0.0}, "clear:None:None": {"runs": 1, "first_draft_pass": "0/1 (0%)", "seconds_median": 12.6, "seconds_max": 12.6, "request_seconds_median": 12.57, "queue_seconds_max": 0.0}}
- wall_seconds: 333.5
