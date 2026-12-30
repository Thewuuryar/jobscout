---
status: reference
---
# 00. jobscout design (reference)
Every design decision for jobscout, agreed with the user on 2026-12-30. Plans 02, 04, 05 and 06 implement it. When a plan step and this file disagree, the step wins on what to build now, and this file wins on behaviour.

## Why
JobNavigator (github.com/vesaias/JobNavigator) burns tokens because it sends every scraped job, plus every resume, to Claude Sonnet. jobscout does collecting, filtering and most scoring in plain code, makes one cheap decision-model call per job, and makes chat-LLM calls only when the user presses a button.

## Decisions
- **Host**: ubuntu02 (192.168.1.13). Local models only through Ollama on the Mac mini (192.168.1.31:11434). No models inside the container (no GLiNER, no embedding models).
- **AI calls**: everything goes through the LiteLLM proxy with a jobscout virtual key. Decisions use `POST {LITELLM_BASE_URL}/v1/systemone` (System One format). Chat uses the OpenAI Python client: `OpenAI(base_url=LITELLM_BASE_URL, api_key=LITELLM_API_KEY)`. The model for each task is a setting, never hard-coded.
- **Decision models**: `jev` (TypeSafe API direct, `typesafe/jev-1.14.0` with `TYPESAFE_API_KEY`; switched from OpenRouter in plan 03) with LiteLLM fallback to `clef-flash-local` (Ollama on the Mac). Rejected: Cloudflare clef-flash.
- **System One response shape**: `{"model", "answers": {<q>: {"type", "noul"|"choice"|"score", "confidence", "probabilities", "legend"}}, "usage"}`. A `score` answer is a float with a `legend` mapping `"0"`, `"1"`… to the criteria labels. A `noul` without `confidence` uses `max(p, 1-p)`.
- **Model weak spots**: Jev is unreliable at counting and dates. Salary, years of experience, dates and skill coverage are computed in code, never asked of the model.
- **One container**: one service `jobscout` runs FastAPI + HTMX (web, port 8790), the APScheduler 3 scheduler, and a Telegram polling thread. Each scrape/score pass runs as a child process (`python -m jobscout.runner`) with a timeout, so a hung scrape cannot freeze the web page. Rejected: separate web and worker services.
- **Image**: base `mcr.microsoft.com/playwright/python:v1.66.0-noble`, with `playwright==1.66.0` pinned in `requirements.txt` to match the image.
- **Storage**: SQLite in WAL mode at `/data/jobscout.db` (env `JOBSCOUT_DB`). Settings and profile are each one YAML text blob in the `kv` table, edited in one YAML editor on the web page and validated by pydantic when saved, with errors shown in place. Defaults are written on first start. The profile has YAML export and import. Rejected: per-field forms, config files in Git.
- **Secrets**: environment variables only (Komodo or the host `.env`), never in SQLite. The settings page shows each one as "set" or "missing".
- **Auth**: one shared password (`APP_PASSWORD`) via HTTP basic auth on every route except `/healthz`, plus the NPM proxy with the `lan` access list.
- **Sources**: JobSpy (`python-jobspy==1.5.1`: indeed, linkedin guest search, google), the USAJobs API, and logged-in LinkedIn through Playwright only (plan 06). Rejected: the `linkedin-api` fork (its upstream was deleted), ZipRecruiter (blocked in JobSpy 1.5.1), an autofill extension.
- **Location**: settings list places, each with a radius. Each (title, place) pair is its own search using the source's radius. Remote jobs get a separate search with `is_remote=True` and location "United States". Afterwards the filter checks only state and city text. Rejected: geocoding.
- **Filters**:
  - titles with variants
  - a seniority deny-list
  - pay floor: hourly ×2080, and a job drops only if its listed max is below the floor; missing pay, or Glassdoor `salary_source == "estimated"`, counts as unknown and ranks lower
  - whitelist ranks higher; strict mode shows only the whitelist
  - blacklist always drops
  - already-applied URLs drop
- **Groups**:
  - **Match**: title fits, ≥75% of required skills held, no blockers.
  - **Within reach** (`reach`): title fits or is close, 50–75% held, ≤2 years short, no blockers.
  - **Skip**: everything else, or any hard blocker.
  - **Review**: any used decision answer with confidence < 0.7, or unclear remote/hybrid wording.
  - **Unscored**: not scored yet, or the decision call failed (retried next run).

  The cutoffs live in settings and get tuned on about 30 labeled jobs.
- **Skill dictionary**: lives in settings and includes skills the user does NOT have (`held: false`), so gaps can be found. Each entry has `aliases`, `held`, `never`, and `kind: skill|cert`. It is seeded by one LLM pass, then edited by the user.
- **Required section only**: postings are split at headings into required and preferred parts. Coverage counts only skills in the required part; if there is no heading, the whole text counts.
- **Review → Ask LLM**: nothing escalates on its own. Each Review job has an "Ask LLM" button that sends that one job to the `escalation` chat model.
- **Profile**:
  - contents: roles, bullets, extra-context bullets (left out of the base resume), and the answer bank
  - bullet skill tags come automatically from the skill dictionary; manual tags only override them
  - claim only what is in the profile
  - write "Ansible Tower", never "AAP" (`banned_terms`)
