---
status: done
---
# 15. jobscout: LinkedIn false captcha, wait for job cards, and keep every saved page
Goal: the main account no longer pauses for LinkedIn's invisible reCAPTCHA on normal pages, a collection page is read only after its job cards appear, a page with no cards is saved and reported, and every saved page is kept with a date so later pauses can be checked.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-linkedin-false-captcha
Base: origin/main (at or after `086084b`, the plan 14 merge)
Previous: [14. jobscout: per-source sync, score buttons, new sources, and a sortable, filterable jobs page](14-jobscout-sync-sources-jobs-page.md) · Next: [16. jobscout: transparent scoring, a query tester, verdicts with reasons, and suggested adjustments](16-jobscout-score-transparency.md) · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/15-jobscout-linkedin-false-captcha.md`. After that, edit and tick only the repo copy.
- Create the branch from `origin/main`, **not** from the current checkout `agent/tailor-claims-check`, which has unmerged tailoring commits.

**What happened (2027-01-01 01:00 UTC run, image includes plan 11):**
- The main account logged in, opened `https://www.linkedin.com/jobs/collections/recommended/` (counted 1 of 5), and paused with `captcha shown`. The page was saved as `/opt/stacks/jobscout/linkedin/main-blocked.html` on ubuntu02 (the executor cannot read it; the facts below are from the user's checks).
- The saved page: title `(10) Top job picks for you | LinkedIn`, 1.3 MB, URL the Recommended page (not `/checkpoint/`). Its only captcha iframe is `<iframe title="reCAPTCHA" width="256" height="60" ... src="https://www.google.com/recaptcha/enterprise/anchor?ar=1&amp;k=6LcIy_MqAAAAAMKiupFSbmzW3xjGSlIfRzNWYMjC&amp;...&amp;size=invisible&amp;...">`. No `bframe` (the image puzzle), no visible reCAPTCHA box. There is also a hidden 0×0 iframe `title="LinkedIn security verification"` with `aria-hidden="true"`; LinkedIn's background check, not a challenge shown to the person.
- The mock account's saved `mock-login-failed.html` (a **real** captcha, see plan 11) has the same invisible 256×60 iframe **plus** a visible `width="304" height="78"` reCAPTCHA iframe and an iframe titled `recaptcha challenge expires in two minutes` (the bframe).
- So `detect_block` (`jobscout/s01_collect/sources/linkedin.py` 186–224) flags the invisible reCAPTCHA that LinkedIn loads on normal pages. That is a false alarm.
- The saved page also had **zero** job cards (`data-occludable-job-id`, `data-job-id`, `jobPosting:` and `/jobs/view/` all 0) and `app-loader` on the `<html>` tag. The page was read while LinkedIn's app was still loading, 3–5 s after `goto`. Without a wait, fixing the captcha check alone would turn pauses into silent runs with no jobs.
- The user logs in on their Mac at home with no captcha. ubuntu02 uses the same home internet connection and has no desktop or browser.

