import contextlib

import pytest

from jobscout._shared import db
from jobscout._shared.settings import Settings
from jobscout.app import cli
from jobscout.s01_collect.sources import jobspy_src, linkedin

from test_linkedin import FEED, JOBS, LOADING, PREF, html
from test_runner import setup_env

CHALLENGE = "https://www.linkedin.com/checkpoint/challenge/abc"


class SmokePage:
    """The feed shows `feed`, /jobs/ the landing page, the preferences list the results page."""

    def __init__(self, feed):
        self.feed = feed
        self.visited = []
        self.url, self._html = "", ""

    def goto(self, url):
        self.visited.append(url)
        if url == FEED:
            self.url, self._html = self.feed
        elif url == JOBS:
            self.url, self._html = url, html("jobs_landing.html")
        elif url == PREF:
            self.url, self._html = url, html("search_results.html")
        else:
            self.url, self._html = url, html("recommended.html")

    def content(self):
        return self._html


def fake_browser(feeds, pages):
    """feeds: account -> (url, html) shown at the feed. pages collects every page opened."""

    @contextlib.contextmanager
    def browser(account):
        class Ctx:
            def new_page(self):
                page = SmokePage(feeds[account])
                pages[account] = page
                return page

        yield Ctx()

    return browser


OK_FEED = (FEED, html("recommended.html"))


def env(monkeypatch, tmp_path, main=True, mock=True):
    conn = setup_env(monkeypatch, tmp_path)
    for account, on in (("MAIN", main), ("MOCK", mock)):
        for k in ("EMAIL", "PASSWORD"):
            if on:
                monkeypatch.setenv(f"LINKEDIN_{account}_{k}", "x")
            else:
                monkeypatch.delenv(f"LINKEDIN_{account}_{k}", raising=False)
    conn.close()


def run(monkeypatch, feeds, pages):
    monkeypatch.setattr(linkedin, "_browser", fake_browser(feeds, pages))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    return cli.main(["smoke", "--linkedin"])


def counts():
    conn = db.connect()
    try:
        return (
            conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
            sorted(r["key"] for r in conn.execute("SELECT key FROM kv")),
        )
    finally:
        conn.close()


