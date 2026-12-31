# s01_collect - fetch, clean and filter jobs

One job: turn each source's postings into clean job dicts and drop the ones you would never take.

## Inputs

Reference (every run):
- `../_shared/settings.py`: Settings (titles, places, sources, pay and title rules)
- `../_shared/schema.sql`: the jobs and applied tables

Also:
- `sources/jobspy_src.py`, `sources/usajobs.py`: collect(settings) per source
- `sources/linkedin.py`: collect_main(conn, settings, info), the LinkedIn main account
- `normalize.py`: dedup_key, parse_location, parse_salary_text, remote_type, annual_pay
- `filters.py`: apply(job, settings, conn)

Called by: `collect()` and `collect_linkedin()` in `../app/runner.py`. Then `run()` there dedupes with normalize.dedup_key and filters with filters.apply.

Do NOT load: `../s02_score/`, `../s03_tailor/`, `../s04_notify/`, `../app/web/templates/`.

## Process

1. Each source maps its raw rows to job dicts. It logs and swallows per-search errors.
2. `run()` in the runner skips a dedup_key it has seen, then asks filters.apply for keep or drop plus a reason.
3. Kept jobs are inserted into jobs. Their grp is `unscored`, or `review` when remote_type is `unclear`.

## Outputs

- Job dicts with the 16 keys of JOB_COLUMNS (`../app/runner.py`).
- jobs rows with grp `unscored` or `review`, plus the run summary counts.

## Adding a source

- A source is one module in `sources/` with `collect(settings) -> list[dict]`. It returns dicts with the 16 JOB_COLUMNS keys.
- It logs and swallows per-search errors.
- Register it in `collect()` in `../app/runner.py` and in `_sources()` in `../app/cli.py`.
- Add a fixture under `tests/fixtures/` and a test in `tests/test_sources.py`. Tests never touch the network.

## Check

- Run `python -m pytest tests/test_sources.py tests/test_filters.py tests/test_normalize.py tests/test_linkedin.py`.
- By hand: `python -m jobscout.app.cli smoke` runs each enabled source once and writes nothing.
