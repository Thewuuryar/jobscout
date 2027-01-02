import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from jobscout._shared import db
from jobscout._shared.settings import Settings
from jobscout.s01_collect import closed

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
OLD = (NOW - timedelta(days=40)).isoformat(timespec="seconds")
FRESH = (NOW - timedelta(days=1)).isoformat(timespec="seconds")
NOSLEEP = lambda s: None  # noqa: E731

SETTINGS = Settings.model_validate({"sources": {"ats_boards": {
    "greenhouse": {"gh": "Acme Co"}, "lever": {"lv": "Acme Co"}, "ashby": {"ab": "Acme Co"},
    "smartrecruiters": {"sr": "Acme Co"},
}}})


def add_job(conn, **kw):
    row = {
        "dedup_key": "k", "source": "greenhouse", "collector": "ats_boards", "source_id": "1",
        "url": "https://x.test/1", "apply_url": "https://x.test/apply", "company": "Acme Co",
        "first_seen": FRESH, "last_seen": FRESH, "status": "new",
    }
    row.update(kw)
    cur = conn.execute(
        f"INSERT INTO jobs ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
        list(row.values()),
    )
    conn.commit()
    return cur.lastrowid


def job_row(conn, job_id):
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def fake_get(monkeypatch, status=200, text="", calls=None):
    """Every URL answers `status` with `text`; status >= 400 raises like _http.get."""
    def fake(url, params=None, headers=None, timeout=60):
        if calls is not None:
            calls.append(url)
        req = httpx.Request("GET", url)
        resp = httpx.Response(status, text=text, request=req)
        resp.raise_for_status()
        return resp
    monkeypatch.setattr("jobscout.s01_collect.sources._http.get", fake)


@pytest.fixture
def conn():
    return db.connect()


def test_age_close_and_source_down(conn):
    stale = add_job(conn, dedup_key="a", source="jobspy", collector="jobspy", last_seen=OLD)
    add_job(conn, dedup_key="b", source="jobspy", collector="jobspy", last_seen=FRESH)
    out = closed.sweep(conn, Settings(), now=NOW, sleep=NOSLEEP)
    assert out["closed"] == 1 and out["details"] == [[stale, "not listed for 30 days"]]
    row = job_row(conn, stale)
    assert row["closed_at"] and row["closed_reason"] == "not listed for 30 days"

    # a collector that listed nothing inside the window is down: nothing of it closes
    down = add_job(conn, dedup_key="c", source="linkedin_main", collector="linkedin_main", last_seen=OLD)
    assert closed.sweep(conn, Settings(), now=NOW, sleep=NOSLEEP)["closed"] == 0
    assert job_row(conn, down)["closed_at"] is None


@pytest.mark.parametrize("kind", ["status", "verdict", "keep_open", "tailoring", "applied"])
def test_protected_jobs_stay_open(conn, kind):
    kw = {"source": "jobspy", "collector": "jobspy", "last_seen": OLD}
    kw.update({"status": {"status": "applied"}, "verdict": {"verdict": "match"},
               "keep_open": {"keep_open": 1}}.get(kind, {}))
    job_id = add_job(conn, **kw)
    add_job(conn, dedup_key="fresh", source="jobspy", collector="jobspy", last_seen=FRESH)
    if kind == "tailoring":
        conn.execute("INSERT INTO tailorings (job_id) VALUES (?)", (job_id,))
    if kind == "applied":
        conn.execute("INSERT INTO applied (url) VALUES (?)", ("https://x.test/apply",))
    conn.commit()
    assert closed.sweep(conn, Settings(), now=NOW, sleep=NOSLEEP)["closed"] == 0
    assert job_row(conn, job_id)["closed_at"] is None


def test_two_strikes_and_open_resets(conn, monkeypatch):
    job_id = add_job(conn)
    fake_get(monkeypatch, 404)
    out = closed.sweep(conn, SETTINGS, now=NOW, sleep=NOSLEEP)
    assert out["checked"] == 1 and out["closed"] == 0
    row = job_row(conn, job_id)
    assert row["close_strikes"] == 1 and row["closed_at"] is None and row["checked_at"]

    # inside RECHECK_HOURS the job is not checked again
    assert closed.sweep(conn, SETTINGS, now=NOW + timedelta(hours=5), sleep=NOSLEEP)["checked"] == 0

    fake_get(monkeypatch, 200)
    closed.sweep(conn, SETTINGS, now=NOW + timedelta(hours=21), sleep=NOSLEEP)
    assert job_row(conn, job_id)["close_strikes"] == 0

    fake_get(monkeypatch, 404)
    closed.sweep(conn, SETTINGS, now=NOW + timedelta(hours=42), sleep=NOSLEEP)
    assert job_row(conn, job_id)["closed_at"] is None
    out = closed.sweep(conn, SETTINGS, now=NOW + timedelta(hours=63), sleep=NOSLEEP)
    row = job_row(conn, job_id)
    assert out["closed"] == 1 and row["closed_at"] and row["closed_reason"] == "link: greenhouse 404"


