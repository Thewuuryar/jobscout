import json

from jobscout._shared import db
from jobscout._shared.settings import Settings, Skill
from jobscout.s02_score import analyze

CODE_MATCH = {
    "blockers": [], "missing": [], "coverage": 0.9, "title_exact": True, "years_short": 0,
}
CODE_SIXTY = {**CODE_MATCH, "coverage": 0.6}


def settings(**kw):
    base = {"skills": {"Linux": Skill(held=True), "Terraform": Skill()}}
    base.update(kw)
    return Settings(**base)


def ans(value, confidence=0.95):
    return {"value": value, "confidence": confidence}


def item(id, expected, code=CODE_MATCH, decision=None, title="Systems Engineer", source="verdict"):
    return {
        "id": id, "title": title, "company": "Acme", "remote_type": None,
        "location_text": None, "description": "", "code": code,
        "decision": {} if decision is None else decision, "expected": expected,
        "source": source, "reason": None,
    }


def add_job(conn, id, status="new", code=CODE_MATCH, decision=None, verdict=None, reason=None):
    conn.execute(
        "INSERT INTO jobs (id, dedup_key, title, status, score_json, decision_json, verdict, "
        "verdict_reason) VALUES (?,?,?,?,?,?,?,?)",
        (
            id, f"k{id}", f"Job {id}", status,
            None if code is None else json.dumps(code),
            None if decision is None else json.dumps(decision), verdict, reason,
        ),
    )
    conn.commit()


def write_label(folder, name, label, code=CODE_MATCH, decision=None, **extra):
    data = {
        "label": label, "score_json": json.dumps(code), "decision_json": json.dumps(decision),
        **extra,
    }
    (folder / f"{name}.json").write_text(json.dumps(data))


