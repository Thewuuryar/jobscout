---
status: done
---
# 18. jobscout: LinkedIn main reads the new job lists and its own search
Goal: `linkedin_main` finds jobs again. It opens `/jobs/`, follows the "Jobs based on your preferences" and "Jobs that match your profile" links, runs one search built from the settings, and stores LinkedIn's "Top applicant" mark on each new job, shown in the web UI.
Project: /home/openchamber/workspaces/jobscout
Branch: Part A `agent/jobscout-linkedin-capture`, Part B `agent/jobscout-linkedin-lists`
Base: origin/main (at or after `656d74a`, the plan 17 merge)
Previous: [17. jobscout: a testing flag that turns the web login off, with a banner on every page](17-jobscout-no-auth-flag.md) · Next: [19. jobscout: hide jobs that are no longer available](19-jobscout-close-jobs.md) · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts as `/home/openchamber/.opencode/plan/plan-linkedin-search-results.md`. Step A1 copies it to `docs/plans/18-jobscout-linkedin-search-results.md`. After that, edit and tick only the repo copy.
- **Two parts, two PRs, with a stop between them.** Part A adds a capture command and ships it. The user then deploys it, captures the real LinkedIn pages and puts them in `_captures/`. Part B builds the parsers from those captures. **Do not start Part B until `_captures/` has the four files listed under "User actions".** The new page markup is unknown until then, so nothing in Part B can be guessed.

