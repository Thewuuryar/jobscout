"""Compare the scoring rules with what the person decided, and suggest changes.

Read-only: never writes to the database and never calls a model.
"""
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ValidationError

from jobscout._shared import llm
from jobscout._shared import settings as settings_mod
from jobscout._shared.settings import Query
from jobscout.s02_score import decide, score

log = logging.getLogger(__name__)

MAX_LLM_JOBS = 25
ALLOWED = ("cutoffs.", "seniority_allowed", "skills.", "query.", "has_clearance", "years_experience")
ALLOWED_CODE = ("code_only.", "skills.", "has_clearance", "years_experience")
ASK_SYSTEM = (
    "You help tune a job matching system for one person. Each job was grouped by code rules "
    "from a code score and the decision model's answers; the person said what the group "
    "should be, often with a reason. Find the patterns in the reasons and mismatches, and "
    "propose the fewest settings changes that make the groups follow the person's judgment "
    "without breaking jobs that are already right. You may change cutoffs.*, "
    "seniority_allowed, skills.<name>.held/never/aliases, has_clearance, years_experience, "
    "and query.* (the wording of the questions the decision model is asked). Review each "
    "algorithm suggestion by id. Reply with only a JSON object: "
    '{"summary": string, "reviews": [{"id": string, "verdict": "agree"|"disagree", '
    '"reason": string}], "changes": [{"path": "dotted.path", "value": any JSON, '
    '"reason": string}]}'
)


class AnalyzeError(Exception):
    pass


class Review(BaseModel):
    id: str
    verdict: Literal["agree", "disagree"]
    reason: str


class Change(BaseModel):
    path: str
    value: Any
    reason: str


class Advice(BaseModel):
    summary: str
    reviews: list[Review] = []
    changes: list[Change] = []


LIKED = {"shortlisted", "tailored", "applied", "interview"}
DISLIKED = {"skipped"}
VERDICT_EXPECT = {"match": ["match"], "reject": ["skip"]}
SENIORITIES = ["junior", "mid", "senior", "staff_principal", "manager"]
MODEL_RULES = {"confidence", "seniority", "clearance", "remote", "must_have", "title"}

_COLUMNS = (
    "id, title, company, remote_type, location_text, description, score_json, "
    "decision_json, verdict, verdict_reason, status"
)


def labeled_dir():
    return Path(os.environ.get("JOBSCOUT_LABELED", "/data/labeled"))


def _loads(value):
    return json.loads(value) if isinstance(value, str) else value


def _item(data, code, decision, expected, source, reason=None):
    return {
        "id": int(data["id"]),
        "title": data.get("title"),
        "company": data.get("company"),
        "remote_type": data.get("remote_type"),
        "location_text": data.get("location_text"),
        "description": data.get("description"),
        "code": code,
        "decision": decision,
        "expected": expected,
        "source": source,
        "reason": reason,
    }


def _row_item(row, expected, source, reason=None):
    return _item(
        dict(row), _loads(row["score_json"]), _loads(row["decision_json"]), expected, source, reason
    )


def _label_items(folder):
    folder = Path(folder) if folder is not None else labeled_dir()
    if not folder.is_dir():
        return []
    items = []
    for f in sorted(folder.glob("*.json")):
        try:
            data = json.loads(f.read_text())
            label = data.get("label")
            if label not in ("match", "reach", "skip") or data.get("score_json") is None:
                continue
            data = dict(data)
            data["id"] = int(f.stem) if f.stem.isdigit() else data["id"]
            items.append(
                _item(
                    data,
                    _loads(data["score_json"]),
                    _loads(data.get("decision_json")),
                    [label],
                    "label",
                )
            )
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            continue
    return items


