"""Find jobs whose posting has closed: a capped link check, plus an age limit counted from last seen."""
import json
import time
from datetime import datetime, timedelta, timezone

import httpx

from jobscout.s01_collect.sources import _http, ats_boards

RECHECK_HOURS = 20
REQUEST_DELAY = 1.0
CHECK_TIMEOUT = 20
AGE_PREFIX = "not listed"
NEOGOV_MARKER = "Job posting is not found or expired"
REMOTEOK_MARKER = "Looks like this career opportunity is no longer available."

GH_JOB = ats_boards.GREENHOUSE + "/{id}"
LEVER_JOB = ats_boards.LEVER + "/{id}"
SR_JOB = ats_boards.SMARTRECRUITERS + "/{id}"

# Uses `jobs.` qualifiers: every query that includes it must select FROM jobs without an alias.
# It can be NULL (a NULL verdict), so queries test COALESCE(PROTECTED, 0).
PROTECTED = (
    "(jobs.status IN ('applied','interview','tailored') OR jobs.verdict='match' OR jobs.keep_open=1 "
    "OR EXISTS (SELECT 1 FROM tailorings t WHERE t.job_id=jobs.id) "
    "OR EXISTS (SELECT 1 FROM applied a WHERE a.url IN (jobs.url, jobs.apply_url)))"
)

GONE = (404, 410)


def _fetch(url):
    """(status or None, text, final url). A 4xx/5xx gives its status and no text; any other failure gives None."""
    try:
        resp = _http.get(url, timeout=CHECK_TIMEOUT)
        return resp.status_code, resp.text, str(resp.url)
    except httpx.HTTPStatusError as e:
        return e.response.status_code, "", url
    except Exception:
        return None, "", url


def _slug(platform, company, settings):
    want = "".join((company or "").lower().split())
    for slug, name in getattr(settings.sources.ats_boards, platform).items():
        if "".join(name.lower().split()) == want:
            return slug
    return None


def _unknown(source, code):
    return "unknown", f"{source} {code if code is not None else 'error'}"


def _check_api(job, settings, boards, template, key):
    source = job["source"]
    slug = _slug(source, job["company"], settings)
    if slug is None:
        return "unknown", f"{source} no board"
    code, text, _ = _fetch(template.format(**{key: slug}, id=job["source_id"]))
    if code in GONE:
        return "closed", f"{source} {code}"
    if code == 200:
        if source == "smartrecruiters":
            try:
                if json.loads(text).get("active") is False:
                    return "closed", "smartrecruiters inactive"
            except ValueError:
                pass
        return "open", f"{source} 200"
    return _unknown(source, code)


def _check_greenhouse(job, settings, boards):
    return _check_api(job, settings, boards, GH_JOB, "slug")


def _check_lever(job, settings, boards):
    return _check_api(job, settings, boards, LEVER_JOB, "slug")


def _check_smartrecruiters(job, settings, boards):
    return _check_api(job, settings, boards, SR_JOB, "cid")


def _check_ashby(job, settings, boards):
    slug = _slug("ashby", job["company"], settings)
    if slug is None:
        return "unknown", "ashby no board"
    if slug not in boards:
        code, text, _ = _fetch(ats_boards.ASHBY.format(slug=slug))
        ids = None
        if code == 200:
            try:
                ids = {str(j["id"]) for j in json.loads(text)["jobs"] if j.get("isListed", True)}
            except (ValueError, KeyError, TypeError):
                ids = None
        boards[slug] = ids
    ids = boards[slug]
    if ids is None:
        return "unknown", "ashby board error"
    if str(job["source_id"]) in ids:
        return "open", "ashby listed"
    return "closed", "not on ashby board"


def _check_url(job, marker=None):
    source = job["source"]
    code, text, _ = _fetch(job["url"])
    if code in GONE:
        return "closed", f"{source} {code}"
    if code == 200:
        if marker and marker in text:
            return "closed", f"{source} says expired"
        return "open", f"{source} 200"
    return _unknown(source, code)


def _check_edjoin(job, settings, boards):
    return _check_url(job)


def _check_neogov(job, settings, boards):
    return _check_url(job, NEOGOV_MARKER)


def _check_remoteok(job, settings, boards):
    return _check_url(job, REMOTEOK_MARKER)


CHECKERS = {
    "greenhouse": _check_greenhouse,
    "lever": _check_lever,
    "smartrecruiters": _check_smartrecruiters,
    "ashby": _check_ashby,
    "edjoin": _check_edjoin,
    "neogov": _check_neogov,
    "remoteok": _check_remoteok,
}


def check(job, settings, boards):
    """("closed"|"open"|"unknown", detail). `boards` caches Ashby listed ids per slug (None: fetch failed)."""
    return CHECKERS[job["source"]](job, settings, boards)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def sweep(conn, settings, now=None, sleep=time.sleep, dry_run=False):
    cfg = settings.closing
    if not cfg.enabled:
        return {"checked": 0, "closed": 0, "unknown": 0, "details": [],
                "skipped": "closing.enabled is false"}
    now = now or datetime.now(timezone.utc)
    now_s = _iso(now)
    result = {"checked": 0, "closed": 0, "unknown": 0, "details": []}

    def close(job_id, reason):
        if not dry_run:
            conn.execute("UPDATE jobs SET closed_at=?, closed_reason=? WHERE id=?", (now_s, reason, job_id))
        result["closed"] += 1
        result["details"].append([job_id, reason])

    cutoff = _iso(now - timedelta(days=cfg.max_age_days))
    reason = f"{AGE_PREFIX} for {cfg.max_age_days} days"
    aged = [r["id"] for r in conn.execute(
        f"SELECT id FROM jobs WHERE closed_at IS NULL AND COALESCE({PROTECTED}, 0)=0 "
        "AND COALESCE(last_seen, first_seen) < ? "
        "AND collector IN (SELECT collector FROM jobs GROUP BY collector "
        "HAVING MAX(COALESCE(last_seen, first_seen)) >= ?)",
        (cutoff, cutoff))]
    for job_id in aged:
        close(job_id, reason)

    recheck = _iso(now - timedelta(hours=RECHECK_HOURS))
    marks = ",".join("?" for _ in CHECKERS)
    rows = conn.execute(
        f"SELECT * FROM jobs WHERE closed_at IS NULL AND COALESCE({PROTECTED}, 0)=0 "
        f"AND source IN ({marks}) AND (checked_at IS NULL OR checked_at < ?) "
        "ORDER BY checked_at IS NOT NULL, checked_at, id LIMIT ?",
        (*CHECKERS, recheck, cfg.checks_per_run)).fetchall()
    boards = {}
    for job in rows:
        if job["id"] in aged:
            continue
        verdict, detail = check(job, settings, boards)
        sleep(REQUEST_DELAY)
        result["checked"] += 1
        strikes = job["close_strikes"] or 0
        if verdict == "closed":
            strikes += 1
            if strikes >= 2 or dry_run:
                close(job["id"], f"link: {detail}")
        elif verdict == "open":
            strikes = 0
        else:
            result["unknown"] += 1
        if not dry_run:
            conn.execute("UPDATE jobs SET close_strikes=?, checked_at=? WHERE id=?",
                         (strikes, now_s, job["id"]))
    if not dry_run:
        conn.commit()
    return result
