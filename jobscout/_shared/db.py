import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def _migrate(conn):
    """Add columns that older databases lack. Runs on every connect; a no-op once done."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "collector" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN collector TEXT")
        conn.execute(
            "UPDATE jobs SET collector = CASE WHEN source IN "
            "('usajobs','neogov','edjoin','higheredjobs','linkedin_main') "
            "THEN source ELSE 'jobspy' END WHERE collector IS NULL"
        )
    for col in ("trace_json", "verdict", "verdict_reason", "verdict_at"):
        if col not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    if "top_applicant" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN top_applicant INTEGER")
    if "last_seen" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN last_seen TEXT")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute("UPDATE jobs SET last_seen=? WHERE last_seen IS NULL", (now,))
    for col in ("closed_at", "closed_reason", "checked_at"):
        if col not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    for col in ("close_strikes", "keep_open"):
        if col not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} INTEGER DEFAULT 0")
    conn.commit()


def connect(path=None):
    path = path or os.environ.get("JOBSCOUT_DB", "/data/jobscout.db")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA.read_text())
    _migrate(conn)
    return conn
