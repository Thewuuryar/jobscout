import contextlib
import threading
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobscout.app import runner
from jobscout._shared.settings import Settings
from jobscout.s01_collect.sources import linkedin
from jobscout.app.web.app import app

from test_runner import AUTH, setup_env

FIX = Path(__file__).parent / "fixtures" / "linkedin"
FEED = "https://www.linkedin.com/feed/"
NOW = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc)  # 10:00 Pacific


def html(name):
    return (FIX / name).read_text()


def test_detect_block_fixtures():
    assert linkedin.detect_block(html("login.html"), "https://www.linkedin.com/login") == "login"
    assert linkedin.detect_block(html("login.html"), FEED) == "login"
    assert linkedin.detect_block(
        html("login_2026.html"), "https://www.linkedin.com/uas/login?session_redirect=x"
    ) == "login"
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
    assert linkedin.detect_block(
        html("recommended_invisible_recaptcha.html"),
        "https://www.linkedin.com/jobs/collections/recommended/",
    ) == "ok"
    assert linkedin.detect_block(
        html("captcha_visible_and_invisible.html"), "https://www.linkedin.com/uas/login"
    ) == "captcha"
    assert linkedin.detect_block(
        '<iframe title="recaptcha challenge expires in two minutes" '
        'src="https://www.google.com/recaptcha/api2/bframe?k=x"></iframe>',
        FEED,
    ) == "captcha"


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

    def locator(self, selector):
        return FakeLocator(self, selector)

    def get_by_role(self, role, name=None, exact=None):
        return FakeLocator(self, f"role={role}[name={name}]")


class FakeLocator:
    def __init__(self, page, key, fill_error=None):
        self.page, self.key, self.fill_error = page, key, fill_error

    def filter(self, **kw):
        return self

    @property
    def first(self):
        return self

    def fill(self, value):
        if self.fill_error:
            raise self.fill_error
        self.page.filled[self.key] = value

    def click(self):
        self.page.click(self.key)


LOGIN_FIELDS = {linkedin.USERNAME_INPUT: "me@example.com", linkedin.PASSWORD_INPUT: "pw"}


