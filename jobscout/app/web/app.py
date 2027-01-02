import copy
import html
import json
import logging
import os
import re
import secrets
import subprocess
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response,
)
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobscout.app import runner, scheduler
from jobscout.s03_tailor import factcheck, render, tailor
from jobscout.s04_notify import telegram
from jobscout.s02_score import analyze, decide, score, tester
from jobscout._shared import db, settings
from jobscout.s01_collect import normalize
from jobscout.s01_collect.sources import linkedin

log = logging.getLogger(__name__)

templates = Jinja2Templates(directory=Path(__file__).with_name("templates"))
# base.html calls this on every page; it returns [] when the DB is unavailable.
templates.env.globals["linkedin_banner"] = linkedin.banner


def _ai_on():
    """Whether AI is on, for the nav and pages; True when settings can't be read."""
    try:
        conn = db.connect()
        try:
            return settings.load_settings(conn).ai_enabled
        finally:
            conn.close()
    except Exception:
        log.exception("could not read ai_enabled")
        return True


templates.env.globals["ai_on"] = _ai_on


def auth_off():
    """True only when JOBSCOUT_NO_AUTH is exactly "1" (testing only)."""
    return os.environ.get("JOBSCOUT_NO_AUTH") == "1"


templates.env.globals["auth_off"] = auth_off

basic = HTTPBasic(auto_error=False)


def require_auth(creds: HTTPBasicCredentials | None = Depends(basic)):
    if auth_off():
        return
    password = os.environ.get("APP_PASSWORD", "")
    given = creds.password if creds else ""
    if not password or not secrets.compare_digest(
        given.encode(), password.encode()
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Basic"},
        )


@asynccontextmanager
async def lifespan(app):
    if auth_off():
        log.warning("JOBSCOUT_NO_AUTH=1: web login is off")
    started = os.environ.get("JOBSCOUT_NO_SCHEDULER") != "1"
    stop = threading.Event()
    poller = None
    if started:
        scheduler.start()
        if telegram.enabled():
            poller = threading.Thread(
                target=telegram.poll_forever, args=(stop,), daemon=True
            )
            poller.start()
    yield
    stop.set()
    if started:
        scheduler.shutdown()


app = FastAPI(lifespan=lifespan)
protected = APIRouter(dependencies=[Depends(require_auth)])

GROUPS = ["match", "reach", "review", "unscored", "skip"]
STATUSES = [
    "new", "shortlisted", "tailored", "applied", "interview", "rejected", "ghosted", "skipped",
]

MAX_AI_SELECTED = 20

_run_lock = threading.Lock()
_run_thread = None


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


def _fit(row):
    try:
        data = json.loads(row["score_json"] or "null")
    except ValueError:
        return None
    if isinstance(data, dict):
        for key in ("fit", "score"):
            if isinstance(data.get(key), (int, float)):
                return float(data[key])
    return None


def _pay(row):
    """Annualized max pay, or None when unknown (missing or Glassdoor-estimated)."""
    if row["salary_source"] == "estimated":
        return None
    return normalize.annual_pay(
        row["salary_min"], row["salary_max"], row["salary_interval"]
    )[1]


def _parse_dt(value):
    """A UTC datetime from an ISO string, or None when missing or unparseable."""
    try:
        dt = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _posted(posted_at, first_seen, now=None):
    """(label, hover title, sort key) for the Posted column."""
    now = now or datetime.now(timezone.utc)
    for value, fmt, title in (
        (posted_at, "{}", "Posted {}"),
        (first_seen, "~{} (first seen)",
         "First seen {}; the source gives no posted date"),
    ):
        dt = _parse_dt(value)
        if dt is None:
            continue
        days = max((now.date() - dt.date()).days, 0)
        age = "today" if days == 0 else f"{days}d ago"
        return (
            fmt.format(age), title.format(value), dt.strftime("%Y-%m-%dT%H:%M:%S"),
        )
    return ("", "", "")


