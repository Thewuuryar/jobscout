# jobscout

Self-hosted job search, scoring and resume tailoring for one user. It collects job postings, scores them against your profile and tailors your resume to the ones worth applying to. It runs as a single container (FastAPI + HTMX, SQLite).

See the design reference: [docs/plans/00-jobscout-design.md](docs/plans/00-jobscout-design.md)

## Build

```
docker build -t jobscout .
```

## Environment variables

Secrets and deployment settings are environment variables only. Copy `.env.example` and fill in the values (the LinkedIn ones are optional until the LinkedIn plan).

## Commands

Run these inside the running container.

- Hit each enabled source once (first title, first place, 3 results) and print a count and any errors per source. Writes nothing to the database:

  ```
  docker exec jobscout python -m jobscout.cli smoke
  ```

- Add already-applied URLs to the `applied` table (the CSV needs a `url` column; duplicates and blank rows are ignored) and print how many were new:

  ```
  docker exec jobscout python -m jobscout.cli import-applied /path/in/container/applied.csv
  ```

  Copy the file in first, for example `docker cp applied.csv jobscout:/tmp/applied.csv`.

- Save a job and your label (`match`, `reach` or `skip`) to `/data/labeled/<id>.json` (folder set by `JOBSCOUT_LABELED`). An unknown job id is an error:

  ```
  docker exec jobscout python -m jobscout.cli label 42 match
  ```

- Re-run the grouping on every labeled job with the stored scores and print a confusion matrix (rows = your label, columns = result; `other` counts review and unscored) and the accuracy. Needs no network:

  ```
  docker exec jobscout python -m jobscout.cli eval
  ```

### Importing applied URLs

Put the posting URLs of jobs you already applied to into a CSV whose first line is `url`, with one URL per line:

```
url
https://www.linkedin.com/jobs/view/123456789
https://example.com/careers/job/42
```

Other columns are allowed and ignored.

## Tuning

Label about 30 jobs with `label <job_id> <match|reach|skip>`, picking a mix of good, borderline and bad ones. Then run `eval`. If it disagrees with your labels, change the cutoffs in settings (`cutoffs`: `match_min`, `reach_min`, `reach_max_years_short`, `confidence_min`) and run `eval` again. Repeat until it agrees with the labels. `eval` uses the stored scores and decisions, so it needs no network and no new model calls.
