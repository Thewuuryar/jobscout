import json
import time

from fastapi.testclient import TestClient

from jobscout._shared.settings import Settings
from jobscout.app import runner
from jobscout.app.web.app import app
from jobscout.s02_score import decide

from test_decide import add_unscored, good
from test_escalate import review_job
from test_runner import AUTH, add_job, setup_env

WHY = "needs on-call every week"


def get(conn, job_id):
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def test_reject_with_reason_moves_to_skip(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, grp="match", status="shortlisted", review_reason="old")
    client = TestClient(app)
    r = client.post(
        f"/jobs/{job_id}/verdict", data={"verdict": "reject", "reason": f"  {WHY} "},
        auth=AUTH, follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == f"/jobs/{job_id}"
    row = get(conn, job_id)
    assert row["grp"] == "skip" and row["verdict"] == "reject"
    assert row["verdict_reason"] == WHY and row["verdict_at"]
    assert row["review_reason"] is None
    assert row["status"] == "shortlisted"
    page = client.get(f"/jobs/{job_id}", auth=AUTH).text
    assert WHY in page and "Clear verdict" in page and "Rejected" in page


def test_mark_match_moves_to_match(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, grp="skip")
    client = TestClient(app)
    r = client.post(
        f"/jobs/{job_id}/verdict", data={"verdict": "match", "reason": WHY},
        auth=AUTH, follow_redirects=False,
    )
    assert r.status_code == 303
    row = get(conn, job_id)
    assert row["grp"] == "match" and row["verdict"] == "match" and row["status"] == "new"
    assert "Marked as match" in client.get(f"/jobs/{job_id}", auth=AUTH).text


def test_reason_required(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, grp="review")
    client = TestClient(app)
    for reason in ("", "   "):
        r = client.post(
            f"/jobs/{job_id}/verdict", data={"verdict": "reject", "reason": reason}, auth=AUTH
        )
        assert r.status_code == 400 and "a reason is required" in r.text
    row = get(conn, job_id)
    assert row["grp"] == "review" and row["verdict"] is None


def test_invalid_verdict_400(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, grp="review")
    client = TestClient(app)
    for data in ({"verdict": "maybe", "reason": WHY}, {"reason": WHY}):
        r = client.post(f"/jobs/{job_id}/verdict", data=data, auth=AUTH)
        assert r.status_code == 400 and "invalid verdict" in r.text
    assert get(conn, job_id)["grp"] == "review"


def test_unknown_job_404(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    r = client.post("/jobs/999/verdict", data={"verdict": "reject", "reason": WHY}, auth=AUTH)
    assert r.status_code == 404
    assert client.post("/jobs/999/verdict/clear", auth=AUTH).status_code == 404


def test_clear_regroups_from_stored_score(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    decision = {
        "fit": {"value": "strong match", "confidence": 0.9},
        "seniority": {"value": "senior", "confidence": 0.9},
        "clearance_required": {"value": 0.0, "confidence": 0.9},
        "must_have_1": {"value": 0.0, "confidence": 0.9},
    }
    conn.execute("UPDATE jobs SET decision_json=? WHERE id=?", (json.dumps(decision), job_id))
    conn.commit()
    client = TestClient(app)
    client.post(f"/jobs/{job_id}/verdict", data={"verdict": "match", "reason": WHY}, auth=AUTH)
    assert get(conn, job_id)["grp"] == "match"
    r = client.post(f"/jobs/{job_id}/verdict/clear", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/jobs/{job_id}"
    row = get(conn, job_id)
    assert row["grp"] == "reach" and row["review_reason"] is None
    assert row["verdict"] is None and row["verdict_reason"] is None and row["verdict_at"] is None


def test_clear_without_score_is_unscored(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, grp="skip")
    client = TestClient(app)
    client.post(f"/jobs/{job_id}/verdict", data={"verdict": "reject", "reason": WHY}, auth=AUTH)
    client.post(f"/jobs/{job_id}/verdict/clear", auth=AUTH)
    row = get(conn, job_id)
    assert row["grp"] == "unscored" and row["review_reason"] is None
    assert row["verdict"] is None and row["verdict_at"] is None


def test_rescore_skips_verdict_jobs(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_unscored(conn, "v", grp="skip", score_json="{}", verdict="reject", verdict_reason=WHY)
    add_unscored(conn, "o", grp="skip", score_json="{}")
    calls = []

    def fake(*a, **kw):
        calls.append(1)
        return good()

    monkeypatch.setattr(decide, "run", fake)
    assert runner.rescore(conn, Settings(), time.monotonic() + 60, []) == (1, 0, 0)
    assert len(calls) == 1
    rows = {r["dedup_key"]: r for r in conn.execute("SELECT * FROM jobs")}
    assert rows["v"]["grp"] == "skip" and rows["v"]["score_json"] == "{}"
    assert rows["o"]["score_json"] != "{}"


def test_auth_required(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn)
    client = TestClient(app)
    data = {"verdict": "reject", "reason": WHY}
    assert client.post(f"/jobs/{job_id}/verdict", data=data).status_code == 401
    assert client.post(f"/jobs/{job_id}/verdict/clear").status_code == 401
    assert get(conn, job_id)["verdict"] is None
