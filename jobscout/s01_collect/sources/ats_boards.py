"""Collect postings from company boards on Greenhouse, Ashby, Lever and SmartRecruiters."""
import html
import logging
from datetime import datetime, timezone

from jobscout.s01_collect import filters, normalize
from . import _http, neogov

log = logging.getLogger(__name__)

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{slug}"
LEVER = "https://api.lever.co/v0/postings/{slug}"
SMARTRECRUITERS = "https://api.smartrecruiters.com/v1/companies/{cid}/postings"
SR_LIMIT = 100
SR_MAX_PAGES = 10

_ASHBY_INTERVALS = {"1 YEAR": "yearly", "1 HOUR": "hourly"}


def _workplace(value, title, location, description):
    key = (value or "").lower().replace("-", "").replace(" ", "")
    if key in ("remote", "hybrid", "onsite"):
        return key
    return normalize.remote_type(title, location, description, False)


def _job(source, source_id, url, apply_url, title, company, location_text, remote_type,
         description, posted_at, pay=None):
    city, state = normalize.parse_location(location_text)
    if pay:
        salary_min, salary_max, interval = pay
        salary_source = "direct_data"
    else:
        salary_min, salary_max, interval = normalize.parse_salary_text(description)
        salary_source = "description" if salary_min is not None else None
    return {
        "source": source,
        "source_id": str(source_id),
        "url": url,
        "apply_url": apply_url,
        "title": title,
        "company": company,
        "location_text": location_text,
        "state": state,
        "city": city,
        "remote_type": remote_type,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_interval": interval,
        "salary_source": salary_source,
        "description": description,
        "posted_at": posted_at,
    }


def map_greenhouse(data, company, settings) -> list[dict]:
    out = []
    for item in data.get("jobs") or []:
        title = (item.get("title") or "").strip()
        if not filters.title_close(title, settings)[0]:
            continue
        location_text = (item.get("location") or {}).get("name") or ""
        description = neogov.html_text(html.unescape(item.get("content") or ""))
        out.append(_job(
            "greenhouse", item["id"], item.get("absolute_url"), None, title,
            company or item.get("company_name"), location_text,
            _workplace(None, title, location_text, description), description,
            item.get("first_published"),
        ))
    return out


def _ashby_pay(item):
    for comp in (item.get("compensation") or {}).get("summaryComponents") or []:
        if comp.get("compensationType") != "Salary" or comp.get("currencyCode") != "USD":
            continue
        interval = _ASHBY_INTERVALS.get(comp.get("interval"))
        if interval and (comp.get("minValue") is not None or comp.get("maxValue") is not None):
            return comp.get("minValue"), comp.get("maxValue"), interval
        return None
    return None


def map_ashby(data, company, settings) -> list[dict]:
    out = []
    for item in data.get("jobs") or []:
        if not item.get("isListed", True):
            continue
        title = (item.get("title") or "").strip()
        if not filters.title_close(title, settings)[0]:
            continue
        location_text = item.get("location") or ""
        description = item.get("descriptionPlain") or ""
        remote = "remote" if item.get("isRemote") else _workplace(
            item.get("workplaceType"), title, location_text, description)
        out.append(_job(
            "ashby", item["id"], item.get("jobUrl"), item.get("applyUrl"), title, company,
            location_text, remote, description, item.get("publishedAt"), pay=_ashby_pay(item),
        ))
    return out


def map_lever(data, company, settings) -> list[dict]:
    out = []
    for item in data or []:
        title = (item.get("text") or "").strip()
        if not filters.title_close(title, settings)[0]:
            continue
        location_text = (item.get("categories") or {}).get("location") or ""
        description = item.get("descriptionPlain") or ""
        created = item.get("createdAt")
        posted_at = (datetime.fromtimestamp(created / 1000, timezone.utc).isoformat(timespec="seconds")
                     if created else None)
        out.append(_job(
            "lever", item["id"], item.get("hostedUrl"), item.get("applyUrl"), title, company,
            location_text, _workplace(item.get("workplaceType"), title, location_text, description),
            description, posted_at,
        ))
    return out


def map_smartrecruiters_list(data, settings) -> list[dict]:
    return [item for item in data.get("content") or []
            if filters.title_close(item.get("name") or "", settings)[0]]


def map_smartrecruiters_detail(detail, company) -> dict:
    title = (detail.get("name") or "").strip()
    loc = detail.get("location") or {}
    location_text = loc.get("fullLocation") or ""
    sections = (detail.get("jobAd") or {}).get("sections") or {}
    parts = [neogov.html_text((sections.get("jobDescription") or {}).get("text"))]
    quals = neogov.html_text((sections.get("qualifications") or {}).get("text"))
    if quals:
        parts.append(quals)
    description = "\n\n".join(parts)
    if loc.get("remote"):
        remote = "remote"
    elif loc.get("hybrid"):
        remote = "hybrid"
    else:
        remote = _workplace(None, title, location_text, description)
    return _job(
        "smartrecruiters", detail["id"], detail.get("postingUrl"), detail.get("applyUrl"), title,
        company, location_text, remote, description, detail.get("releasedDate"),
    )


def _smartrecruiters(cid, company, settings) -> list[dict]:
    items = []
    for page in range(SR_MAX_PAGES):
        offset = page * SR_LIMIT
        data = _http.get(
            SMARTRECRUITERS.format(cid=cid),
            params={"limit": SR_LIMIT, "offset": offset, "country": "us"},
        ).json()
        items += map_smartrecruiters_list(data, settings)
        if offset + SR_LIMIT >= (data.get("totalFound") or 0):
            break
    return [map_smartrecruiters_detail(_http.get(item["ref"]).json(), company) for item in items]


def _fetch(platform, slug, company, settings) -> list[dict]:
    if platform == "greenhouse":
        data = _http.get(GREENHOUSE.format(slug=slug), params={"content": "true"}).json()
        return map_greenhouse(data, company, settings)
    if platform == "ashby":
        data = _http.get(ASHBY.format(slug=slug), params={"includeCompensation": "true"}).json()
        return map_ashby(data, company, settings)
    if platform == "lever":
        data = _http.get(LEVER.format(slug=slug), params={"mode": "json"}).json()
        return map_lever(data, company, settings)
    return _smartrecruiters(slug, company, settings)


def collect(settings) -> list[dict]:
    out, seen = [], set()
    cfg = settings.sources.ats_boards
    for platform in ("greenhouse", "ashby", "lever", "smartrecruiters"):
        for slug, company in getattr(cfg, platform).items():
            try:
                jobs = _fetch(platform, slug, company, settings)
            except Exception:
                log.exception("ats_boards %s %s failed", platform, slug)
                continue
            for job in jobs:
                if job["url"] in seen:
                    continue
                seen.add(job["url"])
                out.append(job)
    return out
