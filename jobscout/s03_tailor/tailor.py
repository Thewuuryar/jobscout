"""Tailoring, code part: tag bullets, pick and order them, and seed the skill dictionary."""
import difflib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from pydantic import BaseModel, TypeAdapter, ValidationError

from jobscout._shared import db, llm
from jobscout.s02_score import skills
from jobscout._shared.settings import DEFAULTS, Profile, Settings, _validate

log = logging.getLogger(__name__)

MAX_BULLETS = 5
MAX_REWRITTEN = 4
PROMPT = Path(__file__).parent / "prompts" / "tailor.md"
SEED_JOB_CHARS = 1500

SEED_SYSTEM = (
    "You build a skill dictionary for a job search tool. Rules: list the skills, tools and "
    "certifications that appear in the job postings or in the candidate profile. Set "
    "held: true only for a skill the profile shows; every other skill is held: false so "
    "gaps can be found. Use the canonical name as the key and put other spellings in aliases. "
    "Set kind to cert for certifications, else skill. Set never: true only for a skill "
    "the candidate refuses to work with, which the profile does not say, so leave it false. "
    "Never use the term AAP; write Ansible Tower.\n"
    "Reply with only YAML of this shape, no commentary:\n"
    "skills:\n"
    "  Ansible:\n"
    "    aliases: [Ansible Tower]\n"
    "    held: true\n"
    "    never: false\n"
    "    kind: skill"
)


IMPORT_SYSTEM = (
    "You turn resumes and notes into a candidate profile for a job search tool. Rules: copy "
    "facts word for word; invent nothing; one bullet per achievement; write Ansible Tower, "
    "never AAP.\n"
    "Reply with only YAML that matches this JSON schema, no commentary:\n"
)


def tag_bullets(profile, skills_map):
    """Copy of the profile with tags filled from the skill dictionary where tags is None."""
    out = profile.model_copy(deep=True)
    for role in out.roles:
        for b in role.bullets:
            if b.tags is None:
                b.tags = sorted(skills.find_skills(b.text, skills_map))
    return out


def select(profile, code, settings) -> dict:
    """Build the base resume dict: bullets picked and ordered for the job, skills listed."""
    profile = tag_bullets(profile, settings.skills)
    required, preferred = set(code["required"]), set(code["preferred"])
    roles = []
    for role in profile.roles:
        cands = [
            b for b in role.bullets if not b.extra or required & set(b.tags)
        ]
        cands.sort(
            key=lambda b: (-len(required & set(b.tags)), -len(preferred & set(b.tags)))
        )
        roles.append({
            "title": role.title,
            "org": role.org,
            "start": role.start,
            "end": role.end,
            "bullets": [{"id": b.id, "text": b.text} for b in cands[:MAX_BULLETS]],
        })
    held = {n for n, s in settings.skills.items() if s.held}
    in_job = (required | preferred) & held
    return {
        "name": profile.name,
        "contact": profile.contact.model_dump(),
        "summary": profile.summary,
        "roles": roles,
        "skills": sorted(in_job & held) + sorted(held - in_job),
        "education": list(profile.education),
        "certs": list(profile.certs),
    }


def _kv_text(conn, key, filename):
    """Saved YAML text, else the defaults. Never writes."""
    row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row["value"] if row is not None else (DEFAULTS / filename).read_text()


def _strip_fence(text):
    m = re.search(r"```(?:ya?ml)?[ \t]*\n(.*?)```", text, re.S | re.I)
    return (m.group(1) if m else text).strip()


def _check_skills(text):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return [f"invalid YAML: {e}"]
    if not isinstance(data, dict) or not isinstance(data.get("skills"), dict):
        return ["reply must be a mapping with a skills mapping"]
    try:
        TypeAdapter(Settings.model_fields["skills"].annotation).validate_python(data["skills"])
    except ValidationError as e:
        return [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        ]
    return []


def seed_skills(conn, n=50, client=None) -> tuple[str, list[str]]:
    """One chat call proposing a skills: YAML. Returns (yaml_text, errors). Writes nothing."""
    settings = Settings.model_validate(
        yaml.safe_load(_kv_text(conn, "settings_yaml", "settings.yaml"))
    )
    profile_yaml = _kv_text(conn, "profile_yaml", "profile.yaml")
    rows = conn.execute(
        "SELECT description FROM jobs ORDER BY id DESC LIMIT ?", (n,)
    ).fetchall()
    parts = [
        skills.split_sections(r["description"])[0].strip()[:SEED_JOB_CHARS] for r in rows
    ]
    jobs_text = "\n\n---\n\n".join(p for p in parts if p)
    messages = [
        {"role": "system", "content": SEED_SYSTEM},
        {
            "role": "user",
            "content": f"Profile:\n{profile_yaml}\n\nRequired parts of {len(parts)} "
            f"recent postings:\n{jobs_text}",
        },
    ]
    client = client or llm.chat_client()
    resp = client.chat.completions.create(model=settings.models.seed, messages=messages)
    text = _strip_fence(resp.choices[0].message.content or "")
    return text, _check_skills(text)


