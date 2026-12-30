from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from jobscout.settings import Settings
from jobscout.sources import linkedin
from jobscout.web.app import app

from test_runner import AUTH, setup_env

FIX = Path(__file__).parent / "fixtures" / "linkedin"
FEED = "https://www.linkedin.com/feed/"
NOW = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc)  # 10:00 Pacific


def html(name):
    return (FIX / name).read_text()


def test_detect_block_fixtures():
    assert linkedin.detect_block(html("login.html"), "https://www.linkedin.com/login") == "login"
    assert linkedin.detect_block(html("login.html"), FEED) == "login"
    assert linkedin.detect_block("<p>hi</p>", "https://www.linkedin.com/authwall?x=1") == "login"
    assert linkedin.detect_block(
        html("pin_checkpoint.html"), "https://www.linkedin.com/checkpoint/challenge/abc"
    ) == "checkpoint"
    assert linkedin.detect_block("<p>hi</p>", "https://www.linkedin.com/checkpoint/lg/x") == "checkpoint"
    assert linkedin.detect_block(
        html("captcha.html"), "https://www.linkedin.com/checkpoint/challenge/abc"
    ) == "captcha"
    assert linkedin.detect_block(
        html("recommended.html"), "https://www.linkedin.com/jobs/collections/recommended/"
    ) == "ok"


def test_can_act_pause_and_cap(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    cfg = Settings()
    assert linkedin.get_state(conn, "main")["state"] == "needs_login"
    assert linkedin.can_act(conn, "main", cfg, now=NOW)

    linkedin.pause(conn, "main", "captcha shown", now=NOW)
    st = linkedin.get_state(conn, "main")
    assert st["state"] == "paused" and st["last_error"] == "captcha shown"
    assert datetime.fromisoformat(st["paused_until"]) == NOW + timedelta(hours=24)
    assert not linkedin.can_act(conn, "main", cfg, now=NOW + timedelta(hours=23))
    assert linkedin.can_act(conn, "main", cfg, now=NOW + timedelta(hours=24, seconds=1))
    # the mock account is independent
    assert linkedin.can_act(conn, "mock", cfg, now=NOW)

    linkedin.resume(conn, "main")
    for _ in range(cfg.linkedin.main_pages_per_day):
        assert linkedin.can_act(conn, "main", cfg, now=NOW)
        linkedin.record_action(conn, "main", now=NOW)
    assert not linkedin.can_act(conn, "main", cfg, now=NOW)
    assert linkedin.can_act(conn, "main", cfg, now=NOW + timedelta(days=1))
    # Pacific date: 23:30 Pacific and 00:30 next Pacific day are different days
    late = datetime(2026, 12, 31, 7, 30, tzinfo=timezone.utc)  # 23:30 Dec 30 Pacific
    assert not linkedin.can_act(conn, "main", cfg, now=late)
    assert linkedin.can_act(conn, "main", cfg, now=late + timedelta(hours=1))

    cap = cfg.linkedin.mock_lookups_per_day
    linkedin.record_action(conn, "mock", cap, now=NOW)
    assert not linkedin.can_act(conn, "mock", cfg, now=NOW)


class FakePage:
    """Plays a list of (url, html) screens; goto/click advance to the next one."""

    def __init__(self, screens):
        self.screens = list(screens)
        self.i = 0
        self.filled = {}
        self.url, self._html = "", ""
        self._show()

    def _show(self):
        self.url, self._html = self.screens[self.i]

    def goto(self, url):
        self._show()

    def content(self):
        return self._html

    def fill(self, selector, value):
        self.filled[selector] = value

    def click(self, selector):
        self.i = min(self.i + 1, len(self.screens) - 1)
        self._show()

    def wait_for_load_state(self, state):
        pass


def test_ensure_login_password(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([(FEED, html("login.html")), (FEED, html("recommended.html"))])
    assert linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    assert page.filled == {"#username": "me@example.com", "#password": "pw"}
    assert linkedin.get_state(conn, "main")["state"] == "ok"


def test_ensure_login_pin(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    page = FakePage([
        (FEED + "x", html("pin_checkpoint.html")),
        (FEED, html("recommended.html")),
    ])
    page.url = "https://www.linkedin.com/checkpoint/challenge/abc"
    page.screens[0] = (page.url, html("pin_checkpoint.html"))
    waits = []

    def sleep(s):  # the user submits the PIN on the second poll
        waits.append(s)
        if len(waits) == 2:
            st = linkedin.get_state(conn, "main")
            assert st["state"] == "needs_pin"
            st["pin"] = "123456"
            linkedin.save_state(conn, "main", st)

    assert linkedin.ensure_login(page, "main", conn, sleep=sleep)
    assert page.filled == {"input[name=pin]": "123456"}
    st = linkedin.get_state(conn, "main")
    assert st["state"] == "ok" and st["pin"] is None


def test_ensure_login_pin_timeout_and_captcha(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    url = "https://www.linkedin.com/checkpoint/challenge/abc"
    page = FakePage([(url, html("pin_checkpoint.html"))])
    waits = []
    assert not linkedin.ensure_login(page, "main", conn, sleep=waits.append)
    assert len(waits) == 120 and linkedin.get_state(conn, "main")["state"] == "needs_login"

    page = FakePage([(url, html("captcha.html"))])
    assert not linkedin.ensure_login(page, "mock", conn, sleep=lambda s: None)
    assert linkedin.get_state(conn, "mock")["state"] == "paused"


def test_linkedin_page_pin_resume_and_404(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    assert client.get("/linkedin").status_code == 401
    r = client.get("/linkedin", auth=AUTH)
    assert r.status_code == 200 and "main" in r.text and "mock" in r.text
    assert "Send PIN" not in r.text

    st = linkedin.get_state(conn, "main")
    st["state"] = "needs_pin"
    linkedin.save_state(conn, "main", st)
    assert "Send PIN" in client.get("/linkedin", auth=AUTH).text

    r = client.post(
        "/linkedin/main/pin", data={"pin": " 654321 "}, auth=AUTH, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/linkedin"
    assert linkedin.get_state(conn, "main")["pin"] == "654321"

    linkedin.pause(conn, "mock", "second 429")
    r = client.post("/linkedin/mock/resume", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    st = linkedin.get_state(conn, "mock")
    assert st["state"] == "ok" and st["paused_until"] is None and st["last_error"] is None

    assert client.post("/linkedin/other/pin", data={"pin": "1"}, auth=AUTH).status_code == 404
    assert client.post("/linkedin/other/resume", auth=AUTH).status_code == 404


def test_banner_on_other_pages(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    client = TestClient(app)
    assert 'class="banner"' not in client.get("/", auth=AUTH).text
    linkedin.pause(conn, "main", "captcha shown")
    r = client.get("/", auth=AUTH)
    assert 'class="banner"' in r.text and "main account paused" in r.text
    linkedin.resume(conn, "main")
    assert 'class="banner"' not in client.get("/", auth=AUTH).text
    st = linkedin.get_state(conn, "mock")
    st["state"] = "needs_pin"
    linkedin.save_state(conn, "mock", st)
    assert "mock account needs a PIN" in client.get("/settings", auth=AUTH).text


def test_banner_survives_db_error(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(linkedin.db, "connect", lambda: (_ for _ in ()).throw(OSError("x")))
    assert linkedin.banner() == []
