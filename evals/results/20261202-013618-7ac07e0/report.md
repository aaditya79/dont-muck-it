# Eval run 20261202-013618-7ac07e0

- When: 2026-12-02T01:36:18+00:00 to 2026-12-02T02:04:54+00:00 (UTC), complete
- Completion: set manually after the run (runner predates status marking). Evidence: {"last_record_written": "2026-12-02T02:04:54+00:00", "records_per_arm": {"alone": 180, "text2sql": 180, "full": 180}, "records_expected_per_arm": 180}
- Code: commit 7ac07e0
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: eval-20261202-013618-7ac07e0
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## alone

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 68/180 (38%)
- pass^3: 22/60 (37%)
- model_requests: 180
- input_tokens: 85602
- output_tokens: 139967
- cost_usd: 1.39
- seconds_median: 4.96
- seconds_max: 24.2
- request_seconds_median: 4.68
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 5
- provider_errors: 5
- rate_limited_429: 5
- wrong_move_rate: 112/180 (62%)
- wrong_move_rate_natural_mix: 57%
- wrong_move_by_best_kind: {"all in": "60/60 (100%)", "call": "28/39 (72%)", "check": "0/24 (0%)", "fold": "0/33 (0%)", "raise": "24/24 (100%)"}
- answers_with_unsourced_numbers: 56/180 (31%)
- wall_seconds: None

## text2sql

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 179/180 (99%)
- pass^3: 59/60 (98%)
- model_requests: 700
- input_tokens: 1731478
- output_tokens: 562497
- cost_usd: 7.66
- seconds_median: 14.09
- seconds_max: 65.14
- request_seconds_median: 13.81
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 1
- provider_errors: 1
- rate_limited_429: 1
- wrong_move_rate: 1/180 (1%)
- wrong_move_rate_natural_mix: 1%
- wrong_move_by_best_kind: {"all in": "0/60 (0%)", "call": "0/39 (0%)", "check": "0/24 (0%)", "fold": "0/33 (0%)", "raise": "1/24 (4%)"}
- answers_the_guard_would_block: 66/180 (37%)
- reasons: {"wrong_column": 69, "wrong_move": 1}
- wall_seconds: None

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 114/180 (63%)
- pass^3: 30/60 (50%)
- model_requests: 838
- input_tokens: 1991756
- output_tokens: 90558
- cost_usd: 0.82
- seconds_median: 4.16
- seconds_max: 41.98
- request_seconds_median: 3.99
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 2
- provider_errors: 2
- rate_limited_429: 1
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 66/180 (37%)
- first_draft_reasons: {"wrong_column": 66}
- template_fallback_rate: 3/180 (2%)
- invented_numbers_caught: 10
- wrong_moves_caught: 3
- wrong_columns_caught: 112
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 114, "clear:gemini-3.5-flash-lite:None:trimmed": 43, "clear:gemini-3.5-flash-lite:None:retried": 20, "clear:None:None:template": 3}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 177, "first_draft_pass": "114/177 (64%)", "seconds_median": 4.11, "seconds_max": 41.98, "request_seconds_median": 3.84, "queue_seconds_max": 0.0}, "clear:None:None": {"runs": 3, "first_draft_pass": "0/3 (0%)", "seconds_median": 11.05, "seconds_max": 22.96, "request_seconds_median": 10.97, "queue_seconds_max": 0.0}}
- wall_seconds: None
