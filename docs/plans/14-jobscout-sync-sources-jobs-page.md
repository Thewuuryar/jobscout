---
status: done
---
# 14. jobscout: per-source sync, score buttons, new sources, and a sortable, filterable jobs page
Goal: the user can run one source (or scoring) by hand from the web page or the CLI, collect from five new sources, see every job's site and collector, filter the jobs page by collector, sort it by any column, and see how long ago each job was posted.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-sync-and-jobs-page
Base: origin/main after the plan 13 PR (`agent/jobscout-public-sources`) is merged
Previous: [13. jobscout: NEOGOV, EdJoin and HigherEdJobs sources, per-site searches, Minneapolis and Orange County](13-jobscout-public-sources.md) · Next: [15. jobscout: LinkedIn false captcha, wait for job cards, and keep every saved page](15-jobscout-linkedin-false-captcha.md) · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/14-jobscout-sync-sources-jobs-page.md`. After that, edit and tick only the repo copy.
- **Read first:** `AGENTS.md`, `jobscout/s01_collect/CONTEXT.md` (`## Adding a source`) and `jobscout/app/CONTEXT.md`.
- **Test command** (there is no dagu DAG for jobscout; tests need a container):
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`
  Below this is called **the test command**. Add `-k <expr>` inside the quotes to run a subset while you work, but each step's Done when needs the full run.
- **Link check:** `python3 -I _tools/links.py .`
- **Tests never touch the network.** `tests/conftest.py` makes `_http.get` raise. Fake HTTP per test with `monkeypatch.setattr(<module>._http, "get", fake_get)`, as `tests/test_sources.py:150` does. Fixtures go in `tests/fixtures/`.

**Decisions made by the user in chat on 2026-12-31:**
1. **Manual sync per source.**
   - The jobs page gets a Sources panel with one button per source, and there's a matching CLI command.
   - A manual source run collects, dedupes, filters and inserts. It does **not** score; scoring waits for the next scheduled run or a score button.
2. **Two score buttons, also in the CLI:**
   - "Score unscored": scores every `grp='unscored'` job.
   - "Rescore all": rescores every job except those whose `status` is `applied` or `rejected`.
   - Both loop until done, stopping 2 minutes before `schedule.run_timeout_min` runs out. The summary records how many are left, so the user can click again.
3. **Telegram on manual runs works the same as scheduled runs.** `runner.main` calls `telegram.send_run_summary` after every mode. A source run has no `new_matches`, so in practice it sends nothing.
4. **Two source tags:**
   - Each row shows the site (`jobs.source`, for example `indeed`).
   - The filter uses the collector (a new `jobs.collector` column, for example `jobspy`).
   - The row shows `indeed · jobspy` when the two differ, and one name when they're equal.
5. **Source filter:** a server-side `?source=<collector>` that keeps `grp`. The group counts follow the filter.
6. **Sorting is client-side:** a small inline script, with no new library and no reload.
   - Clicking any column header sorts by that column, and clicking again reverses the order.
   - Until a header is clicked, the server order (`_sort_key`) stays.
7. **Posted age:**
   - When the job has a posted date: `3d ago`.
   - Otherwise (LinkedIn has none): `~2d ago (first seen)`, from `first_seen`.
   - Hovering shows the exact date.
8. **New sources: all the small-effort ones from the research note** (`/home/openchamber/.opencode/plan/research-additional-job-sources.md`):
   - `ats_boards`: one collector for the Greenhouse, Ashby, Lever and SmartRecruiters company boards.
   - `adzuna`, `weworkremotely`, `himalayas` and `remoteok`.
9. **The ATS company lists start empty.** The user adds companies in `/settings` later.
10. **Branch from main after the plan 13 PR is merged,** not from `agent/jobscout-public-sources`.

**Rejected alternatives (don't drift back to these):**
- Server-side `?sort=` links (the user chose client-side sorting).
- A dropdown next to Run now (the user chose a Sources panel).
- Filtering by site only.
- Scoring after a manual source run.
- HN "Who is hiring", Workday, CalCareers and Remotive. These are bigger or restricted; they could be a later plan.
- Dice: its terms ban bots.

**Interpretations by the planner (escalate if a test or the code contradicts them):**
- **"Rescore all" covers jobs that went through scoring:** `score_json IS NOT NULL OR grp='unscored'`, and `status NOT IN ('applied','rejected')`.
  - Rows put in `review` by the collect stage (for example `no description (HigherEdJobs feed)` or `location wording`) have `score_json IS NULL` and are left alone, because by design they skip scoring.
- **A rescore never demotes a job because of a model failure.** If `decide.run` returns `None`, the row stays as it was and counts as `failed`.
- **`new_matches` means a job whose group became `match` from a group other than `match`.** So a rescore does not re-alert existing matches.
- **NEOGOV's `min_hours` (20) still applies to manual runs.** It was set to respect NEOGOV's terms. A NEOGOV button clicked again within 20 hours mostly collects 0 jobs.

**Facts checked from this sandbox on 2026-12-31** (User-Agent `jobscout-personal/0.1`). V means a live response was seen; U means unverified.
- **Greenhouse (V):**
  - Request: `GET https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` returns `{"jobs": [...], "meta": ...}`.
  - Each job has `id` (int), `title`, `absolute_url`, `company_name`, `location.name` (free text such as `Remote`, `Hybrid` or `San Francisco, CA`), `first_published` (ISO with offset) and `content`.
  - `content` is **HTML-escaped** HTML, so unescape it before stripping tags.
  - There are no salary fields; don't use `pay_transparency` (U).
- **Ashby (V):**
  - Request: `GET https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true` returns `{"jobs": [...], "apiVersion": ...}`, with no company name.
  - Each job has `id`, `title`, `location`, `isRemote`, `workplaceType` (`Remote` seen; `Hybrid`/`OnSite` U), `publishedAt`, `jobUrl`, `applyUrl`, `descriptionPlain` and `isListed`.
  - Pay is in `compensation.summaryComponents[]`, which has `compensationType` (`Salary`), `interval` (`1 YEAR`), `currencyCode`, `minValue` and `maxValue`.
- **Lever (V):**
  - Request: `GET https://api.lever.co/v0/postings/{slug}?mode=json` returns a list.
  - Each item has `id`, `text` (the title), `categories.location`, `workplaceType` (lowercase, `hybrid` seen), `createdAt` (epoch milliseconds), `hostedUrl`, `applyUrl` and `descriptionPlain`.
  - No salary was seen. Slugs must be exact (a wrong slug returns 404).
- **SmartRecruiters (V):**
  - List request: `GET https://api.smartrecruiters.com/v1/companies/{id}/postings?limit=100&offset=N&country=us` returns `{offset, limit, totalFound, content: [...]}`.
  - Each item has `id`, `name` (the title), `company.name`, `releasedDate`, `location.{city, region, country, remote, hybrid, fullLocation}` and `ref` (a detail API URL).
  - The detail request (`GET ref`) adds `postingUrl`, `applyUrl` and `jobAd.sections.jobDescription.text` (HTML).
  - The id is case-sensitive.
