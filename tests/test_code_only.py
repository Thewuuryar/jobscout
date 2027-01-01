from jobscout._shared import db
from jobscout._shared.settings import (
    CodeOnly, Cutoffs, Settings, load_settings, save_settings, set_ai_enabled,
    settings_text,
)
from jobscout.s02_score import score
from tests.test_score import job, settings


def _trace(description, s=None, title="Systems Engineer"):
    s = s or settings()
    code = score.code_score(job(description, title=title), s)
    return score.trace_group_code(code, s, title)


def test_defaults():
    assert Settings().ai_enabled is True
    c, o = Cutoffs(), CodeOnly()
    assert (o.match_min, o.reach_min, o.reach_max_years_short) == (
        c.match_min, c.reach_min, c.reach_max_years_short,
    )
    assert o.title_skip_words == []


def test_blockers():
    grp, reason, steps = _trace("Requirements\nLinux and COBOL")
    assert (grp, reason) == ("skip", None)
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("blockers", "skip")
    assert steps[0] == {
        "rule": "mode", "outcome": "pass", "detail": "code only: no model answers used",
    }


def test_title_skip():
    s = settings(code_only=CodeOnly(title_skip_words=["Director"]))
    grp, _, steps = _trace("Requirements\nLinux, Ansible", s, title="Director of IT")
    assert grp == "skip"
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("title_skip", "skip")
    assert steps[-1]["detail"] == 'title has "Director"'


def test_match():
    grp, _, steps = _trace("Requirements\nLinux, Ansible, Kubernetes")
    assert grp == "match"
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("match", "match")
    assert steps[-1]["detail"] == "coverage 100% >= 75% and title exact"
    assert steps[-2] == {"rule": "title_skip", "outcome": "pass", "detail": "no skip words"}


def test_reach():
    grp, _, steps = _trace(
        "Requirements\nLinux, Ansible, Terraform", title="Cloud Systems Engineer"
    )
    assert grp == "reach"
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("reach", "reach")


def test_fallthrough():
    grp, reason, steps = _trace("Requirements\nLinux, Terraform, CISSP")
    assert (grp, reason) == ("skip", None)
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("fallthrough", "skip")
    assert steps[-2]["detail"] == "coverage 33% < 50%"


def test_title_skip_whole_word():
    def skipped(word, title):
        s = settings(code_only=CodeOnly(title_skip_words=[word]))
        return _trace("Requirements\nLinux, Ansible, Kubernetes", s, title=title)[2][-1][
            "rule"
        ] == "title_skip"

    assert skipped("Director", "Director of IT")
    assert skipped("director", "IT Director")
    assert not skipped("Director", "Directory Services Engineer")


def test_uses_code_only_cutoffs():
    s = settings(
        cutoffs=Cutoffs(match_min=0.99),
        code_only=CodeOnly(match_min=0.5),
    )
    # 3 of 5 required held (0.6), title exact
    code = score.code_score(
        job("Requirements\nLinux, Ansible, Kubernetes, Terraform, CISSP"), s
    )
    assert code["coverage"] == 0.6 and code["title_exact"] is True
    grp, _, steps = score.trace_group_code(code, s, "Systems Engineer")
    assert grp == "match"
    assert steps[-1]["rule"] == "match"


def test_no_decision_needed():
    s = settings()
    for text in ("Requirements\nLinux, Ansible, Kubernetes", "Requirements\nLinux, Terraform, CISSP"):
        code = score.code_score(job(text), s)
        grp, reason, _ = score.trace_group_code(code, s, "Systems Engineer")
        assert grp in ("match", "reach", "skip")
        assert reason is None


def test_set_ai_enabled_keeps_comments(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    assert save_settings(conn, settings_text(conn) + "# my note\n") == []
    assert set_ai_enabled(conn, False) == []
    assert load_settings(conn).ai_enabled is False
    assert "# my note" in settings_text(conn)
    assert set_ai_enabled(conn, True) == []
    assert load_settings(conn).ai_enabled is True
    assert "# my note" in settings_text(conn)
    text = "\n".join(
        ln for ln in settings_text(conn).splitlines() if not ln.startswith("ai_enabled:")
    )
    assert save_settings(conn, text) == []
    assert "ai_enabled:" not in settings_text(conn)
    assert set_ai_enabled(conn, False) == []
    assert settings_text(conn).endswith("\nai_enabled: false\n")
    assert load_settings(conn).ai_enabled is False
