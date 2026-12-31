"""Collect postings from NEOGOV (governmentjobs.com) RSS feeds, one feed per agency."""
import email.utils
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from jobscout._shared import db
from jobscout.s01_collect import filters, normalize
from . import _http

log = logging.getLogger(__name__)

FEED = "https://www.governmentjobs.com/SearchEngine/JobsFeed"
NS = "{http://www.neogov.com/namespaces/JobListing}"
INTERVALS = {
    "hour": "hourly", "hourly": "hourly", "day": "daily", "week": "weekly",
    "month": "monthly", "year": "yearly", "annual": "yearly", "annually": "yearly",
}
KV_KEY = "neogov_fetched"

_BREAK_RE = re.compile(r"<br\b[^>]*>|</(?:p|li|div|tr)\s*>", re.I)


def html_text(s):
    """Escaped-HTML description to plain text with one block per line."""
    text = _BREAK_RE.sub("\n", s or "")
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_feed(xml_bytes, settings) -> list[dict]:
    root = ET.fromstring(xml_bytes.decode("utf-8-sig").encode())
    channel = root.find("channel")
    chan_title = ((channel.findtext("title") if channel is not None else None) or "").strip()
    if not chan_title:
        raise ValueError("unknown agency (empty feed)")
    m = re.match(r"^(.*?),\s*([A-Z]{2})$", chan_title)
    company, state = (m.group(1), m.group(2)) if m else (chan_title, None)
    out = []
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        if not filters.title_close(title, settings)[0]:
            continue
        job_type = item.findtext(f"{NS}jobType") or ""
        if settings.sources.neogov.skip_promotional and "promotional" in job_type.lower():
            continue
        location = item.findtext(f"{NS}location") or ""
        city = location.split(",")[-1].strip() or None
        location_text = ", ".join(p for p in (city, state) if p)
        lo = _number(item.findtext(f"{NS}minimumSalary"))
        hi = _number(item.findtext(f"{NS}maximumSalary"))
        interval = INTERVALS.get((item.findtext(f"{NS}salaryInterval") or "").strip().lower())
        if interval is None:
            lo = hi = None
        description = html_text(item.findtext("description"))
        try:
            posted_at = email.utils.parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            posted_at = None
        out.append({
            "source": "neogov",
            "source_id": item.findtext(f"{NS}jobId"),
            "url": item.findtext("link"),
            "apply_url": None,
            "title": title,
            "company": company,
            "location_text": location_text,
            "state": state,
            "city": city,
            "remote_type": normalize.remote_type(title, location_text, description, False),
            "salary_min": lo,
            "salary_max": hi,
            "salary_interval": interval,
            "salary_source": "direct_data" if lo is not None or hi is not None else None,
            "description": description,
            "posted_at": posted_at,
        })
    return out


def _load_fetched(conn):
    row = conn.execute("SELECT value FROM kv WHERE key=?", (KV_KEY,)).fetchone()
    try:
        data = json.loads(row["value"]) if row else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def collect(settings) -> list[dict]:
    cfg = settings.sources.neogov
    conn, fetched = None, {}
    if cfg.min_hours > 0:
        conn = db.connect()
        fetched = _load_fetched(conn)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=cfg.min_hours)
    out = []
    try:
        for slug in cfg.agencies:
            last = fetched.get(slug)
            if conn is not None and last:
                try:
                    if datetime.fromisoformat(last) > cutoff:
                        continue
                except ValueError:
                    pass
            try:
                resp = _http.get(FEED, params={"agency": slug})
                out.extend(parse_feed(resp.content, settings))
                fetched[slug] = now.isoformat(timespec="seconds")
            except Exception:
                log.exception("neogov feed failed: agency=%r", slug)
        if conn is not None:
            conn.execute(
                "INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)",
                (KV_KEY, json.dumps(fetched)),
            )
            conn.commit()
    finally:
        if conn is not None:
            conn.close()
    return out