- **Tailoring**:
  1. Code picks and orders the bullets.
  2. One optional chat call returns JSON with a summary, up to 4 rewritten bullets and an optional cover letter.
  3. A fact check rejects unknown skills, unknown numbers and banned terms.
  4. The user approves a side-by-side diff (stdlib `difflib`) before the PDF is built.
- **Output**: PDF only, made by the RenderCV CLI (`rendercv render <file.yaml> -o <dir>`), single column. DOCX comes later, only if an application asks for it.
- **Writing voice** (goes in the tailoring prompt):
  - Use: plain, factual wording; concrete specifics (counts, dates, product names); short "why" clauses with "so" and "which"; few adjectives; medium-length sentences.
  - Avoid: groups of three adjectives, stock phrases ("end to end", "drove adoption"), long lists in one sentence, every bullet built the same way, spelled-out common acronyms, flashy headings.
- **Telegram**: a new bot just for jobscout, polling with raw `urllib.request`, copied from email-triage (`/home/openchamber/workspaces/homelab/stacks/ubuntu02/email-triage/triage.py`: helper at lines 115-116, loop at 338-382, `getUpdates` with `timeout=25`). After each run it sends one message per new Match job, with inline buttons Shortlist / Skip / Open. No bot library.
- **LinkedIn** (plan 06): one Playwright persistent profile per account.
  - **Main account**: reads only the Recommended and Top applicant collections, ≤5 pages a day.
  - **Mock account**: only looks up the employer's apply link, and only for jobs the user shortlists.
  - **Safety**: a daily cap per account. A captcha, a checkpoint or a second HTTP 429 in a run pauses that account for 24 h and shows a banner. It never solves captchas. A PIN box on the web page handles login checks. JobNavigator's cookies are not imported.
  - **Delays**: 1.5–3 s per card, 3–5 s per page load, 2–4 s between pages, 5–8 s between collections, 60–120 s after a 429, 2 s between apply-link lookups.
  - **ToS**: the user accepts the LinkedIn terms-of-service risk.
- **No cleanup job**: old jobs stay in the database; their statuses hide them.
- **Schedule**: a cron string in settings, timezone `America/Los_Angeles`, plus a "Run now" button. Only one run at a time.
- **Deploy**: like email-triage. The homelab compose file `stacks/ubuntu02/jobscout/compose.yaml` has `build: /opt/src/jobscout`, a checkout of this repo on ubuntu02. No GHCR and no image build in Actions. CI runs only pytest.
- **Files on ubuntu02**: `/opt/stacks/jobscout/{data,output,linkedin}`. Restic backs up `data` and `output` with the container stopped; `linkedin` is not backed up.
- **Tests**: pytest on saved fixtures. CI never scrapes a site or calls a model. A manual `python -m jobscout.cli smoke` hits each source once.

## Database tables
Created by `jobscout/schema.sql` with `CREATE TABLE IF NOT EXISTS`:
- `jobs(id INTEGER PRIMARY KEY, dedup_key TEXT UNIQUE, source TEXT, source_id TEXT, url TEXT, apply_url TEXT, title TEXT, company TEXT, location_text TEXT, state TEXT, city TEXT, remote_type TEXT, salary_min REAL, salary_max REAL, salary_interval TEXT, salary_source TEXT, description TEXT, posted_at TEXT, first_seen TEXT, status TEXT DEFAULT 'new', grp TEXT, score_json TEXT, decision_json TEXT, review_reason TEXT, llm_note TEXT)`
- `runs(id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, status TEXT, summary_json TEXT)`
- `kv(key TEXT PRIMARY KEY, value TEXT)`: holds `settings_yaml`, `profile_yaml`, and LinkedIn account state.
- `applied(url TEXT PRIMARY KEY)`
- `tailorings(id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id), created_at TEXT, draft_json TEXT, diff_html TEXT, approved INTEGER DEFAULT 0, pdf_path TEXT)`

Status values: new, shortlisted, tailored, applied, interview, rejected, ghosted, skipped. `grp` values: match, reach, skip, review, unscored.

## Environment variables
Use these exact names everywhere: `HOST_IP`, `APP_PASSWORD`, `PUBLIC_URL`, `TZ`, `JOBSCOUT_DB`, `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `USAJOBS_API_KEY`, `USAJOBS_EMAIL`, `LINKEDIN_MAIN_EMAIL`, `LINKEDIN_MAIN_PASSWORD`, `LINKEDIN_MOCK_EMAIL`, `LINKEDIN_MOCK_PASSWORD`. The LinkedIn ones are optional until plan 06.

## Plans in run order
| # | Repo | Plan | Branch | Base |
|---|---|---|---|---|
| 01 | homelab | LiteLLM decision models | agent/litellm-decisions | main |
| 02 | jobscout | Collect and filter | agent/jobscout-collect | main |
| 03 | homelab | jobscout stack and inventory | agent/jobscout-stack | agent/litellm-decisions |
| 04 | jobscout | Scoring, Review, Telegram | agent/jobscout-scoring | agent/jobscout-collect |
| 05 | jobscout | Profile, tailoring, PDF | agent/jobscout-tailoring | agent/jobscout-scoring |
| 06 | jobscout | Logged-in LinkedIn | agent/jobscout-linkedin | agent/jobscout-tailoring |
