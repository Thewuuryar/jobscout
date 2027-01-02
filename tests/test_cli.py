import logging

import pytest

from jobscout._shared import db
from jobscout.app import cli, runner
from jobscout.s01_collect import closed
from jobscout.s02_score import decide
from jobscout.s01_collect.sources import jobspy_src, usajobs


def test_import_applied_counts_new_and_ignores_dups_and_blanks(tmp_path, capsys):
    csv_file = tmp_path / "applied.csv"
    csv_file.write_text(
        "url,note\n"
        "https://a.example/1,x\n"
        "https://a.example/2,y\n"
        "https://a.example/1,dup\n"
        ",blank\n"
        "  ,spaces\n"
    )
    assert cli.main(["import-applied", str(csv_file)]) == 0
    assert "added 2" in capsys.readouterr().out

    # Second run: everything is already there.
    assert cli.main(["import-applied", str(csv_file)]) == 0
    assert "added 0" in capsys.readouterr().out

    conn = db.connect()
    urls = sorted(r["url"] for r in conn.execute("SELECT url FROM applied"))
    conn.close()
    assert urls == ["https://a.example/1", "https://a.example/2"]


def test_smoke_prints_counts_and_errors_and_writes_nothing(monkeypatch, capsys):
    seen = {}

    def fake_jobspy(settings):
        seen["titles"] = settings.titles
        seen["places"] = settings.places
        seen["n"] = settings.sources.results_per_search
        logging.getLogger("jobscout.s01_collect.sources.jobspy_src").error("search failed: boom")
        return [{"title": "a"}, {"title": "b"}]

    def fake_usajobs(settings):
        raise RuntimeError("down")

    monkeypatch.setattr(jobspy_src, "collect", fake_jobspy)
    monkeypatch.setattr(usajobs, "collect", fake_usajobs)
    monkeypatch.setenv("USAJOBS_API_KEY", "k")

    assert cli.main(["smoke"]) == 0
    out = capsys.readouterr().out
    assert "jobspy: 2 jobs, 1 errors" in out
    assert "search failed: boom" in out
    assert "usajobs: 0 jobs, 1 errors" in out
    assert "down" in out
    assert seen["n"] == 3
    assert list(seen["titles"].values()) == [[]]
    assert len(seen["places"]) == 1

    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0] == 0
    conn.close()


def test_smoke_skips_usajobs_without_key(monkeypatch, capsys):
    monkeypatch.setattr(jobspy_src, "collect", lambda s: [])
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    assert cli.main(["smoke"]) == 0
    out = capsys.readouterr().out
    assert "jobspy: 0 jobs, 0 errors" in out
    assert "usajobs" not in out


def _edjoin_job():
    return {
        "source": "edjoin", "source_id": "1", "url": "https://x.test/1", "apply_url": None,
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "state": "CA", "city": "Los Angeles", "remote_type": "onsite",
        "salary_min": 150000, "salary_max": 180000, "salary_interval": "yearly",
        "salary_source": "direct_data", "description": "", "posted_at": None,
    }


def test_collect_runs_one_source(monkeypatch, capsys):
    monkeypatch.setattr(runner, "source_list", lambda s: [("edjoin", lambda s: [_edjoin_job()])])
    assert cli.main(["collect", "--source", "edjoin"]) == 0
    assert capsys.readouterr().out.startswith("ok:")


def test_collect_refuses_when_a_run_is_active(monkeypatch, capsys):
    conn = db.connect()
    conn.execute(
        "INSERT INTO runs (started_at, status) VALUES (?, 'running')", (runner._iso(runner._now()),)
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(runner, "source_list", lambda s: pytest.fail("must not collect"))
    assert cli.main(["collect", "--source", "edjoin"]) == 1
    assert "a run is already in progress" in capsys.readouterr().out


def test_close_dry_run_prints_details_and_summary(monkeypatch, capsys):
    seen = {}

    def fake_sweep(conn, settings, now=None, sleep=None, dry_run=False):
        seen["dry_run"] = dry_run
        return {"checked": 5, "closed": 2, "unknown": 1, "details": [[7, "gone"], [9, "expired"]]}

    monkeypatch.setattr(closed, "sweep", fake_sweep)
    assert cli.main(["close", "--dry-run"]) == 0
    assert seen["dry_run"] is True
    assert capsys.readouterr().out.splitlines() == [
        "7 gone",
        "9 expired",
        "checked 5, would close 2, unknown 1",
    ]


def test_score_all_runs(monkeypatch, capsys):
    monkeypatch.setattr(decide, "run", lambda *a, **kw: None)
    assert cli.main(["score", "--all"]) == 0
    assert capsys.readouterr().out.startswith("ok:")
