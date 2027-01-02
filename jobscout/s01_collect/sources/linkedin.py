"""Logged-in LinkedIn: per-account state, block detection, daily caps and login.

Accounts are `main` (reads collections) and `mock` (looks up apply links). Each has its own
Playwright persistent profile and its own state in `kv["li_<account>"]`. Captchas are never
solved: a captcha or checkpoint pauses the account for 24 h. Playwright is imported lazily by
the callers; nothing here needs a browser except `open_context` and `ensure_login`.
"""
import contextlib
import html as html_lib
import json
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from jobscout._shared import db
from jobscout.s01_collect import normalize

log = logging.getLogger(__name__)

ACCOUNTS = ("main", "mock")
FEED_URL = "https://www.linkedin.com/feed/"
PACIFIC = ZoneInfo("America/Los_Angeles")
PAUSE = timedelta(hours=24)
PIN_WAIT_S = 600
PIN_POLL_S = 5
SAVED_KEEP = 10
BASE_URL = "https://www.linkedin.com"
# (name, url): the only two pages the main account reads
COLLECTIONS = (
    ("recommended", BASE_URL + "/jobs/collections/recommended/"),
    ("top_applicant", BASE_URL + "/jobs/collections/top-applicant/"),
)
JOBS_URL = BASE_URL + "/jobs/"
# (name, origin query value) of the two "Show all" links on /jobs/ (LinkedIn layout of Jan 2027)
LIST_ORIGINS = (("profile_match", "QUALIFICATION_LANDING"), ("preferences", "PREFERENCES_LANDING"))
# job pages aren't counted against the daily cap; this bounds one run
MAX_NEW_JOBS = 30
# one job card of a /jobs/search-results/ page; what `parse_results` reads as a card
RESULTS_READY = 'div[role="button"][componentkey^="job-card-component-ref-"]'
# delays in seconds, each a random value in the range
CARD_DELAY = (1.5, 3)
AFTER_LOAD_DELAY = (3, 5)
BETWEEN_PAGES_DELAY = (2, 4)
BETWEEN_COLLECTIONS_DELAY = (5, 8)
RETRY_429_DELAY = (60, 120)
# LinkedIn renders the job cards after `load`; wait for the first one before reading the page
CARD_SELECTOR = "li[data-occludable-job-id]"
READY_WAIT_MS = 15_000
BETWEEN_LOOKUPS_DELAY = 2
QUEUE_KEY = "li_lookup_queue"
# login form fields; the old page has #username, the React page only autocomplete/type
USERNAME_INPUT = "input[autocomplete=username], #username"
PASSWORD_INPUT = "input[type=password]"

DEFAULT_STATE = {
    "state": "needs_login",  # ok | needs_login | needs_pin | paused
    "paused_until": None,
    "count_date": None,
    "count": 0,
    "pin": None,
    "last_error": None,
}


# --- state ---------------------------------------------------------------------------------

def _key(account):
    return f"li_{account}"


def _now(now):
    return now or datetime.now(timezone.utc)


def _today(now):
    return _now(now).astimezone(PACIFIC).date().isoformat()


def get_state(conn, account) -> dict:
    state = dict(DEFAULT_STATE)
    row = conn.execute("SELECT value FROM kv WHERE key=?", (_key(account),)).fetchone()
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except ValueError:
            stored = None
        if isinstance(stored, dict):
            state.update(stored)
    return state


def save_state(conn, account, state):
    conn.execute(
        "INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)", (_key(account), json.dumps(state))
    )
    conn.commit()


def _paused_until(state):
    try:
        return datetime.fromisoformat(state["paused_until"])
    except (TypeError, ValueError):
        return None


def is_paused(state, now=None) -> bool:
    until = _paused_until(state)
    return state["state"] == "paused" and until is not None and _now(now) < until


def cap(account, settings) -> int:
    li = settings.linkedin
    return li.main_pages_per_day if account == "main" else li.mock_lookups_per_day


