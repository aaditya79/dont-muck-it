# Eval run 20261202-020455-e41460b

- When: 2026-12-02T02:04:55+00:00 to 2026-12-02T02:10:01+00:00 (UTC), complete
- Code: commit e41460b
- Spots: 10 of the close set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: eval-20261202-020455-e41460b
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## full

- spots: 10
- repeats: 3
- runs: 30
- answered: 30
- pass_means: first draft not blocked
- pass@1: 19/30 (63%)
- pass^3: 5/10 (50%)
- model_requests: 157
- input_tokens: 394581
- output_tokens: 123664
- cost_usd: 1.7
- seconds_median: 28.37
- seconds_max: 46.86
- request_seconds_median: 26.85
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 1
- provider_errors: 1
- rate_limited_429: 1
- wrong_moves_shown: 0/30 (0%)
- first_draft_block_rate: 11/30 (37%)
- first_draft_reasons: {"wrong_column": 11, "invented_number": 1}
- template_fallback_rate: 0/30 (0%)
- invented_numbers_caught: 1
- wrong_moves_caught: 0
- wrong_columns_caught: 16
- by_route: {"close:gemini-3.5-flash:medium:passed": 19, "close:gemini-3.5-flash:medium:trimmed": 5, "close:gemini-3.5-flash:medium:retried": 6}
- latency_by_route: {"close:gemini-3.5-flash:medium": {"runs": 30, "first_draft_pass": "19/30 (63%)", "seconds_median": 28.37, "seconds_max": 46.86, "request_seconds_median": 26.85, "queue_seconds_max": 0.0}}
- wall_seconds: 304.5
