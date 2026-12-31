"""Collect postings from We Work Remotely category RSS feeds (US-only or worldwide remote)."""
import email.utils
import logging
import xml.etree.ElementTree as ET

from jobscout.s01_collect import filters, normalize
from . import _http, neogov

log = logging.getLogger(__name__)

FEED = "https://weworkremotely.com/categories/{cat}.rss"
ACCEPT = {"Accept": "application/rss+xml,application/xml"}

_REGIONS = {"USA Only": "Remote (USA only)", "Anywhere in the World": "Remote (anywhere)"}


def parse_feed(xml_bytes, settings) -> list[dict]:
    root = ET.fromstring(xml_bytes.decode("utf-8-sig").encode())
    out = []
    for item in root.findall("channel/item"):
        location_text = _REGIONS.get((item.findtext("region") or "").strip())
        if not location_text:
            continue
        full = (item.findtext("title") or "").strip()
        company, sep, title = full.partition(": ")
        if not sep:
            company, title = None, full
        company = company.strip() if company else None
        title = title.strip()
        if not filters.title_close(title, settings)[0]:
            continue
        url = (item.findtext("guid") or "").strip()
        description = neogov.html_text(item.findtext("description"))
        salary_min, salary_max, interval = normalize.parse_salary_text(description)
        try:
            posted_at = email.utils.parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            posted_at = None
        out.append({
            "source": "weworkremotely",
            "source_id": url,
            "url": url,
            "apply_url": None,
            "title": title,
            "company": company,
            "location_text": location_text,
            "state": None,
            "city": None,
            "remote_type": "remote",
            "salary_min": salary_min,
            "salary_max": salary_max,
            "salary_interval": interval,
            "salary_source": "description" if salary_min is not None else None,
            "description": description,
            "posted_at": posted_at,
        })
    return out


def collect(settings) -> list[dict]:
    out, seen = [], set()
    for cat in settings.sources.weworkremotely.categories:
        try:
            resp = _http.get(FEED.format(cat=cat), headers=ACCEPT)
            jobs = parse_feed(resp.content, settings)
        except Exception:
            log.exception("weworkremotely feed failed: category=%r", cat)
            continue
        for job in jobs:
            if job["url"] in seen:
                continue
            seen.add(job["url"])
            out.append(job)
    return out
