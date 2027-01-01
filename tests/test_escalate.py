import json
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from jobscout._shared import llm, settings
from jobscout.s02_score import score
from jobscout._shared.settings import Settings, Skill
from jobscout.app.web.app import app

from test_runner import AUTH, add_job, setup_env

DESCRIPTION = "Intro\nRequirements\nLinux, Ansible, Terraform, Docker\nPreferred\nKubernetes"


class FakeClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        msg = SimpleNamespace(content=reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


GOOD = {
    "fit": "strong match", "seniority": "senior", "clearance_required": False,
    "remote_usa_ok": None, "must_have": {"Terraform": False, "Docker": False},
    "title_relevant": True, "confidence": 0.9, "note": "Solid fit.",
}


def review_job(conn, key="k"):
    cfg = Settings(
        skills={
            "Linux": Skill(held=True), "Ansible": Skill(held=True),
            "Terraform": Skill(), "Docker": Skill(),
        }
    )
    assert not settings.save_settings(conn, yaml.safe_dump(cfg.model_dump(mode="json")))
    job = {"title": "Systems Engineer", "description": DESCRIPTION}
    code = score.code_score(job, cfg)
    job_id = add_job(
        conn, dedup_key=key, title="Systems Engineer", description=DESCRIPTION, grp="review",
        review_reason="low confidence on fit", score_json=json.dumps(code),
    )
    return job_id, code


def test_detail_page_and_404(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    client = TestClient(app)
    assert client.get(f"/jobs/{job_id}").status_code == 401
    r = client.get(f"/jobs/{job_id}", auth=AUTH)
    assert r.status_code == 200
    assert "Systems Engineer" in r.text and "Ask the model" in r.text
    assert "low confidence on fit" in r.text and "Requirements" in r.text
    assert client.get("/jobs/999", auth=AUTH).status_code == 404
    assert client.post("/jobs/999/ask", auth=AUTH).status_code == 404


def test_ask_regroups_job(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, code = review_job(conn)
    fake = FakeClient(json.dumps(GOOD))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    client = TestClient(app)
    r = client.post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/jobs/{job_id}"
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert call["model"] == "worker"
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["grp"] == "reach"  # coverage 50%, title fits, no blockers
    assert row["review_reason"] is None
    assert row["llm_note"] == "Solid fit."
    decision = json.loads(row["decision_json"])
    assert decision["fit"] == {"value": "strong match", "confidence": 0.9}
    assert decision["clearance_required"] == {"value": 0.0, "confidence": 0.9}
    assert decision["must_have_1"]["value"] == 0.0  # code["missing"][0]
    assert "remote_usa_ok" not in decision
    assert "Solid fit." in client.get(f"/jobs/{job_id}", auth=AUTH).text


def test_ask_invalid_json_twice_keeps_review(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    fake = FakeClient("not json", json.dumps({**GOOD, "fit": "great"}))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    client = TestClient(app)
    r = client.post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 502 and "invalid JSON twice" in r.text
    assert len(fake.calls) == 2
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["grp"] == "review" and row["llm_note"] is None


def test_ask_retries_once_then_succeeds_and_api_error(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    fake = FakeClient("{bad", json.dumps(GOOD))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    client = TestClient(app)
    r = client.post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and len(fake.calls) == 2

    job2, _ = review_job(conn, key="k2")
    fake = FakeClient(RuntimeError("boom"))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    r = client.post(f"/jobs/{job2}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 502 and "boom" in r.text and len(fake.calls) == 1


def test_ask_refused_when_ai_off(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    assert not settings.set_ai_enabled(conn, False)
    monkeypatch.setattr(llm, "chat_client", lambda: pytest.fail("model called"))
    r = TestClient(app).post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 403


def test_ask_on_match_job_regroups(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, code = review_job(conn)
    conn.execute("UPDATE jobs SET grp='match' WHERE id=?", (job_id,))
    conn.commit()
    fake = FakeClient(json.dumps(GOOD))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    r = TestClient(app).post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and len(fake.calls) == 1


def test_ask_keeps_verdict_group(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    conn.execute(
        "UPDATE jobs SET grp='skip', verdict='reject', review_reason=NULL WHERE id=?", (job_id,)
    )
    conn.commit()
    fake = FakeClient(json.dumps(GOOD))
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    r = TestClient(app).post(f"/jobs/{job_id}/ask", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["grp"] == "skip" and row["verdict"] == "reject"
    assert row["llm_note"] == "Solid fit."


def test_detail_shows_ask_on_every_job(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    conn.execute("UPDATE jobs SET grp='match' WHERE id=?", (job_id,))
    conn.commit()
    r = TestClient(app).get(f"/jobs/{job_id}", auth=AUTH)
    assert "Ask the model" in r.text


def test_detail_no_model_call_on_view(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id, _ = review_job(conn)
    monkeypatch.setattr(llm, "chat_client", lambda: pytest.fail("model called"))
    assert TestClient(app).get(f"/jobs/{job_id}", auth=AUTH).status_code == 200
