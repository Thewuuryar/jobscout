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


def test_auth(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "x")
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Basic"
    assert client.get("/", auth=("anyone", "wrong")).status_code == 401
    assert client.get("/", auth=("anyone", "x")).status_code == 200
    assert client.get("/healthz").status_code == 200