def count_today(state, now=None) -> int:
    return state["count"] if state["count_date"] == _today(now) else 0


def can_act(conn, account, settings, now=None) -> bool:
    state = get_state(conn, account)
    if is_paused(state, now):
        return False
    return count_today(state, now) < cap(account, settings)


def account_problems(conn, settings) -> list[str]:
    """One summary error per enabled account with credentials whose last attempt failed."""
    if not settings.linkedin.enabled:
        return []
    out = []
    for account in ACCOUNTS:
        email, password = _creds(account)
        state = get_state(conn, account)
        if email and password and state["state"] != "ok" and state["last_error"]:
            out.append(f"linkedin_{account}: {state['state']} ({state['last_error']})")
    return out


def record_action(conn, account, n=1, now=None):
    state = get_state(conn, account)
    state["count"] = count_today(state, now) + n
    state["count_date"] = _today(now)
    save_state(conn, account, state)


def pause(conn, account, reason, now=None):
    state = get_state(conn, account)
    state.update(
        state="paused",
        paused_until=(_now(now) + PAUSE).isoformat(timespec="seconds"),
        last_error=reason,
        pin=None,
    )
    save_state(conn, account, state)
    log.warning("linkedin %s paused for 24 h: %s", account, reason)


def resume(conn, account):
    state = get_state(conn, account)
    state.update(state="ok", paused_until=None, last_error=None, pin=None)
    save_state(conn, account, state)


def banner(now=None) -> list[str]:
    """One line per account that is paused or needs a PIN. Never raises (used on every page)."""
    try:
        conn = db.connect()
        try:
            states = [(a, get_state(conn, a)) for a in ACCOUNTS]
        finally:
            conn.close()
        lines = []
        for account, state in states:
            if is_paused(state, now):
                until = _paused_until(state).astimezone(PACIFIC)
                lines.append(
                    f"LinkedIn {account} account paused until {until:%Y-%m-%d %H:%M %Z}"
                )
            elif state["state"] == "needs_pin":
                lines.append(f"LinkedIn {account} account needs a PIN")
        return lines
    except Exception:
        log.exception("linkedin banner failed")
        return []


# --- block detection -----------------------------------------------------------------------

_CAPTCHA_IFRAME = re.compile(r"<iframe\b[^>]*(?:recaptcha|hcaptcha|captcha)[^>]*>", re.I)
_INVISIBLE = re.compile(r"size=invisible", re.I)
_CAPTCHA_FORM = re.compile(r"<form\b[^>]*captcha", re.I)
_CHALLENGE_FORM = re.compile(r"<form\b[^>]*challenge", re.I)
_PIN_INPUT = re.compile(
    r"<input\b[^>]*(?:\b(?:name|id)=[\"'][^\"']*(?<![a-z])pin(?![a-z])[^\"']*[\"']"
    r"|autocomplete=[\"']one-time-code[\"'])",
    re.I,
)
_PASSWORD_INPUT = re.compile(r"<input\b[^>]*type=[\"']password[\"']", re.I)
_LOGIN_FORM = re.compile(r"<form\b[^>]*(?:login|sign-?in)", re.I)


def has_pin_input(html) -> bool:
    return bool(_PIN_INPUT.search(html))


def _visible_captcha(html) -> bool:
    """A captcha iframe the person has to see. LinkedIn loads an invisible reCAPTCHA
    (src has size=invisible) on normal pages; that alone is not a block."""
    return any(not _INVISIBLE.search(m.group(0)) for m in _CAPTCHA_IFRAME.finditer(html))


