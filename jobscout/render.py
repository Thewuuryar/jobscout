"""Render a resume dict (from tailor.select) to PDF with the RenderCV CLI."""
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import phonenumbers
import yaml

DATE_RE = re.compile(r"\d{4}(-\d{2}(-\d{2})?)?")
PRESENT = {"", "present", "current", "now"}


def output_dir() -> Path:
    return Path(os.environ.get("JOBSCOUT_OUTPUT", "/output"))


def _end(value):
    """RenderCV end_date for a free string, or None when it is not a recognised form."""
    value = (value or "").strip()
    if value.lower() in PRESENT:
        return "present"
    return value if DATE_RE.fullmatch(value) else None


def _start(value):
    value = (value or "").strip()
    return value if DATE_RE.fullmatch(value) else None


def _dates(role) -> dict:
    """start_date/end_date when both are usable, else one free-form `date` string."""
    start, end = _start(role.get("start")), _end(role.get("end"))
    if start and end:
        return {"start_date": start, "end_date": end}
    raw_start = (role.get("start") or "").strip()
    raw_end = (role.get("end") or "").strip()
    text = " – ".join(p for p in (raw_start, raw_end) if p)
    return {"date": text} if text else {}


def _phone(value):
    """International format for a US-default phone, or None: RenderCV rejects invalid numbers."""
    try:
        num = phonenumbers.parse(value or "", "US")
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def to_rendercv_yaml(resume) -> str:
    contact = resume.get("contact") or {}
    cv = {"name": resume["name"]}
    for key in ("email", "location"):
        if contact.get(key):
            cv[key] = contact[key]
    phone = _phone(contact.get("phone"))
    if phone:
        cv["phone"] = phone
    links = [u for u in contact.get("links") or [] if urlparse(u).scheme in ("http", "https")]
    if links:
        cv["website"] = links[0]
    sections = {}
    if resume.get("summary"):
        sections["summary"] = [resume["summary"]]
    roles = []
    for role in resume.get("roles") or []:
        entry = {"company": role["org"], "position": role["title"], **_dates(role)}
        if role.get("bullets"):
            entry["highlights"] = [b["text"] for b in role["bullets"]]
        roles.append(entry)
    if roles:
        sections["experience"] = roles
    if resume.get("skills"):
        sections["skills"] = [{"label": "Skills", "details": ", ".join(resume["skills"])}]
    if resume.get("certs"):
        sections["certifications"] = list(resume["certs"])
    if resume.get("education"):
        sections["education"] = list(resume["education"])
    cv["sections"] = sections
    return yaml.safe_dump(
        {"cv": cv, "design": {"theme": "classic"}},
        sort_keys=False, allow_unicode=True,
    )


def _slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "company"


def pdf(resume, job) -> str:
    """Render the resume and return the path of the PDF in the output folder.

    Raises subprocess.CalledProcessError, subprocess.TimeoutExpired or FileNotFoundError
    (rendercv missing); also FileNotFoundError when rendercv produced no PDF.
    """
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "cv.yaml"
        src.write_text(to_rendercv_yaml(resume), encoding="utf-8")
        subprocess.run(
            ["rendercv", "render", str(src), "-o", tmp, "--quiet"],
            check=True, timeout=120,
        )
        found = sorted(Path(tmp).glob("**/*.pdf"))
        if not found:
            raise FileNotFoundError("rendercv produced no PDF")
        out = output_dir()
        out.mkdir(parents=True, exist_ok=True)
        name = f"{job['id']}-{_slug(job.get('company'))}-{datetime.now():%Y%m%d}.pdf"
        dest = out / name
        shutil.copyfile(found[0], dest)
    return str(dest)
