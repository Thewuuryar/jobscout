import os
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobscout import db, settings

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


app = FastAPI()
protected = APIRouter(dependencies=[Depends(require_auth)])


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


@protected.get("/", response_class=HTMLResponse)
def index():
    return "<h1>jobscout</h1>"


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