def test_smoke_linkedin_both_ok(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    pages = {}
    assert run(monkeypatch, {"main": OK_FEED, "mock": OK_FEED}, pages) == 0
    out = capsys.readouterr().out
    assert "preferences cards: 3" in out
    assert "main: ok" in out and "mock: ok" in out
    assert pages["main"].visited == [FEED, JOBS, PREF]  # no job pages
    assert pages["mock"].visited == [FEED]
    jobs, keys = counts()
    assert jobs == 0 and keys == ["li_main", "li_mock"]


def test_smoke_linkedin_not_configured(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path, mock=False)
    pages = {}
    assert run(monkeypatch, {"main": OK_FEED}, pages) == 0
    out = capsys.readouterr().out
    assert "main: ok" in out and "mock: not configured" in out
    assert "mock" not in pages
    assert counts()[1] == ["li_main"]


def test_smoke_linkedin_nothing_configured_fails(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path, main=False, mock=False)
    assert run(monkeypatch, {}, {}) == 1
    out = capsys.readouterr().out
    assert "main: not configured" in out and "mock: not configured" in out


def test_smoke_linkedin_captcha_pauses(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    pages = {}
    feeds = {"main": OK_FEED, "mock": (CHALLENGE, html("captcha.html"))}
    assert run(monkeypatch, feeds, pages) == 1
    out = capsys.readouterr().out
    assert "mock: paused (captcha shown)" in out and "main: ok" in out
    conn = db.connect()
    assert linkedin.get_state(conn, "mock")["state"] == "paused"
    conn.close()
    assert counts()[0] == 0


def test_smoke_linkedin_captcha_on_preferences_page(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)

    class Page(SmokePage):
        def goto(self, url):
            super().goto(url)
            if url == PREF:
                self.url, self._html = CHALLENGE, html("captcha.html")

    @contextlib.contextmanager
    def browser(account):
        class Ctx:
            def new_page(self):
                return Page(OK_FEED)

        yield Ctx()

    monkeypatch.setattr(linkedin, "_browser", browser)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert cli.main(["smoke", "--linkedin"]) == 1
    out = capsys.readouterr().out
    assert "preferences cards: 0" in out and "main: paused (captcha shown)" in out


def test_smoke_linkedin_no_cards_saves_page(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)

    class Page(SmokePage):
        def goto(self, url):
            super().goto(url)
            if url == PREF:
                self.url, self._html = PREF, LOADING

    @contextlib.contextmanager
    def browser(account):
        class Ctx:
            def new_page(self):
                return Page(OK_FEED)

        yield Ctx()

    monkeypatch.setattr(linkedin, "_browser", browser)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert cli.main(["smoke", "--linkedin"]) == 1
    out = capsys.readouterr().out
    assert "preferences cards: 0" in out and "main: ok" in out
    assert (tmp_path / "li" / "main-no-cards.html").exists()


def test_smoke_linkedin_paused_account_skipped(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    conn = db.connect()
    linkedin.pause(conn, "mock", "second HTTP 429")
    conn.close()
    pages = {}
    assert run(monkeypatch, {"main": OK_FEED}, pages) == 1
    out = capsys.readouterr().out
    assert "mock: paused (second HTTP 429)" in out
    assert "mock" not in pages


def test_smoke_linkedin_pin_tells_user_before_waiting(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path, mock=False)
    pages = {}
    waits = []
    pin_page = (CHALLENGE, html("pin_checkpoint.html"))

    def sleep(s):
        if not waits:
            assert "open /linkedin" in capsys.readouterr().out
        waits.append(s)

    monkeypatch.setattr(linkedin, "_browser", fake_browser({"main": pin_page}, pages))
    monkeypatch.setattr(cli.time, "sleep", sleep)
    assert cli.main(["smoke", "--linkedin"]) == 1
    assert len(waits) == 120
    out = capsys.readouterr().out
    assert "main: needs_login (PIN not entered within 10 minutes)" in out


def capture(monkeypatch, pages, argv):
    monkeypatch.setattr(linkedin, "_browser", fake_browser({"main": OK_FEED}, pages))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    return cli.main(["linkedin-capture", *argv])


def test_capture_saves_page(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    pages = {}
    assert capture(monkeypatch, pages, ["jobs"]) == 0
    out = capsys.readouterr().out
    saved = tmp_path / "li" / "main-capture-jobs.html"
    assert saved.read_text().startswith("<!-- url: https://www.linkedin.com/jobs/")
    assert "page: ok" in out and "/jobs/view/: 1" in out
    assert pages["main"].visited == [FEED, "https://www.linkedin.com/jobs/"]
    conn = db.connect()
    assert linkedin.get_state(conn, "main")["count"] == 1
    conn.close()

    pages = {}
    assert capture(monkeypatch, pages, ["own-search"]) == 0
    assert pages["main"].visited[1] == linkedin.search_url(Settings())
    assert (tmp_path / "li" / "main-capture-own-search.html").exists()


@pytest.mark.parametrize("argv", [["https://example.com/"], ["jobs", "--name", "../x"]])
def test_capture_rejects_bad_input(monkeypatch, tmp_path, argv):
    env(monkeypatch, tmp_path)
    pages = {}
    assert capture(monkeypatch, pages, argv) == 2
    assert pages == {}


def test_capture_not_configured(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path, main=False)
    pages = {}
    assert capture(monkeypatch, pages, ["jobs"]) == 1
    assert "main: not configured" in capsys.readouterr().out
    assert pages == {}


def test_smoke_without_flag_does_not_touch_linkedin(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    monkeypatch.setattr(jobspy_src, "collect", lambda s: [])
    monkeypatch.setattr(
        linkedin, "_browser", lambda a: (_ for _ in ()).throw(AssertionError("opened"))
    )
    assert cli.main(["smoke"]) == 0
    assert "jobspy: 0 jobs, 0 errors" in capsys.readouterr().out
    assert counts() == (0, [])
