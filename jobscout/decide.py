"""The one cheap decision call per job: POST {LITELLM_BASE_URL}/v1/systemone."""
import logging
import os

import httpx

from jobscout import skills

log = logging.getLogger(__name__)

STATE_MAX_CHARS = 6000
FIT_CRITERIA = ["no fit", "stretch", "within reach", "strong match"]
SENIORITY_CRITERIA = {
    "junior": "entry level or under 3 years",
    "mid": "3 to 6 years",
    "senior": "senior individual contributor",
    "staff_principal": "staff, principal or architect",
    "manager": "people manager",
}


def build_state(job) -> str:
    text = job.get("description") or ""
    required, _ = skills.split_sections(text)
    head = "\n".join(
        str(job.get(k) or "") for k in ("title", "company", "location_text", "remote_type")
    )
    return f"{head}\n\n{required.strip() or text}"[:STATE_MAX_CHARS]


def build_questions(job, code) -> dict:
    questions = {
        "fit": {
            "type": "score",
            "instructions": "How well does a candidate with these skills fit this job: "
            + ", ".join(code["held"]),
            "criteria": FIT_CRITERIA,
        },
        "seniority": {
            "type": "choice",
            "instructions": "What seniority level is this job?",
            "criteria": SENIORITY_CRITERIA,
        },
        "clearance_required": {
            "type": "noul",
            "instructions": "The job requires a security clearance",
        },
    }
    if job.get("remote_type") == "remote":
        questions["remote_usa_ok"] = {
            "type": "noul",
            "instructions": "A remote worker living anywhere in the USA may apply",
        }
    for n, name in enumerate(code["missing"][:3], start=1):
        questions[f"must_have_{n}"] = {
            "type": "noul",
            "instructions": f"The posting treats {name} as a hard requirement",
        }
    if not code["title_exact"]:
        questions["title_relevant"] = {
            "type": "noul",
            "instructions": "This role is mainly systems, infrastructure, DevOps, SRE "
            "or platform engineering work",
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


def run(job, code, settings, client=None):
    """Return {question: {"value", "confidence"}}, or None when the call fails."""
    body = {
        "model": settings.models.decisions,
        "state": build_state(job),
        "questions": build_questions(job, code),
    }
    url = os.environ.get("LITELLM_BASE_URL", "").rstrip("/") + "/v1/systemone"
    headers = {"Authorization": f"Bearer {os.environ.get('LITELLM_API_KEY', '')}"}
    own = client is None
    client = client or httpx.Client(timeout=60)
    try:
        r = client.post(url, json=body, headers=headers, timeout=60)
        r.raise_for_status()
        return parse_answers(r.json())
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.error("decision call failed: %s", e)
        return None
    finally:
        if own:
            client.close()
