---
status: done
---
# 13. jobscout: NEOGOV, EdJoin and HigherEdJobs sources, per-site searches, Minneapolis and Orange County
Goal: jobscout collects public-sector and education jobs from NEOGOV (governmentjobs.com and schooljobs.com), EdJoin and HigherEdJobs; any site can override the shared titles and places; the defaults add Minneapolis, MN and Orange County, CA.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-public-sources
Base: origin/main after plan 12 (`12-jobscout-icm-restructure.md`) is merged
Previous: [12. jobscout: ICM restructure into numbered stage packages](12-jobscout-icm-restructure.md) · Next: [14. jobscout: per-source sync, score buttons, new sources, and a sortable, filterable jobs page](14-jobscout-sync-sources-jobs-page.md) · Index: [_index.md](_index.md)

## Context
- This file starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/13-jobscout-public-sources.md`. After that, edit and tick only the repo copy.
- **Paths are the ones after plan 12:**
  - `jobscout/_shared/settings.py`, `jobscout/_shared/defaults/settings.yaml`
  - `jobscout/s01_collect/filters.py`, `jobscout/s01_collect/normalize.py`, `jobscout/s01_collect/sources/`
  - `jobscout/app/runner.py`, `jobscout/app/cli.py`
- Read `AGENTS.md` and `jobscout/s01_collect/CONTEXT.md` first. Its `## Adding a source` section is the pattern to follow.
- Copy `jobscout/s01_collect/sources/usajobs.py` (`map_item` and `collect`) for module shape, and `tests/test_sources.py` for test style. Fixtures go in `tests/fixtures/`. Tests never touch the network.

**Decisions (made by the user in chat, 2026-12-31):**
1. **First sources: NEOGOV, EdJoin and HigherEdJobs.** CalCareers, Greenhouse/Lever/Ashby, We Work Remotely, RemoteOK and HN are later plans.
2. **NEOGOV terms of use:**
   - Its terms (§6) ban robots, and robots.txt disallows `*`. The user accepts this for personal use.
   - Limits: at most one fetch per employer per day, an honest User-Agent, and no browser automation.
   - `sources.neogov.min_hours` (default 20) enforces this across the twice-daily runs.
3. **NEOGOV employer list:** Southern California plus a new Minneapolis, Minnesota list, configurable in settings.
4. **Minneapolis, MN and Orange County, CA** are added to the shared `places`, so every site searches them. `MN` is added to `remote_states_ok`.
5. **Searches are configurable two ways:**
   - The shared `titles` and `places` apply to every site.
   - `sources.overrides.<site>` can replace `titles` and/or `places` for one site.
   - The override applies to both that site's search and the keep/drop filter for that site's jobs.
   - Only titles and places can be overridden. The user rejected also overriding pay floor and seniority.

**Facts checked from this sandbox on 2026-12-31 (plain Python `urllib`, User-Agent `jobscout-personal/0.1 (single-user job alerts)`):**
- **NEOGOV feed:**
  - `https://www.governmentjobs.com/SearchEngine/JobsFeed?agency=<slug>` returns RSS 2.0 for any agency. `lacoe` works on the governmentjobs.com host, and `lacity` works on schooljobs.com. So one host is enough: always use `www.governmentjobs.com`.
  - Item links may redirect to schooljobs.com. That's fine.
  - The feed has no keyword filter. `lacounty` is about 11.5 MB.
  - An unknown slug returns 200 with an empty channel (no `<title>`, no items). Report that as an error.
  - The body starts with a UTF-8 BOM: parse `ET.fromstring(resp.content.decode("utf-8-sig").encode())`.
  - Channel `<title>` looks like `Los Angeles County Office of Education, CA`.
  - Item children: `guid`, `link`, `title`, `description` (escaped HTML of the full posting), `pubDate` (RFC 822), and in namespace `http://www.neogov.com/namespaces/JobListing`: `jobId`, `minimumSalary`, `maximumSalary`, `salaryInterval` (`Month`, `Hour`; others likely), `jobType` (`Open`, `Full-time`, `Promotional only`), `department`, `location` (for example `9300 Imperial Highway, Annex, Downey` or `Downey`), `employerzipcode`.
