# app - run the pipeline and serve the web UI

One job: run the stages in order on a schedule, and serve the web pages and CLI.

## Inputs

Reference (every run):
- `../_shared/settings.py`: Settings (schedule, sources)
- `../_shared/schema.sql`: the runs and jobs tables

Also:
- `runner.py`: main, collect, collect_linkedin, run, score_unscored, source_status, score_all_unscored, rescore (skips jobs with a verdict), score_selected, JOB_COLUMNS. Every scoring path keeps a verdict's group and is code only while `ai_enabled` is false. Modes: no flag (full), `--source NAME`, `--score unscored|all`, `--close`. Unscored, score-all and rescore skip closed jobs; score_selected still scores them
- `scheduler.py`: start, reschedule, run_child (takes extra runner arguments)
- `cli.py`: smoke, linkedin-capture, collect, score, close (`--dry-run` writes nothing), label, eval, import-applied, seed-skills, import-profile
- `web/app.py`: the FastAPI routes and lifespan, including `POST /run/source/{name}`, `/run/score`, `/run/rescore` and `/run/close`, and `POST /jobs/{id}/reopen`. `/jobs/{id}/ask` works on every job and keeps a verdict's group. Also `POST /ai`, `POST /jobs/score-selected`, `POST /jobs/{id}/verdict`, `/jobs/{id}/verdict/clear`, `GET/POST /score/test` and `GET/POST /score/analyze`. Every route except `/healthz` needs `APP_PASSWORD` unless `JOBSCOUT_NO_AUTH` is exactly 1 (`auth_off()`; `base.html` then shows a red banner)
- `../s01_collect/`, `../s02_score/`, `../s03_tailor/`, `../s04_notify/`: the stages it calls

Called by: the Docker CMD (uvicorn on `web/app.py`). scheduler.py cron runs `python -m jobscout.app.runner` as a child process. The cli.py commands are run by hand.

Do NOT load: `web/templates/`, unless you are editing a web page.

## Process

1. main() opens a runs row. If a run is already active, it exits.
2. It runs LinkedIn lookups, collects, then run() dedupes, filters and inserts.
3. score_unscored() scores new jobs. Errors are collected, not raised.
4. closed.sweep() marks closed jobs (summary `closing`). Errors are collected, not raised.
5. main() writes summary_json, sets the run status, then calls telegram.send_run_summary.
6. Manual modes skip the stages they don't need: a source run doesn't score, a score run doesn't collect, and a close run only sweeps.

## Outputs

- A runs row per run, with summary_json (counts, errors, new_matches).
- Web pages and CLI output.

Stage logic stays in the stage folders. Keep this folder to wiring.

## Check

- Run `python -m pytest tests/test_runner.py tests/test_cli.py tests/test_smoke_linkedin.py tests/test_verdict.py tests/test_score_tester_page.py tests/test_score_analyze_page.py tests/test_ai_switch.py tests/test_score_selected.py`.
- Run `python3 -I _tools/links.py .` after you change any CONTEXT.md.
