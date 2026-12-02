# Eval run 20261202-181255-506b5e7

- When: 2026-12-02T18:12:55+00:00 to 2026-12-02T18:19:03+00:00 (UTC), complete
- Completion: runner
- Code: commit 506b5e7
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 23/30 (77%)
- pass^3: 6/10 (60%)
- model_requests: 145
- input_tokens: 408281
- output_tokens: 136677
- cost_usd: 1.66
- seconds_median: 26.5
- seconds_max: 99.7
- request_seconds_median: 25.75
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 7/30 (23%)
- first_draft_reasons: {"uninformative": 6, "bad_citation": 1}
- template_fallback_rate: 1/30 (3%)
- invented_numbers_caught: 0
- wrong_moves_caught: 0
- wrong_columns_caught: 0
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:medium:passed": 23, "close:gemini-3.5-flash:medium:retried": 6, "close:None:None:template": 1}
- latency_by_route: {"close:gemini-3.5-flash:medium": {"runs": 29, "first_draft_pass": "23/29 (79%)", "seconds_median": 25.77, "seconds_max": 72.16, "request_seconds_median": 25.32, "queue_seconds_max": 0.0}, "close:None:None": {"runs": 1, "first_draft_pass": "0/1 (0%)", "seconds_median": 99.7, "seconds_max": 99.7, "request_seconds_median": 99.66, "queue_seconds_max": 0.0}}
- wall_seconds: 367.2
