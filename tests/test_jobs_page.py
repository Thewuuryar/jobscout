import time
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from jobscout._shared import db
from jobscout._shared.settings import SOURCE_NAMES
from jobscout.app import scheduler
from jobscout.app.web import app as app_module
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


def record_runs(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "run_child", lambda timeout, args=(): calls.append((timeout, args)))
    return calls


def wait_for(calls):
    for _ in range(100):
        if calls:
            break
        time.sleep(0.02)
    app_module._run_thread.join(timeout=2)


def test_index_lists_source_buttons(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    monkeypatch.setattr(app_module, "_run_thread", None)
    text = TestClient(app).get("/", auth=AUTH).text
    for name in SOURCE_NAMES:
        assert f'hx-post="/run/source/{name}"' in text
    assert 'hx-post="/run/source/usajobs" hx-target="#run-result" hx-swap="innerHTML" disabled title="USAJOBS_API_KEY is not set"' in text
    assert "Score unscored" in text and "Rescore all" in text


def test_run_source_unknown_is_404(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(app_module, "_run_thread", None)
    assert TestClient(app).post("/run/source/bogus", auth=AUTH).status_code == 404


def test_run_source_disabled(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    monkeypatch.setattr(app_module, "_run_thread", None)
    r = TestClient(app).post("/run/source/usajobs", auth=AUTH)
    assert r.status_code == 200 and "usajobs is disabled" in r.text


def test_run_source_starts_child(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(app_module, "_run_thread", None)
    calls = record_runs(monkeypatch)
    r = TestClient(app).post("/run/source/edjoin", auth=AUTH)
    assert r.status_code == 200 and "Run started" in r.text
    wait_for(calls)
    assert calls == [(45, ("--source", "edjoin"))]


def test_run_rescore_and_score(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(app_module, "_run_thread", None)
    calls = record_runs(monkeypatch)
    client = TestClient(app)
    assert "Run started" in client.post("/run/rescore", auth=AUTH).text
    wait_for(calls)
    monkeypatch.setattr(app_module, "_run_thread", None)
    assert "Run started" in client.post("/run/score", auth=AUTH).text
    wait_for(calls)
    assert [c[1] for c in calls] == [("--score", "all"), ("--score", "unscored")]


def test_posted_labels():
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    assert app_module._posted("2026-12-28", None, now)[0] == "3d ago"
    assert app_module._posted("2026-12-20T00:00:00.0000", None, now)[0] == "11d ago"
    assert app_module._posted("2026-12-31T08:48:28.999Z", None, now)[0] == "today"
    label, title, sort = app_module._posted(None, "2026-12-29T00:00:00+00:00", now)
    assert label == "~2d ago (first seen)" and sort == "2026-12-29T00:00:00"
    assert "First seen" in title
    assert app_module._posted("garbage", None, now) == ("", "", "")


def test_source_label_and_filter(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_job(conn, dedup_key="a", title="Indeed Job", source="indeed", collector="jobspy")
    add_job(conn, dedup_key="b", title="EdJoin Job", source="edjoin", collector="edjoin")
    client = TestClient(app)
    text = client.get("/?grp=unscored", auth=AUTH).text
    assert "indeed · jobspy" in text and "edjoin" in text
    assert "Indeed Job" in text and "EdJoin Job" in text
    text = client.get("/?grp=unscored&source=edjoin", auth=AUTH).text
    assert "EdJoin Job" in text and "Indeed Job" not in text
    assert "/?grp=reach&source=edjoin" in text
    text = client.get("/?grp=unscored&source=bogus", auth=AUTH).text
    assert "Indeed Job" in text and "EdJoin Job" in text


def test_jobs_table_is_sortable(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_job(conn)
    resp = TestClient(app).get("/?grp=unscored", auth=AUTH)
    text = resp.text
    assert "content-security-policy" not in resp.headers
    assert '<table id="jobs"' in text
    assert 'data-sort="num"' in text and "<th data-sort=\"num\" data-first=\"desc\"" in text
    assert 'data-v="208000.0"' in text


def test_top_applicant_badge(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    marked = add_job(conn, dedup_key="a", title="Marked Job", top_applicant=1)
    other = add_job(conn, dedup_key="b", title="Other Job")
    client = TestClient(app)
    text = client.get("/?grp=unscored", auth=AUTH).text
    assert "Marked Job" in text and "Other Job" in text
    assert text.count("Top applicant") == 1
    assert "· Top applicant" in client.get(f"/jobs/{marked}", auth=AUTH).text
    assert "Top applicant" not in client.get(f"/jobs/{other}", auth=AUTH).text


def test_closed_job_hidden_and_listed_under_closed(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_job(conn, dedup_key="a", title="Open Job", grp="match")
    add_job(
        conn, dedup_key="b", title="Gone Job", grp="match",
        closed_at="2026-12-31T00:00:00+00:00", closed_reason="page says filled",
    )
    client = TestClient(app)
    text = client.get("/?grp=match", auth=AUTH).text
    assert "Open Job" in text and "Gone Job" not in text
    assert "<strong>match (1)</strong>" in text and "closed (1)" in text
    text = client.get("/?grp=closed", auth=AUTH).text
    assert "Gone Job" in text and "Open Job" not in text
    assert "<strong>closed (1)</strong>" in text


def test_reopen_shows_job_again(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job = add_job(
        conn, title="Gone Job", grp="match", closed_at="2026-12-31T00:00:00+00:00",
        closed_reason="page says filled", close_strikes=2,
    )
    client = TestClient(app)
    detail = client.get(f"/jobs/{job}", auth=AUTH).text
    assert "page says filled" in detail and f'action="/jobs/{job}/reopen"' in detail
    r = client.post(f"/jobs/{job}/reopen", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/jobs/{job}"
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
    assert row["closed_at"] is None and row["closed_reason"] is None
    assert row["close_strikes"] == 0 and row["keep_open"] == 1
    assert "Gone Job" in client.get("/?grp=match", auth=AUTH).text
    assert client.post("/jobs/9999/reopen", auth=AUTH).status_code == 404


def test_run_close(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(app_module, "_run_thread", None)
    calls = record_runs(monkeypatch)
    client = TestClient(app)
    assert "Check for closed jobs" in client.get("/", auth=AUTH).text
    assert "Run started" in client.post("/run/close", auth=AUTH).text
    wait_for(calls)
    assert calls == [(45, ("--close",))]
