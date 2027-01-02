"""One collect-and-filter pass. Run as `python -m jobscout.app.runner`."""
import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from jobscout.s04_notify import telegram
from jobscout.s02_score import decide, score
from jobscout.s01_collect import closed, filters, normalize
from jobscout._shared import db, settings as settings_mod

log = logging.getLogger(__name__)

MAX_SCORED_PER_RUN = 300

JOB_COLUMNS = [
    "source", "source_id", "url", "apply_url", "title", "company", "location_text",
    "state", "city", "remote_type", "salary_min", "salary_max", "salary_interval",
    "salary_source", "description", "posted_at",
]


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def active_run(conn, timeout_min):
    """Return the `running` runs row started less than timeout_min ago, or None."""
    cutoff = _iso(_now() - timedelta(minutes=timeout_min))
    return conn.execute(
        "SELECT * FROM runs WHERE status='running' AND started_at > ? "
        "ORDER BY id DESC LIMIT 1",
        (cutoff,),
    ).fetchone()


def fail_running(conn, message):
    """Mark every `running` run as error (used after a timeout or a crash)."""
    summary = json.dumps({"errors": [message]})
    conn.execute(
        "UPDATE runs SET status='error', finished_at=?, summary_json=? WHERE status='running'",
        (_iso(_now()), summary),
    )
    conn.commit()


