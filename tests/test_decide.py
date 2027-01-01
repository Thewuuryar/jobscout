import json
import time
from pathlib import Path

import httpx
import pytest

from jobscout._shared import db
from jobscout.app import runner
from jobscout.s02_score import decide, score
from jobscout._shared.settings import Query, Settings, Skill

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


EXPECTED_QUESTIONS = {
    "fit": {
        "type": "score",
        "instructions": "How well does a candidate with these skills fit this job: Ansible, Linux",
        "criteria": ["no fit", "stretch", "within reach", "strong match"],
    },
    "seniority": {
        "type": "choice",
        "instructions": "What seniority level is this job?",
        "criteria": {
            "junior": "entry level or under 3 years",
            "mid": "3 to 6 years",
            "senior": "senior individual contributor",
            "staff_principal": "staff, principal or architect",
            "manager": "people manager",
        },
    },
    "clearance_required": {
        "type": "noul",
        "instructions": "The job requires a security clearance",
    },
    "remote_usa_ok": {
        "type": "noul",
        "instructions": "A remote worker living anywhere in the USA may apply",
    },
    "must_have_1": {
        "type": "noul",
        "instructions": "The posting treats Docker as a hard requirement",
    },
    "must_have_2": {
        "type": "noul",
        "instructions": "The posting treats Packer as a hard requirement",
    },
    "must_have_3": {
        "type": "noul",
        "instructions": "The posting treats Terraform as a hard requirement",
    },
    "title_relevant": {
        "type": "noul",
        "instructions": "This role is mainly systems, infrastructure, DevOps, SRE "
        "or platform engineering work",
    },
}


def test_build_questions_unchanged():
    remote = job(remote_type="remote", title="Wizard")
    s = settings()
    assert decide.build_questions(remote, score.code_score(remote, s)) == EXPECTED_QUESTIONS


def test_build_questions_uses_query():
    remote = job(remote_type="remote", title="Wizard")
    s = settings()
    query = Query(
        fit_instructions="Fit? {held} {x}", fit_criteria=["no", "yes"],
        title_instructions="Is it ops?",
    )
    q = decide.build_questions(remote, score.code_score(remote, s), query)
    assert q["fit"]["instructions"] == "Fit? Ansible, Linux {x}"
    assert q["fit"]["criteria"] == ["no", "yes"]
    assert q["title_relevant"]["instructions"] == "Is it ops?"
    assert q["clearance_required"] == EXPECTED_QUESTIONS["clearance_required"]


def test_build_state_uses_query_limit():
    long = job(description="y" * 7000)
    assert len(decide.build_state(long, Query(state_max_chars=500))) == 500


def test_run_sends_settings_query(monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm.test")
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return ok_handler(request)

    s = Settings(query=Query(clearance_instructions="CLR?"))
    j = job()
    assert decide.run(j, score.code_score(j, s), s, client(handler)) is not None
    assert seen["body"]["questions"]["clearance_required"]["instructions"] == "CLR?"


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


def test_score_all_unscored_loops_over_batches(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    for i in range(3):
        add_unscored(conn, str(i))
    monkeypatch.setattr(decide, "run", good)
    monkeypatch.setattr(runner, "MAX_SCORED_PER_RUN", 2)
    deadline = time.monotonic() + 60
    assert runner.score_all_unscored(conn, Settings(), deadline, []) == (3, 0)


def test_score_all_unscored_stops_when_every_call_fails(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    for i in range(3):
        add_unscored(conn, str(i))
    monkeypatch.setattr(decide, "run", lambda *a, **kw: None)
    monkeypatch.setattr(runner, "MAX_SCORED_PER_RUN", 2)
    deadline = time.monotonic() + 60
    assert runner.score_all_unscored(conn, Settings(), deadline, []) == (0, 3)


def test_rescore_skips_applied_and_unscored_review_and_keeps_on_fail(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "applied", grp="match", score_json="{}", status="applied")
    add_unscored(conn, "review", grp="review", review_reason="location wording")
    add_unscored(conn, "match", grp="match", score_json="{}", review_reason="keep me")
    monkeypatch.setattr(decide, "run", lambda *a, **kw: None)
    deadline = time.monotonic() + 60
    assert runner.rescore(conn, Settings(), deadline, []) == (0, 1, 0)
    row = conn.execute("SELECT * FROM jobs WHERE dedup_key='match'").fetchone()
    assert row["grp"] == "match" and row["score_json"] == "{}"
    assert row["review_reason"] == "keep me"
    assert conn.execute("SELECT grp FROM jobs WHERE dedup_key='review'").fetchone()[0] == "review"


def test_rescore_of_existing_match_is_not_a_new_match(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "m", grp="match", score_json="{}")
    add_unscored(conn, "r", grp="reach", score_json="{}")
    monkeypatch.setattr(decide, "run", good)
    matched = []
    deadline = time.monotonic() + 60
    assert runner.rescore(conn, Settings(), deadline, matched) == (2, 0, 0)
    ids = {r["dedup_key"]: r["id"] for r in conn.execute("SELECT id, dedup_key FROM jobs")}
    assert matched == [ids["r"]]


def test_rescore_with_past_deadline_leaves_everything(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")
    add_unscored(conn, "b", grp="match", score_json="{}")
    monkeypatch.setattr(decide, "run", lambda *a, **kw: pytest.fail("decide.run called"))
    assert runner.rescore(conn, Settings(), time.monotonic() - 1, []) == (0, 0, 2)


def test_main_score_all_writes_rescore_summary(tmp_path, monkeypatch):
    conn = db.connect()
    add_unscored(conn, "a", grp="reach", score_json="{}")
    conn.close()
    monkeypatch.setattr(decide, "run", good)
    assert runner.main(["--score", "all"]) == 0
    conn = db.connect()
    row = conn.execute("SELECT status, summary_json FROM runs").fetchone()
    summary = json.loads(row["summary_json"])
    assert row["status"] == "ok" and summary["mode"] == "rescore"
    assert summary["scored"] == 1 and summary["failed"] == 0 and summary["left"] == 0
    assert len(summary["new_matches"]) == 1