def _view(row):
    pay = _pay(row)
    url = row["url"] or ""
    apply_url = row["apply_url"] or ""
    source = row["source"] or ""
    collector = row["collector"] or ""
    posted_label, posted_title, posted_sort = _posted(row["posted_at"], row["first_seen"])
    return {
        "id": row["id"],
        "title": row["title"],
        "company": row["company"],
        "location": row["location_text"],
        "remote_type": row["remote_type"],
        "pay": f"${pay:,.0f}" if pay is not None else "unknown",
        "pay_sort": str(pay) if pay is not None else "",
        "source": source,
        "collector": collector,
        "source_label": source if source == collector or not collector else f"{source} · {collector}",
        "posted_label": posted_label,
        "posted_title": posted_title,
        "posted_sort": posted_sort,
        "status": row["status"],
        "top_applicant": bool(row["top_applicant"]),
        "url": url if url.startswith(("http://", "https://")) else "",
        "apply_url": apply_url if apply_url.startswith(("http://", "https://")) else "",
        "statuses": STATUSES,
        "closed_at": row["closed_at"],
        "closed_reason": row["closed_reason"],
    }


def _sort_key(row, whitelist):
    fit = _fit(row)
    return (
        0 if (row["company"] or "").strip().lower() in whitelist else 1,
        -(fit if fit is not None else float("-inf")),
        0 if _pay(row) is not None else 1,
        # newest first_seen first: invert the ISO string character by character
        [-ord(c) for c in (row["first_seen"] or "")],
    )


def _last_run(conn):
    row = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    try:
        summary = json.loads(row["summary_json"] or "null")
    except ValueError:
        summary = None
    return {
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "status": row["status"],
        "summary": summary,
    }


@protected.get("/", response_class=HTMLResponse)
def index(
    request: Request, grp: str | None = None, source: str | None = None,
    scored: int | None = None, failed: int = 0,
):
    conn = db.connect()
    try:
        cfg = settings.load_settings(conn)
        collectors = [
            (r["collector"], r["n"])
            for r in conn.execute(
                "SELECT collector, COUNT(*) AS n FROM jobs WHERE collector IS NOT NULL "
                "GROUP BY collector ORDER BY collector"
            )
        ]
        if source not in [name for name, _ in collectors]:
            source = None
        where, args = ("AND collector=? ", (source,)) if source else ("", ())
        counts = {
            r["grp"]: r["n"]
            for r in conn.execute(
                f"SELECT grp, COUNT(*) AS n FROM jobs WHERE closed_at IS NULL {where}"
                "GROUP BY grp", args
            )
        }
        closed_count = conn.execute(
            f"SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL {where}", args
        ).fetchone()[0]
        if grp == "closed":
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE closed_at IS NOT NULL {where}", args
            ).fetchall()
        else:
            if grp not in GROUPS:
                grp = "match" if counts.get("match") else "unscored"
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE closed_at IS NULL AND grp=? {where}",
                (grp, *args),
            ).fetchall()
        whitelist = {c.strip().lower() for c in cfg.companies.whitelist}
        rows.sort(key=lambda r: _sort_key(r, whitelist))
        last_run = _last_run(conn)
        sources = runner.source_status(cfg)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "jobs.html",
        {
            "sources": sources,
            "groups": GROUPS,
            "counts": counts,
            "closed_count": closed_count,
            "grp": grp,
            "source": source,
            "collectors": collectors,
            "jobs": [_view(r) for r in rows],
            "last_run": last_run,
            "scored": scored,
            "failed": failed,
        },
    )


@protected.post("/jobs/score-selected")
def score_selected(
    ids: list[int] = Form([]), mode: str = Form(""), grp: str = Form("")
):
    if mode not in ("code", "ai"):
        raise HTTPException(status_code=400, detail="invalid mode")
    if not ids:
        raise HTTPException(status_code=400, detail="no jobs selected")
    conn = db.connect()
    try:
        cfg = settings.load_settings(conn)
        if mode == "ai":
            if not cfg.ai_enabled:
                raise HTTPException(status_code=403, detail="AI is off")
            if len(ids) > MAX_AI_SELECTED:
                raise HTTPException(
                    status_code=400,
                    detail=f"at most {MAX_AI_SELECTED} jobs at a time with AI",
                )
        scored, failed = runner.score_selected(conn, cfg, ids, mode == "ai")
    finally:
        conn.close()
    query = (f"grp={grp}&" if grp in GROUPS else "") + f"scored={scored}&failed={failed}"
    return RedirectResponse(f"/?{query}", status_code=303)