**Decisions:**
1. **Narrow the captcha check.** A captcha iframe whose tag contains `size=invisible` no longer counts. Any other captcha iframe, a captcha form, or a challenge form on `/checkpoint/challenge` without a PIN box still counts. This overrides plan 11's "don't change `detect_block`": that rule came from the December login race, and this saved page is new evidence.
2. **Wait for cards.** On collection pages only, wait up to 15 s for `li[data-occludable-job-id]` (state `attached`) before `detect_block` and `parse_cards`. A timeout is not an error; the page is then checked and read as it is.
3. **Report no cards.** A collection page that is `ok`, isn't Premium and gives no cards is saved as `main-no-cards.html` and adds an error line `linkedin_main: no job cards on <name> (page saved to <path>)` to the run. Smoke saves it too. This shows whether the selectors are stale or the page didn't load.
4. **Keep every saved page.** `_save_page` still writes `<account>-<kind>.html` (README and tests rely on it) and also a dated copy in `saved/`, keeping the newest 10 per account and kind.
- **Rejected or left out:** screenshots, a pause counter, recording the step in `last_error` (the URL on the saved page's first line already shows the step; changing `last_error` breaks about 6 tests and the run-summary text), a custom user agent or headed browser, proxies, solving captchas (never), and fixing card selectors (wait for evidence first).

**Tests and conventions:**
- Tests never open a browser. Reuse the fakes: `FakePage` (`tests/test_linkedin.py` 76), `NetPage` (304), `browser_for` (326), `main_env` (340), `ok_routes` (351), `run_main` (361), `LookupPage` (638); `SmokePage` and `env` in `tests/test_smoke_linkedin.py`; `setup_env` in `tests/test_runner.py`. `tests/conftest.py` line 13 sets `JOBSCOUT_LINKEDIN_DIR` to `tmp_path / "li"`. None of the fakes has `wait_for_selector`; the code must work without it (use `getattr`, the same pattern as `getattr(resp, "status", None)` in `_load`).
- Fixtures live in `tests/fixtures/linkedin/`. Copy the style of `recommended.html` and `captcha.html`.
- Test command (system python has no pytest):
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`
  The dagu server answered 401 when listed, so I couldn't check for a jobscout DAG. If one exists, use it instead.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/15-jobscout-linkedin-false-captcha.md`. Index: `sh scripts/plan-index.sh`, check with `--check`. Link check: `python3 -I _tools/links.py .`
- CI: `.github/workflows/test.yml` runs `pytest` on every push; `image` only on `main`.

## Steps
- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/15-jobscout-linkedin-false-captcha.md` (copy of this file, front matter `status: in-progress`)
    - Modify: `docs/plans/14-jobscout-sync-sources-jobs-page.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - `git fetch origin && git switch -c agent/jobscout-linkedin-false-captcha origin/main`.
    - Copy the file. In plan 14, replace `Next: none` with `Next: [15. jobscout: LinkedIn false captcha, wait for job cards, and keep every saved page](15-jobscout-linkedin-false-captcha.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` and `sh scripts/plan-index.sh --lint docs/plans/15-jobscout-linkedin-false-captcha.md` both exit 0.
  Risk: none.
  Escalate if: `origin/main` is not at or after `086084b`, or `docs/plans/15-*.md` already exists.

- [x] 2. Don't treat LinkedIn's invisible reCAPTCHA as a captcha
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (`_CAPTCHA_IFRAME` line 186, `detect_block` 202–224)
    - Create: `tests/fixtures/linkedin/recommended_invisible_recaptcha.html`
    - Create: `tests/fixtures/linkedin/captcha_visible_and_invisible.html`
    - Test: `tests/test_linkedin.py` (`test_detect_block_fixtures`, line 26)
  Change:
    - Replace `_CAPTCHA_IFRAME` with a full-tag regex and add a helper:
      ```python
      _CAPTCHA_IFRAME = re.compile(r"<iframe\b[^>]*(?:recaptcha|hcaptcha|captcha)[^>]*>", re.I)
      _INVISIBLE = re.compile(r"size=invisible", re.I)


      def _visible_captcha(html) -> bool:
          """A captcha iframe the person has to see. LinkedIn loads an invisible reCAPTCHA
          (src has size=invisible) on normal pages; that alone is not a block."""
          return any(not _INVISIBLE.search(m.group(0)) for m in _CAPTCHA_IFRAME.finditer(html))
      ```
    - In `detect_block`, replace `_CAPTCHA_IFRAME.search(html)` with `_visible_captcha(html)`. Change nothing else in it. Update the comment above the `if` to say invisible reCAPTCHA iframes don't count.
    - `recommended_invisible_recaptcha.html`: a copy of `recommended.html` with these two tags inserted just before `</body>`:
      ```html
      <iframe title="reCAPTCHA" width="256" height="60" role="presentation" name="a-k9ylwv1kxcfw" frameborder="0" scrolling="no" sandbox="allow-forms allow-popups allow-same-origin allow-scripts" src="https://www.google.com/recaptcha/enterprise/anchor?ar=1&amp;k=6LcIy_MqAAAAAMKiupFSbmzW3xjGSlIfRzNWYMjC&amp;co=aHR0cHM6Ly93d3cubGlua2VkaW4uY29tOjQ0Mw..&amp;hl=en&amp;size=invisible&amp;cb=iaz9vdatjfxe"></iframe>
      <iframe src="about:blank" sandbox="allow-same-origin allow-scripts" aria-hidden="true" title="LinkedIn security verification" style="height: 0px; width: 0px;"></iframe>
      ```
    - `captcha_visible_and_invisible.html`: a sign-in page like the real mock one: `<title>LinkedIn Login, Sign in | LinkedIn</title>`, the same invisible iframe as above, plus `<iframe title="reCAPTCHA" width="304" height="78" src="https://www.google.com/recaptcha/enterprise/anchor?ar=1&amp;k=abc&amp;size=normal"></iframe>` and `<iframe title="recaptcha challenge expires in two minutes" src="https://www.google.com/recaptcha/enterprise/bframe?hl=en&amp;k=abc"></iframe>`. No `<form>` with `login`/`captcha`/`challenge` in its tag, so only the iframes decide.
    - In `test_detect_block_fixtures`, add:
      - `recommended_invisible_recaptcha.html` at `https://www.linkedin.com/jobs/collections/recommended/` returns `"ok"`.
      - `captcha_visible_and_invisible.html` at `https://www.linkedin.com/uas/login` returns `"captcha"`.
      - The bare string `'<iframe title="recaptcha challenge expires in two minutes" src="https://www.google.com/recaptcha/api2/bframe?k=x"></iframe>'` at `FEED` returns `"captcha"`.
      - The existing `captcha.html` assertion stays and must still pass.
  Done when: the pytest container command passes.
  Risk: `[^>]*` stops at a `>` inside an attribute value. The real tags have none. A missed `size=invisible` makes a page count as captcha, which is the old, safe behavior.
  Escalate if: any existing test that expects `"captcha"` now gets something else.

- [x] 3. Wait for job cards before checking and reading a collection page
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (constants near line 40, `_load` 469–498, `collect_main` 552)
    - Modify: `jobscout/app/cli.py` (`_smoke_account`, the `linkedin._load(...)` call at line 101)
    - Test: `tests/test_linkedin.py` (new tests after `test_collect_main_captcha_on_job_page_keeps_earlier_jobs`)
  Change:
    - Add constants: `CARD_SELECTOR = "li[data-occludable-job-id]"` and `READY_WAIT_MS = 15_000`, with a comment that LinkedIn renders cards after `load`.
    - Add a keyword argument `ready=None` to `_load`. After the `if after: _wait(sleep, after)` line and **before** `kind = detect_block(...)`, add:
      ```python
      if ready:
          wait_for = getattr(page, "wait_for_selector", None)
          if wait_for is not None:
              try:
                  wait_for(ready, state="attached", timeout=READY_WAIT_MS)
              except Exception:
                  log.info("linkedin %s: %s not found after %d s", account, ready, READY_WAIT_MS // 1000)
      ```
      Extend the docstring: `ready` is a CSS selector to wait for before the page is checked.
    - In `collect_main`, the collection `_load` call (line 552) gets `ready=CARD_SELECTOR`. Job view `_load` calls (line 565) stay as they are.
    - In `cli._smoke_account`, the `linkedin._load(...)` call gets `ready=linkedin.CARD_SELECTOR`.
    - Tests:
      - `test_collect_main_waits_for_cards`: a `NetPage` subclass with `wait_for_selector(self, selector, state=None, timeout=None)` that records `(selector, state, timeout)` and, while `self.url == REC`, swaps `self._html` from a loading page to `html("recommended.html")`. The route for REC starts with the loading page `'<html class="app-loader--default"><body><div class="scaffold-layout"></div></body></html>'`. Assert 6 jobs are returned (as in `test_collect_main_reads_both_collections`), the recorded calls contain `(linkedin.CARD_SELECTOR, "attached", 15000)` for REC and TOP, and no job view URL led to a recorded call.
      - `test_collect_main_wait_timeout_still_reads`: `wait_for_selector` raises `TimeoutError`; with `ok_routes()` the result is still 6 jobs.
  Done when: the pytest container command passes, including every existing `test_collect_main_*` and `tests/test_smoke_linkedin.py` test unchanged.
  Risk: the real Premium redirect for Top applicant now waits up to 15 s before it's skipped. Accepted.
  Escalate if: an existing fake needs `wait_for_selector` for its test to pass (that would mean the `getattr` fallback is wrong).

- [x] 4. Save and report a collection page with no cards
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (`collect_main`, after `cards = parse_cards(page.content())` at line 558; docstring)
    - Modify: `jobscout/app/runner.py` (`collect_linkedin`, lines 126–135)
    - Modify: `jobscout/app/cli.py` (`_smoke_account`, after the `cards = len(...)` line)
    - Create: `tests/fixtures/linkedin/recommended_loading.html`
    - Test: `tests/test_linkedin.py`, `tests/test_smoke_linkedin.py`
  Change:
    - In `collect_main`, right after `cards = parse_cards(page.content())`:
      ```python
      if not cards:
          path = _save_page(page, "main", "no-cards")
          log.warning("linkedin main: no job cards on %s; page saved to %s", name, path)
          if info is not None:
              info.setdefault("problems", []).append(f"no job cards on {name} (page saved to {path})")
      ```
      In the docstring, add: `info["problems"]` (a list) receives one line per collection page that gave no cards.
    - In `runner.collect_linkedin`, right after `jobs = linkedin.collect_main(conn, settings, info)`, add:
      ```python
      for problem in info.pop("problems", []):
          errors.append(f"linkedin_main: {problem}")
      ```
      Both callers (`runner.py` 301–302 and 345–347) pass a dict, so nothing else changes.
    - In `cli._smoke_account`, after `cards = len(linkedin.parse_cards(page.content()))`, add `if not cards: linkedin._save_page(page, "main", "no-cards")`.
    - `recommended_loading.html`: `<html lang="en" class="theme theme--mercado app-loader--default artdeco">`, title `(10) Top job picks for you | LinkedIn`, a `<div class="scaffold-layout"><div class="jobs-search-results-list"></div></div>`, the same two iframes as `recommended_invisible_recaptcha.html`, and no job cards.
    - Tests:
      - `test_collect_main_no_cards_saves_page_and_reports`: routes `ok_routes(**{REC: [(200, REC, html("recommended_loading.html"))]})`, `info = {}`. Assert the account state is `ok` (not paused), the 3 jobs from TOP are returned, `(tmp_path / "li" / "main-no-cards.html")` exists and starts with `"<!-- url: " + REC`, and `info["problems"] == [f"no job cards on recommended (page saved to {tmp_path / 'li' / 'main-no-cards.html'})"]`.
      - `test_collect_linkedin_reports_problems` (in `tests/test_linkedin.py`, near `test_runner_main_reports_linkedin_account_problem`): monkeypatch `linkedin.collect_main` to a function that sets `info["problems"] = ["no job cards on recommended (page saved to x)"]` and returns `[]`. Call `runner.collect_linkedin(conn, Settings(), errors, info)` with `errors = []`, `info = {}`. Assert `errors == ["linkedin_main: no job cards on recommended (page saved to x)"]` and `"problems" not in info`.
      - In `tests/test_smoke_linkedin.py`, `test_smoke_linkedin_no_cards_saves_page`: copy `test_smoke_linkedin_captcha_on_recommended_page`, but REC shows `(REC, html("recommended_loading.html"))`. Assert exit code 1, the output has `recommended cards: 0` and `main: ok`, and `tmp_path / "li" / "main-no-cards.html"` exists.
  Done when: the pytest container command passes.
  Risk: `test_collect_main_top_applicant_premium` or another test uses a collection page without cards and now gets an extra `problems` entry. It only matters if that test asserts on `info` equality.
  Escalate if: a test asserts `info == {...}` exactly and fails. Report which test instead of changing its expected value without a reason.

- [x] 5. Keep a dated copy of every saved page
  Files:
    - Modify: `jobscout/s01_collect/sources/linkedin.py` (`_save_page` 252–261, the two `_save_page(page, account, "blocked")` calls in `_load` 489 and 492)
    - Modify: `README.md` (`## LinkedIn`, the `Pauses:` paragraph, line 130)
    - Test: `tests/test_linkedin.py`
  Change:
    - Add constant `SAVED_KEEP = 10`.
    - Change `_save_page(page, account, kind="login-failed")` to `_save_page(page, account, kind="login-failed", now=None)`. It still writes `profile_dir(account).parent / f"{account}-{kind}.html"` exactly as now and returns that path. Then it also writes the same text to `profile_dir(account).parent / "saved" / f"{account}-{kind}-{_now(now):%Y%m%dT%H%M%SZ}.html"` (create `saved/`), and deletes the oldest files matching `f"{account}-{kind}-*.html"` in `saved/` so that at most `SAVED_KEEP` remain (sort by name; the stamp sorts by time). A failure in the dated copy or the deletion is logged with `log.exception` and doesn't change the return value. Update the docstring.
    - In `_load`, pass `now=now` to both `_save_page(..., "blocked")` calls, and log the path: `path = _save_page(page, account, "blocked", now=now)` then `log.warning("linkedin %s: %s at %s; page saved to %s", account, kind, page.url, path)` before the `pause(...)` call.
    - Tests:
      - `test_save_page_keeps_dated_copies`: a minimal page object with `url = FEED` and `content()` returning `"<p>x</p>"`. Call `linkedin._save_page(page, "main", "blocked", now=NOW + timedelta(minutes=i))` for `i` in `range(12)`. Assert `main-blocked.html` exists, `sorted(p.name for p in (tmp_path / "li" / "saved").glob("main-blocked-*.html"))` has 10 entries, and the first is `main-blocked-20261230T180200Z.html`.
      - Extend `test_ensure_login_captcha_saves_page` (line 194): also assert `len(list((tmp_path / "li" / "saved").glob("main-blocked-*.html"))) == 1`.
    - In `README.md`, replace the last sentence of the `Pauses:` paragraph (`A captcha or checkpoint pause saves the page as ...`) with:
      `A captcha or checkpoint pause saves the page as /linkedin/<account>-blocked.html (on the server /opt/stacks/jobscout/linkedin/), with its URL on the first line, so you can check whether the block was real. LinkedIn loads an invisible reCAPTCHA on normal pages; that alone doesn't count as a captcha. A Recommended or Top applicant page that shows no job cards is saved as /linkedin/main-no-cards.html and listed as a run error. Every saved page is also kept in /linkedin/saved/ with the time in its name (the newest 10 per kind).`
  Done when: the pytest container command passes and `python3 -I _tools/links.py .` exits 0.
  Risk: `saved/` fills the disk if the pruning breaks. The cap is 10 files per kind, each up to about 2.5 MB.
  Escalate if: `profile_dir(account).parent` is not the folder that holds `main-blocked.html` in the existing tests.

- [x] 6. Close the plan and open the PR
  Files:
    - Modify: `docs/plans/15-jobscout-linkedin-false-captcha.md` (front matter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Set the front matter to `status: done` and tick every step. Run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR (repo-workflow skill). The body lists the user actions below. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing and `image` skipped.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## User actions (not executor steps)
- **Until the fix is deployed:** the pause ends at 17:00 PST on 2027-01-01. The next scheduled run with the current image will probably pause again for the same false alarm. That's harmless. To stop it, set `linkedin.enabled: false` in `/settings` until the deploy.
- **After the merge:** wait for the `image` job, redeploy the jobscout stack in Komodo. If main is still paused, press **Resume now** for main on `/linkedin` (this pause was a false alarm). Then run `docker exec -it jobscout python -m jobscout.app.cli smoke --linkedin` once. It also logs in the mock account.
- **Reading the smoke result:**
  - `recommended cards:` above 0 and `main: ok`: fixed.
  - `recommended cards: 0`: send `/opt/stacks/jobscout/linkedin/main-no-cards.html`. If it has job IDs but no `data-occludable-job-id`, the card selectors are stale (a new plan).
  - `main: paused (captcha shown)`: the newest file in `/opt/stacks/jobscout/linkedin/saved/` is the page. Check it for a visible reCAPTCHA iframe (no `size=invisible`) or a `bframe`.

## Out of scope
- Solving captchas, importing cookies, proxies, user agent, headed browser or virtual display, and stealth settings.
- The card and description selectors in `parse_cards` and `parse_description`.
- `last_error` texts, `pause()`, the 24 h pause length, daily caps, delays and the PIN flow.
- The mock account's lookup flow (`run_lookups`), apart from `_load` changes that it shares.
- The unmerged branch `agent/tailor-claims-check` and its tailoring commits.
