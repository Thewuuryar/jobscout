---
status: in-progress
---
# 02. jobscout: collect and filter
Goal: Build the jobscout container with collection from JobSpy and USAJobs, plain-code filtering, a YAML settings editor, a job list page and a scheduler.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-collect
Base: main
Previous: [01. LiteLLM decision models](/home/openchamber/.opencode/plan/01-litellm-decisions.md) · Next: [03. jobscout stack and inventory](/home/openchamber/.opencode/plan/03-jobscout-stack.md) · Index: [_index.md](_index.md)

## Context
- This file starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it and the design reference into `docs/plans/`; from then on you edit and tick only the repo copies.
- **Design reference**: `docs/plans/00-jobscout-design.md` (copied in step 1 from `/home/openchamber/.opencode/plan/00-jobscout-design.md`). It holds every decision with its reason, the table definitions and the env var names. Pass it to every @general call along with this Context.
- The repo is `Thewuuryar/jobscout`. `main` holds only `LICENSE` (commit `bf5da71`). Branch from `origin/main`.
- Python package layout: `jobscout/` (code), `tests/` (pytest), `tests/fixtures/` (saved samples). Web: FastAPI + Jinja2 templates + HTMX loaded from `https://unpkg.com/htmx.org@2` in `base.html`. No JS build step.
- **Local test setup**: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`, then `.venv/bin/python -m pytest -q`. The local Python is 3.13; the image uses Python 3.12. If pip install fails on 3.13, run tests in the image: `docker build -q -t jobscout . && docker run --rm jobscout python -m pytest -q`.
- **Docker**: the local CLI talks to a remote daemon with the legacy builder (no buildx). `docker build -q -t jobscout .` works and prints a deprecation warning, which is fine. Bind mounts from this machine do not work, so never mount local folders into a container.
- CI: GitHub Actions runs pytest only (no image build, no scraping, no model calls).
- Pinned versions (checked 2026-12-30): base image `mcr.microsoft.com/playwright/python:v1.66.0-noble` with `playwright==1.66.0`; `python-jobspy==1.5.1`; `apscheduler>=3.10,<4`.
- JobSpy facts (from its docs): `scrape_jobs(site_name, search_term, google_search_term, location, distance, is_remote, results_wanted, hours_old, country_indeed, description_format, fetch_description)` returns a pandas DataFrame with columns including `id, site, job_url, job_url_direct, title, company, location, date_posted, interval, min_amount, max_amount, currency, salary_source, is_remote, job_level, description`. `salary_source` is `direct_data`, `description` or `estimated`.
- USAJobs facts (from developer.usajobs.gov): GET `https://data.usajobs.gov/api/search`, headers `Host: data.usajobs.gov`, `User-Agent: <email>`, `Authorization-Key: <key>`. Params: `Keyword`, `LocationName`, `Radius` (miles, used with `LocationName`), `JobCategoryCode` (`2210` = IT management), `ResultsPerPage` (max 500). Results are under `SearchResult.SearchResultItems[].MatchedObjectDescriptor`.

