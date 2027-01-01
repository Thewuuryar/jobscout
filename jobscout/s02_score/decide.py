"""The one cheap decision call per job: POST {LITELLM_BASE_URL}/v1/systemone."""
import json
import logging
import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from jobscout._shared import llm
from jobscout._shared.settings import Query
from jobscout.s02_score import skills

log = logging.getLogger(__name__)


def build_state(job, query=None) -> str:
    query = query or Query()
    text = job.get("description") or ""
    required, _ = skills.split_sections(text)
    head = "\n".join(
        str(job.get(k) or "") for k in ("title", "company", "location_text", "remote_type")
    )
    return f"{head}\n\n{required.strip() or text}"[: query.state_max_chars]


def build_questions(job, code, query=None) -> dict:
    query = query or Query()
    questions = {
        "fit": {
            "type": "score",
            "instructions": query.fit_instructions.replace("{held}", ", ".join(code["held"])),
            "criteria": query.fit_criteria,
        },
        "seniority": {
            "type": "choice",
            "instructions": query.seniority_instructions,
            "criteria": query.seniority_criteria,
        },
        "clearance_required": {
            "type": "noul",
            "instructions": query.clearance_instructions,
        },
    }
    if job.get("remote_type") == "remote":
        questions["remote_usa_ok"] = {
            "type": "noul",
            "instructions": query.remote_instructions,
        }
    for n, name in enumerate(code["missing"][:3], start=1):
        questions[f"must_have_{n}"] = {
            "type": "noul",
            "instructions": query.must_have_instructions.replace("{skill}", name),
        }
    if not code["title_exact"]:
        questions["title_relevant"] = {
            "type": "noul",
            "instructions": query.title_instructions,
        }
    return questions


def parse_answers(data) -> dict:
    out = {}
    for name, ans in data["answers"].items():
        kind = ans["type"]
        if kind == "noul":
            value = float(ans["noul"])
            conf = ans.get("confidence")
            conf = max(value, 1 - value) if conf is None else float(conf)
        elif kind == "choice":
            value, conf = ans["choice"], ans.get("confidence")
        elif kind == "score":
            legend = ans["legend"]
            idx = min(max(round(float(ans["score"])), 0), len(legend) - 1)
            value, conf = legend[str(idx)], ans.get("confidence")
        else:
            raise ValueError(f"unknown answer type {kind!r}")
        out[name] = {"value": value, "confidence": 1.0 if conf is None else float(conf)}
    return out


class EscalationError(Exception):
    pass


class Escalation(BaseModel):
    fit: Literal["no fit", "stretch", "within reach", "strong match"]
    seniority: Literal["junior", "mid", "senior", "staff_principal", "manager"]
    clearance_required: bool
    remote_usa_ok: bool | None = None
    must_have: dict[str, bool] = {}
    title_relevant: bool | None = None
    confidence: float = Field(ge=0, le=1)
    note: str = ""


ESCALATION_SYSTEM = (
    "You judge one job posting for a candidate. Rules: judge only from the posting text "
    "and the code score given; the code score is computed by code and is correct. "
    "fit is how well the candidate's held skills fit the job. must_have has one entry per "
    "missing skill: true only when the posting treats it as a hard requirement. Use null "
    "for remote_usa_ok or title_relevant when the posting does not say. confidence is "
    "your certainty from 0 to 1.\n"
    "Reply with only a JSON object of this shape:\n"
    '{"fit": "no fit"|"stretch"|"within reach"|"strong match", '
    '"seniority": "junior"|"mid"|"senior"|"staff_principal"|"manager", '
    '"clearance_required": bool, "remote_usa_ok": bool|null, '
    '"must_have": {"<skill>": bool}, "title_relevant": bool|null, '
    '"confidence": number 0-1, "note": "one or two sentences"}'
)


def escalate(job, code, settings, client=None, trace=None):
    """Ask the escalation chat model about one job.

    Returns ({question: {"value", "confidence"}}, note). Raises EscalationError on failure.
    If `trace` is a dict, it is filled with what was sent and what came back.
    """
    messages = [
        {"role": "system", "content": ESCALATION_SYSTEM},
        {
            "role": "user",
            "content": f"{build_state(job, settings.query)}\n\nCode score:\n{json.dumps(code)}",
        },
    ]
    if trace is not None:
        trace.update(kind="escalation", model=settings.models.escalation, messages=messages)
    client = client or llm.chat_client()
    reply = None
    for attempt in range(2):
        try:
            resp = client.chat.completions.create(
                model=settings.models.escalation,
                response_format={"type": "json_object"},
                messages=messages,
            )
        except Exception as e:
            if trace is not None:
                trace["error"] = f"LLM call failed: {e}"
            raise EscalationError(f"LLM call failed: {e}") from e
        try:
            content = resp.choices[0].message.content
            if trace is not None:
                trace["raw"] = content
            reply = Escalation.model_validate_json(content or "")
            break
        except (ValidationError, AttributeError, IndexError, TypeError) as e:
            log.error("escalation reply invalid (attempt %d): %s", attempt + 1, e)
    if reply is None:
        if trace is not None:
            trace["error"] = "LLM returned invalid JSON twice"
        raise EscalationError("LLM returned invalid JSON twice")
    conf = reply.confidence
    answers = {"fit": reply.fit, "seniority": reply.seniority}
    for q in ("clearance_required", "remote_usa_ok", "title_relevant"):
        v = getattr(reply, q)
        answers[q] = None if v is None else float(v)
    for n, name in enumerate(code["missing"][:3], start=1):
        if name in reply.must_have:
            answers[f"must_have_{n}"] = float(reply.must_have[name])
    decision = {
        q: {"value": v, "confidence": conf} for q, v in answers.items() if v is not None
    }
    return decision, reply.note


def run(job, code, settings, client=None, trace=None):
    """Return {question: {"value", "confidence"}}, or None when the call fails.

    If `trace` is a dict, it is filled with what was sent and what came back."""
    body = {
        "model": settings.models.decisions,
        "state": build_state(job, settings.query),
        "questions": build_questions(job, code, settings.query),
    }
    if trace is not None:
        trace.update(kind="decision", endpoint="/v1/systemone", **body)
    url = os.environ.get("LITELLM_BASE_URL", "").rstrip("/") + "/v1/systemone"
    headers = {"Authorization": f"Bearer {os.environ.get('LITELLM_API_KEY', '')}"}
    own = client is None
    client = client or httpx.Client(timeout=60)
    try:
        r = client.post(url, json=body, headers=headers, timeout=60)
        r.raise_for_status()
        data = r.json()
        if trace is not None:
            trace["raw"] = data
        return parse_answers(data)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.error("decision call failed: %s", e)
        if trace is not None:
            trace["error"] = str(e)
        return None
    finally:
        if own:
            client.close()
