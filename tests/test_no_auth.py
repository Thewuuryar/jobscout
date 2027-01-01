import pytest
from fastapi.testclient import TestClient

from jobscout.app.web.app import app

from test_runner import AUTH, setup_env

client = TestClient(app)


def test_flag_turns_login_off(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("JOBSCOUT_NO_AUTH", "1")
    r = client.get("/")
    assert r.status_code == 200
    assert "Login is off" in r.text
    assert client.get("/settings").status_code == 200


def test_flag_works_with_empty_password(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_PASSWORD", "")
    monkeypatch.setenv("JOBSCOUT_NO_AUTH", "1")
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("value", ["0", "true", "yes", "", " 1"])
def test_other_values_keep_login(monkeypatch, tmp_path, value):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("JOBSCOUT_NO_AUTH", value)
    assert client.get("/").status_code == 401


def test_no_banner_without_flag(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.delenv("JOBSCOUT_NO_AUTH", raising=False)
    r = client.get("/", auth=AUTH)
    assert r.status_code == 200
    assert "Login is off" not in r.text


def test_startup_warning(monkeypatch, tmp_path, caplog):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("JOBSCOUT_NO_AUTH", "1")
    with caplog.at_level("WARNING"):
        with TestClient(app):
            pass
    assert "JOBSCOUT_NO_AUTH=1: web login is off" in caplog.text
