# Eval run 20261202-165501-dd1a047

- When: 2026-12-02T16:55:01+00:00 to 2026-12-02T17:00:00+00:00 (UTC), complete
- Completion: runner
- Code: commit dd1a047
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 17/30 (57%)
- pass^3: 4/10 (40%)
- model_requests: 160
- input_tokens: 442914
- output_tokens: 162196
- cost_usd: 1.96
- seconds_median: 29.81
- seconds_max: 86.6
- request_seconds_median: 29.76
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 13/30 (43%)
- first_draft_reasons: {"wrong_column": 12, "bad_citation": 1, "wrong_move": 1}
- template_fallback_rate: 1/30 (3%)
- invented_numbers_caught: 1
- wrong_moves_caught: 1
- wrong_columns_caught: 19
- wrong_rows_caught: 0
- by_route: {"close:gemini-3.5-flash:medium:passed": 17, "close:gemini-3.5-flash:medium:retried": 5, "close:gemini-3.5-flash:medium:trimmed": 7, "close:None:None:template": 1}
- latency_by_route: {"close:gemini-3.5-flash:medium": {"runs": 29, "first_draft_pass": "17/29 (59%)", "seconds_median": 28.82, "seconds_max": 40.36, "request_seconds_median": 28.81, "queue_seconds_max": 0.0}, "close:None:None": {"runs": 1, "first_draft_pass": "0/1 (0%)", "seconds_median": 86.6, "seconds_max": 86.6, "request_seconds_median": 86.55, "queue_seconds_max": 0.0}}
- wall_seconds: 299.8
