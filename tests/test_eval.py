import json

import pytest

from jobscout._shared import db
from jobscout.app import cli

CODE_MATCH = {
    "blockers": [], "missing": [], "coverage": 0.9, "title_exact": True, "years_short": 0,
}
CODE_SKIP = {
    "blockers": ["clearance"], "missing": [], "coverage": 0.9, "title_exact": True,
    "years_short": 0,
}


def _write(folder, name, label, code, decision=None):
    data = {"score_json": json.dumps(code), "decision_json": json.dumps(decision), "label": label}
    (folder / f"{name}.json").write_text(json.dumps(data))


def test_eval_prints_matrix_and_accuracy(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "labeled"
    folder.mkdir()
    monkeypatch.setenv("JOBSCOUT_LABELED", str(folder))
    _write(folder, "1", "match", CODE_MATCH, {})  # grouped match: correct
    _write(folder, "2", "reach", CODE_SKIP, {})  # grouped skip: wrong
    _write(folder, "3", "skip", CODE_MATCH, None)  # unscored: other

    assert cli.main(["eval"]) == 0
    lines = capsys.readouterr().out.splitlines()
    rows = {line.split()[0]: line.split()[1:] for line in lines[1:4]}
    assert rows == {
        "match": ["1", "0", "0", "0"],
        "reach": ["0", "0", "1", "0"],
        "skip": ["0", "0", "0", "1"],
    }
    assert lines[-1] == "accuracy: 1/3 = 33%"


def test_eval_empty_or_missing_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOBSCOUT_LABELED", str(tmp_path / "missing"))
    assert cli.main(["eval"]) == 0
    assert capsys.readouterr().out.strip() == "0 labeled jobs"
    (tmp_path / "missing").mkdir()
    assert cli.main(["eval"]) == 0
    assert capsys.readouterr().out.strip() == "0 labeled jobs"


def test_label_writes_file_with_label_and_stored_json(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "labeled"
    monkeypatch.setenv("JOBSCOUT_LABELED", str(folder))
    conn = db.connect()
    conn.execute(
        "INSERT INTO jobs (id, dedup_key, title, score_json, decision_json) VALUES (?,?,?,?,?)",
        (7, "k7", "SRE", json.dumps(CODE_MATCH), json.dumps({"seniority": {"value": "mid"}})),
    )
    conn.commit()
    conn.close()

    assert cli.main(["label", "7", "reach"]) == 0
    data = json.loads((folder / "7.json").read_text())
    assert data["label"] == "reach"
    assert data["title"] == "SRE"
    assert data["score_json"] == json.dumps(CODE_MATCH)
    assert data["decision_json"] == json.dumps({"seniority": {"value": "mid"}})


def test_label_unknown_job_fails(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "labeled"
    monkeypatch.setenv("JOBSCOUT_LABELED", str(folder))
    assert cli.main(["label", "99", "match"]) != 0
    assert "error" in capsys.readouterr().err
    assert not folder.exists()


def test_label_rejects_unknown_label():
    with pytest.raises(SystemExit):
        cli.main(["label", "1", "maybe"])