def _disabled_reason(name, settings):
    """Why a source can't run, or "" when it can."""
    src = settings.sources
    if name == "usajobs":
        if not src.usajobs:
            return "sources.usajobs is false"
        if not os.environ.get("USAJOBS_API_KEY"):
            return "USAJOBS_API_KEY is not set"
    elif name == "ats_boards":
        if not src.ats_boards.enabled:
            return "sources.ats_boards.enabled is false"
        boards = src.ats_boards
        if not (boards.greenhouse or boards.ashby or boards.lever or boards.smartrecruiters):
            return "no companies in sources.ats_boards"
    elif name == "adzuna":
        if not src.adzuna.enabled:
            return "sources.adzuna.enabled is false"
        if not (os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY")):
            return "ADZUNA_APP_ID or ADZUNA_APP_KEY is not set"
    elif name == "linkedin_main":
        if not settings.linkedin.enabled:
            return "linkedin.enabled is false"
        if not (os.environ.get("LINKEDIN_MAIN_EMAIL") and os.environ.get("LINKEDIN_MAIN_PASSWORD")):
            return "LINKEDIN_MAIN_EMAIL or LINKEDIN_MAIN_PASSWORD is not set"
    elif name != "jobspy" and not getattr(src, name).enabled:
        return f"sources.{name}.enabled is false"
    return ""


def source_status(settings):
    """(name, reason) for every source; reason is "" when it can run."""
    return [(name, _disabled_reason(name, settings)) for name in settings_mod.SOURCE_NAMES]


def source_list(settings):
    """The runnable sources as (name, collect function) pairs (linkedin_main has its own path)."""
    from jobscout.s01_collect.sources import (
        adzuna, ats_boards, edjoin, higheredjobs, himalayas, jobspy_src, neogov, remoteok,
        usajobs, weworkremotely,
    )

    modules = {
        "jobspy": jobspy_src, "usajobs": usajobs, "neogov": neogov, "edjoin": edjoin,
        "higheredjobs": higheredjobs, "ats_boards": ats_boards, "adzuna": adzuna,
        "weworkremotely": weworkremotely, "himalayas": himalayas, "remoteok": remoteok,
    }
    return [
        (name, modules[name].collect)
        for name, reason in source_status(settings)
        if reason == "" and name != "linkedin_main"
    ]


def collect(settings, errors, only=None):
    """Collect from every source, or only the one named `only`.

    A failing source is recorded in errors, not raised."""
    jobs = []
    for name, fn in source_list(settings):
        if only is not None and name != only:
            continue
        try:
            found = fn(settings.for_source(name))
            for job in found:
                job["_collector"] = name
            jobs.extend(found)
        except Exception as e:  # one broken source must not stop the run
            log.exception("source %s failed", name)
            errors.append(f"{name}: {e}")
    return jobs


def collect_linkedin(conn, settings, errors, info):
    """Main-account LinkedIn jobs ([] unless enabled); a failure is recorded, not raised."""
    from jobscout.s01_collect.sources import linkedin

    try:
        jobs = linkedin.collect_main(conn, settings, info)
        for problem in info.pop("problems", []):
            errors.append(f"linkedin_main: {problem}")
        for job in jobs:
            job["_collector"] = "linkedin_main"
        return jobs
    except Exception as e:
        log.exception("source linkedin_main failed")
        errors.append(f"linkedin_main: {e}")
        return []


def run(conn, settings, jobs, errors=None):
    """Dedupe, filter and insert already-collected jobs. Returns the summary dict."""
    errors = list(errors or [])
    seen = {r["dedup_key"] for r in conn.execute("SELECT dedup_key FROM jobs")}
    summary = {"collected": len(jobs), "new": 0, "kept": 0, "dropped": {}, "errors": errors}
    now = _iso(_now())
    for job in jobs:
        key = normalize.dedup_key(
            job.get("company"), job.get("title"), job.get("city"), job.get("state")
        )
        if key in seen:
            conn.execute("UPDATE jobs SET last_seen=? WHERE dedup_key=?", (now, key))
            conn.execute(
                "UPDATE jobs SET closed_at=NULL, closed_reason=NULL, close_strikes=0 "
                "WHERE dedup_key=? AND closed_reason LIKE ?",
                (key, closed.AGE_PREFIX + "%"),
            )
            continue
        seen.add(key)
        summary["new"] += 1
        keep, reason = filters.apply(job, settings.for_source(job.get("_collector")), conn)
        if not keep:
            summary["dropped"][reason] = summary["dropped"].get(reason, 0) + 1
            continue
        unclear = job.get("remote_type") == "unclear"
        review_reason = "location wording" if unclear else job.get("_review_reason")
        row = {c: job.get(c) for c in JOB_COLUMNS}
        row.update(
            dedup_key=key,
            collector=job.get("_collector"),
            first_seen=now,
            last_seen=now,
            status="new",
            grp="review" if review_reason else "unscored",
            review_reason=review_reason,
            top_applicant=1 if job.get("_top_applicant") else None,
        )
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        conn.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks})", list(row.values()))
        summary["kept"] += 1
    conn.commit()
    return summary


def _score_rows(
    conn, settings, rows, matched=None, keep_on_fail=False, deadline=None, use_ai=None
):
    """Score each row and store the result. Returns (scored, failed, stopped).

    With keep_on_fail, a row whose model call failed is left as it was and counted in failed.
    `stopped` is True when the monotonic `deadline` passed before all rows were done.
    `use_ai` defaults to settings.ai_enabled; when off, no model is called, the group comes
    from code only, and decision_json and llm_note are left as they are.
    A job with a verdict keeps its group and review reason in both modes.
    If `matched` is a list, the ids of jobs that became `match` from another group are appended."""
    use_ai = settings.ai_enabled if use_ai is None else use_ai
    scored = failed = 0
    for row in rows:
        if deadline is not None and time.monotonic() >= deadline:
            return scored, failed, True
        job = dict(row)
        code = score.code_score(job, settings)
        if use_ai:
            call = {}
            decision = decide.run(job, code, settings, trace=call)
            if decision is None and keep_on_fail:
                failed += 1
                continue
            grp, reason, steps = score.trace_group(code, decision, settings)
            if job.get("verdict"):
                grp, reason = job["grp"], job["review_reason"]
            conn.execute(
                "UPDATE jobs SET grp=?, review_reason=?, score_json=?, decision_json=?, "
                "trace_json=? WHERE id=?",
                (
                    grp, reason, json.dumps(code),
                    None if decision is None else json.dumps(decision),
                    score.trace_json(steps, call), job["id"],
                ),
            )
        else:
            grp, reason, steps = score.trace_group_code(code, settings, job.get("title"))
            if job.get("verdict"):
                grp, reason = job["grp"], job["review_reason"]
            conn.execute(
                "UPDATE jobs SET grp=?, review_reason=?, score_json=?, trace_json=? "
                "WHERE id=?",
                (
                    grp, reason, json.dumps(code),
                    score.trace_json(steps, None, mode="code"), job["id"],
                ),
            )
        conn.commit()
        if grp != "unscored":
            scored += 1
        if grp == "match" and job["grp"] != "match" and matched is not None:
            matched.append(job["id"])
    return scored, failed, False


