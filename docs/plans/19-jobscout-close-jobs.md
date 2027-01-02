---
status: in-progress
---
# 19. jobscout: hide jobs that are no longer available
Goal: jobs whose posting has closed are marked closed and hidden from the jobs page, found by a capped link check on sources that answer scripts plus a 30-day "not listed" age limit, without ever hiding jobs the user applied to, tailored or marked as a match.
Project: /home/openchamber/workspaces/jobscout
Branch: `agent/jobscout-close-jobs`
Base: origin/main (at or after `b1db6ca`, the plan 18 merge)
Previous: [18. jobscout: LinkedIn main reads the new job lists and its own search](18-jobscout-linkedin-search-results.md) · Next: none · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts as `/home/openchamber/.opencode/plan/plan-jobscout-close-jobs.md`. Step 1 copies it to `docs/plans/19-jobscout-close-jobs.md`. After that, edit and tick only the repo copy.
- Research brief (closed signals per site, verified only against made-up ids): `/home/openchamber/.opencode/plan/research-job-closed-detection.md`. Step 2 checks it against live postings.

**Decisions from the chat, with reasons:**
1. **Mark closed and hide, never delete.** A deleted row would come back as a new job on the next run (dedupe uses `dedup_key`, not the URL), and `tailorings.job_id` references `jobs(id)` with `foreign_keys=ON` and no cascade, so deletes would fail. Rejected: deleting rows.
2. **Two signals:**
   - **Age limit, counted from last seen:** a job not listed by any source for `closing.max_age_days` (default **30**) is closed with reason `not listed for 30 days`. Counting from last seen instead of first seen keeps long-running postings that are still listed. Rejected: first seen (hides open government postings), "not seen lately" alone (most sources return partial lists).
   - **Link check** only for sources that answer plain scripted requests with a clear signal: `greenhouse`, `lever`, `smartrecruiters`, `ashby` (these are `jobs.source` values; their collector is `ats_boards`), `edjoin`, `neogov`, `remoteok`. Every other source is age limit only: LinkedIn (captcha and block risk on the user's accounts, the user's choice), the jobspy sites such as Indeed (401 to scripts), HigherEdJobs (Incapsula), Himalayas (403), We Work Remotely (a missing job redirects to the home page, a weak signal), Adzuna (its `land/ad` links were never probed) and USAJOBS (closed pages stay up with 200; its collection returns the full current list, so the age limit works well there).