## Steps
- [x] 1. Add the plan tooling, README and gitignore
  Files:
    - Create: `scripts/plan-index.sh` (copy `/home/openchamber/workspaces/tetera/scripts/plan-index.sh` byte for byte, then `chmod +x`)
    - Create: `docs/plans/00-jobscout-design.md` (copy of `/home/openchamber/.opencode/plan/00-jobscout-design.md`)
    - Create: `docs/plans/02-jobscout-collect.md` (copy of this file, frontmatter set to `status: in-progress`)
    - Create: `docs/plans/_index.md` (written by `sh scripts/plan-index.sh`)
    - Create: `README.md`, `.gitignore`
  Change: `README.md`: a title and a one-paragraph description (self-hosted job search, scoring and resume tailoring for one user), plus a link to `docs/plans/00-jobscout-design.md`. `.gitignore`: `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `*.db`, `.env`.
  Done when: `sh scripts/plan-index.sh --lint docs/plans/02-jobscout-collect.md` exits 0 and `sh scripts/plan-index.sh --check` exits 0.
  Risk: none.
  Escalate if: none.

- [x] 2. Scaffold the app, database, auth and CI
  Files:
    - Create: `requirements.txt`, `Dockerfile`, `.dockerignore`, `.github/workflows/test.yml`
    - Create: `jobscout/__init__.py`, `jobscout/db.py`, `jobscout/schema.sql`, `jobscout/web/__init__.py`, `jobscout/web/app.py`
    - Create: `tests/test_db.py`
  Change:
    `requirements.txt`: `fastapi`, `uvicorn[standard]`, `jinja2`, `python-multipart`, `pyyaml`, `pydantic>=2`, `apscheduler>=3.10,<4`, `python-jobspy==1.5.1`, `httpx`, `playwright==1.66.0`, `pytest`.
    `Dockerfile`: `FROM mcr.microsoft.com/playwright/python:v1.66.0-noble`, `WORKDIR /app`, copy `requirements.txt` and `pip install --no-cache-dir -r requirements.txt`, `COPY . .`, `EXPOSE 8790`, `CMD ["uvicorn", "jobscout.web.app:app", "--host", "0.0.0.0", "--port", "8790"]`. `.dockerignore`: `.venv`, `.git`, `__pycache__`, `*.db`.
    `test.yml`: on push and pull_request; ubuntu-latest; `actions/setup-python` with 3.12; `pip install -r requirements.txt`; `python -m pytest -q`.
    `db.connect(path=None)`: path from env `JOBSCOUT_DB`, default `/data/jobscout.db`; sets `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON`; runs `schema.sql`; `row_factory = sqlite3.Row`. `schema.sql`: the five tables exactly as listed under "Database tables" in the design reference.
    `web/app.py`: FastAPI app with a global dependency using `fastapi.security.HTTPBasic`. It compares the password to env `APP_PASSWORD` with `secrets.compare_digest`, ignores the username, and returns 401 with `WWW-Authenticate: Basic` otherwise. `GET /healthz` (no auth) returns `ok`. `GET /` (auth) returns a placeholder page.
    `tests/test_db.py`: a temp DB has all five tables and `journal_mode` is `wal`. Using FastAPI `TestClient` with `APP_PASSWORD=x`: `/` without credentials returns 401, with password `x` returns 200, and `/healthz` returns 200 without credentials.
  Done when: `.venv/bin/python -m pytest -q` passes (create the venv first as in Context); `docker build -q -t jobscout .` exits 0.
  Risk: `python-jobspy` may not install on Python 3.13.
  Escalate if: tests pass in neither the venv nor the image.

- [x] 3. Settings and profile with defaults and the YAML editor
  Files:
    - Create: `jobscout/settings.py`, `jobscout/defaults/settings.yaml`, `jobscout/defaults/profile.yaml`
    - Create: `jobscout/web/templates/base.html`, `jobscout/web/templates/yaml_editor.html`
    - Modify: `jobscout/web/app.py`
    - Create: `tests/test_settings.py`
  Change: pydantic models `Settings` and `Profile` (`extra="forbid"`).
    `Settings` fields and defaults:
    - `schedule: {cron: "0 7,17 * * *", timezone: "America/Los_Angeles", run_timeout_min: 45}`
    - `titles: {"Systems Engineer": ["Systems Administrator", "Linux Engineer", "Infrastructure Engineer"], "Site Reliability Engineer": ["SRE", "Reliability Engineer"], "DevOps Engineer": ["Platform Engineer", "Automation Engineer"]}`
    - `seniority_deny: [junior, jr, intern, internship, manager, director, vp]`
    - `seniority_allowed: [mid, senior, staff_principal]`
    - `pay_floor_annual: 140000`
    - `places: [{name: "Los Angeles, CA", radius_miles: 40}]`
    - `remote_states_ok: [CA]`
    - `companies: {whitelist: [], blacklist: [], strict_whitelist: false}`
    - `skills: {Linux: {aliases: [RHEL, Red Hat, Ubuntu], held: true, never: false, kind: skill}, Ansible: {aliases: [Ansible Tower], held: true, never: false, kind: skill}, Kubernetes: {aliases: [k8s], held: true, never: false, kind: skill}, Terraform: {aliases: [], held: false, never: false, kind: skill}}`
    - `has_clearance: false`
    - `years_experience: 10`
    - `cutoffs: {match_min: 0.75, reach_min: 0.50, reach_max_years_short: 2, confidence_min: 0.7}`
    - `sources: {jobspy_sites: [indeed, linkedin, google], results_per_search: 30, hours_old: 36, usajobs: true, usajobs_series: "2210"}`
    - `models: {decisions: jev, tailor: worker, escalation: worker, seed: worker}`
    - `linkedin: {enabled: false, main_pages_per_day: 5, mock_lookups_per_day: 40}`
    - `banned_terms: [AAP]`

    The default values are placeholders; the user edits them on the page.
    `Profile` fields: `name: str`, `contact: {email, phone, location, links: list[str]}`, `summary: str`, `roles: [{id, title, org, start, end, bullets: [{id, text, tags: list[str] | None, extra: bool = False}]}]`, `education: list[str]`, `certs: list[str]`, `answers: [{q, a}]`. `defaults/profile.yaml` is a minimal valid example with one role and two bullets.
    Functions: `load_settings(conn) -> Settings` and `load_profile(conn) -> Profile` read `kv.settings_yaml` and `kv.profile_yaml`, writing the default file's text first if the key is missing. `save_settings(conn, text) -> list[str]` and `save_profile(conn, text) -> list[str]` parse the YAML and validate it. They return error strings with field paths and do not save if there are any errors; with no errors they save and return `[]`.
    Pages: `GET/POST /settings` and `GET/POST /profile` render `yaml_editor.html` (a monospace textarea, a Save button, and an error list). The settings page also lists each env var name from the design reference as "set" or "missing" (`bool(os.environ.get(name))`), never the value. `GET /profile/export` downloads `profile.yaml`. `POST /profile/import` (file upload) validates the upload the same way. `base.html`: nav links Jobs, Settings, Profile, and loads HTMX.
  Done when: `.venv/bin/python -m pytest -q` passes. Tests: the defaults validate; saving invalid YAML returns errors and leaves `kv` unchanged; saving an unknown key returns an error naming it; a valid save round-trips.
  Risk: none.
  Escalate if: none.

- [x] 4. Normalize postings
  Files:
    - Create: `jobscout/normalize.py`
    - Create: `tests/test_normalize.py`
  Change: pure functions.
    - `annual_pay(min_amount, max_amount, interval) -> tuple[float|None, float|None]`: hourly ×2080, daily ×260, weekly ×52, monthly ×12, yearly ×1. None stays None.
    - `parse_salary_text(text) -> tuple[float|None, float|None, str|None]`: regex fallback for `$120,000 - $150,000`, `$120K–$150K`, `120k-150k`, `$60/hr`, `$60 - $75 an hour`. Returns (min, max, interval).
    - `remote_type(title, location, description, is_remote_flag) -> "remote"|"hybrid"|"onsite"|"unclear"`: `unclear` when the flag or title says remote but the text mentions `hybrid` or `\d days? (a week )?in (the )?office`, or when the text says both remote and onsite.
    - `parse_location(text) -> tuple[str|None, str|None]` (city, two-letter state), with a table of all 50 states plus DC (names and abbreviations).
    - `dedup_key(company, title, city, state) -> str`: lowercased, punctuation stripped, and company suffixes (`inc`, `llc`, `corp`, `corporation`, `co`, `ltd`) removed.
  Done when: `.venv/bin/python -m pytest -q` passes with at least 12 cases, including hourly pay, a `k` range, no salary, an `unclear` remote case, and two dedup keys that match despite `Inc.` and different spacing.
  Risk: none.
  Escalate if: none.

- [x] 5. Sources: JobSpy and USAJobs
  Files:
    - Create: `jobscout/sources/__init__.py`, `jobscout/sources/jobspy_src.py`, `jobscout/sources/usajobs.py`
    - Create: `tests/fixtures/jobspy_sample.json`, `tests/fixtures/usajobs_sample.json`
    - Create: `tests/test_sources.py`
  Change: both sources return a list of dicts whose keys are `jobs` table columns (without `id`, `status`, `grp` or the JSON columns).
    `jobspy_src.collect(settings) -> list[dict]`: for each title (the key plus its variants) and each place, call `jobspy.scrape_jobs(site_name=settings.sources.jobspy_sites, search_term=<title>, google_search_term=f"{title} jobs near {place.name} since yesterday", location=place.name, distance=place.radius_miles, results_wanted=settings.sources.results_per_search, hours_old=settings.sources.hours_old, fetch_description=True, country_indeed="usa", description_format="markdown")`. Make one more call per title with `is_remote=True, location="United States"`. `map_row(row) -> dict` maps `job_url` → `url`, `job_url_direct` → `apply_url`, `site` → `source`, `id` → `source_id`, `min_amount`/`max_amount`/`interval`/`salary_source`, `is_remote` (through `normalize.remote_type`), `date_posted` → `posted_at`, and `location` through `normalize.parse_location`. Catch any exception per call, log it with the title and place, and continue.
    `usajobs.collect(settings) -> list[dict]`: one GET per (title, place) with `Keyword`, `LocationName`, `Radius`, `JobCategoryCode`, `ResultsPerPage=500`, using httpx with a 30 s timeout. `map_item(item) -> dict` maps `MatchedObjectDescriptor` fields: `PositionTitle`, `OrganizationName` → company, `PositionURI` → url, `ApplyURI[0]` → apply_url, `PositionLocationDisplay` → location_text, `PositionRemuneration[0].MinimumRange/MaximumRange/RateIntervalCode` → salary, `PublicationStartDate` → posted_at, and `UserArea.Details.JobSummary` → description. Source is `usajobs`.
    Fixtures: small hand-made samples using the real field names above (3 JobSpy rows, 2 USAJobs items).
  Done when: `.venv/bin/python -m pytest -q` passes. The mappers are tested on the fixtures, and the network functions are never called in tests.
  Risk: JobSpy breaks when job boards change; the per-call try/except keeps that contained.
  Escalate if: a JobSpy column named in Context is missing from version 1.5.1.

- [ ] 6. Filters, runner, scheduler and job list page
  Files:
    - Create: `jobscout/filters.py`, `jobscout/runner.py`, `jobscout/scheduler.py`
    - Create: `jobscout/web/templates/jobs.html`
    - Modify: `jobscout/web/app.py`
    - Create: `tests/test_filters.py`
  Change:
    `filters.title_close(title, settings) -> (close: bool, exact: bool)`: lowercase the title and remove `seniority_deny` words plus `senior, sr, lead, staff, principal, ii, iii`. Exact means it equals a title key or variant. Close means exact, or token Jaccard ≥ `TITLE_CLOSE_MIN = 0.5` (with the comment `# shortcut: fixed cutoff, tune after the first week of runs`).
    `filters.apply(job, settings, conn) -> tuple[bool, str]`. Drop reasons, checked in this order:
    1. `blacklist` (company matches case-insensitively)
    2. `not whitelisted` (strict mode)
    3. `seniority` (a deny word in the title)
    4. `title`
    5. `location`: hybrid or onsite with a state not among the places' states, or remote with an explicit non-US region (EU, UK, Canada, India, LATAM, EMEA, APAC)
    6. `pay` (annual max < floor)
    7. `applied` (URL in `applied`)

    A remote job restricted to a state not in `remote_states_ok` is dropped as `location`. `unclear` remote type is kept.
    `runner.main()`:
    1. If a `runs` row is `running` and started less than `run_timeout_min` ago, exit 0. Otherwise insert a `runs` row with status `running`.
    2. Load settings and collect from JobSpy (always) and USAJobs (if `sources.usajobs` and `USAJOBS_API_KEY` is set).
    3. Compute `dedup_key` and skip keys that already exist.
    4. Filter, then insert kept jobs with `first_seen=now`, `status='new'`, and `grp='review', review_reason='location wording'` for `unclear` jobs, else `grp='unscored'`.
    5. Finish the run with status `ok` or `error` and `summary_json` `{collected, new, kept, dropped: {reason: count}, errors: [..]}`.

    Entry point: `python -m jobscout.runner`.
    `scheduler.start()` / `scheduler.reschedule(settings)`: APScheduler `BackgroundScheduler` with `CronTrigger.from_crontab(cron, timezone=ZoneInfo(tz))`. The job runs `subprocess.run([sys.executable, "-m", "jobscout.runner"], timeout=run_timeout_min*60)` and catches `TimeoutExpired`. Start it in the FastAPI lifespan unless env `JOBSCOUT_NO_SCHEDULER=1` (set in tests), and call `reschedule` after a successful settings save.
    `jobs.html` at `GET /`:
    - tabs per `grp` (match, reach, review, unscored, skip)
    - sort order: whitelist first, then fit score (from `score_json` when present), then pay known before unknown, then `first_seen` newest
    - columns: title (links to the posting), company, location, remote type, pay, status
    - a status dropdown per row (`hx-post="/jobs/{id}/status"`, swap the row), and an Apply link when `apply_url` is set
    - a "Run now" button (`POST /run` starts the runner subprocess in a background thread and returns at once), and the last run's summary
  Done when: `.venv/bin/python -m pytest -q` passes, with one case per drop reason, a kept case and an `unclear` case kept for review.
  Risk: none.
  Escalate if: none.

