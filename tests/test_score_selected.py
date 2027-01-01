import json

import pytest
from fastapi.testclient import TestClient

from jobscout._shared import settings
from jobscout.app.web.app import app
from jobscout.s02_score import decide

from test_runner import AUTH, add_job, setup_env
from test_decide import good

URL = "/jobs/score-selected"


def post(client, data):
    return client.post(URL, data=data, auth=AUTH, follow_redirects=False)


def row(conn, job_id):
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def two_jobs(conn):
    return add_job(conn), add_job(conn, dedup_key="k2", title="Other Role")


def fake_good(job, code, cfg, *a, trace=None, **kw):
    if trace is not None:
        trace.update(kind="decision", model="jev")
    return good()


def no_call(*a, **kw):
    pytest.fail("model called")


def test_code_scores_only_selected(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a, b = two_jobs(conn)
    monkeypatch.setattr(decide, "run", no_call)
    r = post(TestClient(app), {"ids": [a], "mode": "code", "grp": "unscored"})
    assert r.status_code == 303
    assert "scored=1" in r.headers["location"]
    assert row(conn, a)["score_json"] is not None
    assert json.loads(row(conn, a)["trace_json"])["mode"] == "code"
    assert row(conn, b)["score_json"] is None
    assert row(conn, b)["grp"] == "unscored"


def test_code_keeps_decision_json(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn, decision_json=json.dumps(good()), llm_note="note")
    monkeypatch.setattr(decide, "run", no_call)
    post(TestClient(app), {"ids": [a], "mode": "code"})
    assert json.loads(row(conn, a)["decision_json"]) == good()
    assert row(conn, a)["llm_note"] == "note"


def test_ai_scores_selected(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a, b = two_jobs(conn)
    monkeypatch.setattr(decide, "run", fake_good)
    r = post(TestClient(app), {"ids": [a], "mode": "ai"})
    assert r.status_code == 303 and "scored=1" in r.headers["location"]
    trace = json.loads(row(conn, a)["trace_json"])
    assert trace["mode"] == "ai" and trace["call"]["kind"] == "decision"
    assert json.loads(row(conn, a)["decision_json"]) == good()
    assert row(conn, b)["score_json"] is None


def test_ai_failed_call_leaves_job(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    before = tuple(row(conn, a))
    monkeypatch.setattr(decide, "run", lambda *a, **kw: None)
    r = post(TestClient(app), {"ids": [a], "mode": "ai"})
    assert r.status_code == 303
    assert "scored=0" in r.headers["location"] and "failed=1" in r.headers["location"]
    assert tuple(row(conn, a)) == before


def test_ai_cap(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", no_call)
    r = post(TestClient(app), {"ids": list(range(1, 22)), "mode": "ai"})
    assert r.status_code == 400
    assert "at most 20" in r.json()["detail"]


def test_ai_refused_when_off(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    assert settings.set_ai_enabled(conn, False) == []
    monkeypatch.setattr(decide, "run", no_call)
    r = post(TestClient(app), {"ids": [a], "mode": "ai"})
    assert r.status_code == 403
    assert row(conn, a)["score_json"] is None


def test_no_ids_400(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    assert post(TestClient(app), {"mode": "code"}).status_code == 400


def test_invalid_mode_400(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    assert post(TestClient(app), {"ids": [a], "mode": "bogus"}).status_code == 400
    assert post(TestClient(app), {"ids": [a]}).status_code == 400


@pytest.mark.parametrize("mode", ["code", "ai"])
def test_verdict_job_keeps_group(monkeypatch, tmp_path, mode):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn, grp="skip", verdict="reject", verdict_reason="no")
    monkeypatch.setattr(decide, "run", fake_good)
    post(TestClient(app), {"ids": [a], "mode": mode})
    assert row(conn, a)["grp"] == "skip"
    assert row(conn, a)["score_json"] is not None


def test_redirect_keeps_group(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    monkeypatch.setattr(decide, "run", no_call)
    client = TestClient(app)
    loc = post(client, {"ids": [a], "mode": "code", "grp": "skip"}).headers["location"]
    assert loc.startswith("/?grp=skip&")
    loc = post(client, {"ids": [a], "mode": "code", "grp": "bogus"}).headers["location"]
    assert "grp=" not in loc


def test_jobs_page_has_checkboxes(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_job(conn)
    text = TestClient(app).get("/", auth=AUTH).text
    assert 'name="ids"' in text and 'form="score-selected"' in text
    assert "Score selected with AI" in text


def test_status_change_row_has_checkbox(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    r = TestClient(app).post(f"/jobs/{a}/status", data={"status": "shortlisted"}, auth=AUTH)
    assert r.status_code == 200 and 'name="ids"' in r.text


def test_auth_required(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn)
    assert TestClient(app).post(URL, data={"ids": [a], "mode": "code"}).status_code == 401
