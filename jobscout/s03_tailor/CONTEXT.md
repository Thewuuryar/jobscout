# s03_tailor - tailor a resume for one job

One job: build a fact-checked resume draft for one job and render it to PDF.

## Inputs

Reference (every run):
- `../_shared/settings.py`: Profile and Settings (models.tailor)
- `../_shared/schema.sql`: the tailorings table

Also:
- `tailor.py`: select, rewrite, tag_bullets, seed_skills, import_profile
- `factcheck.py`: check(draft, resume, profile, settings)
- `render.py`: pdf(resume, job), output_dir()
- `prompts/tailor.md`: the rewrite prompt
- `../s02_score/skills.py`: the skill dictionary matcher
- `../_shared/llm.py`: chat_client()

Called by: the web routes `/jobs/{job_id}/tailor`, `/jobs/{job_id}/rewrite` and `/tailorings/{tailoring_id}/approve` in `../app/web/app.py`. The user starts them. The runner never does.

Do NOT load: `../s01_collect/`, `../s04_notify/`, `../app/web/templates/` (unless editing the tailor page).

## Process

1. tailor.select picks and orders profile bullets for the job. It is code only.
2. tailor.rewrite asks the model for rewritten bullets and a cover letter, then builds a diff.
3. factcheck.check lists skills you do not hold, banned terms and numbers not in the source text (the words two to twelve count as numbers). New claims without a number are not checked in code; the prompt forbids them and the user reviews the diff.
4. On approval the route runs factcheck.check again. If it is clean, render.pdf writes the PDF. Approval is a user click.

## Outputs

- tailorings rows (draft_json, diff_html, approved, pdf_path).
- A PDF under JOBSCOUT_OUTPUT (render.output_dir).

## Check

- Run `python -m pytest tests/test_tailor_select.py tests/test_factcheck.py tests/test_render.py tests/test_import_profile.py`.
- By hand: approve the draft on the tailor page and open the PDF.
