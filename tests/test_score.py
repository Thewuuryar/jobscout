from jobscout.s02_score import score
from jobscout._shared.settings import Settings, Skill


def settings(**kw):
    base = {
        "skills": {
            "Linux": Skill(held=True),
            "Ansible": Skill(held=True),
            "Kubernetes": Skill(held=True),
            "Terraform": Skill(),
            "CISSP": Skill(kind="cert"),
            "COBOL": Skill(never=True),
        },
    }
    base.update(kw)
    return Settings(**base)


def job(description, title="Systems Engineer"):
    return {"title": title, "description": description}


def ans(value, confidence=0.95):
    return {"value": value, "confidence": confidence}


def good_decision():
    return {"fit": ans(0.9), "seniority": ans("senior"), "title_relevant": ans(0.9)}


def test_code_score_fields():
    s = settings()
    text = (
        "Requirements\n5+ years of experience. Linux, Terraform, Ansible\n"
        "Preferred\nKubernetes"
    )
    code = score.code_score(job(text), s)
    assert code["required"] == ["Ansible", "Linux", "Terraform"]
    assert code["preferred"] == ["Kubernetes"]
    assert code["held"] == ["Ansible", "Linux"]
    assert code["missing"] == ["Terraform"]
    assert abs(code["coverage"] - 2 / 3) < 1e-9
    assert code["title_exact"] is True
    assert code["years_short"] == 0
    assert code["blockers"] == []


def test_code_score_no_required_skills():
    code = score.code_score(job("Nothing relevant"), settings())
    assert code["coverage"] == 1.0 and code["required"] == []


def test_years_short():
    code = score.code_score(job("Requires 14+ years of experience with Linux"), settings())
    assert code["years_short"] == 4


def test_blocker_never_skill():
    code = score.code_score(job("Requirements\nLinux and COBOL"), settings())
    assert code["blockers"] == ["COBOL"]
    assert score.group(code, good_decision(), settings()) == ("skip", None)


def test_never_skill_only_in_preferred_is_not_a_blocker():
    code = score.code_score(job("Requirements\nLinux\nBonus\nCOBOL"), settings())
    assert code["blockers"] == []


def test_blocker_clearance():
    text = "Linux, Ansible. Active TS/SCI required."
    code = score.code_score(job(text), settings())
    assert code["blockers"] == ["clearance"]
    assert score.group(code, good_decision(), settings()) == ("skip", None)
    assert score.code_score(job(text), settings(has_clearance=True))["blockers"] == []


def test_group_match():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Ansible, Kubernetes"), s)
    assert score.group(code, good_decision(), s) == ("match", None)


def test_group_reach():
    s = settings()
    # 2 of 3 held (0.67), title only close
    code = score.code_score(
        job("Requirements\nLinux, Ansible, Terraform", title="Cloud Systems Engineer"), s
    )
    assert code["title_exact"] is False
    assert score.group(code, good_decision(), s) == ("reach", None)


def test_group_reach_too_many_years_short_is_skip():
    s = settings()
    text = "Requirements\nLinux, Ansible, Terraform\n15+ years of experience"
    code = score.code_score(job(text, title="Cloud Systems Engineer"), s)
    assert code["years_short"] == 5
    assert score.group(code, good_decision(), s) == ("skip", None)


def test_group_skip_low_coverage():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Terraform, CISSP"), s)
    assert score.group(code, good_decision(), s) == ("skip", None)


def test_group_skip_seniority():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    decision = {**good_decision(), "seniority": ans("junior")}
    assert score.group(code, decision, s) == ("skip", None)


def test_group_skip_clearance_answer():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    decision = {**good_decision(), "clearance_required": ans(0.9)}
    assert score.group(code, decision, s) == ("skip", None)
    s2 = settings(has_clearance=True)
    assert score.group(code, decision, s2)[0] == "match"


def test_group_skip_remote_and_title_answers():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    assert score.group(code, {**good_decision(), "remote_usa_ok": ans(0.1)}, s)[0] == "skip"
    assert score.group(code, {**good_decision(), "title_relevant": ans(0.1)}, s)[0] == "skip"


def test_group_skip_missing_cert_must_have():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Ansible, Kubernetes, CISSP"), s)
    assert code["missing"] == ["CISSP"]
    decision = {**good_decision(), "must_have_1": ans(0.9)}
    assert score.group(code, decision, s) == ("skip", None)
    decision = {**good_decision(), "must_have_1": ans(0.1)}
    assert score.group(code, decision, s)[0] == "match"


def test_group_review_low_confidence():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    decision = {**good_decision(), "remote_usa_ok": ans(0.9, confidence=0.4)}
    grp, reason = score.group(code, decision, s)
    assert grp == "review" and "remote_usa_ok" in reason


def test_group_unscored():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    assert score.group(code, None, s) == ("unscored", None)
