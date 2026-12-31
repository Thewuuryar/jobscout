"""Collect California K-12 postings from EdJoin's JSON search and map them to `jobs` columns."""
import json
import logging
import re
from datetime import datetime, timezone

from jobscout.s01_collect import filters, normalize
from . import _http, neogov

log = logging.getLogger(__name__)

SEARCH = "https://www.edjoin.org/Home/LoadJobs"
POSTING = "https://www.edjoin.org/Home/JobPosting/{id}"
PARAMS = {
    "page": 1, "sort": "postingDate", "sortVal": 0, "order": "desc", "location": "",
    "searchType": "all", "regions": "", "jobTypes": "", "days": 0, "empType": "",
    "catID": 0, "onlineApps": "null", "recruitmentCenterID": 0, "stateID": 0,
    "regionID": 0, "districtID": 0, "searchID": 0,
}
INTERVALS = {
    "hourly": "hourly", "daily": "daily", "monthly": "monthly",
    "annually": "yearly", "yearly": "yearly", "annual": "yearly",
}

_LD_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.I | re.S)
_DATE_RE = re.compile(r"/Date\((-?\d+)\)/")


def _money(value):
    cleaned = re.sub(r"[^\d.]", "", value or "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _date(value):
    m = _DATE_RE.search(value or "")
    if not m:
        return None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, timezone.utc).date().isoformat()


def _salary(d):
    """(min, max, interval, source) from the structured fields, else the salaryInfo text."""
    lo = hi = interval = None
    if d.get("SalaryInfoSelect") == "Pay Range":
        lo, hi = _money(d.get("PayRangeFrom")), _money(d.get("PayRangeTo"))
        interval = INTERVALS.get((d.get("PayRangeDropdown") or "").strip().lower())
    elif (d.get("SingleRate") or "").strip():
        lo = hi = _money(d.get("SingleRate"))
        interval = INTERVALS.get((d.get("SingleRateDropdown") or "").strip().lower())
    if interval is not None and (lo is not None or hi is not None):
        return lo, hi, interval, "direct_data"
    lo, hi, interval = normalize.parse_salary_text(d.get("salaryInfo"))
    return lo, hi, interval, "description" if lo is not None or hi is not None else None


def map_item(d) -> dict:
    title = (d.get("positionTitle") or "").strip()
    city = d.get("city")
    location_text = f"{city}, CA"
    lo, hi, interval, salary_source = _salary(d)
    return {
        "source": "edjoin",
        "source_id": str(d.get("postingID")),
        "url": POSTING.format(id=d.get("postingID")),
        "apply_url": None,
        "title": title,
        "company": d.get("districtName"),
        "location_text": location_text,
        "state": "CA",
        "city": city,
        "remote_type": normalize.remote_type(title, location_text, "", False),
        "salary_min": lo,
        "salary_max": hi,
        "salary_interval": interval,
        "salary_source": salary_source,
        "description": "",
        "posted_at": _date(d.get("postingDate")),
    }


def posting_description(html):
    m = _LD_RE.search(html or "")
    if not m:
        return ""
    try:
        data = json.loads(m.group(1), strict=False)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    return neogov.html_text(data.get("description") or "")


def collect(settings) -> list[dict]:
    cfg = settings.sources.edjoin
    out, seen = [], set()
    for key, variants in settings.titles.items():
        for title in [key, *variants]:
            try:
                params = {**PARAMS, "rows": cfg.rows, "keywords": title}
                items = _http.get(SEARCH, params=params).json().get("data") or []
            except Exception:
                log.exception("edjoin search failed: title=%r", title)
                continue
            for d in items:
                if d.get("countyName") not in cfg.counties or d.get("postingID") in seen:
                    continue
                if not filters.title_close((d.get("positionTitle") or "").strip(), settings)[0]:
                    continue
                seen.add(d.get("postingID"))
                job = map_item(d)
                try:
                    job["description"] = posting_description(_http.get(job["url"]).text)
                except Exception:
                    log.exception("edjoin posting failed: url=%r", job["url"])
                out.append(job)
    return out