@protected.post("/jobs/{job_id}/status", response_class=HTMLResponse)
def job_status(request: Request, job_id: int, status: str = Form("")):
    if status not in STATUSES:
        raise HTTPException(status_code=400, detail="invalid status")
    conn = db.connect()
    try:
        cur = conn.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="no such job")
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if status == "shortlisted":
            try:
                linkedin.queue_lookup(conn, job_id)
            except Exception:
                log.exception("queue_lookup failed for job %s", job_id)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_job_row.html", {"j": _view(row)})


def _loads(text):
    try:
        return json.loads(text or "null")
    except ValueError:
        return None


def _pretty_call(call):
    if not call:
        return None
    raw = call.get("raw")
    messages = call.get("messages") or []
    return {
        **call,
        "questions_text": json.dumps(call.get("questions"), indent=2),
        "raw_text": raw if isinstance(raw, str) else json.dumps(raw, indent=2),
        "messages_text": "\n\n".join(
            "[" + m.get("role", "") + "]\n" + m.get("content", "") for m in messages
        )
        if call.get("kind") == "escalation"
        else "",
    }


def _trace(row):
    """The scoring trace for the detail page, or None when the job has no score."""
    stored = _loads(row["trace_json"])
    code = _loads(row["score_json"])
    decision = _loads(row["decision_json"])
    trace = None
    if stored:
        trace = {
            "steps": stored["steps"],
            "call": _pretty_call(stored.get("call")),
            "scored_at": stored.get("scored_at"),
            "recomputed": False,
            "mode": stored.get("mode", "ai"),
        }
    if not code:
        return trace
    try:
        conn = db.connect()
        try:
            cfg = settings.load_settings(conn)
        finally:
            conn.close()
        if trace is None:
            trace = {
                "steps": score.trace_group(code, decision, cfg)[2],
                "call": None,
                "scored_at": None,
                "recomputed": True,
                "mode": "ai",
            }
        if trace["mode"] == "code":
            trace["other"] = (
                "AI rules give " + score.trace_group(code, decision, cfg)[0]
                if decision
                else "not scored by AI yet"
            )
        else:
            grp = score.trace_group_code(code, cfg, row["title"])[0]
            trace["other"] = f"code only gives {grp}"
    except Exception:
        log.exception("trace failed for job %s", row["id"])
        if trace and trace["recomputed"]:
            trace = None
    return trace


def _detail(request, row, error=None):
    view = _view(row)
    view["description"] = row["description"] or ""
    view["grp"] = row["grp"]
    view["review_reason"] = row["review_reason"]
    view["llm_note"] = row["llm_note"]
    view["verdict"] = row["verdict"]
    view["verdict_reason"] = row["verdict_reason"]
    view["verdict_at"] = row["verdict_at"]
    return templates.TemplateResponse(
        request,
        "job_detail.html",
        {
            "j": view,
            "code": _loads(row["score_json"]),
            "decision": _loads(row["decision_json"]),
            "trace": _trace(row),
            "error": error,
        },
        status_code=502 if error else 200,
    )


@protected.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: int):
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="no such job")
    return _detail(request, row)


