# jobscout

Self-hosted job search, scoring and resume tailoring for one user; one container, FastAPI + HTMX, SQLite.

## Where things live

| Folder | Job |
|---|---|
| `jobscout/_shared/` | Settings, profile, database connection and model client for every stage |
| `jobscout/s01_collect/` | Fetch, clean and filter jobs from each source |
| `jobscout/s02_score/` | Give each unscored job a code score, a model decision and a group |
| `jobscout/s03_tailor/` | Build a fact-checked resume draft for one job and render it to PDF |
| `jobscout/s04_notify/` | Telegram messages for new matches and button presses |
| `jobscout/app/` | Run the stages in order on a schedule; web pages and CLI |
| `tests/` | pytest suite; tests never touch the network |
| `docs/plans/` | Plans; status in `docs/plans/_index.md` |
| `_tools/` | `links.py`, the markdown link checker |

## Route by task

| If the task is about | Read |
|---|---|
| adding or fixing a job source | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| the keep/drop filter | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| scoring or the LLM decision | [s02_score](jobscout/s02_score/CONTEXT.md) |
| tailoring or the PDF | [s03_tailor](jobscout/s03_tailor/CONTEXT.md) |
| Telegram | [s04_notify](jobscout/s04_notify/CONTEXT.md) |
| a settings key, the profile or the schema | [_shared](jobscout/_shared/CONTEXT.md) |
| a web page, CLI command or schedule | [app](jobscout/app/CONTEXT.md) |
| the pipeline order | [CONTEXT.md](CONTEXT.md) |
| plan status | [plans index](docs/plans/_index.md) |

## Rules

- Import rule: a stage imports from `jobscout._shared` and from earlier stages only, never from a later one. `jobscout.app` may import anything. (s04_notify lazily imports the s01_collect linkedin source; that is an earlier stage, so it is allowed.)
- Test command (tests need a container; system python and .venv have no pytest):
  `docker run --rm -v "$PWD":/app -w /app python:3.12 sh -c "pip install -q -r requirements.txt && python -m pytest -q"`
- Link check: `python3 -I _tools/links.py .`
- A new plan is copied into `docs/plans/` and `scripts/plan-index.sh` regenerates `_index.md`.
- Commands run as `python -m jobscout.app.cli ...` and `python -m jobscout.app.runner`.

## Where this breaks ICM

- Folders are `sNN_` because Python can't import a name that starts with a digit.
- Stages hand off through SQLite rows (`jobs.grp`, `tailorings`), not files in `output/`. Run status lives in the database, and the person's check is the web UI.
