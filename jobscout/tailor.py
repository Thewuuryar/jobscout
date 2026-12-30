"""Tailoring, code part: tag bullets, pick and order them, and seed the skill dictionary."""
import json
import re

import yaml
from pydantic import TypeAdapter, ValidationError

from jobscout import llm, skills
from jobscout.settings import DEFAULTS, Profile, Settings, _validate

MAX_BULLETS = 5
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