def test_collect_items_priority(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    folder = tmp_path / "labeled"
    folder.mkdir()
    add_job(conn, 1, status="applied", verdict="reject", reason="too junior")
    write_label(folder, "1", "match")
    write_label(folder, "2", "reach")
    add_job(conn, 3, status="applied")
    add_job(conn, 4, status="skipped")
    add_job(conn, 5, status="rejected")
    add_job(conn, 6, status="applied", code=None)
    items = {i["id"]: i for i in analyze.collect_items(conn, folder)}
    assert sorted(items) == [1, 2, 3, 4]
    assert items[1]["source"] == "verdict" and items[1]["reason"] == "too junior"
    assert items[1]["expected"] == ["skip"]
    assert items[2]["source"] == "label" and items[2]["expected"] == ["reach"]
    assert items[3]["source"] == "status" and items[3]["expected"] == ["match", "reach"]
    assert items[4]["expected"] == ["skip"]
    assert items[3]["code"] == CODE_MATCH


def test_collect_items_missing_folder(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    assert analyze.collect_items(conn, tmp_path / "nope") == []


def test_collect_items_skips_bad_labels(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    folder = tmp_path / "labeled"
    folder.mkdir()
    (folder / "1.json").write_text("{not json")
    write_label(folder, "2", "maybe")
    (folder / "3.json").write_text(json.dumps({"label": "match"}))
    assert analyze.collect_items(conn, folder) == []


def test_evaluate_rows_and_by_rule():
    items = [
        item(1, ["match"]),
        item(2, ["match"], decision={"seniority": ans("junior")}),
    ]
    ev = analyze.evaluate(items, settings())
    assert ev["total"] == 2 and ev["correct"] == 1
    bad = ev["rows"][1]
    assert bad["ok"] is False and bad["got"] == "skip" and bad["rule"] == "seniority"
    assert "junior" in bad["detail"]
    assert ev["by_rule"] == {"seniority": 1}


def test_suggest_lowers_match_min():
    items = [item(i, ["match"], CODE_SIXTY) for i in (1, 2, 3)]
    out = analyze.suggest(items, settings())
    top = out[0]
    assert top["id"] == "cutoffs.match_min" and top["path"] == ["cutoffs", "match_min"]
    assert top["proposed"] <= 0.6
    assert sorted(top["fixed"]) == [1, 2, 3] and top["broken"] == []
    assert (top["before"], top["after"]) == (0, 3)
    assert top["text"].startswith("Lower match_min from 0.75 to")
    assert "fixes 3 jobs, breaks 0." in top["text"]


def test_suggest_nothing_when_all_ok():
    assert analyze.suggest([item(1, ["match"]), item(2, ["match", "reach"])], settings()) == []


def test_suggest_seniority_allowed():
    junior = {"seniority": ans("junior")}
    items = [item(1, ["match"], decision=junior), item(2, ["match"], decision=junior)]
    out = analyze.suggest(items, settings())
    top = out[0]
    assert top["id"] == "seniority_allowed+junior" and top["path"] == ["seniority_allowed"]
    assert "junior" in top["proposed"] and sorted(top["fixed"]) == [1, 2]
    assert top["text"].startswith('Allow seniority "junior": fixes 2 jobs')


def test_suggest_reports_broken():
    items = [
        item(1, ["match"], CODE_SIXTY),
        item(2, ["match"], CODE_SIXTY),
        item(3, ["reach"], CODE_SIXTY),
    ]
    top = analyze.suggest(items, settings())[0]
    assert top["id"] == "cutoffs.match_min"
    assert sorted(top["fixed"]) == [1, 2] and top["broken"] == [3]
    assert (top["before"], top["after"]) == (1, 2)
    assert "breaks 1." in top["text"]


def test_hints_only_model_rules():
    ev = {"by_rule": {"seniority": 2, "title": 1, "match": 5, "blockers": 3, "remote": 4}}
    out = analyze.hints(ev)
    assert len(out) == 2
    assert out[0].startswith("2 mismatches were decided by the seniority rule")
    assert out[1].startswith("4 mismatches were decided by the remote rule")
    assert out[0].endswith("Edit the query, or use Ask LLM for changes.")
    assert analyze.hints(ev, mode="code") == []


def test_apply_change():
    text = "cutoffs:\n  match_min: 0.75\n"
    new, errors = analyze.apply_change(text, ["cutoffs", "match_min"], 0.6)
    assert errors == [] and "match_min: 0.6" in new

    new, errors = analyze.apply_change(text, ["query", "fit_instructions"], "How fit")
    assert errors == [] and "query:" in new and "fit_instructions: How fit" in new

    new, errors = analyze.apply_change(text, ["nope"], 1)
    assert errors

    same, errors = analyze.apply_change("cutoffs: 3\n", ["cutoffs", "match_min"], 0.6)
    assert same == "cutoffs: 3\n" and errors == ["cutoffs.match_min: not a mapping"]


def test_collect_items_ai_signal_lowest(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    s = settings()
    add_job(conn, 1, decision={"fit": ans(0.9)}, verdict="reject", reason="no")
    add_job(conn, 2, decision={"fit": ans(0.9)})
    add_job(conn, 3, decision={"fit": ans(0.9, confidence=0.1)})  # review
    folder = tmp_path / "none"

    off = analyze.collect_items(conn, folder, s)
    assert [i["id"] for i in off] == [1]

    on = {i["id"]: i for i in analyze.collect_items(conn, folder, s, ai_signal=True)}
    assert sorted(on) == [1, 2]
    assert on[1]["source"] == "verdict"
    assert on[2]["source"] == "ai" and on[2]["expected"] == ["match"]

    try:
        analyze.collect_items(conn, folder, ai_signal=True)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_evaluate_code_mode():
    skip_code = {**CODE_MATCH, "blockers": ["clearance"]}
    items = [
        item(1, ["match"]),
        item(2, ["match"], skip_code),
        item(3, ["skip"], decision={"seniority": ans("junior")}),
    ]
    ev = analyze.evaluate(items, settings(), mode="code")
    assert [r["got"] for r in ev["rows"]] == ["match", "skip", "match"]
    assert ev["correct"] == 1
    assert ev["by_rule"] == {"blockers": 1, "match": 1}
    assert analyze.evaluate(items, settings())["rows"][2]["got"] == "skip"


def test_by_source_counts():
    items = [
        item(1, ["match"], source="verdict"),
        item(2, ["skip"], source="verdict"),
        item(3, ["match"], source="status"),
    ]
    ev = analyze.evaluate(items, settings())
    assert ev["by_source"] == {
        "verdict": {"correct": 1, "total": 2},
        "status": {"correct": 1, "total": 1},
    }


def test_suggest_code_only_cutoff():
    items = [item(i, ["match"], CODE_SIXTY) for i in (1, 2, 3)]
    out = analyze.suggest(items, settings(), mode="code")
    ids = [s["id"] for s in out]
    assert "code_only.match_min" in ids
    assert not any(i.startswith("cutoffs.") or i.startswith("seniority") for i in ids)
    top = next(s for s in out if s["id"] == "code_only.match_min")
    assert top["path"] == ["code_only", "match_min"] and top["proposed"] <= 0.6


def director_items(n_skip=3, n_keep=0):
    skip = [
        item(i, ["skip"], title="Director, Systems Engineer", decision={"fit": ans(0.9)})
        for i in range(1, n_skip + 1)
    ]
    keep = [
        item(100 + i, ["match"], title="Director of Tools")
        for i in range(n_keep)
    ]
    return skip + keep


def test_suggest_title_words():
    out = analyze.suggest(director_items(), settings(), mode="code")
    words = [s["id"] for s in out if s["id"].startswith("code_only.title_skip_words+")]
    assert words == ["code_only.title_skip_words+director"]
    top = out[0]
    assert top["path"] == ["code_only", "title_skip_words"]
    assert top["proposed"] == ["director"] and sorted(top["fixed"]) == [1, 2, 3]
    assert top["text"] == (
        'Add "director" to code_only.title_skip_words: fixes 3 jobs, breaks 0.'
    )


def test_title_word_that_breaks_more_is_dropped():
    assert analyze.suggest_title_words(director_items(2, 3), settings()) == []
