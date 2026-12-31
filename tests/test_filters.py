import pytest

from jobscout._shared import db
from jobscout.app import runner
from jobscout.s01_collect import filters
from jobscout._shared.settings import Settings


@pytest.fixture
def conn(tmp_path):
    return db.connect(str(tmp_path / "t.db"))


def job(**kw):
    base = {
        "source": "indeed", "source_id": "1", "url": "https://x.test/1", "apply_url": None,
        "title": "Systems Engineer", "company": "Acme", "location_text": "Los Angeles, CA",
        "state": "CA", "city": "Los Angeles", "remote_type": "onsite",
        "salary_min": 150000, "salary_max": 180000, "salary_interval": "yearly",
        "salary_source": "direct_data", "description": "", "posted_at": None,
    }
    base.update(kw)
    return base


def test_title_close():
    s = Settings()
    assert filters.title_close("Senior Linux Engineer", s) == (True, True)
    assert filters.title_close("Senior Site Reliability Engineer II", s) == (True, True)
    close, exact = filters.title_close("Cloud Systems Engineer", s)
    assert close and not exact
    assert filters.title_close("Pastry Chef", s) == (False, False)


def test_kept(conn):
    assert filters.apply(job(), Settings(), conn) == (True, "")


def test_drop_blacklist(conn):
    s = Settings(companies={"blacklist": ["ACME"]})
    assert filters.apply(job(), s, conn) == (False, "blacklist")


def test_drop_not_whitelisted(conn):
    s = Settings(companies={"whitelist": ["Other"], "strict_whitelist": True})
    assert filters.apply(job(), s, conn) == (False, "not whitelisted")
    assert filters.apply(job(company="other"), s, conn) == (True, "")


def test_drop_seniority(conn):
    assert filters.apply(job(title="Junior Systems Engineer"), Settings(), conn) == (False, "seniority")
    # word boundary: "jr" must not match inside another word
    assert filters.apply(job(title="Systems Engineer Jrx"), Settings(), conn)[1] != "seniority"


def test_drop_title(conn):
    assert filters.apply(job(title="Pastry Chef"), Settings(), conn) == (False, "title")


def test_drop_location(conn):
    s = Settings()
    assert filters.apply(job(state="TX", city="Austin"), s, conn) == (False, "location")
    remote = job(remote_type="remote", state=None, location_text="Remote")
    assert filters.apply(remote, s, conn) == (True, "")
    eu = job(remote_type="remote", state=None, location_text="Remote, EU")
    assert filters.apply(eu, s, conn) == (False, "location")
    restricted = job(remote_type="remote", state="TX", location_text="Remote, TX")
    assert filters.apply(restricted, s, conn) == (False, "location")


def test_drop_pay(conn):
    s = Settings()
    assert filters.apply(job(salary_min=50, salary_max=60, salary_interval="hourly"), s, conn) == (False, "pay")
    assert filters.apply(job(salary_min=None, salary_max=None), s, conn)[0]
    est = job(salary_min=1, salary_max=2, salary_source="estimated")
    assert filters.apply(est, s, conn)[0]


def test_drop_applied(conn):
    conn.execute("INSERT INTO applied(url) VALUES(?)", ("https://x.test/apply",))
    j = job(apply_url="https://x.test/apply")
    assert filters.apply(j, Settings(), conn) == (False, "applied")


def test_unclear_goes_to_review(conn):
    j = job(remote_type="unclear")
    summary = runner.run(conn, Settings(), [j])
    assert summary["kept"] == 1
    row = conn.execute("SELECT grp, review_reason, status FROM jobs").fetchone()
    assert (row["grp"], row["review_reason"], row["status"]) == ("review", "location wording", "new")


def test_run_dedupes_and_summarizes(conn):
    s = Settings()
    jobs = [job(), job(url="https://x.test/dup"), job(title="Pastry Chef")]
    summary = runner.run(conn, s, jobs)
    assert summary["collected"] == 3 and summary["new"] == 2 and summary["kept"] == 1
    assert summary["dropped"] == {"title": 1}
    assert conn.execute("SELECT grp FROM jobs").fetchone()["grp"] == "unscored"
    again = runner.run(conn, s, [job()])
    assert again["new"] == 0 and again["kept"] == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_run_uses_source_override(conn):
    s = Settings(sources={"overrides": {"edjoin": {"titles": {"Pastry Chef": []}}}})
    jobs = [
        job(title="Pastry Chef", _collector="edjoin"),
        job(title="Pastry Chef", url="https://x.test/2", company="B"),
    ]
    summary = runner.run(conn, s, jobs)
    assert summary["kept"] == 1 and summary["dropped"] == {"title": 1}
    assert conn.execute("SELECT company FROM jobs").fetchone()["company"] == "Acme"


def test_review_reason_from_source(conn):
    runner.run(conn, Settings(), [job(_review_reason="no description (HigherEdJobs feed)")])
    row = conn.execute("SELECT grp, review_reason FROM jobs").fetchone()
    assert (row["grp"], row["review_reason"]) == ("review", "no description (HigherEdJobs feed)")


def test_higheredjobs_job_goes_to_review(conn):
    from pathlib import Path

    from jobscout.s01_collect.sources import higheredjobs

    xml = (Path(__file__).with_name("fixtures") / "higheredjobs_sample.xml").read_bytes()
    runner.run(conn, Settings(), higheredjobs.parse_feed(xml, Settings()))
    assert conn.execute("SELECT grp FROM jobs").fetchone()["grp"] == "review"
