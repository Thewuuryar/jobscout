"""Collect postings from HigherEdJobs category RSS feeds (national; title, org, location only)."""
import email.utils
import logging
import re
import xml.etree.ElementTree as ET

from jobscout.s01_collect import filters, normalize
from . import _http

log = logging.getLogger(__name__)

FEED = "https://www.higheredjobs.com/rss/categoryFeed.cfm"
ACCEPT = {"Accept": "application/rss+xml,application/xml"}

_DESC_RE = re.compile(r"^(.*)\s\(([^()]*)\)\s*$")


def parse_feed(xml_bytes, settings) -> list[dict]:
    if b"Incapsula" in xml_bytes and b"<rss" not in xml_bytes:
        raise ValueError("blocked by Incapsula")
    root = ET.fromstring(xml_bytes.decode("utf-8-sig").encode())
    out = []
    for item in root.findall("channel/item"):
        title = (item.findtext("title") or "").strip()
        if not filters.title_close(title, settings)[0]:
            continue
        desc = (item.findtext("description") or "").strip()
        m = _DESC_RE.match(desc)
        company, location_text = (m.group(1).strip(), m.group(2).strip()) if m else (desc, "")
        city, state = normalize.parse_location(location_text)
        link = (item.findtext("link") or "").strip()
        code = re.search(r"JobCode=(\d+)", link)
        try:
            posted_at = email.utils.parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            posted_at = None
        out.append({
            "source": "higheredjobs",
            "source_id": code.group(1) if code else None,
            "url": link,
            "apply_url": None,
            "title": title,
            "company": company,
            "location_text": location_text,
            "state": state,
            "city": city,
            "remote_type": normalize.remote_type(title, location_text, "", False),
            "salary_min": None,
            "salary_max": None,
            "salary_interval": None,
            "salary_source": None,
            "description": "",
            "posted_at": posted_at,
            "_review_reason": "no description (HigherEdJobs feed)",
        })
    return out


def collect(settings) -> list[dict]:
    out, seen = [], set()
    for cat in settings.sources.higheredjobs.categories:
        try:
            resp = _http.get(FEED, params={"catID": cat}, headers=ACCEPT)
            jobs = parse_feed(resp.content, settings)
        except Exception:
            log.exception("higheredjobs feed failed: catID=%r", cat)
            continue
        for job in jobs:
            if job["url"] in seen:
                continue
            seen.add(job["url"])
            out.append(job)
    return out
