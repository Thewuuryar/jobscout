import json

import httpx
import pytest
from fastapi.testclient import TestClient

from jobscout._shared import db, llm
from jobscout._shared.settings import Settings
from jobscout.app import runner
from jobscout.app.web.app import app
from jobscout.s02_score import decide, score

from test_runner import AUTH, add_job, setup_env
from test_escalate import GOOD, FakeClient, review_job
from test_decide import FIXTURE, add_unscored, client, good, job, ok_handler, settings


def test_run_fills_trace(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    s = settings()
    j = job()
    trace = {}
    out = decide.run(j, score.code_score(j, s), s, client(ok_handler), trace=trace)
    assert out is not None
    assert trace["kind"] == "decision"
    assert trace["model"] == "jev"
    assert isinstance(trace["questions"], dict)
    assert isinstance(trace["state"], str)
    assert trace["raw"] == json.loads(FIXTURE.read_text())


def test_run_error_fills_trace(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    s = settings()
    j = job()
    trace = {}
    out = decide.run(
        j, score.code_score(j, s), s, client(lambda r: httpx.Response(500)), trace=trace
    )
    assert out is None
    assert trace["error"]


def test_escalate_fills_trace():
    s = settings()
    j = job()
    trace = {}
    decide.escalate(
        j, score.code_score(j, s), s, client=FakeClient(json.dumps(GOOD)), trace=trace
    )
    assert trace["kind"] == "escalation"
    assert trace["raw"] == json.dumps(GOOD)
    assert trace["messages"][0]["role"] == "system"


def test_escalate_failure_fills_error():
    s = settings()
    j = job()
    trace = {}
    with pytest.raises(decide.EscalationError):
        decide.escalate(
            j, score.code_score(j, s), s, client=FakeClient("bad", "bad"), trace=trace
        )
    assert "invalid JSON" in trace["error"]


def test_score_unscored_stores_trace(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")

    def fake(job, code, settings, client=None, trace=None):
        trace.update(kind="decision", raw={"answers": {}})
        return good()

    monkeypatch.setattr(decide, "run", fake)
    assert runner.score_unscored(conn, Settings()) == (1, 0)
    row = conn.execute("SELECT * FROM jobs").fetchone()
    stored = json.loads(row["trace_json"])
    assert stored["call"]["raw"] == {"answers": {}}
    assert stored["steps"][-1]["outcome"] == "match"


def test_failed_call_stores_trace(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")

    def fake(job, code, settings, client=None, trace=None):
        trace["error"] = "boom"
        return None

    monkeypatch.setattr(decide, "run", fake)
    assert runner.score_unscored(conn, Settings()) == (0, 1)
    row = conn.execute("SELECT * FROM jobs").fetchone()
    assert row["grp"] == "unscored"
    stored = json.loads(row["trace_json"])
    assert stored["call"]["error"] == "boom"
    assert stored["steps"][-1]["rule"] == "decision"


def test_ask_stores_escalation_trace(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    fake = FakeClient(json.dumps(GOOD))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    r = TestClient(app).post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    stored = json.loads(row["trace_json"])
    assert stored["call"]["kind"] == "escalation"
    assert stored["steps"][-1]["outcome"] == "reach"


def _set(conn, job_id, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    conn.execute(f"UPDATE jobs SET {sets} WHERE id=?", [*cols.values(), job_id])
    conn.commit()


def _page(job_id):
    r = TestClient(app).get(f"/jobs/{job_id}", auth=AUTH)
    assert r.status_code == 200
    return r.text


def _trace_json(call=None, mode="ai"):
    step = {"rule": "confidence", "outcome": "review", "detail": "fit confidence 0.40 < 0.7"}
    return json.dumps(
        {"scored_at": "2026-12-30T01:02:03+00:00", "mode": mode, "steps": [step], "call": call}
    )


def test_detail_shows_trace(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    call = {
        "kind": "decision", "model": "jev", "state": "STATE-TEXT",
        "questions": {"fit": {}}, "raw": {"answers": {"x": 1}},
    }
    _set(conn, job_id, trace_json=_trace_json(call))
    text = _page(job_id)
    assert "How it was scored" in text
    assert "fit confidence 0.40 &lt; 0.7" in text
    assert "STATE-TEXT" in text
    assert "Query sent" in text
    assert "&#34;x&#34;: 1" in text
    assert "Other mode: code only gives" in text


def test_detail_recomputes_old_job(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    _set(conn, job_id, decision_json=json.dumps(good()))
    assert "Recomputed with the current settings" in _page(job_id)


def test_detail_no_score(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn)
    assert "No score trace." in _page(job_id)


@pytest.mark.parametrize("raw", ["plain text reply", [1, 2]])
def test_detail_raw_string_and_list(monkeypatch, tmp_path, raw):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    call = {"kind": "escalation", "model": "jev", "messages": [], "raw": raw}
    _set(conn, job_id, trace_json=_trace_json(call))
    assert "Model output" in _page(job_id)


def test_detail_code_mode_trace(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    _set(
        conn, job_id, trace_json=_trace_json(mode="code"),
        decision_json=json.dumps(good()),
    )
    text = _page(job_id)
    assert "Grouped by code only." in text
    assert "AI rules give" in text