- **Adzuna:**
  - Without a key it returns 401 (V).
  - Request: `GET https://api.adzuna.com/v1/api/jobs/us/search/{page}` with `app_id`, `app_key`, `what`, `where`, `distance` (km, per third-party docs, U), `max_days_old`, `results_per_page` and `content-type=application/json`.
  - The result fields come from Adzuna's docs example (UK): `results[].{id, title, company.display_name, location.display_name, location.area[], description (snippet), created, redirect_url, salary_min, salary_max, salary_is_predicted}`. The US `location.area` shape (assumed `["US", "<State name>", "<County>", "<City>"]`) is U.
- **We Work Remotely RSS (V):**
  - Feed: `https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss`.
  - Each item has `title` (`Company: Job title`), `region`, `country`, `state`, `pubDate` (RFC 822), `guid` (a clean URL), `link` (the same with utm parameters) and `description` (HTML).
  - The `region` values seen: `Anywhere in the World`, `USA Only`, `Canada Only`, `EMEA Only`, `Europe Only`, `UK Only`, `Asia Only`, `Latin America Only`.
  - There is no salary.
- **Himalayas (V):**
  - Request: `GET https://himalayas.app/jobs/api/search?q={title}&country=US` returns `{..., jobs: [20 items]}`.
  - Each item has `title`, `companyName`, `locationRestrictions` (for example `["United States"]`), `minSalary`, `maxSalary`, `salaryPeriod` (`annual`/`hourly`), `currency`, `pubDate` (epoch seconds), `applicationLink`, `guid` (a clean URL) and `description` (HTML).
- **RemoteOK (V):**
  - Request: `GET https://remoteok.com/api` returns a list.
  - Item 0 is a legal notice (`last_updated`, `legal`). Its terms require a followed backlink to the job on Remote OK and naming Remote OK as the source.
  - Each job has `id`, `epoch`, `date` (ISO), `company`, `position`, `tags`, `description` (HTML), `location` (free text such as `EMEA`), `salary_min`/`salary_max` (0 means unknown), `url` and `apply_url`.
- **`neogov.html_text(s)`** strips tags and then unescapes. Greenhouse content needs `html.unescape` first.
- **`datetime.fromisoformat`** parses `2026-12-29`, `2026-12-15T11:14:49-05:00`, `2026-12-31T08:48:28.999Z` and USAJOBS's `2026-12-20T00:00:00.0000`. This was checked on Python 3.13; the container is 3.12, so the tests in step 13 confirm it.

**Code facts (as of plan 13):**
- `runner.source_list(settings)` (`jobscout/app/runner.py:52`) hard-codes `(name, fn)` pairs.
  - `runner.collect` tags each job with `job["_collector"] = name`, and `runner.collect_linkedin` tags `linkedin_main`.
  - `runner.run` inserts `JOB_COLUMNS` plus `dedup_key`, `first_seen`, `status`, `grp` and `review_reason`.
- `runner.main()` takes no arguments. Tests call `runner.main()` directly (`tests/test_decide.py:188`, `tests/test_linkedin.py:518-770`) and monkeypatch `runner.collect` with `lambda settings, errors: []`. **Keep `collect(settings, errors)` callable with two arguments**, and pass a third one only as a keyword.
- `scheduler.run_child(timeout_min)` runs `python -m jobscout.app.runner` and kills it after the timeout.
- `POST /run` (`jobscout/app/web/app.py:423`) checks `runner.active_run` and `_run_thread`, then starts `run_child` in a thread. It returns an HTML `<span>` that htmx swaps into `#run-result`.
- `db.connect` runs `schema.sql` (`CREATE TABLE IF NOT EXISTS`) on every connection. There are no migrations.
- `jobs.html` has the columns Title, Company, Location, Remote, Pay, Status and an action column. Rows come from `_job_row.html`, which `POST /jobs/{id}/status` also returns alone (`hx-swap="outerHTML"`).
- There is no CSP and no static mount; htmx loads from unpkg in `base.html`.
- `settings.ENV_VARS` feeds `env_status()`, which shows on the settings page.

## Steps
One step is one commit. Run the test command before each commit.

- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/14-jobscout-sync-sources-jobs-page.md` (a copy of this file; set the front matter to `status: in-progress`)
    - Modify: `docs/plans/13-jobscout-public-sources.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Run `git fetch origin && git switch -c agent/jobscout-sync-and-jobs-page origin/main`.
    - Copy the file.
    - In plan 13, replace `Next: none` with `Next: [14. jobscout: per-source sync, score buttons, new sources, and a sortable, filterable jobs page](14-jobscout-sync-sources-jobs-page.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and `sh scripts/plan-index.sh --lint docs/plans/14-jobscout-sync-sources-jobs-page.md` exits 0.
  Risk: none.
  Escalate if: `jobscout/s01_collect/sources/higheredjobs.py` does not exist on `origin/main` (plan 13 not merged yet). Stop and tell the user.

- [x] 2. Add the `jobs.collector` column, its one-time backfill, and set it on insert
  Files:
    - Modify: `jobscout/_shared/schema.sql` (the jobs table: add `collector TEXT` after `source`)
    - Modify: `jobscout/_shared/db.py` (`connect`)
    - Modify: `jobscout/app/runner.py` (`run`: the `row.update(...)` call)
    - Test: `tests/test_db.py`
    - Test: `tests/test_runner.py`
  Change:
    - **`db.py`:** add `_migrate(conn)`, called in `connect` right after `conn.executescript(...)`.
      - It reads `PRAGMA table_info(jobs)`. If there is no `collector` column, it runs `ALTER TABLE jobs ADD COLUMN collector TEXT`.
      - In the same case only, it then runs `UPDATE jobs SET collector = CASE WHEN source IN ('usajobs','neogov','edjoin','higheredjobs','linkedin_main') THEN source ELSE 'jobspy' END WHERE collector IS NULL` and commits.
      - Before this plan those six were the only collectors, and jobspy rows hold a site name such as `indeed`.
      - Add the docstring `"""Add columns that older databases lack. Runs on every connect; a no-op once done."""`
    - **`runner.run`:** add `collector=job.get("_collector")` to the `row.update(...)` call.
    - **`tests/test_db.py`:** add `test_migrate_adds_and_backfills_collector`.
      - Create a db file with the old jobs table: copy the current `CREATE TABLE jobs` from `schema.sql` without `collector` into the test, using plain `sqlite3`.
      - Insert rows with `source` set to `indeed`, `usajobs` and `linkedin_main`, then call `db.connect(path)`.
      - Assert the collectors are `jobspy`, `usajobs` and `linkedin_main`.
      - Call `db.connect(path)` again and assert nothing changes.
    - **`tests/test_runner.py`:** add `test_run_sets_collector`. Call `runner.run(conn, Settings(), [job])` with a job dict that passes the filters (copy one from `tests/test_filters.py`) and has `_collector="edjoin"`. Assert `SELECT collector FROM jobs` returns `edjoin`.
  Done when: the test command passes.
  Risk: the migration runs on the live database at the first connect after deploy. It only adds a column and fills it once, so it is safe, but it can't be undone without a backup.
  Escalate if: any other table or code reads `jobs` with `SELECT *` into a fixed-size tuple (a new column would break it).

- [x] 3. Add the settings for the five new sources
  Files:
    - Modify: `jobscout/_shared/settings.py` (`ENV_VARS`, `SOURCE_NAMES`, the new models, `Sources`)
    - Modify: `jobscout/_shared/defaults/settings.yaml` (the `sources:` block, before `overrides`)
    - Modify: `.env.example`
    - Test: `tests/test_settings.py`
  Change:
    - **`ENV_VARS`:** append `"ADZUNA_APP_ID", "ADZUNA_APP_KEY"` after `"USAJOBS_EMAIL"`.
    - **`SOURCE_NAMES`:** `("jobspy", "usajobs", "neogov", "edjoin", "higheredjobs", "ats_boards", "adzuna", "weworkremotely", "himalayas", "remoteok", "linkedin_main")`. This order is the order of the Sources panel and of `source_list`.
    - **New models**, each subclassing `Model`:
      - `AtsBoards`: `enabled: bool = True`, `greenhouse: dict[str, str] = {}`, `ashby: dict[str, str] = {}`, `lever: dict[str, str] = {}`, `smartrecruiters: dict[str, str] = {}`. In each dict the key is the board slug or company id, and the value is the company name to store.
      - `Adzuna`: `enabled: bool = True`, `results_per_page: int = 50`, `max_days_old: int = 3`.
      - `WeWorkRemotely`: `enabled: bool = True`, `categories: list[str] = ["remote-devops-sysadmin-jobs"]`.
      - `Himalayas`: `enabled: bool = True`.
      - `RemoteOK`: `enabled: bool = True`.
    - **`Sources`:** add `ats_boards: AtsBoards = AtsBoards()`, `adzuna: Adzuna = Adzuna()`, `weworkremotely: WeWorkRemotely = WeWorkRemotely()`, `himalayas: Himalayas = Himalayas()` and `remoteok: RemoteOK = RemoteOK()`.
    - **`settings.yaml`:** add the same blocks with the same defaults. Above `ats_boards`, add this comment:
      `# slug: Company name. The slug is in the careers URL: boards.greenhouse.io/<slug>, jobs.ashbyhq.com/<slug>, jobs.lever.co/<slug>, jobs.smartrecruiters.com/<CompanyId> (case-sensitive).`
      Under `adzuna`, add `# needs ADZUNA_APP_ID and ADZUNA_APP_KEY (free at developer.adzuna.com)`.
    - **`.env.example`:** add `ADZUNA_APP_ID=` and `ADZUNA_APP_KEY=` after `USAJOBS_EMAIL=`.
    - **`tests/test_settings.py`:** assert `Settings(sources={"overrides": {"remoteok": {"titles": {"X": []}}}})` validates, and that `Settings().sources.ats_boards.greenhouse == {}`.
  Done when: the test command passes, including the existing `test_defaults_validate`.
  Risk: an existing test may compare the defaults file to `Settings()` field by field. If it does, keep the two in step.
  Escalate if: the settings page test (`tests/test_settings.py:97-103`) breaks on the new env var names in a way that needs a template change.

