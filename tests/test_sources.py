import json
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

from jobscout._shared import db
from jobscout._shared.settings import Place, Settings
from jobscout.s01_collect.sources import (
    adzuna, ats_boards, edjoin, higheredjobs, himalayas, jobspy_src, neogov, remoteok, usajobs, weworkremotely,
)

FIX = Path(__file__).with_name("fixtures")


def _load(name):
    return json.loads((FIX / name).read_text())


def test_jobspy_map_row_direct_salary():
    job = jobspy_src.map_row(_load("jobspy_sample.json")[0])
    assert job["source"] == "indeed" and job["source_id"] == "in-abc123"
    assert job["url"].startswith("https://www.indeed.com")
    assert job["apply_url"] == "https://acme.example.com/careers/1"
    assert (job["city"], job["state"]) == ("Los Angeles", "CA")
    assert (job["salary_min"], job["salary_max"], job["salary_interval"]) == (150000, 180000, "yearly")
    assert job["salary_source"] == "direct_data"
    assert job["remote_type"] == "onsite"
    assert job["posted_at"] == "2026-12-29"


def test_jobspy_map_row_nan_salary_remote_text_fallback():
    job = jobspy_src.map_row(_load("jobspy_sample.json")[1])
    assert job["remote_type"] == "remote"
    assert job["apply_url"] is None and job["posted_at"] is None
    assert (job["salary_min"], job["salary_max"], job["salary_interval"]) == (60, 75, "hourly")
    assert job["salary_source"] == "description"


def test_jobspy_map_row_no_salary_and_timestamp():
    row = _load("jobspy_sample.json")[2]
    job = jobspy_src.map_row(row)
    assert (job["city"], job["state"]) == ("Irvine", "CA")
    assert job["salary_min"] is None and job["salary_max"] is None
    assert job["salary_interval"] is None and job["salary_source"] is None
    row["date_posted"] = pd.Timestamp("2026-12-28")
    row["min_amount"] = float("nan")
    assert jobspy_src.map_row(row)["posted_at"].startswith("2026-12-28")
    row["date_posted"] = pd.NaT
    assert jobspy_src.map_row(row)["posted_at"] is None


def test_usajobs_map_item():
    items = _load("usajobs_sample.json")["SearchResult"]["SearchResultItems"]
    a, b = (usajobs.map_item(i) for i in items)
    assert a["source"] == "usajobs" and a["source_id"] == "800000001"
    assert a["title"] == "IT Specialist (SYSADMIN)"
    assert a["company"] == "Department of the Navy"
    assert a["url"] == "https://www.usajobs.gov/job/800000001"
    assert a["apply_url"].endswith("?apply=1")
    assert (a["city"], a["state"]) == ("Los Angeles", "CA")
    assert (a["salary_min"], a["salary_max"], a["salary_interval"]) == (112345.0, 146000.0, "yearly")
    assert a["posted_at"].startswith("2026-12-20")
    assert a["description"] == "Administer Linux servers for the fleet."
    assert (b["salary_min"], b["salary_max"], b["salary_interval"]) == (35.5, 45.25, "hourly")


