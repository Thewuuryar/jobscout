import os
import secrets

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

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


app.include_router(protected)