def test_ensure_login_password(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([(FEED, html("login.html")), (FEED, html("recommended.html"))])
    assert linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    assert page.filled == LOGIN_FIELDS
    assert linkedin.get_state(conn, "main")["state"] == "ok"


def test_ensure_login_2026_page(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([
        ("https://www.linkedin.com/uas/login?session_redirect=x", html("login_2026.html")),
        (FEED, html("recommended.html")),
    ])
    assert linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    assert page.filled == LOGIN_FIELDS
    assert linkedin.get_state(conn, "main")["state"] == "ok"


def test_ensure_login_form_missing_saves_page(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("JOBSCOUT_LINKEDIN_DIR", str(tmp_path / "li"))
    (tmp_path / "li").mkdir()
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([("https://www.linkedin.com/uas/login", html("login_2026.html"))])
    page.locator = lambda selector: FakeLocator(page, selector, fill_error=TimeoutError("no form"))
    assert not linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    st = linkedin.get_state(conn, "main")
    assert st["state"] == "needs_login"
    assert st["last_error"].startswith("login form not found")
    assert (tmp_path / "li" / "main-login-failed.html").exists()


def test_ensure_login_redirect_during_fill(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([
        ("https://www.linkedin.com/uas/login", html("login_2026.html")),
        (FEED, html("recommended.html")),
    ])

    class RedirectLocator(FakeLocator):
        def fill(self, value):  # the browser lands on the feed while fill waits, then fill times out
            self.page.i = 1
            self.page._show()
            raise TimeoutError("redirected")

    page.locator = lambda selector: RedirectLocator(page, selector)
    assert linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    assert linkedin.get_state(conn, "main")["state"] == "ok"
    assert not (tmp_path / "li" / "main-login-failed.html").exists()


def test_ensure_login_captcha_saves_page(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "me@example.com")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "pw")
    page = FakePage([(FEED, html("captcha.html"))])
    assert not linkedin.ensure_login(page, "main", conn, sleep=lambda s: None)
    assert linkedin.get_state(conn, "main")["state"] == "paused"
    saved = (tmp_path / "li" / "main-blocked.html").read_text()
    assert saved.startswith("<!-- url: https://www.linkedin.com/feed/ -->")
    assert len(list((tmp_path / "li" / "saved").glob("main-blocked-*.html"))) == 1


def test_save_page_keeps_dated_copies(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)

    class Page:
        url = FEED

        def content(self):
            return "<p>x</p>"

    for i in range(12):
        linkedin._save_page(Page(), "main", "blocked", now=NOW + timedelta(minutes=i))
    assert (tmp_path / "li" / "main-blocked.html").exists()
    names = sorted(p.name for p in (tmp_path / "li" / "saved").glob("main-blocked-*.html"))
    assert len(names) == 10
    assert names[0] == "main-blocked-20261230T180200Z.html"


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


# --- main account: collections ---------------------------------------------------------------

JOBS = "https://www.linkedin.com/jobs/"
_LISTS = linkedin.find_list_links(html("jobs_landing.html"))
MATCH = _LISTS["profile_match"]
PREF = _LISTS["preferences"]
SEARCH = linkedin.search_url(Settings())
VIEW = "https://www.linkedin.com/jobs/view/"


class Resp:
    def __init__(self, status):
        self.status = status


class NetPage:
    """goto(url) plays the next scripted (status, final_url, html) for that url (the last one
    repeats); urls under /jobs/view/ always get the job page."""

    def __init__(self, routes):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.visited = []
        self.url, self._html = "", ""

    def goto(self, url):
        self.visited.append(url)
        if url.startswith(VIEW):
            status, self.url, self._html = 200, url, html("job_view_main.html")
        else:
            seq = self.routes[url]
            status, self.url, self._html = seq.pop(0) if len(seq) > 1 else seq[0]
        return Resp(status)

    def content(self):
        return self._html


def browser_for(page):
    @contextlib.contextmanager
    def browser(account):
        assert account == "main"

        class Ctx:
            def new_page(self):
                return page

        yield Ctx()

    return browser


def main_env(monkeypatch, tmp_path, enabled=True, creds=True):
    conn = setup_env(monkeypatch, tmp_path)
    for k in ("EMAIL", "PASSWORD"):
        monkeypatch.setenv(f"LINKEDIN_MAIN_{k}", "x") if creds else monkeypatch.delenv(
            f"LINKEDIN_MAIN_{k}", raising=False
        )
    cfg = Settings()
    cfg.linkedin.enabled = enabled
    return conn, cfg


def ok_routes(**extra):
    results = html("search_results.html")
    routes = {
        FEED: [(200, FEED, html("recommended.html"))],
        JOBS: [(200, JOBS, html("jobs_landing.html"))],
        MATCH: [(200, MATCH, results)],
        PREF: [(200, PREF, results.replace("38030000", "38040000"))],
        SEARCH: [(200, SEARCH, results.replace("38030000", "38050000"))],
    }
    routes.update(extra)
    return routes


def run_main(conn, cfg, page, info=None, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    return linkedin.collect_main(
        conn, cfg, info, sleep=sleeps.append, browser=browser_for(page), now=NOW
    )


def test_parse_cards_and_description():
    cards = linkedin.parse_cards(html("recommended.html"))
    assert cards == [
        {"id": "3801000001", "title": "Senior Systems Engineer", "company": "Acme Cloud",
         "location": "Los Angeles, CA (Hybrid)"},
        {"id": "3801000002", "title": "Site Reliability Engineer", "company": "Globex",
         "location": "United States (Remote)"},
        {"id": "3801000003", "title": "DevOps Engineer", "company": "Initech",
         "location": "Irvine, CA (On-site)"},
    ]
    assert linkedin.parse_cards("<li data-occludable-job-id=''><a class='job-card-list__title'>x</a></li>") == []
    assert linkedin.parse_description(html("job_view_main.html")) == (
        "About the job\nRun our Linux fleet and Ansible Tower.\n5+ years of Linux\n"
        "Hybrid: 3 days in the office"
    )
    assert linkedin.parse_description("<body><p>plain  page</p><script>x()</script></body>") == "plain page"


def test_search_text_defaults():
    assert linkedin.search_text(Settings()) == (
        "Systems Engineer or Systems Administrator or Linux Engineer or Infrastructure Engineer"
        " or Site Reliability Engineer or SRE or Reliability Engineer or DevOps Engineer"
        " or Platform Engineer or Automation Engineer"
        ", in Los Angeles, CA or Orange County, CA or Minneapolis, MN, or remote"
    )
    assert linkedin.search_url(Settings()).startswith(
        "https://www.linkedin.com/jobs/search-results/?keywords=Systems%20Engineer%20or%20"
    )


def test_search_url_no_titles():
    cfg = Settings()
    cfg.titles = {}
    assert linkedin.search_text(cfg) == ""
    assert linkedin.search_url(cfg) is None


def test_collect_main_skipped(monkeypatch, tmp_path):
    page = NetPage(ok_routes())
    conn, cfg = main_env(monkeypatch, tmp_path, enabled=False)
    assert run_main(conn, cfg, page) == []
    conn, cfg = main_env(monkeypatch, tmp_path, creds=False)
    assert run_main(conn, cfg, page) == []
    conn, cfg = main_env(monkeypatch, tmp_path)
    linkedin.record_action(conn, "main", cfg.linkedin.main_pages_per_day, now=NOW)
    assert run_main(conn, cfg, page) == []
    linkedin.resume(conn, "main")
    linkedin.pause(conn, "main", "captcha shown", now=NOW)
    assert run_main(conn, cfg, page) == []
    assert page.visited == []


def test_collect_main_reads_lists_and_search(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes())
    sleeps = []
    jobs = run_main(conn, cfg, page, sleeps=sleeps)
    assert len(jobs) == 9 and {j["source"] for j in jobs} == {"linkedin_main"}
    assert [u for u in page.visited if "search-results" in u] == [MATCH, PREF, SEARCH]
    assert linkedin.get_state(conn, "main")["count"] == 4  # only list and search pages count
    assert [j["_top_applicant"] for j in jobs[:3]] == [False, True, False]
    job = jobs[0]
    assert job["source_id"] == "3803000001" and job["url"] == VIEW + "3803000001/"
    assert job["apply_url"] is None and job["posted_at"] is None
    assert (job["title"], job["company"], job["location_text"]) == (
        "Senior Systems Engineer", "Acme Cloud", "Los Angeles, CA (Hybrid)"
    )
    assert (job["city"], job["state"], job["remote_type"]) == ("Los Angeles", "CA", "hybrid")
    assert "Ansible Tower" in job["description"]
    assert job["salary_min"] is None and job["salary_source"] is None
    assert any(5 <= s <= 8 for s in sleeps) and any(1.5 <= s <= 3 for s in sleeps)


def test_collect_main_stops_at_cap(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    cfg.linkedin.main_pages_per_day = 2
    page = NetPage(ok_routes())
    jobs = run_main(conn, cfg, page)
    assert len(jobs) == 3 and page.visited.count(PREF) == 0 and SEARCH not in page.visited
    assert [u for u in page.visited if not u.startswith(VIEW)] == [FEED, JOBS, MATCH]
    assert linkedin.get_state(conn, "main")["count"] == 2


def test_collect_main_skips_known_jobs(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    conn.execute(
        "INSERT INTO jobs (dedup_key, source, source_id, first_seen) "
        "VALUES ('k', 'linkedin_main', '3803000001', 'x')"
    )
    conn.commit()
    page = NetPage(ok_routes())
    assert len(run_main(conn, cfg, page)) == 8
    assert VIEW + "3803000001/" not in page.visited


def test_collect_main_captcha_pauses(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes(**{
        MATCH: [(200, "https://www.linkedin.com/checkpoint/challenge/x", html("captcha.html"))]
    }))
    assert run_main(conn, cfg, page) == []
    st = linkedin.get_state(conn, "main")
    assert st["state"] == "paused" and st["last_error"] == "captcha shown"
    assert PREF not in page.visited


def test_collect_main_captcha_on_job_page_keeps_earlier_jobs(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes())
    orig = page.goto

    def goto(url):
        if url == VIEW + "3803000002/":
            page.visited.append(url)
            page.url, page._html = "https://www.linkedin.com/checkpoint/challenge/x", html("captcha.html")
            return Resp(200)
        return orig(url)

    page.goto = goto
    jobs = run_main(conn, cfg, page)
    assert [j["source_id"] for j in jobs] == ["3803000001"]
    assert linkedin.get_state(conn, "main")["state"] == "paused"


LOADING = '<html class="app-loader--default"><body><div class="scaffold-layout"></div></body></html>'


def test_collect_main_waits_for_cards(monkeypatch, tmp_path):
    class WaitPage(NetPage):
        calls = []
        urls = []

        def wait_for_selector(self, selector, state=None, timeout=None):
            self.calls.append((selector, state, timeout))
            self.urls.append(self.url)
            if self.url == MATCH:
                self._html = html("search_results.html")

    conn, cfg = main_env(monkeypatch, tmp_path)
    page = WaitPage(ok_routes(**{MATCH: [(200, MATCH, LOADING)]}))
    assert len(run_main(conn, cfg, page)) == 9
    assert page.calls == [(linkedin.RESULTS_READY, "attached", 15000)] * 3
    assert page.urls == [MATCH, PREF, SEARCH]
    assert not any(u.startswith(VIEW) for u in page.urls)


def test_collect_main_wait_timeout_still_reads(monkeypatch, tmp_path):
    class TimeoutPage(NetPage):
        def wait_for_selector(self, selector, state=None, timeout=None):
            raise TimeoutError(selector)

    conn, cfg = main_env(monkeypatch, tmp_path)
    assert len(run_main(conn, cfg, TimeoutPage(ok_routes()))) == 9


def test_collect_main_login_block_needs_login(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes(**{MATCH: [(200, "https://www.linkedin.com/authwall", "<p>x</p>")]}))
    assert run_main(conn, cfg, page) == []
    assert linkedin.get_state(conn, "main")["state"] == "needs_login"


def test_collect_main_429_retry_then_pause(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    ok = (200, MATCH, html("search_results.html"))
    page = NetPage(ok_routes(**{MATCH: [(429, MATCH, ""), ok]}))
    sleeps = []
    jobs = run_main(conn, cfg, page, sleeps=sleeps)
    assert len(jobs) == 9 and page.visited.count(MATCH) == 2
    assert any(60 <= s <= 120 for s in sleeps)
    assert linkedin.get_state(conn, "main")["state"] == "ok"

    linkedin.resume(conn, "main")
    page = NetPage(ok_routes(**{MATCH: [(429, MATCH, "")]}))
    assert run_main(conn, cfg, page) == []
    assert page.visited.count(MATCH) == 2
    st = linkedin.get_state(conn, "main")
    assert st["state"] == "paused" and "429" in st["last_error"]


def test_collect_main_no_cards_saves_page_and_reports(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes(**{MATCH: [(200, MATCH, LOADING)]}))
    info = {}
    jobs = run_main(conn, cfg, page, info=info)
    assert linkedin.get_state(conn, "main")["state"] == "ok"
    assert len(jobs) == 6
    saved = tmp_path / "li" / "main-no-cards.html"
    assert saved.read_text().startswith("<!-- url: " + MATCH)
    assert info["problems"] == [f"no job cards on profile_match (page saved to {saved})"]


def test_collect_main_missing_link(monkeypatch, tmp_path):
    conn, cfg = main_env(monkeypatch, tmp_path)
    landing = html("jobs_landing.html").replace("QUALIFICATION_LANDING", "OTHER")
    assert list(linkedin.find_list_links(landing)) == ["preferences"]
    page = NetPage(ok_routes(**{JOBS: [(200, JOBS, landing)]}))
    info = {}
    run_main(conn, cfg, page, info=info)
    saved = tmp_path / "li" / "main-no-links.html"
    assert info["problems"] == [f"no profile_match link on /jobs/ (page saved to {saved})"]
    assert PREF in page.visited and SEARCH in page.visited and MATCH not in page.visited


def test_collect_main_max_new_jobs(monkeypatch, tmp_path):
    monkeypatch.setattr(linkedin, "MAX_NEW_JOBS", 4)
    conn, cfg = main_env(monkeypatch, tmp_path)
    page = NetPage(ok_routes())
    assert len(run_main(conn, cfg, page)) == 4
    assert SEARCH not in page.visited


def test_collect_linkedin_reports_problems(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)

    def fake(conn, settings, info=None, **kw):
        info["problems"] = ["no job cards on recommended (page saved to x)"]
        return []

    monkeypatch.setattr(linkedin, "collect_main", fake)
    errors, info = [], {}
    assert runner.collect_linkedin(conn, Settings(), errors, info) == []
    assert errors == ["linkedin_main: no job cards on recommended (page saved to x)"]
    assert "problems" not in info


def test_runner_main_includes_linkedin_jobs(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    conn.close()
    monkeypatch.setattr(runner, "collect", lambda settings, errors: [])

    def fake(conn, settings, info=None, **kw):
        return [linkedin._job(c, "Linux and Ansible Tower") for c in
                linkedin.parse_results(html("search_results.html"))]

    monkeypatch.setattr(linkedin, "collect_main", fake)
    monkeypatch.setattr(runner.decide, "run", lambda job, code, settings, **kw: None)
    assert runner.main() == 0
    conn = runner.db.connect()
    summary = json.loads(conn.execute("SELECT summary_json FROM runs").fetchone()[0])
    assert summary["collected"] == 3
    assert conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE source='linkedin_main'"
    ).fetchone()[0] == summary["kept"]
    assert [r[0] for r in conn.execute(
        "SELECT top_applicant FROM jobs WHERE source='linkedin_main' ORDER BY source_id"
    )] == [None, 1, None]


def test_runner_main_records_linkedin_error(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    conn.close()
    monkeypatch.setattr(runner, "collect", lambda settings, errors: [])
    monkeypatch.setattr(linkedin, "collect_main", lambda *a, **k: 1 / 0)
    assert runner.main() == 0
    summary = json.loads(
        runner.db.connect().execute("SELECT summary_json FROM runs").fetchone()[0]
    )
    assert summary["errors"][0].startswith("linkedin_main: ")


def test_runner_main_reports_linkedin_account_problem(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MAIN_EMAIL", "x")
    monkeypatch.setenv("LINKEDIN_MAIN_PASSWORD", "x")
    monkeypatch.delenv("LINKEDIN_MOCK_EMAIL", raising=False)
    monkeypatch.delenv("LINKEDIN_MOCK_PASSWORD", raising=False)
    cfg = Settings()
    cfg.linkedin.enabled = True
    assert linkedin.account_problems(conn, cfg) == []
    linkedin.pause(conn, "main", "captcha shown")
    conn.close()
    monkeypatch.setattr(runner.settings_mod, "load_settings", lambda conn: cfg)
    monkeypatch.setattr(runner, "collect", lambda settings, errors: [])
    monkeypatch.setattr(linkedin, "collect_main", lambda *a, **k: [])
    monkeypatch.setattr(linkedin, "run_lookups", lambda *a, **k: 0)
    assert runner.main() == 0
    status, summary = runner.db.connect().execute(
        "SELECT status, summary_json FROM runs"
    ).fetchone()
    assert status == "error"
    assert json.loads(summary)["errors"] == ["linkedin_main: paused (captcha shown)"]


# --- mock account: apply-link lookups --------------------------------------------------------

from test_runner import add_job  # noqa: E402
from jobscout.s04_notify import telegram  # noqa: E402


def test_parse_apply_url():
    assert linkedin.parse_apply_url(html("job_view.html")) == (
        "https://careers.example.com/apply/42?src=linkedin"
    )
    assert linkedin.parse_apply_url(html("job_view_json.html")) == "https://example.com/apply/42"
    inline = '<script>{"applyUrl":"https:\\u002F\\u002Fjobs.example.org\\u002Fa?x=1\\u0026y=2"}</script>'
    assert linkedin.parse_apply_url(inline) == "https://jobs.example.org/a?x=1&y=2"
    aria = '<a aria-label="Apply on company website" href="https://x.example.com/j"><svg></svg></a>'
    assert linkedin.parse_apply_url(aria) == "https://x.example.com/j"
    assert linkedin.parse_apply_url(html("job_view_main.html")) is None
    only_li = '<a href="https://www.linkedin.com/x">Apply</a><a href="https://a.test/">Home</a>'
    assert linkedin.parse_apply_url(only_li) is None
    assert linkedin.parse_apply_url("") is None


def queue(conn):
    return linkedin.get_queue(conn)


def test_queue_lookup_filters_and_dedups(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn, dedup_key="a", source="linkedin_main", source_id="1")
    b = add_job(conn, dedup_key="b", source="jobspy", source_id="2")
    linkedin.queue_lookup(conn, a)
    linkedin.queue_lookup(conn, a)
    linkedin.queue_lookup(conn, b)
    linkedin.queue_lookup(conn, 999)
    assert queue(conn) == [a]


def test_status_route_and_telegram_queue_on_shortlist_only(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    a = add_job(conn, dedup_key="a", source="linkedin_main", source_id="1")
    b = add_job(conn, dedup_key="b", source="linkedin_main", source_id="2")
    c = add_job(conn, dedup_key="c", source="jobspy", source_id="3")
    client = TestClient(app)
    client.post(f"/jobs/{a}/status", data={"status": "applied"}, auth=AUTH)
    assert queue(conn) == []
    assert client.post(f"/jobs/{a}/status", data={"status": "shortlisted"}, auth=AUTH).status_code == 200
    client.post(f"/jobs/{c}/status", data={"status": "shortlisted"}, auth=AUTH)
    assert queue(conn) == [a]

    # a failing queue_lookup does not break the status change
    monkeypatch.setattr(linkedin, "queue_lookup", lambda *a: 1 / 0)
    r = client.post(f"/jobs/{b}/status", data={"status": "shortlisted"}, auth=AUTH)
    assert r.status_code == 200
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (b,)).fetchone()[0] == "shortlisted"
    monkeypatch.undo()

    monkeypatch.setenv("APP_PASSWORD", "x")
    monkeypatch.setenv("JOBSCOUT_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5")
    monkeypatch.setattr(telegram, "api", lambda method, **p: [])

    def cq(data):
        return {"id": "1", "data": data, "message": {"chat": {"id": 5}, "message_id": 9}}

    telegram.handle_callback(conn, cq(f"sk:{b}"))
    assert queue(conn) == [a]
    telegram.handle_callback(conn, cq(f"sl:{b}"))
    assert queue(conn) == [a, b]
    d = add_job(conn, dedup_key="d", source="indeed", source_id="4")
    telegram.handle_callback(conn, cq(f"sl:{d}"))
    assert queue(conn) == [a, b]


MOCK_FEED = FEED


class LookupPage:
    """Feed is ok; /jobs/view/<id>/ plays the scripted (status, html) per job id."""

    def __init__(self, pages):
        self.pages, self.visited = pages, []
        self.url, self._html = "", ""

    def goto(self, url):
        self.visited.append(url)
        self.url = url
        if url == FEED:
            self._html = html("recommended.html")
            return Resp(200)
        seq = self.pages[url.rstrip("/").rsplit("/", 1)[-1]]
        status, self._html = seq.pop(0) if len(seq) > 1 else seq[0]
        return Resp(status)

    def content(self):
        return self._html


def mock_browser(page):
    @contextlib.contextmanager
    def browser(account):
        assert account == "mock"

        class Ctx:
            def new_page(self):
                return page

        yield Ctx()

    return browser


def lookup_env(monkeypatch, tmp_path, n=2):
    conn = setup_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LINKEDIN_MOCK_EMAIL", "m@example.com")
    monkeypatch.setenv("LINKEDIN_MOCK_PASSWORD", "pw")
    monkeypatch.delenv("LINKEDIN_MAIN_EMAIL", raising=False)
    cfg = Settings()
    cfg.linkedin.enabled = True
    ids = [
        add_job(conn, dedup_key=f"k{i}", source="linkedin_main", source_id=str(100 + i),
                apply_url=None, url=f"{VIEW}{100 + i}/")
        for i in range(n)
    ]
    for i in ids:
        linkedin.queue_lookup(conn, i)
    return conn, cfg, ids


def apply_of(conn, job_id):
    return conn.execute("SELECT apply_url FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def test_run_lookups_rejects_main(monkeypatch, tmp_path):
    conn, cfg, _ = lookup_env(monkeypatch, tmp_path)
    with pytest.raises(ValueError):
        linkedin.run_lookups(conn, cfg, account="main", browser=mock_browser(None))


def test_run_lookups_sets_apply_url_and_empties_queue(monkeypatch, tmp_path):
    conn, cfg, (a, b) = lookup_env(monkeypatch, tmp_path)
    page = LookupPage({"100": [(200, html("job_view.html"))], "101": [(200, html("job_view_main.html"))]})
    sleeps = []
    n = linkedin.run_lookups(conn, cfg, sleep=sleeps.append, browser=mock_browser(page), now=NOW)
    assert n == 1
    assert apply_of(conn, a) == "https://careers.example.com/apply/42?src=linkedin"
    assert apply_of(conn, b) is None  # page loaded but has no link: dropped, not retried
    assert queue(conn) == []
    assert sleeps == [2]  # one 2 s wait between the two lookups
    assert page.visited == [FEED, f"{VIEW}100/", f"{VIEW}101/"]
    assert linkedin.get_state(conn, "mock")["count"] == 2
    assert linkedin.get_state(conn, "main")["count"] == 0


def test_run_lookups_skipped_when_off(monkeypatch, tmp_path):
    conn, cfg, _ = lookup_env(monkeypatch, tmp_path)

    def no_browser(account):
        raise AssertionError("browser opened")

    cfg.linkedin.enabled = False
    assert linkedin.run_lookups(conn, cfg, browser=no_browser, now=NOW) == 0
    cfg.linkedin.enabled = True
    monkeypatch.delenv("LINKEDIN_MOCK_PASSWORD")
    assert linkedin.run_lookups(conn, cfg, browser=no_browser, now=NOW) == 0
    monkeypatch.setenv("LINKEDIN_MOCK_PASSWORD", "pw")
    linkedin.record_action(conn, "mock", cfg.linkedin.mock_lookups_per_day, now=NOW)
    assert linkedin.run_lookups(conn, cfg, browser=no_browser, now=NOW) == 0
    assert len(queue(conn)) == 2


def test_run_lookups_respects_cap(monkeypatch, tmp_path):
    conn, cfg, (a, b) = lookup_env(monkeypatch, tmp_path)
    cfg.linkedin.mock_lookups_per_day = 1
    page = LookupPage({"100": [(200, html("job_view.html"))], "101": [(200, html("job_view.html"))]})
    n = linkedin.run_lookups(conn, cfg, sleep=lambda s: None, browser=mock_browser(page), now=NOW)
    assert n == 1 and queue(conn) == [b] and apply_of(conn, b) is None


def test_run_lookups_captcha_pauses_and_keeps_queue(monkeypatch, tmp_path):
    conn, cfg, (a, b) = lookup_env(monkeypatch, tmp_path)
    page = LookupPage({"100": [(200, html("captcha.html"))], "101": [(200, html("job_view.html"))]})
    n = linkedin.run_lookups(conn, cfg, sleep=lambda s: None, browser=mock_browser(page), now=NOW)
    assert n == 0 and queue(conn) == [a, b]
    st = linkedin.get_state(conn, "mock")
    assert st["state"] == "paused" and st["last_error"] == "captcha shown"
    assert page.visited == [FEED, f"{VIEW}100/"]
    assert (tmp_path / "li" / "mock-blocked.html").exists()


def test_run_lookups_429_retry_then_pause(monkeypatch, tmp_path):
    conn, cfg, (a, b) = lookup_env(monkeypatch, tmp_path)
    page = LookupPage({"100": [(429, ""), (200, html("job_view.html"))], "101": [(429, "")]})
    sleeps = []
    n = linkedin.run_lookups(conn, cfg, sleep=sleeps.append, browser=mock_browser(page), now=NOW)
    assert n == 1 and queue(conn) == [b]
    assert any(60 <= s <= 120 for s in sleeps)
    assert linkedin.get_state(conn, "mock")["state"] == "paused"


def test_runner_main_calls_lookups_and_records_error(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    conn.close()
    monkeypatch.setattr(runner, "collect", lambda settings, errors: [])
    monkeypatch.setattr(linkedin, "collect_main", lambda *a, **k: [])
    calls = []
    monkeypatch.setattr(linkedin, "run_lookups", lambda conn, settings, **kw: calls.append(1) or 0)
    assert runner.main() == 0 and calls == [1]
    monkeypatch.setattr(linkedin, "run_lookups", lambda *a, **k: 1 / 0)
    assert runner.main() == 0
    summaries = [
        json.loads(r[0]) for r in runner.db.connect().execute("SELECT summary_json FROM runs ORDER BY id")
    ]
    assert summaries[0]["errors"] == []
    assert summaries[1]["errors"][0].startswith("linkedin_lookups: ")


def test_post_linkedin_lookups_and_queue_shown(monkeypatch, tmp_path):
    conn, cfg, _ = lookup_env(monkeypatch, tmp_path)
    started = threading.Event()
    monkeypatch.setattr(linkedin, "run_lookups", lambda conn, settings, **kw: started.set() or 0)
    client = TestClient(app)
    assert client.post("/linkedin/lookups").status_code == 401
    r = client.post("/linkedin/lookups", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/linkedin"
    assert started.wait(5)
    page = client.get("/linkedin", auth=AUTH).text
    assert "Look up now" in page and "Queued: <strong>2</strong>" in page


def test_find_list_links():
    base = "https://www.linkedin.com/jobs/search-results/"
    assert linkedin.find_list_links(html("jobs_landing.html")) == {
        "preferences": base + "?keywords=Platform+Engineer%2C+remote&origin=JobSearchOrigin_PREFERENCES_LANDING"
        "&originToLandingJobPostings=3800000001%2C3800000002&geoId=90000001",
        "profile_match": base + "?keywords=Infrastructure+Engineer&origin=JobSearchOrigin_QUALIFICATION_LANDING"
        "&originToLandingJobPostings=3800000003%2C3800000004&geoId=90000001",
    }
    assert linkedin.find_list_links(html("recommended.html")) == {}


def test_parse_results():
    def card(id, title, company, location, top=False):
        return {"id": id, "title": title, "company": company, "location": location, "top_applicant": top}

    assert linkedin.parse_results(html("search_results.html")) == [
        card("3803000001", "Senior Systems Engineer", "Acme Cloud", "Los Angeles, CA (Hybrid)"),
        card("3803000002", "Site Reliability Engineer", "Globex", "United States (Remote)", True),
        card("3803000003", "DevOps Engineer", "Initech", "Irvine, CA (On-site)"),
    ]
    assert linkedin.parse_results(LOADING) == []