@protected.post("/jobs/{job_id}/ask", response_class=HTMLResponse)
def job_ask(request: Request, job_id: int):
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such job")
        cfg = settings.load_settings(conn)
        if not cfg.ai_enabled:
            raise HTTPException(status_code=403, detail="AI is off")
        job = dict(row)
        code = _loads(row["score_json"]) or score.code_score(job, cfg)
        call = {}
        try:
            decision, note = decide.escalate(job, code, cfg, trace=call)
        except decide.EscalationError as e:
            return _detail(request, row, error=str(e))
        grp, reason, steps = score.trace_group(code, decision, cfg)
        if row["verdict"]:
            grp, reason = row["grp"], row["review_reason"]
        conn.execute(
            "UPDATE jobs SET grp=?, review_reason=?, score_json=?, decision_json=?, "
            "llm_note=?, trace_json=? WHERE id=?",
            (
                grp, reason, json.dumps(code), json.dumps(decision), note,
                score.trace_json(steps, call), job_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@protected.post("/jobs/{job_id}/verdict")
def job_verdict(job_id: int, verdict: str = Form(""), reason: str = Form("")):
    if verdict not in ("reject", "match"):
        raise HTTPException(status_code=400, detail="invalid verdict")
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="a reason is required")
    conn = db.connect()
    try:
        row = conn.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such job")
        conn.execute(
            "UPDATE jobs SET verdict=?, verdict_reason=?, verdict_at=?, grp=?, "
            "review_reason=NULL WHERE id=?",
            (
                verdict, reason, datetime.now(timezone.utc).isoformat(),
                "skip" if verdict == "reject" else "match", job_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@protected.post("/jobs/{job_id}/reopen")
def job_reopen(job_id: int):
    conn = db.connect()
    try:
        cur = conn.execute(
            "UPDATE jobs SET closed_at=NULL, closed_reason=NULL, close_strikes=0, "
            "keep_open=1 WHERE id=?",
            (job_id,),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="no such job")
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@protected.post("/jobs/{job_id}/verdict/clear")
def job_verdict_clear(job_id: int):
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such job")
        cfg = settings.load_settings(conn)
        code = _loads(row["score_json"])
        if code:
            grp, reason, _ = score.trace_group(code, _loads(row["decision_json"]), cfg)
        else:
            grp, reason = "unscored", None
        conn.execute(
            "UPDATE jobs SET verdict=NULL, verdict_reason=NULL, verdict_at=NULL, "
            "grp=?, review_reason=? WHERE id=?",
            (grp, reason, job_id),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


def _tailor_base(conn, job_id):
    """(job row, profile, settings, code-picked resume) for a job, or a 404."""
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such job")
    cfg = settings.load_settings(conn)
    profile = settings.load_profile(conn)
    code = _loads(row["score_json"]) or score.code_score(dict(row), cfg)
    return row, profile, cfg, tailor.select(profile, code, cfg)


def _final_resume(resume, draft):
    """The code-picked resume with the rewritten summary and bullets swapped in by id."""
    out = copy.deepcopy(resume)
    out["summary"] = draft["summary"]
    texts = {b["id"]: b["text"] for b in draft["bullets"]}
    for role in out["roles"]:
        for b in role["bullets"]:
            b["text"] = texts.get(b["id"], b["text"])
    return out


def _tailor_page(request, conn, job_id, tid=None, error=None, status=200):
    row, profile, cfg, resume = _tailor_base(conn, job_id)
    ctx = {
        "j": _view(row), "resume": resume, "error": error, "tid": None, "draft": None,
        "diff_html": "", "problems": [], "approved": False, "answers": profile.answers,
    }
    if tid is not None:
        t = conn.execute(
            "SELECT * FROM tailorings WHERE id=? AND job_id=?", (tid, job_id)
        ).fetchone()
        if t is None:
            raise HTTPException(status_code=404, detail="no such tailoring")
        draft = _loads(t["draft_json"]) or {}
        ctx.update(tid=tid, approved=bool(t["approved"]), diff_html=t["diff_html"] or "")
        ctx["cover_letter"] = draft.get("cover_letter")
        if t["approved"]:
            ctx["pdf"] = bool(t["pdf_path"])
        else:
            ctx["draft"] = draft
            ctx["problems"] = factcheck.check(draft, resume, profile, cfg)
    return templates.TemplateResponse(request, "tailor.html", ctx, status_code=status)


@protected.get("/jobs/{job_id}/tailor", response_class=HTMLResponse)
def tailor_get(request: Request, job_id: int, tid: int | None = None):
    conn = db.connect()
    try:
        return _tailor_page(request, conn, job_id, tid)
    finally:
        conn.close()


@protected.post("/jobs/{job_id}/rewrite", response_class=HTMLResponse)
def tailor_rewrite(request: Request, job_id: int, cover_letter: str = Form("")):
    conn = db.connect()
    try:
        row, profile, cfg, resume = _tailor_base(conn, job_id)
        if not cfg.ai_enabled:
            return _tailor_page(
                request, conn, job_id,
                error="AI is off: use Approve as is (no LLM), or turn AI on", status=403,
            )
        try:
            draft = tailor.rewrite(
                dict(row), resume, profile, cfg, bool(cover_letter), conn=conn
            )
        except tailor.TailorError as e:
            return _tailor_page(request, conn, job_id, error=str(e), status=502)
    finally:
        conn.close()
    return RedirectResponse(
        f"/jobs/{job_id}/tailor?tid={draft['tailoring_id']}", status_code=303
    )


def _render_failed(request, conn, job_id, tid, e):
    log.error("render failed: %s", e)
    return _tailor_page(
        request, conn, job_id, tid=tid, error=f"PDF render failed: {e}", status=502
    )


@protected.post("/tailorings/{tailoring_id}/approve", response_class=HTMLResponse)
def tailor_approve(request: Request, tailoring_id: int):
    conn = db.connect()
    try:
        t = conn.execute(
            "SELECT * FROM tailorings WHERE id=?", (tailoring_id,)
        ).fetchone()
        if t is None:
            raise HTTPException(status_code=404, detail="no such tailoring")
        job_id = t["job_id"]
        row, profile, cfg, resume = _tailor_base(conn, job_id)
        draft = _loads(t["draft_json"])
        if not isinstance(draft, dict) or "bullets" not in draft:
            raise HTTPException(status_code=400, detail="not a rewrite draft")
        problems = factcheck.check(draft, resume, profile, cfg)
        if problems:
            raise HTTPException(
                status_code=400, detail="fact check failed: " + "; ".join(problems)
            )
        try:
            path = render.pdf(_final_resume(resume, draft), dict(row))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
            return _render_failed(request, conn, job_id, tailoring_id, e)
        conn.execute(
            "UPDATE tailorings SET approved=1, pdf_path=? WHERE id=?", (path, tailoring_id)
        )
        conn.execute("UPDATE jobs SET status='tailored' WHERE id=?", (job_id,))
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}/tailor?tid={tailoring_id}", status_code=303)


@protected.post("/jobs/{job_id}/approve-plain", response_class=HTMLResponse)
def tailor_approve_plain(request: Request, job_id: int):
    conn = db.connect()
    try:
        row, _, _, resume = _tailor_base(conn, job_id)
        try:
            path = render.pdf(resume, dict(row))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
            return _render_failed(request, conn, job_id, None, e)
        cur = conn.execute(
            "INSERT INTO tailorings(job_id, created_at, draft_json, diff_html, approved, "
            "pdf_path) VALUES(?, ?, ?, '', 1, ?)",
            (
                job_id,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                json.dumps(resume),
                path,
            ),
        )
        conn.execute("UPDATE jobs SET status='tailored' WHERE id=?", (job_id,))
        conn.commit()
        tid = cur.lastrowid
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}/tailor?tid={tid}", status_code=303)


@protected.get("/files/{tailoring_id}")
def tailor_file(tailoring_id: int):
    conn = db.connect()
    try:
        t = conn.execute(
            "SELECT pdf_path FROM tailorings WHERE id=?", (tailoring_id,)
        ).fetchone()
    finally:
        conn.close()
    if t is None or not t["pdf_path"]:
        raise HTTPException(status_code=404, detail="no file")
    path = Path(t["pdf_path"]).resolve()
    if not path.is_file() or not path.is_relative_to(render.output_dir().resolve()):
        raise HTTPException(status_code=404, detail="no file")
    return FileResponse(path, media_type="application/pdf", filename=path.name)


def _start_run(args):
    global _run_thread
    conn = db.connect()
    try:
        timeout = settings.load_settings(conn).schedule.run_timeout_min
        busy = runner.active_run(conn, timeout) is not None
    finally:
        conn.close()
    with _run_lock:
        if busy or (_run_thread is not None and _run_thread.is_alive()):
            return "<span>A run is already in progress.</span>"
        _run_thread = threading.Thread(
            target=scheduler.run_child, args=(timeout, args), daemon=True
        )
        _run_thread.start()
    return "<span>Run started. Reload this page in a few minutes.</span>"


@protected.post("/run", response_class=HTMLResponse)
def run_now():
    return _start_run(())


@protected.post("/run/source/{name}", response_class=HTMLResponse)
def run_source(name: str):
    if name not in settings.SOURCE_NAMES:
        raise HTTPException(status_code=404, detail="no such source")
    conn = db.connect()
    try:
        reason = dict(runner.source_status(settings.load_settings(conn)))[name]
    finally:
        conn.close()
    if reason:
        return f"<span>{html.escape(name)} is disabled: {html.escape(reason)}</span>"
    return _start_run(("--source", name))


@protected.post("/run/score", response_class=HTMLResponse)
def run_score():
    return _start_run(("--score", "unscored"))


@protected.post("/run/rescore", response_class=HTMLResponse)
def run_rescore():
    return _start_run(("--score", "all"))


@protected.post("/run/close", response_class=HTMLResponse)
def run_close():
    return _start_run(("--close",))


def editor(request, title, action, text, errors=(), saved=False, env=None):
    return templates.TemplateResponse(
        request,
        "yaml_editor.html",
        {
            "title": title,
            "action": action,
            "text": text,
            "errors": list(errors),
            "saved": saved,
            "env": env,
        },
    )


@protected.get("/settings", response_class=HTMLResponse)
def settings_get(request: Request):
    conn = db.connect()
    try:
        text = settings.settings_text(conn)
    finally:
        conn.close()
    return editor(request, "Settings", "/settings", text, env=settings.env_status())


@protected.post("/settings", response_class=HTMLResponse)
def settings_post(request: Request, text: str = Form("")):
    conn = db.connect()
    try:
        errors = settings.save_settings(conn, text)
        if not errors:
            try:
                scheduler.reschedule(settings.load_settings(conn))
            except Exception as e:  # e.g. a bad cron string
                log.exception("reschedule failed")
                errors = [f"schedule: {e}"]
    finally:
        conn.close()
    return editor(
        request, "Settings", "/settings", text, errors, saved=not errors,
        env=settings.env_status(),
    )


@protected.post("/ai")
def ai_switch(on: str = Form(""), next: str = Form("/")):
    conn = db.connect()
    try:
        errors = settings.set_ai_enabled(conn, bool(on))
    finally:
        conn.close()
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    return RedirectResponse(target, status_code=303)


@protected.get("/profile", response_class=HTMLResponse)
def profile_get(request: Request):
    conn = db.connect()
    try:
        text = settings.profile_text(conn)
    finally:
        conn.close()
    return editor(request, "Profile", "/profile", text)


@protected.post("/profile", response_class=HTMLResponse)
def profile_post(request: Request, text: str = Form("")):
    conn = db.connect()
    try:
        errors = settings.save_profile(conn, text)
    finally:
        conn.close()
    return editor(request, "Profile", "/profile", text, errors, saved=not errors)


def _score_test_page(request, text, results=None, summary=None, errors=(), saved=False,
                     form=None, ai=True):
    form = form or {
        "job_ids": "", "grp": "", "marked": False, "limit": 5, "call_model": False,
        "mode": "ai" if ai else "code",
    }
    return templates.TemplateResponse(
        request,
        "score_test.html",
        {
            "text": text,
            "results": results,
            "summary": summary,
            "errors": list(errors),
            "saved": saved,
            "form": form,
            "groups": GROUPS,
            "ai": ai,
        },
    )


@protected.get("/score/test", response_class=HTMLResponse)
def score_test_get(request: Request):
    conn = db.connect()
    try:
        text = settings.with_query_block(settings.settings_text(conn))
        ai = settings.load_settings(conn).ai_enabled
    finally:
        conn.close()
    return _score_test_page(request, text, ai=ai)


@protected.post("/score/test", response_class=HTMLResponse)
def score_test_post(
    request: Request,
    text: str = Form(""),
    job_ids: str = Form(""),
    grp: str = Form(""),
    marked: str = Form(""),
    limit: int = Form(5),
    call_model: str = Form(""),
    mode: str = Form(""),
    action: str = Form("run"),
):
    if action not in ("prefill", "run", "save"):
        raise HTTPException(status_code=400, detail="unknown action")
    if mode not in ("", "ai", "code"):
        raise HTTPException(status_code=400, detail="unknown mode")
    conn = db.connect()
    try:
        ai = settings.load_settings(conn).ai_enabled
        mode = mode or ("ai" if ai else "code")
        form = {
            "job_ids": job_ids, "grp": grp, "marked": bool(marked), "limit": limit,
            "call_model": bool(call_model), "mode": mode,
        }
        results = summary = None
        saved = False
        cfg, errors = settings.parse_settings(text)
        if action == "prefill":
            errors = []
        elif errors:
            pass
        elif action == "save":
            errors = settings.save_settings(conn, text)
            if not errors:
                try:
                    scheduler.reschedule(settings.load_settings(conn))
                except Exception as e:  # e.g. a bad cron string
                    log.exception("reschedule failed")
                    errors = [f"schedule: {e}"]
            saved = not errors
        elif call_model and not ai:
            errors = ["AI is off: untick Call the model"]
        else:
            ids = [int(n) for n in re.findall(r"\d+", job_ids)]
            jobs = tester.pick_jobs(conn, ids or None, grp or None, bool(marked), limit)
            if not jobs:
                errors = ["no jobs to test"]
            else:
                results = tester.run_test(jobs, cfg, call_model=bool(call_model), mode=mode)
                for r in results:
                    r["call"] = _pretty_call(r["call"])
                summary = tester.summary(results)
    finally:
        conn.close()
    return _score_test_page(
        request, text, results, summary, errors, saved, form, ai
    )


SOURCE_LABELS = {
    "verdict": "Your verdicts",
    "label": "Labels",
    "status": "Status changes",
    "ai": "AI groups",
}


def _analyze_page(request, mode, ai_signal, analysis=None, advice=None, llm_error=None):
    return templates.TemplateResponse(
        request,
        "score_analyze.html",
        {
            "mode": mode,
            "ai_signal": ai_signal,
            "analysis": analysis,
            "advice": advice,
            "llm_error": llm_error,
        },
    )


@protected.get("/score/analyze", response_class=HTMLResponse)
def score_analyze_get(request: Request):
    conn = db.connect()
    try:
        ai = settings.load_settings(conn).ai_enabled
    finally:
        conn.close()
    return _analyze_page(request, "ai" if ai else "code", False)


@protected.post("/score/analyze", response_class=HTMLResponse)
def score_analyze_post(
    request: Request,
    llm: str = Form(""),
    mode: str = Form(""),
    ai_signal: str = Form(""),
):
    if mode not in ("", "ai", "code"):
        raise HTTPException(status_code=400, detail="unknown mode")
    conn = db.connect()
    try:
        cfg = settings.load_settings(conn)
        text = settings.with_query_block(settings.settings_text(conn))
        mode = mode or ("ai" if cfg.ai_enabled else "code")
        use_signal = bool(ai_signal) and mode == "code"
        items = analyze.collect_items(conn, settings=cfg, ai_signal=use_signal)
    finally:
        conn.close()
    if not items:
        empty = (
            "No verdicts, labels or moved jobs with a stored score yet. "
            "Reject or mark jobs as match on their pages first"
        )
        if mode == "code":
            empty += " or tick Also learn from the AI's groups"
        analysis = {"empty": empty + "."}
        return _analyze_page(request, mode, bool(ai_signal), analysis)
    evaluation = analyze.evaluate(items, cfg, mode)
    suggestions = []
    for s in analyze.suggest(items, cfg, mode):
        s["settings_text"], errs = analyze.apply_change(text, s["path"], s["proposed"])
        if not errs:
            suggestions.append(s)
    by_source = evaluation["by_source"]
    analysis = {
        "empty": None,
        "total": evaluation["total"],
        "correct": evaluation["correct"],
        "verdicts": by_source.get("verdict", {}).get("total", 0),
        "labels": by_source.get("label", {}).get("total", 0),
        "statuses": by_source.get("status", {}).get("total", 0),
        "by_source": [
            (SOURCE_LABELS.get(k, k), v["correct"], v["total"]) for k, v in by_source.items()
        ],
        "mismatches": [r for r in evaluation["rows"] if not r["ok"]],
        "by_rule": evaluation["by_rule"],
        "hints": analyze.hints(evaluation, mode),
        "suggestions": suggestions,
    }
    advice = error = None
    if llm:
        if not cfg.ai_enabled:
            error = "AI is off"
        else:
            try:
                advice = analyze.ask_llm(items, evaluation, suggestions, cfg, text, mode=mode)
            except analyze.AnalyzeError as e:
                error = str(e)
    return _analyze_page(request, mode, bool(ai_signal), analysis, advice, error)


@protected.get("/profile/export")
def profile_export():
    conn = db.connect()
    try:
        text = settings.profile_text(conn)
    finally:
        conn.close()
    return Response(
        text,
        media_type="application/x-yaml",
        headers={"Content-Disposition": 'attachment; filename="profile.yaml"'},
    )


@protected.post("/profile/import", response_class=HTMLResponse)
async def profile_import(request: Request, file: UploadFile = File(...)):
    text = (await file.read()).decode("utf-8", errors="replace")
    conn = db.connect()
    try:
        errors = settings.save_profile(conn, text)
        if not errors:
            text = settings.profile_text(conn)
    finally:
        conn.close()
    return editor(request, "Profile", "/profile", text, errors, saved=not errors)


def _account(account):
    if account not in linkedin.ACCOUNTS:
        raise HTTPException(status_code=404, detail="no such account")


@protected.get("/linkedin", response_class=HTMLResponse)
def linkedin_get(request: Request):
    conn = db.connect()
    try:
        cfg = settings.load_settings(conn)
        accounts = []
        for account in linkedin.ACCOUNTS:
            state = linkedin.get_state(conn, account)
            until = linkedin._paused_until(state)
            accounts.append({
                "name": account,
                "state": state["state"],
                "paused": linkedin.is_paused(state),
                "paused_until": (
                    until.astimezone(linkedin.PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
                    if until else None
                ),
                "count": linkedin.count_today(state),
                "cap": linkedin.cap(account, cfg),
                "last_error": state["last_error"],
            })
        queue_len = len(linkedin.get_queue(conn))
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "linkedin.html",
        {"accounts": accounts, "enabled": cfg.linkedin.enabled, "queue_len": queue_len},
    )


def _lookups_thread():
    conn = db.connect()
    try:
        linkedin.run_lookups(conn, settings.load_settings(conn))
    except Exception:
        log.exception("linkedin lookups failed")
    finally:
        conn.close()


@protected.post("/linkedin/lookups")
def linkedin_lookups():
    threading.Thread(target=_lookups_thread, daemon=True).start()
    return RedirectResponse("/linkedin", status_code=303)


@protected.post("/linkedin/{account}/pin")
def linkedin_pin(account: str, pin: str = Form("")):
    _account(account)
    conn = db.connect()
    try:
        state = linkedin.get_state(conn, account)
        state["pin"] = pin.strip() or None
        linkedin.save_state(conn, account, state)
    finally:
        conn.close()
    return RedirectResponse("/linkedin", status_code=303)


@protected.post("/linkedin/{account}/resume")
def linkedin_resume(account: str):
    _account(account)
    conn = db.connect()
    try:
        linkedin.resume(conn, account)
    finally:
        conn.close()
    return RedirectResponse("/linkedin", status_code=303)


app.include_router(protected)
