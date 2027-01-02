# _shared - settings, database and model client

One job: give every stage the same settings, profile, database connection and model client.

## Inputs

Reference (every run):
- `settings.py`: Settings and Profile models, load_settings, load_profile, save_settings, save_profile, Query (the `query:` block), parse_settings, with_query_block, ai_enabled, CodeOnly (the `code_only:` block), set_ai_enabled
- `schema.sql`: the jobs, runs, kv, applied and tailorings tables

Also:
- `db.py`: connect()
- `llm.py`: chat_client()
- `defaults/settings.yaml` and `defaults/profile.yaml`: copied into the kv table on first start (_load in settings.py)

Settings blocks for the public sources:
- `sources.overrides`: per-site `titles` and/or `places` replacing the shared ones (`Settings.for_source(name)`). Names must be in `SOURCE_NAMES`.
- `sources.neogov`: enabled, agencies (slugs), min_hours (at most one fetch per employer per this many hours), skip_promotional.
- `sources.edjoin`: enabled, counties, rows.
- `sources.higheredjobs`: enabled, categories (numeric category ids).
- `sources.ats_boards`: enabled, and `greenhouse`, `ashby`, `lever`, `smartrecruiters` (each `slug: Company name`, empty by default).
- `sources.adzuna`: enabled, results_per_page, max_days_old.
- `sources.weworkremotely`: enabled, categories (feed names).
- `sources.himalayas`: enabled.
- `sources.remoteok`: enabled.

Closing: `closing:` block: enabled, max_age_days (30), checks_per_run (100).

Jobs: `jobs.collector` holds the collector name (the `runner.source_list` names) and `jobs.source` holds the site (for example `indeed`). `jobs.trace_json`, `jobs.verdict`, `jobs.verdict_reason` and `jobs.verdict_at` are added by `db._migrate`, which adds missing columns to older databases. `jobs.top_applicant` is 1 when LinkedIn marked the job "Top applicant" on first save, else NULL. `jobs.last_seen`, `closed_at`, `closed_reason`, `checked_at`, `close_strikes` and `keep_open` are also added by `db._migrate`; a job is closed when `closed_at` is set, and `keep_open` = 1 (set by Reopen) stops closing.

Called by: every stage. Settings and profile YAML live in the kv table, not in the files.

Do NOT load: any stage folder (`../s01_collect/`, `../s02_score/`, `../s03_tailor/`, `../s04_notify/`), `../app/` or `../app/web/templates/`. This folder imports nothing from them.

## Process

1. connect() opens the SQLite file and applies schema.sql.
2. load_settings and load_profile read YAML from kv. If the key is missing, _load copies the default file in first.
3. save_settings and save_profile validate the text with the pydantic model. They write only when there are no errors, and they return the error list.
4. chat_client() returns the model client the stages use.

## Outputs

- Settings, Profile, connect() and chat_client().
- The tables in `schema.sql`: jobs, runs, kv, applied, tailorings.

A schema change here hits every stage. Look at the callers of the changed table or field before you edit.

## Check

- Run `python -m pytest tests/test_settings.py tests/test_db.py`.
- Fix any change to `schema.sql` so an existing database still opens.