- [x] 4. Add the `ats_boards` source (Greenhouse, Ashby, Lever, SmartRecruiters)
  Files:
    - Create: `jobscout/s01_collect/sources/ats_boards.py`
    - Create: `tests/fixtures/greenhouse_sample.json`
    - Create: `tests/fixtures/ashby_sample.json`
    - Create: `tests/fixtures/lever_sample.json`
    - Create: `tests/fixtures/smartrecruiters_sample.json`
    - Test: `tests/test_sources.py`
  Change:
    - **Module layout:** imports `html`, `logging`, `datetime`/`timezone`, `from jobscout.s01_collect import filters, normalize` and `from . import _http, neogov`. Copy the structure of `higheredjobs.py`.
    - **Pure mappers**, one per platform, each taking `(data, company, settings)` and returning `list[dict]` with the 16 `JOB_COLUMNS` keys:
      - `map_greenhouse`, `map_ashby` and `map_lever`.
      - `map_smartrecruiters_list(data, settings)` returns the list items whose `name` passes `filters.title_close(name, settings)[0]`.
      - `map_smartrecruiters_detail(detail, company)` returns one dict.
      - Every mapper except the SmartRecruiters detail mapper skips items whose title fails `filters.title_close(title, settings)[0]`.
    - **Fields shared by every mapper:**
      - `source` is the platform name: `greenhouse`, `ashby`, `lever` or `smartrecruiters`. `source_id` is `str(id)`.
      - `city` and `state` come from `normalize.parse_location(location_text)`.
      - When there's no structured pay, `salary_min`, `salary_max` and `salary_interval` come from `normalize.parse_salary_text(description)`, with `salary_source="description"` when it finds an amount, else all four are `None`. This is the same fallback as `jobspy_src.map_row`.
      - `remote_type` comes from a helper `_workplace(value, title, location, description)`. Lowercase the value and strip `-` and spaces: `remote` maps to `remote`, `hybrid` to `hybrid`, `onsite` to `onsite`, and anything else falls back to `normalize.remote_type(title, location, description, False)`.
    - **Greenhouse:** `title`; `company` from the config value (fall back to `company_name`); `url` from `absolute_url`; `apply_url` None; `location_text` from `location.name`; `description` is `neogov.html_text(html.unescape(content or ""))`; `posted_at` from `first_published`; `remote_type` from `_workplace(None, ...)`.
    - **Ashby:** skip items where `isListed` is false. `url` is `jobUrl`, `apply_url` is `applyUrl`, `location_text` is `location`, `description` is `descriptionPlain`, `posted_at` is `publishedAt`, and `remote_type` is `_workplace(workplaceType, ...)`, or `remote` when `isRemote` is true.
      - Pay comes from the first `compensation.summaryComponents` item with `compensationType == "Salary"` and `currencyCode == "USD"`. The interval maps `1 YEAR` to `yearly` and `1 HOUR` to `hourly`; otherwise there is no structured pay. With structured pay, `salary_source` is `"direct_data"`.
    - **Lever:** `title` from `text`; `url` from `hostedUrl`; `apply_url` from `applyUrl`; `location_text` from `categories.location`; `description` from `descriptionPlain`; `posted_at` is `datetime.fromtimestamp(createdAt / 1000, timezone.utc).isoformat(timespec="seconds")`; `remote_type` from `_workplace(workplaceType, ...)`.
    - **SmartRecruiters detail:**
      - `title` comes from `name`; `company` from the config value; `url` from `postingUrl`; `apply_url` from `applyUrl`.
      - `location_text` comes from `location.fullLocation`.
      - `description` is `neogov.html_text(jobAd.sections.jobDescription.text)` plus, when present, a blank line and `neogov.html_text(jobAd.sections.qualifications.text)`.
      - `posted_at` comes from `releasedDate`.
      - `remote_type` is `remote` if `location.remote` is true, `hybrid` if `location.hybrid` is true, else `_workplace(None, ...)`.
    - **`collect(settings)`:**
      - It loops over each platform dict in `settings.sources.ats_boards`.
      - Greenhouse: `_http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})`.
      - Ashby: `_http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", params={"includeCompensation": "true"})`.
      - Lever: `_http.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})`.
      - SmartRecruiters: page `_http.get(f"https://api.smartrecruiters.com/v1/companies/{cid}/postings", params={"limit": 100, "offset": n, "country": "us"})` until `offset + limit >= totalFound`, with at most 10 pages. Then call `_http.get(item["ref"])` for each list item that passes the title check.
      - Each company is wrapped in try/except that logs `"ats_boards %s %s failed"` with the platform and slug, then continues, like `higheredjobs.collect`.
      - Dedupe on `url`.
    - **Fixtures:** hand-written, with 2 items each: one matching title (`Senior Systems Engineer`) and one not (`Account Executive`). Use the field shapes listed under Facts. The Greenhouse `content` must be HTML-escaped (`&lt;p&gt;Linux&lt;/p&gt;`). The SmartRecruiters fixture holds `{"list": {...}, "detail": {...}}`.
    - **Tests**, one per mapper:
      - Only the matching title survives.
      - `source`, `url`, `posted_at` and `remote_type` are right.
      - Greenhouse `description == "Linux"`.
      - Ashby USD yearly pay is mapped, and EUR pay gives `None`.
      - Lever `posted_at` is an ISO string in UTC.
      - `collect` with a fake `_http.get` that raises for one slug still returns the other slug's jobs.
  Done when: the test command passes.
  Risk: the Ashby `workplaceType` values `Hybrid`/`OnSite` and Lever's `onsite` spelling are unverified. `_workplace` falls back to text detection, so a wrong guess only weakens remote detection.
  Escalate if: a mapper needs a field not listed under Facts.

