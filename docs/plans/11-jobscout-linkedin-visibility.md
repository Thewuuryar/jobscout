---
status: done
---
# 11. jobscout: LinkedIn login race, saved block pages, and account problems in the run summary
Goal: a login page that redirects to the feed while jobscout waits no longer fails the login, every captcha or checkpoint pause saves the page it saw, and a LinkedIn account that is paused or failed shows up as an error in the run summary.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-linkedin-visibility
Base: main (at or after `09738fa`, the plan 10 merge)
Previous: [10. jobscout: fixes from the first smoke run](10-jobscout-smoke-fixes.md) · Next: [12. jobscout: ICM restructure into numbered stage packages](12-jobscout-icm-restructure.md) · Index: [_index.md](_index.md)

## Context
- This file starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/11-jobscout-linkedin-visibility.md`. After that, edit and tick only the repo copy.
- Create the branch from `origin/main`, not from `agent/jobscout-smoke-fixes` (that branch is already merged as PR #6).

**What the user saw (2026-12-30, image built after the plan 10 merge):**
- Run 1 had status `error` with `linkedin_main: Page.fill: Timeout 30000ms exceeded ... waiting for locator("#username")`. Run 2 had status `ok` and `errors: []`, but its log has `linkedin main login failed: login form not found (TimeoutError); page saved to /linkedin/main-login-failed.html`.
- The saved `main-login-failed.html` has `<title>(10) Feed | LinkedIn`, and `detect_block()` returns `"ok"` for it. So the main account **was logged in**. `ensure_login` (`jobscout/sources/linkedin.py` 249–301) saw a page that looked like a login page, `fill` waited 30 s for the email box, and by then the browser had reached the feed. `detect_block` itself is correct. Don't change it.
- `smoke --linkedin` later printed `main: paused (captcha shown)`. A pause saves no page, so nobody can tell if that captcha was real. That's why step 3 exists.
- The saved `mock-login-failed.html` is a sign-in page with a real reCAPTCHA iframe. That's LinkedIn blocking the account, not a bug. The tool never solves captchas (README `## LinkedIn`). Don't add anything that does.
- Login failures never reached the run summary: `ensure_login` returns False, `collect_main` returns `[]` (line 524–525) and `run_lookups` returns `found` (672–673), and neither raises. `runner.main` only marks a run `error` when `summary["errors"]` is not empty (`runner.py` 185).
- The `jobspy.linkedin ... 429 (blocked: use a proxy)` lines come from the user's **saved** settings. They still list `linkedin` in `sources.jobspy_sites`. Plan 10 already changed the defaults to `[indeed]`, but defaults are written only on first start (settings live in the `kv` table). **Decision:** turn off JobSpy's LinkedIn by editing `/settings` (a user action below). No code change. Rejected: throttling JobSpy's LinkedIn (slow and still blocked), and a proxy (paid).

**Decisions (user chose the recommended options):**
1. **Login race:** when filling the login form fails, check the page again with `detect_block`. If it is no longer a login page, go back to the top of the existing loop (at most 4 passes) instead of failing. Rejected: an extra `wait_for_load_state` after `goto`. `goto` already waits for `load`, the redirect happens after that, and `NetPage` and `LookupPage` in the tests have no such method.
2. **Evidence on pause:** a captcha or checkpoint pause saves the page as `<account>-blocked.html` next to the profiles. Every saved page starts with an HTML comment holding the URL.
3. **Run summary:** after the LinkedIn steps, add one error line per account that is enabled, has credentials, is not `ok` and has a `last_error`. A paused account therefore makes the run `error` until the pause ends. That's intended: the Jobs page shows the errors (`jobscout/web/templates/jobs.html` line 20).
   - A never-used account keeps `DEFAULT_STATE` (`needs_login` with `last_error: None`, linkedin.py 50–57), so it's not reported.

**Tests and conventions:**
- Tests never open a browser. Copy the fakes in `tests/test_linkedin.py`: `FakePage` (76), `FakeLocator` (112), `NetPage` (273), `LookupPage` (583), `main_env` (308), `setup_env` from `tests/test_runner.py` (12). Extend them; don't replace them.
- Run the tests in a container (system `python3` has no pytest):
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`
  I found no dagu DAG for this repo, but I couldn't list the dagu server (no `curl` in this sandbox). If a jobscout test DAG exists, use it.
- CI is `.github/workflows/test.yml`: `pytest` on every push, `image` only on `main`.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/11-jobscout-linkedin-visibility.md`. Index: `sh scripts/plan-index.sh` and `--check`.