def test_jobspy_collect_with_fake_scrape(monkeypatch):
    calls = []

    def fake_scrape(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise RuntimeError("blocked")
        return pd.DataFrame(_load("jobspy_sample.json")[:1])

    monkeypatch.setitem(sys.modules, "jobspy", types.SimpleNamespace(scrape_jobs=fake_scrape))
    s = Settings(titles={"Systems Engineer": ["SRE"]}, places=[Place(name="Los Angeles, CA", radius_miles=40)])
    jobs = jobspy_src.collect(s)
    # 2 titles x (1 place + 1 remote) searches; the first one raised and was skipped
    assert len(calls) == 4 and len(jobs) == 3
    assert calls[0]["location"] == "Los Angeles, CA" and calls[0]["distance"] == 40
    assert calls[1]["is_remote"] is True and calls[1]["location"] == "United States"


def test_usajobs_collect_dedupes_and_survives_errors(monkeypatch):
    payload = _load("usajobs_sample.json")
    calls = []

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    def fake_get(url, **kw):
        calls.append(kw)
        if len(calls) == 1:
            raise RuntimeError("down")
        return Resp()

    monkeypatch.setattr(usajobs.httpx, "get", fake_get)
    s = Settings(titles={"Systems Engineer": ["SRE"]}, places=[Place(name="Los Angeles, CA", radius_miles=40)])
    jobs = usajobs.collect(s)
    assert len(calls) == 2
    assert [j["source_id"] for j in jobs] == ["800000001", "800000002"]
    assert calls[1]["params"]["JobCategoryCode"] == "2210"
    assert calls[1]["timeout"] == 30


def _neogov_bytes():
    return (FIX / "neogov_sample.xml").read_bytes()


def test_neogov_parse_feed():
    jobs = neogov.parse_feed(_neogov_bytes(), Settings())
    assert [j["source_id"] for j in jobs] == ["5589503", "5540721"]
    a, b = jobs
    assert a["source"] == "neogov" and a["apply_url"] is None
    assert a["company"] == "Los Angeles County Office of Education"
    assert (a["city"], a["state"]) == ("Downey", "CA")
    assert a["location_text"] == "Downey, CA"
    assert (a["salary_min"], a["salary_max"], a["salary_interval"]) == (10151.0, 12576.0, "monthly")
    assert a["salary_source"] == "direct_data"
    assert a["posted_at"] == "2026-12-22"
    assert "Administers Linux servers." in a["description"] and "<" not in a["description"]
    assert b["salary_interval"] == "hourly"


def test_neogov_skip_promotional():
    s = Settings()
    s.sources.neogov.skip_promotional = True
    jobs = neogov.parse_feed(_neogov_bytes(), s)
    assert [j["title"] for j in jobs] == ["Linux Engineer"]


def test_neogov_empty_feed_raises():
    with pytest.raises(ValueError):
        neogov.parse_feed(b"<rss><channel></channel></rss>", Settings())


def test_neogov_collect_once_per_min_hours(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append(kw["params"]["agency"])
        return types.SimpleNamespace(content=_neogov_bytes())

    monkeypatch.setattr(neogov._http, "get", fake_get)
    s = Settings()
    s.sources.neogov.agencies = ["a", "b"]

    def stamped():
        conn = db.connect()
        try:
            return conn.execute("SELECT 1 FROM kv WHERE key='neogov_fetched'").fetchone()
        finally:
            conn.close()

    assert len(neogov.collect(s)) == 4 and calls == ["a", "b"]
    assert neogov.collect(s) == [] and len(calls) == 2
    conn = db.connect()
    conn.execute("DELETE FROM kv WHERE key='neogov_fetched'")
    conn.commit()
    conn.close()
    s.sources.neogov.min_hours = 0
    assert len(neogov.collect(s)) == 4 and len(calls) == 4
    assert stamped() is None


def test_edjoin_map_item():
    job = edjoin.map_item(_load("edjoin_search.json")["data"][0])
    assert job["source"] == "edjoin" and job["source_id"] == "2302566"
    assert job["title"] == "Web Infrastructure Systems Administrator"
    assert job["company"] == "Santa Ana Unified School District"
    assert (job["city"], job["state"]) == ("Santa Ana", "CA")
    assert (job["salary_min"], job["salary_max"], job["salary_interval"]) == (7999.0, 10617.0, "monthly")
    assert job["salary_source"] == "direct_data"
    assert job["posted_at"] == "2026-12-11"
    assert job["url"] == "https://www.edjoin.org/Home/JobPosting/2302566"


def test_edjoin_collect_filters_county_and_fetches_description(monkeypatch):
    search = (FIX / "edjoin_search.json").read_text()
    posting = (FIX / "edjoin_posting.html").read_text()

    def fake_get(url, **kw):
        if url == edjoin.SEARCH:
            return types.SimpleNamespace(json=lambda: json.loads(search))
        assert url == edjoin.POSTING.format(id=2302566)
        return types.SimpleNamespace(text=posting)

    monkeypatch.setattr(edjoin._http, "get", fake_get)
    jobs = edjoin.collect(Settings(titles={"Systems Administrator": []}))
    assert [j["source_id"] for j in jobs] == ["2302566"]
    assert jobs[0]["description"] == "Maintains Linux and Windows servers."


def test_higheredjobs_parse_feed():
    jobs = higheredjobs.parse_feed((FIX / "higheredjobs_sample.xml").read_bytes(), Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "higheredjobs" and job["source_id"] == "179650804"
    assert job["company"] == "University of California, Los Angeles"
    assert (job["city"], job["state"]) == ("Los Angeles", "CA")
    assert job["posted_at"] == "2026-12-26"
    assert job["description"] == "" and job["_review_reason"]


def test_higheredjobs_blocked_page_raises():
    with pytest.raises(ValueError):
        higheredjobs.parse_feed(b"<html><script src='/_Incapsula_Resource'></script></html>", Settings())


def test_ats_greenhouse_map():
    jobs = ats_boards.map_greenhouse(_load("greenhouse_sample.json"), "Acme", Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "greenhouse" and job["source_id"] == "4001"
    assert job["url"] == "https://boards.greenhouse.io/acme/jobs/4001"
    assert job["company"] == "Acme" and job["description"] == "Linux"
    assert job["posted_at"] == "2026-12-15T11:14:49-05:00"
    assert job["remote_type"] == "remote"


def test_ats_ashby_map_usd_and_eur_pay():
    data = _load("ashby_sample.json")
    jobs = ats_boards.map_ashby(data, "Acme", Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "ashby" and job["url"] == "https://jobs.ashbyhq.com/acme/ash-1"
    assert job["apply_url"].endswith("/application")
    assert job["posted_at"] == "2026-12-29T10:00:00.000+00:00" and job["remote_type"] == "hybrid"
    assert (job["salary_min"], job["salary_max"], job["salary_interval"]) == (150000, 190000, "yearly")
    assert job["salary_source"] == "direct_data"
    data["jobs"][0]["compensation"]["summaryComponents"][0]["currencyCode"] = "EUR"
    job = ats_boards.map_ashby(data, "Acme", Settings())[0]
    assert job["salary_min"] is None and job["salary_max"] is None
    assert job["salary_interval"] is None and job["salary_source"] is None
    data["jobs"][0]["isListed"] = False
    assert ats_boards.map_ashby(data, "Acme", Settings()) == []


def test_ats_lever_map():
    jobs = ats_boards.map_lever(_load("lever_sample.json"), "Acme", Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "lever" and job["source_id"] == "lev-1"
    assert job["url"] == "https://jobs.lever.co/acme/lev-1"
    assert job["posted_at"] == "2026-12-29T00:00:00+00:00"
    assert (job["city"], job["state"], job["remote_type"]) == ("Irvine", "CA", "hybrid")


def test_ats_smartrecruiters_map():
    data = _load("smartrecruiters_sample.json")
    items = ats_boards.map_smartrecruiters_list(data["list"], Settings())
    assert [i["id"] for i in items] == ["sr-1"]
    job = ats_boards.map_smartrecruiters_detail(data["detail"], "Acme")
    assert job["source"] == "smartrecruiters" and job["source_id"] == "sr-1"
    assert job["url"].startswith("https://jobs.smartrecruiters.com/Acme/sr-1")
    assert job["posted_at"] == "2026-12-20T00:00:00.000Z" and job["remote_type"] == "hybrid"
    assert job["description"] == "Manage Linux servers.\n\nAnsible"
    assert (job["city"], job["state"]) == ("Los Angeles", "CA")


def test_ats_collect_survives_one_failing_slug(monkeypatch):
    gh = (FIX / "greenhouse_sample.json").read_text()
    sr = _load("smartrecruiters_sample.json")

    def fake_get(url, **kw):
        if "/boards/bad/" in url:
            raise RuntimeError("404")
        if url == sr["list"]["content"][0]["ref"]:
            return types.SimpleNamespace(json=lambda: sr["detail"])
        if "smartrecruiters.com/v1/companies/Acme/postings" in url:
            assert kw["params"] == {"limit": 100, "offset": 0, "country": "us"}
            return types.SimpleNamespace(json=lambda: sr["list"])
        assert "/boards/good/" in url and kw["params"] == {"content": "true"}
        return types.SimpleNamespace(json=lambda: json.loads(gh))

    monkeypatch.setattr(ats_boards._http, "get", fake_get)
    s = Settings()
    s.sources.ats_boards.greenhouse = {"bad": "Bad Co", "good": "Good Co"}
    s.sources.ats_boards.smartrecruiters = {"Acme": "Acme"}
    jobs = ats_boards.collect(s)
    assert [(j["source"], j["company"]) for j in jobs] == [("greenhouse", "Good Co"), ("smartrecruiters", "Acme")]


def test_adzuna_map_result():
    first, predicted = [adzuna.map_result(r) for r in _load("adzuna_sample.json")["results"]]
    assert first["source"] == "adzuna" and first["source_id"] == "4812345678"
    assert (first["city"], first["state"]) == ("Los Angeles", "CA")
    assert first["location_text"] == "Los Angeles, California"
    assert first["company"] == "Acme Corp" and first["url"].endswith("/4812345678")
    assert (first["salary_min"], first["salary_max"], first["salary_interval"]) == (110000, 130000, "yearly")
    assert first["salary_source"] == "direct_data" and first["posted_at"] == "2026-12-29T10:15:00Z"
    assert predicted["salary_source"] == "estimated"
    assert (predicted["city"], predicted["state"]) == ("Irvine", "CA")


def test_adzuna_collect_builds_params_per_title_and_place(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "id1")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key1")
    sample = _load("adzuna_sample.json")
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw["params"]))
        return types.SimpleNamespace(json=lambda: sample)

    monkeypatch.setattr(adzuna._http, "get", fake_get)
    s = Settings()
    jobs = adzuna.collect(s)
    n_titles = sum(1 + len(v) for v in s.titles.values())
    assert len(calls) == n_titles * len(s.places)
    url, params = calls[0]
    place = s.places[0]
    assert url == adzuna.API
    assert params["app_id"] == "id1" and params["app_key"] == "key1"
    assert params["where"] == place.name and params["distance"] == round(place.radius_miles * 1.609)
    assert params["max_days_old"] == 3 and params["results_per_page"] == 50
    assert params["content-type"] == "application/json"
    assert sorted(j["source_id"] for j in jobs) == ["4812345678", "4812345679"]


def test_adzuna_collect_stops_on_429(monkeypatch):
    import httpx

    monkeypatch.setenv("ADZUNA_APP_ID", "id1")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key1")
    calls = []

    def fake_get(url, **kw):
        calls.append(kw["params"])
        req = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))

    monkeypatch.setattr(adzuna._http, "get", fake_get)
    with pytest.raises(httpx.HTTPStatusError):
        adzuna.collect(Settings())
    assert len(calls) == 1


def test_weworkremotely_parse_feed():
    jobs = weworkremotely.parse_feed((FIX / "weworkremotely_sample.xml").read_bytes(), Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "weworkremotely" and job["company"] == "Acme"
    assert job["title"] == "Senior DevOps Engineer"
    assert job["url"] == "https://weworkremotely.com/remote-jobs/acme-senior-devops-engineer"
    assert job["source_id"] == job["url"] and job["apply_url"] is None
    assert job["posted_at"] == "2026-12-28" and job["remote_type"] == "remote"
    assert job["location_text"] == "Remote (USA only)" and job["state"] is None
    assert job["description"] == "Run our Kubernetes and Terraform platform."


def test_weworkremotely_collect_survives_one_failing_category(monkeypatch):
    xml = (FIX / "weworkremotely_sample.xml").read_bytes()

    def fake_get(url, **kw):
        if "bad-cat" in url:
            raise RuntimeError("403")
        assert url == "https://weworkremotely.com/categories/good-cat.rss"
        return types.SimpleNamespace(content=xml)

    monkeypatch.setattr(weworkremotely._http, "get", fake_get)
    s = Settings()
    s.sources.weworkremotely.categories = ["bad-cat", "good-cat", "good-cat"]
    assert [j["company"] for j in weworkremotely.collect(s)] == ["Acme"]


def test_remoteok_map_items():
    jobs = remoteok.map_items(_load("remoteok_sample.json"), Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "remoteok" and job["source_id"] == "1130001"
    assert job["url"] == "https://remoteok.com/remote-jobs/remote-devops-engineer-initech-1130001"
    assert job["apply_url"] == "https://remoteok.com/l/1130001"
    assert job["company"] == "Initech" and job["title"] == "DevOps Engineer"
    assert job["location_text"] == "United States" and job["remote_type"] == "remote"
    assert job["salary_min"] is None and job["salary_max"] is None and job["salary_source"] is None
    assert job["posted_at"] == "2026-12-29T09:20:00+00:00"
    assert job["description"] == "Manage AWS and CI."


def test_remoteok_collect(monkeypatch):
    sample = _load("remoteok_sample.json")
    monkeypatch.setattr(remoteok._http, "get", lambda url, **kw: types.SimpleNamespace(json=lambda: sample))
    assert [j["source_id"] for j in remoteok.collect(Settings())] == ["1130001"]


def test_himalayas_map_items():
    jobs = himalayas.map_items(_load("himalayas_sample.json"), Settings())
    assert len(jobs) == 1
    job = jobs[0]
    assert job["source"] == "himalayas" and job["title"] == "Platform Engineer"
    assert job["source_id"] == job["url"] == "https://himalayas.app/companies/globex/jobs/platform-engineer"
    assert job["apply_url"].endswith("/apply") and job["company"] == "Globex"
    assert job["location_text"] == "Remote (United States)" and job["remote_type"] == "remote"
    assert (job["salary_min"], job["salary_max"], job["salary_interval"]) == (200000, 300000, "yearly")
    assert job["salary_source"] == "direct_data"
    assert job["posted_at"] == "2026-12-31T06:53:20+00:00"
    assert job["description"] == "Build our Kubernetes platform."


def test_himalayas_collect_dedupes_and_survives_errors(monkeypatch):
    sample = _load("himalayas_sample.json")
    calls = []

    def fake_get(url, **kw):
        calls.append(kw["params"])
        if len(calls) == 1:
            raise RuntimeError("boom")
        assert url == himalayas.API and kw["params"]["country"] == "US"
        return types.SimpleNamespace(json=lambda: sample)

    monkeypatch.setattr(himalayas._http, "get", fake_get)
    s = Settings()
    jobs = himalayas.collect(s)
    assert len(calls) == sum(1 + len(v) for v in s.titles.values())
    assert [j["company"] for j in jobs] == ["Globex"]