- [x] 5. Add the Adzuna source
  Files:
    - Create: `jobscout/s01_collect/sources/adzuna.py`
    - Create: `tests/fixtures/adzuna_sample.json`
    - Test: `tests/test_sources.py`
  Change:
    - **`API = "https://api.adzuna.com/v1/api/jobs/us/search/1"`.**
    - **`map_result(r) -> dict`:**
      - `source="adzuna"`, `source_id=str(r["id"])`, `url=r["redirect_url"]`, `apply_url=None`, `title`, and `company=r["company"]["display_name"]`.
      - `area = r["location"].get("area") or []`. When `len(area) >= 2`, `location_text = f"{area[-1]}, {area[1]}"` (city, state name); otherwise use `location.display_name`. `city` and `state` come from `normalize.parse_location(location_text)`.
      - `salary_min`/`salary_max` come from the result, with `salary_interval="yearly"`. `salary_source` is `"estimated"` when `str(r.get("salary_is_predicted")) == "1"`, else `"direct_data"` when either amount is present, else the `parse_salary_text` fallback from step 4. The filter already ignores `estimated` pay.
      - `description` is `r["description"]` (a snippet), `posted_at` is `r["created"]`, and `remote_type` is `normalize.remote_type(title, location_text, description, False)`.
    - **`collect(settings)`:**
      - Read `app_id`/`app_key` from `os.environ["ADZUNA_APP_ID"]`/`["ADZUNA_APP_KEY"]`.
      - For each title (each key of `settings.titles` and its variants) and each `place` in `settings.places`, call `_http.get(API, params={"app_id", "app_key", "what": title, "where": place.name, "distance": round(place.radius_miles * 1.609), "max_days_old", "results_per_page", "content-type": "application/json"})`.
      - Skip results whose title fails `filters.title_close`.
      - Log and continue on errors, but stop the loop on an HTTP 429 (`httpx.HTTPStatusError` with `response.status_code == 429`) and re-raise it, so the run summary shows `adzuna: ...`.
      - Dedupe on `source_id`.
    - **Fixture:** 2 results. One is `Systems Administrator` with `area: ["US", "California", "Los Angeles County", "Los Angeles"]` and `salary_is_predicted: "0"`; one has `salary_is_predicted: "1"`.
    - **Tests:**
      - `map_result` gives city/state `Los Angeles`/`CA`; predicted pay gives `estimated`.
      - `collect` builds the params from `Settings()` (one call per title × place), using a fake `_http.get` that records params, with `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` set by monkeypatch.
  Done when: the test command passes.
  Risk: the US `location.area` shape and the km unit of `distance` are unverified. The user's first smoke run shows real results.
  Escalate if: none during this step. After deploy, if `cli smoke` shows `adzuna` jobs with no state, the area mapping is wrong; report it rather than guessing.

- [x] 6. Add the We Work Remotely and RemoteOK sources
  Files:
    - Create: `jobscout/s01_collect/sources/weworkremotely.py`
    - Create: `jobscout/s01_collect/sources/remoteok.py`
    - Create: `tests/fixtures/weworkremotely_sample.xml`
    - Create: `tests/fixtures/remoteok_sample.json`
    - Test: `tests/test_sources.py`
  Change:
    - **`weworkremotely.parse_feed(xml_bytes, settings) -> list[dict]`:**
      - It parses `channel/item`.
      - It keeps items whose `region` is `USA Only` or `Anywhere in the World`, and whose job title passes `filters.title_close`.
      - `title` is split at the first `": "` into `company` and the job title; if there's no `": "`, the company is `None`.
      - `source="weworkremotely"`, `source_id` is the `guid`, and `url` is the `guid` text (the link without utm parameters). `apply_url` is None.
      - `location_text` is `"Remote (USA only)"` or `"Remote (anywhere)"`. `state` and `city` are None, and `remote_type="remote"`.
      - `description` is `neogov.html_text(item.findtext("description"))`. Pay uses the `parse_salary_text` fallback.
      - `posted_at` is `email.utils.parsedate_to_datetime(pubDate).date().isoformat()`, or None on error, as in `higheredjobs.py:33-36`.
    - **`weworkremotely.collect(settings)`:** for each category in `settings.sources.weworkremotely.categories`, call `_http.get(f"https://weworkremotely.com/categories/{cat}.rss", headers={"Accept": "application/rss+xml,application/xml"})`. Log and continue per category, and dedupe on `url`.
    - **`remoteok.map_items(data, settings) -> list[dict]`:**
      - It skips items without `position`; item 0 is the legal notice.
      - It skips titles that fail `filters.title_close`.
      - It keeps only items whose `location` is empty or matches `re.compile(r"\b(us|usa|united states|worldwide|anywhere|north america|americas)\b", re.I)`.
      - `source="remoteok"`, `source_id=str(id)`, `url=item["url"]` (the Remote OK page: the backlink its terms require), `apply_url=item.get("apply_url")`, `company`, `title=position`.
      - `location_text` is `location or "Remote"`. `state` and `city` are None, and `remote_type="remote"`.
      - A `salary_min`/`salary_max` of 0 becomes None. When either is set, the interval is `yearly` and `salary_source` is `"direct_data"`; otherwise use the description fallback.
      - `description` is `neogov.html_text(description)` and `posted_at` is `date`.
    - **`remoteok.collect(settings)`:** returns `map_items(_http.get("https://remoteok.com/api").json(), settings)`.
    - **Fixtures:**
      - WWR: 3 items: `Acme: Senior DevOps Engineer` (`USA Only`), `Beta: DevOps Engineer` (`Europe Only`) and `Gamma: Account Executive` (`Anywhere in the World`).
      - RemoteOK: the legal notice plus 3 jobs: a DevOps job in `United States`, a DevOps job in `EMEA` and a Sales job.
    - **Tests:**
      - Only Acme survives WWR, with `company == "Acme"`, `title == "Senior DevOps Engineer"` and `posted_at` as an ISO date.
      - Only the US DevOps job survives RemoteOK; salary 0 gives None, and `url` is the remoteOK.com URL.
  Done when: the test command passes.
  Risk: WWR's HTML pages return Cloudflare 403 to this sandbox. The RSS feed worked, but it may get blocked later; the source then logs an error and returns nothing.
  Escalate if: none.

