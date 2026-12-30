"""Logged-in LinkedIn: per-account state, block detection, daily caps and login.

Accounts are `main` (reads collections) and `mock` (looks up apply links). Each has its own
Playwright persistent profile and its own state in `kv["li_<account>"]`. Captchas are never
solved: a captcha or checkpoint pauses the account for 24 h. Playwright is imported lazily by
the callers; nothing here needs a browser except `open_context` and `ensure_login`.
"""
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from jobscout import db

log = logging.getLogger(__name__)

ACCOUNTS = ("main", "mock")
FEED_URL = "https://www.linkedin.com/feed/"
PACIFIC = ZoneInfo("America/Los_Angeles")
PAUSE = timedelta(hours=24)
PIN_WAIT_S = 600
PIN_POLL_S = 5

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

_CAPTCHA_IFRAME = re.compile(r"<iframe\b[^>]*(?:recaptcha|hcaptcha|captcha)", re.I)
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


def detect_block(html, url) -> str:
    """"captcha", "checkpoint", "login" or "ok", checked in that order."""
    path = re.sub(r"^https?://[^/]+", "", url or "").lower()
    pin = has_pin_input(html)
    # a captcha iframe or form, or a challenge form on the challenge URL that has no PIN box
    if (
        _CAPTCHA_IFRAME.search(html)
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
            pause(conn, account, "captcha shown")
            return False
        if kind == "login":
            email, password = _creds(account)
            if not (email and password):
                return _fail(conn, account, "LINKEDIN credentials missing")
            page.fill("#username", email)
            page.fill("#password", password)
            page.click("button[type=submit]")
            page.wait_for_load_state("domcontentloaded")
            continue
        # checkpoint
        if not has_pin_input(page.content()):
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
        page.fill("input[name=pin]", pin)
        page.click("button[type=submit]")
        page.wait_for_load_state("domcontentloaded")
    return _fail(conn, account, "login did not finish")
