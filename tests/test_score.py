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


def _last(code, decision, s):
    return score.trace_group(code, decision, s)[2][-1]


def test_trace_blockers():
    code = score.code_score(job("Requirements\nLinux and COBOL"), settings())
    step = _last(code, good_decision(), settings())
    assert (step["rule"], step["outcome"]) == ("blockers", "skip")
    assert step["detail"] == "blockers: COBOL"


def test_trace_decision():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    step = _last(code, None, s)
    assert (step["rule"], step["outcome"]) == ("decision", "unscored")


def test_trace_confidence():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    decision = {**good_decision(), "remote_usa_ok": ans(0.9, confidence=0.4)}
    grp, reason, steps = score.trace_group(code, decision, s)
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("confidence", "review")
    assert steps[-1]["detail"] == "remote_usa_ok confidence 0.40 < 0.7"
    assert grp == "review" and reason == "low confidence on remote_usa_ok"


def test_trace_seniority():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    step = _last(code, {**good_decision(), "seniority": ans("junior")}, s)
    assert (step["rule"], step["outcome"]) == ("seniority", "skip")


def test_trace_clearance():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    step = _last(code, {**good_decision(), "clearance_required": ans(0.97)}, s)
    assert (step["rule"], step["outcome"]) == ("clearance", "skip")
    assert step["detail"] == "clearance_required 0.97 >= 0.5 and you have no clearance"


def test_trace_remote():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    step = _last(code, {**good_decision(), "remote_usa_ok": ans(0.1)}, s)
    assert (step["rule"], step["outcome"]) == ("remote", "skip")
    assert step["detail"] == "remote_usa_ok 0.10 < 0.5"


def test_trace_must_have():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Ansible, Kubernetes, CISSP"), s)
    step = _last(code, {**good_decision(), "must_have_1": ans(0.9)}, s)
    assert (step["rule"], step["outcome"]) == ("must_have", "skip")
    assert step["detail"] == "must_have_1 (CISSP, cert) 0.90 >= 0.5"


def test_trace_title():
    s = settings()
    code = score.code_score(job("Requirements\nLinux"), s)
    step = _last(code, {**good_decision(), "title_relevant": ans(0.1)}, s)
    assert (step["rule"], step["outcome"]) == ("title", "skip")
    assert step["detail"] == "title_relevant 0.10 < 0.5"


def test_trace_match_passes_every_earlier_rule():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Ansible, Kubernetes"), s)
    steps = score.trace_group(code, good_decision(), s)[2]
    assert [x["outcome"] for x in steps[:-1]] == ["pass"] * (len(steps) - 1)
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("match", "match")
    assert steps[-1]["detail"] == "coverage 100% >= 75% and title exact"


def test_trace_reach():
    s = settings()
    code = score.code_score(
        job("Requirements\nLinux, Ansible, Terraform", title="Cloud Systems Engineer"), s
    )
    steps = score.trace_group(code, good_decision(), s)[2]
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("reach", "reach")
    assert steps[-2]["rule"] == "match" and steps[-2]["outcome"] == "pass"


def test_trace_fallthrough_low_coverage_and_years_short():
    s = settings()
    code = score.code_score(job("Requirements\nLinux, Terraform, CISSP"), s)
    steps = score.trace_group(code, good_decision(), s)[2]
    assert steps[-2]["rule"] == "reach" and steps[-2]["detail"] == "coverage 33% < 50%"
    assert (steps[-1]["rule"], steps[-1]["outcome"]) == ("fallthrough", "skip")
    text = "Requirements\nLinux, Ansible, Terraform\n15+ years of experience"
    code = score.code_score(job(text, title="Cloud Systems Engineer"), s)
    steps = score.trace_group(code, good_decision(), s)[2]
    assert steps[-2]["detail"] == "years short 5 > 2"


def test_trace_group_agrees_with_group():
    s = settings()
    cloud = "Cloud Systems Engineer"
    cases = [
        (job("Requirements\nLinux and COBOL"), good_decision(), s),
        (job("Linux, Ansible. Active TS/SCI required."), good_decision(), s),
        (job("Requirements\nLinux, Ansible, Kubernetes"), good_decision(), s),
        (job("Requirements\nLinux, Ansible, Terraform", title=cloud), good_decision(), s),
        (
            job("Requirements\nLinux, Ansible, Terraform\n15+ years of experience", title=cloud),
            good_decision(),
            s,
        ),
        (job("Requirements\nLinux, Terraform, CISSP"), good_decision(), s),
        (job("Requirements\nLinux"), {**good_decision(), "seniority": ans("junior")}, s),
        (job("Requirements\nLinux"), {**good_decision(), "clearance_required": ans(0.9)}, s),
        (
            job("Requirements\nLinux"),
            {**good_decision(), "clearance_required": ans(0.9)},
            settings(has_clearance=True),
        ),
        (job("Requirements\nLinux"), {**good_decision(), "remote_usa_ok": ans(0.1)}, s),
        (job("Requirements\nLinux"), {**good_decision(), "title_relevant": ans(0.1)}, s),
        (
            job("Requirements\nLinux, Ansible, Kubernetes, CISSP"),
            {**good_decision(), "must_have_1": ans(0.9)},
            s,
        ),
        (
            job("Requirements\nLinux, Ansible, Kubernetes, CISSP"),
            {**good_decision(), "must_have_1": ans(0.1)},
            s,
        ),
        (
            job("Requirements\nLinux"),
            {**good_decision(), "remote_usa_ok": ans(0.9, confidence=0.4)},
            s,
        ),
        (job("Requirements\nLinux"), None, s),
    ]
    for j, decision, st in cases:
        code = score.code_score(j, st)
        assert score.trace_group(code, decision, st)[:2] == score.group(code, decision, st)