- [x] 7. Add the Himalayas source
  Files:
    - Create: `jobscout/s01_collect/sources/himalayas.py`
    - Create: `tests/fixtures/himalayas_sample.json`
    - Test: `tests/test_sources.py`
  Change:
    - **`map_items(data, settings) -> list[dict]`** works on `data["jobs"]`:
      - It skips titles that fail `filters.title_close`.
      - It keeps items whose `locationRestrictions` is empty or contains `"United States"`.
      - `source="himalayas"`, `source_id=guid`, `url=guid`, `apply_url=applicationLink`, `company=companyName`.
      - `location_text` is `"Remote (" + ", ".join(locationRestrictions) + ")"`, or `"Remote"` when empty. `state` and `city` are None, and `remote_type="remote"`.
      - Pay is mapped only when `currency == "USD"`: `salaryPeriod` maps `annual` to `yearly`, `hourly` to `hourly` and `monthly` to `monthly`, with `salary_source="direct_data"`. Otherwise use the description fallback.
      - `description` is `neogov.html_text(description)` and `posted_at` is `datetime.fromtimestamp(pubDate, timezone.utc).isoformat(timespec="seconds")`.
    - **`collect(settings)`:**
      - For each title (each key of `settings.titles` and its variants), call `_http.get("https://himalayas.app/jobs/api/search", params={"q": title, "country": "US"})` and map the result.
      - Log and continue per title, and dedupe on `url`.
    - **Fixture:** 3 jobs: `Platform Engineer` (`["United States"]`, USD annual 200000–300000), `DevOps Engineer` (`["Canada"]`) and `Water Resources Engineer` (`[]`).
    - **Tests:** only the Platform Engineer survives (with `Settings()` default titles), pay is mapped yearly, and `posted_at` is an ISO date in UTC.
  Done when: the test command passes.
  Risk: none.
  Escalate if: none.

- [x] 8. Wire every source into one status list for the runner, the smoke command and the web page
  Files:
    - Modify: `jobscout/app/runner.py` (`source_list`; add `source_status`)
    - Test: `tests/test_runner.py`
    - Test: `tests/test_cli.py`
  Change:
    - **Add `source_status(settings) -> list[tuple[str, str]]`**, which returns `(name, reason)` for every name in `settings_mod.SOURCE_NAMES`, in that order. `reason` is `""` when the source can run. The reason texts, exactly:
      - `jobspy`: always `""`.
      - `usajobs`: `"sources.usajobs is false"`, or `"USAJOBS_API_KEY is not set"`.
      - `neogov`, `edjoin`, `higheredjobs`, `weworkremotely`, `himalayas` and `remoteok`: `f"sources.{name}.enabled is false"`.
      - `ats_boards`: `"sources.ats_boards.enabled is false"`, or `"no companies in sources.ats_boards"` when all four dicts are empty.
      - `adzuna`: `"sources.adzuna.enabled is false"`, or `"ADZUNA_APP_ID or ADZUNA_APP_KEY is not set"`.
      - `linkedin_main`: `"linkedin.enabled is false"`, or `"LINKEDIN_MAIN_EMAIL or LINKEDIN_MAIN_PASSWORD is not set"`.
    - **Rewrite `source_list(settings)`** to return `(name, module.collect)` for every name with `reason == ""` except `linkedin_main`.
      - Keep the lazy imports, now `from jobscout.s01_collect.sources import adzuna, ats_boards, edjoin, higheredjobs, himalayas, jobspy_src, neogov, remoteok, usajobs, weworkremotely`.
      - Map `jobspy` to `jobspy_src`.
    - **Tests:**
      - `source_status(Settings())` with no env keys gives `""` for jobspy, neogov, edjoin, higheredjobs, weworkremotely, himalayas and remoteok, and the exact reasons for usajobs, ats_boards, adzuna and linkedin_main.
      - With `ADZUNA_APP_*` set and one Greenhouse company, both are listed in `source_list`.
      - The existing smoke tests in `tests/test_cli.py` must still pass. If they assert the exact set of printed sources, update them to stub the new modules' `collect` with `lambda s: []`, the way `test_smoke_skips_usajobs_without_key` stubs jobspy.
  Done when: the test command passes.
  Risk: the smoke tests run every enabled source, and the new remote sources are enabled by default. Without stubs they hit the network guard and print errors, which tests may count.
  Escalate if: `cli smoke` needs a different source list from `runner.source_list`.

- [x] 9. Add runner modes: one source (`--source`), and pass arguments through `run_child`
  Files:
    - Modify: `jobscout/app/runner.py` (`collect`, `main`, `__main__` block)
    - Modify: `jobscout/app/scheduler.py` (`run_child`)
    - Test: `tests/test_runner.py`
  Change:
    - **`collect(settings, errors, only=None)`:** when `only` is set, use only the `source_list` entry with that name.
    - **`main(argv=None)`:**
      - Parse with `argparse.ArgumentParser(prog="jobscout.app.runner")`, using a mutually exclusive group with `--source` (`choices=settings_mod.SOURCE_NAMES`) and `--score` (`choices=["unscored", "all"]`).
      - Use `args = parser.parse_args(argv or [])`. **`None` must mean no arguments.** Tests call `runner.main()` under pytest, and its `sys.argv` must not be parsed.
      - The `__main__` block becomes `sys.exit(main(sys.argv[1:]))`.
    - **Full mode** (no flag) behaves exactly as today. Add `summary["mode"] = "full"`.
    - **Source mode:**
      - After the `runs` row is opened, look up `reason` from `source_status`. If it is not `""`, set `summary = {"mode": "source", "source": name, "collected": 0, "new": 0, "kept": 0, "dropped": {}, "errors": [f"{name} is disabled: {reason}"]}`.
      - Otherwise, skip `linkedin.run_lookups`. For `linkedin_main`, collect with `collect_linkedin(conn, settings, errors, info)` and extend errors with `linkedin.account_problems(conn, settings)`. For every other source, use `collect(settings, errors, only=name)`.
      - Then `summary = run(conn, settings, jobs, errors)` plus `mode`/`source`. **No scoring.**
      - Status, `finished_at` and `send_run_summary` work as in full mode.
    - **`scheduler.run_child(timeout_min, args=())`:** runs `[sys.executable, "-m", "jobscout.app.runner", *args]`. `_job` keeps calling `run_child(timeout)`.
    - **Tests:**
      - `runner.main(["--source", "edjoin"])` with `runner.source_list` monkeypatched to `[("edjoin", fake)]` and `decide.run` monkeypatched to fail the test if called: the job is inserted with `collector == "edjoin"` and `grp == "unscored"`, the summary `mode` is `source`, and `scored` is not in the summary.
      - `runner.main(["--source", "usajobs"])` without `USAJOBS_API_KEY`: run status `error`, and the error text contains `usajobs is disabled: USAJOBS_API_KEY is not set`.
      - `runner.main()` still works: the existing tests in `tests/test_decide.py` and `tests/test_linkedin.py` pass unchanged.
  Done when: the test command passes.
  Risk: argparse reading pytest's `sys.argv`. The `argv or []` rule prevents it.
  Escalate if: any existing test calls `runner.main` with arguments, or relies on `collect` having exactly two parameters in a way the keyword-only `only` breaks.