def collect_items(conn, folder=None, settings=None, ai_signal=False) -> list[dict]:
    """One item per job id; the strongest signal wins: verdict, label, status, then AI."""
    if ai_signal and settings is None:
        raise ValueError("ai_signal needs settings")
    items: dict[int, dict] = {}
    for row in conn.execute(
        f"SELECT {_COLUMNS} FROM jobs WHERE verdict IS NOT NULL AND score_json IS NOT NULL "
        "ORDER BY id"
    ):
        expected = VERDICT_EXPECT.get(row["verdict"])
        if expected:
            items[row["id"]] = _row_item(row, expected, "verdict", row["verdict_reason"])
    for item in _label_items(folder):
        items.setdefault(item["id"], item)
    names = sorted(LIKED | DISLIKED)
    marks = ",".join("?" * len(names))
    for row in conn.execute(
        f"SELECT {_COLUMNS} FROM jobs WHERE status IN ({marks}) AND score_json IS NOT NULL "
        "ORDER BY id",
        names,
    ):
        if row["id"] not in items:
            expected = ["match", "reach"] if row["status"] in LIKED else ["skip"]
            items[row["id"]] = _row_item(row, expected, "status")
    if ai_signal:
        for row in conn.execute(
            f"SELECT {_COLUMNS} FROM jobs WHERE score_json IS NOT NULL "
            "AND decision_json IS NOT NULL ORDER BY id"
        ):
            if row["id"] in items:
                continue
            item = _row_item(row, [], "ai")
            g = score.trace_group(item["code"], item["decision"], settings)[0]
            if g in ("match", "reach", "skip"):
                item["expected"] = [g]
                items[row["id"]] = item
    return list(items.values())


def evaluate(items, settings, mode="ai") -> dict:
    rows = []
    for item in items:
        if mode == "code":
            got, _, steps = score.trace_group_code(item["code"], settings, item["title"])
        else:
            got, _, steps = score.trace_group(item["code"], item["decision"], settings)
        rows.append(
            {
                "id": item["id"],
                "title": item["title"],
                "expected": item["expected"],
                "got": got,
                "ok": got in item["expected"],
                "rule": steps[-1]["rule"],
                "detail": steps[-1]["detail"],
                "source": item["source"],
                "reason": item["reason"],
            }
        )
    by_rule: dict[str, int] = {}
    by_source: dict[str, dict] = {}
    for r in rows:
        if not r["ok"]:
            by_rule[r["rule"]] = by_rule.get(r["rule"], 0) + 1
        s = by_source.setdefault(r["source"], {"correct": 0, "total": 0})
        s["total"] += 1
        s["correct"] += r["ok"]
    return {
        "total": len(rows),
        "correct": sum(r["ok"] for r in rows),
        "rows": rows,
        "by_rule": by_rule,
        "by_source": by_source,
    }


def _steps(start, stop, step):
    n = round((stop - start) / step)
    return [round(start + i * step, 2) for i in range(n + 1)]


def _get(settings, path):
    obj = settings
    for key in path:
        obj = getattr(obj, key)
    return obj


def _set(settings, path, value):
    obj = settings
    for key in path[:-1]:
        obj = getattr(obj, key)
    setattr(obj, path[-1], value)


def _suggestion(sid, path, current, proposed, base, cand, text):
    base_ok = {r["id"]: r["ok"] for r in base["rows"]}
    cand_ok = {r["id"]: r["ok"] for r in cand["rows"]}
    fixed = [i for i, ok in cand_ok.items() if ok and not base_ok[i]]
    broken = [i for i, ok in cand_ok.items() if not ok and base_ok[i]]
    return {
        "id": sid,
        "path": path,
        "current": current,
        "proposed": proposed,
        "before": base["correct"],
        "after": cand["correct"],
        "fixed": fixed,
        "broken": broken,
        "text": text.format(fixed=len(fixed), broken=len(broken)),
    }


def _numeric_candidates(settings, items, mode, base, path, values):
    current = _get(settings, path)
    best = None
    for v in values:
        if v == round(current, 2):
            continue
        cand = settings.model_copy(deep=True)
        _set(cand, path, v)
        ev = evaluate(items, cand, mode)
        key = (ev["correct"], -abs(v - current))
        if ev["correct"] > base["correct"] and (best is None or key > best[0]):
            best = (key, v, ev)
    if best is None:
        return None
    _, v, ev = best
    verb = "Raise" if v > current else "Lower"
    return _suggestion(
        ".".join(path),
        list(path),
        current,
        v,
        base,
        ev,
        f"{verb} {path[-1]} from {current} to {v}: fixes {{fixed}} jobs, breaks {{broken}}.",
    )


