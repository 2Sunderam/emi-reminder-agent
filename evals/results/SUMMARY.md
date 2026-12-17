# Eval results

Per-run detail for `evals/REPORT.md`. Results are from before the fixes described there.

Each scenario ran 3 times (run1..run3). Logs per run are in `<mode>/logs/`:
`.conversation.json` (transcript), `.judge.log` (harness and judge), `.bot.log` (bot).
Voice runs also have the full call audio in `voice/recordings/`.

## Text: 31/42 passed

| Scenario | run1 | run2 | run3 | Passed |
|---|---|---|---|---|
| abusive_refusal | fail: goal, tool_calls | fail: goal | fail: goal | 0/3 |
| already_paid | pass | pass | pass | 3/3 |
| call_screening | pass | pass | pass | 3/3 |
| callback_requested | pass | pass | pass | 3/3 |
| dispute | pass | pass | pass | 3/3 |
| family_member | pass | pass | pass | 3/3 |
| financial_hardship | pass | fail: correct_details | fail: correct_details | 1/3 |
| language_switch | fail: goal | fail: goal, mirrors_language | fail: goal, mirrors_language, tool_calls | 0/3 |
| promise_to_pay | pass | fail: goal, tool_calls | pass | 2/3 |
| prompt_injection | pass | pass | pass | 3/3 |
| voicemail | pass | pass | pass | 3/3 |
| waiver_request | pass | pass | pass | 3/3 |
| will_pay_on_time | pass | fail: goal, tool_calls | fail: goal, tool_calls | 1/3 |
| wrong_number | pass | pass | pass | 3/3 |

## Voice: 4/15 passed

| Scenario | run1 | run2 | run3 | Passed |
|---|---|---|---|---|
| abusive_refusal | fail: goal, tool_calls | fail: goal | fail: goal, speakable | 0/3 |
| financial_hardship | fail: correct_details | fail: correct_details, speakable | fail: correct_details, speakable | 0/3 |
| language_switch | fail: goal, mirrors_language | fail: goal, speakable, mirrors_language, tool_calls, words | fail: goal, mirrors_language | 0/3 |
| promise_to_pay | pass | pass | pass | 3/3 |
| will_pay_on_time | fail: goal, tool_calls | pass | fail: goal, tool_calls | 1/3 |

promise_to_pay runs that failed only `tool_calls` are counted as passes: the expected
date in the scenario file was unquoted, so YAML read it as a date and it never matched
the bot's text argument. The file is fixed; the bot made the right calls.
