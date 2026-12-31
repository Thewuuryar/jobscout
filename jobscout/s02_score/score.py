"""Code score and group assignment: everything about a job that plain code can decide."""
import re

from jobscout.s02_score import skills
from jobscout.s01_collect import filters

_CLEARANCE_RE = re.compile(
    r"\b(TS/SCI|top secret|secret clearance|active clearance|public trust)\b", re.I
)


def code_score(job, settings) -> dict:
    text = job.get("description") or ""
    required_text, preferred_text = skills.split_sections(text)
    required = skills.find_skills(required_text, settings.skills)
    preferred = skills.find_skills(preferred_text, settings.skills) - required
    held = {n for n in required if settings.skills[n].held}
    missing = required - held
    years = skills.years_required(text)
    blockers = sorted(n for n in required if settings.skills[n].never)
    if not settings.has_clearance and _CLEARANCE_RE.search(text):
        blockers.append("clearance")
    return {
        "required": sorted(required),
        "preferred": sorted(preferred),
        "held": sorted(held),
        "missing": sorted(missing),
        "coverage": len(held) / len(required) if required else 1.0,
        "title_exact": filters.title_close(job.get("title"), settings)[1],
        "years_short": max(0, years - settings.years_experience) if years else 0,
        "blockers": blockers,
    }


def _present(decision, question):
    answer = decision.get(question)
    return None if answer is None else float(answer["value"])


def group(code, decision, settings) -> tuple[str, str | None]:
    """Return (grp, review_reason) for a job's code score and decision answers."""
    cutoffs = settings.cutoffs
    if code["blockers"]:
        return "skip", None
    if decision is None:
        return "unscored", None
    for question, answer in decision.items():
        if answer.get("confidence", 1.0) < cutoffs.confidence_min:
            return "review", f"low confidence on {question}"
    seniority = decision.get("seniority")
    if seniority is not None and seniority["value"] not in settings.seniority_allowed:
        return "skip", None
    clearance = _present(decision, "clearance_required")
    if clearance is not None and clearance >= 0.5 and not settings.has_clearance:
        return "skip", None
    remote = _present(decision, "remote_usa_ok")
    if remote is not None and remote < 0.5:
        return "skip", None
    for n, name in enumerate(code["missing"][:3], start=1):
        must = _present(decision, f"must_have_{n}")
        if settings.skills[name].kind == "cert" and must is not None and must >= 0.5:
            return "skip", None
    title = _present(decision, "title_relevant")
    if title is not None and title < 0.5:
        return "skip", None
    if code["coverage"] >= cutoffs.match_min and code["title_exact"]:
        return "match", None
    if (
        code["coverage"] >= cutoffs.reach_min
        and code["years_short"] <= cutoffs.reach_max_years_short
    ):
        return "reach", None
    return "skip", None