def suggest(items, settings, mode="ai") -> list[dict]:
    base = evaluate(items, settings, mode)
    cutoff_values = {
        "match_min": _steps(0.50, 1.00, 0.05),
        "reach_min": _steps(0.30, 0.90, 0.05),
        "reach_max_years_short": list(range(0, 9)),
        "confidence_min": _steps(0.50, 0.95, 0.05),
    }
    out = []
    if mode == "code":
        params = [
            (("code_only", k), cutoff_values[k])
            for k in ("match_min", "reach_min", "reach_max_years_short")
        ]
    else:
        params = [(("cutoffs", k), v) for k, v in cutoff_values.items()]
    for path, values in params:
        s = _numeric_candidates(settings, items, mode, base, path, values)
        if s:
            out.append(s)
    if mode == "code":
        out.extend(suggest_title_words(items, settings))
    else:
        for value in SENIORITIES:
            if value in settings.seniority_allowed:
                continue
            cand = settings.model_copy(deep=True)
            cand.seniority_allowed = settings.seniority_allowed + [value]
            ev = evaluate(items, cand, mode)
            if ev["correct"] > base["correct"]:
                out.append(
                    _suggestion(
                        f"seniority_allowed+{value}",
                        ["seniority_allowed"],
                        list(settings.seniority_allowed),
                        cand.seniority_allowed,
                        base,
                        ev,
                        f'Allow seniority "{value}": fixes {{fixed}} jobs, breaks {{broken}}.',
                    )
                )
    out.sort(key=lambda s: (-(s["after"] - s["before"]), len(s["broken"])))
    return out


def _words(text):
    return {w for w in re.findall(r"[a-z][a-z0-9+#]*", (text or "").lower()) if len(w) >= 3}


def suggest_title_words(items, settings) -> list[dict]:
    base = evaluate(items, settings, "code")
    known = set()
    for name, variants in settings.titles.items():
        for title in [name, *variants]:
            known |= _words(title)
    known |= {w.lower() for w in settings.code_only.title_skip_words}
    counts: dict[str, int] = {}
    for r in base["rows"]:
        if not r["ok"] and r["expected"] == ["skip"] and r["got"] in ("match", "reach"):
            for w in _words(r["title"]) - known:
                counts[w] = counts.get(w, 0) + 1
    current = list(settings.code_only.title_skip_words)
    out = []
    for word in sorted(w for w, n in counts.items() if n >= 2):
        cand = settings.model_copy(deep=True)
        cand.code_only.title_skip_words = current + [word]
        ev = evaluate(items, cand, "code")
        s = _suggestion(
            f"code_only.title_skip_words+{word}",
            ["code_only", "title_skip_words"],
            current,
            current + [word],
            base,
            ev,
            f'Add "{word}" to code_only.title_skip_words: fixes {{fixed}} jobs, '
            "breaks {broken}.",
        )
        if len(s["fixed"]) > len(s["broken"]):
            out.append(s)
    out.sort(key=lambda s: (-(s["after"] - s["before"]), len(s["broken"])))
    return out[:10]


def hints(evaluation, mode="ai") -> list[str]:
    if mode == "code":
        return []
    return [
        f"{n} mismatches were decided by the {rule} rule, which depends on the model's answer. "
        "Edit the query, or use Ask LLM for changes."
        for rule, n in evaluation["by_rule"].items()
        if rule in MODEL_RULES and n >= 2
    ]


def apply_change(settings_text, path, value) -> tuple[str, list[str]]:
    data = yaml.safe_load(settings_text)
    dotted = ".".join(path)
    if not isinstance(data, dict):
        return settings_text, [f"{dotted}: not a mapping"]
    cur = data
    for key in path[:-1]:
        if cur.get(key) is None:
            cur[key] = {}
        cur = cur[key]
        if not isinstance(cur, dict):
            return settings_text, [f"{dotted}: not a mapping"]
    cur[path[-1]] = value
    text = yaml.safe_dump(data, sort_keys=False)
    _, errors = settings_mod.parse_settings(text)
    return text, errors


