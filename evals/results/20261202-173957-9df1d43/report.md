# Eval run 20261202-173957-9df1d43

- When: 2026-12-02T17:39:57+00:00 to 2026-12-02T17:55:21+00:00 (UTC), complete
- Completion: runner
- Code: commit 9df1d43
- Spots: 60 of the gold set, 3 run(s) each, 3 at a time, arms one after another
- Langfuse session: not traced
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## text2sql

- spots: 60
- repeats: 3
- runs: 180
- answered: 180
- pass_means: right move
- pass@1: 180/180 (100%)
- pass^3: 60/60 (100%)
- model_requests: 705
- input_tokens: 1938716
- output_tokens: 632403
- cost_usd: 8.6
- seconds_median: 14.75
- seconds_max: 30.06
- request_seconds_median: 14.51
- queue_seconds_median: 0.0
- queue_seconds_max: 0.0
- backoff_seconds_total: 0
- provider_errors: 0
- rate_limited_429: 0
- wrong_move_rate: 0/180 (0%)
- wrong_move_rate_natural_mix: 0%
- wrong_move_by_best_kind: {"all in": "0/60 (0%)", "call": "0/42 (0%)", "check": "0/21 (0%)", "fold": "0/33 (0%)", "raise": "0/24 (0%)"}
- answers_the_guard_would_block: 9/180 (5%)
- reasons: {"wrong_column": 6, "invented_number": 1, "uninformative": 2}
- wall_seconds: 924.2
