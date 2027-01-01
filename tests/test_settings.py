import yaml
from fastapi.testclient import TestClient

from jobscout._shared import db, settings
from jobscout.app.web.app import app


def conn_for(tmp_path):
    return db.connect(str(tmp_path / "t.db"))


def kv(conn, key):
    row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def test_defaults_validate(tmp_path):
    conn = conn_for(tmp_path)
    s = settings.load_settings(conn)
    assert s.pay_floor_annual == 140000
    assert s.skills["Linux"].kind == "skill"
    assert s == settings.Settings()
    p = settings.load_profile(conn)
    assert len(p.roles) == 1 and len(p.roles[0].bullets) == 2
    assert kv(conn, "settings_yaml") and kv(conn, "profile_yaml")


def test_old_settings_without_query_still_load(tmp_path):
    conn = conn_for(tmp_path)
    data = yaml.safe_load((settings.DEFAULTS / "settings.yaml").read_text())
    del data["query"]
    assert settings.save_settings(conn, yaml.safe_dump(data)) == []
    assert settings.load_settings(conn).query == settings.Query()


def test_invalid_yaml_not_saved(tmp_path):
    conn = conn_for(tmp_path)
    settings.load_settings(conn)
    before = kv(conn, "settings_yaml")
    errors = settings.save_settings(conn, "a: [unclosed")
    assert errors
    assert kv(conn, "settings_yaml") == before


def test_unknown_key_named(tmp_path):
    conn = conn_for(tmp_path)
    settings.load_settings(conn)
    before = kv(conn, "settings_yaml")
    errors = settings.save_settings(conn, "bogus_key: 1\n")
    assert any("bogus_key" in e for e in errors)
    errors = settings.save_settings(conn, "skills:\n  Linux:\n    kind: weird\n")
    assert any(e.startswith("skills.Linux.kind:") for e in errors)
    assert kv(conn, "settings_yaml") == before


def test_bad_cron_and_timezone_not_saved(tmp_path):
    conn = conn_for(tmp_path)
    settings.load_settings(conn)
    before = kv(conn, "settings_yaml")
    errors = settings.save_settings(conn, "schedule:\n  cron: not a cron\n")
    assert any(e.startswith("schedule.cron:") for e in errors)
    errors = settings.save_settings(conn, "schedule:\n  timezone: Mars/Base\n")
    assert any(e.startswith("schedule.timezone:") for e in errors)
    assert kv(conn, "settings_yaml") == before


def test_for_source_override():
    s = settings.Settings(
        sources={"overrides": {"edjoin": {"titles": {"Systems Administrator": []}}}}
    )
    shared_titles = settings.Settings().titles
    e = s.for_source("edjoin")
    assert e.titles == {"Systems Administrator": []}
    assert e.places == s.places
    assert s.for_source("neogov") is s
    assert s.titles == shared_titles


def test_new_source_settings():
    s = settings.Settings(
        sources={"overrides": {"remoteok": {"titles": {"X": []}}}}
    )
    assert s.for_source("remoteok").titles == {"X": []}
    assert settings.Settings().sources.ats_boards.greenhouse == {}


def test_unknown_override_named(tmp_path):
    conn = conn_for(tmp_path)
    settings.load_settings(conn)
    before = kv(conn, "settings_yaml")
    errors = settings.save_settings(conn, "sources:\n  overrides:\n    monster: {}\n")
    assert any("unknown source 'monster'" in e for e in errors)
    assert kv(conn, "settings_yaml") == before


def test_round_trip(tmp_path):
    conn = conn_for(tmp_path)
    data = yaml.safe_load((settings.DEFAULTS / "settings.yaml").read_text())
    data["pay_floor_annual"] = 150000
    text = yaml.safe_dump(data)
    assert settings.save_settings(conn, text) == []
    assert kv(conn, "settings_yaml") == text
    assert settings.load_settings(conn).pay_floor_annual == 150000
    ptext = (settings.DEFAULTS / "profile.yaml").read_text().replace("Your Name", "Ada")
    assert settings.save_profile(conn, ptext) == []
    assert settings.load_profile(conn).name == "Ada"


def test_settings_route(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_DB", str(tmp_path / "r.db"))
    monkeypatch.setenv("APP_PASSWORD", "pw")
    monkeypatch.setenv("TELEGRAM_TOKEN", "secret-token-value")
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    client = TestClient(app)
    assert client.get("/settings").status_code == 401
    r = client.get("/settings", auth=("u", "pw"))
    assert r.status_code == 200
    assert "TELEGRAM_TOKEN</code>: set" in r.text
    assert "USAJOBS_API_KEY</code>: missing" in r.text
    assert "secret-token-value" not in r.text
    assert "pw</" not in r.text
    r = client.post("/settings", data={"text": "bogus: 1"}, auth=("u", "pw"))
    assert "bogus" in r.text
    r = client.get("/profile/export", auth=("u", "pw"))
    assert "attachment" in r.headers["content-disposition"]
