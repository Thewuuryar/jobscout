import json
from pathlib import Path

import httpx

from jobscout._shared import db
from jobscout.app import runner
from jobscout.s02_score import decide, score
from jobscout._shared.settings import Settings, Skill

FIXTURE = Path(__file__).parent / "fixtures" / "systemone_response.json"

DESCRIPTION = (
    "Intro text\nRequirements\nLinux, Ansible, Terraform, Docker, Packer, Vault\n"
    "Preferred\nKubernetes"
)


def settings():
    return Settings(
        skills={
            "Linux": Skill(held=True),
            "Ansible": Skill(held=True),
            "Terraform": Skill(),
            "Docker": Skill(),
            "Packer": Skill(),
            "Vault": Skill(),
        }
    )


def job(**kw):
    base = {
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "remote_type": "onsite", "description": DESCRIPTION,
    }
    base.update(kw)
    return base


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def ok_handler(request):
    return httpx.Response(200, json=json.loads(FIXTURE.read_text()))


def test_run_parses_all_answer_types(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    monkeypatch.setenv("LITELLM_API_KEY", "k")
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return ok_handler(request)

    s = settings()
    j = job()
    out = decide.run(j, score.code_score(j, s), s, client(handler))
    assert out["clearance_required"] == {"value": 0.04, "confidence": 0.93}
    assert out["seniority"] == {"value": "senior", "confidence": 0.81}
    assert out["fit"] == {"value": "within reach", "confidence": 0.77}
    assert seen["url"] == "http://litellm.test/v1/systemone"
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["model"] == "jev"
    assert seen["body"]["state"].startswith("Systems Engineer\nAcme\n")
    assert "fit" in seen["body"]["questions"]


def test_noul_without_confidence_uses_max_p():
    data = {"answers": {"q": {"type": "noul", "noul": 0.2}}}
    assert decide.parse_answers(data) == {"q": {"value": 0.2, "confidence": 0.8}}


def test_http_error_returns_none():
    s = settings()
    j = job()
    code = score.code_score(j, s)
    assert decide.run(j, code, s, client(lambda r: httpx.Response(500))) is None


def test_bad_json_returns_none():
    s = settings()
    j = job()
    code = score.code_score(j, s)
    assert decide.run(j, code, s, client(lambda r: httpx.Response(200, text="nope"))) is None


def test_timeout_returns_none():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    s = settings()
    j = job()
    assert decide.run(j, score.code_score(j, s), s, client(handler)) is None


def test_build_questions_conditional():
    s = settings()
    j = job()
    code = score.code_score(j, s)
    q = decide.build_questions(j, code)
    assert q["fit"]["type"] == "score" and q["fit"]["instructions"].endswith("Ansible, Linux")
    assert q["seniority"]["type"] == "choice" and "manager" in q["seniority"]["criteria"]
    assert q["clearance_required"]["type"] == "noul"
    assert "remote_usa_ok" not in q
    assert code["title_exact"] and "title_relevant" not in q
    # 4 missing skills (Docker, Packer, Terraform, Vault): only the first 3 are asked
    assert sorted(k for k in q if k.startswith("must_have")) == [
        "must_have_1", "must_have_2", "must_have_3",
    ]
    assert q["must_have_1"]["instructions"] == "The posting treats Docker as a hard requirement"

    remote = job(remote_type="remote", title="Wizard")
    q = decide.build_questions(remote, score.code_score(remote, s))
    assert "remote_usa_ok" in q and "title_relevant" in q


def test_build_state_truncates_and_prefers_required():
    j = job(description="Requirements\nLinux\nPreferred\n" + "x" * 7000)
    state = decide.build_state(j)
    assert state.startswith("Systems Engineer\nAcme\nLos Angeles, CA\nonsite\n\nLinux")
    assert "xxx" not in state
    long = job(description="y" * 7000)
    assert len(decide.build_state(long)) == 6000


def add_unscored(conn, key, **kw):
    row = {
        "dedup_key": key, "title": "Systems Engineer", "company": "Acme",
        "location_text": "Los Angeles, CA", "remote_type": "onsite",
        "description": "Requirements\nLinux, Ansible", "first_seen": "2026-12-30",
        "status": "new", "grp": "unscored",
    }
    row.update(kw)
    conn.execute(
        f"INSERT INTO jobs ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
        list(row.values()),
    )
    conn.commit()


def good(*a, **kw):
    return {
        "fit": {"value": "strong match", "confidence": 0.9},
        "seniority": {"value": "senior", "confidence": 0.9},
        "clearance_required": {"value": 0.02, "confidence": 0.98},
    }


def test_score_unscored_stores_results(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")
    add_unscored(conn, "b")
    monkeypatch.setattr(decide, "run", good)
    assert runner.score_unscored(conn, Settings()) == (2, 0)
    row = conn.execute("SELECT * FROM jobs WHERE dedup_key='a'").fetchone()
    assert row["grp"] == "match"
    assert json.loads(row["score_json"])["held"] == ["Ansible", "Linux"]
    assert json.loads(row["decision_json"])["seniority"]["value"] == "senior"


def test_score_unscored_failed_call_stays_unscored(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")
    monkeypatch.setattr(decide, "run", lambda *a, **kw: None)
    assert runner.score_unscored(conn, Settings()) == (0, 1)
    assert conn.execute("SELECT grp FROM jobs").fetchone()[0] == "unscored"


def test_score_unscored_limit(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    for i in range(3):
        add_unscored(conn, str(i))
    monkeypatch.setattr(decide, "run", good)
    assert runner.score_unscored(conn, Settings(), limit=2) == (2, 1)


def test_main_scores_and_records_summary(tmp_path, monkeypatch):
    conn = db.connect()
    add_unscored(conn, "a")
    conn.close()
    monkeypatch.setattr(runner, "collect", lambda settings, errors: [])
    monkeypatch.setattr(decide, "run", good)
    assert runner.main() == 0
    conn = db.connect()
    summary = json.loads(conn.execute("SELECT summary_json FROM runs").fetchone()[0])
    assert summary["scored"] == 1 and summary["unscored_left"] == 0
    assert conn.execute("SELECT grp FROM jobs").fetchone()[0] == "match"
