"""Cron scheduler. Each pass runs as a child process so a hung scrape cannot freeze the web page."""
import logging
import subprocess
import sys
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from jobscout._shared import db, settings as settings_mod
from jobscout.app import runner

log = logging.getLogger(__name__)

JOB_ID = "run"
_scheduler = None


def run_child(timeout_min, args=()):
    """Run the runner subprocess with `args`; on timeout mark the stale `running` run as error."""
    try:
        subprocess.run(
            [sys.executable, "-m", "jobscout.app.runner", *args], timeout=timeout_min * 60
        )
    except subprocess.TimeoutExpired:
        log.error("runner timed out after %s min", timeout_min)
        conn = db.connect()
        try:
            runner.fail_running(conn, f"timed out after {timeout_min} min")
        finally:
            conn.close()


def _job():
    conn = db.connect()
    try:
        timeout = settings_mod.load_settings(conn).schedule.run_timeout_min
    finally:
        conn.close()
    run_child(timeout)


def _trigger(settings):
    sched = settings.schedule
    return CronTrigger.from_crontab(sched.cron, timezone=ZoneInfo(sched.timezone))


def start():
    global _scheduler
    conn = db.connect()
    try:
        settings = settings_mod.load_settings(conn)
    finally:
        conn.close()
    _scheduler = BackgroundScheduler()
    try:
        _add_job(settings)
    except Exception:  # a bad stored cron must not stop the app
        log.exception("invalid schedule, starting without a job")
    _scheduler.start()


def _add_job(settings):
    _scheduler.add_job(
        _job, _trigger(settings), id=JOB_ID, max_instances=1, coalesce=True,
        replace_existing=True,
    )


def reschedule(settings):
    if _scheduler is None:
        return
    _add_job(settings)


def shutdown():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
