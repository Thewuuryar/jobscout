import sqlite3

from fastapi.testclient import TestClient

from jobscout._shared import db
from jobscout.app.web.app import app


def test_schema_and_wal(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    names = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"jobs", "runs", "kv", "applied", "tailorings"} <= names
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


OLD_JOBS = """
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY,
    dedup_key TEXT UNIQUE,
    source TEXT,
    source_id TEXT,
    url TEXT,
    apply_url TEXT,
    title TEXT,
    company TEXT,
    location_text TEXT,
    state TEXT,
    city TEXT,
    remote_type TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_interval TEXT,
    salary_source TEXT,
    description TEXT,
    posted_at TEXT,
    first_seen TEXT,
    status TEXT DEFAULT 'new',
    grp TEXT,
    score_json TEXT,
    decision_json TEXT,
    review_reason TEXT,
    llm_note TEXT
)
"""


NEW_COLUMNS = {
    "trace_json",
    "verdict",
    "verdict_reason",
    "verdict_at",
    "top_applicant",
    "last_seen",
    "closed_at",
    "closed_reason",
    "checked_at",
    "close_strikes",
    "keep_open",
}


def _job_columns(conn):
    return {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}


def test_migrate_adds_and_backfills_collector(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute(OLD_JOBS)
    for key, source in (("a", "indeed"), ("b", "usajobs"), ("c", "linkedin_main")):
        old.execute("INSERT INTO jobs(dedup_key, source) VALUES(?, ?)", (key, source))
    old.commit()
    old.close()

    def collectors():
        conn = db.connect(path)
        assert NEW_COLUMNS <= _job_columns(conn)
        return [r[0] for r in conn.execute("SELECT collector FROM jobs ORDER BY id")]

    expected = ["jobspy", "usajobs", "linkedin_main"]
    assert collectors() == expected
    assert collectors() == expected


def test_migrate_db_with_collector(tmp_path):
    path = str(tmp_path / "collector.db")
    old = sqlite3.connect(path)
    old.execute(OLD_JOBS)
    old.execute("ALTER TABLE jobs ADD COLUMN collector TEXT")
    old.commit()
    old.close()

    conn = db.connect(path)
    assert NEW_COLUMNS <= _job_columns(conn)


def test_migrate_sets_last_seen_to_migration_time(tmp_path):
    path = str(tmp_path / "old_seen.db")
    old = sqlite3.connect(path)
    old.execute(OLD_JOBS)
    for key in ("a", "b"):
        old.execute(
            "INSERT INTO jobs(dedup_key, first_seen) VALUES(?, ?)",
            (key, "2020-01-01T00:00:00+00:00"),
        )
    old.commit()
    old.close()

    conn = db.connect(path)
    rows = conn.execute("SELECT first_seen, last_seen FROM jobs").fetchall()
    assert len({r["last_seen"] for r in rows}) == 1
    assert all(r["last_seen"] and r["last_seen"] != r["first_seen"] for r in rows)


def test_new_db_has_new_columns(tmp_path):
    conn = db.connect(str(tmp_path / "new.db"))
    assert NEW_COLUMNS <= _job_columns(conn)


def test_auth(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "x")
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Basic"
    assert client.get("/", auth=("anyone", "wrong")).status_code == 401
    assert client.get("/", auth=("anyone", "x")).status_code == 200
    assert client.get("/healthz").status_code == 200
