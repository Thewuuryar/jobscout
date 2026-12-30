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

### Exporting applied URLs from JobNavigator

Export your applied jobs from JobNavigator, or copy their posting URLs, into a CSV whose first line is `url`, with one URL per line:

```
url
https://www.linkedin.com/jobs/view/123456789
https://example.com/careers/job/42
```

Other columns are allowed and ignored.
