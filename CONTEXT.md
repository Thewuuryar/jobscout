# jobscout - pipeline order

The runner (`jobscout/app/runner.py`, function main) runs these steps in order. Each stage folder holds its own contract.

## Pipeline

| # | Step | Where | Contract |
|---|---|---|---|
| 1 | LinkedIn lookups | s01_collect | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| 2 | collect from each source, including the LinkedIn main account | s01_collect | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| 3 | run(): dedupe, filter, insert | s01_collect | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| 4 | score_unscored() | s02_score | [s02_score](jobscout/s02_score/CONTEXT.md) |
| 5 | closed.sweep(): mark closed jobs | s01_collect | [s01_collect](jobscout/s01_collect/CONTEXT.md) |
| 6 | send_run_summary() | s04_notify | [s04_notify](jobscout/s04_notify/CONTEXT.md) |

Steps 1-6 are one run, started by the schedule or by hand. main() also opens and closes the runs row (see [app](jobscout/app/CONTEXT.md)).

## Started by the user, not the runner

- Tailoring ([s03_tailor](jobscout/s03_tailor/CONTEXT.md)): the user starts it from a job page through the web routes. The runner never calls it.
- Telegram button presses are handled by a polling thread in the web app ([s04_notify](jobscout/s04_notify/CONTEXT.md)).

## Shared by all

Settings, profile, schema and model client: [_shared](jobscout/_shared/CONTEXT.md).

Stages hand off through SQLite rows, not files. Entry file: [AGENTS.md](AGENTS.md).
