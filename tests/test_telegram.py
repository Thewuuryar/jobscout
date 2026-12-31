import json
import threading

import pytest

from jobscout._shared import db
from jobscout.app import runner
from jobscout.s04_notify import telegram


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("PUBLIC_URL", "https://js.example/")
    log = []
    monkeypatch.setattr(telegram, "api", lambda method, **p: log.append((method, p)) or [])
    return log


def add_job(conn, key, title="Linux <Admin>", status="new", **kw):
    row = {
        "dedup_key": key, "title": title, "company": "Acme & Co", "location_text": "Reno, NV",
        "salary_min": 50, "salary_max": 60, "salary_interval": "hourly", "status": status,
        "grp": "match", "score_json": json.dumps({"coverage": 0.8}),
    }
    row.update(kw)
    cols = ", ".join(row)
    cur = conn.execute(
        f"INSERT INTO jobs ({cols}) VALUES ({', '.join('?' for _ in row)})", list(row.values())
    )
    conn.commit()
    return cur.lastrowid


def test_match_message(calls):
    conn = db.connect()
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (add_job(conn, "a"),)).fetchone()
    text, markup = telegram.match_message(job)
    assert "<b>Linux &lt;Admin&gt;</b>" in text
    assert "Acme &amp; Co" in text and "Reno, NV" in text
    assert "$124,800" in text and "80%" in text
    row = markup["inline_keyboard"][0]
    assert [b["text"] for b in row] == ["Shortlist", "Skip", "Open"]
    assert row[0]["callback_data"] == f"sl:{job['id']}"
    assert row[1]["callback_data"] == f"sk:{job['id']}"
    assert row[2]["url"] == f"https://js.example/jobs/{job['id']}"


def test_parse_callback():
    assert telegram.parse_callback("sl:7") == ("shortlisted", 7)
    assert telegram.parse_callback("sk:12") == ("skipped", 12)
    for bad in ("", None, "sl", "sl:", "sl:x", "xx:1", "sl:-1", "sl:1:2"):
        assert telegram.parse_callback(bad) is None


def cq(data, chat=42):
    return {"id": "q1", "data": data, "message": {"message_id": 9, "chat": {"id": chat}}}


def test_callback_sets_status_and_edits_markup(calls):
    conn = db.connect()
    jid = add_job(conn, "a")
    telegram.handle_callback(conn, cq(f"sl:{jid}"))
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "shortlisted"
    assert [c[0] for c in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    edit = calls[1][1]
    assert edit["message_id"] == 9
    assert edit["reply_markup"]["inline_keyboard"][0][0]["text"] == "Shortlisted"
    telegram.handle_callback(conn, cq(f"sk:{jid}"))
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "skipped"


def test_callback_other_chat_or_malformed_ignored(calls):
    conn = db.connect()
    jid = add_job(conn, "a")
    telegram.handle_callback(conn, cq(f"sl:{jid}", chat=99))
    telegram.handle_callback(conn, cq("garbage"))
    assert calls == []
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "new"


def test_empty_config_makes_no_calls(monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    log = []
    monkeypatch.setattr(telegram, "api", lambda *a, **k: log.append(a))
    conn = db.connect()
    jid = add_job(conn, "a")
    conn.execute("INSERT INTO runs (status, summary_json) VALUES ('ok', ?)",
                 (json.dumps({"new_matches": [jid]}),))
    conn.commit()
    telegram.send_run_summary(conn, 1)
    telegram.poll_forever(threading.Event())
    assert log == [] and not telegram.enabled()


def test_send_run_summary_caps_at_ten(calls):
    conn = db.connect()
    ids = [add_job(conn, f"k{i}") for i in range(13)]
    conn.execute("INSERT INTO runs (status, summary_json) VALUES ('ok', ?)",
                 (json.dumps({"new_matches": ids}),))
    conn.commit()
    telegram.send_run_summary(conn, 1)
    assert len(calls) == 11
    assert calls[-1][1]["text"] == "+3 more"
    assert all(c[1]["chat_id"] == "42" for c in calls)


def test_send_run_summary_swallows_errors(monkeypatch, calls):
    def boom(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(telegram, "api", boom)
    conn = db.connect()
    jid = add_job(conn, "a")
    conn.execute("INSERT INTO runs (status, summary_json) VALUES ('ok', ?)",
                 (json.dumps({"new_matches": [jid]}),))
    conn.commit()
    telegram.send_run_summary(conn, 1)  # must not raise


def test_poll_forever_handles_updates_and_stops(calls, monkeypatch):
    conn = db.connect()
    jid = add_job(conn, "a")
    stop = threading.Event()
    log = []

    def fake(method, **p):
        log.append((method, p))
        if method == "getUpdates":
            stop.set()
            return [{"update_id": 5, "callback_query": cq(f"sk:{jid}")}]

    monkeypatch.setattr(telegram, "api", fake)
    telegram.poll_forever(stop)
    assert log[0][1]["timeout"] == 25 and log[0][1]["offset"] == 0
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "skipped"
    assert conn.execute("SELECT value FROM kv WHERE key='tg_offset'").fetchone()[0] == "6"


def test_score_unscored_collects_new_matches(tmp_path, monkeypatch):
    from jobscout.s02_score import decide
    from jobscout._shared.settings import Settings
    from tests.test_decide import add_unscored, good

    conn = db.connect(str(tmp_path / "t.db"))
    add_unscored(conn, "a")
    monkeypatch.setattr(decide, "run", good)
    matched = []
    runner.score_unscored(conn, Settings(), matched=matched)
    row = conn.execute("SELECT id, grp FROM jobs").fetchone()
    assert row["grp"] == "match" and matched == [row["id"]]
