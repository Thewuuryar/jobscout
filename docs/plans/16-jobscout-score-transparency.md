---
status: done
---
# 16. jobscout: transparent scoring, a query tester, verdicts with reasons, and suggested adjustments
Goal: every scored job shows how it was scored (the query sent, the model's raw output, each group rule); the person can reject a job or mark it as a match with a written reason; the person can edit the scoring settings and model query and test them on saved jobs before saving; and an Analyze page uses verdicts, labels and status changes to suggest changes (algorithm first, one LLM call on request); and a global AI switch falls back to code-only matching and code-only tailoring, with code-only matching tuned against the person's signals and, on request, the AI's groups.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-score-transparency
Base: origin/main (at or after `f812e47`, the plan 15 merge)
Previous: [15. jobscout: LinkedIn false captcha, wait for job cards, and keep every saved page](15-jobscout-linkedin-false-captcha.md) · Next: [17. jobscout: a testing flag that turns the web login off, with a banner on every page](17-jobscout-no-auth-flag.md) · Index: [_index.md](_index.md)

## Context
- **Where this file lives:** it starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/16-jobscout-score-transparency.md`. After that, edit and tick only the repo copy.
- Create the branch from `origin/main`, **not** from the current checkout `agent/jobscout-linkedin-false-captcha` (its PR #13 is merged).

**How scoring works today (verified in code):**
- `jobscout/app/runner.py` `_score_rows` (line 180): per job `score.code_score` -> `decide.run` -> `score.group`, then `UPDATE jobs SET grp, review_reason, score_json, decision_json`. `rescore` (line 244) rescores every job with `score_json` or `grp='unscored'` except status `applied`/`rejected`.
- `decide.run(job, code, settings, client=None)` (`jobscout/s02_score/decide.py` line 167) POSTs `{model, state, questions}` to `{LITELLM_BASE_URL}/v1/systemone` and returns `{question: {value, confidence}}` or `None`. The raw reply and the questions are thrown away. Question texts and criteria are constants in code (`build_questions` line 35, `FIT_CRITERIA`, `SENIORITY_CRITERIA`, `STATE_MAX_CHARS`, lines 15–23).
- `score.group(code, decision, settings)` (`jobscout/s02_score/score.py` line 40) returns `(grp, review_reason)`; the deciding rule is not recorded.
- `POST /jobs/{id}/ask` (`jobscout/app/web/app.py` line 297) calls `decide.escalate` (chat model) for `review` jobs.
- `POST /jobs/{id}/status` (app.py line 238) sets `jobs.status` only. Statuses: `new, shortlisted, tailored, applied, interview, rejected, ghosted, skipped` (`STATUSES`, line 72). Status `rejected` means the employer rejected you.
- Labels are files in `/data/labeled/<id>.json` written by `cli label` (`JOBSCOUT_LABELED`). `cli eval` reruns `score.group` on stored code and decision.
- Settings are YAML text in kv `settings_yaml`; `settings.save_settings` validates and writes only when there are no errors. `Settings` uses `extra="forbid"`, and every field has a default.

**Decisions from the chat:**
1. **"Global query" = everything that affects score.** The model question texts and criteria become a `Query` model held in `Settings` as `query: Query = Query()`. Cutoffs, skills, `seniority_allowed` and the query are all edited in one settings YAML in the tester. Reason: one YAML, one validate/save path. An old saved `settings_yaml` without `query:` still validates with the defaults, so existing databases and `tests/test_settings.py::test_defaults_validate` (`load_settings(conn) == Settings()`) keep working. The tester shows the default `query:` block for old databases that lack it (step 13).
2. **Placeholders use `str.replace`, not `str.format`.** `{held}` in `fit_instructions` and `{skill}` in `must_have_instructions`. A stray brace in user text then can't crash scoring, so `Query` needs no validators.
3. **Store a trace per scored job** in `jobs.trace_json`: `{"scored_at", "steps", "call"}`. `steps` are the group rule steps (their details hold the numbers, for example `coverage 80% >= 75%`); `call` is the query sent, the raw reply and any error. Jobs scored before this plan show rule steps recomputed with the current settings, labeled as such.
4. **Verdicts with a reason, and they move the job.** On a job's page the person types a reason and presses **Reject** or **Mark as match**. This stores `jobs.verdict` (`reject` or `match`), `verdict_reason` and `verdict_at`, and sets `grp` to `skip` or `match`. The status is not changed (status `rejected` means the employer said no; a verdict is the person's own judgment). A reason is required because the LLM step uses it. **Rescore all skips jobs with a verdict** so it can't undo them. **Clear verdict** removes it and regroups the job from its stored score with the current settings (no model call; a job with no stored score becomes `unscored`). Reason: the user chose "Also move the job".
5. **Test against any saved jobs, never writes.** The tester picks jobs by id list, by group, or "jobs you marked" (with a verdict), capped at 20, and shows saved group, your verdict and new group side by side. A checkbox "Call the model" is **off by default**: a test then reuses each job's stored `decision_json` and makes no model calls. Tick it to send the edited query to the model.
6. **Analyze: algorithm first, one LLM call on request.** Signals, strongest first, one per job: a verdict (`match` expects `match`; `reject` expects `skip`); a label file (expects that label); a status (`shortlisted`, `tailored`, `applied`, `interview` expect `match` or `reach`; `skipped` expects `skip`; `rejected`, `ghosted` and `new` are ignored). The algorithm regroups each job from its stored code and decision with `score.trace_group` and searches the cutoffs and `seniority_allowed` for changes that fix more jobs than they break (no model calls). **Ask LLM for changes** sends one call with the mismatched jobs, their reasons, the current scoring settings and the algorithm's suggestions. It returns a review of each algorithm suggestion and its own proposed changes. The code checks each LLM change (allowed path, valid settings) and re-scores it with the algorithm when it touches cutoffs or `seniority_allowed`. Nothing is applied automatically: every suggestion has **Try in tester**.
7. **Every new LLM call is manual or optional (user request).** Nothing added by this plan calls a model unless the person presses a button or ticks a box: the job page `Ask the model` button, the tester's `Call the model` checkbox (default off) and `Ask LLM for changes` on the Analyze page (step 16). Analyze, the trace view and verdicts never call a model. While AI is on, the scheduled and manual scoring runs keep calling the decision model once per new job, as today; decision 10 adds the switch that turns every call off.
8. **`Ask the model` on every job.** The existing `POST /jobs/{id}/ask` (escalation chat model) loses its review-only check, and its button shows on every job page as `Ask the model`. A job with a verdict keeps its group and verdict; the model's answers, note and trace are stored, and the group is only changed when there is no verdict.
9. **Accepted trade-off:** "Try in tester" rewrites the settings YAML with `yaml.safe_dump`, which drops comments in that textarea.
10. **Global AI switch (user request).** `ai_enabled: bool = True` in the settings YAML (the user chose the YAML over a separate kv row). The nav button **Turn AI off** / **Turn AI on** changes only that one line with a text edit, so the rest of the YAML and its comments stay. With AI off nothing calls a model: scoring runs, Rescore all and Score selected group by code only; Ask the model, Rewrite with LLM, the tester's Call the model, Score selected with AI and Ask LLM for changes are disabled on the page and refused by the server; `cli seed-skills` and `cli import-profile` exit 1. Tailoring keeps the code-picked resume and **Approve as is (no LLM)**, which already exist. Collection and Telegram use no model and don't change. It is on by default, so nothing changes after the deploy.
11. **Code-only grouping has its own settings.** A `code_only:` block (`match_min`, `reach_min`, `reach_max_years_short`, `title_skip_words`) used by `score.trace_group_code`: blockers, title skip-words, then match and reach with the code-only cutoffs. It never gives `review` or `unscored`. Reason: the model rules don't run in code-only mode, so tuning code-only must not change AI scoring. Code-only scoring keeps the stored `decision_json`, so any job the AI scored can still be regrouped by AI rules or used for training without a new column. The trace records `mode` (`ai` or `code`), and a job page shows the group the other mode gives.
12. **Score selected jobs with code or AI.** Checkboxes on the Jobs list with **Score selected with code** (no limit, instant) and **Score selected with AI** (at most 20, runs inside the request). In every scoring path, a job with a verdict gets new scores and a new trace but keeps its group.
13. **The AI is a teacher for code-only, not the truth.** Analyze gets a mode **Tune code-only scoring** that regroups with `trace_group_code` and searches the `code_only` cutoffs and title skip-words (words common in titles the AI skipped but code matched, each with fixed and broken counts). The AI's groups are an opt-in signal (`Also learn from the AI's groups`) with the lowest priority, below verdicts, labels and status, because copying the AI also copies its mistakes. The page shows agreement per signal source, so the person sees how close code-only is to the AI. Code only learns what code can see (title words, skills, years, cutoffs), so agreement levels off; that is the signal that code-only is as good as it gets.
- **Rejected or left out:**
  - A `scoring.use_model` setting (replaced by the global AI switch, decision 10).
  - A machine-learning classifier for code-only scoring: it needs a new dependency, works badly with this little data, and hides its reasons.
  - A `scored_by` column (the trace `mode` and the kept `decision_json` cover it), and scoring code-only jobs with AI automatically when AI is turned back on (the person uses Score selected with AI or Rescore all).
  - A separate `query_yaml` kv key and defaults file (Decision 1 makes it unnecessary).
  - One LLM call per mismatch (the earlier "Verify with LLM"). One call that sees all reasons at once can spot patterns and costs one call.
  - A settings snapshot inside the trace, a `kind` classification of mismatches, the algorithm searching `skills.*.held` (it needs `code_score` recomputation and overfits; the LLM may still propose skill changes, which are checked in the tester), changing `decide.run`'s return type (tests monkeypatch it; it gets an optional `trace` dict instead), verdict buttons on the job list rows or in Telegram, moving labels into the database, applying suggestions automatically, and editing `decide.ESCALATION_SYSTEM`.

**Tests and conventions:**
- Tests never touch the network. Reuse: `AUTH`, `setup_env`, `add_job` (`tests/test_runner.py` lines 11–32; import with `from test_runner import AUTH, add_job, setup_env` as `tests/test_escalate.py` does); `FakeClient`, `GOOD`, `review_job` (`tests/test_escalate.py` lines 17–53); `client(handler)`, `ok_handler`, `settings()`, `job()`, `add_unscored`, `good` (`tests/test_decide.py` lines 21–48, 133, 148); `ans`, `good_decision`, `settings` (`tests/test_score.py` lines 5–30). `tests/conftest.py` points `JOBSCOUT_DB` at a temp file. Monkeypatch `llm.chat_client` as `tests/test_escalate.py` line 73 does.
- Existing `decide.run` fakes take `*a, **kw`, except `tests/test_linkedin.py` line 604 (`lambda job, code, settings: None`), which step 6 fixes.
- `PYTEST <files>` in this plan means:
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q <files>"`
  With no files it runs the whole suite. The dagu server answered 401 when listed, so I couldn't check for a jobscout DAG. If one exists, use it instead.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/16-jobscout-score-transparency.md`. Index: `sh scripts/plan-index.sh`, check with `--check`. Link check: `python3 -I _tools/links.py .`
- Web pages are plain HTML with htmx (`base.html` loads it); copy the style of `job_detail.html` and `yaml_editor.html`. Routes go on the `protected` router in `jobscout/app/web/app.py`. `app.py` already imports `json`, `datetime`, `timezone`, `db`, `settings`, `decide`, `score`; it does not import `yaml` (add `import yaml` where a step needs it).
- The import rule (AGENTS.md): `s02_score` imports only `jobscout._shared` and earlier stages. New code in `s02_score/` must not import `jobscout.app`.

## Steps
- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/16-jobscout-score-transparency.md` (copy of this file, front matter `status: in-progress`)
    - Modify: `docs/plans/15-jobscout-linkedin-false-captcha.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - `git fetch origin && git switch -c agent/jobscout-score-transparency origin/main`.
    - Copy the file. In plan 15, replace `Next: none` with `Next: [16. jobscout: transparent scoring, a query tester, verdicts with reasons, and suggested adjustments](16-jobscout-score-transparency.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` and `sh scripts/plan-index.sh --lint docs/plans/16-jobscout-score-transparency.md` both exit 0.
  Risk: none.
  Escalate if: `origin/main` is not at or after `f812e47`, or `docs/plans/16-*.md` already exists.

- [x] 2. Add the trace and verdict columns
  Files:
    - Modify: `jobscout/_shared/schema.sql` (jobs table, after `llm_note TEXT`)
    - Modify: `jobscout/_shared/db.py` (`_migrate`)
    - Test: `tests/test_db.py`
  Change:
    - In `schema.sql` change `llm_note TEXT` to `llm_note TEXT,` and add, as the last columns: `trace_json TEXT, verdict TEXT, verdict_reason TEXT, verdict_at TEXT`.
    - Rewrite `_migrate` so each fix runs on its own and it no longer returns early:
      ```python
      cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
      if "collector" not in cols:
          <the existing ALTER + UPDATE block, unchanged>
      for col in ("trace_json", "verdict", "verdict_reason", "verdict_at"):
          if col not in cols:
              conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
      conn.commit()
      ```
    - Tests in `tests/test_db.py`: extend the existing `OLD_JOBS` migration test to assert the four new columns exist after `db.connect(path)` and that a second connect works. Add `test_migrate_db_with_collector`: create the jobs table from `OLD_JOBS` with `collector TEXT` added (every current production DB looks like this), connect, assert the four columns exist. Add `test_new_db_has_new_columns`.
  Done when: `PYTEST tests/test_db.py` passes.
  Risk: current production DBs already have `collector`; the old early `return` would have skipped the new columns. `test_migrate_db_with_collector` covers it.
  Escalate if: an existing test lists the jobs columns exactly and fails.

- [x] 3. Record which group rule decided: `score.trace_group`
  Files:
    - Modify: `jobscout/s02_score/score.py` (`group`, line 40)
    - Test: `tests/test_score.py`
  Change:
    - Add `trace_group(code, decision, settings) -> tuple[str, str | None, list[dict]]` that walks the same checks in the same order as today's `group` and returns `(grp, review_reason, steps)`. Each step is `{"rule": str, "outcome": str, "detail": str}`. `outcome` is `"pass"` when the check did not decide, or the group name (`skip`, `review`, `unscored`, `match`, `reach`) when it did. Steps stop at the deciding step, which is always the last one. Rule names and details, in order:
      1. `blockers`: skip when `code["blockers"]`; detail `"blockers: <comma list>"`; pass detail `"none"`.
      2. `decision`: `unscored` when `decision is None` (detail `"model call failed"`); pass detail `"model answered"`.
      3. `confidence`: `review` on the first answer below `cutoffs.confidence_min`; detail `"<question> confidence <x.xx> < <min>"` (the returned review reason stays `f"low confidence on {question}"` exactly as today); pass detail `"all answers >= <min>"`.
      4. `seniority`: skip when the value is not in `seniority_allowed`; detail `"<value> not in <allowed list>"`; pass detail `"<value> allowed"`, or `"not asked"` when absent.
      5. `clearance`, 6. `remote`, 7. `must_have` (one step for all of `must_have_1..3`), 8. `title`: same conditions as today; details like `"clearance_required 0.97 >= 0.5 and you have no clearance"`, `"remote_usa_ok 0.10 < 0.5"`, `"must_have_1 (CISSP, cert) 0.90 >= 0.5"`, `"title_relevant 0.10 < 0.5"`; pass detail `"not asked"` or the value.
      9. `match`: match when `coverage >= match_min` and `title_exact`; detail `"coverage 80% >= 75% and title exact"`; pass detail `"coverage 60% (needs >= 75%), title exact: False"`.
      10. `reach`: reach when `coverage >= reach_min` and `years_short <= reach_max_years_short`; pass detail `"coverage 40% < 50%"` or `"years short 4 > 2"`.
      11. If nothing decided: `{"rule": "fallthrough", "outcome": "skip", "detail": "no rule matched"}`.
    - Replace the body of `group` with `grp, reason, _ = trace_group(code, decision, settings); return grp, reason`. Behavior must not change.
    - Tests (use `settings`, `job`, `ans`, `good_decision` already in the file): one test per deciding rule asserting `steps[-1]["rule"]` and `steps[-1]["outcome"]`; one test that a `match` result has all outcomes `"pass"` except the last; one test that runs `trace_group(...)[:2] == score.group(...)` over the inputs of every existing `score.group` test.
  Done when: `PYTEST tests/test_score.py tests/test_eval.py tests/test_decide.py tests/test_escalate.py` passes with no existing test edited.
  Risk: a wrong order changes grouping. The equality test catches it.
  Escalate if: an existing `group` test fails after the refactor.

- [x] 4. Move the model query into settings as `Settings.query`
  Files:
    - Modify: `jobscout/_shared/settings.py` (new `Query` model after `Cutoffs`; `query` field on `Settings`)
    - Modify: `jobscout/_shared/defaults/settings.yaml` (new `query:` block at the end)
    - Modify: `jobscout/s02_score/decide.py` (remove lines 15–23; `build_state` 26, `build_questions` 35, `escalate` 123, `run` 167)
    - Test: `tests/test_decide.py`, `tests/test_settings.py`
  Change:
    - **First, before editing `decide.py`:** add `test_build_questions_unchanged` to `tests/test_decide.py`. It builds `remote = job(remote_type="remote", title="Wizard")` with `s = settings()` (4 missing skills, not an exact title, remote, so every question appears) and asserts `decide.build_questions(remote, score.code_score(remote, s)) == EXPECTED_QUESTIONS`, where `EXPECTED_QUESTIONS` is a literal dict in the test file. Get the literal by running the current code once in the container: `python -c "import json; from tests.test_decide import job, settings; from jobscout.s02_score import decide, score; r = job(remote_type='remote', title='Wizard'); print(json.dumps(decide.build_questions(r, score.code_score(r, settings())), indent=4))"` and paste the output (JSON `true/false/null` become Python `True/False/None`). Run `PYTEST tests/test_decide.py` and see it pass on the old code. This literal is the guard that the refactor does not change what the model is asked.
    - In `settings.py`:
      ```python
      class Query(Model):
          state_max_chars: int = 6000
          fit_instructions: str = "How well does a candidate with these skills fit this job: {held}"
          fit_criteria: list[str] = ["no fit", "stretch", "within reach", "strong match"]
          seniority_instructions: str = "What seniority level is this job?"
          seniority_criteria: dict[str, str] = {
              "junior": "entry level or under 3 years",
              "mid": "3 to 6 years",
              "senior": "senior individual contributor",
              "staff_principal": "staff, principal or architect",
              "manager": "people manager",
          }
          clearance_instructions: str = "The job requires a security clearance"
          remote_instructions: str = "A remote worker living anywhere in the USA may apply"
          must_have_instructions: str = "The posting treats {skill} as a hard requirement"
          title_instructions: str = (
              "This role is mainly systems, infrastructure, DevOps, SRE or platform engineering work"
          )
      ```
      Add `query: Query = Query()` to `Settings` after `banned_terms`.
    - `defaults/settings.yaml`: append a `query:` block with exactly these default values, and a comment line above it: `# What the decision model is asked for each job. {held} is replaced by the skills you hold, {skill} by a missing skill. Test changes on /score/test before saving.`
    - In `decide.py`: `from jobscout._shared.settings import Query`. `build_state(job, query=None)`: `query = query or Query()`, truncate to `query.state_max_chars`. `build_questions(job, code, query=None)`: `query = query or Query()`; same structure as today, with `fit.instructions = query.fit_instructions.replace("{held}", ", ".join(code["held"]))`, `fit.criteria = query.fit_criteria`, `seniority.instructions/criteria` from the query, `clearance_required.instructions = query.clearance_instructions`, `remote_usa_ok.instructions = query.remote_instructions`, `must_have_N.instructions = query.must_have_instructions.replace("{skill}", name)`, `title_relevant.instructions = query.title_instructions`. In `run`, use `build_state(job, settings.query)` and `build_questions(job, code, settings.query)`. In `escalate`, use `build_state(job, settings.query)`.
    - New tests: in `tests/test_decide.py`, `test_build_questions_uses_query` (a `Query(fit_instructions="Fit? {held}", fit_criteria=["no", "yes"], title_instructions="Is it ops?")` changes those fields; a stray `{x}` in `fit_instructions` is sent as is), `test_build_state_uses_query_limit` (`Query(state_max_chars=500)` gives length 500), `test_run_sends_settings_query` (a handler that records the body; `Settings(query=Query(clearance_instructions="CLR?"))` puts `CLR?` in `body["questions"]["clearance_required"]["instructions"]`). In `tests/test_settings.py`, `test_old_settings_without_query_still_load` (save the default YAML with the `query:` block removed; `load_settings(conn).query == settings.Query()`).
  Done when: `PYTEST tests/test_decide.py tests/test_settings.py tests/test_escalate.py tests/test_score.py` passes, including `test_build_questions_unchanged` and `test_defaults_validate` unchanged.
  Risk: the defaults YAML and `Query()` drift apart; `test_defaults_validate` catches it. Check `git grep -n "STATE_MAX_CHARS\|FIT_CRITERIA\|SENIORITY_CRITERIA"` prints nothing outside `decide.py` before removing them (checked: none today).
  Escalate if: `test_build_questions_unchanged` fails after the refactor and the difference is not a bug in your change.

- [x] 5. Add the AI switch and code-only grouping to settings and scoring
  Files:
    - Modify: `jobscout/_shared/settings.py` (new `CodeOnly` after `Cutoffs`; `ai_enabled` and `code_only` fields on `Settings`; new `set_ai_enabled` after `save_settings`)
    - Modify: `jobscout/_shared/defaults/settings.yaml` (new first line and a new `code_only:` block after `cutoffs:`)
    - Modify: `jobscout/s02_score/score.py` (new `trace_group_code` after `trace_group`)
    - Create: `tests/test_code_only.py`
  Change:
    - In `settings.py` add `import re` and:
      ```python
      class CodeOnly(Model):
          match_min: float = 0.75
          reach_min: float = 0.50
          reach_max_years_short: int = 2
          title_skip_words: list[str] = []
      ```
      In `Settings` add `ai_enabled: bool = True` as the first field and `code_only: CodeOnly = CodeOnly()` after `cutoffs`.
    - `set_ai_enabled(conn, on: bool) -> list[str]`: `text = settings_text(conn)`; `line = "ai_enabled: true"` or `"ai_enabled: false"`; `new, n = re.subn(r"(?m)^ai_enabled:.*$", line, text)`; when `n == 0`, `new = text.rstrip("\n") + "\n" + line + "\n"`; `return save_settings(conn, new)`. Every other line and comment stays.
    - `defaults/settings.yaml`: first lines `# false: no model calls. Jobs are grouped by code only (code_only: below) and tailoring uses the code-picked resume. The nav button changes this line.` and `ai_enabled: true`. After the `cutoffs:` block: `# Cutoffs and title skip-words used when AI is off. Tune them on /score/analyze (Tune code-only scoring).` and a `code_only:` block with exactly the defaults (`title_skip_words: []`).
    - `score.trace_group_code(code, settings, title) -> tuple[str, None, list[dict]]`, same step shape as `trace_group`:
      1. `mode`: always pass, detail `"code only: no model answers used"`.
      2. `blockers`: same as `trace_group`.
      3. `title_skip`: skip when a word of `settings.code_only.title_skip_words` appears in `title` as a whole word, case-insensitive (`re.search(r"\b" + re.escape(w) + r"\b", title or "", re.I)`); detail `'title has "Director"'`; pass detail `"no skip words"`.
      4. `match` and 5. `reach`: the same checks and detail formats as `trace_group`, with the `code_only` cutoffs.
      6. `fallthrough`: skip, `"no rule matched"`.
      It never returns `review` or `unscored`, and the review reason is always `None`.
    - Tests in `tests/test_code_only.py` (use `settings`, `job` from `tests/test_score.py`): `test_defaults` (`Settings().ai_enabled is True`; `CodeOnly()` cutoffs equal `Cutoffs()` values); one test per deciding rule (`blockers`, `title_skip`, `match`, `reach`, `fallthrough`) asserting `steps[-1]`; `test_title_skip_whole_word` (`Director` skips `Director of IT`, `director` skips `IT Director`, nothing skips `Directory Services Engineer`); `test_uses_code_only_cutoffs` (`cutoffs.match_min=0.99`, `code_only.match_min=0.5`, coverage 0.6 and title exact gives `match`); `test_no_decision_needed` (works with no decision at all and never gives `unscored`); `test_set_ai_enabled_keeps_comments` (save the default YAML plus a line `# my note`; `set_ai_enabled(conn, False)` gives `load_settings(conn).ai_enabled is False` and `# my note` still in `settings_text(conn)`; `True` flips it back; a saved text without an `ai_enabled:` line gets it appended).
  Done when: `PYTEST tests/test_code_only.py tests/test_settings.py tests/test_score.py` passes, with `test_defaults_validate` unchanged.
  Risk: the defaults YAML and the model defaults drift apart; `test_defaults_validate` catches it.
  Escalate if: `save_settings` rejects the text `set_ai_enabled` builds from a valid saved text.

- [x] 6. Record the model call and store a trace for every scored job
  Files:
    - Modify: `jobscout/s02_score/decide.py` (`run`, `escalate`)
    - Modify: `jobscout/app/runner.py` (`_score_rows`, lines 180–209)
    - Modify: `jobscout/app/web/app.py` (`job_ask`, lines 297–322)
    - Modify: `tests/test_linkedin.py` (line 604 only)
    - Create: `tests/test_trace.py`
  Change:
    - `decide.run(job, code, settings, client=None, trace=None)`: if `trace is not None`, `trace.update(kind="decision", endpoint="/v1/systemone", **body)` before the POST; parse once (`data = r.json()`, then `parse_answers(data)`) and set `trace["raw"] = data`; in the `except` block set `trace["error"] = str(e)`. Return values unchanged.
    - `decide.escalate(job, code, settings, client=None, trace=None)`: if `trace is not None`, `trace.update(kind="escalation", model=settings.models.escalation, messages=messages)` after building the messages, `trace["raw"] = <the reply content string>` after each reply, and `trace["error"] = <message>` just before each `raise EscalationError(...)`.
    - In `score.py` add `trace_json(steps, call=None, mode="ai") -> str`: `json.dumps({"scored_at": datetime.now(timezone.utc).isoformat(), "mode": mode, "steps": steps, "call": call or None})` (import `json`, `datetime`, `timezone`).
    - `runner._score_rows`: in the loop `call = {}`; `decision = decide.run(job, code, settings, trace=call)`; keep the `keep_on_fail` early `continue`; `grp, reason, steps = score.trace_group(code, decision, settings)`; the UPDATE also sets `trace_json=?` to `score.trace_json(steps, call)`.
    - `job_ask`: `call = {}`; `decide.escalate(job, code, cfg, trace=call)`; `grp, reason, steps = score.trace_group(code, decision, cfg)`; the UPDATE also sets `trace_json=?` to `score.trace_json(steps, call)`. The `EscalationError` branch saves nothing, as today.
    - `tests/test_linkedin.py` line 604: `lambda job, code, settings: None` becomes `lambda job, code, settings, **kw: None`. Nothing else.
    - Tests in `tests/test_trace.py`: `test_run_fills_trace` (`ok_handler` from `test_decide`: `kind == "decision"`, `model == "jev"`, `questions` dict, `state` string, `raw` equal to the fixture JSON); `test_run_error_fills_trace` (500 handler: returns `None`, `trace["error"]` non-empty); `test_escalate_fills_trace` (`FakeClient(json.dumps(GOOD))`: `kind == "escalation"`, `raw == json.dumps(GOOD)`, `messages[0]["role"] == "system"`); `test_escalate_failure_fills_error` (`FakeClient("bad", "bad")`: raises, `trace["error"]` contains `invalid JSON`); `test_score_unscored_stores_trace` (fake `def fake(job, code, settings, client=None, trace=None): trace.update(kind="decision", raw={"answers": {}}); return good()`; after `runner.score_unscored`, the row's `trace_json` has `call.raw == {"answers": {}}` and `steps[-1]["outcome"] == "match"`); `test_failed_call_stores_trace` (fake sets `trace["error"] = "boom"` and returns `None`: job stays `unscored`, `call.error == "boom"`, `steps[-1]["rule"] == "decision"`); `test_ask_stores_escalation_trace` (copy `test_ask_regroups_job`; assert `call.kind == "escalation"`).
  Done when: `PYTEST tests/test_trace.py tests/test_decide.py tests/test_escalate.py tests/test_runner.py tests/test_linkedin.py tests/test_telegram.py tests/test_cli.py` passes.
  Risk: rescore with `keep_on_fail` must still leave a failed job untouched; the existing rescore tests cover it.
  Escalate if: a `decide.run` fake other than `tests/test_linkedin.py:604` rejects the `trace` keyword.

- [x] 7. Reject or mark as match with a reason
  Files:
    - Modify: `jobscout/app/web/app.py` (new routes after `job_ask`; `_detail` line 266)
    - Modify: `jobscout/app/runner.py` (`rescore`, the SELECT at line 250)
    - Modify: `jobscout/app/web/templates/job_detail.html` (new section after the Status line)
    - Create: `tests/test_verdict.py`
  Change:
    - `POST /jobs/{job_id}/verdict` with `verdict: str = Form("")`, `reason: str = Form("")`. `verdict` must be `reject` or `match`, else 400 `invalid verdict`. `reason.strip()` must be non-empty, else 400 `a reason is required`. Unknown job: 404. Then `UPDATE jobs SET verdict=?, verdict_reason=?, verdict_at=?, grp=?, review_reason=NULL WHERE id=?` with `grp` `skip` for reject and `match` for match, `verdict_at` the UTC now ISO string. `status` is not touched. Redirect 303 to `/jobs/{job_id}`.
    - `POST /jobs/{job_id}/verdict/clear`: 404 for an unknown job. Load settings. `code = _loads(row["score_json"])`; if `code`: `grp, reason, _ = score.trace_group(code, _loads(row["decision_json"]), cfg)`, else `grp, reason = "unscored", None`. `UPDATE jobs SET verdict=NULL, verdict_reason=NULL, verdict_at=NULL, grp=?, review_reason=? WHERE id=?`. Redirect 303.
    - `_detail`: add `view["verdict"]`, `view["verdict_reason"]`, `view["verdict_at"]` from the row.
    - `job_detail.html`, after the Status paragraph, `<h2>Your verdict</h2>`:
      - With a verdict: `<p><strong>Rejected</strong>` or `<strong>Marked as match</strong>` ` on <verdict_at>: <verdict_reason></p>` and a form posting to `/jobs/{id}/verdict/clear` with the button `Clear verdict`.
      - Always: a form posting to `/jobs/{id}/verdict` with `<textarea name="reason" rows="3" cols="80" required placeholder="Why? For example: needs on-call every week; title fits but it is a Windows shop"></textarea>` (prefilled with the current reason when there is one) and two buttons `<button name="verdict" value="reject">Reject</button>` and `<button name="verdict" value="match">Mark as match</button>`. One line of help under it: `Moves the job to skip or match. Rescore all leaves it there. Analyze scoring uses your reason.`
    - `runner.rescore`: add `AND verdict IS NULL` to the SELECT. Update the docstring: jobs with a verdict are skipped.
    - Tests in `tests/test_verdict.py` (use `setup_env`, `add_job`, `AUTH` from `test_runner`, `TestClient(app)`): `test_reject_with_reason_moves_to_skip` (a `match` job with status `shortlisted`: after the post, `grp == "skip"`, `verdict == "reject"`, the reason is stored, `status == "shortlisted"`, the page shows the reason and `Clear verdict`); `test_mark_match_moves_to_match`; `test_reason_required` (blank or spaces: 400, row unchanged); `test_invalid_verdict_400`; `test_unknown_job_404` (both routes); `test_clear_regroups_from_stored_score` (a job with `score_json`/`decision_json` that group to `reach`, marked match, then cleared: `grp == "reach"`, verdict columns `NULL`); `test_clear_without_score_is_unscored`; `test_rescore_skips_verdict_jobs` (two scored jobs, one with a verdict; `decide.run` faked with `good` from `test_decide`; `runner.rescore(conn, Settings(), time.monotonic() + 60, [])` touches only the other one, and the verdict job keeps its `grp`); `test_auth_required`.
  Done when: `PYTEST tests/test_verdict.py tests/test_decide.py tests/test_escalate.py tests/test_jobs_page.py` passes.
  Risk: clearing a verdict on a job that was in `review` for `location wording` and has no stored score makes it `unscored`, so the next run scores it. Accepted.
  Escalate if: an existing test expects `rescore` to count a job that has a verdict (none can today; the column is new).

- [x] 8. Show how a job was scored on its page
  Files:
    - Modify: `jobscout/app/web/app.py` (`_detail`; new helper `_pretty_call`)
    - Modify: `jobscout/app/web/templates/job_detail.html` (new section after "Decision answers")
    - Test: `tests/test_trace.py`
  Change:
    - `_pretty_call(call) -> dict | None`: `None` when `call` is falsy. Otherwise a copy of `call` plus `questions_text = json.dumps(call.get("questions"), indent=2)`, `raw_text` (`call["raw"]` when it is a string, else `json.dumps(call.get("raw"), indent=2)`), and `messages_text` (for escalation calls: each message as `"[" + role + "]\n" + content`, joined by a blank line; else `""`).
    - In `_detail` add `trace` to the context:
      - `row["trace_json"]` parses: `{"steps": t["steps"], "call": _pretty_call(t.get("call")), "scored_at": t.get("scored_at"), "recomputed": False}`.
      - Else if `row["score_json"]` parses: `{"steps": score.trace_group(code, _loads(row["decision_json"]), cfg)[2], "call": None, "scored_at": None, "recomputed": True}` with `cfg` from `settings.load_settings` on a new connection. Wrap this branch in `try/except Exception` that logs with `log.exception` and falls back to `None`.
      - Else `None`.
    - `job_detail.html`, after the decision table: `<h2>How it was scored</h2>`. With `trace`: when `recomputed`, `<p>Recomputed with the current settings; this job was scored before traces were stored.</p>`; else `<p>Scored at <scored_at></p>`. A table of `trace.steps` (Rule, Outcome, Detail; the last row in `<strong>`). When `trace.call`: `<details><summary>Query sent (<kind>, model <model>)</summary>`; for `decision` calls the `state` in `<pre style="white-space:pre-wrap">` and `questions_text` in `<pre>`; for `escalation` calls `messages_text` in `<pre style="white-space:pre-wrap">`. Then `<details open><summary>Model output</summary><pre>` with `raw_text`, and `<p style="color:#b00">Call failed: <error></p>` when `call.error`. Without `trace`: `<p>No score trace.</p>`. When the job has a verdict, add a line above the table: `Your verdict overrides this group.` The `trace` dict also gets `mode` (`t.get("mode", "ai")`; `"ai"` for recomputed traces); when it is `code`, the line above the table is `Grouped by code only.` Under the table one line `Other mode: <text>`: for a code trace, `AI rules give <grp>` from `score.trace_group(code, decision, cfg)` when `decision_json` is stored, else `not scored by AI yet`; for an AI trace, `code only gives <grp>` from `score.trace_group_code(code, cfg, row["title"])`. Compute it in `_detail` inside the same `try`, as `trace["other"]`. Add `test_detail_code_mode_trace` (a `mode: code` trace with stored `decision_json`: the page shows `Grouped by code only.` and `AI rules give`).
    - Tests in `tests/test_trace.py`: `test_detail_shows_trace` (a job whose `trace_json` has one step `{"rule": "confidence", "outcome": "review", "detail": "fit confidence 0.40 < 0.7"}` and a call with `kind` `decision`, `state` `STATE-TEXT`, `questions` `{"fit": {}}`, `raw` `{"answers": {"x": 1}}`: the page has `How it was scored`, `fit confidence 0.40 &lt; 0.7`, `STATE-TEXT`, `Query sent` and `&#34;x&#34;: 1` or `"x": 1` (check which escaping Jinja uses and assert that one)); `test_detail_recomputes_old_job` (`score_json` and `decision_json`, no `trace_json`: `Recomputed with the current settings`); `test_detail_no_score` (`No score trace.`); `test_detail_raw_string_and_list` (`raw` a string or a list does not crash).
  Done when: `PYTEST tests/test_trace.py tests/test_escalate.py tests/test_verdict.py` passes (`test_detail_page_and_404` unchanged).
  Risk: none beyond escaping, which the tests pin.
  Escalate if: `load_settings` raises in an existing detail-page test (it shouldn't; the fallback covers it).

- [x] 9. Make "Ask the model" available on every job
  Files:
    - Modify: `jobscout/app/web/app.py` (`job_ask`, lines 297–322)
    - Modify: `jobscout/app/web/templates/job_detail.html` (the `{% if j.grp == "review" %}` form, lines 27–31)
    - Test: `tests/test_escalate.py`
  Change:
    - In `job_ask` remove the `if row["grp"] != "review": raise HTTPException(status_code=400, ...)` check. After loading `cfg`, when `not cfg.ai_enabled` raise `HTTPException(status_code=403, detail="AI is off")` before any call (test `test_ask_refused_when_ai_off`: `set_ai_enabled(conn, False)`, `llm.chat_client` a `pytest.fail` lambda, status 403). The button is disabled in step 10. After `decide.escalate` succeeds: `grp, reason, steps = score.trace_group(code, decision, cfg)`; when `row["verdict"]` is set, keep `row["grp"]` and `row["review_reason"]` instead of `grp, reason` (the verdict wins). Store `decision_json`, `score_json`, `llm_note` and `trace_json` as step 6 does.
    - In `job_detail.html` show the form on every job: drop the `{% if j.grp == "review" %}` / `{% endif %}` around it, rename the button to `Ask the model`, and add after it `<small>One call to the escalation model; it re-answers the questions and regroups the job unless you gave a verdict.</small>`. Keep the `error` paragraph.
    - Tests in `tests/test_escalate.py`: change only the string `"Ask LLM"` to `"Ask the model"` in `test_detail_page_and_404`. Add `test_ask_on_match_job_regroups` (a `match` job with `score_json`: the post with `FakeClient(json.dumps(GOOD))` works, status 303); `test_ask_keeps_verdict_group` (a job with `verdict="reject"`, `grp="skip"`: after the post `grp == "skip"`, `verdict == "reject"`, `llm_note == "Solid fit."`); `test_detail_shows_ask_on_every_job` (a `match` job's page has `Ask the model`); `test_detail_no_model_call_on_view` (`llm.chat_client` replaced by a `pytest.fail` lambda; `GET /jobs/{id}` still returns 200).
  Done when: `PYTEST tests/test_escalate.py tests/test_trace.py tests/test_verdict.py` passes.
  Risk: an existing test expects 400 for a non-review job. I found none (`git grep -n "not in review" tests` prints nothing); re-check before editing.
  Escalate if: a test relies on the Ask button being hidden for non-review jobs.

- [x] 10. Turn AI off in scoring runs, pages and the CLI
  Files:
    - Modify: `jobscout/app/runner.py` (`_score_rows`)
    - Modify: `jobscout/app/web/app.py` (new `_ai_on` and template global next to `linkedin_banner`, line 32; a new POST route for the AI switch; `tailor_rewrite`, line 380)
    - Modify: `jobscout/app/web/templates/base.html`, `job_detail.html`, `tailor.html`, `jobs.html`
    - Modify: `jobscout/app/cli.py` (`seed_skills`, `import_profile`)
    - Create: `tests/test_ai_switch.py`
  Change:
    - `_score_rows(conn, settings, rows, matched=None, keep_on_fail=False, deadline=None, use_ai=None)`: `use_ai = settings.ai_enabled if use_ai is None else use_ai`. When not `use_ai`: no model call; `grp, reason, steps = score.trace_group_code(code, settings, job.get("title"))`; `UPDATE jobs SET grp=?, review_reason=?, score_json=?, trace_json=? WHERE id=?` with `score.trace_json(steps, None, mode="code")`. `decision_json` and `llm_note` are left as they are (the AI's answers stay for comparison and training). In both modes, when `job.get("verdict")` is set, keep `job["grp"]` and `job["review_reason"]` instead of the computed ones; score and trace still update. Counting and `matched` as today, so a code-only match is still sent to Telegram.
    - `app.py`: `_ai_on()` opens a connection, returns `settings.load_settings(conn).ai_enabled`, closes it; on any exception it logs with `log.exception` and returns `True`. `templates.env.globals["ai_on"] = _ai_on`.
    - `POST /ai` with `on: str = Form("")`, `next: str = Form("/")`: `errors = settings.set_ai_enabled(conn, bool(on))`; errors give 400 with the errors joined. Redirect 303 to `next` when it starts with `/` and not `//`, else to `/`.
    - `base.html`: `{% set ai = ai_on() %}`; after the LinkedIn link ` | <form method="post" action="/ai" style="display:inline"><input type="hidden" name="on" value="{{ '' if ai else '1' }}"><input type="hidden" name="next" value="{{ request.url.path }}"><button>{{ 'Turn AI off' if ai else 'Turn AI on' }}</button></form>`. When not `ai`, after the LinkedIn banners: `<p class="banner" style="background: #e5e7eb; padding: 0.5em">AI is off: jobs are grouped by code only (code_only: in settings) and tailoring uses the code-picked resume. Nothing calls a model.</p>`.
    - `tailor_rewrite`: after `_tailor_base`, when `not cfg.ai_enabled` return `_tailor_page(request, conn, job_id, error="AI is off: use Approve as is (no LLM), or turn AI on", status=403)` without calling `tailor.rewrite`.
    - `tailor.html`, `job_detail.html`: `{% set ai = ai_on() %}` inside the content block; the `Rewrite with LLM`, `Retry` and `Ask the model` buttons get `disabled title="AI is off"` when not `ai`.
    - `jobs.html`: when AI is off, the Rescore all `hx-confirm` is `Regroup every job except applied and rejected by code only? No model calls.` and `<small>AI is off: scoring is code only.</small>` follows the buttons; when on, nothing changes.
    - `cli.py`: in `seed_skills` and `import_profile`, right after `conn = db.connect()`: when `not settings_mod.load_settings(conn).ai_enabled`, close the connection, print `error: AI is off (ai_enabled: false in settings). Turn it on in the web nav first.` to stderr and return 1.
    - Tests in `tests/test_ai_switch.py` (use `setup_env`, `add_job`, `AUTH`; turn AI off with `settings.set_ai_enabled(conn, False)`): `test_toggle_and_redirect` (`POST /ai` without `on` and `next=/settings`: 303 to `/settings`, AI off; with `on=1`: on again); `test_toggle_rejects_offsite_next` (`next=//evil.example`: redirect to `/`); `test_nav_button_and_banner` (on: `Turn AI off` and no `AI is off`; off: `Turn AI on` and the banner); `test_ai_off_scoring_is_code_only` (`decide.run`, `decide.escalate` and `llm.chat_client` replaced by `pytest.fail` lambdas; an unscored job with a matching description is grouped by `runner.score_unscored(conn, settings.load_settings(conn))`, its `trace_json` has `mode == "code"`; a job with stored `decision_json` keeps it byte for byte after `runner.rescore`); `test_verdict_keeps_group_in_both_modes`; `test_ai_off_rewrite_refused` (set up like `tests/test_render.py` `test_tailor_page_shows_bullets`; `tailor.rewrite` a `pytest.fail` lambda: 403, `AI is off`, and the tailor page's `Rewrite with LLM` button is `disabled`); `test_ai_off_approve_plain_works` (copy `test_approve_plain` with AI off); `test_cli_seed_skills_refused` and `test_cli_import_profile_refused` (the `tailor` functions are `pytest.fail` lambdas: exit 1, `AI is off` on stderr).
  Done when: `PYTEST tests/test_ai_switch.py tests/test_runner.py tests/test_render.py tests/test_tailor_select.py tests/test_import_profile.py tests/test_jobs_page.py tests/test_escalate.py tests/test_cli.py tests/test_trace.py` passes with no existing test edited.
  Risk: `_ai_on` reads the database on each page render. It is one small query, and the `try` keeps a database error from breaking every page.
  Escalate if: a page renders without `request` in its template context (the nav form needs `request.url.path`).

- [x] 11. Score selected jobs with code or AI from the Jobs list
  Files:
    - Modify: `jobscout/app/runner.py` (new `score_selected` after `rescore`)
    - Modify: `jobscout/app/web/app.py` (new route after `job_status`; `index`, line 190)
    - Modify: `jobscout/app/web/templates/jobs.html`, `jobscout/app/web/templates/_job_row.html`
    - Create: `tests/test_score_selected.py`
  Change:
    - `runner.score_selected(conn, settings, ids, use_ai) -> tuple[int, int]`: `rows = SELECT * FROM jobs WHERE id IN (...) ORDER BY id`; `scored, failed, _ = _score_rows(conn, settings, rows, keep_on_fail=True, use_ai=use_ai)`; return `(scored, failed)`. No `matched`, so manual scoring sends nothing to Telegram. Applied and rejected jobs are included when selected.
    - `app.py`: `MAX_AI_SELECTED = 20`. `POST /jobs/score-selected` with `ids: list[int] = Form([])`, `mode: str = Form("")`, `grp: str = Form("")`. Checks in order: `mode` not `code`/`ai` gives 400 `invalid mode`; no ids gives 400 `no jobs selected`; `ai` with AI off gives 403 `AI is off`; `ai` with more than 20 ids gives 400 `at most 20 jobs at a time with AI`. Then `score_selected(conn, cfg, ids, mode == "ai")` and redirect 303 to `/?grp=<grp>&scored=<s>&failed=<f>` (`grp` only when it is in `GROUPS`, else leave it out). If FastAPI does not parse repeated `ids` fields with `Form([])`, use `Annotated[list[int], Form()] = []`.
    - `index` gets `scored: int | None = None, failed: int = 0` and passes them on; `jobs.html` shows `<p>Scored {{ scored }} selected jobs{% if failed %}; {{ failed }} model calls failed and those jobs were left as they were{% endif %}.</p>` when `scored is not none`.
    - `jobs.html`: above the table `<form id="score-selected" method="post" action="/jobs/score-selected"><input type="hidden" name="grp" value="{{ grp }}"><button name="mode" value="code">Score selected with code</button> <button name="mode" value="ai"{% if not ai_on() %} disabled title="AI is off"{% endif %}>Score selected with AI</button> <small>Code: instant, keeps the stored AI answers. AI: one model call per job, at most 20.</small></form>`. A first header cell `<th><input type="checkbox" title="Select all" onclick="document.querySelectorAll('input[name=ids]').forEach(function (c) { c.checked = this.checked; }, this)"></th>`; the empty-table `colspan="9"` becomes `10`.
    - `_job_row.html`: first cell `<td><input type="checkbox" name="ids" value="{{ j.id }}" form="score-selected"></td>`.
    - Tests in `tests/test_score_selected.py` (use `setup_env`, `add_job`, `AUTH`; `good` from `test_decide`): `test_code_scores_only_selected` (`decide.run` a `pytest.fail` lambda; of two jobs only the posted one changes, its trace `mode == "code"`, the redirect has `scored=1`); `test_code_keeps_decision_json`; `test_ai_scores_selected` (`decide.run` faked with `good`: trace `call.kind == "decision"`); `test_ai_failed_call_leaves_job` (fake returns `None`: row unchanged, `failed=1`); `test_ai_cap` (21 ids: 400); `test_ai_refused_when_off` (403); `test_no_ids_400`; `test_invalid_mode_400`; `test_verdict_job_keeps_group` (both modes); `test_jobs_page_has_checkboxes` (`name="ids"`, `form="score-selected"` and `Score selected with AI`); `test_status_change_row_has_checkbox` (the `POST /jobs/{id}/status` reply has `name="ids"`); `test_auth_required`.
  Done when: `PYTEST tests/test_score_selected.py tests/test_jobs_page.py tests/test_runner.py tests/test_ai_switch.py` passes, including `test_jobs_table_is_sortable` unchanged.
  Risk: 20 AI calls in one request can take a few minutes; the route is sync and runs in the threadpool, so other pages stay up. The sort script uses `th.cellIndex`, so the new first column shifts headers and cells together.
  Escalate if: neither form of the `ids` parameter parses repeated fields.

- [x] 12. Add the test engine: run settings against saved jobs without saving
  Files:
    - Create: `jobscout/s02_score/tester.py`
    - Create: `tests/test_tester.py`
  Change:
    - `MAX_TEST_JOBS = 20`. Imports: `json`, `from jobscout.s02_score import decide, score`. Nothing from `jobscout.app`.
    - `pick_jobs(conn, ids=None, grp=None, marked=False, limit=5) -> list[dict]`: `n = min(limit, MAX_TEST_JOBS)`. With `ids`: rows with those ids (`ORDER BY id`, at most `MAX_TEST_JOBS`). Else build `WHERE` from `grp=?` when `grp` and `verdict IS NOT NULL` when `marked`, `ORDER BY id DESC LIMIT n`. Returns `[dict(r) for r in rows]`.
    - `EXPECT = {"match": "match", "reject": "skip"}`.
    - `run_test(jobs, settings, call_model=False, client=None, mode="ai") -> list[dict]`. Per job: `code = score.code_score(job, settings)`; with `mode == "code"`: `call = None` and `grp, reason, steps = score.trace_group_code(code, settings, job.get("title"))`, never a model call, even with `call_model`. Otherwise (AI rules): if `call_model`: `call = {}` and `decision = decide.run(job, code, settings, client=client, trace=call)`; else `call = None` and `decision = json.loads(job["decision_json"]) if job.get("decision_json") else None`. `grp, reason, steps = score.trace_group(code, decision, settings)`. Result dict: `id`, `title`, `company`, `saved_grp` (`job.get("grp")`), `verdict`, `verdict_reason`, `new_grp`, `changed` (`new_grp != saved_grp`), `agrees` (`None` without a verdict, else `new_grp == EXPECT[verdict]`), `review_reason`, `steps`, `call`, `error` (`(call or {}).get("error")`). Never writes; a failed call gives `unscored` for that job only.
    - `summary(results) -> dict`: `{"total", "changed", "marked", "agree"}` counts.
    - Tests: `test_run_test_default_makes_no_call` (`run_test(jobs, s, client=<a client whose handler calls pytest.fail>)` without `call_model` uses the stored decision and `call is None`); `test_run_test_calls_model_and_groups` (`call_model=True`; a mock handler returning `{"answers": {"fit": {"type": "score", "score": 3, "legend": {"0": "no fit", "1": "stretch", "2": "within reach", "3": "strong match"}, "confidence": 0.9}, "seniority": {"type": "choice", "choice": "senior", "confidence": 0.9}, "clearance_required": {"type": "noul", "noul": 0.02}}}` wrapped with `client(handler)` from `test_decide`: the result has `new_grp`, `call["questions"]`, `error is None`); `test_run_test_uses_settings_query` (`call_model=True`; `Settings(query=Query(fit_instructions="CUSTOM {held}"))` appears in the recorded body); `test_run_test_without_model_uses_stored_decision` (the client's handler calls `pytest.fail`; a job with `decision_json` is grouped, `call is None`; a job without it is `unscored`); `test_run_test_failed_call` (`call_model=True`, 500: `unscored`, `error` set, the next job still runs); `test_agrees_with_verdict` (a `reject` job that now groups `skip` agrees; a `match` job that groups `skip` does not); `test_run_test_code_mode` (the client's handler calls `pytest.fail`; `call_model=True, mode="code"` still makes no call; `code_only.title_skip_words: [Wizard]` skips a `Wizard` job); `test_pick_jobs` (25 jobs via `add_job` from `test_runner` with distinct `dedup_key`; `limit=50` gives 20; `ids` gives those; `grp` filters; `marked=True` gives only jobs with a verdict).
  Done when: `PYTEST tests/test_tester.py` passes, and `git grep -n "UPDATE\|INSERT\|DELETE" jobscout/s02_score/tester.py` prints nothing.
  Risk: none.
  Escalate if: `decide.run` cannot take `client` together with `trace`.

- [x] 13. Add the tester page with Save as default
  Files:
    - Modify: `jobscout/_shared/settings.py` (new `parse_settings`, `with_query_block`)
    - Modify: `jobscout/app/web/app.py` (new routes after `profile_post`; `import yaml` is not needed here)
    - Create: `jobscout/app/web/templates/score_test.html`
    - Modify: `jobscout/app/web/templates/base.html` (nav link)
    - Create: `tests/test_score_tester_page.py`
  Change:
    - `settings.parse_settings(text)`: `return _validate(Settings, text)` (an `(obj | None, errors)` pair, no DB access).
    - `settings.with_query_block(text) -> str`: when `yaml.safe_load(text)` is a dict without a `query` key, return `text.rstrip("\n") + "\n# What the decision model is asked for each job. {held} and {skill} are replaced.\n" + yaml.safe_dump({"query": Query().model_dump()}, sort_keys=False)`; otherwise return `text` unchanged (also on a YAML error).
    - `GET /score/test`: renders `score_test.html` with `text = settings.with_query_block(settings.settings_text(conn))`, `results=None`, `summary=None`, `errors=[]`, `saved=False`, `form={"job_ids": "", "grp": "", "marked": False, "limit": 5, "call_model": False}`, `groups=GROUPS`.
    - `POST /score/test` with `text: str = Form("")`, `job_ids: str = Form("")`, `grp: str = Form("")`, `marked: str = Form("")`, `limit: int = Form(5)`, `call_model: str = Form("")`, `action: str = Form("run")`. `cfg, errors = settings.parse_settings(text)` (empty `text` gives the error `settings are empty`). The `form` dict echoes the input with the booleans as `bool(...)`.
      - `prefill`: render the text, no results, no errors shown.
      - `run`: with errors, render them and no results. Else parse `job_ids` with `re.findall(r"\d+", job_ids)` to ints; `jobs = tester.pick_jobs(conn, ids or None, grp or None, bool(marked), limit)`; none gives the error `no jobs to test`. Else `results = tester.run_test(jobs, cfg, call_model=bool(call_model))`; replace each `call` with `_pretty_call(call)`; `summary = tester.summary(results)`.
      - `save`: with errors, render them and save nothing. Else `errors = settings.save_settings(conn, text)`, then `scheduler.reschedule(settings.load_settings(conn))` in `try/except Exception` that logs with `log.exception` and adds `f"schedule: {e}"` (the same as `settings_post`). `saved = not errors`. Never runs a test, never touches `jobs`.
      - Any other `action`: 400.
    - `score_test.html` (extends `base.html`; layout like `yaml_editor.html`): `<h1>Score tester</h1>`; `<p>Edit the scoring settings and the model query (the query: block), then run them on saved jobs. A test never changes a job or your settings. Save as default keeps the text; Rescore all on the Jobs page then applies it to existing jobs (jobs with your verdict are skipped).</p>`; `Saved.` when `saved`; the errors list; one form with `<textarea name="text" rows="30" style="font-family: monospace; width: 100%">`, inputs `job_ids` (placeholder `job ids, for example 12, 15, 40`), select `grp` (blank first option `any group`, then `groups`), checkbox `marked` (`Only jobs you rejected or marked as match`), number `limit` (`min="1" max="20"`), checkbox `call_model`, unchecked unless `form.call_model` (`Call the model: sends the query to the model once per job. Off: reuse each job's stored answers, no model calls`), and buttons `<button name="action" value="run">Run test</button>` and `<button name="action" value="save" hx-confirm="Save this as the default settings?">Save as default</button>`. Results: `N jobs, C changed group, A of M marked jobs agree with your verdict`; a table Job (link `/jobs/<id>`, title, company), Saved group, Your verdict (with the reason), New group (bold when `changed`; red text `disagrees` when `agrees is false`), Review reason; under each row `<details><summary>Details</summary>` with the steps table, the query sent (`questions_text` and `state`), the model output (`raw_text`), and `Call failed: <error>`.
    - `base.html`: add ` | <a href="/score/test">Score tester</a>` after the Profile link.
    - Tests (use `setup_env`, `add_job`, `AUTH`; monkeypatch `decide.run` with `def fake(job, code, settings, client=None, trace=None): trace.update(kind="decision", questions={"fit": {"instructions": settings.query.fit_instructions}}, state="S", raw={"ok": True}); return good_decision_dict` where the dict is `{"fit": {"value": "strong match", "confidence": 0.9}, "seniority": {"value": "senior", "confidence": 0.9}}`): `test_get_shows_text_with_query_block` (an old saved settings text without `query:` still shows `fit_instructions`); `test_with_query_block_unit` (adds the block once, leaves text with `query:` unchanged, returns bad YAML unchanged); `test_get_checkbox_unchecked` (the `call_model` input has no `checked`); `test_run_without_checkbox_makes_no_call` (no `call_model` field posted, `decide.run` replaced by a `pytest.fail` lambda, the job has `decision_json`: results render); `test_run_shows_old_and_new_group` (posts `call_model=1`); `test_run_uses_posted_query` (posts `call_model=1`; posted `fit_instructions: "CUSTOM {held}"` shows `CUSTOM`); `test_run_does_not_write` (job row and kv `settings_yaml` identical before and after); `test_marked_only_and_agreement` (posts `call_model=1`; a job with `verdict='reject'` that now groups `match` shows `disagrees`); `test_invalid_yaml_shows_errors_and_no_results`; `test_save_writes_settings` (posted `pay_floor_annual: 150000` and `fit_criteria: [a, b, c]` are in `load_settings`); `test_save_invalid_saves_nothing`; `test_saved_query_used_by_scoring` (after a save with `fit_instructions: "SAVED {held}"`, `runner.score_unscored(conn, settings.load_settings(conn))` with a recording fake sees `SAVED {held}`); `test_prefill_does_not_run`; `test_unknown_action_400`; `test_auth_required`.
    - Mode and the AI switch (steps 5 and 10): the form gets a select `mode` (`ai`: `AI rules (stored or new model answers)`; `code`: `Code only (code_only: cutoffs and title skip-words)`), default `code` when the saved settings have `ai_enabled: false`, else `ai`. `form` echoes it, `run_test(..., mode=mode)` gets it, `prefill` accepts it, and any other value gives 400. The AI state comes from the saved settings (`settings.load_settings(conn).ai_enabled`), not from the posted text. With AI off the `call_model` checkbox is `disabled`, and a posted `call_model` gives the error `AI is off: untick Call the model` and no results. Tests: `test_code_mode_uses_code_only` (posted `code_only: {title_skip_words: [Wizard]}` skips a job titled `Wizard`; `decide.run` is a `pytest.fail` lambda); `test_call_model_refused_when_ai_off`; `test_mode_defaults_to_code_when_ai_off`.
  Done when: `PYTEST tests/test_score_tester_page.py tests/test_tester.py tests/test_settings.py tests/test_jobs_page.py` passes.
  Risk: 20 model calls can take minutes. The route is sync and runs in the threadpool, so other pages stay up. The default limit is 5.
  Escalate if: a test asserts the exact nav HTML.

- [x] 14. Build the analyzer: signals, mismatches and algorithm suggestions
  Files:
    - Create: `jobscout/s02_score/analyze.py`
    - Create: `tests/test_analyze.py`
  Change:
    - Constants: `LIKED = {"shortlisted", "tailored", "applied", "interview"}`, `DISLIKED = {"skipped"}`, `VERDICT_EXPECT = {"match": ["match"], "reject": ["skip"]}`, `SENIORITIES = ["junior", "mid", "senior", "staff_principal", "manager"]`, `MODEL_RULES = {"confidence", "seniority", "clearance", "remote", "must_have", "title"}`. Imports: `json`, `os`, `Path`, `yaml`, `from jobscout._shared import settings as settings_mod`, `from jobscout.s02_score import score`. Nothing from `jobscout.app`.
    - `labeled_dir()`: `Path(os.environ.get("JOBSCOUT_LABELED", "/data/labeled"))` (same default as `cli._labeled_dir`; cli is not changed).
    - `collect_items(conn, folder=None, settings=None, ai_signal=False) -> list[dict]`, one item per job id, strongest signal wins (the fourth source, the AI signal, is in the code-only bullet below): (1) rows with `verdict IS NOT NULL AND score_json IS NOT NULL`: `expected = VERDICT_EXPECT[verdict]`, `source = "verdict"`, `reason = verdict_reason`; (2) label files `*.json` in `folder` (default `labeled_dir()`; a missing folder gives none; skip unparsable files, labels outside `match/reach/skip`, and missing `score_json`), id from the digit file stem else `data["id"]`: `expected = [label]`, `source = "label"`, `reason = None`; (3) rows with `status IN LIKED|DISLIKED AND score_json IS NOT NULL`: `expected = ["match", "reach"]` or `["skip"]`, `source = "status"`, `reason = None`. Item keys: `id`, `title`, `company`, `remote_type`, `location_text`, `description`, `code`, `decision`, `expected`, `source`, `reason`.
    - `evaluate(items, settings) -> dict`: per item `grp, _, steps = score.trace_group(item["code"], item["decision"], settings)`; row `{id, title, expected, got, ok: got in expected, rule: steps[-1]["rule"], detail: steps[-1]["detail"], source, reason}`. Returns `{"total", "correct", "rows", "by_rule": {rule: count of not-ok rows}}`.
    - `suggest(items, settings) -> list[dict]`: `base = evaluate(items, settings)`. Candidates, each on `settings.model_copy(deep=True)`: `cutoffs.match_min` in `0.50..1.00` step 0.05, `cutoffs.reach_min` in `0.30..0.90` step 0.05, `cutoffs.reach_max_years_short` in `0..8`, `cutoffs.confidence_min` in `0.50..0.95` step 0.05 (round to 2 decimals; skip the current value), and `seniority_allowed` plus each value of `SENIORITIES` not in it. Per parameter keep the best candidate (most correct; ties go to the value closest to the current one), only when it beats `base["correct"]`. Suggestion: `{id, path, current, proposed, before, after, fixed, broken, text}` where `id` is the dotted path, `path` the key list, `fixed`/`broken` are id lists, and `text` one sentence like `Lower match_min from 0.75 to 0.6: fixes 4 jobs, breaks 1.`. Sort by `after - before` descending, then fewer `broken`.
    - `hints(evaluation) -> list[str]`: per rule in `MODEL_RULES` with at least 2 not-ok rows: `"<n> mismatches were decided by the <rule> rule, which depends on the model's answer. Edit the query, or use Ask LLM for changes."`.
    - `apply_change(settings_text, path, value) -> tuple[str, list[str]]`: `data = yaml.safe_load(settings_text)`; walk `path`, creating missing parent dicts; set the value; `text = yaml.safe_dump(data, sort_keys=False)`; `_, errors = settings_mod.parse_settings(text)`; return `(text, errors)`. A non-dict parent gives `(settings_text, ["<dotted path>: not a mapping"])`.
    - Tests (items built by hand with `code` dicts like `tests/test_eval.py` `CODE_MATCH`, and `Settings`/`ans` like `tests/test_score.py`; `conn = db.connect(str(tmp_path / "t.db"))`): `test_collect_items_priority` (a job with a verdict, a label file for the same id and status `applied` gives one item with `source == "verdict"` and its reason; a label-only job; a status-only job; a `rejected` job and a job without `score_json` give nothing); `test_collect_items_missing_folder`; `test_evaluate_rows_and_by_rule`; `test_suggest_lowers_match_min` (3 items expecting `match`, coverage 0.6, title exact, default `match_min` 0.75: best suggestion `cutoffs.match_min`, `proposed <= 0.6`, `fixed` holds the 3 ids, `broken == []`); `test_suggest_nothing_when_all_ok`; `test_suggest_seniority_allowed` (two items expecting `match` skipped by seniority `junior`); `test_suggest_reports_broken`; `test_hints_only_model_rules`; `test_apply_change` (`["cutoffs", "match_min"]` to 0.6 gives no errors; `["query", "fit_instructions"]` on text without `query:` creates it; `["nope"]` gives an error from `parse_settings`).
    - Code-only training (decisions 11 and 13), in the same file:
      - `collect_items` with `ai_signal=True` (needs `settings`, else `ValueError`) adds, lowest priority, rows with `score_json` and `decision_json` not covered above: `g = score.trace_group(code, decision, settings)[0]`; skip unless `g` is `match`, `reach` or `skip`; `expected = [g]`, `source = "ai"`, `reason = None`.
      - `evaluate(items, settings, mode="ai")`: mode `code` groups with `score.trace_group_code(item["code"], settings, item["title"])`. Both modes add `by_source: {source: {"correct": n, "total": n}}`.
      - `suggest(items, settings, mode="ai")`: mode `code` searches `code_only.match_min`, `code_only.reach_min` and `code_only.reach_max_years_short` (the same ranges as the cutoffs), not `cutoffs.*` or `seniority_allowed`, then appends `suggest_title_words(items, settings)`.
      - `suggest_title_words(items, settings) -> list[dict]`: from the code-mode rows that are not ok, expect `["skip"]` and got `match` or `reach`, count the title words (`re.findall(r"[a-z][a-z0-9+#]*", title.lower())`, 3 letters or more), leaving out words in `settings.titles` keys and variants and words already in `title_skip_words`. For each word in 2 or more of those titles, evaluate with `title_skip_words + [word]` and keep it when it fixes more than it breaks. Same dict shape as the other suggestions: `id` `code_only.title_skip_words+<word>`, `path` `["code_only", "title_skip_words"]`, `proposed` the new list, text like `Add "director" to code_only.title_skip_words: fixes 3 jobs, breaks 0.`. At most 10, best first.
      - `hints` returns nothing in mode `code` (the model rules don't run).
      - Tests: `test_collect_items_ai_signal_lowest` (a job with a verdict and a decision stays `source == "verdict"`; a job with only a decision gives `source == "ai"` only with `ai_signal=True`; an AI `review` job gives nothing); `test_evaluate_code_mode`; `test_by_source_counts`; `test_suggest_code_only_cutoff` (suggests `code_only.match_min`, never `cutoffs.*`); `test_suggest_title_words` (3 AI-skipped jobs titled `Director, Systems Engineer` that code matches: suggests `director`, never `systems` or `engineer`); `test_title_word_that_breaks_more_is_dropped`.
  Done when: `PYTEST tests/test_analyze.py tests/test_score.py tests/test_eval.py` passes.
  Risk: a small set of signals overfits the cutoffs. The page lists `fixed` and `broken` ids so the person judges each one.
  Escalate if: `trace_group` does not return the deciding rule as its last step.

- [x] 15. Add the Analyze page with Try in tester
  Files:
    - Modify: `jobscout/app/web/app.py` (new routes after the tester routes)
    - Create: `jobscout/app/web/templates/score_analyze.html`
    - Modify: `jobscout/app/web/templates/base.html` (nav link)
    - Modify: `jobscout/app/web/templates/job_detail.html` (one link under the verdict form)
    - Create: `tests/test_score_analyze_page.py`
  Change:
    - `from jobscout.s02_score import analyze, decide, score, tester`.
    - `GET /score/analyze`: renders the page with `analysis=None`: `<p>Compares how jobs are grouped with what you said: your verdicts and reasons first, then label files (cli label), then status changes (shortlisted, tailored, applied, interview = good fit; skipped = bad fit). Rejected and ghosted are ignored. Analyze uses no model.</p>` and a form (POST) with the button `Analyze`.
    - `POST /score/analyze` with `llm: str = Form("")` (used in the next step). In one connection: `cfg = settings.load_settings(conn)`, `text = settings.with_query_block(settings.settings_text(conn))`, `items = analyze.collect_items(conn)`. No items: `No verdicts, labels or moved jobs with a stored score yet. Reject or mark jobs as match on their pages first.` Else `evaluation = analyze.evaluate(items, cfg)`, `suggestions = analyze.suggest(items, cfg)`, `hints = analyze.hints(evaluation)`; for each suggestion `s["settings_text"], errs = analyze.apply_change(text, s["path"], s["proposed"])` and drop it when `errs`. Render: `N jobs: V verdicts, L labels, S status changes. C of N are grouped the way you said.`; the mismatch table (Job link, Source, Your reason, Expected, Got, Decided by `<rule>: <detail>`); the `by_rule` counts; the hints; the suggestions table (sentence, fixed and broken ids as links to `/jobs/<id>`, and a form posting to `/score/test` with hidden `text` = the changed YAML, hidden `action=prefill` and hidden `marked=1`, with the button `Try in tester`).
    - `base.html`: add ` | <a href="/score/analyze">Analyze scoring</a>` after the Score tester link. `job_detail.html`: under the verdict help line, `<a href="/score/analyze">Analyze scoring</a>`.
    - Tests (use `setup_env`, `add_job`, `AUTH`; `monkeypatch.setenv("JOBSCOUT_LABELED", str(tmp_path / "labeled"))`): `test_get_has_button`; `test_post_empty`; `test_post_shows_mismatch_reason_and_suggestion` (3 jobs with `score_json` coverage 0.6 and `title_exact` true, `decision_json` good, verdict `match` with reason `great fit`, grp `match`: the page shows `great fit`, `Lower match_min`, the 3 job links and `Try in tester`); `test_try_in_tester_round_trip` (extract the hidden `text` with a regex, unescape with `html.unescape`, post it to `/score/test` with `action=prefill`: status 200 and the new `match_min` is in the textarea); `test_analyze_writes_nothing` (jobs and kv unchanged); `test_no_model_call_without_llm` (`llm.chat_client` replaced by a `pytest.fail` lambda); `test_auth_required`.
    - Mode and AI signal: the form gets radio `mode` (`ai`: `Tune AI scoring`; `code`: `Tune code-only scoring`; default `code` when AI is off, else `ai`) and checkbox `ai_signal` (`Also learn from the AI's groups (code-only only; lowest priority, never over your verdicts)`). The POST passes `mode` to `evaluate` and `suggest`, and `cfg` and `ai_signal` (only in mode `code`) to `collect_items`. The summary line adds the `by_source` counts, for example `AI groups: code agrees on 140 of 200`. The Ask LLM and Try in tester forms carry `mode` and `ai_signal` as hidden fields; Try in tester also posts `mode` to `/score/test`. The empty-state message adds `or tick Also learn from the AI's groups` in mode `code`. Tests: `test_code_mode_suggests_title_word` (AI-skipped `Director, Systems Engineer` jobs with `ai_signal=1`: the page shows `Add &#34;director&#34;` or `Add "director"`, whichever escaping Jinja uses); `test_ai_signal_ignored_in_ai_mode`; `test_try_in_tester_carries_mode`.
  Done when: `PYTEST tests/test_score_analyze_page.py tests/test_analyze.py tests/test_score_tester_page.py tests/test_verdict.py` passes.
  Risk: none beyond escaping; the round-trip test pins it.
  Escalate if: the escaped hidden value does not round-trip through the form post in TestClient.

- [x] 16. Add "Ask LLM for changes": one call that uses your reasons
  Files:
    - Modify: `jobscout/s02_score/analyze.py` (new `ask_llm`, `AnalyzeError`, models, `ASK_SYSTEM`)
    - Modify: `jobscout/app/web/app.py` (the POST /score/analyze route)
    - Modify: `jobscout/app/web/templates/score_analyze.html`
    - Test: `tests/test_analyze.py`, `tests/test_score_analyze_page.py`
  Change:
    - In `analyze.py` import `from typing import Any, Literal`, `from pydantic import BaseModel, ValidationError`, `from jobscout._shared import llm`, `from jobscout._shared.settings import Query`, and `decide` (`from jobscout.s02_score import decide, score`). Add `MAX_LLM_JOBS = 25`, `ALLOWED = ("cutoffs.", "seniority_allowed", "skills.", "query.", "has_clearance", "years_experience")`, `class AnalyzeError(Exception)`, and:
      ```python
      class Review(BaseModel):
          id: str
          verdict: Literal["agree", "disagree"]
          reason: str

      class Change(BaseModel):
          path: str
          value: Any
          reason: str

      class Advice(BaseModel):
          summary: str
          reviews: list[Review] = []
          changes: list[Change] = []
      ```
    - `ASK_SYSTEM`: `"You help tune a job matching system for one person. Each job was grouped by code rules from a code score and the decision model's answers; the person said what the group should be, often with a reason. Find the patterns in the reasons and mismatches, and propose the fewest settings changes that make the groups follow the person's judgment without breaking jobs that are already right. You may change cutoffs.*, seniority_allowed, skills.<name>.held/never/aliases, has_clearance, years_experience, and query.* (the wording of the questions the decision model is asked). Review each algorithm suggestion by id. Reply with only a JSON object: {\"summary\": string, \"reviews\": [{\"id\": string, \"verdict\": \"agree\"|\"disagree\", \"reason\": string}], \"changes\": [{\"path\": \"dotted.path\", \"value\": any JSON, \"reason\": string}]}"`.
    - `ask_llm(items, evaluation, suggestions, settings, settings_text, client=None) -> dict`:
      - Jobs sent: every item with `source == "verdict"` (right or wrong, because the reasons matter), then the other not-ok rows, at most `MAX_LLM_JOBS`. Per job: `id`, `expected`, `got`, `source`, `reason`, `decided_by` (`"<rule>: <detail>"`), `code` (`held`, `missing`, `coverage`, `title_exact`, `years_short`, `blockers`), `decision`, and `posting` = `decide.build_state(item, Query(state_max_chars=1500))`.
      - User message: `json.dumps({"settings": settings.model_dump(include={"cutoffs", "seniority_allowed", "skills", "has_clearance", "years_experience", "query"}), "jobs": [...], "algorithm_suggestions": [{"id", "current", "proposed", "fixed": len, "broken": len} ...], "correct": evaluation["correct"], "total": evaluation["total"]}, indent=1)`.
      - Call `client.chat.completions.create(model=settings.models.escalation, response_format={"type": "json_object"}, messages=[system, user])` with `client = client or llm.chat_client()`. Parse `Advice.model_validate_json(content or "")`; retry once on an invalid reply (the same pattern as `decide.escalate`); raise `AnalyzeError("LLM returned invalid JSON twice")` after two, and `AnalyzeError(f"LLM call failed: {e}")` when the call raises.
      - Check each change: path not starting with an entry of `ALLOWED` goes to `rejected` with `not an allowed setting`. Else `new_text, errs = apply_change(settings_text, path.split("."), value)`; errors go to `rejected` with the joined errors. Else, when the path starts with `cutoffs.` or is `seniority_allowed`, parse `new_text` with `settings_mod.parse_settings` and add `before = evaluation["correct"]`, `after = evaluate(items, cand)["correct"]`, `fixed`, `broken` (same meaning as in `suggest`); other paths get `check = "needs a model test: use Try in tester"`.
      - Returns `{"summary", "reviews", "changes": [{path, value, reason, settings_text, before?, after?, fixed?, broken?, check?}], "rejected": [{path, reason}], "sent": <number of jobs sent>}`.
    - Route: when `llm` is non-empty and there are items, call `analyze.ask_llm(items, evaluation, suggestions, cfg, text)`; catch `analyze.AnalyzeError` and show `<p style="color:#b00">Ask LLM failed: <error></p>`; pass `advice` to the template.
    - Template: after the suggestions, a form posting to `/score/analyze` with hidden `llm=1` and `<button hx-confirm="Sends your reasons and up to 25 jobs to the model in one call.">Ask LLM for changes</button>`. With `advice`: the summary; a table of reviews (suggestion id, agree/disagree, reason); a table of changes (path, value as JSON, reason, `fixes F, breaks B` or the `check` text, and a `Try in tester` form like step 15); rejected changes in grey with their reason; `Sent S jobs.`.
    - Tests in `tests/test_analyze.py` (`FakeClient` from `test_escalate`): `test_ask_llm_sends_reasons` (the user message contains a verdict reason and `algorithm_suggestions`; the model is `settings.models.escalation`); `test_ask_llm_checks_changes` (a reply with `cutoffs.match_min` 0.6 gets `after`; `query.fit_instructions` gets `check`; `profile.name` and `cutoffs.nope` go to `rejected`); `test_ask_llm_caps_jobs` (30 not-ok items send 25); `test_ask_llm_invalid_twice_raises`; `test_ask_llm_call_error_raises`. In `tests/test_score_analyze_page.py`: `test_ask_llm_button_shows_advice` (monkeypatch `llm.chat_client`; the page shows the summary and a `Try in tester` form for the change); `test_ask_llm_failure_shows_error`.
    - Mode and the AI switch: `ask_llm(..., mode="ai")`. The user message adds `"mode"` (`"ai"`, or `"code only: groups come from code_only cutoffs and title_skip_words, no model answers"`), and `settings` also includes `code_only`. In mode `code` the allowed prefixes are `("code_only.", "skills.", "has_clearance", "years_experience")`, and changes under `code_only.` are re-scored like cutoffs with `evaluate(..., mode="code")`. When the saved settings have `ai_enabled: false`, the route shows `Ask LLM failed: AI is off` without a call, and the button is `disabled` with `title="AI is off"`. Tests: `test_ask_llm_code_mode_allows_code_only` (`code_only.match_min` accepted and re-scored; `cutoffs.match_min` rejected); `test_ask_llm_refused_when_ai_off` (`llm.chat_client` a `pytest.fail` lambda).
  Done when: `PYTEST tests/test_analyze.py tests/test_score_analyze_page.py` passes.
  Risk: the prompt holds up to 25 postings of 1500 characters, about 12k tokens. Accepted; the cap keeps it bounded.
  Escalate if: `settings.model_dump(include=...)` fails for a field name (it would mean a field was renamed in an earlier step).

- [x] 17. Update the docs
  Files:
    - Modify: `jobscout/s02_score/CONTEXT.md`
    - Modify: `jobscout/app/CONTEXT.md`
    - Modify: `jobscout/_shared/CONTEXT.md`
    - Modify: `README.md` (`## Tuning`, line 172)
  Change:
    - `s02_score/CONTEXT.md`: Inputs add `tester.py: pick_jobs, run_test, summary (never writes)` and `analyze.py: collect_items, evaluate, suggest, hints, apply_change, ask_llm`; note `score.py` has `trace_group` (which `group` wraps), `trace_group_code` and `trace_json`, and that `decide.py` builds the questions from `settings.query`; Outputs add `jobs.trace_json`; Check adds `tests/test_trace.py tests/test_tester.py tests/test_analyze.py tests/test_code_only.py`.
    - `app/CONTEXT.md`: the `web/app.py` bullet notes that `/jobs/{id}/ask` works on every job and keeps a verdict's group, and adds `POST /ai`, `POST /jobs/score-selected`, `POST /jobs/{id}/verdict`, `/jobs/{id}/verdict/clear`, `GET/POST /score/test` and `GET/POST /score/analyze`; the `runner.py` bullet notes that rescore skips jobs with a verdict, that every scoring path keeps a verdict's group and is code only while `ai_enabled` is false, and adds `score_selected`; Check adds `tests/test_verdict.py tests/test_score_tester_page.py tests/test_score_analyze_page.py tests/test_ai_switch.py tests/test_score_selected.py`.
    - `_shared/CONTEXT.md`: the settings.py bullet adds `Query` (the `query:` block), `parse_settings`, `with_query_block`, `ai_enabled`, `CodeOnly` (the `code_only:` block) and `set_ai_enabled`; the jobs sentence adds `trace_json`, `verdict`, `verdict_reason`, `verdict_at`, added by `db._migrate`.
    - `README.md` `## Tuning`: add `### See, judge and test how jobs are scored` with seven bullets: **Turn AI off** in the nav (the `ai_enabled:` line in settings) makes scoring code only with the `code_only:` cutoffs and title skip-words, disables every model button and leaves tailoring with Approve as is; Score selected with code or with AI on the Jobs list; a job's page shows the rule steps, the query sent and the model output (older jobs show recomputed steps until Rescore all); `Ask the model` on any job page makes one escalation call and keeps your verdict if you gave one; the new pages call a model only when you press Ask the model or Ask LLM for changes, or tick Call the model in the tester, and while AI is on, scoring runs call the decision model once per new job as before; Reject or Mark as match with a reason moves the job, and Rescore all leaves it; `/score/test` edits the settings and the model query (`query:`) and tests them on saved jobs without saving, then Save as default; `/score/analyze` compares groups with your verdicts, labels and status changes and suggests cutoff and seniority changes without a model, and in Tune code-only scoring it suggests `code_only` cutoffs and title skip-words, optionally learning from the AI's groups; Ask LLM for changes sends your reasons in one call and every change it proposes is checked and opened in the tester, never applied by itself.
  Done when: `python3 -I _tools/links.py .` exits 0 and `PYTEST tests/test_docs_links.py` passes.
  Risk: none; add plain text and code spans only, no new links.
  Escalate if: `tests/test_docs_links.py` checks CONTEXT.md content that the new text breaks.

- [x] 18. Close the plan and open the PR
  Files:
    - Modify: `docs/plans/16-jobscout-score-transparency.md` (front matter and ticks)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Run the whole suite once with `PYTEST` (no files). Set the front matter to `status: done`, tick every step, run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR (repo-workflow skill). The body lists the user actions below. Never merge it.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing and `image` skipped.
  Risk: none.
  Escalate if: CI fails on a test that passed in the container.

## User actions (not executor steps)
- **After the merge:** wait for the `image` job and redeploy the jobscout stack in Komodo. The new columns are added on first start. Older jobs show recomputed rule steps until you press **Rescore all** (one model call per job).
- **Build up signals:** on job pages, Reject or Mark as match with a short reason (about 20 to 30 jobs, good and bad). Then open **Analyze scoring**, try the suggestions in the tester, and press **Ask LLM for changes** when the algorithm's suggestions don't explain your reasons.
- **Before you turn AI off:** open Analyze scoring, choose Tune code-only scoring, tick Also learn from the AI's groups, try the suggestions in the tester in Code only mode and save the good ones. Watch the agreement count; when it stops rising, code only has learned what it can see. Then press Turn AI off. Turning it back on changes nothing by itself; use Score selected with AI or Rescore all.
- **Before you save a changed query:** test it on 5 to 10 jobs with "Only jobs you rejected or marked as match" ticked, and check that they agree.

## Out of scope
- The collect stage, filters, sources, LinkedIn, tailoring and Telegram (including Telegram buttons for verdicts).
- Changing what the scoring decides (the group rules' behavior, skills detection in `skills.py`), other than recording it.
- `decide.ESCALATION_SYSTEM`, the job list rows (`_job_row.html`), and the `status` field and its dropdown.
- Automatic application of suggestions, moving labels into the database, charts, and pagination of the tester.
