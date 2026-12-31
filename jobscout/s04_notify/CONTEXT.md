# s04_notify - Telegram messages and buttons

One job: tell the user about new matches on Telegram and record their button presses.

## Inputs

Reference (every run):
- `../_shared/schema.sql`: the jobs and runs tables

Also:
- `telegram.py`: enabled, send_run_summary, match_message, handle_callback, parse_callback, poll_forever
- `../s01_collect/sources/linkedin.py`: queue_lookup, used when a job is shortlisted

Called by: the end of `main()` in `../app/runner.py` (send_run_summary), and the `lifespan` thread in `../app/web/app.py` (poll_forever) for button presses.

Do NOT load: `../s01_collect/` (except that one call), `../s02_score/`, `../s03_tailor/`, `../app/web/templates/`.

## Process

1. send_run_summary reads the run's summary_json and sends one message per new match.
2. poll_forever long-polls Telegram and passes each button press to handle_callback.
3. handle_callback sets jobs.status. Failures are logged and swallowed, so a Telegram outage never fails a run.

## Outputs

- Telegram messages.
- jobs.status changes from button presses.

If Telegram is not configured, enabled() is false and nothing is sent.

## Check

- Run `python -m pytest tests/test_telegram.py`.
- Tests never call the real Telegram API.