- **Slugs that answered with an employer title on 2026-12-31:**
  - SoCal: `lacounty`, `lacity`, `lacoe`, `lawa`, `longbeach`, `longbeachusd`, `pasadena`, `glendaleca`, `santamonica`, `smc`, `culvercity`, `elsegundo`, `montereypark`, `whittier`, `westcovina`, `pomona`, `downey` (Downey USD), `elcamino`, `santaclarita`, `canyons`, `palmdale`, `ventura` (Ventura County), `vcccd`, `riverside` (County of Riverside), `rccd`, `sanbernardino` (San Bernardino County), `sbccd`, `ontario`, `irvine`, `anaheim`, `fullerton`, `santaana`, `costamesa`, `huntingtonbeach`, `newportbeach`, `orange` (City of Orange), `socccd`, `cccd`, `sdcounty`, `sandiego`.
  - Minneapolis area: `minneapolismn`, `hennepin`, `ramsey`, `stpaul`, `dakota`, `bloomingtonmn`, `plymouthmn`, `metrocouncil`, `hennepintech`.
  - No slug was found for the County of Orange: `ocgov` and `orangecounty` returned empty.
- **EdJoin (California K-12 only):**
  - robots.txt is `Allow: /`.
  - JSON search: `https://www.edjoin.org/Home/LoadJobs?rows=50&page=1&sort=postingDate&sortVal=0&order=desc&keywords=<kw>&location=&searchType=all&regions=&jobTypes=&days=0&empType=&catID=0&onlineApps=null&recruitmentCenterID=0&stateID=0&regionID=0&districtID=0&searchID=0`
  - It returns `{"search", "totalPages", "totalRecords", "totalOpenings", "displayRecords", "data": [...]}`.
  - Item keys used: `postingID`, `positionTitle` (may have trailing spaces), `districtName`, `city`, `countyName` (for example `Orange`), `stateName`, `postingDate` (`/Date(<ms>)/`), `salaryInfo`, `SalaryInfoSelect` (`Pay Range` or other), `PayRangeFrom`/`PayRangeTo` (`$7,999`), `PayRangeDropdown` (`Monthly`), `SingleRate`, `SingleRateDropdown`, `FullTimePartTime`.
  - There's no description in the list. `https://www.edjoin.org/Home/JobPosting/<postingID>` resolves, and its one `<script type="application/ld+json">` is a schema.org `JobPosting` with an HTML `description`. Load it with `json.loads(text, strict=False)`.
  - `keywords=systems administrator` returned 3 records.
- **HigherEdJobs:**
  - `https://www.higheredjobs.com/rss/categoryFeed.cfm?catID=<id>` returns RSS **only with** the header `Accept: application/rss+xml,application/xml`. Without it, an Incapsula bot page comes back (HTTP 200, about 1 KB HTML, contains `Incapsula`).
  - IT categories: `173` Network/System Administrator, `163` IT Manager/Director, `162` Other IT, `161` IT Support and Training, `160` Web Developer.
  - Items have only `title`, `description` (`Org Name (City, ST)`), `link`, `pubDate` and `guid`. The feed is national.
  - Job detail pages are behind Incapsula, so **there is no job description and no salary**. Rejected: fetching detail pages.
- **Decision added while planning:** HigherEdJobs jobs have no description, and an empty description scores as full skill coverage (`code_score`: no required skills means `coverage` 1.0). Such jobs therefore go straight to `review` with reason `no description (HigherEdJobs feed)` instead of being scored. A source sets this by adding the optional key `_review_reason` to a job dict.
  - Rejected: sending every empty-description job to review. It changes existing behavior and tests.

**Conventions:**
- **HTTP:** every new source fetches through `jobscout/s01_collect/sources/_http.py` (step 4). It sets `USER_AGENT = "jobscout/1.0 (single-user personal job alerts)"` and a 60 s timeout. `tests/conftest.py` gets an autouse fixture that makes `_http.get` raise, so no test reaches the network by accident.
- **Errors:** log per-request errors with `log.exception(...)` and continue (as `usajobs.collect` does). `cli smoke` counts ERROR log records as errors.
- **Pre-filtering:** a new source keeps only items where `filters.title_close(title, settings)[0]` is true, so the run summary's `dropped.title` count isn't flooded by whole-employer feeds.
- **Collector tags:** `runner.collect` adds `job["_collector"] = <collector name>`. `runner.run` uses it to pick the per-site settings. Keys starting with `_` are not in `JOB_COLUMNS`, so they are never inserted.
- **Collector names**, used for overrides and errors: `jobspy`, `usajobs`, `neogov`, `edjoin`, `higheredjobs`, `linkedin_main`.

