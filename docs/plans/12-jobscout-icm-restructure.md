---
status: done
---
# 12. jobscout: ICM restructure into numbered stage packages
Goal: the `jobscout` package is split into one folder per pipeline stage (`s01_collect`, `s02_score`, `s03_tailor`, `s04_notify`), plus `_shared` and `app`, each with a `CONTEXT.md` contract; the repo gets a root `AGENTS.md`, and all tests pass with no change in behavior.
Project: /home/openchamber/workspaces/jobscout
Branch: agent/jobscout-icm-restructure
Base: origin/main at or after `9cc3aec` (the plan 11 merge, PR #7)
Previous: [11. jobscout: LinkedIn login race, saved block pages, and account problems in the run summary](11-jobscout-linkedin-visibility.md) · Next: [13. jobscout: NEOGOV, EdJoin and HigherEdJobs sources, per-site searches, Minneapolis and Orange County](13-jobscout-public-sources.md) · Index: [_index.md](_index.md)

## Context
- This file starts in `/home/openchamber/.opencode/plan/`. Step 1 copies it to `docs/plans/12-jobscout-icm-restructure.md`. After that, edit and tick only the repo copy.
- Plan 13 (`13-jobscout-public-sources.md`, new job sources) runs after this plan is merged, and it uses the new paths. Do not add any source here.

**Decisions (made by the user in chat, 2026-12-31):**
1. **Full ICM restructure that moves code** (ICM = Interpretable Context Methodology, from the `icm-architect` skill). The user chose it over a read-only `map/` System map and over a light `AGENTS.md`-only version.
2. **Entry points move too:** `runner.py`, `scheduler.py`, `cli.py` and `web/` go to `jobscout/app/`. The user chose this over keeping them at `jobscout/` (that option would have left the Dockerfile and commands unchanged). So the commands change:
   - `python -m jobscout.cli …` becomes `python -m jobscout.app.cli …`
   - `python -m jobscout.runner` becomes `python -m jobscout.app.runner`
   - The uvicorn target `jobscout.web.app:app` becomes `jobscout.app.web.app:app`
3. **Outside consumers:** the user says only the homelab compose on ubuntu02 uses the image. The plan's last step tells the user what to check there. There are no Dagu DAGs or other scripts.
4. **Rejected: shim modules** at the old paths (for example a `jobscout/cli.py` that re-exports `jobscout.app.cli`). They would give every module two homes. Do not add them.

**Target tree (only these moves; code bodies do not change):**

| New folder (package) | Moved in, from `jobscout/` | Job |
|---|---|---|
| `jobscout/_shared/` | `settings.py`, `db.py`, `schema.sql`, `llm.py`, `defaults/` | Config, database and LLM client, used by every stage |
| `jobscout/s01_collect/` | `sources/` (whole folder), `normalize.py`, `filters.py` | Pull postings, normalize them, filter them |
| `jobscout/s02_score/` | `skills.py`, `score.py`, `decide.py` | Code score and the one LLM decision call |
| `jobscout/s03_tailor/` | `tailor.py`, `factcheck.py`, `render.py`, `prompts/` | Tailor the resume, fact-check it, render the PDF |
| `jobscout/s04_notify/` | `telegram.py` | Telegram run summary and buttons |
| `jobscout/app/` | `runner.py`, `scheduler.py`, `cli.py`, `web/` (with `templates/`) | Entry points that run the stages |

- `jobscout/__init__.py` stays. Each new folder gets an empty `__init__.py`. `sources/__init__.py` and `web/__init__.py` move with their folders.
- Data files move with the module that finds them through `Path(__file__)`. They then keep working with no code change:
  - `settings.py` → `defaults/` (`settings.py` line 10)
  - `db.py` → `schema.sql` (`db.py` line 5)
  - `tailor.py` → `prompts/tailor.md` (`tailor.py` line 19)
  - `web/app.py` → `templates/` (`web/app.py` line 27)
- **Why `sNN_` and not ICM's `01_collect`:** Python can't import a module whose name starts with a digit. The step that writes `AGENTS.md` records this.
- **Import rule:**
  - A stage imports from `jobscout._shared` and from earlier stages only, never from a later one.
  - `jobscout.app` may import anything.
  - The current code already obeys this (checked 2026-12-31). For example, `s02_score/score.py` imports `s01_collect.filters`, and `s04_notify/telegram.py` imports `s01_collect.normalize` and, lazily, `s01_collect.sources.linkedin`.

**How to rewrite imports (every move step):**
- Use `git mv` so history follows the files.
- Change only import lines, including the lazy imports inside functions:
  - `runner.py` lines 53 and 70
  - `cli.py` lines 60, 72, 109, 229 and 255
  - `telegram.py` line 126
- Keep every bound name and alias the same, so no code body changes. Examples:
  - `from jobscout import db, normalize` → `from jobscout._shared import db` + `from jobscout.s01_collect import normalize`
  - `settings as settings_mod` stays `settings_mod`: `from jobscout._shared import settings as settings_mod`
  - `from jobscout.settings import DEFAULTS, Settings` → `from jobscout._shared.settings import DEFAULTS, Settings`
  - In a multi-line `from jobscout import (…)` list (`runner.py` 8–10, `web/app.py` 19–22), move each moved name to a `from <new package> import …` line. Leave the names that haven't moved yet in the list.
- Tests: update the imports in `tests/*.py` the same way. `monkeypatch.setattr(module, …)` calls patch module objects, so they follow the import without other changes.
- After each move, delete the leftover folders: `find jobscout -name __pycache__ -prune -exec rm -rf {} +`, then remove any old folder that is now empty. A stale folder that holds only `__pycache__` imports as an empty namespace package and hides errors.

**Tests and checks:**
- Run the tests in a container. System `python3` and `.venv` have no pytest:
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`
  The dagu server needs auth that this sandbox lacks, and plan 11 found no jobscout test DAG. If one exists, use it instead.
- CI is `.github/workflows/test.yml`: `pytest` runs on every push, and `image` runs only on `main`.
- Plan lint: `sh scripts/plan-index.sh --lint docs/plans/12-jobscout-icm-restructure.md`. Index: `sh scripts/plan-index.sh` and `sh scripts/plan-index.sh --check`.
- Link check, added in step 7: `python3 -I _tools/links.py .`. Copy the script from `/home/openchamber/.config/opencode/skills/icm-architect/scripts/links.py`. Before the change it reports `11 files, 29 links and inputs checked, 0 broken`.

## Steps
- [x] 1. Create the branch and copy the plan into the repo
  Files:
    - Create: `docs/plans/12-jobscout-icm-restructure.md` (copy of this file, frontmatter `status: in-progress`)
    - Modify: `docs/plans/11-jobscout-linkedin-visibility.md` (the `Next: none` in the header line only)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - `git fetch origin && git switch -c agent/jobscout-icm-restructure origin/main`.
    - Copy the file.
    - In plan 11, replace `Next: none` with `Next: [12. jobscout: ICM restructure into numbered stage packages](12-jobscout-icm-restructure.md)`.
    - Run `sh scripts/plan-index.sh`.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and `sh scripts/plan-index.sh --lint docs/plans/12-jobscout-icm-restructure.md` exits 0.
  Risk: none.
  Escalate if: `git log -1 origin/main` is not at or after `9cc3aec`, or `docs/plans/12-*.md` already exists.

- [x] 2. Move the shared modules to `jobscout/_shared/`
  Files:
    - Create: `jobscout/_shared/__init__.py` (empty)
    - Create: `jobscout/_shared/settings.py`, `jobscout/_shared/db.py`, `jobscout/_shared/llm.py`, `jobscout/_shared/schema.sql`, `jobscout/_shared/defaults/settings.yaml`, `jobscout/_shared/defaults/profile.yaml` (all via `git mv` from `jobscout/`)
    - Delete: `jobscout/settings.py`, `jobscout/db.py`, `jobscout/llm.py`, `jobscout/schema.sql`, `jobscout/defaults/settings.yaml`, `jobscout/defaults/profile.yaml` (removed by the `git mv`)
    - Modify: the import lines of every file that `grep` (in Done when) lists. These are `jobscout/cli.py`, `jobscout/decide.py`, `jobscout/runner.py`, `jobscout/scheduler.py`, `jobscout/tailor.py`, `jobscout/telegram.py`, `jobscout/web/app.py`, `jobscout/sources/linkedin.py` and most test files in `tests/`.
  Change: move the files and rewrite the imports as described in Context. No other edits.
  Done when:
    - The pytest container command passes.
    - `grep -rnE "jobscout\.(settings|db|llm)\b|from jobscout import [^(]*\b(settings|db|llm)\b" jobscout tests --include=*.py` prints nothing.
    - The multi-line import lists in `runner.py` and `web/app.py` no longer name `db` or `settings`.
  Risk: this touches more than 5 files. The edits are mechanical import lines only.
  Escalate if: a test fails for a reason other than an import path, or any code outside an import line has to change.

- [x] 3. Move the collect modules to `jobscout/s01_collect/`
  Files:
    - Create: `jobscout/s01_collect/__init__.py` (empty)
    - Create: `jobscout/s01_collect/normalize.py`, `jobscout/s01_collect/filters.py`, `jobscout/s01_collect/sources/__init__.py`, `jobscout/s01_collect/sources/jobspy_src.py`, `jobscout/s01_collect/sources/usajobs.py`, `jobscout/s01_collect/sources/linkedin.py` (`git mv jobscout/sources jobscout/s01_collect/sources` and the two modules)
    - Delete: `jobscout/normalize.py`, `jobscout/filters.py`, `jobscout/sources/jobspy_src.py`, `jobscout/sources/usajobs.py`, `jobscout/sources/linkedin.py` (removed by the `git mv`)
    - Modify: the import lines of every file the Done-when `grep` lists. These are `jobscout/cli.py`, `jobscout/runner.py`, `jobscout/score.py`, `jobscout/telegram.py`, `jobscout/web/app.py` and the tests that import `normalize`, `filters` or `sources`.
    - Modify: `tests/test_cli.py` line 37: change the logger name `"jobscout.sources.jobspy_src"` to `"jobscout.s01_collect.sources.jobspy_src"`.
  Change: move the files and rewrite the imports as in Context.
  Done when:
    - The pytest container command passes.
    - `grep -rnE "jobscout\.(sources|normalize|filters)\b|from jobscout import [^(]*\b(normalize|filters)\b" jobscout tests --include=*.py` prints nothing.
  Risk: `linkedin.py` has two lazy importers, in `cli.py` and `telegram.py`. A missed lazy import only fails at runtime. The grep catches it.
  Escalate if: `tests/test_linkedin.py` or `tests/test_smoke_linkedin.py` fails after the imports are fixed.

- [x] 4. Move the scoring modules to `jobscout/s02_score/`
  Files:
    - Create: `jobscout/s02_score/__init__.py` (empty)
    - Create: `jobscout/s02_score/skills.py`, `jobscout/s02_score/score.py`, `jobscout/s02_score/decide.py` (via `git mv`)
    - Delete: `jobscout/skills.py`, `jobscout/score.py`, `jobscout/decide.py` (removed by the `git mv`)
    - Modify: the import lines in `jobscout/cli.py`, `jobscout/runner.py`, `jobscout/tailor.py`, `jobscout/factcheck.py`, `jobscout/web/app.py` and the tests the Done-when `grep` lists
  Change: move the files and rewrite the imports. `score.py` now imports `from jobscout.s01_collect import filters` and `from jobscout.s02_score import skills`. `decide.py` imports `from jobscout._shared import llm` and `from jobscout.s02_score import skills`.
  Done when:
    - The pytest container command passes.
    - `grep -rnE "jobscout\.(skills|score|decide)\b|from jobscout import [^(]*\b(skills|score|decide)\b" jobscout tests --include=*.py` prints nothing.
  Risk: none beyond the import edits.
  Escalate if: anything other than an import line must change.

- [x] 5. Move tailoring to `jobscout/s03_tailor/` and Telegram to `jobscout/s04_notify/`
  Files:
    - Create: `jobscout/s03_tailor/__init__.py`, `jobscout/s04_notify/__init__.py` (empty)
    - Create: `jobscout/s03_tailor/tailor.py`, `jobscout/s03_tailor/factcheck.py`, `jobscout/s03_tailor/render.py`, `jobscout/s03_tailor/prompts/tailor.md`, `jobscout/s04_notify/telegram.py` (via `git mv`)
    - Delete: `jobscout/tailor.py`, `jobscout/factcheck.py`, `jobscout/render.py`, `jobscout/prompts/tailor.md`, `jobscout/telegram.py` (removed by the `git mv`)
    - Modify: the import lines in `jobscout/cli.py`, `jobscout/runner.py`, `jobscout/web/app.py` and the tests the Done-when `grep` lists
  Change: move the files and rewrite the imports.
  Done when:
    - The pytest container command passes.
    - `grep -rnE "jobscout\.(tailor|factcheck|render|telegram)\b|from jobscout import [^(]*\b(tailor|factcheck|render|telegram)\b" jobscout tests --include=*.py` prints nothing.
    - `ls jobscout` shows only `__init__.py`, `_shared`, `s01_collect`, `s02_score`, `s03_tailor`, `s04_notify`, `runner.py`, `scheduler.py`, `cli.py` and `web`.
  Risk: `tailor.PROMPT` (`Path(__file__).parent / "prompts" / "tailor.md"`) breaks if `prompts/` doesn't move with it. The tailoring tests read it.
  Escalate if: a test fails on a missing prompt or template file.

- [x] 6. Move the entry points to `jobscout/app/` and update every command that names them
  Files:
    - Create: `jobscout/app/__init__.py` (empty)
    - Create: `jobscout/app/runner.py`, `jobscout/app/scheduler.py`, `jobscout/app/cli.py`, `jobscout/app/web/__init__.py`, `jobscout/app/web/app.py`, `jobscout/app/web/templates/` (all 7 templates; via `git mv`)
    - Delete: `jobscout/runner.py`, `jobscout/scheduler.py`, `jobscout/cli.py`, `jobscout/web/app.py` (removed by the `git mv`)
    - Modify: `Dockerfile` (the `CMD` line), `README.md` (every `python -m jobscout.cli`)
    - Modify: `/home/openchamber/.opencode/plan/guide-jobscout-deploy.md` (outside the repo, not committed: every `python -m jobscout.cli`)
  Change:
    - Move the files. Rewrite the imports in `scheduler.py` (`from jobscout.app import runner`), `web/app.py` (`from jobscout.app import runner, scheduler`) and every test that imports `cli`, `runner` or `web.app` (for example `from jobscout.app.web.app import app`, `from jobscout.app import cli, runner`).
    - `jobscout/app/scheduler.py` `run_child`: change the subprocess argument `"jobscout.runner"` to `"jobscout.app.runner"`.
    - `jobscout/app/runner.py` line 1 docstring: `python -m jobscout.app.runner`.
    - `jobscout/app/cli.py`: line 1 docstring `python -m jobscout.app.cli …`, and `argparse.ArgumentParser(prog="jobscout.app.cli")`.
    - `Dockerfile`: `CMD ["uvicorn", "jobscout.app.web.app:app", "--host", "0.0.0.0", "--port", "8790"]`.
    - `README.md` and the deploy guide: replace `python -m jobscout.cli` with `python -m jobscout.app.cli` everywhere. README lines 26, 32, 38, 46, 52, 74, 80 and 118 have it; the guide has 6 matches.
  Done when:
    - The pytest container command passes.
    - `grep -rnE "jobscout\.(cli|runner|scheduler|web)\b" jobscout tests README.md Dockerfile /home/openchamber/.opencode/plan/guide-jobscout-deploy.md` prints nothing. Lines under `docs/plans/` are history; leave them.
    - `docker build -t jobscout-restructure-test . && docker run --rm jobscout-restructure-test python -c "import jobscout.app.web.app, jobscout.app.runner, jobscout.app.cli"` exits 0.
  Risk: the app now starts from a new path. A compose `command:` override on ubuntu02 would still name the old one (see step 9's user check).
  Escalate if: the image import check fails, or a test relies on the string `jobscout.runner`.

- [x] 7. Add a `CONTEXT.md` contract to each package folder
  Files:
    - Create: `jobscout/_shared/CONTEXT.md`, `jobscout/s01_collect/CONTEXT.md`, `jobscout/s02_score/CONTEXT.md`, `jobscout/s03_tailor/CONTEXT.md`, `jobscout/s04_notify/CONTEXT.md`, `jobscout/app/CONTEXT.md`
    - Create: `_tools/links.py` (copy of `/home/openchamber/.config/opencode/skills/icm-architect/scripts/links.py`, unchanged)
  Change:
    - Write each file with these sections, in order:
      - `# <folder> - <the job in five words>`
      - `One job: …`
      - `## Inputs`
      - `Do NOT load: …`
      - `## Process`
      - `## Outputs`
      - `## Check`
    - Keep each file under 60 lines. Read the cited code before you write. The code wins over this table if they disagree; say so in your summary.
    - Under `## Inputs`, put only real paths in backticks: relative to the file (`sources/usajobs.py`, `../_shared/settings.py`) or to the repo root. Write code names (functions, columns) without backticks there, because `links.py` treats a backticked `a.b` as a path. Mark settings and schema lines as `Reference (every run):`.
    - Content per folder:

    | Folder | Called by | Outputs | Check |
    |---|---|---|---|
    | `_shared` | every stage. Settings and profile YAML live in the `kv` table; the `defaults/` files are copied there on first start (`_load` in `settings.py`) | `Settings`, `Profile`, `connect()` and the `jobs`, `runs`, `kv`, `applied`, `tailorings` tables in `schema.sql` | `tests/test_settings.py`, `tests/test_db.py` |
    | `s01_collect` | `app/runner.py` `collect()` and `collect_linkedin()`; then `run()` dedupes with `normalize.dedup_key` and filters with `filters.apply` | job dicts with the 16 keys in `JOB_COLUMNS` (`../app/runner.py`), stored as `jobs` rows with `grp` `unscored`, or `review` for unclear location | `tests/test_sources.py`, `tests/test_filters.py`, `tests/test_normalize.py`, `tests/test_linkedin.py`; by hand: `python -m jobscout.app.cli smoke` |
    | `s02_score` | `app/runner.py` `score_unscored()`: `score.code_score`, then `decide.run`, then `score.group` | `jobs.grp` set to `match`, `reach`, `skip`, `review` or still `unscored`, plus `score_json` and `decision_json` | `tests/test_score.py`, `tests/test_skills.py`, `tests/test_decide.py`, `tests/test_escalate.py`, `tests/test_eval.py`; by hand: the Jobs page, `cli label` and `cli eval` |
    | `s03_tailor` | the web routes `/jobs/{job_id}/tailor`, `/jobs/{job_id}/rewrite` and `/tailorings/{tailoring_id}/approve` in `app/web/app.py`, started by the user, not by the runner | `tailorings` rows and a PDF under `JOBSCOUT_OUTPUT` | `tests/test_tailor_select.py`, `tests/test_factcheck.py`, `tests/test_render.py`, `tests/test_import_profile.py`; by hand: approving the draft on the tailor page |
    | `s04_notify` | the end of `app/runner.py` `main()` (`send_run_summary`); the `lifespan` thread in `app/web/app.py` (`poll_forever`) for button presses | Telegram messages; `jobs.status` changes from button presses | `tests/test_telegram.py` |
    | `app` | Docker `CMD` (uvicorn); `scheduler.py` cron runs `python -m jobscout.app.runner`; the `cli.py` commands | a `runs` row per run with `summary_json` | `tests/test_runner.py`, `tests/test_cli.py`, `tests/test_smoke_linkedin.py` |

    - In `s01_collect/CONTEXT.md`, add a `## Adding a source` section:
      - A source is one module in `sources/` with `collect(settings) -> list[dict]` that returns dicts with the 16 `JOB_COLUMNS` keys.
      - It logs and swallows per-search errors.
      - Register it in both `collect()` in `../app/runner.py` and `_sources()` in `../app/cli.py`.
      - Add a fixture under `tests/fixtures/` and a test in `tests/test_sources.py`. Tests never touch the network.
    - Under `Do NOT load`, name the later stages' folders and `app/web/templates/`.
  Done when: `python3 -I _tools/links.py .` exits 0, and each new `CONTEXT.md` is at most 60 lines (`wc -l jobscout/*/CONTEXT.md`).
  Risk: a contract that restates code drifts. Point at functions; do not copy logic.
  Escalate if: a cited function or route name does not exist in the moved code.

- [x] 8. Add the root `AGENTS.md`, the root `CONTEXT.md` and a test for the link check
  Files:
    - Create: `AGENTS.md`, `CONTEXT.md`
    - Create: `tests/test_docs_links.py`
  Change:
    - `AGENTS.md` is the entry file: at most 60 lines, routing only, no content. Sections:
      - `# jobscout` and one sentence ("Self-hosted job search, scoring and resume tailoring for one user; one container, FastAPI + HTMX, SQLite.").
      - `## Where things live`: a table with one row per folder in the Context target tree, plus `tests/`, `docs/plans/` (plans; status in `docs/plans/_index.md`) and `_tools/` (`links.py`).
      - `## Route by task`: a table. Rows:
        - add or fix a job source → `jobscout/s01_collect/CONTEXT.md`
        - keep/drop filter → same
        - scoring or the LLM decision → `jobscout/s02_score/CONTEXT.md`
        - tailoring or PDF → `jobscout/s03_tailor/CONTEXT.md`
        - Telegram → `jobscout/s04_notify/CONTEXT.md`
        - a settings key, the profile or the schema → `jobscout/_shared/CONTEXT.md`
        - web page, CLI command or schedule → `jobscout/app/CONTEXT.md`
        - the pipeline order → `CONTEXT.md`
        - plan status → `docs/plans/_index.md`
        Use markdown links.
      - `## Rules`:
        - the import rule from Context
        - the test command
        - `python3 -I _tools/links.py .`
        - "a new plan is copied into `docs/plans/` and `scripts/plan-index.sh` regenerates `_index.md`"
      - `## Where this breaks ICM`:
        - folders are `sNN_` because Python can't import a name that starts with a digit
        - stages hand off through SQLite rows (`jobs.grp`, `tailorings`), not files in `output/`, so run status lives in the database and the person's check is the web UI
    - `CONTEXT.md` (root) lists the pipeline in order, at most 40 lines:
      - `app/runner.py` `main()`: LinkedIn lookups → collect (s01) → `run()` filter and insert (s01) → `score_unscored()` (s02) → `send_run_summary()` (s04)
      - then, started by the user: tailoring (s03)
      - Link each stage's `CONTEXT.md`.
    - `tests/test_docs_links.py`:
      ```python
      import subprocess
      import sys
      from pathlib import Path

      ROOT = Path(__file__).resolve().parent.parent


      def test_doc_links_resolve():
          r = subprocess.run(
              [sys.executable, "-I", str(ROOT / "_tools" / "links.py"), str(ROOT), "--skip", "plans"],
              capture_output=True, text=True,
          )
          assert r.returncode == 0, r.stdout + r.stderr
      ```
      The test skips `docs/plans/`: finished plans 02, 04, 05, 06, 07 and 10 link to absolute host paths (`/home/openchamber/.opencode/plan/...`) that exist on the host but not in a container or CI, and those plans are out of scope. `--skip` only stops scanning files inside `plans/`; links into `docs/plans/` from other files (such as AGENTS.md → `_index.md`) are still checked.
  Done when:
    - The pytest container command passes, including `test_doc_links_resolve`.
    - `python3 -I _tools/links.py .` on the host still exits 0 (full check, plans included).
    - `wc -l AGENTS.md` is at most 60.
    - A cold read works: from `AGENTS.md`, "where do I add a job source" lands on `jobscout/s01_collect/CONTEXT.md` in one link.
  Risk: none.
  Escalate if: `links.py` reports broken links in old `docs/plans/` files that this plan didn't touch. Report them; don't edit those plans.

- [x] 9. Close the plan and open a draft PR
  Files:
    - Modify: `docs/plans/12-jobscout-icm-restructure.md` (frontmatter and checkboxes)
    - Modify: `docs/plans/_index.md` (regenerated)
  Change:
    - Set the frontmatter to `status: done` and tick every step. Run `sh scripts/plan-index.sh`.
    - Push the branch and open a draft PR into `main` titled "ICM restructure: stage packages, AGENTS.md and CONTEXT.md contracts". Never merge it.
    - In the PR body, list these user steps:
      1. Before merging, on ubuntu02, run `grep -n "command\|jobscout\." /opt/stacks/jobscout/compose.yaml` (or wherever the jobscout compose file lives). If a `command:` names `jobscout.web.app`, change it to `jobscout.app.web.app` or remove it.
      2. After the merge, CI publishes `:latest`. Pull it and redeploy the stack.
      3. Run `docker exec jobscout python -m jobscout.app.cli smoke`. It should print one line per source, as before.
      4. Use `python -m jobscout.app.cli` from now on. `jobscout.cli` no longer exists.
  Done when: `sh scripts/plan-index.sh --check` exits 0, and CI on the PR shows `pytest` passing and `image` skipped.
  Risk: none.
  Escalate if: CI `pytest` fails while the local container run passed.

## Out of scope
- Any change to behavior, settings keys or the database schema.
- New job sources and configurable per-site searches. Those are plan 13.
- Splitting `tests/` per stage. Tests stay flat in `tests/`; only their imports change.
- Editing finished plans under `docs/plans/` (00–11), apart from plan 11's `Next:` line.
- Shims or aliases at the old module paths.
