"""Collect postings from the Adzuna search API (needs ADZUNA_APP_ID and ADZUNA_APP_KEY)."""
import logging
import os

import httpx

from jobscout.s01_collect import filters, normalize
from . import _http

log = logging.getLogger(__name__)

API = "https://api.adzuna.com/v1/api/jobs/us/search/1"


def map_result(r) -> dict:
    title = (r.get("title") or "").strip()
    loc = r.get("location") or {}
    area = loc.get("area") or []
    if len(area) >= 2:
        location_text = f"{area[-1]}, {area[1]}"
    else:
        location_text = loc.get("display_name")
    city, state = normalize.parse_location(location_text)
    description = r.get("description") or ""
    salary_min, salary_max = r.get("salary_min"), r.get("salary_max")
    interval = "yearly"
    if str(r.get("salary_is_predicted")) == "1":
        salary_source = "estimated"
    elif salary_min is not None or salary_max is not None:
        salary_source = "direct_data"
    else:
        salary_min, salary_max, interval = normalize.parse_salary_text(description)
        salary_source = "description" if salary_min is not None else None
    return {
        "source": "adzuna",
        "source_id": str(r["id"]),
        "url": r["redirect_url"],
        "apply_url": None,
        "title": title,
        "company": (r.get("company") or {}).get("display_name"),
        "location_text": location_text,
        "state": state,
        "city": city,
        "remote_type": normalize.remote_type(title, location_text, description, False),
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_interval": interval,
        "salary_source": salary_source,
        "description": description,
        "posted_at": r.get("created"),
    }


def collect(settings) -> list[dict]:
    app_id = os.environ["ADZUNA_APP_ID"]
    app_key = os.environ["ADZUNA_APP_KEY"]
    cfg = settings.sources.adzuna
    out, seen = [], set()
    for key, variants in settings.titles.items():
        for title in [key, *variants]:
            for place in settings.places:
                try:
                    data = _http.get(API, params={
                        "app_id": app_id,
                        "app_key": app_key,
                        "what": title,
                        "where": place.name,
                        "distance": round(place.radius_miles * 1.609),
                        "max_days_old": cfg.max_days_old,
                        "results_per_page": cfg.results_per_page,
                        "content-type": "application/json",
                    }).json()
                    for r in data.get("results") or []:
                        if not filters.title_close(r.get("title") or "", settings)[0]:
                            continue
                        job = map_result(r)
                        if job["source_id"] in seen:
                            continue
                        seen.add(job["source_id"])
                        out.append(job)
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        raise
                    log.exception("adzuna search failed: title=%r place=%r", title, place.name)
                except Exception:
                    log.exception("adzuna search failed: title=%r place=%r", title, place.name)
    return out
