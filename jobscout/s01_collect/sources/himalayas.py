"""Collect remote postings from the Himalayas search API."""
import logging
from datetime import datetime, timezone

from jobscout.s01_collect import filters, normalize
from . import _http, neogov

log = logging.getLogger(__name__)

API = "https://himalayas.app/jobs/api/search"

_INTERVALS = {"annual": "yearly", "hourly": "hourly", "monthly": "monthly"}


def map_items(data, settings) -> list[dict]:
    out = []
    for item in (data or {}).get("jobs") or []:
        title = (item.get("title") or "").strip()
        if not title or not filters.title_close(title, settings)[0]:
            continue
        restrictions = item.get("locationRestrictions") or []
        if restrictions and "United States" not in restrictions:
            continue
        location_text = "Remote (" + ", ".join(restrictions) + ")" if restrictions else "Remote"
        description = neogov.html_text(item.get("description"))
        interval = _INTERVALS.get(item.get("salaryPeriod"))
        salary_min, salary_max = item.get("minSalary"), item.get("maxSalary")
        if item.get("currency") == "USD" and interval and (salary_min or salary_max):
            salary_source = "direct_data"
        else:
            salary_min, salary_max, interval = normalize.parse_salary_text(description)
            salary_source = "description" if salary_min is not None else None
        posted_at = None
        if item.get("pubDate") is not None:
            posted_at = datetime.fromtimestamp(item["pubDate"], timezone.utc).isoformat(timespec="seconds")
        out.append({
            "source": "himalayas",
            "source_id": item.get("guid"),
            "url": item.get("guid"),
            "apply_url": item.get("applicationLink"),
            "title": title,
            "company": item.get("companyName"),
            "location_text": location_text,
            "state": None,
            "city": None,
            "remote_type": "remote",
            "salary_min": salary_min,
            "salary_max": salary_max,
            "salary_interval": interval,
            "salary_source": salary_source,
            "description": description,
            "posted_at": posted_at,
        })
    return out


def collect(settings) -> list[dict]:
    out, seen = [], set()
    for key, variants in settings.titles.items():
        for title in [key, *variants]:
            try:
                jobs = map_items(_http.get(API, params={"q": title, "country": "US"}).json(), settings)
            except Exception:
                log.exception("himalayas search failed: title=%r", title)
                continue
            for job in jobs:
                if job["url"] in seen:
                    continue
                seen.add(job["url"])
                out.append(job)
    return out