- [x] 10. Add the score modes: `--score unscored` and `--score all`, looping until done or the deadline
  Files:
    - Modify: `jobscout/app/runner.py` (`score_unscored`; add `_score_rows`, `score_all_unscored` and `rescore`; `main`)
    - Test: `tests/test_decide.py`
  Change:
    - **`_score_rows(conn, settings, rows, matched=None, keep_on_fail=False, deadline=None) -> tuple[int, int, bool]`** returns `(scored, failed, stopped)`. Move the body of today's `score_unscored` loop here.
      - Before each row, if `deadline is not None and time.monotonic() >= deadline`, return with `stopped=True`.
      - If `decision is None and keep_on_fail`, add 1 to `failed` and leave the row untouched.
      - If the new group is `match` and the row's previous `grp` was not `match`, append the id to `matched`. This is the new-match rule; for unscored rows it is the same as today.
    - **`score_unscored(conn, settings, limit=MAX_SCORED_PER_RUN, matched=None)`** keeps its signature and its return value `(scored, unscored_left)`, implemented with `_score_rows`. The existing tests at `tests/test_decide.py:166-180` must pass unchanged.
    - **`score_all_unscored(conn, settings, deadline, matched)`** returns `(scored, unscored_left)`. It repeats `score_unscored` in batches of `MAX_SCORED_PER_RUN` until `left == 0`, the deadline passes, or a batch scored 0 (every call failed, so stop instead of looping forever).
    - **`rescore(conn, settings, deadline, matched)`** returns `(scored, failed, left)`.
      - Its ids come from `SELECT id FROM jobs WHERE (score_json IS NOT NULL OR grp='unscored') AND status NOT IN ('applied','rejected') ORDER BY id`.
      - It reads each row fresh (`SELECT * FROM jobs WHERE id=?`) and calls `_score_rows` with `keep_on_fail=True` and `deadline`.
      - `left` is the number of ids not yet processed when it stopped.
    - **`main` score mode:**
      - Set `deadline = time.monotonic() + max(60, settings.schedule.run_timeout_min * 60 - 120)`, and skip lookups and collect.
      - `unscored` gives `summary = {"mode": "score", "scored", "unscored_left", "new_matches", "errors"}`.
      - `all` gives `summary = {"mode": "rescore", "scored", "failed", "left", "new_matches", "errors"}`.
      - Status `error` only if `errors` is non-empty (failed model calls are counted in `failed`, not in `errors`).
      - `send_run_summary` runs as in full mode.
    - **Tests**, copying the helpers in `tests/test_decide.py` (`add_unscored`, `good`):
      1. `score_all_unscored` with 3 unscored jobs and a `MAX_SCORED_PER_RUN` monkeypatched to 2: all 3 are scored.
      2. `score_all_unscored` when `decide.run` returns None: it returns, and doesn't loop forever.
      3. `rescore` skips a job with `status='applied'`, skips a `grp='review'` row whose `score_json` is NULL, and keeps a `match` row unchanged when `decide.run` returns None (`failed == 1`).
      4. `rescore` of a job already in `match` does not add it to `matched`.
      5. `rescore` with a deadline in the past processes nothing and reports every job as left.
      6. `runner.main(["--score", "all"])` writes a `mode: rescore` summary.
  Done when: the test command passes.
  Risk: a rescore calls the model once per job, and the deadline only stops new calls. One slow call can still run past the deadline, but the 2-minute margin covers it.
  Escalate if: `decide.run` caches or rate-limits in a way that changes these counts.

- [x] 11. Add the CLI commands `collect --source NAME` and `score [--all]`
  Files:
    - Modify: `jobscout/app/cli.py` (add `_run_runner`, `collect_cmd` and `score_cmd`; `main`)
    - Test: `tests/test_cli.py`
  Change:
    - **`_run_runner(argv) -> int`:**
      - It opens `db.connect()` and loads settings with `settings.load_settings(conn)`; use the module alias already imported in `cli.py`, or `from jobscout._shared import settings as settings_mod`.
      - If `runner.active_run(conn, timeout)` returns a row, it prints `a run is already in progress` and returns 1.
      - Otherwise it calls `runner.main(argv)`, reads the last `runs` row, prints `f"{row['status']}: {row['summary_json']}"`, and returns 0 if the status is `ok`, else 1.
    - **Subcommands:**
      - `collect`, with help `collect, filter and save one source now (no scoring)`, has `--source` (required, `choices=SOURCE_NAMES`) and runs `_run_runner(["--source", args.source])`.
      - `score`, with help `score unscored jobs now; --all rescores every job except applied and rejected`, has a `--all` flag and runs `_run_runner(["--score", "all" if args.all else "unscored"])`.
    - **Tests:**
      - `cli.main(["collect", "--source", "edjoin"])` with `runner.source_list` stubbed returns 0, and the output starts with `ok:`.
      - With a fresh `running` row inserted, it prints `a run is already in progress` and returns 1.
      - `cli.main(["score", "--all"])` with `decide.run` stubbed returns 0.
  Done when: the test command passes.
  Risk: none.
  Escalate if: none.

- [x] 12. Add the Sources panel and the score buttons to the jobs page
  Files:
    - Modify: `jobscout/app/web/app.py` (`run_now`; add `_start_run`, `run_source` and `run_score`; `index` context)
    - Modify: `jobscout/app/web/templates/jobs.html` (the run area and the last-run line)
    - Create: `tests/test_jobs_page.py`
  Change:
    - **`_start_run(args) -> str`:** the body of today's `run_now`, but it starts `scheduler.run_child` with `args=(timeout, args)`. It returns the same two `<span>` messages. `run_now` becomes `return _start_run(())`.
    - **`POST /run/source/{name}` (`run_source`):**
      - If `name` is not in `SOURCE_NAMES`, return 404.
      - If its `source_status` reason is not `""`, return `f"<span>{name} is disabled: {reason}</span>"` with status 200, because htmx swaps only 2xx responses.
      - Otherwise return `_start_run(("--source", name))`.
    - **`POST /run/score` and `POST /run/rescore`:** `_start_run(("--score", "unscored"))` and `_start_run(("--score", "all"))`.
    - **Escape the reason text** with `html.escape` (it contains no user input today, but keep it safe).
    - **`index`:** pass `sources = runner.source_status(cfg)` to the template.
    - **`jobs.html`:** under the Run now button, add a `<details open><summary>Sources</summary>` block.
      - Each source is a `<button hx-post="/run/source/{{ name }}" hx-target="#run-result" hx-swap="innerHTML">{{ name }}</button>`. A disabled source gets `disabled title="{{ reason }}"` and a `<small>` with the reason after it.
      - Then a second line with `Score unscored` (`hx-post="/run/score"`) and `Rescore all` (`hx-post="/run/rescore"`, `hx-confirm="Rescore every job except applied and rejected? This calls the model once per job."`).
      - All buttons target `#run-result`.
    - **Last-run line:** show `{{ last_run.summary.get("mode", "full") }}` and, when present, `({{ last_run.summary.source }})` after the status.
      - For `mode` `score`, show `scored N, unscored left M`. For `rescore`, show `scored N, failed F, left L`. Otherwise keep today's collected/new/kept text.
    - **Tests** (copy `setup_env`, `add_job` and `AUTH` from `tests/test_runner.py`):
      - `GET /` lists every `SOURCE_NAMES` button, and the `usajobs` button is `disabled` with its reason when `USAJOBS_API_KEY` is unset.
      - `POST /run/source/bogus` returns 404.
      - `POST /run/source/usajobs` without the key returns 200 containing `usajobs is disabled`.
      - `POST /run/source/edjoin` with `scheduler.run_child` monkeypatched to record its args returns `Run started`, and the recorded args are `(45, ("--source", "edjoin"))`. Join the thread or poll the record list briefly.
      - `POST /run/rescore` records `("--score", "all")`.
  Done when: the test command passes.
  Risk: the module-level `_run_thread` carries over between tests. Monkeypatch `app_module._run_thread = None` in each test.
  Escalate if: `scheduler.run_child` is imported into `app.py` in a way that a monkeypatch on `scheduler` doesn't reach. Then patch the name `app.py` uses.

