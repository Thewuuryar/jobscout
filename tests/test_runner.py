import json

import pytest
from fastapi.testclient import TestClient

from jobscout._shared import db
from jobscout.app import runner
from jobscout._shared.settings import SOURCE_NAMES, Settings
from jobscout.app.web.app import app

AUTH = ("anyone", "x")


def setup_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_PASSWORD", "x")
    monkeypatch.setenv("JOBSCOUT_DB", str(tmp_path / "t.db"))
    return db.connect()


def add_job(conn, **kw):
    row = {
        "dedup_key": "k", "url": "https://x.test/1", "apply_url": "https://x.test/apply",
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "remote_type": "onsite", "salary_max": 100, "salary_interval": "hourly",
        "first_seen": "2026-12-30T00:00:00+00:00", "status": "new", "grp": "unscored",
    }
    row.update(kw)
    cur = conn.execute(
        f"INSERT INTO jobs ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
        list(row.values()),
    )
    conn.commit()
    return cur.lastrowid


def test_jobs_page_and_status(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn)
    add_job(conn, dedup_key="k2", title="Other Role", grp="skip")
    client = TestClient(app)
    assert client.get("/").status_code == 401
    r = client.get("/", auth=AUTH)
    assert r.status_code == 200
    assert "Systems Engineer" in r.text and "Other Role" not in r.text
    assert "$208,000" in r.text and "Apply" in r.text
    assert "Other Role" in client.get("/?grp=skip", auth=AUTH).text

    url = f"/jobs/{job_id}/status"
    assert client.post(url, data={"status": "applied"}).status_code == 401
    assert client.post(url, data={"status": "bogus"}, auth=AUTH).status_code == 400
    r = client.post(url, data={"status": "applied"}, auth=AUTH)
    assert r.status_code == 200 and 'value="applied" selected' in r.text
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == "applied"
    assert client.post("/jobs/999/status", data={"status": "new"}, auth=AUTH).status_code == 404


def test_run_sets_collector(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    job = {
        "source": "edjoin", "source_id": "1", "url": "https://x.test/1", "apply_url": None,
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "state": "CA", "city": "Los Angeles", "remote_type": "onsite",
        "salary_min": 150000, "salary_max": 180000, "salary_interval": "yearly",
        "salary_source": "direct_data", "description": "", "posted_at": None,
        "_collector": "edjoin",
    }
    assert runner.run(conn, Settings(), [job])["kept"] == 1
    assert conn.execute("SELECT collector FROM jobs").fetchone()[0] == "edjoin"


def _edjoin_job():
    return {
        "source": "edjoin", "source_id": "1", "url": "https://x.test/1", "apply_url": None,
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "state": "CA", "city": "Los Angeles", "remote_type": "onsite",
        "salary_min": 150000, "salary_max": 180000, "salary_interval": "yearly",
        "salary_source": "direct_data", "description": "", "posted_at": None,
    }


def _last_run(conn):
    row = conn.execute("SELECT status, summary_json FROM runs ORDER BY id DESC").fetchone()
    return row["status"], json.loads(row["summary_json"])


def test_main_source_mode_collects_without_scoring(monkeypatch):
    from jobscout.s02_score import decide

    monkeypatch.setattr(runner, "source_list", lambda s: [("edjoin", lambda s: [_edjoin_job()])])
    monkeypatch.setattr(
        decide, "run", lambda *a, **kw: pytest.fail("source mode must not score")
    )
    assert runner.main(["--source", "edjoin"]) == 0
    conn = db.connect()
    row = conn.execute("SELECT collector, grp FROM jobs").fetchone()
    assert (row["collector"], row["grp"]) == ("edjoin", "unscored")
    status, summary = _last_run(conn)
    assert status == "ok" and summary["mode"] == "source" and summary["source"] == "edjoin"
    assert summary["kept"] == 1 and "scored" not in summary


def test_main_source_mode_disabled_source(monkeypatch):
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    assert runner.main(["--source", "usajobs"]) == 0
    status, summary = _last_run(db.connect())
    assert status == "error"
    assert "usajobs is disabled: USAJOBS_API_KEY is not set" in summary["errors"][0]


def test_collect_only_one_source(monkeypatch):
    fakes = [("a", lambda s: [{"title": "a"}]), ("b", lambda s: [{"title": "b"}])]
    monkeypatch.setattr(runner, "source_list", lambda settings: fakes)
    assert runner.collect(Settings(), [], only="b") == [{"title": "b", "_collector": "b"}]


def test_source_status_reasons(monkeypatch):
    for var in ("USAJOBS_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY",
                "LINKEDIN_MAIN_EMAIL", "LINKEDIN_MAIN_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    status = runner.source_status(Settings())
    assert [n for n, _ in status] == list(SOURCE_NAMES)
    reasons = dict(status)
    for name in ("jobspy", "neogov", "edjoin", "higheredjobs", "weworkremotely",
                 "himalayas", "remoteok"):
        assert reasons[name] == ""
    assert reasons["usajobs"] == "USAJOBS_API_KEY is not set"
    assert reasons["ats_boards"] == "no companies in sources.ats_boards"
    assert reasons["adzuna"] == "ADZUNA_APP_ID or ADZUNA_APP_KEY is not set"
    assert reasons["linkedin_main"] == "linkedin.enabled is false"
    names = [n for n, _ in runner.source_list(Settings())]
    assert "adzuna" not in names and "ats_boards" not in names and "linkedin_main" not in names


def test_source_list_includes_configured_sources(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "i")
    monkeypatch.setenv("ADZUNA_APP_KEY", "k")
    s = Settings(sources={"ats_boards": {"greenhouse": {"acme": "Acme"}}})
    names = [n for n, _ in runner.source_list(s)]
    assert "adzuna" in names and "ats_boards" in names


def test_active_run_guard(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    conn.execute(
        "INSERT INTO runs(started_at, status) VALUES('2000-01-01T00:00:00+00:00', 'running')"
    )
    assert runner.active_run(conn, 45) is None  # stale
    runner.fail_running(conn, "boom")
    row = conn.execute("SELECT status, summary_json FROM runs").fetchone()
    assert row["status"] == "error" and json.loads(row["summary_json"])["errors"] == ["boom"]
    summary = runner.run(conn, Settings(), [])
    assert summary["collected"] == 0


def test_collect_tags_and_overrides(monkeypatch):
    seen = []

    def fake(settings):
        seen.append(settings.titles)
        return [{"title": "a"}]

    monkeypatch.setattr(runner, "source_list", lambda settings: [("edjoin", fake)])
    s = Settings(sources={"overrides": {"edjoin": {"titles": {"Cook": []}}}})
    errors = []
    jobs = runner.collect(s, errors)
    assert seen == [{"Cook": []}] and errors == []
    assert jobs == [{"title": "a", "_collector": "edjoin"}]
