# s01_collect - fetch, clean and filter jobs

One job: turn each source's postings into clean job dicts and drop the ones you would never take.

## Inputs

Reference (every run):
- `../_shared/settings.py`: Settings (titles, places, sources, pay and title rules)
- `../_shared/schema.sql`: the jobs and applied tables

Also:
- `sources/jobspy_src.py`, `sources/usajobs.py`: collect(settings) per source
- `sources/neogov.py`, `sources/edjoin.py`, `sources/higheredjobs.py`: collect(settings) for the public sources (NEOGOV RSS per employer, EdJoin JSON, HigherEdJobs RSS)
- `sources/ats_boards.py`: Greenhouse, Ashby, Lever and SmartRecruiters company boards (slugs in `sources.ats_boards`)
- `sources/adzuna.py`: Adzuna search API (needs `ADZUNA_APP_ID`/`ADZUNA_APP_KEY`)
- `sources/weworkremotely.py`: We Work Remotely RSS, USA-only or worldwide
- `sources/himalayas.py`: Himalayas search API, remote jobs open to the US
- `sources/remoteok.py`: RemoteOK API (links back to Remote OK)
- `sources/_http.py`: get(), the one HTTP GET they use (honest User-Agent, 60 s timeout)
- `sources/linkedin.py`: collect_main(conn, settings, info) reads /jobs/, the two lists found by find_list_links and the search_url own search, parsed by parse_results. It sets `_top_applicant` on each job. Markup last captured 2027-01; to re-check, use `cli linkedin-capture`.
- `normalize.py`: dedup_key, parse_location, parse_salary_text, remote_type, annual_pay
- `filters.py`: apply(job, settings, conn)
- `closed.py`: sweep(conn, settings, dry_run=False) marks closed jobs (age limit plus a capped link check)

Called by: `collect()` (through `source_list()`) and `collect_linkedin()` in `../app/runner.py`. Then `run()` there dedupes with normalize.dedup_key and filters with filters.apply.

Do NOT load: `../s02_score/`, `../s03_tailor/`, `../s04_notify/`, `../app/web/templates/`.

## Process

1. Each source maps its raw rows to job dicts. It logs and swallows per-search errors.
2. `run()` in the runner skips a dedup_key it has seen, then asks filters.apply for keep or drop plus a reason.
3. Kept jobs are inserted into jobs. Their grp is `unscored`, or `review` when remote_type is `unclear`.

## Outputs

- Job dicts with the 16 keys of JOB_COLUMNS (`../app/runner.py`).
- jobs rows with grp `unscored` or `review`, plus the run summary counts.
- `run()` sets `jobs.last_seen` when a source lists a job again. `closed.sweep()` sets `closed_at` and `closed_reason` (settings: `closing:`).
- The runner also sets `_collector` (the source name) on each job, and a source may set `_review_reason`. Neither is a column itself; `run()` uses `_collector` to pick `settings.for_source(name)` and to fill `jobs.collector`, and `_review_reason` to send the job to Review.

## Adding a source

- A source is one module in `sources/` with `collect(settings) -> list[dict]`. It returns dicts with the 16 JOB_COLUMNS keys.
- It logs and swallows per-search errors.
- Fetch through `_http.get`, not `httpx` directly.
- Pre-filter with `filters.title_close` so the source does not return titles the filter would drop.
- Register it in `source_list()` in `../app/runner.py` only; the CLI reuses that list.
- Also add it to `source_status()` there with its disabled reason (the web Sources panel and the `--source` mode read it).
- Add the collector name to `SOURCE_NAMES` in `../_shared/settings.py` so `sources.overrides` accepts it.
- When the source has no description, set `_review_reason` on the job (the job lands in Review without scoring).
- Add a fixture under `tests/fixtures/` and a test in `tests/test_sources.py`. Tests never touch the network.

## Check

- Run `python -m pytest tests/test_sources.py tests/test_filters.py tests/test_normalize.py tests/test_linkedin.py`.
- By hand: `python -m jobscout.app.cli smoke` runs each enabled source once and writes nothing.