def _count_unscored(conn):
    return conn.execute("SELECT COUNT(*) FROM jobs WHERE grp='unscored' AND closed_at IS NULL"
    ).fetchone()[0]


def score_unscored(conn, settings, limit=MAX_SCORED_PER_RUN, matched=None):
    """Score up to `limit` unscored jobs. Returns (scored, unscored_left).

    If `matched` is a list, the ids of jobs that became `match` are appended to it."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE grp='unscored' AND closed_at IS NULL ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    scored, _, _ = _score_rows(conn, settings, rows, matched)
    return scored, _count_unscored(conn)


def score_all_unscored(conn, settings, deadline, matched):
    """Score unscored jobs in batches until none are left or the deadline passes.

    Returns (scored, unscored_left). Stops when a batch scores nothing (every call failed)."""
    total = 0
    while True:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE grp='unscored' AND closed_at IS NULL "
            "ORDER BY id LIMIT ?",
            (MAX_SCORED_PER_RUN,),
        ).fetchall()
        scored, _, stopped = _score_rows(conn, settings, rows, matched, deadline=deadline)
        total += scored
        left = _count_unscored(conn)
        if left == 0 or stopped or scored == 0:
            return total, left


def rescore(conn, settings, deadline, matched):
    """Rescore every scored job except applied, rejected and jobs with a verdict.
    Returns (scored, failed, left).

    A failed model call leaves the row as it was. `left` counts jobs not reached by the deadline."""
    ids = [
        r[0] for r in conn.execute(
            "SELECT id FROM jobs WHERE (score_json IS NOT NULL OR grp='unscored') "
            "AND status NOT IN ('applied','rejected') AND verdict IS NULL "
            "AND closed_at IS NULL ORDER BY id"
        )
    ]
    scored = failed = 0
    for i, job_id in enumerate(ids):
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            continue
        s, f, stopped = _score_rows(
            conn, settings, [row], matched, keep_on_fail=True, deadline=deadline
        )
        scored += s
        failed += f
        if stopped:
            return scored, failed, len(ids) - i
    return scored, failed, 0


def score_selected(conn, settings, ids, use_ai):
    """Score the chosen jobs, applied and rejected ones included. Returns (scored, failed).

    A failed model call leaves the row as it was. Nothing is sent to Telegram."""
    ids = list(ids)
    rows = conn.execute(
        f"SELECT * FROM jobs WHERE id IN ({', '.join('?' for _ in ids)}) ORDER BY id", ids
    ).fetchall()
    scored, failed, _ = _score_rows(conn, settings, rows, keep_on_fail=True, use_ai=use_ai)
    return scored, failed


def _parse_args(argv):
    parser = argparse.ArgumentParser(prog="jobscout.app.runner")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--source", choices=settings_mod.SOURCE_NAMES)
    group.add_argument("--score", choices=["unscored", "all"])
    group.add_argument("--close", action="store_true")
    return parser.parse_args(argv or [])  # None means no arguments, never sys.argv


def main(argv=None):
    args = _parse_args(argv)
    conn = db.connect()
    try:
        settings = settings_mod.load_settings(conn)
        if active_run(conn, settings.schedule.run_timeout_min):
            log.info("a run is already in progress")
            return 0
        cur = conn.execute(
            "INSERT INTO runs (started_at, status) VALUES (?, 'running')", (_iso(_now()),)
        )
        conn.commit()
        run_id = cur.lastrowid
        errors = []
        name = args.source
        reason = dict(source_status(settings))[name] if name else ""
        if reason:
            summary = {
                "mode": "source", "source": name, "collected": 0, "new": 0, "kept": 0,
                "dropped": {}, "errors": [f"{name} is disabled: {reason}"],
            }
        elif name:
            try:
                from jobscout.s01_collect.sources import linkedin

                if name == "linkedin_main":
                    info = {}
                    jobs = collect_linkedin(conn, settings, errors, info)
                    errors.extend(linkedin.account_problems(conn, settings))
                else:
                    jobs = collect(settings, errors, only=name)
                summary = run(conn, settings, jobs, errors)
                summary.update(mode="source", source=name)
            except Exception as e:
                log.exception("run failed")
                errors.append(str(e))
                summary = {
                    "mode": "source", "source": name, "collected": 0, "new": 0, "kept": 0,
                    "dropped": {}, "errors": errors,
                }
        elif args.close:
            try:
                summary = {"mode": "close", **closed.sweep(conn, settings), "errors": errors}
            except Exception as e:
                log.exception("closing failed")
                errors.append(f"closing: {e}")
                summary = {"mode": "close", "errors": errors}
        elif args.score:
            deadline = time.monotonic() + max(60, settings.schedule.run_timeout_min * 60 - 120)
            matched = []
            try:
                if args.score == "unscored":
                    scored, left = score_all_unscored(conn, settings, deadline, matched)
                    summary = {
                        "mode": "score", "scored": scored, "unscored_left": left,
                        "new_matches": matched, "errors": errors,
                    }
                else:
                    scored, failed, left = rescore(conn, settings, deadline, matched)
                    summary = {
                        "mode": "rescore", "scored": scored, "failed": failed, "left": left,
                        "new_matches": matched, "errors": errors,
                    }
            except Exception as e:
                log.exception("run failed")
                errors.append(str(e))
                summary = {"mode": "score" if args.score == "unscored" else "rescore",
                           "new_matches": matched, "errors": errors}
        else:
            try:
                from jobscout.s01_collect.sources import linkedin

                linkedin.run_lookups(conn, settings)
            except Exception as e:
                log.exception("linkedin lookups failed")
                errors.append(f"linkedin_lookups: {e}")
            try:
                info = {}
                jobs = collect(settings, errors)
                jobs.extend(collect_linkedin(conn, settings, errors, info))
                errors.extend(linkedin.account_problems(conn, settings))
                summary = run(conn, settings, jobs, errors)
                summary["mode"] = "full"
                matched = []
                try:
                    summary["scored"], summary["unscored_left"] = score_unscored(
                        conn, settings, matched=matched
                    )
                finally:
                    summary["new_matches"] = matched
                try:
                    summary["closing"] = closed.sweep(conn, settings)
                except Exception as e:
                    log.exception("closing failed")
                    summary["errors"].append(f"closing: {e}")
            except Exception as e:
                log.exception("run failed")
                errors.append(str(e))
                summary = {
                    "mode": "full", "collected": 0, "new": 0, "kept": 0, "dropped": {},
                    "errors": errors, "scored": 0, "unscored_left": 0,
                }
        status = "error" if summary["errors"] else "ok"
        conn.execute(
            "UPDATE runs SET status=?, finished_at=?, summary_json=? WHERE id=?",
            (status, _iso(_now()), json.dumps(summary), run_id),
        )
        conn.commit()
        telegram.send_run_summary(conn, run_id)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main(sys.argv[1:]))