**Tests and checks:**
- `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`. Use a jobscout test DAG instead if one exists.
- `python3 -I _tools/links.py .`
- `sh scripts/plan-index.sh --lint docs/plans/13-jobscout-public-sources.md`, `sh scripts/plan-index.sh`, `sh scripts/plan-index.sh --check`

## Steps
- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/13-jobscout-public-sources.md` (copy of this file, frontmatter `status: in-progress`)
    - Modify: `docs/plans/12-jobscout-icm-restructure.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - `git fetch origin && git switch -c agent/jobscout-public-sources origin/main`.
    - Copy the file.
    - In plan 12, replace `Next: none` with `Next: [13. jobscout: NEOGOV, EdJoin and HigherEdJobs sources, per-site searches, Minneapolis and Orange County](13-jobscout-public-sources.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and `sh scripts/plan-index.sh --lint docs/plans/13-jobscout-public-sources.md` exits 0.
  Risk: none.
  Escalate if: `jobscout/app/runner.py` or `jobscout/s01_collect/CONTEXT.md` does not exist on `origin/main` (plan 12 not merged).

- [x] 2. Add the new settings: per-site overrides, source blocks, new places
  Files:
    - Modify: `jobscout/_shared/settings.py` (new models before `Sources`, new fields on `Sources`, `Settings.for_source`, the `places` and `remote_states_ok` defaults)
    - Modify: `jobscout/_shared/defaults/settings.yaml`
    - Test: `tests/test_settings.py`
  Change:
    - Add `SOURCE_NAMES = ("jobspy", "usajobs", "neogov", "edjoin", "higheredjobs", "linkedin_main")`.
    - Add these models (all subclass `Model`):
      - `SourceSearch`: `titles: dict[str, list[str]] | None = None`, `places: list[Place] | None = None`
      - `Neogov`:
        - `enabled: bool = True`
        - `agencies: list[str] = [<the 40 SoCal slugs, then the 9 Minneapolis slugs, in the order listed in Context>]`
        - `min_hours: int = 20`
        - `skip_promotional: bool = False`. The user works at LACOE, so `Promotional only` LACOE jobs are open to him; keep them by default.
      - `Edjoin`: `enabled: bool = True`, `counties: list[str] = ["Los Angeles", "Orange", "Ventura", "Riverside", "San Bernardino"]`, `rows: int = 50`
      - `HigherEdJobs`: `enabled: bool = True`, `categories: list[int] = [173, 163, 162]`
    - On `Sources`, add `neogov: Neogov = Neogov()`, `edjoin: Edjoin = Edjoin()`, `higheredjobs: HigherEdJobs = HigherEdJobs()` and `overrides: dict[str, SourceSearch] = {}`.
    - Add a `field_validator("overrides")` that raises `ValueError(f"unknown source {k!r}; use one of {', '.join(SOURCE_NAMES)}")` for a key not in `SOURCE_NAMES`.
    - Add a `Settings` method:
      ```python
      def for_source(self, name):
          """These settings with sources.overrides[name] applied; self when there is none."""
          o = self.sources.overrides.get(name) if name else None
          if o is None or (o.titles is None and o.places is None):
              return self
          s = self.model_copy(deep=True)
          if o.titles is not None:
              s.titles = o.titles
          if o.places is not None:
              s.places = o.places
          return s
      ```
    - Set the `places` default to three entries: `Los Angeles, CA` (radius 40), `Orange County, CA` (radius 25) and `Minneapolis, MN` (radius 30). Set `remote_states_ok` to `["CA", "MN"]`.
    - Mirror every default in `settings.yaml`. Under `sources:`, add `neogov:`, `edjoin:` and `higheredjobs:` blocks with the same values, and `overrides: {}`. Above `overrides`, add a YAML comment showing one example: `#   usajobs: {places: [{name: "Los Angeles, CA", radius_miles: 40}]}`. `test_defaults_validate` asserts the YAML equals `Settings()`.
    - Tests:
      - `test_for_source_override`: with `Settings(sources={"overrides": {"edjoin": {"titles": {"Systems Administrator": []}}}})`:
        - `for_source("edjoin").titles == {"Systems Administrator": []}`
        - `for_source("edjoin").places` equals the shared places
        - `for_source("neogov")` is the same object
        - the shared `titles` didn't change
      - `test_unknown_override_named`: saving YAML with `sources: {overrides: {monster: {}}}` returns an error containing `unknown source 'monster'`.
  Done when: the pytest container command passes, including `test_defaults_validate` and the two new tests.
  Risk: `Orange County, CA` is not a city. Indeed accepts it, but USAJOBS `LocationName` may not. Step 8's user smoke shows it.
  Escalate if: `test_defaults_validate` can't be made to pass without changing a value the user didn't ask for.

