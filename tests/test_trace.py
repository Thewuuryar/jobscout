import json

import httpx
import pytest
from fastapi.testclient import TestClient

from jobscout._shared import db, llm
from jobscout._shared.settings import Settings
from jobscout.app import runner
from jobscout.app.web.app import app
from jobscout.s02_score import decide, score

from test_runner import AUTH, setup_env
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
