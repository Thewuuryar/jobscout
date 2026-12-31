"""Collect postings from the RemoteOK API (the job url is the Remote OK page its terms require)."""
import logging
import re

from jobscout.s01_collect import filters, normalize
from . import _http, neogov

log = logging.getLogger(__name__)

API = "https://remoteok.com/api"

_US_RE = re.compile(r"\b(us|usa|united states|worldwide|anywhere|north america|americas)\b", re.I)


def map_items(data, settings) -> list[dict]:
    out = []
    for item in data or []:
        title = (item.get("position") or "").strip()
        if not title or not filters.title_close(title, settings)[0]:
            continue
        location = (item.get("location") or "").strip()
        if location and not _US_RE.search(location):
            continue
        description = neogov.html_text(item.get("description"))
        salary_min = item.get("salary_min") or None
        salary_max = item.get("salary_max") or None
        if salary_min or salary_max:
            interval, salary_source = "yearly", "direct_data"
        else:
            salary_min, salary_max, interval = normalize.parse_salary_text(description)
            salary_source = "description" if salary_min is not None else None
        out.append({
            "source": "remoteok",
            "source_id": str(item.get("id")),
            "url": item.get("url"),
            "apply_url": item.get("apply_url"),
            "title": title,
            "company": item.get("company"),
            "location_text": location or "Remote",
            "state": None,
            "city": None,
            "remote_type": "remote",
            "salary_min": salary_min,
            "salary_max": salary_max,
            "salary_interval": interval,
            "salary_source": salary_source,
            "description": description,
            "posted_at": item.get("date"),
        })
    return out


def collect(settings) -> list[dict]:
    return map_items(_http.get(API).json(), settings)