- [x] 3. Apply per-site settings in collect and filter; one source list for runner and smoke
  Files:
    - Modify: `jobscout/app/runner.py` (`collect`, `collect_linkedin`, `run`; new `source_list`)
    - Modify: `jobscout/app/cli.py` (`_sources`, `_smoke_settings`)
    - Test: `tests/test_runner.py`, `tests/test_filters.py`
  Change:
    - Add `source_list(settings) -> list[tuple[str, callable]]` to `runner.py`. Move today's list-building from `collect()` into it: `("jobspy", jobspy_src.collect)`, plus `("usajobs", usajobs.collect)` when `settings.sources.usajobs` is on and `USAJOBS_API_KEY` is set. Keep the lazy import inside the function.
    - `collect(settings, errors)`: loop over `source_list(settings)`. Call `fn(settings.for_source(name))` and set `job["_collector"] = name` on every returned job. Keep the try/except per source.
    - `collect_linkedin`: set `job["_collector"] = "linkedin_main"` on each returned job.
    - `run()`:
      - Call `filters.apply(job, settings.for_source(job.get("_collector")), conn)`.
      - Set `review_reason = "location wording" if unclear else job.get("_review_reason")`, and `grp = "review" if review_reason else "unscored"`.
    - `cli._sources(settings)`: return `runner.source_list(settings)`, importing `from jobscout.app import runner` inside the function. This removes the duplicate list.
    - `cli.smoke`: call `fn(settings.for_source(name))`. In `_smoke_settings`, apply the same truncation (first title, no variants, first place) to every override that sets `titles` or `places`.
    - Tests:
      - `test_run_uses_source_override` in `tests/test_filters.py`:
        - Settings: `overrides={"edjoin": {"titles": {"Pastry Chef": []}}}`.
        - Run `runner.run` on `job(title="Pastry Chef", _collector="edjoin")` and on `job(title="Pastry Chef", url="https://x.test/2", company="B")`.
        - Expect the first kept and the second dropped as `title`.
      - `test_review_reason_from_source` in `tests/test_filters.py`: `job(_review_reason="no description (HigherEdJobs feed)")` is inserted with `grp == "review"` and that reason.
      - `test_collect_tags_and_overrides` in `tests/test_runner.py`:
        - Monkeypatch `runner.source_list` to return `[("edjoin", fake)]`, where `fake` records `settings.titles` and returns `[{"title": "a"}]`.
        - With an `edjoin` titles override, assert that `fake` saw the override titles and that the returned job has `_collector == "edjoin"`.
  Done when: the pytest container command passes, including the unchanged smoke tests in `tests/test_cli.py` and `tests/test_smoke_linkedin.py`.
  Risk: `test_cli.py` patches `jobspy_src.collect` and `usajobs.collect` on the module. `source_list` reads the module attributes at call time, so the patches still apply.
  Escalate if: a test patches `cli._sources` directly and breaks.