def import_profile(conn, files, client=None) -> tuple[str, list[str]]:
    """One chat call turning {file name: text} into a profile YAML. Returns (yaml_text, errors).

    Validates with the same function save_profile uses, but saves nothing.
    """
    settings = Settings.model_validate(
        yaml.safe_load(_kv_text(conn, "settings_yaml", "settings.yaml"))
    )
    docs = "\n\n".join(f"=== File: {name} ===\n{text}" for name, text in files.items())
    messages = [
        {"role": "system", "content": IMPORT_SYSTEM + json.dumps(Profile.model_json_schema())},
        {"role": "user", "content": docs},
    ]
    client = client or llm.chat_client()
    resp = client.chat.completions.create(model=settings.models.seed, messages=messages)
    text = _strip_fence(resp.choices[0].message.content or "")
    _, errors = _validate(Profile, text)
    return text, errors


class TailorError(Exception):
    pass


class RewrittenBullet(BaseModel):
    id: str
    text: str


class Rewrite(BaseModel):
    summary: str
    bullets: list[RewrittenBullet]
    cover_letter: str | None = None


def _original_bullets(resume) -> dict:
    return {b["id"]: b["text"] for role in resume["roles"] for b in role["bullets"]}


def _parse_rewrite(content, originals) -> Rewrite:
    reply = Rewrite.model_validate_json(content or "")
    if len(reply.bullets) > MAX_REWRITTEN:
        raise ValueError(f"{len(reply.bullets)} bullets, at most {MAX_REWRITTEN} allowed")
    unknown = [b.id for b in reply.bullets if b.id not in originals]
    if unknown:
        raise ValueError(f"unknown bullet ids {unknown}")
    return reply


def _diff_html(resume, draft, originals) -> str:
    old = [resume["summary"] or ""] + [originals[b["id"]] for b in draft["bullets"]]
    new = [draft["summary"]] + [b["text"] for b in draft["bullets"]]
    return difflib.HtmlDiff().make_table(old, new, fromdesc="Original", todesc="Rewritten")


def rewrite(job, resume, profile, settings, cover_letter, conn=None, client=None) -> dict:
    """One chat call rewriting the summary and up to 4 bullets, and optionally a cover letter.

    Stores a `tailorings` row and returns the draft
    {"summary", "bullets": [{"id", "text"}], "cover_letter", "tailoring_id"}, where
    `tailoring_id` is the new row's id. Raises TailorError when the call fails or the
    reply is invalid twice. `profile` is not sent; the resume already holds the facts.
    """
    originals = _original_bullets(resume)
    required, _ = skills.split_sections(job.get("description") or "")
    bullets = "\n".join(f"- {i}: {t}" for i, t in originals.items())
    messages = [
        {"role": "system", "content": PROMPT.read_text()},
        {
            "role": "user",
            "content": f"Job: {job.get('title')} at {job.get('company')}\n\n"
            f"Required part of the posting:\n{required.strip()}\n\n"
            f"Resume summary:\n{resume['summary']}\n\nBullets (id: text):\n{bullets}\n\n"
            f"Cover letter wanted: {'yes' if cover_letter else 'no'}",
        },
    ]
    client = client or llm.chat_client()
    reply = None
    for attempt in range(2):
        try:
            resp = client.chat.completions.create(
                model=settings.models.tailor,
                response_format={"type": "json_object"},
                messages=messages,
            )
        except Exception as e:
            raise TailorError(f"LLM call failed: {e}") from e
        try:
            reply = _parse_rewrite(resp.choices[0].message.content, originals)
            break
        except (ValidationError, ValueError, AttributeError, IndexError, TypeError) as e:
            log.error("tailor reply invalid (attempt %d): %s", attempt + 1, e)
    if reply is None:
        raise TailorError("LLM returned an invalid reply twice")
    draft = reply.model_dump()
    if not cover_letter:
        draft["cover_letter"] = None
    own = conn is None
    conn = conn or db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO tailorings(job_id, created_at, draft_json, diff_html) "
            "VALUES(?, ?, ?, ?)",
            (
                job["id"],
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                json.dumps(draft),
                _diff_html(resume, draft, originals),
            ),
        )
        conn.commit()
        return {**draft, "tailoring_id": cur.lastrowid}
    finally:
        if own:
            conn.close()
