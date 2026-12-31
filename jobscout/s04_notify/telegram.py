"""Telegram alerts and inline buttons (raw urllib, same approach as email-triage)."""
import html
import json
import logging
import os
import urllib.request

from jobscout._shared import db
from jobscout.s01_collect import normalize

log = logging.getLogger(__name__)

MAX_MESSAGES = 10
ACTIONS = {"sl": "shortlisted", "sk": "skipped"}


def enabled():
    return bool(os.environ.get("TELEGRAM_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _chat_id():
    return os.environ.get("TELEGRAM_CHAT_ID", "")


def api(method, **params):
    """POST one Bot API call and return its parsed `result`."""
    token = os.environ.get("TELEGRAM_TOKEN", "")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode()).get("result")


def _pay(job):
    if job["salary_source"] == "estimated":
        return "unknown"
    pay = normalize.annual_pay(
        job["salary_min"], job["salary_max"], job["salary_interval"]
    )[1]
    return f"${pay:,.0f}" if pay is not None else "unknown"


def match_message(job):
    """Return (html text, inline keyboard) for one job row."""
    try:
        code = json.loads(job["score_json"] or "null")
    except ValueError:
        code = None
    coverage = code.get("coverage") if isinstance(code, dict) else None
    cov = f"{coverage * 100:.0f}%" if isinstance(coverage, (int, float)) else "unknown"
    esc = lambda v: html.escape(v or "unknown")  # noqa: E731
    text = (
        f"<b>{esc(job['title'])}</b>\n"
        f"{esc(job['company'])}\n"
        f"Location: {esc(job['location_text'])}\n"
        f"Pay: {html.escape(_pay(job))}\n"
        f"Coverage: {cov}"
    )
    base = os.environ.get("PUBLIC_URL", "").rstrip("/")
    buttons = [
        {"text": "Shortlist", "callback_data": f"sl:{job['id']}"},
        {"text": "Skip", "callback_data": f"sk:{job['id']}"},
    ]
    if base.startswith(("http://", "https://")):
        buttons.append({"text": "Open", "url": f"{base}/jobs/{job['id']}"})
    return text, {"inline_keyboard": [buttons]}


def send_run_summary(conn, run_id):
    """Send one message per job that became match in this run (max 10, then "+N more").

    The ids come from summary_json["new_matches"], written by runner.main.
    Never raises: a Telegram failure must not fail the run.
    """
    if not enabled():
        return
    try:
        row = conn.execute("SELECT summary_json FROM runs WHERE id=?", (run_id,)).fetchone()
        summary = json.loads(row["summary_json"] or "null") if row else None
        ids = (summary or {}).get("new_matches") or []
        for job_id in ids[:MAX_MESSAGES]:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                continue
            text, markup = match_message(job)
            api(
                "sendMessage", chat_id=_chat_id(), text=text, parse_mode="HTML",
                reply_markup=markup, disable_web_page_preview=True,
            )
        if len(ids) > MAX_MESSAGES:
            api(
                "sendMessage", chat_id=_chat_id(),
                text=f"+{len(ids) - MAX_MESSAGES} more",
            )
    except Exception:
        log.exception("telegram run summary failed")


def parse_callback(data):
    """'sl:12' -> ('shortlisted', 12); malformed data -> None."""
    action, sep, raw = (data or "").partition(":")
    if not sep or action not in ACTIONS or not raw.isdigit():
        return None
    return ACTIONS[action], int(raw)


def handle_callback(conn, cq):
    """Apply one callback_query. Ignored unless it comes from the configured chat."""
    msg = cq.get("message") or {}
    if str((msg.get("chat") or {}).get("id", "")) != _chat_id():
        return
    parsed = parse_callback(cq.get("data"))
    if parsed is None:
        return
    status, job_id = parsed
    cur = conn.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
    conn.commit()
    if cur.rowcount == 0:
        api("answerCallbackQuery", callback_query_id=cq["id"], text="No such job")
        return
    if status == "shortlisted":
        try:
            from jobscout.s01_collect.sources import linkedin

            linkedin.queue_lookup(conn, job_id)
        except Exception:
            log.exception("queue_lookup failed for job %s", job_id)
    api("answerCallbackQuery", callback_query_id=cq["id"], text=f"Marked {status}")
    api(
        "editMessageReplyMarkup",
        chat_id=msg["chat"]["id"],
        message_id=msg["message_id"],
        reply_markup={
            "inline_keyboard": [
                [{"text": status.capitalize(), "callback_data": f"noop:{job_id}"}]
            ]
        },
    )


def poll_forever(stop_event):
    """Long-poll getUpdates for button presses until stop_event is set."""
    if not enabled():
        return
    while not stop_event.is_set():
        try:
            conn = db.connect()
            try:
                row = conn.execute("SELECT value FROM kv WHERE key='tg_offset'").fetchone()
                offset = int(row["value"]) if row else 0
                updates = api(
                    "getUpdates", offset=offset, timeout=25,
                    allowed_updates=["callback_query"],
                ) or []
                for u in updates:
                    offset = u["update_id"] + 1
                    cq = u.get("callback_query")
                    if cq:
                        handle_callback(conn, cq)
                conn.execute(
                    "INSERT INTO kv (key, value) VALUES ('tg_offset', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(offset),),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            log.exception("telegram polling failed")
            stop_event.wait(5)
