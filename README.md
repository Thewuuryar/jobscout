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

## Profile and tailoring

Your resume facts live in the profile (YAML) on the web page `/profile`. Two commands help fill the profile and the skill list. Both print their result and never save anything: you review the output and paste it into the page.

- Turn an experience inventory or an old resume (`.pdf`, `.txt`, `.md`) into profile YAML. One model call (`models.seed`); the output is checked against the profile format and any errors are printed after it:

  ```
  docker exec jobscout python -m jobscout.cli import-profile /tmp/inventory.md /tmp/resume.pdf
  ```

- Ask the model for a `skills:` list in the settings format, based on your profile and the required parts of the 50 newest jobs (`--jobs` changes the number). Paste what you want to keep into the settings page:

  ```
  docker exec jobscout python -m jobscout.cli seed-skills --jobs 50
  ```

To tailor a resume, open a job and press **Tailor** (`/jobs/<id>/tailor`):

1. The page shows the resume picked in code: per role, up to 5 bullets that match the job's required skills first.
2. **Rewrite with LLM** (optionally with a cover letter) makes one model call (`models.tailor`). The page shows a side-by-side diff and the fact-check problems: a skill you do not hold, a number that is not in the original text, or a banned term such as "AAP". **Approve** stays disabled while there are problems; **Retry** rewrites again.
3. **Approve** builds the PDF with RenderCV (single column, `classic` theme) and sets the job status to `tailored`. **Approve plain** builds the PDF from the code-picked resume with no model call.
4. After rendering, the page has the download link, the cover letter with a copy button, the apply link and your answer bank.

PDFs are written to `/output/<job id>-<company>-<YYYYMMDD>.pdf` (folder set by `JOBSCOUT_OUTPUT`). On the server that is `/opt/stacks/jobscout/output`, which is backed up.

## Tuning

Label about 30 jobs with `label <job_id> <match|reach|skip>`, picking a mix of good, borderline and bad ones. Then run `eval`. If it disagrees with your labels, change the cutoffs in settings (`cutoffs`: `match_min`, `reach_min`, `reach_max_years_short`, `confidence_min`) and run `eval` again. Repeat until it agrees with the labels. `eval` uses the stored scores and decisions, so it needs no network and no new model calls.