- [x] 4. Add the shared HTTP helper and the NEOGOV source
  Files:
    - Create: `jobscout/s01_collect/sources/_http.py`, `jobscout/s01_collect/sources/neogov.py`
    - Create: `tests/fixtures/neogov_sample.xml`
    - Modify: `jobscout/app/runner.py` (`source_list`), `tests/conftest.py` (new autouse fixture)
    - Test: `tests/test_sources.py`
  Change:
    - `_http.py`:
      ```python
      """The one HTTP GET the public sources use: honest User-Agent, 60 s timeout."""
      import httpx

      USER_AGENT = "jobscout/1.0 (single-user personal job alerts)"


      def get(url, params=None, headers=None, timeout=60):
          h = {"User-Agent": USER_AGENT, **(headers or {})}
          resp = httpx.get(url, params=params, headers=h, timeout=timeout, follow_redirects=True)
          resp.raise_for_status()
          return resp
      ```
    - `tests/conftest.py`: add an autouse fixture `_no_network(monkeypatch)` that sets `jobscout.s01_collect.sources._http.get` to a function raising `RuntimeError("network disabled in tests")`.
    - `neogov.py`:
      - `FEED = "https://www.governmentjobs.com/SearchEngine/JobsFeed"`, `NS = "{http://www.neogov.com/namespaces/JobListing}"`
      - `INTERVALS = {"hour": "hourly", "hourly": "hourly", "day": "daily", "week": "weekly", "month": "monthly", "year": "yearly", "annual": "yearly", "annually": "yearly"}`
      - `html_text(s)`: replace `<br>`, `</p>`, `</li>`, `</div>` and `</tr>` (case-insensitive, with or without attributes) with `\n`; drop other tags with `re.sub(r"<[^>]+>", " ", …)`; `html.unescape`; collapse runs of spaces; strip each line; drop blank lines. Plan 13 steps 5 and 6 import it from here.
      - `parse_feed(xml_bytes, settings) -> list[dict]`:
        - Parse with the BOM handling from Context.
        - `channel/title` gives `company` and `state`, split with `re.match(r"^(.*?),\s*([A-Z]{2})$", title)`. With no match, company = the whole title and state = None.
        - Empty channel title: raise `ValueError("unknown agency (empty feed)")`.
        - For each `channel/item`: skip it when `not filters.title_close(title, settings)[0]`, and when `settings.sources.neogov.skip_promotional` is on and `jobType` contains `promotional` (case-insensitive).
        - Map the item to the 16 keys:
          - `source="neogov"`, `source_id=jobId`, `url=link`, `apply_url=None`
          - `city` = the last comma-separated part of `location` (or None); `location_text = ", ".join(p for p in (city, state) if p)`
          - `salary_min`/`salary_max` as floats when present. `salary_interval = INTERVALS.get(interval.lower())`; when that is None, set min, max and interval to None. `salary_source = "direct_data"` when there's a salary, else None.
          - `description = html_text(description)`
          - `remote_type = normalize.remote_type(title, location_text, description, False)`
          - `posted_at = email.utils.parsedate_to_datetime(pubDate).date().isoformat()`, or None if parsing fails
      - `collect(settings) -> list[dict]`:
        - When `min_hours > 0`, open `db.connect()` (from `jobscout._shared`) and read the JSON dict in `kv` key `neogov_fetched` (`{slug: ISO UTC time}`). Skip slugs fetched less than `min_hours` ago.
        - For each remaining slug, call `_http.get(FEED, params={"agency": slug})`, then `parse_feed(resp.content, settings)`. Record the time only after a successful parse. On an exception, `log.exception("neogov feed failed: agency=%r", slug)` and continue.
        - Write the kv key back with `INSERT OR REPLACE` and close.
        - When `min_hours == 0`, touch no database.
    - `runner.source_list`: append `("neogov", neogov.collect)` when `settings.sources.neogov.enabled`.
    - `cli._smoke_settings`: set `settings.sources.neogov.agencies = settings.sources.neogov.agencies[:1]` and `settings.sources.neogov.min_hours = 0`, so smoke writes nothing.
    - `tests/fixtures/neogov_sample.xml`: an RSS 2.0 file with the namespace above, channel title `Los Angeles County Office of Education, CA`, and three items:
      1. `Systems Engineer II`: jobId `5589503`, `10151`–`12576` `Month`, jobType `Promotional only`, location `9300 Imperial Highway, Annex, Downey`, description `&lt;p&gt;Administers Linux servers.&lt;br&gt;Requires Ansible.&lt;/p&gt;`, pubDate `Tue, 22 Dec 2026 23:10:17 GMT`
      2. `Linux Engineer`: jobId `5540721`, `66.91`–`84.44` `Hour`, jobType `Full-time`, location `Downey`
      3. `Pastry Chef`: jobId `1`
      Each item has `link` `https://www.schooljobs.com/careers/lacoe/jobs/<jobId>-0`.
    - Tests:
      - `test_neogov_parse_feed`:
        - 2 jobs.
        - The first has company `Los Angeles County Office of Education`, `(city, state) == ("Downey", "CA")`, salary `(10151.0, 12576.0, "monthly")`, `posted_at == "2026-12-22"`, and a description containing `Administers Linux servers.` with no `<`.
        - The second has interval `hourly`.
      - `test_neogov_skip_promotional`: with the flag on, only `Linux Engineer` is left.
      - `test_neogov_empty_feed_raises`: `<rss><channel></channel></rss>` raises `ValueError`.
      - `test_neogov_collect_once_per_min_hours`:
        - Use `agencies=["a", "b"]` and monkeypatch `neogov._http.get` to return an object whose `.content` is the fixture bytes. Count calls.
        - The first `collect` makes 2 calls; a second `collect` right after makes 0.
        - With `min_hours=0` it makes 2 calls and the `kv` table has no `neogov_fetched` row from that call.
  Done when: the pytest container command passes, including the four new tests and the unchanged smoke tests (their NEOGOV call now hits the autouse fixture, logs an error and prints `neogov: 0 jobs, 1 errors`).
  Risk: `lacounty` is about 11.5 MB per fetch. The 20-hour gate keeps this to once a day.
  Escalate if: the unchanged smoke test assertions in `tests/test_cli.py` fail because of the new source line.