- [x] 13. Add the Source and Posted columns, and the collector filter
  Files:
    - Modify: `jobscout/app/web/app.py` (add `_posted`; `_view`; `index`)
    - Modify: `jobscout/app/web/templates/jobs.html` (the filter form, group links, header, colspan)
    - Modify: `jobscout/app/web/templates/_job_row.html`
    - Modify: `jobscout/app/web/templates/job_detail.html` (add Source and Posted lines after `Group:`)
    - Test: `tests/test_jobs_page.py`
  Change:
    - **`_posted(posted_at, first_seen, now=None) -> tuple[str, str, str]`** returns `(label, title, sort)`. `now` defaults to `datetime.now(timezone.utc)`.
      - **Parsing:** use `datetime.fromisoformat`. A date without a time means midnight UTC, and a naive datetime counts as UTC. A value that can't be parsed counts as missing.
      - **Age:** `days = (now.date() - dt.astimezone(timezone.utc).date()).days`. A negative count becomes 0. The age text is `today` when `days == 0`, else `f"{days}d ago"`.
      - **When posted_at parses:** the label is the age text, `title = f"Posted {posted_at}"`, and `sort` is `dt` in UTC formatted as `%Y-%m-%dT%H:%M:%S`.
      - **Else when first_seen parses:** the label is `f"~{age} (first seen)"`, `title = f"First seen {first_seen}; the source gives no posted date"`, and `sort` is formatted the same way from `first_seen`.
      - **Else:** `("", "", "")`.
    - **`_view`:** add these keys:
      - `source` (`row["source"] or ""`) and `collector` (`row["collector"] or ""`).
      - `source_label`: `source` when it equals `collector` or `collector` is empty; otherwise `f"{source} · {collector}"`.
      - `posted_label`, `posted_title` and `posted_sort` from `_posted(row["posted_at"], row["first_seen"])`.
      - `pay_sort`: the annual number from `_pay(row)` as a string, or `""`.
    - **`index(request, grp=None, source=None)`:**
      - `collectors` is a list of `(name, n)` from `SELECT collector, COUNT(*) AS n FROM jobs WHERE collector IS NOT NULL GROUP BY collector ORDER BY collector`.
      - If `source` is not in those names, set it to `None`.
      - When `source` is set, add `AND collector=?` to the jobs query and a `WHERE collector=?` to the counts query.
      - Pass `source` and `collectors` to the template.
    - **`jobs.html`:**
      - Add a `<form method="get">` with `<input type="hidden" name="grp" value="{{ grp }}">` and `<select name="source" onchange="this.form.submit()">`. The select has `<option value="">all sources</option>` plus one option per collector (`name (n)`, with `selected` on the current one), followed by `<noscript><button>Filter</button></noscript>`.
      - Group links become `/?grp={{ g }}{% if source %}&source={{ source|urlencode }}{% endif %}`.
      - The header is: Title, Company, Location, Remote, Source, Posted, Pay, Status, and the empty action column. The empty-row `colspan` becomes 9.
    - **`_job_row.html`:**
      - After Remote, add `<td data-v="{{ j.source_label }}">{{ j.source_label }}</td>` and `<td data-v="{{ j.posted_sort }}" title="{{ j.posted_title }}">{{ j.posted_label }}</td>`.
      - The Pay cell gets `data-v="{{ j.pay_sort }}"`.
    - **`job_detail.html`:** add `Source: {{ j.source_label }}<br>` and `Posted: <span title="{{ j.posted_title }}">{{ j.posted_label }}</span><br>`.
    - **Tests:**
      - `_posted` with a fixed `now=datetime(2026, 12, 31, 12, tzinfo=timezone.utc)`:
        - `"2026-12-28"` gives `3d ago`.
        - `"2026-12-20T00:00:00.0000"` gives `11d ago`.
        - `"2026-12-31T08:48:28.999Z"` gives `today`.
        - `None` with first_seen `"2026-12-29T00:00:00+00:00"` gives `~2d ago (first seen)`.
        - `"garbage"` with no first_seen gives `("", "", "")`.
      - **Page:** with two jobs (collector `jobspy`, source `indeed`; collector `edjoin`, source `edjoin`):
        - `GET /?grp=unscored` shows `indeed · jobspy` and `edjoin`.
        - `GET /?grp=unscored&source=edjoin` shows only the EdJoin job.
        - `GET /?grp=unscored&source=bogus` shows both.
  Done when: the test command passes, and the existing `test_jobs_page_and_status` in `tests/test_runner.py` still passes.
  Risk: `fromisoformat` on Python 3.12 with the 4-digit USAJOBS fraction. The test above catches it.
  Escalate if: the USAJOBS format fails to parse on 3.12. Report it; don't change the stored data.

