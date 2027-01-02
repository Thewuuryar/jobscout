# jobscout

Self-hosted job search, scoring and resume tailoring for one user. It collects job postings, scores them against your profile and tailors your resume to the ones worth applying to. It runs as a single container (FastAPI + HTMX, SQLite).

See the design reference: [docs/plans/00-jobscout-design.md](docs/plans/00-jobscout-design.md)

## Build

```
docker build -t jobscout .
```

Each push to `main` that passes the tests publishes `ghcr.io/thewuuryar/jobscout:latest` and `ghcr.io/thewuuryar/jobscout:sha-<short sha>`. The homelab stack pulls `:latest`. To fetch it by hand: `docker pull ghcr.io/thewuuryar/jobscout:latest`.

## Environment variables

Secrets and deployment settings are environment variables only. Copy `.env.example` and fill in the values (the LinkedIn ones are optional until the LinkedIn plan).

For testing only, `JOBSCOUT_NO_AUTH=1` turns the web login off (only the exact value 1 works). Every page then shows a red "Login is off" banner and the log shows a warning at startup. Delete the line and restart the container before real use.

## Commands

Run these inside the running container.

- Hit each enabled source once (first title, first place, 3 results) and print a count and any errors per source. Writes nothing to the database:

  ```
  docker exec jobscout python -m jobscout.app.cli smoke
  ```