- [x] 5. Add the EdJoin source
  Files:
    - Create: `jobscout/s01_collect/sources/edjoin.py`
    - Create: `tests/fixtures/edjoin_search.json`, `tests/fixtures/edjoin_posting.html`
    - Modify: `jobscout/app/runner.py` (`source_list`)
    - Test: `tests/test_sources.py`
  Change:
    - `edjoin.py`:
      - `SEARCH = "https://www.edjoin.org/Home/LoadJobs"`, `POSTING = "https://www.edjoin.org/Home/JobPosting/{id}"`
      - `PARAMS`: every query parameter in the Context URL except `keywords` and `rows`.
      - Pay map: `{"hourly": "hourly", "daily": "daily", "monthly": "monthly", "annually": "yearly", "yearly": "yearly", "annual": "yearly"}`
      - `_money("$7,999")` returns `7999.0`, and `None` when blank.
      - `_date("/Date(1796947200000)/")` returns the UTC date ISO string.
      - `map_item(d)`:
        - `source="edjoin"`, `source_id=str(postingID)`, `url=POSTING.format(id=postingID)`, `apply_url=None`
        - `title=positionTitle.strip()`, `company=districtName`, `city=city`, `state="CA"`, `location_text=f"{city}, CA"`
        - Salary:
          - When `SalaryInfoSelect == "Pay Range"`: `PayRangeFrom`/`PayRangeTo` with `PayRangeDropdown`.
          - Else when `SingleRate` is set: it is both min and max, with `SingleRateDropdown`.
          - If either gives an interval not in the map, or no amount: fall back to `normalize.parse_salary_text(salaryInfo)` with `salary_source="description"`.
          - Else `salary_source="direct_data"`.
        - `description=""` (filled by `collect`)
        - `remote_type = normalize.remote_type(title, location_text, "", False)`
        - `posted_at=_date(postingDate)`
      - `posting_description(html)`: find the first `<script type="application/ld+json">…</script>` and `json.loads(..., strict=False)`. Return `neogov.html_text(data.get("description") or "")`, or `""` when it's missing.
      - `collect(settings)`:
        - For each title key and variant (same loop as `usajobs.collect`), call `_http.get(SEARCH, params={**PARAMS, "rows": settings.sources.edjoin.rows, "keywords": title})`.
        - Keep items whose `countyName` is in `settings.sources.edjoin.counties` and whose title passes `filters.title_close`. Dedupe on `postingID`.
        - For each kept job, call `_http.get(url)` and set `description = posting_description(resp.text)`. On failure, log and keep the job with an empty description.
        - Log and continue on any per-request error.
    - `runner.source_list`: append `("edjoin", edjoin.collect)` when `settings.sources.edjoin.enabled`.
    - Fixtures:
      - `edjoin_search.json`: `totalPages` 1, `totalRecords` 2, and `data` with two items:
        1. `postingID` 2302566, `positionTitle` `"Web Infrastructure Systems Administrator "`, `districtName` `Santa Ana Unified School District`, `city` `Santa Ana`, `countyName` `Orange`, `stateName` `California`, `postingDate` `/Date(1796947200000)/`, `salaryInfo` `Salary Grade 48    $7,999 - $10,617`, `SalaryInfoSelect` `Pay Range`, `PayRangeFrom` `$7,999`, `PayRangeTo` `$10,617`, `PayRangeDropdown` `Monthly`, `SingleRate` `""`, `SingleRateDropdown` `""`
        2. The same keys, with `postingID` 1, `positionTitle` `Systems Administrator`, `countyName` `Fresno`, `city` `Fresno`
      - `edjoin_posting.html`: a minimal HTML page with one `ld+json` `JobPosting` whose `description` is `<p>Maintains Linux and Windows servers.</p>`.
    - Tests:
      - `test_edjoin_map_item`: item 1 maps to title `Web Infrastructure Systems Administrator`, `(city, state) == ("Santa Ana", "CA")`, salary `(7999.0, 10617.0, "monthly")`, `posted_at` from the epoch, and url `https://www.edjoin.org/Home/JobPosting/2302566`.
      - `test_edjoin_collect_filters_county_and_fetches_description`:
        - With `Settings(titles={"Systems Administrator": []})`, fake `edjoin._http.get` by URL: `SEARCH` returns the JSON fixture, and a posting URL returns the HTML fixture.
        - Expect one job (the Fresno one dropped), with description `Maintains Linux and Windows servers.`
  Done when: the pytest container command passes, including both new tests.
  Risk: `LoadJobs` is EdJoin's own page endpoint, not a published API, so it could change. Errors are logged and the run continues.
  Escalate if: the real smoke in step 8 shows `edjoin: 0 jobs` with an HTTP 500. That's what the request without `sortVal`/`searchID` returned.

