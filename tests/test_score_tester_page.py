import json

import pytest
import yaml
from fastapi.testclient import TestClient

from jobscout._shared import settings
from jobscout.app import runner, scheduler
from jobscout.app.web.app import app
from jobscout.s02_score import decide

from test_jobs_page import AUTH, add_job, setup_env

DESC = "Requirements\nLinux, Ansible"
GOOD = {
    "fit": {"value": "strong match", "confidence": 0.9},
    "seniority": {"value": "senior", "confidence": 0.9},
}


def fake(job, code, settings, client=None, trace=None):
    trace.update(
        kind="decision",
        questions={"fit": {"instructions": settings.query.fit_instructions}},
        state="S",
        raw={"ok": True},
    )
    return GOOD


def no_model(*a, **kw):
    pytest.fail("model was called")


def posted(conn, **over):
    data = yaml.safe_load(settings.settings_text(conn))
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key].update(value)
        else:
            data[key] = value
    return yaml.safe_dump(data, sort_keys=False)


def post(conn, over=None, **form):
    text = form.pop("text", None) or posted(conn, **(over or {}))
    return TestClient(app).post("/score/test", data={"text": text, **form}, auth=AUTH)


def test_get_shows_text_with_query_block(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    old = yaml.safe_load(settings.settings_text(conn))
    old.pop("query")
    conn.execute(
        "INSERT OR REPLACE INTO kv(key, value) VALUES('settings_yaml', ?)",
        (yaml.safe_dump(old),),
    )
    conn.commit()
    r = TestClient(app).get("/score/test", auth=AUTH)
    assert r.status_code == 200
    assert "fit_instructions" in r.text


def test_with_query_block_unit():
    out = settings.with_query_block("ai_enabled: true\n")
    assert out.count("query:") == 1 and "fit_instructions" in out
    assert settings.with_query_block(out) == out
    assert settings.with_query_block("a: [") == "a: ["


def test_get_checkbox_unchecked(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    text = TestClient(app).get("/score/test", auth=AUTH).text
    tag = text.split('name="call_model"')[1].split(">")[0]
    assert "checked" not in tag


def test_run_without_checkbox_makes_no_call(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", no_model)
    jid = add_job(conn, description=DESC, decision_json=json.dumps(GOOD))
    r = post(conn, job_ids=str(jid))
    assert r.status_code == 200
    assert "1 jobs" in r.text and f'href="/jobs/{jid}"' in r.text


def test_run_shows_old_and_new_group(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", fake)
    jid = add_job(conn, description=DESC, grp="skip")
    r = post(conn, job_ids=str(jid), call_model="1")
    assert "<td>skip</td>" in r.text
    assert "<strong>match</strong>" in r.text
    assert "1 changed group" in r.text
    assert "Query sent" in r.text


def test_run_uses_posted_query(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", fake)
    jid = add_job(conn, description=DESC)
    over = {"query": {"fit_instructions": "CUSTOM {held}"}}
    r = post(conn, over, job_ids=str(jid), call_model="1")
    assert "CUSTOM" in r.text


def test_run_does_not_write(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    settings.settings_text(conn)
    monkeypatch.setattr(decide, "run", fake)
    jid = add_job(conn, description=DESC, grp="skip")

    def snapshot():
        job = tuple(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())
        kv = conn.execute("SELECT value FROM kv WHERE key='settings_yaml'").fetchone()[0]
        return job, kv

    before = snapshot()
    over = {"pay_floor_annual": 150000}
    post(conn, over, job_ids=str(jid), call_model="1")
    assert snapshot() == before


def test_marked_only_and_agreement(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", fake)
    add_job(conn, dedup_key="a", description=DESC, grp="skip", verdict="reject")
    add_job(conn, dedup_key="b", description=DESC, grp="skip")
    r = post(conn, marked="1", call_model="1")
    assert "1 jobs" in r.text
    assert "disagrees" in r.text
    assert "0 of 1 marked jobs agree" in r.text


def test_invalid_yaml_shows_errors_and_no_results(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    add_job(conn, description=DESC)
    r = post(conn, text="a: [")
    assert 'class="errors"' in r.text and "invalid YAML" in r.text
    assert "changed group" not in r.text
    r = TestClient(app).post("/score/test", data={"text": ""}, auth=AUTH)
    assert "settings are empty" in r.text


def test_save_writes_settings(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(scheduler, "reschedule", lambda cfg: None)
    over = {"pay_floor_annual": 150000, "query": {"fit_criteria": ["a", "b", "c"]}}
    r = post(conn, over, action="save")
    assert "Saved." in r.text
    cfg = settings.load_settings(conn)
    assert cfg.pay_floor_annual == 150000
    assert cfg.query.fit_criteria == ["a", "b", "c"]


def test_save_invalid_saves_nothing(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    before = settings.settings_text(conn)
    r = post(conn, text="a: [", action="save")
    assert "invalid YAML" in r.text and "Saved." not in r.text
    assert settings.settings_text(conn) == before


def test_saved_query_used_by_scoring(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(scheduler, "reschedule", lambda cfg: None)
    seen = []

    def recording(job, code, cfg, client=None, trace=None):
        seen.append(cfg.query.fit_instructions)
        return fake(job, code, cfg, client, trace)

    monkeypatch.setattr(decide, "run", recording)
    add_job(conn, description=DESC)
    post(conn, {"query": {"fit_instructions": "SAVED {held}"}}, action="save")
    runner.score_unscored(conn, settings.load_settings(conn))
    assert seen == ["SAVED {held}"]


def test_prefill_does_not_run(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", no_model)
    add_job(conn, description=DESC)
    r = post(conn, text="a: [", action="prefill")
    assert r.status_code == 200
    assert "errors" not in r.text and "changed group" not in r.text
    assert "a: [" in r.text


def test_unknown_action_400(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    assert post(conn, action="bogus").status_code == 400
    assert post(conn, mode="bogus").status_code == 400


def test_auth_required(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    assert TestClient(app).get("/score/test").status_code == 401
    assert TestClient(app).post("/score/test", data={"text": "x"}).status_code == 401


def test_code_mode_uses_code_only(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(decide, "run", no_model)
    jid = add_job(conn, title="Wizard", description=DESC, grp="match")
    over = {"code_only": {"title_skip_words": ["Wizard"]}}
    r = post(conn, over, job_ids=str(jid), mode="code")
    assert "<strong>skip</strong>" in r.text


def ai_off(conn):
    assert settings.set_ai_enabled(conn, False) == []


def test_call_model_refused_when_ai_off(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    ai_off(conn)
    monkeypatch.setattr(decide, "run", no_model)
    jid = add_job(conn, description=DESC)
    r = post(conn, job_ids=str(jid), call_model="1")
    assert "AI is off: untick Call the model" in r.text
    assert "changed group" not in r.text


def test_mode_defaults_to_code_when_ai_off(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    ai_off(conn)
    monkeypatch.setattr(decide, "run", no_model)
    text = TestClient(app).get("/score/test", auth=AUTH).text
    assert '<option value="code" selected>' in text
    tag = text.split('name="call_model"')[1].split(">")[0]
    assert "disabled" in tag
    jid = add_job(conn, description=DESC)
    r = post(conn, job_ids=str(jid))
    assert "1 jobs" in r.text and '<option value="code" selected>' in r.text