- Collect, filter and save one source now (no scoring). The name is one of the source names listed under [Sources](#sources):

  ```
  docker exec jobscout python -m jobscout.app.cli collect --source neogov
  ```

- Score unscored jobs now:

  ```
  docker exec jobscout python -m jobscout.app.cli score
  ```

- Rescore every job except applied and rejected (one model call per job; it stops 2 minutes before `schedule.run_timeout_min`, so run it again if jobs are left):

  ```
  docker exec jobscout python -m jobscout.app.cli score --all
  ```

  The jobs page has the same actions in its Sources panel. A manual source run doesn't score; the next scheduled run or a score button does. NEOGOV still fetches each employer at most once per `min_hours`, so a second click soon after collects little.

- Check the LinkedIn accounts instead of the other sources (see [LinkedIn](#linkedin)). Needs a terminal, so use `-it`:

  ```
  docker exec -it jobscout python -m jobscout.app.cli smoke --linkedin
  ```

- Add already-applied URLs to the `applied` table (the CSV needs a `url` column; duplicates and blank rows are ignored) and print how many were new:

  ```
  docker exec jobscout python -m jobscout.app.cli import-applied /path/in/container/applied.csv
  ```

  Copy the file in first, for example `docker cp applied.csv jobscout:/tmp/applied.csv`.

- Save a job and your label (`match`, `reach` or `skip`) to `/data/labeled/<id>.json` (folder set by `JOBSCOUT_LABELED`). An unknown job id is an error:

  ```
  docker exec jobscout python -m jobscout.app.cli label 42 match
  ```

- Re-run the grouping on every labeled job with the stored scores and print a confusion matrix (rows = your label, columns = result; `other` counts review and unscored) and the accuracy. Needs no network:

  ```
  docker exec jobscout python -m jobscout.app.cli eval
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
  docker exec jobscout python -m jobscout.app.cli import-profile /tmp/inventory.md /tmp/resume.pdf
  ```

- Ask the model for a `skills:` list in the settings format, based on your profile and the required parts of the 50 newest jobs (`--jobs` changes the number). Paste what you want to keep into the settings page:

  ```
  docker exec jobscout python -m jobscout.app.cli seed-skills --jobs 50
  ```

To tailor a resume, open a job and press **Tailor** (`/jobs/<id>/tailor`):

1. The page shows the resume picked in code: per role, up to 5 bullets that match the job's required skills first.
2. **Rewrite with LLM** (optionally with a cover letter) makes one model call (`models.tailor`). The page shows a side-by-side diff and the fact-check problems: a skill you do not hold, a number that is not in the original text, or a banned term such as "AAP". **Approve** stays disabled while there are problems; **Retry** rewrites again.
3. **Approve** builds the PDF with RenderCV (single column, `classic` theme) and sets the job status to `tailored`. **Approve plain** builds the PDF from the code-picked resume with no model call.
4. After rendering, the page has the download link, the cover letter with a copy button, the apply link and your answer bank.

PDFs are written to `/output/<job id>-<company>-<YYYYMMDD>.pdf` (folder set by `JOBSCOUT_OUTPUT`). On the server that is `/opt/stacks/jobscout/output`, which is backed up.

## LinkedIn

Logged-in LinkedIn is off until you set `linkedin.enabled` in the settings. It uses two accounts, each with its own browser profile:

- **main** opens https://www.linkedin.com/jobs/, follows its "Jobs based on your preferences" and "Jobs that match your profile" links, runs one search built from your titles and places, and opens the job pages listed there. Jobs LinkedIn marks "Top applicant" show a Top applicant badge in the job list.
- **mock** only looks up the employer's apply link, and only for LinkedIn jobs you shortlist.

Set these environment variables (see `.env.example`). An account without both of its variables is skipped:

- `LINKEDIN_MAIN_EMAIL`, `LINKEDIN_MAIN_PASSWORD`
- `LINKEDIN_MOCK_EMAIL`, `LINKEDIN_MOCK_PASSWORD`
- `JOBSCOUT_LINKEDIN_DIR`: where the browser profiles are kept (`/linkedin` in the container, `/opt/stacks/jobscout/linkedin` on the server)

Caps and delays:

- Each account has a daily cap in the settings: `linkedin.main_pages_per_day` (default 10) counts `/jobs/`, the two lists and the own search, 4 pages per run. Job pages are not counted, but a run opens at most 30 new job pages. `linkedin.mock_lookups_per_day` counts apply-link lookups. Days are counted in Pacific time.
- The tool waits a random 1.5–3 s per card, 3–5 s after a page load, 2–4 s between pages, 5–8 s between collections and 2 s between apply-link lookups. After an HTTP 429 it waits 60–120 s and tries once more.

Pauses: a captcha, a checkpoint or a second HTTP 429 pauses that account for 24 hours. Every page then shows a banner, and the `/linkedin` page has a **Resume now** button. The tool never solves a captcha. A captcha or checkpoint pause saves the page as /linkedin/<account>-blocked.html (on the server /opt/stacks/jobscout/linkedin/), with its URL on the first line, so you can check whether the block was real. LinkedIn loads an invisible reCAPTCHA on normal pages; that alone doesn't count as a captcha. A list page that shows no job cards is saved as /linkedin/main-no-cards.html, and a /jobs/ page without one of the two links as /linkedin/main-no-links.html. Both are listed as run errors. Every saved page is also kept in /linkedin/saved/ with the time in its name (the newest 10 per kind).

A run lists every enabled LinkedIn account that is paused or failed to log in as an error (for example linkedin_main: paused (captcha shown)), so the run shows as error until the account is ok again.

Login: the first run (or the smoke command) logs in with the saved email and password. If LinkedIn asks for a PIN, the account goes to `needs_pin` and the banner says so. Open `/linkedin`, type the PIN and submit it within 10 minutes. After that the login is kept in the browser profile. When the login or PIN form can't be found, the account goes to `needs_login`, and the page is saved as `/linkedin/<account>-login-failed.html` (on the server `/opt/stacks/jobscout/linkedin/`) to help fix the selectors.

To check the setup, run `docker exec -it jobscout python -m jobscout.app.cli smoke --linkedin`. It runs only this check, and it works before you enable LinkedIn. It logs in both accounts, reads the preferences list with main (no job pages), then prints `preferences cards: N` and each account's state, for example `main: ok` or `mock: needs_pin (...)`. An account without credentials shows `not configured`. A paused account is reported and skipped. It saves no jobs and changes no settings; it only updates the account state. Exit code 0 means every configured account is `ok` and at least one card was found. Open `/linkedin` when it tells you to enter a PIN.

To see what JobScout gets from a LinkedIn page, run `docker exec -it jobscout python -m jobscout.app.cli linkedin-capture jobs` (or `own-search`, or a full LinkedIn URL with `--name NAME`). It logs in as main, opens the page, waits 15 s, and saves it as `/linkedin/main-capture-NAME.html` (on the server `/opt/stacks/jobscout/linkedin/`). It also prints counts of a few job markers. It counts as one page against `linkedin.main_pages_per_day`. Don't commit captures: they contain your name and session data.

`/opt/stacks/jobscout/linkedin` is not backed up. After a restore, logging in again takes about two minutes.

Terms of service: you accept the risk that LinkedIn's terms do not allow automated access and may restrict an account. The tool uses only these two accounts, never solves captchas and never imports cookies from other tools.

## Sources

Each source is searched with the shared `titles` and `places` and is checked again by the keep/drop filter.

- **JobSpy** (`sources.jobspy_sites`, `results_per_search`, `hours_old`): job boards such as Indeed.
- **USAJOBS** (`sources.usajobs`, `usajobs_series`): federal jobs. Needs `USAJOBS_API_KEY`; without it the source is skipped.
- **NEOGOV** (`sources.neogov`): governmentjobs.com and schooljobs.com RSS feeds, one per employer in `agencies`. Each employer is fetched at most once per `min_hours` (default 20). NEOGOV's robots.txt and terms ban robots; you accept that for personal use.
- **EdJoin** (`sources.edjoin`): California K-12 jobs from the EdJoin search, for the listed `counties`, up to `rows` per search.
- **HigherEdJobs** (`sources.higheredjobs`): the national IT category feeds in `categories`. The feed has no description or salary, so these jobs land in Review (`no description (HigherEdJobs feed)`) without scoring.
- **ATS boards** (`sources.ats_boards`): company job boards on Greenhouse, Ashby, Lever and SmartRecruiters. Add `slug: Company name` under `greenhouse`, `ashby`, `lever` or `smartrecruiters`; all four are empty by default. The slug is in the careers URL: `boards.greenhouse.io/<slug>`, `jobs.ashbyhq.com/<slug>`, `jobs.lever.co/<slug>` or `jobs.smartrecruiters.com/<CompanyId>` (case-sensitive).
- **Adzuna** (`sources.adzuna`): job search API. Needs `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (free at developer.adzuna.com); without them the source is skipped. Some pay is Adzuna's estimate, which the filter ignores.
- **We Work Remotely** (`sources.weworkremotely`): the DevOps/Sysadmin RSS feed (`categories`), jobs that are USA-only or open worldwide.
- **Himalayas** (`sources.himalayas`): remote jobs open to the US.
- **RemoteOK** (`sources.remoteok`): remote jobs. Each job links back to Remote OK, as its terms require.
- **LinkedIn**: see [LinkedIn](#linkedin).

Override the titles or places for one site under `sources.overrides`. The site name is one of `jobspy`, `usajobs`, `neogov`, `edjoin`, `higheredjobs`, `ats_boards`, `adzuna`, `weworkremotely`, `himalayas`, `remoteok` or `linkedin_main`. Only `titles` and `places` can be overridden. The override applies to that site's search and to the keep/drop filter for its jobs:

```
sources:
  overrides:
    usajobs: {places: [{name: "Los Angeles, CA", radius_miles: 40}]}
```

To add a NEOGOV employer, add its slug to `sources.neogov.agencies`. The slug is the part after `/careers/` in the employer's job-board URL (for `https://www.governmentjobs.com/careers/lacounty` it is `lacounty`).

On the jobs page each job shows its site and its collector (`indeed · jobspy`; one name when they are equal). The page filters by collector, any column header sorts (click again to reverse), and Posted shows the job's age (`~… (first seen)` when the source gives no date).

## Tuning

Label about 30 jobs with `label <job_id> <match|reach|skip>`, picking a mix of good, borderline and bad ones. Then run `eval`. If it disagrees with your labels, change the cutoffs in settings (`cutoffs`: `match_min`, `reach_min`, `reach_max_years_short`, `confidence_min`) and run `eval` again. Repeat until it agrees with the labels. `eval` uses the stored scores and decisions, so it needs no network and no new model calls.

### See, judge and test how jobs are scored

- **Turn AI off** in the nav (the `ai_enabled:` line in settings) makes scoring code only, with the `code_only:` cutoffs and title skip-words. It disables every model button and leaves tailoring with Approve as is.
- **Score selected** on the Jobs list scores the ticked jobs with code or with AI.
- A job's page shows the rule steps, the query sent and the model output. Older jobs show recomputed steps until Rescore all. `Ask the model` on any job page makes one escalation call and keeps your verdict if you gave one.
- The new pages call a model only when you press Ask the model or Ask LLM for changes, or tick Call the model in the tester. While AI is on, scoring runs call the decision model once per new job as before.
- Reject or Mark as match with a reason moves the job, and Rescore all leaves it.
- `/score/test` edits the settings and the model query (`query:`) and tests them on saved jobs without saving; then Save as default.
- `/score/analyze` compares groups with your verdicts, labels and status changes and suggests cutoff and seniority changes without a model. In Tune code-only scoring it suggests `code_only` cutoffs and title skip-words, optionally learning from the AI's groups. Ask LLM for changes sends your reasons in one call; every change it proposes is checked and opened in the tester, never applied by itself.