- [x] 6. Add the HigherEdJobs source
  Files:
    - Create: `jobscout/s01_collect/sources/higheredjobs.py`
    - Create: `tests/fixtures/higheredjobs_sample.xml`
    - Modify: `jobscout/app/runner.py` (`source_list`)
    - Test: `tests/test_sources.py`
  Change:
    - `higheredjobs.py`:
      - `FEED = "https://www.higheredjobs.com/rss/categoryFeed.cfm"`, `ACCEPT = {"Accept": "application/rss+xml,application/xml"}`
      - `parse_feed(xml_bytes, settings)`:
        - If the body contains `b"Incapsula"` and not `b"<rss"`, raise `ValueError("blocked by Incapsula")`.
        - For each `channel/item`, keep it if `filters.title_close` passes.
        - Split `description` with `re.match(r"^(.*)\s\(([^()]*)\)\s*$", desc)` into `company` and `location_text`, then `city, state = normalize.parse_location(location_text)`.
        - Map: `source="higheredjobs"`, `source_id` = the `JobCode` query value from the link (`re.search(r"JobCode=(\d+)", link)`), `url=link`, `apply_url=None`, all salary fields None, `description=""`.
        - `remote_type = normalize.remote_type(title, location_text, "", False)`
        - `posted_at` from `pubDate` as in NEOGOV
        - `_review_reason="no description (HigherEdJobs feed)"`
      - `collect(settings)`: for each id in `settings.sources.higheredjobs.categories`, call `_http.get(FEED, params={"catID": id}, headers=ACCEPT)`, then `parse_feed`. Dedupe on url. Log and continue on errors.
    - `runner.source_list`: append `("higheredjobs", higheredjobs.collect)` when `settings.sources.higheredjobs.enabled`.
    - Fixture `higheredjobs_sample.xml`: RSS 2.0 with two items:
      1. `Senior Linux Systems Administrator`, description `University of California, Los Angeles (Los Angeles, CA)`, link `https://www.higheredjobs.com/details.cfm?JobCode=179650804`, pubDate `Sat, 26 Dec 2026 09:40:08 EST`
      2. `Physical Therapy Professor`, any values
    - Tests:
      - `test_higheredjobs_parse_feed`: one job, company `University of California, Los Angeles`, `(city, state) == ("Los Angeles", "CA")`, `source_id == "179650804"`, `posted_at == "2026-12-26"`, `_review_reason` set.
      - `test_higheredjobs_blocked_page_raises`: `b"<html><script src='/_Incapsula_Resource'></script></html>"` raises `ValueError`.
      - In `tests/test_filters.py`, `test_higheredjobs_job_goes_to_review`: `runner.run` on a mapped job (built from `parse_feed` on the fixture) inserts it with `grp == "review"`.
  Done when: the pytest container command passes, including the three new tests.
  Risk: Incapsula may also block the RSS from ubuntu02's IP even with the `Accept` header. The smoke in step 8 would show `blocked by Incapsula`. The user can then set `sources.higheredjobs.enabled: false`.
  Escalate if: `normalize.parse_location` does not return `("Los Angeles", "CA")` for `Los Angeles, CA`.

