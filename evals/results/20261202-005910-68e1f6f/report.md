# Eval run 20261202-005910-68e1f6f

- When: 2026-12-02T00:59:10+00:00 (UTC)
- Code: commit 68e1f6f
- Spots: 5 of the gold set, 1 run(s) each
- Models: vertex_ai/gemini-3.5-flash for alone and text2sql; the coach's own routing for full (close spots at medium effort)

## alone

- spots: 5
- repeats: 1
- runs: 5
- answered: 5
- pass_means: right move
- pass@1: 2/5 (40%)
- pass^1: 2/5 (40%)
- model_requests: 5
- input_tokens: 2215
- output_tokens: 3942
- seconds_median: 6.98
- seconds_max: 13.76
- provider_errors: 0
- rate_limited_429: 0
- wrong_move_rate: 3/5 (60%)
- wrong_move_rate_natural_mix: None
- wrong_move_by_best_kind: {"all in": "2/2 (100%)", "call": "1/2 (50%)", "check": "0/1 (0%)"}
- answers_with_unsourced_numbers: 1/5 (20%)
- wall_seconds: 17.5

## text2sql

- spots: 5
- repeats: 1
- runs: 5
- answered: 5
- pass_means: right move
- pass@1: 5/5 (100%)
- pass^1: 5/5 (100%)
- model_requests: 19
- input_tokens: 41606
- output_tokens: 16104
- seconds_median: 13.56
- seconds_max: 17.06
- provider_errors: 0
- rate_limited_429: 0
- wrong_move_rate: 0/5 (0%)
- wrong_move_rate_natural_mix: None
- wrong_move_by_best_kind: {"all in": "0/2 (0%)", "call": "0/2 (0%)", "check": "0/1 (0%)"}
- answers_the_guard_would_block: 1/5 (20%)
- reasons: {"wrong_column": 1}
- wall_seconds: 28.7

## full

- spots: 5
- repeats: 1
- runs: 5
- answered: 5
- pass_means: first draft not blocked
- pass@1: 4/5 (80%)
- pass^1: 4/5 (80%)
- model_requests: 19
- input_tokens: 39698
- output_tokens: 1936
- seconds_median: 43.11
- seconds_max: 76.82
- provider_errors: 0
- rate_limited_429: 0
- wrong_moves_shown: 0/5 (0%)
- first_draft_block_rate: 1/5 (20%)
- first_draft_reasons: {"wrong_column": 1}
- template_fallback_rate: 0/5 (0%)
- invented_numbers_caught: 0
- wrong_moves_caught: 0
- wrong_columns_caught: 2
- by_route: {"clear:gemini-3.5-flash-lite:None:passed": 4, "clear:gemini-3.5-flash-lite:None:trimmed": 1}
- wall_seconds: 84.3
