import html
import json
import re

from fastapi.testclient import TestClient

from jobscout._shared import llm
from jobscout.app.web.app import app

from test_jobs_page import AUTH, add_job, setup_env

CODE_SIXTY = {
    "blockers": [], "missing": [], "coverage": 0.6, "title_exact": True, "years_short": 0,
}
GOOD = {
    "fit": {"value": "strong match", "confidence": 0.9},
    "seniority": {"value": "senior", "confidence": 0.9},
}
JUNIOR = {
    "fit": {"value": "strong match", "confidence": 0.9},
    "seniority": {"value": "junior", "confidence": 0.9},
}


def env(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBSCOUT_LABELED", str(tmp_path / "labeled"))
    return setup_env(monkeypatch, tmp_path)


def match_jobs(conn, n=3):
    return [
        add_job(
            conn, dedup_key=f"k{i}", url=f"https://x.test/{i}", title=f"Job {i}",
            score_json=json.dumps(CODE_SIXTY), decision_json=json.dumps(GOOD),
            verdict="match", verdict_reason="great fit", grp="match",
        )
        for i in range(n)
    ]


def analyze(**form):
    return TestClient(app).post("/score/analyze", data=form, auth=AUTH)


def hidden_text(page):
    return html.unescape(re.search(r'name="text" value="([^"]*)"', page).group(1))


def test_get_has_button(monkeypatch, tmp_path):
    env(monkeypatch, tmp_path)
    r = TestClient(app).get("/score/analyze", auth=AUTH)
    assert r.status_code == 200
    assert "<button" in r.text and "Analyze</button>" in r.text
    assert "Analyze uses no model." in r.text
    assert 'name="mode" value="ai" checked' in r.text


def test_post_empty(monkeypatch, tmp_path):
    env(monkeypatch, tmp_path)
    r = analyze(mode="ai")
    assert r.status_code == 200
    assert "No verdicts, labels or moved jobs with a stored score yet." in r.text
    assert "Also learn from the AI&#39;s groups</p>" not in r.text
    r = analyze(mode="code")
    assert "or tick Also learn from the AI" in r.text


def test_post_bad_mode(monkeypatch, tmp_path):
    env(monkeypatch, tmp_path)
    assert analyze(mode="nope").status_code == 400


def test_post_shows_mismatch_reason_and_suggestion(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    ids = match_jobs(conn)
    r = analyze(mode="ai")
    assert r.status_code == 200
    assert "great fit" in r.text
    assert "Lower match_min" in r.text
    for i in ids:
        assert f'href="/jobs/{i}"' in r.text
    assert "Try in tester" in r.text
    assert "3 jobs: 3 verdicts, 0 labels, 0 status changes." in r.text


def test_try_in_tester_round_trip(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    page = analyze(mode="ai").text
    text = hidden_text(page)
    new = re.search(r"match_min: ([\d.]+)", text).group(1)
    r = TestClient(app).post(
        "/score/test", data={"text": text, "action": "prefill", "mode": "ai", "marked": "1"},
        auth=AUTH,
    )
    assert r.status_code == 200
    area = r.text.split("<textarea")[1].split("</textarea>")[0]
    assert f"match_min: {new}" in html.unescape(area)
    assert f"match_min: {new}" in area


def test_analyze_writes_nothing(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    analyze(mode="ai")  # first use may store the default settings

    def snapshot():
        return (
            [tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")],
            [tuple(r) for r in conn.execute("SELECT * FROM kv ORDER BY key")],
        )

    before = snapshot()
    analyze(mode="ai")
    analyze(mode="code", ai_signal="1")
    assert snapshot() == before


def test_no_model_call_without_llm(monkeypatch, tmp_path):
    import pytest

    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    monkeypatch.setattr(llm, "chat_client", lambda *a, **kw: pytest.fail("model was called"))
    assert analyze(mode="ai").status_code == 200
    assert analyze(mode="code", ai_signal="1").status_code == 200


def test_auth_required(monkeypatch, tmp_path):
    env(monkeypatch, tmp_path)
    assert TestClient(app).get("/score/analyze").status_code == 401
    assert TestClient(app).post("/score/analyze", data={}).status_code == 401


def director_jobs(conn, n=3):
    return [
        add_job(
            conn, dedup_key=f"d{i}", url=f"https://x.test/d{i}",
            title="Director, Systems Engineer",
            score_json=json.dumps({**CODE_SIXTY, "coverage": 0.9}),
            decision_json=json.dumps(JUNIOR), grp="skip",
        )
        for i in range(n)
    ]


def test_code_mode_suggests_title_word(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    director_jobs(conn)
    r = analyze(mode="code", ai_signal="1")
    assert r.status_code == 200
    assert "Add &#34;director&#34;" in r.text or 'Add "director"' in r.text
    assert "AI groups: code agrees on 0 of 3" in r.text


def test_ai_signal_ignored_in_ai_mode(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    director_jobs(conn)
    r = analyze(mode="ai", ai_signal="1")
    assert r.status_code == 200
    assert "No verdicts, labels or moved jobs" in r.text
    assert 'name="ai_signal" value="1" checked' in r.text


def test_try_in_tester_carries_mode(monkeypatch, tmp_path):
    conn = env(monkeypatch, tmp_path)
    director_jobs(conn)
    page = analyze(mode="code", ai_signal="1").text
    form = page.split('action="/score/test"')[1].split("</form>")[0]
    assert 'name="mode" value="code"' in form
    assert 'name="action" value="prefill"' in form
    assert 'name="marked" value="1"' in form
    assert 'name="ai_signal" value="1"' in form
    assert 'name="mode" value="code" checked' in page
    r = TestClient(app).post(
        "/score/test",
        data={"text": hidden_text(page), "action": "prefill", "mode": "code", "marked": "1"},
        auth=AUTH,
    )
    assert r.status_code == 200
    assert '<option value="code" selected>' in r.text


ADVICE = json.dumps(
    {
        "summary": "Lower match_min please.",
        "reviews": [{"id": "cutoffs.match_min", "verdict": "agree", "reason": "fits"}],
        "changes": [{"path": "cutoffs.match_min", "value": 0.6, "reason": "all are 0.6"}],
    }
)


def test_ask_llm_button_shows_advice(monkeypatch, tmp_path):
    from test_escalate import FakeClient

    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    client = FakeClient(ADVICE)
    monkeypatch.setattr(llm, "chat_client", lambda *a, **kw: client)
    page = analyze(mode="ai").text
    assert "Ask LLM for changes" in page and 'name="llm" value="1"' in page
    r = analyze(mode="ai", llm="1")
    assert r.status_code == 200
    assert "Lower match_min please." in r.text and "Sent 3 jobs." in r.text
    assert r.text.count("Try in tester") == 2
    assert "fixes 3, breaks 0" in r.text
    assert len(client.calls) == 1


def test_ask_llm_failure_shows_error(monkeypatch, tmp_path):
    from test_escalate import FakeClient

    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    client = FakeClient(RuntimeError("boom"))
    monkeypatch.setattr(llm, "chat_client", lambda *a, **kw: client)
    r = analyze(mode="ai", llm="1")
    assert r.status_code == 200
    assert "Ask LLM failed: LLM call failed: boom" in r.text


def test_ask_llm_refused_when_ai_off(monkeypatch, tmp_path):
    import pytest

    from jobscout._shared import settings

    conn = env(monkeypatch, tmp_path)
    match_jobs(conn)
    assert not settings.set_ai_enabled(conn, False)
    monkeypatch.setattr(llm, "chat_client", lambda *a, **kw: pytest.fail("model was called"))
    r = analyze(mode="ai", llm="1")
    assert "Ask LLM failed: AI is off" in r.text
    assert "disabled" in r.text
