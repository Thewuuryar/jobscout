"""Collect postings from the USAJobs search API and map them to `jobs` table columns."""
import logging
import os

import httpx

from jobscout.s01_collect import normalize

log = logging.getLogger(__name__)

URL = "https://data.usajobs.gov/api/search"
_INTERVALS = {"PA": "yearly", "PH": "hourly"}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def map_item(item) -> dict:
    d = item.get("MatchedObjectDescriptor") or {}
    rem = (d.get("PositionRemuneration") or [{}])[0]
    location = d.get("PositionLocationDisplay")
    city, state = normalize.parse_location(location)
    description = ((d.get("UserArea") or {}).get("Details") or {}).get("JobSummary")
    title = d.get("PositionTitle")
    apply_uris = d.get("ApplyURI") or []
    # Raw min/max with their interval are stored; the filter annualizes (normalize.annual_pay).
    return {
        "source": "usajobs",
        "source_id": item.get("MatchedObjectId"),
        "url": d.get("PositionURI"),
        "apply_url": apply_uris[0] if apply_uris else None,
        "title": title,
        "company": d.get("OrganizationName"),
        "location_text": location,
        "state": state,
        "city": city,
        "remote_type": normalize.remote_type(title, location, description, False),
        "salary_min": _number(rem.get("MinimumRange")),
        "salary_max": _number(rem.get("MaximumRange")),
        "salary_interval": _INTERVALS.get(rem.get("RateIntervalCode")),
        "salary_source": "direct_data",
        "description": description,
        "posted_at": d.get("PublicationStartDate"),
    }


def collect(settings) -> list[dict]:
    headers = {
        "Host": "data.usajobs.gov",
        "User-Agent": os.environ.get("USAJOBS_EMAIL", ""),
        "Authorization-Key": os.environ.get("USAJOBS_API_KEY", ""),
    }
    out, seen = [], set()
    for key, variants in settings.titles.items():
        for title in [key, *variants]:
            for place in settings.places:
                params = {
                    "Keyword": title,
                    "LocationName": place.name,
                    "Radius": place.radius_miles,
                    "JobCategoryCode": settings.sources.usajobs_series,
                    "ResultsPerPage": 500,
                }
                try:
                    resp = httpx.get(URL, headers=headers, params=params, timeout=30)
                    resp.raise_for_status()
                    items = resp.json()["SearchResult"]["SearchResultItems"]
                    for item in items:
                        job = map_item(item)
                        if job["url"] not in seen:
                            seen.add(job["url"])
                            out.append(job)
                except Exception:
                    log.exception("usajobs search failed: title=%r place=%r", title, place.name)
    return out
