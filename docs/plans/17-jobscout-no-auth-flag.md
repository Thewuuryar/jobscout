---
status: done
---
# 17. jobscout: a testing flag that turns the web login off, with a banner on every page
Goal: setting `JOBSCOUT_NO_AUTH=1` turns off the web login (HTTP basic auth, `APP_PASSWORD`) while the user tests, and every page shows a red banner while it is off. Without the flag, the login works exactly as it does today.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-no-auth-flag
Base: origin/main (at or after `1b51f4a`, the plan 16 merge)
Previous: [16. jobscout: transparent scoring, a query tester, verdicts with reasons, and suggested adjustments](16-jobscout-score-transparency.md) · Next: [18. jobscout: LinkedIn main reads the new job lists and its own search](18-jobscout-linkedin-search-results.md) · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts as `/home/openchamber/.opencode/plan/plan-no-auth-flag.md`. Step 1 copies it to `docs/plans/17-jobscout-no-auth-flag.md`. After that, edit and tick only the repo copy.
- Create the branch from `origin/main`, **not** from the current checkout `agent/jobscout-score-transparency` (its PR #14 is merged).

**How auth works today (verified in code):**
- `jobscout/app/web/app.py` lines 51–64: `basic = HTTPBasic(auto_error=False)` and `require_auth(creds)`. It compares the given password with env `APP_PASSWORD` using `secrets.compare_digest` and ignores the username. It raises 401 with `WWW-Authenticate: Basic` when the password is wrong or `APP_PASSWORD` is empty. An empty `APP_PASSWORD` locks everyone out.
- Line 86: `protected = APIRouter(dependencies=[Depends(require_auth)])`. Every route except `GET /healthz` (line 99) is on `protected`.
- Lines 31–49: template globals `linkedin_banner` and `ai_on`. `templates/base.html` lines 17–22 show the LinkedIn banner (`background: #fde68a`) and the AI-off banner (`background: #e5e7eb`) under the nav. Every page template except `_job_row.html` (an htmx fragment) extends `base.html`.
- `lifespan` (line 67) runs at startup. `app.py` already has `log = logging.getLogger(__name__)` (line 29) and imports `os`.
- About 20 tests assert 401 without credentials (for example `tests/test_db.py::test_auth`, line 94). They must keep passing unchanged.

**Decisions from the chat:**
1. **Opt-in flag, no expiry.** Login is off only when env `JOBSCOUT_NO_AUTH` is exactly `1`. Any other value, or the variable missing, keeps the login on. Reason: the default stays secure, and turning the login back on means deleting one line in `.env`. The user turned down an expiry date (`JOBSCOUT_NO_AUTH_UNTIL`).
2. **The flag wins over `APP_PASSWORD`.** With the flag set, no credentials are checked, even when `APP_PASSWORD` is empty. Without the flag, the empty-password lockout stays.
3. **A red banner on every page** while the flag is set: `Login is off (JOBSCOUT_NO_AUTH=1). Remove it from .env and restart before real use.` Style: `background: #fca5a5; padding: 0.5em`. It goes first, above the LinkedIn and AI-off banners.
4. **A warning in the log at startup** while the flag is set: `JOBSCOUT_NO_AUTH=1: web login is off`.
5. **The flag is not added to `settings.ENV_VARS`.** The settings page would show it as "missing" in normal use, which looks like a problem. `.env.example` gets it as a comment line only, so copying the example never turns the login off.
- **Rejected:** treating an empty `APP_PASSWORD` as "no login", because a forgotten or mistyped password would quietly open the app. Removing auth completely, because the NPM `lan` access list would be the only protection and putting it back is harder. An expiry date (the user chose no expiry). A code step that deletes the flag (not requested; the user turns it off in `.env`).

**Tests and conventions:**
- Tests never touch the network. `tests/conftest.py` sets `JOBSCOUT_NO_SCHEDULER=1` and points `JOBSCOUT_DB` at a temp file, so `with TestClient(app):` (which runs `lifespan`) is safe. Reuse `AUTH` and `setup_env` from `tests/test_runner.py` (lines 11–17; import with `from test_runner import AUTH, setup_env`, as `tests/test_escalate.py` does).
- `PYTEST <files>` in this plan means:
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q <files>"`
  With no files it runs the whole suite. I couldn't check for a jobscout dagu DAG (the server answered 401 in earlier plans). If one exists, use it instead.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/17-jobscout-no-auth-flag.md`. Index: `sh scripts/plan-index.sh`, check with `--check`. Link check: `python3 -I _tools/links.py .`

## Steps
- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/17-jobscout-no-auth-flag.md` (copy of this file, front matter `status: in-progress`)
    - Modify: `docs/plans/16-jobscout-score-transparency.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - `git fetch origin && git switch -c agent/jobscout-no-auth-flag origin/main`.
    - Copy the file. In plan 16, replace `Next: none` with `Next: [17. jobscout: a testing flag that turns the web login off, with a banner on every page](17-jobscout-no-auth-flag.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` and `sh scripts/plan-index.sh --lint docs/plans/17-jobscout-no-auth-flag.md` both exit 0.
  Risk: none.
  Escalate if: `origin/main` is not at or after `1b51f4a`, or `docs/plans/17-*.md` already exists.

- [x] 2. Add the flag, the banner and the startup warning
  Files:
    - Modify: `jobscout/app/web/app.py` (template globals near line 49, `require_auth` lines 54–64, `lifespan` line 67)
    - Modify: `jobscout/app/web/templates/base.html` (before the `linkedin_banner` loop, line 17)
    - Create: `tests/test_no_auth.py`
  Change:
    - In `app.py`, after `templates.env.globals["ai_on"] = _ai_on`, add:
      ```python
      def auth_off():
          """True only when JOBSCOUT_NO_AUTH is exactly "1" (testing only)."""
          return os.environ.get("JOBSCOUT_NO_AUTH") == "1"


      templates.env.globals["auth_off"] = auth_off
      ```
    - First line of `require_auth`'s body: `if auth_off(): return`. Leave the rest of the function unchanged.
    - First lines of `lifespan`'s body, before `started = ...`: `if auth_off(): log.warning("JOBSCOUT_NO_AUTH=1: web login is off")`.
    - In `base.html`, right after `</nav>` and before `{% for line in linkedin_banner() %}`:
      ```html
      {% if auth_off() %}
      <p class="banner" style="background: #fca5a5; padding: 0.5em">Login is off (JOBSCOUT_NO_AUTH=1). Remove it from .env and restart before real use.</p>
      {% endif %}
      ```
    - `tests/test_no_auth.py`, each test using `setup_env(monkeypatch, tmp_path)` (which sets `APP_PASSWORD=x`):
      - `test_flag_turns_login_off`: set `JOBSCOUT_NO_AUTH=1`; `GET /` with no credentials is 200 and its text contains `Login is off`; `GET /settings` with no credentials is 200.
      - `test_flag_works_with_empty_password`: set `APP_PASSWORD` to `""` and `JOBSCOUT_NO_AUTH=1`; `GET /` with no credentials is 200.
      - `test_other_values_keep_login` (parametrize `"0"`, `"true"`, `"yes"`, `""`, `" 1"`): `GET /` with no credentials is 401.
      - `test_no_banner_without_flag`: `monkeypatch.delenv("JOBSCOUT_NO_AUTH", raising=False)`; `GET /` with `auth=AUTH` is 200 and its text does not contain `Login is off`.
      - `test_startup_warning`: set `JOBSCOUT_NO_AUTH=1`; inside `caplog.at_level("WARNING")`, enter `with TestClient(app):`; assert `JOBSCOUT_NO_AUTH=1: web login is off` is in `caplog.text`.
  Done when: `PYTEST tests/test_no_auth.py tests/test_db.py tests/test_runner.py tests/test_settings.py` passes with no existing test edited.
  Risk: an existing test leaves `JOBSCOUT_NO_AUTH` set. It can't, because nothing sets it today and the new tests use `monkeypatch`.
  Escalate if: any existing 401 test fails, or a page that extends `base.html` returns 500 with the flag set.

- [x] 3. Document the flag
  Files:
    - Modify: `.env.example` (add at the end)
    - Modify: `README.md` (`## Environment variables`, line 15)
    - Modify: `jobscout/app/CONTEXT.md` (the `jobscout/app/web/app.py` bullet, line 15)
  Change:
    - `.env.example`: add the last line `# JOBSCOUT_NO_AUTH=1  testing only: turns the web login off`. Keep it commented.
    - `README.md`: after the paragraph under `## Environment variables`, add: `For testing only, JOBSCOUT_NO_AUTH=1 turns the web login off (only the exact value 1 works). Every page then shows a red "Login is off" banner and the log shows a warning at startup. Delete the line and restart the container before real use.` Put `JOBSCOUT_NO_AUTH=1` in a code span.
    - `app/CONTEXT.md` bullet for `jobscout/app/web/app.py`: append `. Every route except /healthz needs APP_PASSWORD unless JOBSCOUT_NO_AUTH is exactly 1 (auth_off(); base.html then shows a red banner)`, with the names in code spans.
  Done when: `python3 -I _tools/links.py .` exits 0 and `PYTEST tests/test_docs_links.py` passes.
  Risk: none; plain text and code spans only, no new links.
  Escalate if: `tests/test_docs_links.py` checks CONTEXT.md content that the new text breaks.

- [x] 4. Close the plan and open the PR
  Files:
    - Modify: `docs/plans/17-jobscout-no-auth-flag.md` (front matter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Run the whole suite once with `PYTEST` (no files). Set the front matter to `status: done`, tick every step, run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR (repo-workflow skill). The body lists the user actions below. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## Out of scope
- The LinkedIn login (`linkedin.ensure_login`, the PIN flow) and the `LINKEDIN_*` variables.
- `settings.ENV_VARS` and the settings page env list (decision 5).
- `docs/plans/00-jobscout-design.md` (a reference; the default auth it describes doesn't change).
- The NPM proxy and its `lan` access list.
- Any change to how `APP_PASSWORD` is checked when the flag is not set.

## User actions (not executor steps)
- **To test without login:** after the merge and redeploy, add `JOBSCOUT_NO_AUTH=1` to the jobscout stack's `.env` in Komodo and restart. The red banner confirms it is off.
- **Before real use:** delete that line and restart. The banner disappears and the browser asks for the password again.
