"""Run the current settings against saved jobs and report the groups. Never writes."""
import json

from jobscout.s02_score import decide, score

MAX_TEST_JOBS = 20
EXPECT = {"match": "match", "reject": "skip"}


def pick_jobs(conn, ids=None, grp=None, marked=False, limit=5) -> list[dict]:
    n = min(limit, MAX_TEST_JOBS)
    if ids:
        ids = list(ids)[:MAX_TEST_JOBS]
        marks = ", ".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE id IN ({marks}) ORDER BY id LIMIT {MAX_TEST_JOBS}", ids
        ).fetchall()
    else:
        where, args = [], []
        if grp:
            where.append("grp=?")
            args.append(grp)
        if marked:
            where.append("verdict IS NOT NULL")
        clause = f"WHERE {' AND '.join(where)} " if where else ""
        rows = conn.execute(
            f"SELECT * FROM jobs {clause}ORDER BY id DESC LIMIT ?", [*args, n]
        ).fetchall()
    return [dict(r) for r in rows]


def run_test(jobs, settings, call_model=False, client=None, mode="ai") -> list[dict]:
    results = []
    for job in jobs:
        code = score.code_score(job, settings)
        if mode == "code":
            call = None
            grp, reason, steps = score.trace_group_code(code, settings, job.get("title"))
        else:
            if call_model:
                call = {}
                decision = decide.run(job, code, settings, client=client, trace=call)
            else:
                call = None
                decision = json.loads(job["decision_json"]) if job.get("decision_json") else None
            grp, reason, steps = score.trace_group(code, decision, settings)
        verdict = job.get("verdict")
        results.append(
            {
                "id": job.get("id"),
                "title": job.get("title"),
                "company": job.get("company"),
                "saved_grp": job.get("grp"),
                "verdict": verdict,
                "verdict_reason": job.get("verdict_reason"),
                "new_grp": grp,
                "changed": grp != job.get("grp"),
                "agrees": None if not verdict else grp == EXPECT[verdict],
                "review_reason": reason,
                "steps": steps,
                "call": call,
                "error": (call or {}).get("error"),
            }
        )
    return results


def summary(results) -> dict:
    return {
        "total": len(results),
        "changed": sum(1 for r in results if r["changed"]),
        "marked": sum(1 for r in results if r["verdict"]),
        "agree": sum(1 for r in results if r["agrees"]),
    }