- [ ] 7. CLI commands, env example and final check
  Files:
    - Create: `jobscout/cli.py`, `.env.example`
    - Modify: `README.md`, `docs/plans/02-jobscout-collect.md` (frontmatter)
    - Create: `tests/test_cli.py`
  Change:
    - `python -m jobscout.cli smoke`: runs each enabled source once with the first title, the first place and `results_per_search=3`, and prints a count and any error per source. It writes nothing to the database.
    - `python -m jobscout.cli import-applied <csv>`: reads a CSV with a `url` column into `applied` (ignoring duplicates) and prints the count.
    - `.env.example`: every env var name from the design reference, one per line, as `NAME=` with no values.
    - README: build (`docker build -t jobscout .`), the env vars, the commands above, and how to export applied URLs from JobNavigator into a CSV with a `url` column.
    - Set this plan's frontmatter to `status: done` in this step's commit.
  Done when: `.venv/bin/python -m pytest -q` passes (the test covers `import-applied` on a temp CSV and DB); `grep -vE '^[A-Z_][A-Z0-9_]*=$' .env.example` prints nothing; `docker build -q -t jobscout .` exits 0; `sh scripts/plan-index.sh --check` exits 0.
  Risk: none.
  Escalate if: none.

## User actions (not executor steps)
- Before plan 04: create a Telegram bot with BotFather and note the token and chat ID.
- Before plan 03 deploy: request a USAJobs API key at developer.usajobs.gov.
- Before plan 05: send the Experience Inventory file path.

## Out of scope
- Decision scoring, Telegram, tailoring and LinkedIn login (plans 04–06).
- A GHCR image or an image build in Actions.
- Geocoding, a cleanup job, user accounts, DOCX output.
