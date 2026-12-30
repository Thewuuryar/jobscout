import json
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobscout import db, decide, normalize, runner, scheduler, score, settings, telegram

log = logging.getLogger(__name__)

templates = Jinja2Templates(directory=Path(__file__).with_name("templates"))

basic = HTTPBasic(auto_error=False)


def require_auth(creds: HTTPBasicCredentials | None = Depends(basic)):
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


def _view(row):
    pay = _pay(row)
    url = row["url"] or ""
    apply_url = row["apply_url"] or ""
    return {
        "id": row["id"],
        "title": row["title"],
        "company": row["company"],
        "location": row["location_text"],
        "remote_type": row["remote_type"],
        "pay": f"${pay:,.0f}" if pay is not None else "unknown",
        "status": row["status"],
        "url": url if url.startswith(("http://", "https://")) else "",
        "apply_url": apply_url if apply_url.startswith(("http://", "https://")) else "",
        "statuses": STATUSES,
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
def index(request: Request, grp: str | None = None):
    conn = db.connect()
    try:
        cfg = settings.load_settings(conn)
        counts = {
            r["grp"]: r["n"]
            for r in conn.execute("SELECT grp, COUNT(*) AS n FROM jobs GROUP BY grp")
        }
        if grp not in GROUPS:
            grp = "match" if counts.get("match") else "unscored"
        rows = conn.execute("SELECT * FROM jobs WHERE grp=?", (grp,)).fetchall()
        whitelist = {c.strip().lower() for c in cfg.companies.whitelist}
        rows.sort(key=lambda r: _sort_key(r, whitelist))
        last_run = _last_run(conn)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "jobs.html",
        {
            "groups": GROUPS,
            "counts": counts,
            "grp": grp,
            "jobs": [_view(r) for r in rows],
            "last_run": last_run,
        },
    )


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
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_job_row.html", {"j": _view(row)})


def _loads(text):
    try:
        return json.loads(text or "null")
    except ValueError:
        return None


def _detail(request, row, error=None):
    view = _view(row)
    view["description"] = row["description"] or ""
    view["grp"] = row["grp"]
    view["review_reason"] = row["review_reason"]
    view["llm_note"] = row["llm_note"]
    return templates.TemplateResponse(
        request,
        "job_detail.html",
        {
            "j": view,
            "code": _loads(row["score_json"]),
            "decision": _loads(row["decision_json"]),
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
        if row["grp"] != "review":
            raise HTTPException(status_code=400, detail="job is not in review")
        cfg = settings.load_settings(conn)
        job = dict(row)
        code = _loads(row["score_json"]) or score.code_score(job, cfg)
        try:
            decision, note = decide.escalate(job, code, cfg)
        except decide.EscalationError as e:
            return _detail(request, row, error=str(e))
        grp, reason = score.group(code, decision, cfg)
        conn.execute(
            "UPDATE jobs SET grp=?, review_reason=?, score_json=?, decision_json=?, "
            "llm_note=? WHERE id=?",
            (grp, reason, json.dumps(code), json.dumps(decision), note, job_id),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@protected.post("/run", response_class=HTMLResponse)
def run_now():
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
            target=scheduler.run_child, args=(timeout,), daemon=True
        )
        _run_thread.start()
    return "<span>Run started. Reload this page in a few minutes.</span>"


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


app.include_router(protected)
