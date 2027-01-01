import json

import pytest
from fastapi.testclient import TestClient

from jobscout._shared import llm, settings
from jobscout.app import cli, runner
from jobscout.app.web.app import app
from jobscout.s02_score import decide
from jobscout.s03_tailor import render, tailor

from test_runner import AUTH, add_job, setup_env

DESC = "Intro\nRequirements\nLinux, Ansible, Terraform\nPreferred\nKubernetes"


def ai_off(conn):
    assert settings.set_ai_enabled(conn, False) == []


def no_model(monkeypatch):
    monkeypatch.setattr(decide, "run", lambda *a, **k: pytest.fail("decide.run called"))
    monkeypatch.setattr(decide, "escalate", lambda *a, **k: pytest.fail("escalate called"))
    monkeypatch.setattr(llm, "chat_client", lambda *a, **k: pytest.fail("chat_client called"))


def ai_enabled(conn):
    return settings.load_settings(conn).ai_enabled


def test_toggle_and_redirect(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    r = client.post("/ai", data={"next": "/settings"}, auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    assert ai_enabled(conn) is False
    r = client.post(
        "/ai", data={"on": "1", "next": "/settings"}, auth=AUTH, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    assert ai_enabled(conn) is True


def test_toggle_rejects_offsite_next(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    r = client.post("/ai", data={"next": "//evil.example"}, auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_nav_button_and_banner(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    page = client.get("/", auth=AUTH).text
    assert "Turn AI off" in page and "AI is off" not in page
    ai_off(conn)
    page = client.get("/", auth=AUTH).text
    assert "Turn AI on" in page and "AI is off: jobs are grouped by code only" in page


def test_ai_off_scoring_is_code_only(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    ai_off(conn)
    no_model(monkeypatch)
    unscored = add_job(conn, description=DESC)
    stored = json.dumps({"fit": {"value": "strong match", "confidence": 0.9}})
    kept = add_job(
        conn, dedup_key="k2", description=DESC, grp="review", decision_json=stored,
        llm_note="note", score_json="{}",
    )
    cfg = settings.load_settings(conn)
    scored, left = runner.score_unscored(conn, cfg)
    assert scored == 1 and left == 0
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (unscored,)).fetchone()
    assert row["grp"] in ("match", "reach", "skip")
    assert json.loads(row["trace_json"])["mode"] == "code"
    runner.rescore(conn, cfg, None, [])
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (kept,)).fetchone()
    assert row["decision_json"] == stored and row["llm_note"] == "note"
    assert json.loads(row["trace_json"])["mode"] == "code"
    assert row["grp"] in ("match", "reach", "skip")


@pytest.mark.parametrize("use_ai", [True, False])
def test_verdict_keeps_group_in_both_modes(monkeypatch, tmp_path, use_ai):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(
        conn, description=DESC, grp="skip", review_reason="because", verdict="reject",
        verdict_reason="no", status="new",
    )
    monkeypatch.setattr(decide, "run", lambda *a, **k: {})
    cfg = settings.load_settings(conn)
    rows = conn.execute("SELECT * FROM jobs").fetchall()
    runner._score_rows(conn, cfg, rows, use_ai=use_ai)
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["grp"] == "skip" and row["review_reason"] == "because"
    assert row["score_json"] and row["trace_json"]
    assert json.loads(row["trace_json"])["mode"] == ("ai" if use_ai else "code")


def test_ai_off_rewrite_refused(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, description=DESC, grp="match")
    ai_off(conn)
    monkeypatch.setattr(tailor, "rewrite", lambda *a, **k: pytest.fail("rewrite called"))
    client = TestClient(app)
    r = client.post(f"/jobs/{job_id}/rewrite", auth=AUTH, follow_redirects=False)
    assert r.status_code == 403 and "AI is off" in r.text
    page = client.get(f"/jobs/{job_id}/tailor", auth=AUTH).text
    assert "disabled" in page.split("Rewrite with LLM")[0].rsplit("<button", 1)[1]
    assert "Approve as is (no LLM)" in page


def test_ai_off_approve_plain_works(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = add_job(conn, description=DESC, grp="match")
    ai_off(conn)
    client = TestClient(app)
    out = tmp_path / "out"
    out.mkdir()
    (out / "p.pdf").write_bytes(b"%PDF-plain")
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(out))
    monkeypatch.setattr(render, "pdf", lambda resume, job: str(out / "p.pdf"))
    r = client.post(f"/jobs/{job_id}/approve-plain", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    row = conn.execute("SELECT * FROM tailorings").fetchone()
    assert row["approved"] == 1 and row["pdf_path"] == str(out / "p.pdf")
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "tailored"


def test_cli_seed_skills_refused(monkeypatch, tmp_path, capsys):
    conn = setup_env(monkeypatch, tmp_path)
    ai_off(conn)
    monkeypatch.setattr(tailor, "seed_skills", lambda *a, **k: pytest.fail("seed_skills called"))
    assert cli.main(["seed-skills"]) == 1
    assert "AI is off" in capsys.readouterr().err


def test_cli_import_profile_refused(monkeypatch, tmp_path, capsys):
    conn = setup_env(monkeypatch, tmp_path)
    ai_off(conn)
    monkeypatch.setattr(
        tailor, "import_profile", lambda *a, **k: pytest.fail("import_profile called")
    )
    f = tmp_path / "resume.txt"
    f.write_text("Jane Doe", encoding="utf-8")
    assert cli.main(["import-profile", str(f)]) == 1
    assert "AI is off" in capsys.readouterr().err