def detect_block(html, url) -> str:
    """"captcha", "checkpoint", "login" or "ok", checked in that order."""
    path = re.sub(r"^https?://[^/]+", "", url or "").lower()
    pin = has_pin_input(html)
    # a visible captcha iframe (invisible reCAPTCHA iframes don't count) or form, or a
    # challenge form on the challenge URL that has no PIN box
    if (
        _visible_captcha(html)
        or _CAPTCHA_FORM.search(html)
        or (
            _CHALLENGE_FORM.search(html)
            and path.startswith("/checkpoint/challenge")
            and not pin
        )
    ):
        return "captcha"
    if path.startswith("/checkpoint/") or pin:
        return "checkpoint"
    if (
        path.startswith(("/login", "/authwall", "/uas/login"))
        or (_PASSWORD_INPUT.search(html) and _LOGIN_FORM.search(html))
    ):
        return "login"
    return "ok"


# --- browser -------------------------------------------------------------------------------

def profile_dir(account) -> Path:
    return Path(os.environ.get("JOBSCOUT_LINKEDIN_DIR") or "/linkedin") / account


def open_context(playwright, account):
    path = profile_dir(account)
    path.mkdir(parents=True, exist_ok=True)
    return playwright.chromium.launch_persistent_context(str(path), headless=True)


def _creds(account):
    prefix = f"LINKEDIN_{account.upper()}_"
    return os.environ.get(prefix + "EMAIL", ""), os.environ.get(prefix + "PASSWORD", "")


def _fail(conn, account, reason):
    state = get_state(conn, account)
    state.update(state="needs_login", last_error=reason)
    save_state(conn, account, state)
    log.warning("linkedin %s login failed: %s", account, reason)
    return False


def _save_page(page, account, kind="login-failed", now=None):
    """Save the page HTML next to the profiles to help fix selectors. Returns the path or None.

    The same text is also kept in saved/ with the UTC time in its name; only the newest
    SAVED_KEEP copies per kind stay. A failure in the dated copy is logged and ignored.
    """
    try:
        path = profile_dir(account).parent / f"{account}-{kind}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = f"<!-- url: {page.url} -->\n" + page.content()
        path.write_text(text)
    except Exception:
        log.exception("linkedin %s: could not save the login page", account)
        return None
    try:
        saved = path.parent / "saved"
        saved.mkdir(exist_ok=True)
        (saved / f"{account}-{kind}-{_now(now):%Y%m%dT%H%M%SZ}.html").write_text(text)
        for old in sorted(saved.glob(f"{account}-{kind}-*.html"))[:-SAVED_KEEP]:
            old.unlink()
    except Exception:
        log.exception("linkedin %s: could not keep a dated copy of the page", account)
    return path


