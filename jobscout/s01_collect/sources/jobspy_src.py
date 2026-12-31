"""Collect postings with python-jobspy and map them to `jobs` table columns."""
import logging

from jobscout.s01_collect import normalize

log = logging.getLogger(__name__)


def _clean(value):
    """Turn pandas NaN/NaT/None into None; leave everything else alone."""
    if value is None or value != value:
        return None
    return value


def _text(value):
    value = _clean(value)
    return None if value is None else str(value)


def _iso(value):
    value = _clean(value)
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _number(value):
    value = _clean(value)
    return None if value is None else float(value)


def map_row(row) -> dict:
    title = _text(row.get("title"))
    description = _text(row.get("description"))
    location = _text(row.get("location"))
    # Raw min/max with their interval are stored; the filter annualizes (normalize.annual_pay).
    salary_min = _number(row.get("min_amount"))
    salary_max = _number(row.get("max_amount"))
    interval = _text(row.get("interval"))
    salary_source = _text(row.get("salary_source"))
    if salary_min is None and salary_max is None:
        salary_min, salary_max, interval = normalize.parse_salary_text(description)
        salary_source = "description" if salary_min is not None else None
    city, state = normalize.parse_location(location)
    return {
        "source": _text(row.get("site")),
        "source_id": _text(row.get("id")),
        "url": _text(row.get("job_url")),
        "apply_url": _text(row.get("job_url_direct")),
        "title": title,
        "company": _text(row.get("company")),
        "location_text": location,
        "state": state,
        "city": city,
        "remote_type": normalize.remote_type(title, location, description, bool(_clean(row.get("is_remote")))),
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_interval": interval,
        "salary_source": salary_source,
        "description": description,
        "posted_at": _iso(row.get("date_posted")),
    }


def collect(settings) -> list[dict]:
    import jobspy  # lazy: tests never touch the network

    src = settings.sources
    searches = []
    for key, variants in settings.titles.items():
        for title in [key, *variants]:
            for place in settings.places:
                searches.append((title, place.name, dict(
                    location=place.name,
                    distance=place.radius_miles,
                    google_search_term=f"{title} jobs near {place.name} since yesterday",
                )))
            searches.append((title, "remote", dict(
                location="United States",
                is_remote=True,
                google_search_term=f"{title} remote jobs since yesterday",
            )))
    out = []
    for title, place, extra in searches:
        try:
            df = jobspy.scrape_jobs(
                site_name=src.jobspy_sites,
                search_term=title,
                results_wanted=src.results_per_search,
                hours_old=src.hours_old,
                fetch_description=True,
                country_indeed="usa",
                description_format="markdown",
                **extra,
            )
            out.extend(map_row(r) for r in df.to_dict("records"))
        except Exception:
            log.exception("jobspy search failed: title=%r place=%r", title, place)
    return out