3. **Only a clear signal means closed:** 404 or 410, a SmartRecruiters `active: false`, a job missing from a successfully fetched Ashby board, or the site's "not found or expired" text. 401, 403, 429, 5xx, timeouts and network errors mean **unknown** and change nothing. A job closes only after **two** closed results in a row, at least `RECHECK_HOURS` (20) apart, so a one-off glitch hides nothing. An open result resets the count.
4. **Protected jobs are never closed:** status `applied`, `interview` or `tailored`; url or apply_url in the `applied` table; any `tailorings` row; `verdict = 'match'`; or `keep_open = 1` (set by Reopen). Shortlisted jobs are **not** protected (the user's choice). "Marked as a match" means the user's verdict, not the scored `match` group, because hiding closed scored matches is the point.
5. **Runs each full run and by hand.** It is a step after scoring in the full run, a runner mode `--close`, a button in the Sources panel, and a CLI command `close` (with `--dry-run`, which writes nothing). It is code only: no agent and no model call. At most `closing.checks_per_run` (default **100**) link checks per run, 1 s apart.
6. **Don't age-close a source's jobs while the source itself is down.** The age rule applies only to jobs whose collector listed at least one job within the age window. Reason: LinkedIn main is often blocked for days. Without this rule every LinkedIn job would close during an outage.
7. **Migration sets `last_seen` to the migration time, not `first_seen`.** Backfilling `first_seen` would close every job older than 30 days on the first run, open or not. This gives existing jobs 30 days to be listed again.
8. **Listed again reopens an age-closed job.** When `run()` sees a `dedup_key` again, it sets `last_seen` and clears `closed_at` if the reason starts with `not listed`. A link-closed job stays closed.
9. **Reopen button** on a closed job's page: clears the closed fields and sets `keep_open = 1`, so it is never closed again.
10. **Closed jobs are not scored.** The unscored and rescore paths skip them. `score_selected` still scores them, because the user picked them.
11. Telegram stays unchanged. Closed counts show only on the web "Last run" line.

**How the code works today (verified 2027-01-02):**
- `jobscout/_shared/schema.sql` 1–33: the `jobs` table has `first_seen`, `status`, `grp`, `verdict`, `top_applicant`, and no last-seen or closed column. `_migrate` is in `jobscout/_shared/db.py` 8–23; copy its `trace_json` loop pattern. `tests/test_db.py:51` has `NEW_COLUMNS`.
- `jobscout/app/runner.py`:
  - `run()` 143–178: a `dedup_key` already in `seen` is skipped at 153–154, and nothing is updated. **`run()` copies `errors` (`list(errors or [])`)**, so after `run()` append errors to `summary["errors"]`, not to the local `errors`.
  - `score_unscored` 241, `_count_unscored` 237, `score_all_unscored` 252, `rescore` 269 (its SQL is at 276–277).
  - `_parse_args` 307–312: a mutually exclusive group with `--source` and `--score`.
  - `main` 315–414: the full-mode branch is 376–404, where scoring sits in the inner `try` at 392–397.
- `jobscout/s01_collect/sources/_http.py`: `get(url, params=None, headers=None, timeout=60)`. It uses httpx with `follow_redirects=True` and `raise_for_status()`. A 4xx or 5xx raises `httpx.HTTPStatusError`; read `e.response.status_code`.
- `jobscout/s01_collect/sources/ats_boards.py`:
  - URL constants 11–14: `GREENHOUSE`, `ASHBY`, `LEVER`, `SMARTRECRUITERS`.
  - `jobs.source` is the provider name, and `source_id` is the provider's job id (`_job` 28).
  - `map_ashby` skips `isListed: false` (88).
  - Boards are set in `settings.sources.ats_boards.<provider>` as `slug: Company name` (`settings.py` 143–148). The company stored on the job is that name.
- Job URLs: edjoin `https://www.edjoin.org/Home/JobPosting/{id}` (`edjoin.py:13`), neogov is the RSS `link`, remoteok is the API `url`.
- Settings:
  - `Model` forbids extra keys (`settings.py:28`).
  - `Linkedin` model 204–207; `Settings` fields 210–246, where `linkedin` is followed by `banned_terms`.
  - Defaults are in `jobscout/_shared/defaults/settings.yaml`, with the `linkedin:` block at 113–117 just before `banned_terms:`.
  - `tests/test_settings.py:17` `test_defaults_validate` asserts that the defaults file equals `Settings()`, so a key needs both.
- Web, `jobscout/app/web/app.py`:
  - `GROUPS` 100, `STATUSES` 101–102.
  - `_view` 165–190, `index` 221–271 (counts query 239–244, rows query 247–249), `job_status` 301–309, `_detail` 392.
  - `_start_run(args)` 672–687; run routes 690–716.
- Templates in `jobscout/app/web/templates/`:
  - `jobs.html`: the Sources panel (Score and Rescore buttons in the second `<p>`), the "Last run" line with `mode` branches, the group tabs loop.
  - `job_detail.html`: `Group:` line 10, the Tailor link.
- `jobscout/app/cli.py`:
  - `_run_runner(argv)` 390.
  - Subcommands are registered in `main()`. Copy the `collect` and `score` parsers, which call `_run_runner`.
- Tests:
  - `tests/conftest.py` points `JOBSCOUT_DB` at a temp file and replaces `_http.get` with a function that raises. A test opts in to HTTP by monkeypatching `jobscout.s01_collect.sources._http.get`.
  - `tests/test_runner.py` and `tests/test_jobs_page.py` both have `setup_env(monkeypatch, tmp_path)` and `add_job(conn, **kw)`.

**Probe results (2027-01-02):** live GETs from the test container with the jobscout User-Agent, `follow_redirects=True` and a 20 s timeout. "Marker" means the site's not-found text. No 401, 403, 429 or captcha page came back from any site, so the container IP was not blocked. All 7 sources pass.

| Source (board or agency probed) | Open posting | Made-up id | Block page | Verdict |
|---|---|---|---|---|
| greenhouse (`gitlab`, 240 jobs) | 200 on job 8985068002 | `/jobs/1`: 404, body `{"status":404,"error":"Job not found"}` | none | keep |
| lever (`palantir`, 315 jobs) | 200 on the first id | all-zero uuid: 404, body `{"ok":false,"error":"Document not found"}` | none | keep |
| smartrecruiters (`SmartRecruiters`; Visa returned 0 postings) | 200, `active: true` | `/postings/1`: 404, `RESOURCE_NOT_FOUND` | none | keep |
| ashby (`ramp`) | 200, `jobs` list of 175 with `id` and `isListed` (all true); an unknown board gives 404 | not applicable (no single-job API) | none | keep |
| edjoin (`teacher` search, id 2306802) | 200, no marker | `/Home/JobPosting/1`: 404, final URL unchanged | none | keep |
| neogov (`lacounty`, job 5591550-0) | 200 (after a 302), marker absent | `/jobs/1-0`: 302 then **200** on `.../jobs/1-0/automotive-mechanic-i`, marker present | none | keep (marker only) |
| remoteok (`remoteok.com/api`, job 1139624) | 200, marker absent | `...-vetsez-1`: 301 then **200** on `/remote-jobs/1-remote-teamworkchat-developer-teamwork-com`, marker present | none | keep (marker only) |

**Exact markers for step 4** (a page text node, matched case-sensitively, without a trailing period for NEOGOV):
- `NEOGOV_MARKER = "Job posting is not found or expired"`
- `REMOTEOK_MARKER = "Looks like this career opportunity is no longer available."`

**Findings that change step 4:**
- NEOGOV and RemoteOK answer a missing id with status 200 after a redirect, never 404. Only the marker text detects them, so the marker check on a 200 is required, not a fallback.
- The open pages of both sites do not contain the marker, so the text does not come from a shared page template.
- Both redirects land on a different slug, so `check` must read the text of the final page and must not compare URLs.

**Conventions:**
- `PYTEST <files>` in this plan means:
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q <files>"`
  With no files it runs the whole suite.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/19-jobscout-close-jobs.md`. Index: `sh scripts/plan-index.sh`, check with `--check`. Link check: `python3 -I _tools/links.py .`
- Commit once per step. Use the repo-workflow skill for pushes and draft PRs. Never merge.
- Test budget: one test per new branch of behavior. Use `pytest.mark.parametrize` for the per-site signals and the protections.

## Steps

- [x] 1. Create the branch and copy the plan
  Files:
    - Create: `docs/plans/19-jobscout-close-jobs.md` (copy of this file, front matter `status: in-progress`)
    - Modify: `docs/plans/18-jobscout-linkedin-search-results.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change: `git fetch origin && git switch -c agent/jobscout-close-jobs origin/main`. Copy the file. In plan 18, replace `Next: none` with `Next: [19. jobscout: hide jobs that are no longer available](19-jobscout-close-jobs.md)`. Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` and `sh scripts/plan-index.sh --lint docs/plans/19-jobscout-close-jobs.md` both exit 0.
  Risk: none.
  Escalate if: `origin/main` is not at or after `b1db6ca`, or `docs/plans/19-*.md` already exists.

- [x] 2. Probe the closed signals against live sites
  Files:
    - Modify: `docs/plans/19-jobscout-close-jobs.md` (add a "Probe results (date)" table under Context)
  Change: write a throwaway script at `/tmp/opencode/probe_closed.py` (never commit it). It uses `httpx` with the User-Agent from `_http.USER_AGENT`, `follow_redirects=True` and a 20 s timeout. Run it in the test container:
  `docker run --rm -v "$PWD":/app -v /tmp/opencode:/probe -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python /probe/probe_closed.py"`.
  For each of the 7 link-check sources, record three things: an **open** posting (status code plus whether the marker text is absent), a **made-up id** (status code, final URL, marker text present), and whether a 401/403/captcha block page came back.
  - Greenhouse: list `https://boards-api.greenhouse.io/v1/boards/gitlab/jobs`, then GET `.../jobs/{first id}` and `.../jobs/1`.
  - Lever: list `https://api.lever.co/v0/postings/palantir?mode=json`, then GET `https://api.lever.co/v0/postings/palantir/{id}` and `.../00000000-0000-0000-0000-000000000000`.
  - SmartRecruiters: list `https://api.smartrecruiters.com/v1/companies/Visa/postings?limit=1`, then GET `.../postings/{id}` (record the `active` field) and `.../postings/1`.
  - Ashby: GET `https://api.ashbyhq.com/posting-api/job-board/ramp` and confirm it has a `jobs` list with `id` and `isListed`.
  - EdJoin: take one id from `edjoin.SEARCH` with `edjoin.PARAMS`, GET `edjoin.POSTING` for it and for id `1`.
  - NEOGOV: take one `link` from `neogov.FEED` for an agency in `defaults/settings.yaml`. GET it, then the same URL with the numeric job id replaced by `1`. Record the exact not-found sentence.
  - RemoteOK: take one `url` from `https://remoteok.com/api`. GET it, then the same URL with the trailing id replaced by `1`. Record the exact not-found sentence.
  If a board named above returns no jobs or 404, pick another public board on that provider and record which one.
  **Decision rule:** a source stays on the link-check list only if its open posting gives 200 with no marker, and its made-up id gives 404/410 or the marker, or for Ashby a valid `jobs` list. Otherwise move it to age-only: remove it from `CHECKERS` in step 4 and list it under Context decision 2 with the probe result as the reason. Record the exact marker sentences found for NEOGOV and RemoteOK; step 4 uses them verbatim.
  Done when: the table in the repo plan copy has one row per source with the three observations and a keep/drop verdict, and `sh scripts/plan-index.sh --lint docs/plans/19-jobscout-close-jobs.md` exits 0.
  Risk: a site blocks the container's IP, so the result differs from ubuntu02. That is acceptable, because unknown results never close anything.
  Escalate if: fewer than 3 of the 7 sources pass (the link check would then not be worth building; ask whether to ship age-only).

- [x] 3. Add the columns and the `closing` settings block
  Files:
    - Modify: `jobscout/_shared/schema.sql` (jobs table)
    - Modify: `jobscout/_shared/db.py` (`_migrate`)
    - Modify: `jobscout/_shared/settings.py` (new `Closing` model after `Linkedin`; field on `Settings` after `linkedin`)
    - Modify: `jobscout/_shared/defaults/settings.yaml` (new block after `linkedin:`)
    - Test: `tests/test_db.py`
  Change:
    - Add these jobs columns: `last_seen TEXT`, `closed_at TEXT`, `closed_reason TEXT`, `checked_at TEXT`, `close_strikes INTEGER DEFAULT 0`, `keep_open INTEGER DEFAULT 0`.
    - In `_migrate`, add each missing column. When `last_seen` is added, run `UPDATE jobs SET last_seen=? WHERE last_seen IS NULL` with the current UTC time as `isoformat(timespec="seconds")` (decision 7).
    - Add the settings model: `class Closing(Model): enabled: bool = True; max_age_days: int = 30; checks_per_run: int = 100`. Add the field `closing: Closing = Closing()` on `Settings`.
    - Add this YAML block:
      ```
      # hide closed jobs: link check on sources that allow it, and an age limit counted from when a source last listed the job
      closing:
        enabled: true
        max_age_days: 30
        checks_per_run: 100
      ```
    - Add the six names to `NEW_COLUMNS`. Add one test: an old database without `last_seen` gets `last_seen` set to a non-null value equal for all rows, not equal to `first_seen`.
  Done when: `PYTEST tests/test_db.py tests/test_settings.py` passes.
  Risk: none.
  Escalate if: `test_defaults_validate` fails for a reason other than the new block.

- [ ] 4. Add `jobscout/s01_collect/closed.py`: checks and the sweep
  Files:
    - Create: `jobscout/s01_collect/closed.py`
    - Create: `tests/test_closed.py`
  Change: the module imports `httpx`, `time`, `datetime` and `from jobscout.s01_collect.sources import _http, ats_boards`. It defines:
    - **Constants:** `RECHECK_HOURS = 20`, `REQUEST_DELAY = 1.0`, `CHECK_TIMEOUT = 20`, `AGE_PREFIX = "not listed"`, and the two markers `NEOGOV_MARKER` and `REMOTEOK_MARKER` (the exact sentences from step 2).
    - **URL templates:** `GH_JOB = ats_boards.GREENHOUSE + "/{id}"`, `LEVER_JOB = ats_boards.LEVER + "/{id}"` and `SR_JOB = ats_boards.SMARTRECRUITERS + "/{id}"`.
    - **`PROTECTED`:** a SQL boolean fragment over `jobs`:
      `(jobs.status IN ('applied','interview','tailored') OR jobs.verdict='match' OR jobs.keep_open=1 OR EXISTS (SELECT 1 FROM tailorings t WHERE t.job_id=jobs.id) OR EXISTS (SELECT 1 FROM applied a WHERE a.url IN (jobs.url, jobs.apply_url)))`.
    - **`_fetch(url)`** returns `(status_code or None, text, final_url)`:
      - it calls `_http.get(url, timeout=CHECK_TIMEOUT)`;
      - it catches `httpx.HTTPStatusError`, returning the status code and empty text;
      - it catches any other `Exception`, returning `None`.
    - **`_slug(platform, company, settings)`:** reverse lookup of `getattr(settings.sources.ats_boards, platform)` by company name, case- and space-insensitive. Returns `None` if missing.
    - **`check(job, settings, boards)`** returns `("closed"|"open"|"unknown", detail)`. `boards` is a dict cache of Ashby listed-id sets per slug, or `None` when that board's fetch failed. The rules, keyed by `job["source"]`, are in the `CHECKERS` dict:
      - greenhouse, lever, smartrecruiters: the job URL template with the slug and `source_id`. 404 or 410 means closed (`"<source> 404"`). For smartrecruiters, a 200 whose JSON has `active` false means closed (`"smartrecruiters inactive"`). Any other 200 means open.
      - ashby: fetch `ats_boards.ASHBY` once per slug into `boards`, as the ids of jobs with `isListed` true. An id that is missing from a valid list means closed (`"not on ashby board"`); present means open.
      - edjoin: GET `job["url"]`. 404 or 410 means closed, 200 means open.
      - neogov and remoteok: GET `job["url"]`. 404 or 410 means closed. A 200 whose text contains the marker means closed (`"<source> says expired"`). Any other 200 means open.
      - A missing slug, or any other status or None, means unknown (`"<source> <code or error>"`).
    - **`sweep(conn, settings, now=None, sleep=time.sleep, dry_run=False)`** returns `{"checked": n, "closed": n, "unknown": n, "details": [[job_id, reason], ...]}`:
      1. If `settings.closing.enabled` is false, return zeros plus `"skipped": "closing.enabled is false"`.
      2. **Age pass, no network:** select jobs that meet all of these:
         - `closed_at IS NULL`;
         - `NOT PROTECTED`;
         - `COALESCE(last_seen, first_seen) < cutoff`;
         - `collector IN (SELECT collector FROM jobs GROUP BY collector HAVING MAX(COALESCE(last_seen, first_seen)) >= cutoff)`.
         Here `cutoff = now - max_age_days`. Close each with reason `f"{AGE_PREFIX} for {max_age_days} days"`.
      3. **Link pass:** select open, unprotected jobs whose `source` is in `CHECKERS` and whose `checked_at` is null or older than `RECHECK_HOURS`. Order by `checked_at IS NOT NULL, checked_at, id`, limited to `checks_per_run`.
      4. For each job, call `check`, then `sleep(REQUEST_DELAY)` after each HTTP request, and write the result:
         - closed: `close_strikes += 1`, and close with reason `f"link: {detail}"` when strikes reach 2;
         - open: `close_strikes = 0`;
         - unknown: leave the strikes unchanged.
         Set `checked_at = now` in all three cases.
      5. "Close" sets `closed_at = now`, `closed_reason`, and appends to `details`.
      6. With `dry_run`, nothing is written. A job counts as would-close at its first closed result and is listed in `details`.
  Tests, each using a fake `_http.get` via monkeypatch and `sleep=lambda s: None`:
    - age close, and no close while the collector has listed nothing within the window;
    - each protection, parametrized over the five kinds;
    - two strikes are needed, and an open result resets them;
    - a 403 is unknown and changes nothing;
    - per-source signals, parametrized over the 7 sources;
    - a missing slug is unknown;
    - `dry_run` writes nothing;
    - the disabled setting.
  Done when: `PYTEST tests/test_closed.py` passes.
  Risk: the `PROTECTED` SQL uses `jobs.` qualifiers, so every query that includes it must select `FROM jobs` without an alias.
  Escalate if: a step 2 result makes a rule above impossible, for example a closed Greenhouse job still returns 200 from the API.

- [ ] 5. Wire it into the runner: last seen, reopen, skip closed in scoring, `--close` mode
  Files:
    - Modify: `jobscout/app/runner.py` (`run`, `_count_unscored`, `score_unscored`, `score_all_unscored`, `rescore`, `_parse_args`, `main`)
    - Test: `tests/test_runner.py`
  Change:
    - **`run()`:** new rows set `last_seen=now`. When `key in seen`, run `UPDATE jobs SET last_seen=? WHERE dedup_key=?`, then `UPDATE jobs SET closed_at=NULL, closed_reason=NULL, close_strikes=0 WHERE dedup_key=? AND closed_reason LIKE ?` with `closed.AGE_PREFIX + "%"`. Then `continue` as before.
    - **Scoring:** add `AND closed_at IS NULL` to the SQL of `_count_unscored`, `score_unscored`, `score_all_unscored` and `rescore`. Leave `score_selected` as it is.
    - **`_parse_args`:** add `group.add_argument("--close", action="store_true")`.
    - **`main`, full mode:** after the scoring `try/finally` and inside the outer `try`:
      ```
      try:
          summary["closing"] = closed.sweep(conn, settings)
      except Exception as e:
          log.exception("closing failed")
          summary["errors"].append(f"closing: {e}")
      ```
    - **`main`, new `elif args.close:` branch** before `elif args.score`: `summary = {"mode": "close", **closed.sweep(conn, settings), "errors": errors}`, wrapped in `try/except` that records the error like the other branches.
    - Import `closed` from `jobscout.s01_collect`.
  Tests:
    - a re-seen key updates `last_seen` and reopens an age-closed job but not a link-closed one;
    - `score_unscored` skips a closed unscored job;
    - `main(["--close"])` writes a `close` summary;
    - the full mode summary has a `closing` key. Reuse the existing fakes for `source_list`, `collect_linkedin` and `decide.run`.
  Done when: `PYTEST tests/test_runner.py tests/test_closed.py` passes.
  Risk: the full-mode `except` at the end replaces `summary`. Keep the new `try` inside the outer `try` so a closing failure never drops the collect counts.
  Escalate if: an existing runner test fails for a reason other than the new columns.

- [ ] 6. Add the CLI `close` command
  Files:
    - Modify: `jobscout/app/cli.py` (new function and a parser in `main()`)
    - Test: `tests/test_cli.py`
  Change:
    - Add `p = sub.add_parser("close", help="mark closed jobs now; --dry-run prints what would close and writes nothing")` with a `--dry-run` flag.
    - Without the flag, it returns `_run_runner(["--close"])`.
    - With the flag, it opens `db.connect()`, loads the settings, calls `closed.sweep(conn, settings, dry_run=True)`, and prints one line per detail as `<job_id> <reason>`, then `checked N, would close N, unknown N`.
    - Add one test for the dry run with a monkeypatched `closed.sweep`.
  Done when: `PYTEST tests/test_cli.py` passes.
  Risk: none.
  Escalate if: none.

- [ ] 7. Web: hide closed jobs, add a closed tab, a run button and Reopen
  Files:
    - Modify: `jobscout/app/web/app.py` (`_view`, `index`, new routes POST /run/close and POST /jobs/{job_id}/reopen)
    - Modify: `jobscout/app/web/templates/jobs.html`
    - Modify: `jobscout/app/web/templates/job_detail.html`
    - Test: `tests/test_jobs_page.py`
  Change:
    - **`index`:**
      - Add `closed_at IS NULL` to the counts query and the rows query. Keep the collector filter.
      - Compute `closed_count` with the same collector filter.
      - Accept `grp == "closed"` (do not add it to `GROUPS`). When it is set, list `closed_at IS NOT NULL` rows of any group.
      - Pass `closed_count` to the template.
    - **`_view`:** add `closed_at` and `closed_reason`.
    - **`jobs.html`:**
      - After the group tabs loop, add ` | closed (N)` as a link to `/?grp=closed` (bold when current).
      - Add a button `Check for closed jobs` with `hx-post="/run/close"` next to `Rescore all`.
      - In "Last run", add `{% elif mode == "close" %}` showing `checked X, closed Y, unknown Z`. In the full-mode branch, append `, closed N` when `summary.closing` exists.
    - **`job_detail.html`:** after the `Group:` line, when `j.closed_at` is set, show `Closed {{ j.closed_at }}: {{ j.closed_reason }}` and a form posting to `/jobs/{{ j.id }}/reopen` with the button `Reopen`.
    - **`/jobs/{job_id}/reopen`:** sets `closed_at=NULL, closed_reason=NULL, close_strikes=0, keep_open=1`, returns 404 for an unknown id, and otherwise redirects with 303 to `/jobs/{job_id}`.
    - **`/run/close`:** returns `_start_run(("--close",))`.
  Tests:
    - a closed job is missing from its group tab and its count, and listed under `grp=closed`;
    - Reopen sets `keep_open` and shows the job again;
    - `/run/close` calls `run_child` with `("--close",)` (use `record_runs`).
  Done when: `PYTEST tests/test_jobs_page.py tests/test_runner.py` passes.
  Risk: `job_detail`'s back link uses `j.grp`. It still goes to the job's group, where a closed job is hidden. That is acceptable.
  Escalate if: none.

- [ ] 8. Update the docs
  Files:
    - Modify: `CONTEXT.md` (pipeline table: add step 5 `closed.sweep(): mark closed jobs`, s01_collect; renumber the Telegram step to 6; "Steps 1-6")
    - Modify: `jobscout/s01_collect/CONTEXT.md` (Inputs "Also": `closed.py`; one line in Outputs on `last_seen` and closing)
    - Modify: `jobscout/_shared/CONTEXT.md` (the `closing:` block; the six new columns in the Jobs paragraph)
    - Modify: `jobscout/app/CONTEXT.md` (runner modes `--close`, route POST /run/close and /jobs/{id}/reopen, cli `close`; scoring skips closed jobs)
  Change: short factual lines in the existing style. No rationale text (the user wants agent docs short).
  Done when: `python3 -I _tools/links.py .` exits 0 and `PYTEST tests/test_docs_links.py` passes.
  Risk: none.
  Escalate if: none.

- [ ] 9. Close the plan and open a draft PR
  Files:
    - Modify: `docs/plans/19-jobscout-close-jobs.md` (front matter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change: run the whole suite with `PYTEST`. Set `status: done`, tick every step, run `sh scripts/plan-index.sh`, push, and open a draft PR titled `Hide jobs that are no longer available (plan 19)`. The body lists the user actions below. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## User actions after merge (put them in the PR body)
1. Deploy the new image on ubuntu02.
2. In the container, run `python -m jobscout.app.cli close --dry-run` and check that the listed jobs really are closed. Open a few of the links.
3. No job closes by age for the first 30 days after deploy (decision 7). Link closes need two checks at least 20 h apart.

## Out of scope
- Deleting job rows, or purging closed jobs after some time (decision 1).
- Link checks for LinkedIn, the jobspy sites, HigherEdJobs, Himalayas, We Work Remotely, Adzuna and USAJOBS (decision 2).
- Telegram messages about closed jobs (decision 11).
- A manual "Close" button, or protecting shortlisted jobs (decision 4).
- Reading closing dates from source data (USAJOBS `ApplicationCloseDate`, JSON-LD `validThrough`). That is a possible later plan.
- The `applied` table import and `filters.py`.
