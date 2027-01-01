"""Code score and group assignment: everything about a job that plain code can decide."""
import json
import re
from datetime import datetime, timezone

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


def trace_group(code, decision, settings) -> tuple[str, str | None, list[dict]]:
    """Return (grp, review_reason, steps): the group plus each rule checked, in order.

    Each step is {"rule", "outcome", "detail"}; outcome is "pass" or the group the
    rule decided. The deciding step is always the last one.
    """
    cutoffs = settings.cutoffs
    steps: list[dict] = []

    def step(rule, outcome, detail):
        steps.append({"rule": rule, "outcome": outcome, "detail": detail})
        return outcome != "pass"

    if step(
        "blockers",
        "skip" if code["blockers"] else "pass",
        f"blockers: {', '.join(code['blockers'])}" if code["blockers"] else "none",
    ):
        return "skip", None, steps
    if step(
        "decision",
        "unscored" if decision is None else "pass",
        "model call failed" if decision is None else "model answered",
    ):
        return "unscored", None, steps
    low = next(
        (
            (q, a["confidence"])
            for q, a in decision.items()
            if a.get("confidence", 1.0) < cutoffs.confidence_min
        ),
        None,
    )
    if low:
        step(
            "confidence",
            "review",
            f"{low[0]} confidence {low[1]:.2f} < {cutoffs.confidence_min}",
        )
        return "review", f"low confidence on {low[0]}", steps
    step("confidence", "pass", f"all answers >= {cutoffs.confidence_min}")
    seniority = decision.get("seniority")
    if seniority is None:
        step("seniority", "pass", "not asked")
    elif seniority["value"] not in settings.seniority_allowed:
        step(
            "seniority",
            "skip",
            f"{seniority['value']} not in {list(settings.seniority_allowed)}",
        )
        return "skip", None, steps
    else:
        step("seniority", "pass", f"{seniority['value']} allowed")
    clearance = _present(decision, "clearance_required")
    if clearance is None:
        step("clearance", "pass", "not asked")
    elif clearance >= 0.5 and not settings.has_clearance:
        step(
            "clearance",
            "skip",
            f"clearance_required {clearance:.2f} >= 0.5 and you have no clearance",
        )
        return "skip", None, steps
    else:
        step("clearance", "pass", f"clearance_required {clearance:.2f}")
    remote = _present(decision, "remote_usa_ok")
    if remote is None:
        step("remote", "pass", "not asked")
    elif remote < 0.5:
        step("remote", "skip", f"remote_usa_ok {remote:.2f} < 0.5")
        return "skip", None, steps
    else:
        step("remote", "pass", f"remote_usa_ok {remote:.2f}")
    checked = []
    for n, name in enumerate(code["missing"][:3], start=1):
        must = _present(decision, f"must_have_{n}")
        if must is None:
            continue
        kind = settings.skills[name].kind
        label = f"must_have_{n} ({name}, {kind}) {must:.2f}"
        if kind == "cert" and must >= 0.5:
            step("must_have", "skip", f"{label} >= 0.5")
            return "skip", None, steps
        checked.append(label)
    step("must_have", "pass", "; ".join(checked) if checked else "not asked")
    title = _present(decision, "title_relevant")
    if title is None:
        step("title", "pass", "not asked")
    elif title < 0.5:
        step("title", "skip", f"title_relevant {title:.2f} < 0.5")
        return "skip", None, steps
    else:
        step("title", "pass", f"title_relevant {title:.2f}")
    coverage = code["coverage"]
    if coverage >= cutoffs.match_min and code["title_exact"]:
        step(
            "match",
            "match",
            f"coverage {coverage:.0%} >= {cutoffs.match_min:.0%} and title exact",
        )
        return "match", None, steps
    step(
        "match",
        "pass",
        f"coverage {coverage:.0%} (needs >= {cutoffs.match_min:.0%}), "
        f"title exact: {code['title_exact']}",
    )
    if coverage >= cutoffs.reach_min and code["years_short"] <= cutoffs.reach_max_years_short:
        step(
            "reach",
            "reach",
            f"coverage {coverage:.0%} >= {cutoffs.reach_min:.0%} and years short "
            f"{code['years_short']} <= {cutoffs.reach_max_years_short}",
        )
        return "reach", None, steps
    if coverage < cutoffs.reach_min:
        step("reach", "pass", f"coverage {coverage:.0%} < {cutoffs.reach_min:.0%}")
    else:
        step(
            "reach",
            "pass",
            f"years short {code['years_short']} > {cutoffs.reach_max_years_short}",
        )
    step("fallthrough", "skip", "no rule matched")
    return "skip", None, steps


def trace_group_code(code, settings, title) -> tuple[str, None, list[dict]]:
    """Like trace_group, for AI off: the group from code answers only, never review or unscored."""
    cutoffs = settings.code_only
    steps: list[dict] = []

    def step(rule, outcome, detail):
        steps.append({"rule": rule, "outcome": outcome, "detail": detail})
        return outcome != "pass"

    step("mode", "pass", "code only: no model answers used")
    if step(
        "blockers",
        "skip" if code["blockers"] else "pass",
        f"blockers: {', '.join(code['blockers'])}" if code["blockers"] else "none",
    ):
        return "skip", None, steps
    hit = next(
        (
            w
            for w in cutoffs.title_skip_words
            if re.search(r"\b" + re.escape(w) + r"\b", title or "", re.I)
        ),
        None,
    )
    if step(
        "title_skip",
        "skip" if hit else "pass",
        f'title has "{hit}"' if hit else "no skip words",
    ):
        return "skip", None, steps
    coverage = code["coverage"]
    if coverage >= cutoffs.match_min and code["title_exact"]:
        step(
            "match",
            "match",
            f"coverage {coverage:.0%} >= {cutoffs.match_min:.0%} and title exact",
        )
        return "match", None, steps
    step(
        "match",
        "pass",
        f"coverage {coverage:.0%} (needs >= {cutoffs.match_min:.0%}), "
        f"title exact: {code['title_exact']}",
    )
    if coverage >= cutoffs.reach_min and code["years_short"] <= cutoffs.reach_max_years_short:
        step(
            "reach",
            "reach",
            f"coverage {coverage:.0%} >= {cutoffs.reach_min:.0%} and years short "
            f"{code['years_short']} <= {cutoffs.reach_max_years_short}",
        )
        return "reach", None, steps
    if coverage < cutoffs.reach_min:
        step("reach", "pass", f"coverage {coverage:.0%} < {cutoffs.reach_min:.0%}")
    else:
        step(
            "reach",
            "pass",
            f"years short {code['years_short']} > {cutoffs.reach_max_years_short}",
        )
    step("fallthrough", "skip", "no rule matched")
    return "skip", None, steps


def trace_json(steps, call=None, mode="ai") -> str:
    """The stored trace for one scored job: when, how, each rule checked, the model call."""
    return json.dumps(
        {
            "scored_at": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "steps": steps,
            "call": call or None,
        }
    )


def group(code, decision, settings) -> tuple[str, str | None]:
    """Return (grp, review_reason) for a job's code score and decision answers."""
    grp, reason, _ = trace_group(code, decision, settings)
    return grp, reason
