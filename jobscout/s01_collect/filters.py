"""Plain-code filters: decide whether a collected job is kept, and why not if dropped."""
import re

from jobscout.s01_collect import normalize

# shortcut: fixed cutoff, tune after the first week of runs
TITLE_CLOSE_MIN = 0.5

_LEVEL_WORDS = {"senior", "sr", "lead", "staff", "principal", "ii", "iii"}
_NON_US_RE = re.compile(r"\b(?:EU|UK|Canada|India|LATAM|EMEA|APAC)\b", re.I)


def _tokens(text):
    return re.findall(r"\w+", (text or "").lower())


def title_close(title, settings):
    """Return (close, exact) for a posting title against the configured titles and variants."""
    drop = _LEVEL_WORDS | {w.lower() for w in settings.seniority_deny}
    tokens = [t for t in _tokens(title) if t not in drop]
    if not tokens:
        return False, False
    wanted = set(tokens)
    close = False
    for key, variants in settings.titles.items():
        for candidate in [key, *variants]:
            cand = _tokens(candidate)
            if not cand:
                continue
            if cand == tokens:
                return True, True
            union = wanted | set(cand)
            if len(wanted & set(cand)) / len(union) >= TITLE_CLOSE_MIN:
                close = True
    return close, False


def _has_word(word, text):
    return bool(re.search(rf"\b{re.escape(word)}\b", text or "", re.I))


def _place_states(settings):
    states = set()
    for place in settings.places:
        state = normalize.parse_location(place.name)[1]
        if state:
            states.add(state)
    return states


def _location_ok(job, settings):
    remote = job.get("remote_type")
    state = (job.get("state") or "").upper()
    if remote == "remote":
        text = f"{job.get('location_text') or ''} {job.get('title') or ''}"
        if _NON_US_RE.search(text):
            return False
        ok = {s.upper() for s in settings.remote_states_ok}
        return not state or state in ok
    if remote in ("hybrid", "onsite"):
        return not state or state in _place_states(settings)
    return True


def _pay_ok(job, settings):
    if job.get("salary_source") == "estimated":
        return True
    _, high = normalize.annual_pay(
        job.get("salary_min"), job.get("salary_max"), job.get("salary_interval")
    )
    return high is None or high >= settings.pay_floor_annual


def apply(job, settings, conn) -> tuple[bool, str]:
    """Return (keep, reason); reason is "" when kept."""
    company = (job.get("company") or "").strip().lower()
    title = job.get("title") or ""
    companies = settings.companies
    if company and company in {c.strip().lower() for c in companies.blacklist}:
        return False, "blacklist"
    if companies.strict_whitelist and company not in {
        c.strip().lower() for c in companies.whitelist
    }:
        return False, "not whitelisted"
    if any(_has_word(w, title) for w in settings.seniority_deny):
        return False, "seniority"
    if not title_close(title, settings)[0]:
        return False, "title"
    if not _location_ok(job, settings):
        return False, "location"
    if not _pay_ok(job, settings):
        return False, "pay"
    urls = [u for u in (job.get("url"), job.get("apply_url")) if u]
    for url in urls:
        if conn.execute("SELECT 1 FROM applied WHERE url=?", (url,)).fetchone():
            return False, "applied"
    return True, ""
