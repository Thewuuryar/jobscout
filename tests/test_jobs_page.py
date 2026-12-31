import time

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