- [x] 7. Update the stage contracts and the README
  Files:
    - Modify: `jobscout/s01_collect/CONTEXT.md` (Inputs list, Outputs, `## Adding a source`)
    - Modify: `jobscout/_shared/CONTEXT.md` (settings section)
    - Modify: `README.md` (new `## Sources` section before `## Tuning`)
  Change:
    - `s01_collect/CONTEXT.md`:
      - List the three new modules and `sources/_http.py` under Inputs.
      - In `## Adding a source`, add these rules:
        - fetch through `_http.get`
        - pre-filter with `filters.title_close`
        - register in `source_list()` in `../app/runner.py` only (the CLI reuses it)
        - add the collector name to `SOURCE_NAMES` in `../_shared/settings.py`
        - set `_review_reason` when there's no description
    - `_shared/CONTEXT.md`: one line each for `sources.overrides` (`Settings.for_source`) and the `neogov`, `edjoin` and `higheredjobs` blocks.
    - `README.md` `## Sources`:
      - One line per source: what it is, its settings block, and its limits (NEOGOV fetches each employer at most once per `min_hours`; HigherEdJobs jobs land in Review without scoring because the feed has no description).
      - How to override titles or places for one site, with the YAML example from step 2.
      - How to add a NEOGOV employer: the slug is the part after `/careers/` in the employer's job-board URL.
    - Keep each `CONTEXT.md` at most 60 lines.
  Done when: `python3 -I _tools/links.py .` exits 0, the pytest container command passes, and `wc -l jobscout/*/CONTEXT.md` shows no file over 60 lines.
  Risk: none.
  Escalate if: none.

- [x] 8. Close the plan and open a draft PR
  Files:
    - Modify: `docs/plans/13-jobscout-public-sources.md` (frontmatter and checkboxes)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Set the frontmatter to `status: done`, tick every step, and run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR into `main` titled "NEOGOV, EdJoin and HigherEdJobs sources; per-site searches". Never merge it.
    - In the PR body, list these user steps:
      1. After the merge and redeploy, open `/settings`. Saved settings live in the database, so new defaults for existing keys don't apply.
         - Add to `places`: `{name: "Orange County, CA", radius_miles: 25}` and `{name: "Minneapolis, MN", radius_miles: 30}`.
         - Add `MN` to `remote_states_ok`.
         - The new `sources.neogov`, `sources.edjoin` and `sources.higheredjobs` blocks get their defaults automatically. Paste them only to change them.
      2. Run `docker exec jobscout python -m jobscout.app.cli smoke`. Expect lines for `neogov`, `edjoin` and `higheredjobs`. `higheredjobs: 0 jobs, 1 errors` with `blocked by Incapsula` means the feed is blocked from ubuntu02; then set `sources.higheredjobs.enabled: false`.
      3. Expect the first full run to take longer. JobSpy and USAJOBS searches double with three places. Check the run's duration against `schedule.run_timeout_min` (45).
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing and `image` skipped.
  Risk: none.
  Escalate if: CI `pytest` fails while the local container run passed.

## Out of scope
- CalCareers, Greenhouse/Lever/Ashby, We Work Remotely, RemoteOK, HN Who's Hiring and any JobSpy site change.
- Fetching HigherEdJobs detail pages, or any browser automation for these sources.
- Per-site pay floor, seniority or company filters (the user chose titles and places only).
- A County of Orange NEOGOV slug (none found). Don't guess one.
- Changing scoring, `decide`, tailoring or Telegram.