def test_403_is_unknown(conn, monkeypatch):
    job_id = add_job(conn, close_strikes=1)
    fake_get(monkeypatch, 403)
    out = closed.sweep(conn, SETTINGS, now=NOW, sleep=NOSLEEP)
    assert out["unknown"] == 1 and out["closed"] == 0
    row = job_row(conn, job_id)
    assert row["close_strikes"] == 1 and row["closed_at"] is None


def ashby_board(ids):
    return json.dumps({"jobs": [{"id": i, "isListed": True} for i in ids]})


# source, extra job columns, closed answer (status, text), open answer (status, text)
SIGNALS = [
    ("greenhouse", {}, (404, ""), (200, "{}")),
    ("lever", {}, (410, ""), (200, "{}")),
    ("smartrecruiters", {}, (200, '{"active": false}'), (200, '{"active": true}')),
    ("ashby", {}, (200, ashby_board(["other"])), (200, ashby_board(["1"]))),
    ("edjoin", {}, (404, ""), (200, "<html>job</html>")),
    ("neogov", {}, (200, f"<p>{closed.NEOGOV_MARKER}</p>"), (200, "<html>job</html>")),
    ("remoteok", {}, (200, f"<p>{closed.REMOTEOK_MARKER}</p>"), (200, "<html>job</html>")),
]


@pytest.mark.parametrize("source,extra,closed_answer,open_answer", SIGNALS)
def test_source_signals(conn, monkeypatch, source, extra, closed_answer, open_answer):
    job_id = add_job(conn, source=source, **extra)
    for (status, text), want in ((closed_answer, "closed"), (open_answer, "open")):
        fake_get(monkeypatch, status, text)
        assert closed.check(job_row(conn, job_id), SETTINGS, {})[0] == want


def test_ashby_board_fetched_once_and_failure_is_unknown(conn, monkeypatch):
    a = add_job(conn, dedup_key="a", source="ashby", source_id="1")
    b = add_job(conn, dedup_key="b", source="ashby", source_id="2")
    calls = []
    fake_get(monkeypatch, 200, ashby_board(["1"]), calls)
    boards = {}
    assert closed.check(job_row(conn, a), SETTINGS, boards)[0] == "open"
    assert closed.check(job_row(conn, b), SETTINGS, boards)[0] == "closed"
    assert len(calls) == 1

    fake_get(monkeypatch, 500)
    boards = {}
    assert closed.check(job_row(conn, b), SETTINGS, boards)[0] == "unknown"
    assert boards == {"ab": None}


def test_missing_slug_is_unknown(conn, monkeypatch):
    job_id = add_job(conn, company="Nobody Inc")
    calls = []
    fake_get(monkeypatch, 404, calls=calls)
    assert closed.check(job_row(conn, job_id), SETTINGS, {})[0] == "unknown"
    assert calls == []


def test_dry_run_writes_nothing(conn, monkeypatch):
    stale = add_job(conn, dedup_key="a", source="jobspy", collector="jobspy", last_seen=OLD)
    add_job(conn, dedup_key="b", source="jobspy", collector="jobspy", last_seen=FRESH)
    link = add_job(conn, dedup_key="c")
    fake_get(monkeypatch, 404)
    before = [tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")]
    out = closed.sweep(conn, SETTINGS, now=NOW, sleep=NOSLEEP, dry_run=True)
    assert out["closed"] == 2 and out["checked"] == 1
    assert sorted(d[0] for d in out["details"]) == sorted([stale, link])
    assert [tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")] == before


def test_disabled(conn, monkeypatch):
    add_job(conn, source="jobspy", collector="jobspy", last_seen=OLD)
    settings = Settings.model_validate({"closing": {"enabled": False}})
    out = closed.sweep(conn, settings, now=NOW, sleep=NOSLEEP)
    assert out["skipped"] == "closing.enabled is false"
    assert out["checked"] == out["closed"] == out["unknown"] == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL").fetchone()[0] == 0