**What broke (verified 2027-01-01 from the user's checks on ubuntu02):**
- Run error: `linkedin_main: no job cards on recommended (page saved to /linkedin/main-no-cards.html)`, collected 2.
- The saved page: URL `https://www.linkedin.com/jobs/collections/recommended/`, 1,320,935 bytes, title `(10) Top job picks for you | LinkedIn`. Counts: `data-occludable-job-id` 0, `job-card` 0, `data-job-id` 0, `/jobs/view/` 0, `currentJobId` 0, `Top applicant` 0, `jobs-search-results` 3, `scaffold-layout__list` 8. It is logged in, but no job is in the markup the code reads.
- The user no longer sees Recommended or Top applicant sections on LinkedIn. `https://www.linkedin.com/jobs/` now shows two sections, each with a "Show all" link to `/jobs/search-results/`:
  - "Jobs based on your preferences": `https://www.linkedin.com/jobs/search-results/?currentJobId=4501798960&keywords=Senior%20Systems%20Engineer%20or%20Senior%20Linux%20Systems%20Engineer%20or%20Infrastructure%20Automation%20Engineer%20or%20Senior%20Systems%20Administrator%20or%20DevOps%20Engineer%2C%2C%20hybrid%20or%20remote&origin=PREFERENCES_LANDING&originToLandingJobPostings=4501798960%2C4499542073%2C4505322423&geoId=90000051%2C103039849%2C103539511`
  - "Jobs that match your profile" (some cards marked "Top applicant"): `https://www.linkedin.com/jobs/search-results/?currentJobId=4492115748&showHowYouFit=HOW_YOU_FIT&keywords=Senior%20Infrastructure%20Engineer%2C%20hybrid%20or%20remote&origin=QUALIFICATION_LANDING&originToLandingJobPostings=4492115748%2C4448239588%2C4441546900%2C4506747226&geoId=103539511%2C103039849%2C90000051`
- LinkedIn's help page says AI-powered job search (describe the job in your own words) is open to all members and classic search is being retired. LinkedIn can't search by an uploaded resume. JobScout's own scoring does the resume match.

**How the code works today (verified):**
- `jobscout/s01_collect/sources/linkedin.py`: `COLLECTIONS` (lines 36–39, `recommended` and `top_applicant`), `CARD_SELECTOR = "li[data-occludable-job-id]"` (47), `READY_WAIT_MS` (48), `_save_page(page, account, kind)` (264, writes `<JOBSCOUT_LINKEDIN_DIR>/<account>-<kind>.html` with `<!-- url: ... -->` as line 1, plus a dated copy in `saved/`), `ensure_login` (289), `parse_cards` (405), `_load(page, url, conn, sleep, count=False, now=None, account="main", after=AFTER_LOAD_DELAY, ready=None)` (494, `count=True` charges the daily cap), `_job(card, description)` (536), `collect_main` (560–611). Job pages are fetched by id only (`/jobs/view/<id>/`, line 608) and are not counted against the cap.
- `cap()` (line 111) returns `settings.linkedin.main_pages_per_day` for main. `Linkedin` model: `jobscout/_shared/settings.py` 204–207. Defaults: `jobscout/_shared/defaults/settings.yaml` 113–116.
- `jobscout/app/runner.py`: `collect_linkedin` (126) copies `info["problems"]` into run errors. `run()` (143) builds each row from `JOB_COLUMNS` (19–23, 16 keys) plus `collector`, `dedup_key` and other fields, and reads underscore keys such as `job.get("_collector")` and `job.get("_review_reason")`. Lines 390–391 copy `info["top_applicant"]` into `summary_json`. No template reads that summary key.
- `jobscout/app/cli.py`: `_smoke_account` (74–109) loads `COLLECTIONS[0]` with `ready=CARD_SELECTOR`. `smoke_linkedin` prints `recommended cards: N` (line 132). `main()` (337) registers subcommands.
- No stage after s01 uses the collection names. `s02_score` and `s04_notify` never read them, and `s04_notify` calls only `linkedin.queue_lookup`.
- `jobs` has no spare column: `jobscout/_shared/schema.sql` 1–32. New columns go in both `schema.sql` and `_migrate` in `jobscout/_shared/db.py` (8–21). Copy the `trace_json` loop.
- Web: `_view(row)` in `jobscout/app/web/app.py` (165–190). The list row is `templates/_job_row.html` (title cell line 3). The detail page is `templates/job_detail.html` (`Source:` line 11). Banners use inline styles (`templates/base.html` 18–24). There is no CSS file to edit.
- The schedule is `0 7,17 * * *` (two runs a day).

**Decisions from the chat, with reasons:**
1. **Follow the links on `/jobs/`.** Each run opens `https://www.linkedin.com/jobs/`, finds the two "Show all" links by their `origin=PREFERENCES_LANDING` and `origin=QUALIFICATION_LANDING` query values, and opens each one as given. This way changes to the user's LinkedIn preferences carry over automatically. Rejected: fixed URLs in settings (they go stale when preferences change) and a settings fallback (more code, and the user chose links only). If a link is missing, the run saves the page and reports which list is missing.
2. **List names** are `preferences` and `profile_match`. The own search is named `own_search`.
3. **A capture command comes first** (Part A). It opens any LinkedIn URL with the saved `main` profile and saves the rendered HTML. The parsers are built from those captures because a page saved from the user's own browser can differ from what headless Playwright gets. It is also reusable the next time LinkedIn changes its layout.
4. **Keep the "Top applicant" mark with the job.** This needs a new column `jobs.top_applicant INTEGER` (1 or NULL). It is set **only when the job is first saved**. A later run that sees the mark on an already-saved job does not change it (the user chose this). It is shown **in the web UI only**: the job list and the job page. Telegram and scoring are unchanged. `profile_match` is read **first**, so a job in both lists is saved from the list that carries the mark. The existing `known` set skips the second copy, so no merge code is needed.
5. **Own search, one per run**, built from the settings (the user's choice over a list written by hand and over one search per title group). Each run also opens `/jobs/search-results/?keywords=<text>`. The text is built from `titles`, `places` and `remote_states_ok` (see step A2). No new settings key is added.
6. **One shared page limit.** `linkedin.main_pages_per_day` default goes from 5 to **10**. Counted pages per run: `/jobs/`, preferences, profile_match and own_search, so 4 per run and 8 a day. That leaves 2 for smoke or capture. Job view pages stay uncounted. Rejected: a separate `search_pages_per_day` key.
7. **First page only.** Read what renders after load. Don't scroll or paginate.
8. **No Premium handling.** The `"premium" in page.url` check, `info["top_applicant"]` and `summary["top_applicant"]` (`runner.py` 390–391) are removed. A Premium redirect shows no cards, so it is already reported as `no job cards on <name>`, and the saved page's first line shows the Premium URL. The `premium.html` fixture is deleted with its test.
9. **At most 30 new job pages per run.** Add the constant `MAX_NEW_JOBS = 30` in `linkedin.py`. It is not a setting. When a run has fetched 30 job pages, it stops: no more job pages and no more lists. Reason: job pages don't count toward the daily cap, and 3 lists could mean about 75 job pages on the first run, which raises the captcha risk.
- **Rejected:** deleting the old `recommended*.html` fixtures. Login tests use `recommended.html` as a generic logged-in page, so keep them. Also rejected: changing `s02_score`, `s04_notify` or Telegram messages.

**Privacy rule for captures:** raw captures hold the user's name, session data and real jobs. They stay in `_captures/` (gitignored in step A1) and are **never committed**. Test fixtures are small hand-written files that copy only the markup structure of a card or link, with made-up ids, titles and companies, in the style of `tests/fixtures/linkedin/recommended.html`.

**Tests and conventions:**
- Tests never touch the network. `tests/conftest.py` sets `JOBSCOUT_LINKEDIN_DIR` to `tmp_path / "li"`. LinkedIn test helpers are in `tests/test_linkedin.py`: `html(name)` (line 22), `NetPage` (333), `browser_for` (356), `main_env` (370), `ok_routes` (381), `run_main` (392), and `LOADING` (502, an inline page with no cards). Smoke fakes are in `tests/test_smoke_linkedin.py` (`SmokePage`, `fake_browser`, `env`, `run`).
- **Test budget:** a new test only covers a new branch. Tests of `_load` behavior (captcha, 429, login block, wait timeout) keep their assertions. Only their route key and job counts change. For a "no cards" page, use `LOADING` rather than a new fixture file.
- `PYTEST <files>` in this plan means:
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q <files>"`
  With no files it runs the whole suite.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/18-jobscout-linkedin-search-results.md`. Index: `sh scripts/plan-index.sh`, check with `--check`. Link check: `python3 -I _tools/links.py .`
- Commit once per step. Use the repo-workflow skill for pushes and draft PRs. Never merge.

## Steps

### Part A: capture command (branch `agent/jobscout-linkedin-capture`)

- [x] A1. Create the branch, copy the plan, ignore `_captures/`
  Files:
    - Create: `docs/plans/18-jobscout-linkedin-search-results.md` (copy of this file, front matter `status: in-progress`)
    - Modify: `docs/plans/17-jobscout-no-auth-flag.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
    - Modify: `.gitignore` (add the line `_captures/`)
  Change: `git fetch origin && git switch -c agent/jobscout-linkedin-capture origin/main`. Copy the file. In plan 17, replace `Next: none` with `Next: [18. jobscout: LinkedIn main reads the new job lists and its own search](18-jobscout-linkedin-search-results.md)`. Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` and `sh scripts/plan-index.sh --lint docs/plans/18-jobscout-linkedin-search-results.md` both exit 0, and `git check-ignore _captures/x.html` prints the path.
  Risk: none.
  Escalate if: `origin/main` is not at or after `656d74a`, or `docs/plans/18-*.md` already exists.

- [x] A2. Own-search text and URL, and the cap default of 10
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (add after `BASE_URL`, and two functions after `_job`)
    - Modify: `jobscout/_shared/settings.py` (`Linkedin.main_pages_per_day`, line 206)
    - Modify: `jobscout/_shared/defaults/settings.yaml` (line 115)
    - Test: `tests/test_linkedin.py`
  Change:
    - Settings: `main_pages_per_day: int = 10` in both files. In the yaml, add the comment `# pages a day for main: /jobs/, the two lists and one own search per run (job pages are not counted)` on the line above.
    - `linkedin.py`: add `from urllib.parse import quote, urlencode`. Add:
      ```python
      def search_text(settings) -> str:
          """The own-search text: every title and variant joined by " or ", then the places, then remote.

          Uses settings.for_source("linkedin_main"), so sources.overrides apply. "" when there are no titles."""
          s = settings.for_source("linkedin_main")
          titles, seen = [], set()
          for key, variants in s.titles.items():
              for t in [key, *variants]:
                  if t.lower() not in seen:
                      seen.add(t.lower())
                      titles.append(t)
          if not titles:
              return ""
          text = " or ".join(titles)
          places = [p.name for p in s.places]
          if places:
              text += ", in " + " or ".join(places)
          if s.remote_states_ok:
              text += ", or remote" if places else ", remote"
          return text


      def search_url(settings) -> str | None:
          text = search_text(settings)
          if not text:
              return None
          return f"{BASE_URL}/jobs/search-results/?" + urlencode({"keywords": text}, quote_via=quote)
      ```
    - Tests (2):
      - `test_search_text_defaults`: `linkedin.search_text(Settings())` equals `"Systems Engineer or Systems Administrator or Linux Engineer or Infrastructure Engineer or Site Reliability Engineer or SRE or Reliability Engineer or DevOps Engineer or Platform Engineer or Automation Engineer, in Los Angeles, CA or Orange County, CA or Minneapolis, MN, or remote"`. Also, `search_url(Settings())` starts with `"https://www.linkedin.com/jobs/search-results/?keywords=Systems%20Engineer%20or%20"`.
      - `test_search_url_no_titles`: with `titles = {}`, `search_text` gives `""` and `search_url` gives `None`.
  Done when: `PYTEST tests/test_linkedin.py tests/test_settings.py` passes.
  Risk: `tests/test_linkedin.py` line 73 loops `main_pages_per_day` times. It reads the value, so 10 only makes it longer.
  Escalate if: a settings test pins the default of 5.

- [x] A3. Add the `linkedin-capture` command
  Files:
    - Modify: `jobscout/app/cli.py` (new function after `smoke_linkedin`, and a subparser in `main()`; update the module docstring's command list)
    - Modify: `README.md` (LinkedIn section, after the smoke paragraph at line 140)
    - Modify: `jobscout/app/CONTEXT.md` (the `cli.py` bullet, line 14: add `linkedin-capture`)
    - Test: `tests/test_smoke_linkedin.py`
  Change:
    - Usage: `python -m jobscout.app.cli linkedin-capture TARGET [--name NAME]`. TARGET is `jobs` (`https://www.linkedin.com/jobs/`), `own-search` (`linkedin.search_url(settings)`), or a URL starting with `https://www.linkedin.com/`. NAME defaults to `jobs`, `own-search` or `page`, and must match `^[a-z0-9-]+$`. Anything else prints an error and returns 2.
    - Function `capture_linkedin(target, name=None, sleep=None, browser=None) -> int`. It follows `_smoke_account`'s pattern:
      - Load the settings with `_saved_settings()` and connect with `db.connect()`. LinkedIn does not need to be enabled.
      - Return 1 with `main: not configured` if `linkedin._creds("main")` is incomplete. Return 1 with `main: paused` or `main: daily cap reached` if `can_act` is false.
      - Inside `browser("main")`, call `ensure_login` with the same PIN-printing `wait` wrapper as `_smoke_account`. Then call `linkedin._load(page, url, conn, sleep, count=True, after=(15, 15))`; LinkedIn renders lists after load, and `after` is `_load`'s existing wait.
      - On success, `path = linkedin._save_page(page, "main", f"capture-{name}")`.
      - Print these lines: `saved: <path>`, `url: <page.url>`, `page: <detect_block(html, page.url)>`, `bytes: <len(html)>`, then one line per marker `<marker>: <count>` for the markers `/jobs/view/`, `currentJobId=`, `jobPosting:`, `data-occludable-job-id`, `data-job-id`, `Top applicant`, `PREFERENCES_LANDING`, `QUALIFICATION_LANDING`. Count with `html.count(marker)`, where `html = page.content()`.
      - Return 0. If `ensure_login` or `_load` returns False, print `main: <state> (<last_error>)` and return 1. Wrap it in try/finally to close `conn`.
    - Subparser help: `"save one LinkedIn page as the main account: TARGET is jobs, own-search or a https://www.linkedin.com/ URL; writes /linkedin/main-capture-NAME.html and counts as one page"`.
    - README paragraph: `To see what JobScout gets from a LinkedIn page, run docker exec -it jobscout python -m jobscout.app.cli linkedin-capture jobs (or own-search, or a full LinkedIn URL with --name NAME). It logs in as main, opens the page, waits 15 s, and saves it as /linkedin/main-capture-NAME.html (on the server /opt/stacks/jobscout/linkedin/). It also prints counts of a few job markers. It counts as one page against linkedin.main_pages_per_day. Don't commit captures: they contain your name and session data.` Put the command and paths in code spans.
    - Tests (3), using `env`, `fake_browser` and `OK_FEED`, with `monkeypatch.setattr(linkedin, "_browser", ...)` and `monkeypatch.setattr(cli.time, "sleep", lambda s: None)`:
      - `test_capture_saves_page`: `cli.main(["linkedin-capture", "jobs"]) == 0`. `tmp_path / "li" / "main-capture-jobs.html"` exists and starts with `"<!-- url: https://www.linkedin.com/jobs/"`. The output has `page: ok` and `data-occludable-job-id: 3` (`SmokePage` serves `recommended.html`). `pages["main"].visited == [FEED, "https://www.linkedin.com/jobs/"]`, and the main state's `count` is 1. Then `cli.main(["linkedin-capture", "own-search"]) == 0`, and that page's `visited[1] == linkedin.search_url(Settings())`.
      - `test_capture_rejects_bad_input` (parametrize `["https://example.com/"]` and `["jobs", "--name", "../x"]`): returns 2, and `pages == {}` (no browser opened).
      - `test_capture_not_configured`: `env(..., main=False)` returns 1 and prints `main: not configured`.
  Done when: `PYTEST tests/test_smoke_linkedin.py tests/test_cli.py` passes, and `python3 -I _tools/links.py .` exits 0.
  Risk: `_saved_settings()` reads `JOBSCOUT_DB`, which `setup_env` sets, so the tests use the temp database.
  Escalate if: `_save_page` can't take a kind containing `-` (it can; it's only in the file name).

- [x] A4. Open PR A and stop
  Files:
    - Modify: `docs/plans/18-jobscout-linkedin-search-results.md` (tick A1–A4; status stays `in-progress`)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change: run the whole suite with `PYTEST`, tick A1–A4, run `sh scripts/plan-index.sh`, push, and open a draft PR titled `LinkedIn: capture command and own-search URL (plan 18, part A)`. The PR body copies the "User actions" section of this plan. **Stop here and report to the user.** Do not start Part B in the same session unless `_captures/` already has the four files.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

### Part B: new lists, own search, Top applicant (branch `agent/jobscout-linkedin-lists`)

Start only after PR A is merged and the user says the captures are in `_captures/`: `main-capture-jobs.html`, `main-capture-preferences.html`, `main-capture-profile-match.html` and `main-capture-own-search.html`.

- [x] B1. Fixtures and the two parsers, built from the captures
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (constants after `COLLECTIONS`; new functions after `parse_cards`)
    - Create: `tests/fixtures/linkedin/jobs_landing.html`, `tests/fixtures/linkedin/search_results.html`
    - Test: `tests/test_linkedin.py`
  Change:
    - First, `git switch -c agent/jobscout-linkedin-lists origin/main` (PR A merged). Then read the four captures. Use grep and small excerpts; don't read 1 MB files whole.
    - In `main-capture-jobs.html`, find how the two "Show all" links appear (expected: `<a href=".../jobs/search-results/?...origin=PREFERENCES_LANDING...">`, with `&amp;` escapes, possibly relative).
    - In the three results captures, find the smallest repeated element per job card and where its job id is. Look for `data-occludable-job-id`, `data-job-id`, `/jobs/view/<id>`, `currentJobId=<id>` and `urn:li:fsd_jobPosting:<id>`. Also find where the title, company and location are, and how "Top applicant" appears on a card.
    - Add constants:
      ```python
      JOBS_URL = BASE_URL + "/jobs/"
      # (name, origin query value) of the two "Show all" links on /jobs/ (LinkedIn layout of Jan 2027)
      LIST_ORIGINS = (("preferences", "PREFERENCES_LANDING"), ("profile_match", "QUALIFICATION_LANDING"))
      RESULTS_READY = "<CSS selector of one job card, from the capture>"
      ```
    - `find_list_links(html) -> dict[str, str]`: for each `<a href>` (use `html.parser`, like `_Anchors` at line 651), unescape the href and `urljoin(BASE_URL, href)`. Keep it if its path starts with `/jobs/search-results/` and `parse_qs(query)["origin"][0]` equals an origin in `LIST_ORIGINS`. Return `{name: url}` with the first match per name. Keep the URL as given, with no parameters removed. It returns `{}` for a page with no such links.
    - `parse_results(html) -> list[dict]`: one dict per card, in page order, with keys `id` (digits only, as a string), `title`, `company`, `location` and `top_applicant` (bool, True when the card's text contains `top applicant`, case-insensitive). Skip cards with no id or no title. Drop duplicate ids. Match only what the captures show. Write a comment above it naming the selectors and `captured 2027-01 from /jobs/search-results/`.
    - Fixtures (made-up data only, about 40–80 lines each, same structure as the captures):
      - `jobs_landing.html`: both "Show all" links, with the two real URL shapes from Context but fake ids, plus two unrelated `/jobs/search-results/` links without those origins and one `/jobs/view/` link.
      - `search_results.html`: 3 cards with ids `3803000001`–`3803000003`. Titles `Senior Systems Engineer` (Acme Cloud, `Los Angeles, CA (Hybrid)`), `Site Reliability Engineer` (Globex, `United States (Remote)`, marked Top applicant) and `DevOps Engineer` (Initech, `Irvine, CA (On-site)`).
      - Pages with no cards use the existing inline `LOADING` string (`tests/test_linkedin.py` line 502). No fixture file is needed.
    - Before committing, check that no fixture contains the user's name, email, real job ids or `JSESSIONID`/`csrf`/`li_at`. For the name, use the user's name from the captures' profile menu. For real ids, compare with `grep -o '[0-9]\{10\}' _captures/*.html | sort -u`.
    - Tests (2):
      - `test_find_list_links`: on `jobs_landing.html`, it returns exactly the two names with the fixture's URLs, unescaped and absolute. `find_list_links(html("recommended.html")) == {}`.
      - `test_parse_results`: on `search_results.html`, it returns the 3 dicts exactly, and only the second has `top_applicant: True`. `LOADING` gives `[]`.
  Done when: `PYTEST tests/test_linkedin.py` passes. Also, this check against the real captures prints both link names and a non-zero card count for each of the three results captures, with at least one `True` on profile-match (if that capture shows a Top applicant mark):
    `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -c \"from pathlib import Path; from jobscout.s01_collect.sources import linkedin as l; c=Path('_captures'); print(sorted(l.find_list_links((c/'main-capture-jobs.html').read_text()))); [print(n, len(r), sum(x['top_applicant'] for x in r)) for n in ('preferences','profile-match','own-search') for r in [l.parse_results((c/f'main-capture-{n}.html').read_text())]]\""`
  Risk: the capture markup is server-driven with generated class names. Prefer stable hooks (data attributes, `href` paths, `aria-label`, URNs) over class names, and say in the comment which hook is used.
  Escalate if: the jobs capture has no `<a href>` carrying `PREFERENCES_LANDING` or `QUALIFICATION_LANDING` (for example, the links are JS buttons). Also escalate if a results capture has no job id in any of the forms above, or if `detect_block` on a capture is not `ok`. Then report what the capture shows and stop.

- [x] B2. `collect_main` reads /jobs/, both lists and the own search
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (`_job`, `collect_main`)
    - Modify: `jobscout/app/runner.py` (delete lines 390–391)
    - Delete: `tests/fixtures/linkedin/premium.html`
    - Test: `tests/test_linkedin.py` (collection tests from line 417; `test_runner_main_includes_linkedin_jobs`, around line 592)
  Change:
    - `_job(card, description)`: add the key `"_top_applicant": bool(card.get("top_applicant"))`. Nothing else changes.
    - Change `LIST_ORIGINS` order to `profile_match` first, then `preferences` (decision 4). Add `MAX_NEW_JOBS = 30` with the comment `# job pages aren't counted against the daily cap; this bounds one run`.
    - `collect_main`: keep the guards, `known`, and the existing loop body (the `can_act` break, `_load`, the no-cards save, and `known.add`). Change only:
      1. Before the loop, `_load(page, JOBS_URL, conn, sleep, count=True, now=now)`; if it returns False, return `jobs`. `links = find_list_links(page.content())`.
      2. The loop runs over `targets` instead of `COLLECTIONS`. `targets` holds `(name, links[name])` for each name in `LIST_ORIGINS` that is present, then `("own_search", search_url(settings))` when that is not None. For each missing name, add the problem `f"no {name} link on /jobs/ (page saved to {path})"`, with `path = _save_page(page, "main", "no-links")` saved once.
      3. The page wait uses `ready=RESULTS_READY`. Cards come from `parse_results(...)`. Delete the `"premium"` branch.
      4. In the card loop, before fetching a job page, `if len(jobs) >= MAX_NEW_JOBS: return jobs`.
    - Update the docstring: it reads `/jobs/`, the two lists and the own search, counting 4 pages per run. It takes at most `MAX_NEW_JOBS` new jobs per run. `info["problems"]` works as before. Remove the `info["top_applicant"]` sentence.
    - `runner.py`: delete the two `top_applicant` lines (390–391).
    - Tests: add constants `JOBS = "https://www.linkedin.com/jobs/"`, `MATCH` and `PREF` (the two URLs in `jobs_landing.html`, as `find_list_links` returns them), and `SEARCH = linkedin.search_url(Settings())`. Change `ok_routes` to serve `FEED` (unchanged), `JOBS` (`jobs_landing.html`), `MATCH` (`search_results.html`), `PREF` (`search_results.html` with `38030000` replaced by `38040000`) and `SEARCH` (the same with `38050000`). Remove `REC`/`TOP`. Then change only each test's route key, URLs and counts:
      - `reads_both_collections` becomes `reads_lists_and_search`: 9 jobs, list visits `[MATCH, PREF, SEARCH]`, and `count == 4`. Add one assert: `[j["_top_applicant"] for j in jobs[:3]] == [False, True, False]`. Keep its field asserts, using the new fixture values.
      - `stops_at_cap`: cap 2 visits `JOBS` and `MATCH` only, giving 3 jobs.
      - `waits_for_cards`: `RESULTS_READY` three times.
      - `no_cards_saves_page_and_reports`: MATCH serves `LOADING`, giving the problem `no job cards on profile_match (...)` and 6 jobs.
      - `skips_known_jobs`, `captcha_pauses`, `captcha_on_job_page_keeps_earlier_jobs`, `wait_timeout_still_reads`, `login_block_needs_login` and `429_retry_then_pause`: replace `REC` with `MATCH` and `TOP` with `PREF`, and adjust the counts (6 becomes 9, 5 becomes 8).
      - **Delete** `test_collect_main_top_applicant_premium`.
      - `test_runner_main_includes_linkedin_jobs`: drop the `info["top_applicant"]` line and its summary assert, and use `parse_results(html("search_results.html"))`.
      - New (2):
        - `test_collect_main_missing_link`: JOBS serves `jobs_landing.html` with the `QUALIFICATION_LANDING` link removed. It gives the problem `no profile_match link on /jobs/ (page saved to <tmp>/li/main-no-links.html)`, and `PREF` and `SEARCH` are still visited.
        - `test_collect_main_max_new_jobs`: `monkeypatch.setattr(linkedin, "MAX_NEW_JOBS", 4)`. Then `len(jobs) == 4` and `SEARCH` is not visited.
  Done when: `PYTEST tests/test_linkedin.py tests/test_runner.py` passes, and `grep -rni "premium" jobscout tests --include=*.py` prints nothing.
  Risk: many existing tests hard-code the old visit order. Update their routes and expectations, but keep what each test checks.
  Escalate if: a test outside `tests/test_linkedin.py` and `tests/test_runner.py` fails because of `collect_main`.

- [x] B3. Store `top_applicant` on new jobs
  Files:
    - Modify: `jobscout/_shared/schema.sql` (jobs table, after `verdict_at`)
    - Modify: `jobscout/_shared/db.py` (`_migrate`)
    - Modify: `jobscout/app/runner.py` (`run()`, the `row.update(...)` at line 164)
    - Test: `tests/test_db.py`, `tests/test_linkedin.py`
  Change:
    - `schema.sql`: add `top_applicant INTEGER` as the last column of `jobs`. Add a comma after `verdict_at TEXT`.
    - `db.py` `_migrate`: after the `trace_json` loop, add `if "top_applicant" not in cols: conn.execute("ALTER TABLE jobs ADD COLUMN top_applicant INTEGER")`.
    - `runner.run()`: in `row.update(...)`, add `top_applicant=1 if job.get("_top_applicant") else None`. Don't add it to `JOB_COLUMNS` (that is the 16-key source contract). Dedupe already skips jobs that were seen before, so later runs never change it (decision 4).
    - Tests: add `"top_applicant"` to `NEW_COLUMNS` in `tests/test_db.py`, so the migrate and new-db tests cover it. In `tests/test_linkedin.py`, `test_runner_main_includes_linkedin_jobs` already saves the 3 `search_results.html` jobs through `runner.main()`. Add one assert there: `SELECT top_applicant FROM jobs WHERE source='linkedin_main' ORDER BY source_id` gives `[None, 1, None]`. No new test. Later runs leave the value alone because of the existing dedupe, which is already tested.
  Done when: `PYTEST tests/test_db.py tests/test_runner.py tests/test_linkedin.py` passes.
  Risk: an existing database gains the column on the next `connect()`. `_migrate` is a no-op once it's done.
  Escalate if: `NEW_COLUMNS` doesn't exist in `tests/test_db.py` under that name.

- [x] B4. Show the Top applicant badge in the web UI
  Files:
    - Modify: `jobscout/app/web/app.py` (`_view`, lines 165–190)
    - Modify: `jobscout/app/web/templates/_job_row.html` (line 3)
    - Modify: `jobscout/app/web/templates/job_detail.html` (line 11)
    - Test: `tests/test_jobs_page.py`
  Change:
    - `_view`: add `"top_applicant": bool(row["top_applicant"]),`.
    - `_job_row.html` line 3: after `</a>`, add `{% if j.top_applicant %} <span style="background: #bbf7d0; padding: 0 0.3em; font-size: 0.85em" title="LinkedIn marked you a top applicant">Top applicant</span>{% endif %}`.
    - `job_detail.html` line 11: change it to `Source: {{ j.source_label }}{% if j.top_applicant %} · Top applicant{% endif %}<br>`.
    - Test `test_top_applicant_badge`: use `add_job` (from `test_runner`) for two jobs, one with `top_applicant=1` and one without (different `dedup_key`), both `grp="unscored"`. `GET /?grp=unscored` shows `Top applicant` exactly once. `GET /jobs/<marked id>` contains `· Top applicant`, and the other job's page doesn't.
  Done when: `PYTEST tests/test_jobs_page.py tests/test_runner.py tests/test_verdict.py` passes.
  Risk: any test row built without the column would raise `IndexError`. It can't, because rows come from `SELECT *` after `_migrate`.
  Escalate if: another page renders `_view` from a query that doesn't select all columns.

- [x] B5. Move smoke to the new lists and remove the old collection code
  Files:
    - Modify: `jobscout/app/cli.py` (`_smoke_account` 74–109, `smoke_linkedin` print at 132, the `--linkedin` help at 344–345)
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (delete `COLLECTIONS`, `CARD_SELECTOR` and `parse_cards` if nothing else uses them; update the module docstring)
    - Test: `tests/test_smoke_linkedin.py`, `tests/test_linkedin.py`
  Change:
    - `_smoke_account` for main: after login, `_load(page, linkedin.JOBS_URL, ..., count=True)`, then `url = linkedin.find_list_links(page.content()).get("preferences")`. If `url` is set, `_load(page, url, ..., count=True, ready=linkedin.RESULTS_READY)`, then `cards = len(linkedin.parse_results(page.content()))`. If there are no cards (including a missing link), save kind `"no-cards"`, using the same line as today. So smoke uses 2 pages.
    - The print becomes `preferences cards: {cards}`. The help and docstrings say "read the preferences list" instead of "one Recommended page".
    - `grep -rn "COLLECTIONS\|CARD_SELECTOR\|parse_cards" jobscout tests` must return nothing after the deletion. Remove `test_parse_cards_and_description`'s `parse_cards` asserts, but keep its `parse_description` asserts in a test named `test_parse_description`.
    - Smoke tests: `SmokePage.goto` serves `jobs_landing.html` for `JOBS` and `search_results.html` for the preferences URL. Update the asserts to `preferences cards: 3` and visited `[FEED, JOBS, PREF]`. In `test_smoke_linkedin_no_cards_saves_page`, the preferences URL serves `LOADING` (import it from `test_linkedin`). No new smoke tests. `tests/fixtures/linkedin/recommended_loading.html` is then unused. Delete it, and check that `grep -rn recommended_loading tests` prints nothing.
  Done when: `PYTEST tests/test_smoke_linkedin.py tests/test_linkedin.py tests/test_cli.py` passes, and the grep above prints nothing.
  Risk: `test_capture_saves_page` (A3) asserts `data-occludable-job-id: 3` from `recommended.html`. It still passes because the fixture is kept.
  Escalate if: `parse_cards` is used outside `linkedin.py`, `cli.py` and tests.

- [x] B6. Update the docs
  Files:
    - Modify: `README.md` (LinkedIn section: line 118, line 129, line 132, line 140)
    - Modify: `jobscout/s01_collect/CONTEXT.md` (the `sources/linkedin.py` bullet, line 20)
    - Modify: `jobscout/_shared/CONTEXT.md` (where the jobs table is described, lines 9 and 43)
  Change:
    - README 118: `**main** opens https://www.linkedin.com/jobs/, follows its "Jobs based on your preferences" and "Jobs that match your profile" links, runs one search built from your titles and places, and opens the job pages listed there. Jobs LinkedIn marks "Top applicant" show a Top applicant badge in the job list.`
    - README 129: `linkedin.main_pages_per_day` (default 10) counts `/jobs/`, the two lists and the own search, 4 pages per run. Job pages are not counted, but a run opens at most 30 new job pages.
    - README 132: replace the Recommended/Top applicant sentence with: `A list page that shows no job cards is saved as /linkedin/main-no-cards.html, and a /jobs/ page without one of the two links as /linkedin/main-no-links.html. Both are listed as run errors.`
    - README 140: smoke reads the preferences list and prints `preferences cards: N`.
    - `s01_collect/CONTEXT.md` line 20: `sources/linkedin.py`: collect_main(conn, settings, info) reads /jobs/, the two lists found by find_list_links and the search_url own search, parsed by parse_results. It sets `_top_applicant` on each job. Add `Markup last captured 2027-01; to re-check, use cli linkedin-capture.`
    - `_shared/CONTEXT.md`: mention `jobs.top_applicant` (1 when LinkedIn marked the job Top applicant on first save, else NULL).
  Done when: `python3 -I _tools/links.py .` exits 0 and `PYTEST tests/test_docs_links.py` passes.
  Risk: none; text only.
  Escalate if: `tests/test_docs_links.py` checks CONTEXT.md content that the new text breaks.

- [x] B7. Close the plan and open PR B
  Files:
    - Modify: `docs/plans/18-jobscout-linkedin-search-results.md` (front matter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change: run the whole suite with `PYTEST`. Check with `git status --ignored` that `_captures/` is ignored and no capture file is staged. Set `status: done`, tick every step, run `sh scripts/plan-index.sh`, push, and open a draft PR titled `LinkedIn: read the new /jobs/ lists, own search, Top applicant (plan 18, part B)`. The body lists the after-merge user actions. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## Out of scope
- `s02_score`, `s04_notify` and Telegram messages (the badge is web only, decision 4).
- The mock account and `run_lookups`, `ensure_login` and the PIN flow, and `detect_block`.
- Scrolling or paginating result lists (decision 7).
- A settings key for search text or a separate search budget (decisions 5 and 6).
- Updating `top_applicant` on jobs that are already saved (decision 4).
- Deleting `recommended*.html` fixtures, and editing plans 00, 06 and 15 (historical).
- Rewriting tests of unchanged code (login, PIN, `detect_block`, lookups, the mock account).
- Committing anything from `_captures/`.

## User actions (not executor steps)
1. **After PR A is merged:** redeploy the jobscout stack in Komodo (it pulls `:latest`). Saved settings override the new default, so on the Settings page set `linkedin.main_pages_per_day: 10` and save.
2. **Capture the four pages** on ubuntu02 (4 of the 10 daily pages; do it when the day's count allows):
   ```bash
   docker exec -it jobscout python -m jobscout.app.cli linkedin-capture jobs
   docker exec -it jobscout python -m jobscout.app.cli linkedin-capture own-search
   docker exec -it jobscout python -m jobscout.app.cli linkedin-capture 'https://www.linkedin.com/jobs/search-results/?currentJobId=4501798960&keywords=Senior%20Systems%20Engineer%20or%20Senior%20Linux%20Systems%20Engineer%20or%20Infrastructure%20Automation%20Engineer%20or%20Senior%20Systems%20Administrator%20or%20DevOps%20Engineer%2C%2C%20hybrid%20or%20remote&origin=PREFERENCES_LANDING&originToLandingJobPostings=4501798960%2C4499542073%2C4505322423&geoId=90000051%2C103039849%2C103539511' --name preferences
   docker exec -it jobscout python -m jobscout.app.cli linkedin-capture 'https://www.linkedin.com/jobs/search-results/?currentJobId=4492115748&showHowYouFit=HOW_YOU_FIT&keywords=Senior%20Infrastructure%20Engineer%2C%20hybrid%20or%20remote&origin=QUALIFICATION_LANDING&originToLandingJobPostings=4492115748%2C4448239588%2C4441546900%2C4506747226&geoId=103539511%2C103039849%2C90000051' --name profile-match
   ```
   Each command prints `page:` and marker counts. If `page:` is not `ok`, or `/jobs/view/`, `currentJobId=` and `jobPosting:` are all 0 on a results page, send that output before going on.
3. **Copy the files** `/opt/stacks/jobscout/linkedin/main-capture-{jobs,own-search,preferences,profile-match}.html` into `_captures/` in the jobscout checkout the executor uses (`/home/openchamber/workspaces/jobscout/_captures/`), then tell the executor to start Part B.
4. **After PR B is merged:** redeploy, then run `docker exec -it jobscout python -m jobscout.app.cli smoke --linkedin`. Expect `preferences cards:` above 0 and `main: ok`. The next scheduled run should show `linkedin_main` with no `no job cards` error.