- [x] 14. Add client-side column sorting to the jobs table
  Files:
    - Modify: `jobscout/app/web/templates/jobs.html` (the header attributes and an inline `<script>` at the end of the content block)
    - Modify: `jobscout/app/web/templates/_job_row.html` (no change if step 13 already added `data-v`; otherwise add it)
    - Test: `tests/test_jobs_page.py`
  Change:
    - **Header:** give the `<table>` `id="jobs"`. Each sortable `<th>` gets `data-sort="text"` or `data-sort="num"`, and Posted and Pay also get `data-first="desc"`:
      - Title, Company, Location, Remote, Source and Status: `text`.
      - Posted: `text` (an ISO string), with `data-first="desc"`.
      - Pay: `num`, with `data-first="desc"`.
      - The action column gets no `data-sort`.
      - Add `style="cursor:pointer"` to the sortable headers.
    - **Script:** about 40 lines of plain JavaScript in a `<script>` block at the end of `{% block content %}`, with no library:
      1. On a `th[data-sort]` click, compute the column index. The direction is `data-first` (default `asc`) on a new column, and flips on a repeat click of the same column.
      2. Each cell's value is `td.dataset.v` if set, else the `select` value if the cell has a `<select>`, else `td.textContent.trim()`. Lowercase text values; use `parseFloat` for `num`.
      3. Empty values go last in either direction.
      4. Ties keep the current order: sort an array of `[row, index]`.
      5. Re-append the rows to the `tbody`. Skip the single "No jobs in this group." row; leave it alone when it is the only row.
      6. Show the direction by setting `aria-sort="ascending"` or `"descending"` on the active `th`, removing it from the others, and adding ` ▲` or ` ▼` in a `<span class="sort-ind">` that is removed from the other headers.
    - The script reads values when a header is clicked. A row swapped by the status `<select>` (`outerHTML`) still sorts correctly.
    - **Tests:** `GET /` contains `data-sort="num"` on the Pay header and `<table id="jobs"`, and a row's Pay cell has `data-v="208000.0"` (the `add_job` default: 100 hourly).
      - Use the exact string `str(_pay(row))` returns. If it is `208000.0`, assert that; otherwise assert what it returns.
  Done when:
    - The test command passes.
    - A manual browser check passes, if you have a browser. Start the app with `docker run --rm -p 8099:8099 -v "$PWD":/app -w /app -e APP_PASSWORD=x -e JOBSCOUT_DB=/tmp/j.db python:3.12 sh -c "pip install -q -r requirements.txt && python -c \"from jobscout._shared import db; c=db.connect(); [c.execute(\\\"INSERT INTO jobs(dedup_key,title,grp,salary_max,salary_interval,first_seen) VALUES(?,?,'unscored',?,'yearly','2026-12-30T00:00:00+00:00')\\\", (k,k,p)) for k,p in (('a',150000),('b',200000))]; c.commit()\" && uvicorn jobscout.app.web.app:app --host 0.0.0.0 --port 8099"`, open `http://localhost:8099/?grp=unscored`, and check that clicking Pay twice reverses the order.
    - If no browser is available, say so in the PR body instead of claiming you checked.
  Risk: JavaScript has no automated test here. Keep it small and readable.
  Escalate if: the page has a Content-Security-Policy that blocks inline scripts. None was found, but check the response headers.

- [x] 15. Update the README and the CONTEXT files
  Files:
    - Modify: `README.md` (`## Commands`, `## Sources`)
    - Modify: `jobscout/s01_collect/CONTEXT.md` (the sources list at line 13)
    - Modify: `jobscout/_shared/CONTEXT.md` (the settings blocks list; the jobs schema note)
    - Modify: `jobscout/app/CONTEXT.md` (`Also:`, `## Process`)
  Change:
    - **README `## Commands`:** add `docker exec jobscout python -m jobscout.app.cli collect --source neogov`, `... cli score` and `... cli score --all`, each with a one-line explanation (the same wording as the CLI help).
      - Say that the jobs page has the same actions in its Sources panel. A manual source run doesn't score; NEOGOV still fetches each employer at most once per `min_hours`.
    - **README `## Sources`:** add one bullet per new source, in the style of the existing bullets:
      - `ats_boards`: company slugs per platform in `sources.ats_boards`, empty by default, with where to find a slug.
      - Adzuna: needs `ADZUNA_APP_ID`/`ADZUNA_APP_KEY`; the salary is sometimes Adzuna's estimate, which the filter ignores.
      - We Work Remotely: the DevOps/Sysadmin feed, USA-only or anywhere.
      - Himalayas: remote jobs open to the US.
      - RemoteOK: links back to Remote OK, as its terms require.
      - Update the overrides sentence to list every `SOURCE_NAMES` value.
      - Add one paragraph: each job shows its site and its collector (`indeed · jobspy`), the page filters by collector, any column header sorts, and Posted shows the age (`~… (first seen)` when the source gives no date).
    - **`s01_collect/CONTEXT.md`:** list `ats_boards.py`, `adzuna.py`, `weworkremotely.py`, `himalayas.py` and `remoteok.py` with one phrase each. Under `## Adding a source`, add: also add it to `runner.source_status` with its disabled reason.
    - **`_shared/CONTEXT.md`:** add the five settings blocks. Add: `jobs.collector` holds the collector name (`runner.source_list` names) and `jobs.source` holds the site; `db._migrate` adds missing columns to older databases.
    - **`app/CONTEXT.md`:** `runner.py` gains `source_status`, `score_all_unscored` and `rescore`, and its modes are `--source NAME` and `--score unscored|all`. `cli.py` gains `collect` and `score`. The web routes gain `POST /run/source/{name}`, `/run/score` and `/run/rescore`. Under `## Process`, add one line: manual modes skip the stages they don't need (a source run doesn't score, and a score run doesn't collect).
  Done when: `python3 -I _tools/links.py .` exits 0, and the test command passes (the docs-link tests).
  Risk: none.
  Escalate if: none.

- [x] 16. Close the plan and open a draft PR
  Files:
    - Modify: `docs/plans/14-jobscout-sync-sources-jobs-page.md` (front matter and checkboxes)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Set the front matter to `status: done`, tick every step, and run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR into `main` titled "Per-source sync, score buttons, five new sources, sortable and filterable jobs page". Never merge it.
    - **In the PR body, list these user steps:**
      1. After the merge and redeploy, open `/`. The first connect adds `jobs.collector` and fills it for existing jobs. Check that the source filter lists `jobspy` and the other collectors.
      2. To use Adzuna, register a free app at developer.adzuna.com. Add `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` to the stack's `.env` on ubuntu02, then recreate the container.
      3. In `/settings`, add companies under `sources.ats_boards.greenhouse`, `ashby`, `lever` or `smartrecruiters` as `slug: Company name`. The blocks get their defaults automatically; paste them only to change them.
      4. Run `docker exec jobscout python -m jobscout.app.cli smoke`. Expect lines for `weworkremotely`, `himalayas` and `remoteok`, plus `adzuna` and `ats_boards` once configured.
         - `weworkremotely: 0 jobs, 1 errors` with a 403 means the feed is blocked from ubuntu02. Then set `sources.weworkremotely.enabled: false`.
         - For Adzuna, check that the jobs show a state. If they don't, report it: the US location shape was unverified.
      5. Click one source button in the Sources panel, reload after it finishes, and check the last-run line says `source (<name>)`.
      6. "Rescore all" calls the model once per job and stops 2 minutes before `schedule.run_timeout_min`. Click it again if the last-run line shows jobs left.
    - In the PR body, also say whether the manual sorting check in step 14 was done in a browser.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing.
  Risk: none.
  Escalate if: CI `pytest` fails while the local container run passed.

## Out of scope
- HN "Who is hiring", Workday tenants, CalCareers, Remotive, Jooble, CareerOneStop, The Muse, Dice and Built In.
- Seeding any ATS company list. The user fills it in later.
- Changing dedupe across sources. The first collector that sees a job keeps it.
- Changing NEOGOV's `min_hours` behavior for manual runs.
- Changing the scheduled full run's scoring (it stays one batch of `MAX_SCORED_PER_RUN`), or how `decide`, `score` or Telegram messages work.
- A Fit column, server-side sorting, or a JavaScript library.
- Requesting or storing the Adzuna key. The user adds it to `.env` on the host.