def ensure_login(page, account, conn, sleep=time.sleep) -> bool:
    """Open the feed with a live page and log in if needed. True when the feed is reachable."""
    page.goto(FEED_URL)
    for _ in range(4):
        kind = detect_block(page.content(), page.url)
        if kind == "ok":
            state = get_state(conn, account)
            state.update(state="ok", paused_until=None, last_error=None, pin=None)
            save_state(conn, account, state)
            log.info("linkedin %s logged in", account)
            return True
        if kind == "captcha":
            _save_page(page, account, "blocked")
            pause(conn, account, "captcha shown")
            return False
        if kind == "login":
            email, password = _creds(account)
            if not (email and password):
                return _fail(conn, account, "LINKEDIN credentials missing")
            try:
                page.locator(USERNAME_INPUT).filter(visible=True).first.fill(email)
                page.locator(PASSWORD_INPUT).filter(visible=True).first.fill(password)
                page.get_by_role("button", name="Sign in", exact=True).filter(visible=True).first.click()
            except Exception as e:
                if detect_block(page.content(), page.url) != "login":
                    continue  # the page moved on (e.g. redirected to the feed) while we waited; check it again
                path = _save_page(page, account)
                return _fail(conn, account, f"login form not found ({type(e).__name__}); page saved to {path}")
            page.wait_for_load_state("domcontentloaded")
            continue
        # checkpoint
        if not has_pin_input(page.content()):
            _save_page(page, account, "blocked")
            pause(conn, account, "checkpoint (no PIN box)")
            return False
        state = get_state(conn, account)
        state.update(state="needs_pin", pin=None, last_error="enter the PIN LinkedIn sent")
        save_state(conn, account, state)
        pin = None
        for _ in range(PIN_WAIT_S // PIN_POLL_S):
            state = get_state(conn, account)
            if state["pin"]:
                pin = state["pin"]
                state.update(pin=None, state="needs_login", last_error=None)
                save_state(conn, account, state)
                break
            sleep(PIN_POLL_S)
        if pin is None:
            return _fail(conn, account, "PIN not entered within 10 minutes")
        try:
            page.fill("input[name=pin]", pin)
            page.click("button[type=submit]")
        except Exception as e:
            path = _save_page(page, account)
            return _fail(conn, account, f"PIN form not found ({type(e).__name__}); page saved to {path}")
        page.wait_for_load_state("domcontentloaded")
    return _fail(conn, account, "login did not finish")


# --- main account: collections -------------------------------------------------------------

_BLOCK = {"br", "p", "li", "ul", "ol", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}


def _classes(attrs):
    return (dict(attrs).get("class") or "").split()


def _line(text):
    return " ".join((text or "").split())


class _Cards(HTMLParser):
    """Cards of a collection page. A field's text is read until its element closes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self.field = None  # [key, tag, depth]

    def handle_starttag(self, tag, attrs):
        d, classes = dict(attrs), _classes(attrs)
        if self.field:
            if tag == self.field[1]:
                self.field[2] += 1
            return
        if tag == "li" and "data-occludable-job-id" in d:
            self.cards.append(
                {"id": (d["data-occludable-job-id"] or "").strip(), "title": "", "company": "",
                 "location": ""}
            )
        elif not self.cards:
            return
        elif tag == "div" and "job-card-container" in classes and d.get("data-job-id"):
            if not self.cards[-1]["id"]:
                self.cards[-1]["id"] = d["data-job-id"].rsplit(":", 1)[-1].strip()
        elif tag == "a" and "job-card-list__title" in classes:
            self.field = ["title", tag, 1]
        elif "job-card-container__primary-description" in classes:
            self.field = ["company", tag, 1]
        elif tag == "li" and "job-card-container__metadata-item" in classes:
            if not self.cards[-1]["location"]:
                self.field = ["location", tag, 1]

    def handle_endtag(self, tag):
        if self.field and tag == self.field[1]:
            self.field[2] -= 1
            if self.field[2] == 0:
                self.field = None

    def handle_data(self, data):
        if self.field:
            card = self.cards[-1]
            card[self.field[0]] = _line(card[self.field[0]] + " " + data)


def parse_cards(html) -> list[dict]:
    """Job cards of a collection page: [{"id", "title", "company", "location"}].

    Selectors: card `li[data-occludable-job-id]` (id also in `div.job-card-container
    [data-job-id="urn:li:fs_normalized_jobPosting:<id>"]`), title `a.job-card-list__title`,
    company `.job-card-container__primary-description`, location the first
    `li.job-card-container__metadata-item`. Cards without an id are skipped."""
    parser = _Cards()
    parser.feed(html)
    parser.close()
    return [c for c in parser.cards if c["id"]]


class _Results(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self.depth = 0  # open <div>s inside the current card, 0 = outside a card
        self.p = -1  # index of the current <p> in the card, -1 = outside a <p>
        self.n_p = 0
        self.span = 0  # open <span>s inside the current <p>
        self.title_span = False
        self.text = ""

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if not self.depth:
            key = d.get("componentkey") or ""
            if tag == "div" and d.get("role") == "button" and key.startswith(_CARD_KEY):
                self.depth, self.n_p, self.p, self.text = 1, 0, -1, ""
                self.cards.append({"id": re.sub(r"\D", "", key), "title": "", "company": "",
                                   "location": "", "top_applicant": False})
            return
        if tag == "div":
            self.depth += 1
        elif tag == "p":
            self.p, self.span, self.n_p = self.n_p, 0, self.n_p + 1
        elif tag == "span" and self.p >= 0:
            self.span += 1
            if self.p == 0 and self.span == 1 and d.get("aria-hidden") == "true":
                self.title_span = True

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "div":
            self.depth -= 1
            if not self.depth:
                self.cards[-1]["top_applicant"] = "top applicant" in self.text.lower()
        elif tag == "p":
            self.p = -1
        elif tag == "span" and self.p >= 0:
            self.span -= 1
            if self.span == 0:
                self.title_span = False

    def handle_data(self, data):
        if not self.depth:
            return
        self.text += " " + data
        card = self.cards[-1]
        if self.p == 0 and self.title_span and self.span == 1:
            card["title"] = _line(card["title"] + " " + data)
        elif self.p in (1, 2):
            key = "company" if self.p == 1 else "location"
            card[key] = _line(card[key] + " " + data)


_CARD_KEY = "job-card-component-ref-"


# Job cards of a /jobs/search-results/ page, captured 2027-01 from /jobs/search-results/.
# Hooks: the card is `div[role=button][componentkey="job-card-component-ref-<id>"]` (the id is
# the key's suffix; the inner div repeats the key but has no role, so it is not a card). Inside
# it the first three `<p>` are title, company and location; the title is the `span[aria-hidden=
# true]` (the other span is a screen-reader text like "Selected, <title> (Verified job)").
# "Top applicant" is the card's own text ("You'd be a top applicant"). The classes are generated
# (`g1z...`) and not used. Cards without id or title are skipped, duplicate ids dropped.
def parse_results(html) -> list[dict]:
    parser = _Results()
    parser.feed(html)
    parser.close()
    seen, out = set(), []
    for c in parser.cards:
        if c["id"] and c["title"] and c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out


def find_list_links(html) -> dict[str, str]:
    """The "Show all" links of the /jobs/ page: {name: absolute url}.

    An `<a>` to `/jobs/search-results/` whose `origin` is a `LIST_ORIGINS` value, with or without
    the `JobSearchOrigin_` prefix the page puts on its "Show all" links. The job cards of the two
    sections link to the same path and origins, so a link with `originToLandingJobPostings` (only
    "Show all" has it) wins over a card link; otherwise the first match. The URL is kept as given."""
    parser = _Anchors()
    parser.feed(html)
    parser.close()
    found = {}  # name -> (is a card link, url)
    for href, _ in parser.found:  # `_Anchors` unescapes the href
        url = urljoin(BASE_URL, href)
        parts = urlsplit(url)
        if not parts.path.startswith("/jobs/search-results/"):
            continue
        query = parse_qs(parts.query)
        origin = (query.get("origin") or [""])[0].removeprefix("JobSearchOrigin_")
        card = "originToLandingJobPostings" not in query
        for name, value in LIST_ORIGINS:
            if origin == value and (name not in found or (found[name][0] and not card)):
                found[name] = (card, url)
    return {name: url for name, (_, url) in found.items()}


class _Text(HTMLParser):
    """Text of the first element matching `pred`, with a line break at block elements."""

    def __init__(self, pred):
        super().__init__(convert_charrefs=True)
        self.pred, self.open, self.parts, self.done, self.skip = pred, None, [], False, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if self.done:
            return
        if self.open is None:
            if self.pred(tag, attrs):
                self.open = [tag, 1]
        else:
            if tag == self.open[0]:
                self.open[1] += 1
            if tag in _BLOCK:
                self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        if self.open and tag == self.open[0]:
            self.open[1] -= 1
            if self.open[1] == 0:
                self.open, self.done = None, True
        elif self.open and tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.open and not self.skip:
            self.parts.append(data)

    def text(self):
        lines = (_line(x) for x in "".join(self.parts).split("\n"))
        return "\n".join(x for x in lines if x)


# `#job-details` is the description box of a job view page; the other two are wrappers used by
# other layouts. The whole page text is the last resort.
_DESCRIPTION_SELECTORS = [
    lambda t, a: dict(a).get("id") == "job-details",
    lambda t, a: "jobs-description-content__text" in _classes(a),
    lambda t, a: "jobs-description__content" in _classes(a),
    lambda t, a: t == "body",
]


def parse_description(html) -> str:
    for pred in _DESCRIPTION_SELECTORS:
        parser = _Text(pred)
        parser.feed(html)
        parser.close()
        if parser.text():
            return parser.text()
    return ""


@contextlib.contextmanager
def _browser(account):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        context = open_context(p, account)
        try:
            yield context
        finally:
            context.close()


def _wait(sleep, rng):
    sleep(random.uniform(*rng))


def _load(page, url, conn, sleep, count=False, now=None, account="main",
          after=AFTER_LOAD_DELAY, ready=None) -> bool:
    """Open url as `account`. False means stop (the account is paused or needs login).

    A 429 waits 60-120 s and retries once; a second 429 pauses. Every page is checked with
    detect_block before it is read. `count` charges the page against the daily cap; `after` is
    the (min, max) wait after the load, or None for no wait. `ready` is a CSS selector to wait
    for before the page is checked."""
    resp = page.goto(url)
    if count:
        record_action(conn, account, now=now)
    if getattr(resp, "status", None) == 429:
        _wait(sleep, RETRY_429_DELAY)
        resp = page.goto(url)
        if getattr(resp, "status", None) == 429:
            pause(conn, account, "second HTTP 429", now=now)
            return False
    if after:
        _wait(sleep, after)
    if ready:
        wait_for = getattr(page, "wait_for_selector", None)
        if wait_for is not None:
            try:
                wait_for(ready, state="attached", timeout=READY_WAIT_MS)
            except Exception:
                log.info("linkedin %s: %s not found after %d s", account, ready, READY_WAIT_MS // 1000)
    kind = detect_block(page.content(), page.url)
    if kind == "captcha":
        path = _save_page(page, account, "blocked", now=now)
        log.warning("linkedin %s: %s at %s; page saved to %s", account, kind, page.url, path)
        pause(conn, account, "captcha shown", now=now)
    elif kind == "checkpoint":
        path = _save_page(page, account, "blocked", now=now)
        log.warning("linkedin %s: %s at %s; page saved to %s", account, kind, page.url, path)
        pause(conn, account, "unexpected checkpoint", now=now)
    elif kind == "login":
        state = get_state(conn, account)
        state.update(state="needs_login", last_error="logged out")
        save_state(conn, account, state)
    return kind == "ok"


def _job(card, description):
    location = card["location"]
    # cards say "Los Angeles, CA (Hybrid)": drop the trailing "(...)" before parsing the place
    city, state = normalize.parse_location(re.sub(r"\s*\([^)]*\)\s*$", "", location))
    return {
        "source": "linkedin_main",
        "source_id": card["id"],
        "url": f"{BASE_URL}/jobs/view/{card['id']}/",
        "apply_url": None,
        "title": card["title"],
        "company": card["company"],
        "location_text": location,
        "state": state,
        "city": city,
        "remote_type": normalize.remote_type(card["title"], location, description, False),
        "salary_min": None,
        "salary_max": None,
        "salary_interval": None,
        "salary_source": None,
        "description": description,
        "posted_at": None,
        "_top_applicant": bool(card.get("top_applicant")),
    }


def search_text(settings) -> str:
    """The own-search text: every title and variant joined by " or ", then the places, then remote.

    Uses settings.for_source("linkedin_main"), so sources.overrides apply. "" when there are no titles."""
    s = settings.for_source("linkedin_main")
    titles, seen = [], set()
    for key, variants in s.titles.items():
        for t in [key, *variants]:
            if t.lower() not in seen:
                seen.add(t.lower())
                titles.append(t)
    if not titles:
        return ""
    text = " or ".join(titles)
    places = [p.name for p in s.places]
    if places:
        text += ", in " + " or ".join(places)
    if s.remote_states_ok:
        text += ", or remote" if places else ", remote"
    return text


def search_url(settings) -> str | None:
    text = search_text(settings)
    if not text:
        return None
    return f"{BASE_URL}/jobs/search-results/?" + urlencode({"keywords": text}, quote_via=quote)


def collect_main(conn, settings, info=None, sleep=time.sleep, browser=None, now=None) -> list[dict]:
    """Read the main account's /jobs/ page, the two lists it links to and one own search, then their job pages.

    Runs only when linkedin is enabled, both LINKEDIN_MAIN_* variables are set and the account
    can act. Counts 4 pages per run (/jobs/, two lists, own search) against `main_pages_per_day`
    (job view pages are not counted). Takes at most MAX_NEW_JOBS new jobs per run. `info` (a
    dict) receives info["problems"] (a list): one line per list link missing on /jobs/ and per
    results page that gave no cards. `browser(account)` is a context manager
    yielding a Playwright-like context (tests inject a fake)."""
    email, password = _creds("main")
    if not (settings.linkedin.enabled and email and password):
        return []
    if not can_act(conn, "main", settings, now):
        return []
    known = {
        r["source_id"]
        for r in conn.execute("SELECT source_id FROM jobs WHERE source='linkedin_main'")
    }
    jobs = []
    with (browser or _browser)("main") as context:
        page = context.new_page()
        if not ensure_login(page, "main", conn, sleep=sleep):
            return jobs
        if not _load(page, JOBS_URL, conn, sleep, count=True, now=now):
            return jobs
        links = find_list_links(page.content())
        targets = [(name, links[name]) for name, _ in LIST_ORIGINS if name in links]
        own = search_url(settings)
        if own is not None:
            targets.append(("own_search", own))
        missing = [name for name, _ in LIST_ORIGINS if name not in links]
        if missing:
            path = _save_page(page, "main", "no-links")
            for name in missing:
                log.warning("linkedin main: no %s link on /jobs/; page saved to %s", name, path)
                if info is not None:
                    info.setdefault("problems", []).append(
                        f"no {name} link on /jobs/ (page saved to {path})"
                    )
        for n, (name, url) in enumerate(targets):
            if n:
                _wait(sleep, BETWEEN_COLLECTIONS_DELAY)
            if not can_act(conn, "main", settings, now):
                break
            if not _load(page, url, conn, sleep, count=True, now=now, ready=RESULTS_READY):
                return jobs
            cards = parse_results(page.content())
            if not cards:
                path = _save_page(page, "main", "no-cards")
                log.warning("linkedin main: no job cards on %s; page saved to %s", name, path)
                if info is not None:
                    info.setdefault("problems", []).append(
                        f"no job cards on {name} (page saved to {path})"
                    )
            _wait(sleep, BETWEEN_PAGES_DELAY)
            for card in cards:
                if card["id"] in known:
                    continue
                known.add(card["id"])
                if len(jobs) >= MAX_NEW_JOBS:
                    return jobs
                _wait(sleep, CARD_DELAY)
                if not _load(page, f"{BASE_URL}/jobs/view/{card['id']}/", conn, sleep, now=now):
                    return jobs
                jobs.append(_job(card, parse_description(page.content())))
    return jobs


# --- mock account: apply-link lookups -------------------------------------------------------

_lookup_lock = threading.Lock()


def get_queue(conn) -> list[int]:
    row = conn.execute("SELECT value FROM kv WHERE key=?", (QUEUE_KEY,)).fetchone()
    try:
        queue = json.loads(row["value"]) if row else []
    except ValueError:
        queue = []
    return [i for i in queue if isinstance(i, int)] if isinstance(queue, list) else []


def _save_queue(conn, queue):
    conn.execute(
        "INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)", (QUEUE_KEY, json.dumps(queue))
    )
    conn.commit()


def queue_lookup(conn, job_id):
    """Queue a LinkedIn job for an apply-link lookup. Other (or unknown) jobs are ignored."""
    row = conn.execute("SELECT source FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None or not (row["source"] or "").startswith("linkedin"):
        return
    queue = get_queue(conn)
    if job_id not in queue:
        _save_queue(conn, queue + [job_id])


def _unqueue(conn, job_id):
    _save_queue(conn, [i for i in get_queue(conn) if i != job_id])


class _Anchors(HTMLParser):
    """Anchors with an http(s) href: (href, text + aria-label)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = []
        self.open = None  # [href, label, depth]

    def handle_starttag(self, tag, attrs):
        if self.open:
            if tag == "a":
                self.open[2] += 1
            return
        if tag == "a":
            d = dict(attrs)
            self.open = [d.get("href") or "", d.get("aria-label") or "", 1]

    def handle_endtag(self, tag):
        if self.open and tag == "a":
            self.open[2] -= 1
            if self.open[2] == 0:
                self.found.append((self.open[0], self.open[1]))
                self.open = None

    def handle_data(self, data):
        if self.open:
            self.open[1] += " " + data


_APPLY_JSON = re.compile(r'"(?:companyApplyUrl|applyUrl)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _external(url) -> bool:
    m = re.match(r"https?://([^/?#:]+)", url or "", re.I)
    host = m.group(1).lower() if m else ""
    return bool(host) and host != "linkedin.com" and not host.endswith(".linkedin.com")


def parse_apply_url(html) -> str | None:
    """The employer's apply link of a job view page, or None.

    First an `<a>` to a non-linkedin.com host whose text or aria-label contains "Apply", then an
    `applyUrl` / `companyApplyUrl` value in embedded JSON (also inside HTML-escaped `<code>`)."""
    parser = _Anchors()
    parser.feed(html)
    parser.close()
    for href, label in parser.found:
        href = href.strip()
        if "apply" in label.lower() and _external(href):
            return href
    for text in (html, html_lib.unescape(html)):
        for m in _APPLY_JSON.finditer(text):
            try:
                url = json.loads('"' + m.group(1) + '"').strip()
            except ValueError:
                continue
            if _external(url):
                return url
    return None


def _view_id(job):
    if job["source_id"]:
        return str(job["source_id"]).strip()
    m = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d+)", job["url"] or "")
    return m.group(1) if m else None


def run_lookups(conn, settings, account="mock", sleep=time.sleep, browser=None, now=None) -> int:
    """Look up the employer apply link of queued (shortlisted) jobs with the mock account.

    Returns the number of links found. Only the mock account is allowed. Stops at the daily
    cap or when the account is blocked; blocked/failed jobs stay queued, jobs whose page loads
    without an apply link are dropped from the queue."""
    if account != "mock":
        raise ValueError("apply-link lookups use the mock account only")
    email, password = _creds("mock")
    if not (settings.linkedin.enabled and email and password):
        return 0
    if not get_queue(conn) or not can_act(conn, "mock", settings, now):
        return 0
    if not _lookup_lock.acquire(blocking=False):
        return 0
    found = 0
    try:
        with (browser or _browser)("mock") as context:
            page = context.new_page()
            if not ensure_login(page, "mock", conn, sleep=sleep):
                return found
            first = True
            for job_id in get_queue(conn):
                if not can_act(conn, "mock", settings, now):
                    break
                job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                view = _view_id(job) if job else None
                if view is None:  # gone, or no LinkedIn id to open
                    _unqueue(conn, job_id)
                    continue
                if not first:
                    sleep(BETWEEN_LOOKUPS_DELAY)
                first = False
                try:
                    if not _load(page, f"{BASE_URL}/jobs/view/{view}/", conn, sleep,
                                 count=True, now=now, account="mock", after=None):
                        break
                    url = parse_apply_url(page.content())
                except Exception:
                    log.exception("linkedin lookup of job %s failed", job_id)
                    continue
                if url:
                    conn.execute("UPDATE jobs SET apply_url=? WHERE id=?", (url, job_id))
                    found += 1
                _unqueue(conn, job_id)
    finally:
        _lookup_lock.release()
    return found