## Steps
- [x] 1. Copy the plan into the repo
  Files:
    - Create: `docs/plans/11-jobscout-linkedin-visibility.md` (copy of this file, frontmatter `status: in-progress`)
    - Modify: `docs/plans/10-jobscout-smoke-fixes.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Copy the file.
    - In plan 10, replace `Next: none` with `Next: [11. jobscout: LinkedIn login race, saved block pages, and account problems in the run summary](11-jobscout-linkedin-visibility.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` exits 0 and `sh scripts/plan-index.sh --lint docs/plans/11-jobscout-linkedin-visibility.md` exits 0.
  Risk: none.
  Escalate if: `git log -1 origin/main` is not at or after `09738fa`, or `docs/plans/11-*.md` already exists.

- [x] 2. Don't fail the login when the page moved on to the feed
  Files:
    - Modify: `jobscout/sources/linkedin.py` (`ensure_login`, the `except` at lines 271–273)
    - Modify: `tests/conftest.py` (`_temp_db` fixture)
    - Test: `tests/test_linkedin.py` (new test after `test_ensure_login_form_missing_saves_page`, line 158)
  Change:
    - In `ensure_login`, change the `except` block after the three login `fill`/`click` lines to:
      ```python
      except Exception as e:
          if detect_block(page.content(), page.url) != "login":
              continue  # the page moved on (e.g. redirected to the feed) while we waited; check it again
          path = _save_page(page, account)
          return _fail(conn, account, f"login form not found ({type(e).__name__}); page saved to {path}")
      ```
      Don't change the PIN `except` block or the loop count.
    - In `tests/conftest.py`, add `monkeypatch.setenv("JOBSCOUT_LINKEDIN_DIR", str(tmp_path / "li"))` to `_temp_db`. Then no test can write into `/linkedin` (step 3 writes pages on every pause).
    - Add `test_ensure_login_redirect_during_fill`:
      - Set the env vars `LINKEDIN_MAIN_EMAIL=me@example.com` and `LINKEDIN_MAIN_PASSWORD=pw`.
      - Build `page = FakePage([("https://www.linkedin.com/uas/login", html("login_2026.html")), (FEED, html("recommended.html"))])`.
      - Set `page.locator` to return a `FakeLocator` subclass whose `fill` sets `self.page.i = 1`, calls `self.page._show()`, then raises `TimeoutError("redirected")`.
      - Assert `ensure_login(page, "main", conn, sleep=lambda s: None)` is True.
      - Assert the state is `ok`.
      - Assert `tmp_path / "li" / "main-login-failed.html"` does not exist.
  Done when: the pytest container command passes, including the new test and the unchanged `test_ensure_login_form_missing_saves_page`.
  Risk: a test that expected a fill error to fail on a non-login page now loops instead.
  Escalate if: any existing test fails because of the new `continue`.

- [x] 3. Save the page on every captcha or checkpoint pause
  Files:
    - Modify: `jobscout/sources/linkedin.py` (`_save_page` 238–246, `ensure_login` captcha branch 260–262 and checkpoint branch 277–279, `_load` 468–472)
    - Test: `tests/test_linkedin.py`
    - Modify: `README.md` (`## LinkedIn`, the paragraph that starts `Pauses:`)
  Change:
    - Change `_save_page(page, account)` to `_save_page(page, account, kind="login-failed")`:
      - The path is `profile_dir(account).parent / f"{account}-{kind}.html"`.
      - Call `path.parent.mkdir(parents=True, exist_ok=True)` before writing.
      - Write `f"<!-- url: {page.url} -->\n" + page.content()`.
      - Keep the existing `try`/`except` that logs and returns `None`.
    - Call `_save_page(page, account, "blocked")` right before each of these `pause(...)` calls:
      - `ensure_login`'s captcha branch and its `"checkpoint (no PIN box)"` branch;
      - `_load`'s `"captcha shown"` and `"unexpected checkpoint"` branches.
      Don't save on the `"second HTTP 429"` pause.
    - Add `test_ensure_login_captcha_saves_page`:
      - Use `page = FakePage([(FEED, html("captcha.html"))])`.
      - Assert `ensure_login` returns False and the state is `paused`.
      - Assert `(tmp_path / "li" / "main-blocked.html").read_text().startswith("<!-- url: https://www.linkedin.com/feed/ -->")`.
    - In `test_run_lookups_captcha_pauses_and_keeps_queue` (line 685), add `assert (tmp_path / "li" / "mock-blocked.html").exists()`.
    - In `README.md`, at the end of the `Pauses:` paragraph, add: `A captcha or checkpoint pause saves the page as /linkedin/<account>-blocked.html (on the server /opt/stacks/jobscout/linkedin/), with its URL on the first line, so you can check whether the block was real.`
  Done when:
    - The pytest container command passes.
    - `grep -c '_save_page(page, account, "blocked")' jobscout/sources/linkedin.py` prints 4.
  Risk: `captcha.html` at the feed URL is not detected as `captcha`. If so, use the URL `https://www.linkedin.com/checkpoint/challenge/abc` in the test and in the assert.
  Escalate if: a test writes a file outside `tmp_path`, or a smoke test in `tests/test_smoke_linkedin.py` asserts the exact content of a saved page.

- [x] 4. Report LinkedIn account problems in the run summary
  Files:
    - Modify: `jobscout/sources/linkedin.py` (new function after `can_act`, line 119)
    - Modify: `jobscout/runner.py` (`main`, after line 167)
    - Test: `tests/test_linkedin.py` (near `test_runner_main_records_linkedin_error`, line 495)
    - Modify: `README.md` (`## LinkedIn`)
  Change:
    - Add to `linkedin.py`:
      ```python
      def account_problems(conn, settings) -> list[str]:
          """One summary error per enabled account with credentials whose last attempt failed."""
          if not settings.linkedin.enabled:
              return []
          out = []
          for account in ACCOUNTS:
              email, password = _creds(account)
              state = get_state(conn, account)
              if email and password and state["state"] != "ok" and state["last_error"]:
                  out.append(f"linkedin_{account}: {state['state']} ({state['last_error']})")
          return out
      ```
    - In `runner.main`, right after `jobs.extend(collect_linkedin(conn, settings, errors, info))`, add:
      ```python
      from jobscout.sources import linkedin as li_src
      errors.extend(li_src.account_problems(conn, settings))
      ```
      It must come before `summary = run(conn, settings, jobs, errors)`. `run` copies `errors` into the summary.
    - Add `test_runner_main_reports_linkedin_account_problem`:
      - Use `conn = setup_env(monkeypatch, tmp_path)`. Set `LINKEDIN_MAIN_EMAIL` and `LINKEDIN_MAIN_PASSWORD` to `x`, and `delenv` both `LINKEDIN_MOCK_*` vars with `raising=False`.
      - Build `cfg = Settings()` with `cfg.linkedin.enabled = True`.
      - Assert `linkedin.account_problems(conn, cfg) == []`, because the fresh state has no `last_error`.
      - Call `linkedin.pause(conn, "main", "captcha shown")`, then `conn.close()`.
      - Monkeypatch:
        - `runner.settings_mod.load_settings` to `lambda conn: cfg`;
        - `runner.collect` to `lambda settings, errors: []`;
        - `linkedin.collect_main` to `lambda *a, **k: []`;
        - `linkedin.run_lookups` to `lambda *a, **k: 0`.
      - Run `runner.main()`. Read the `runs` row.
      - Assert `status == "error"` and `summary["errors"] == ["linkedin_main: paused (captcha shown)"]`.
    - In `README.md`, `## LinkedIn`, after the `Pauses:` paragraph, add: `A run lists every enabled LinkedIn account that is paused or failed to log in as an error (for example linkedin_main: paused (captcha shown)), so the run shows as error until the account is ok again.`
  Done when: the pytest container command passes, including `test_runner_main_calls_lookups_and_records_error`. That test still expects `errors == []` with LinkedIn off.
  Risk: `runner` doesn't expose `settings_mod`, or `Settings().linkedin` isn't writable. `main_env` (line 308) shows that it is.
  Escalate if: making the run `error` breaks a Telegram or web test that expects `ok` with LinkedIn enabled.

- [x] 5. Close the plan and open the PR
  Files:
    - Modify: `docs/plans/11-jobscout-linkedin-visibility.md` (frontmatter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Set the frontmatter to `status: done` and tick every step. Run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR (repo-workflow skill). Its body lists the user actions below. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing and `image` skipped.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## User actions (not executor steps)
- **Now, no code needed:** in `/settings`, set `sources.jobspy_sites: [indeed]` and save. This stops the JobSpy LinkedIn 429s. LinkedIn jobs then come only from the logged-in main account.
- **For 24 h:** leave both accounts alone. Don't press **Resume now** and don't run `smoke --linkedin`. The mock captcha is real.
- **After the merge:** wait for the `image` job, redeploy the jobscout stack in Komodo, then run `docker exec -it jobscout python -m jobscout.cli smoke --linkedin` once. If an account pauses again, look at `/opt/stacks/jobscout/linkedin/<account>-blocked.html`. Its first line holds the URL.
- If mock keeps hitting the captcha, log in to the mock account by hand in a normal browser to clear it. jobscout still can't solve it, because it uses its own browser profile.

## Out of scope
- `detect_block` and its regexes (they're correct for both saved pages).
- Solving captchas, importing cookies, proxies, and JobSpy throttling.
- The JobSpy defaults (already `[indeed]` since plan 10) and `google_search_term` in `jobscout/sources/jobspy_src.py`.
- The PIN flow, daily caps and delays in `linkedin.py`.
- The deploy guide `/home/openchamber/.opencode/plan/guide-jobscout-deploy.md`.
