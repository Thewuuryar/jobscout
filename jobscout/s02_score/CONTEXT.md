# s02_score - score jobs and sort into groups

One job: give each unscored job a code score, a model decision and a group.

## Inputs

Reference (every run):
- `../_shared/settings.py`: Settings (skills, cutoffs, models)
- `../_shared/schema.sql`: the jobs table (grp, score_json, decision_json)

Also:
- `score.py`: code_score, group, trace_group (which `group` wraps), trace_group_code, trace_json
- `decide.py`: run, escalate, build_questions (builds the questions from `settings.query`), parse_answers
- `tester.py`: pick_jobs, run_test, summary (never writes)
- `analyze.py`: collect_items, evaluate, suggest, hints, apply_change, ask_llm
- `skills.py`: find_skills, split_sections, years_required
- `../s01_collect/filters.py`: title_close, used by code_score
- `../_shared/llm.py`: chat_client(), used by escalate in decide.py

Called by: `score_unscored()` in `../app/runner.py`. Per job it calls score.code_score, then decide.run, then score.group.

Do NOT load: `../s03_tailor/`, `../s04_notify/`, `../app/web/templates/`.

## Process

1. code_score decides everything plain code can: skills, years, clearance, title match.
2. decide.run sends build_questions to the decision endpoint. On a call error it returns None. escalate is the chat-model path.
3. group combines code and decision into a group and a review reason.

## Outputs

- jobs.grp set to `match`, `reach`, `skip` or `review`, or still `unscored` when the model failed.
- jobs.score_json, jobs.decision_json and jobs.review_reason.
- jobs.trace_json.

`../s03_tailor/` also imports `skills.py`. A change there hits tailoring.

## Check

- Run `python -m pytest tests/test_score.py tests/test_skills.py tests/test_decide.py tests/test_escalate.py tests/test_eval.py tests/test_trace.py tests/test_tester.py tests/test_analyze.py tests/test_code_only.py`.
- By hand: look at the Jobs page, then run `python -m jobscout.app.cli label` and `python -m jobscout.app.cli eval` to compare groups with your labels.