def _llm_jobs(items, evaluation):
    by_id = {i["id"]: i for i in items}
    rows = evaluation["rows"]
    chosen = [r for r in rows if r["source"] == "verdict"]
    chosen += [r for r in rows if r["source"] != "verdict" and not r["ok"]]
    out = []
    for r in chosen[:MAX_LLM_JOBS]:
        item = by_id[r["id"]]
        code = item["code"] or {}
        out.append(
            {
                "id": r["id"],
                "expected": r["expected"],
                "got": r["got"],
                "source": r["source"],
                "reason": r["reason"],
                "decided_by": f"{r['rule']}: {r['detail']}",
                "code": {
                    k: code.get(k)
                    for k in ("held", "missing", "coverage", "title_exact", "years_short", "blockers")
                },
                "decision": item["decision"],
                "posting": decide.build_state(item, Query(state_max_chars=1500)),
            }
        )
    return out


def _call_advice(client, settings, messages) -> Advice:
    for attempt in range(2):
        try:
            resp = client.chat.completions.create(
                model=settings.models.escalation,
                response_format={"type": "json_object"},
                messages=messages,
            )
        except Exception as e:
            raise AnalyzeError(f"LLM call failed: {e}") from e
        try:
            return Advice.model_validate_json(resp.choices[0].message.content or "")
        except (ValidationError, AttributeError, IndexError, TypeError) as e:
            log.error("analyze reply invalid (attempt %d): %s", attempt + 1, e)
    raise AnalyzeError("LLM returned invalid JSON twice")


def ask_llm(items, evaluation, suggestions, settings, settings_text, client=None, mode="ai") -> dict:
    """One model call that reads the person's reasons and proposes settings changes."""
    jobs = _llm_jobs(items, evaluation)
    include = {"cutoffs", "seniority_allowed", "skills", "has_clearance", "years_experience", "query"}
    if mode == "code":
        include.add("code_only")
    mode_text = (
        "ai"
        if mode != "code"
        else "code only: groups come from code_only cutoffs and title_skip_words, no model answers"
    )
    user = json.dumps(
        {
            "mode": mode_text,
            "settings": settings.model_dump(mode="json", include=include),
            "jobs": jobs,
            "algorithm_suggestions": [
                {
                    "id": s["id"],
                    "current": s["current"],
                    "proposed": s["proposed"],
                    "fixed": len(s["fixed"]),
                    "broken": len(s["broken"]),
                }
                for s in suggestions
            ],
            "correct": evaluation["correct"],
            "total": evaluation["total"],
        },
        indent=1,
    )
    messages = [{"role": "system", "content": ASK_SYSTEM}, {"role": "user", "content": user}]
    client = client or llm.chat_client()
    advice = _call_advice(client, settings, messages)
    allowed = ALLOWED_CODE if mode == "code" else ALLOWED
    base_ok = {r["id"]: r["ok"] for r in evaluation["rows"]}
    changes, rejected = [], []
    for c in advice.changes:
        if not c.path.startswith(allowed):
            rejected.append({"path": c.path, "reason": "not an allowed setting"})
            continue
        new_text, errs = apply_change(settings_text, c.path.split("."), c.value)
        if errs:
            rejected.append({"path": c.path, "reason": "; ".join(errs)})
            continue
        entry = {
            "path": c.path,
            "value": c.value,
            "reason": c.reason,
            "settings_text": new_text,
        }
        if mode == "code":
            rescored = c.path.startswith("code_only.")
        else:
            rescored = c.path.startswith("cutoffs.") or c.path == "seniority_allowed"
        if rescored:
            cand, _ = settings_mod.parse_settings(new_text)
            ev = evaluate(items, cand, mode)
            cand_ok = {r["id"]: r["ok"] for r in ev["rows"]}
            entry["before"] = evaluation["correct"]
            entry["after"] = ev["correct"]
            entry["fixed"] = [i for i, ok in cand_ok.items() if ok and not base_ok[i]]
            entry["broken"] = [i for i, ok in cand_ok.items() if not ok and base_ok[i]]
        else:
            entry["check"] = "needs a model test: use Try in tester"
        changes.append(entry)
    return {
        "summary": advice.summary,
        "reviews": [r.model_dump() for r in advice.reviews],
        "changes": changes,
        "rejected": rejected,
        "sent": len(jobs),
    }
