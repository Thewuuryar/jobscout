import json

import httpx
import pytest

from jobscout._shared.settings import CodeOnly, Query, Settings
from jobscout.s02_score import score, tester

from test_runner import add_job, setup_env
from test_decide import client, job, settings

ANSWERS = {
    "answers": {
        "fit": {
            "type": "score", "score": 3,
            "legend": {"0": "no fit", "1": "stretch", "2": "within reach", "3": "strong match"},
            "confidence": 0.9,
        },
        "seniority": {"type": "choice", "choice": "senior", "confidence": 0.9},
        "clearance_required": {"type": "noul", "noul": 0.02},
    }
}

STORED = {
    "fit": {"value": "strong match", "confidence": 0.9},
    "seniority": {"value": "senior", "confidence": 0.9},
    "clearance_required": {"value": 0.02, "confidence": 0.98},
}


def handler(request):
    return httpx.Response(200, json=ANSWERS)


def no_call(request):
    pytest.fail("model was called")


def tjob(**kw):
    return job(id=1, grp="unscored", description="Requirements\nLinux, Ansible", **kw)


def test_run_test_default_makes_no_call():
    j = tjob(decision_json=json.dumps(STORED))
    out = tester.run_test([j], settings(), client=client(no_call))
    assert out[0]["call"] is None
    assert out[0]["new_grp"] == "match"


def test_run_test_calls_model_and_groups(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    out = tester.run_test([tjob()], settings(), call_model=True, client=client(handler))
    r = out[0]
    assert r["new_grp"] == "match"
    assert "fit" in r["call"]["questions"]
    assert r["error"] is None


def test_run_test_uses_settings_query(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    seen = {}

    def h(request):
        seen["body"] = request.content.decode()
        return handler(request)

    s = Settings(query=Query(fit_instructions="CUSTOM {held}"))
    tester.run_test([tjob()], s, call_model=True, client=client(h))
    assert "CUSTOM " in seen["body"]


def test_run_test_without_model_uses_stored_decision():
    with_dec = tjob(decision_json=json.dumps(STORED))
    without = tjob()
    without["id"] = 2
    out = tester.run_test([with_dec, without], settings(), client=client(no_call))
    assert out[0]["new_grp"] == "match" and out[0]["call"] is None
    assert out[1]["new_grp"] == "unscored" and out[1]["call"] is None


def test_run_test_failed_call(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    calls = []

    def h(request):
        calls.append(1)
        return httpx.Response(500) if len(calls) == 1 else handler(request)

    second = tjob()
    second["id"] = 2
    out = tester.run_test([tjob(), second], settings(), call_model=True, client=client(h))
    assert out[0]["new_grp"] == "unscored" and out[0]["error"]
    assert out[1]["new_grp"] == "match" and out[1]["error"] is None


def test_agrees_with_verdict():
    s = Settings(
        skills=settings().skills, code_only=CodeOnly(title_skip_words=["Wizard"])
    )
    rejected = tjob(verdict="reject", title="Wizard")
    wrong = tjob(verdict="match", title="Wizard")
    unmarked = tjob()
    out = tester.run_test([rejected, wrong, unmarked], s, mode="code")
    assert out[0]["new_grp"] == "skip" and out[0]["agrees"] is True
    assert out[1]["new_grp"] == "skip" and out[1]["agrees"] is False
    assert out[2]["agrees"] is None
    assert tester.summary(out) == {"total": 3, "changed": 3, "marked": 2, "agree": 1}


def test_run_test_code_mode():
    s = Settings(
        skills=settings().skills, code_only=CodeOnly(title_skip_words=["Wizard"])
    )
    out = tester.run_test(
        [tjob(title="Wizard"), tjob()], s, call_model=True, client=client(no_call), mode="code"
    )
    assert out[0]["new_grp"] == "skip" and out[0]["call"] is None
    assert out[1]["new_grp"] == "match"


def test_pick_jobs(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    ids = [
        add_job(conn, dedup_key=f"k{i}", grp="match" if i % 2 else "skip") for i in range(25)
    ]
    conn.execute("UPDATE jobs SET verdict='match' WHERE id IN (?, ?)", (ids[3], ids[4]))
    conn.commit()
    assert len(tester.pick_jobs(conn, limit=50)) == 20
    assert len(tester.pick_jobs(conn)) == 5
    assert [j["id"] for j in tester.pick_jobs(conn, ids=[ids[2], ids[0]])] == [ids[0], ids[2]]
    assert {j["grp"] for j in tester.pick_jobs(conn, grp="skip")} == {"skip"}
    assert {j["id"] for j in tester.pick_jobs(conn, marked=True)} == {ids[3], ids[4]}
