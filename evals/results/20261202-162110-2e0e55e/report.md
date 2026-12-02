# Eval run 20261202-162110-2e0e55e

- When: 2026-12-02T16:21:10+00:00 to 2026-12-02T16:54:59+00:00 (UTC), complete
- Completion: runner
- Code: commit 2e0e55e
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## alone

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 70/180 (39%)
- pass^3: 22/60 (37%)
- model_requests: 180
- input_tokens: 85923
- output_tokens: 148461
- cost_usd: 1.47
- seconds_median: 5.67
- seconds_max: 75.37
- request_seconds_median: 5.25
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 4
- provider_errors: 4
- rate_limited_429: 4
- wrong_move_rate: 110/180 (61%)
- wrong_move_rate_natural_mix: 69%
- wrong_move_by_best_kind: {"all in": "60/60 (100%)", "call": "26/42 (62%)", "check": "0/21 (0%)", "fold": "0/33 (0%)", "raise": "24/24 (100%)"}
- answers_with_unsourced_numbers: 81/180 (45%)
- wall_seconds: 624.5

## text2sql

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 178/180 (99%)
- pass^3: 58/60 (97%)
- model_requests: 690
- input_tokens: 1811193
- output_tokens: 591711
- cost_usd: 8.04
- seconds_median: 13.3
- seconds_max: 107.48
- request_seconds_median: 13.09
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_move_rate: 2/180 (1%)
- wrong_move_rate_natural_mix: 2%
- wrong_move_by_best_kind: {"all in": "1/60 (2%)", "call": "0/42 (0%)", "check": "0/21 (0%)", "fold": "0/33 (0%)", "raise": "1/24 (4%)"}
- answers_the_guard_would_block: 82/180 (46%)
- reasons: {"wrong_column": 80, "invented_number": 2, "uninformative": 2, "wrong_move": 2, "bad_citation": 2}
- wall_seconds: 1052.7

## full

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: first draft not blocked
- pass@1: 65/180 (36%)
- pass^3: 8/60 (13%)
- model_requests: 1018
- input_tokens: 2549787
- output_tokens: 94344
- cost_usd: 1.0
- seconds_median: 5.95
- seconds_max: 19.27
- request_seconds_median: 5.93
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/180 (0%)
- first_draft_block_rate: 115/180 (64%)
- first_draft_reasons: {"invented_number": 54, "wrong_column": 81, "uninformative": 3}
- template_fallback_rate: 4/180 (2%)
- invented_numbers_caught: 92
- wrong_moves_caught: 2
- wrong_columns_caught: 148
- wrong_rows_caught: 2
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 65, "clear:gemini-3.5-flash-lite:None:trimmed": 74, "clear:gemini-3.5-flash-lite:None:retried": 37, "clear:None:None:template": 4}
- latency_by_route: {"clear:gemini-3.5-flash-lite:None": {"runs": 176, "first_draft_pass": "65/176 (37%)", "seconds_median": 5.86, "seconds_max": 19.27, "request_seconds_median": 5.83, "queue_seconds_max": 0.0}, "clear:None:None": {"runs": 4, "first_draft_pass": "0/4 (0%)", "seconds_median": 9.42, "seconds_max": 9.7, "request_seconds_median": 9.37, "queue_seconds_max": 0.0}}
- wall_seconds: 352.6
