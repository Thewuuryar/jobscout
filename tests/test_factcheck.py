import json
from types import SimpleNamespace

import pytest

from jobscout._shared import db
from jobscout.s03_tailor import factcheck, tailor
from jobscout._shared.settings import Bullet, Profile, Role, Settings, Skill

SKILLS = {
    "Ansible": Skill(aliases=["Ansible Tower"], held=True),
    "Linux": Skill(held=True),
    "Terraform": Skill(),
}


def settings():
    return Settings(skills=SKILLS)


def profile():
    role = Role(
        id="r", title="Systems Engineer", org="Acme", start="2018", end="present",
        bullets=[
            Bullet(id="b1", text="Patched 400 Linux servers with Ansible"),
            Bullet(id="b2", text="Cut deploy time by 30%"),
        ],
    )
    return Profile(name="Ann", summary="10 years of Linux work.", roles=[role],
                   certs=["RHCE 2020"])


def resume():
    return {
        "name": "Ann", "summary": "10 years of Linux work.",
        "roles": [{"title": "SE", "org": "Acme", "start": "2018", "end": "present",
                   "bullets": [{"id": "b1", "text": "Patched 400 Linux servers with Ansible"},
                               {"id": "b2", "text": "Cut deploy time by 30%"}]}],
    }


def draft(**kw):
    d = {
        "summary": "Linux engineer with 10 years of work.",
        "bullets": [{"id": "b1", "text": "Patched 400 Linux servers with Ansible Tower."}],
        "cover_letter": None,
    }
    return {**d, **kw}


def run(d):
    return factcheck.check(d, resume(), profile(), settings())


def test_clean():
    assert run(draft(cover_letter="I have 10 years of Linux work.")) == []


def test_unheld_skill():
    d = draft(bullets=[{"id": "b1", "text": "Patched 400 servers with Terraform"}])
    problems = run(d)
    assert len(problems) == 1 and "Terraform" in problems[0]


def test_new_number_in_bullet():
    d = draft(bullets=[{"id": "b1", "text": "Patched 500 Linux servers"}])
    problems = run(d)
    assert len(problems) == 1 and "500" in problems[0]


def test_number_moved_from_another_bullet_is_flagged():
    d = draft(bullets=[{"id": "b1", "text": "Patched 400 Linux servers and cut deploy time by 30%"}])
    problems = run(d)
    assert len(problems) == 1 and "b1" in problems[0] and "30%" in problems[0]


def test_unknown_number_in_summary():
    problems = run(draft(summary="Linux engineer with 12 years of work."))
    assert len(problems) == 1 and "summary" in problems[0] and "12" in problems[0]


def test_unknown_number_in_cover_letter():
    problems = run(draft(cover_letter="I cut costs by 45%."))
    assert len(problems) == 1 and "cover letter" in problems[0] and "45%" in problems[0]


def test_trailing_punctuation_is_stripped():
    assert run(draft(summary="Linux work for 10. Then more.")) == []


def test_number_word_in_bullet_is_flagged():
    d = draft(bullets=[{"id": "b1", "text": "Patched 400 Linux servers in three sites"}])
    problems = run(d)
    assert len(problems) == 1 and "b1" in problems[0] and "3" in problems[0]


def test_number_word_matches_digit_in_original():
    role = Role(id="r", title="SE", org="Acme", start="2018", end="present",
                bullets=[Bullet(id="b1", text="Ran 5 projects at once")])
    prof = Profile(name="Ann", summary="Linux work.", roles=[role])
    res = {"name": "Ann", "summary": "Linux work.",
           "roles": [{"title": "SE", "org": "Acme", "start": "2018", "end": "present",
                      "bullets": [{"id": "b1", "text": "Ran 5 projects at once"}]}]}
    d = draft(summary="Linux work.", bullets=[{"id": "b1", "text": "Ran five projects at once"}])
    assert factcheck.check(d, res, prof, settings()) == []


def test_one_is_not_a_number():
    d = draft(bullets=[{"id": "b1", "text": "Patched 400 Linux servers with Ansible Tower, one at a time"}])
    assert run(d) == []


def test_numbers_words():
    assert factcheck.numbers("Three teams, 4 sites, Twelve hosts") == {"3", "4", "12"}


def test_banned_term():
    problems = run(draft(summary="Linux and AAP work."))
    assert len(problems) == 1 and "AAP" in problems[0]


def test_banned_term_inside_word_is_not_flagged():
    assert run(draft(summary="Linux work, then AAPL stock tools.")) == []


class FakeClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        msg = SimpleNamespace(content=self.replies.pop(0))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


JOB = {"id": 1, "title": "SRE", "company": "Globex", "description": "Requirements\nLinux"}


def make_conn():
    conn = db.connect()
    conn.execute("INSERT INTO jobs(id, dedup_key) VALUES(1, 'k')")
    conn.commit()
    return conn


def do_rewrite(client, conn, letter=False):
    return tailor.rewrite(JOB, resume(), profile(), settings(), letter, conn=conn, client=client)


def test_rewrite_stores_row():
    conn = make_conn()
    reply = json.dumps({
        "summary": "Linux engineer.",
        "bullets": [{"id": "b1", "text": "Patched 400 Linux servers so updates stayed current"}],
        "cover_letter": "Dear team",
    })
    client = FakeClient(reply)
    out = do_rewrite(client, conn, letter=True)
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["model"] == "worker" and call["response_format"] == {"type": "json_object"}
    assert "Globex" in call["messages"][1]["content"]
    assert out["cover_letter"] == "Dear team"
    row = conn.execute("SELECT * FROM tailorings WHERE id=?", (out["tailoring_id"],)).fetchone()
    assert row["job_id"] == 1 and row["created_at"]
    stored = json.loads(row["draft_json"])
    assert stored["summary"] == "Linux engineer." and stored["bullets"][0]["id"] == "b1"
    assert "<table" in row["diff_html"]
    assert "Original" in row["diff_html"] and "Rewritten" in row["diff_html"]


def test_prompt_keeps_numbers_in_their_own_bullet():
    assert "own original text" in tailor.PROMPT.read_text()


def test_prompt_forbids_new_claims_in_bullets():
    assert "do not extend it" in tailor.PROMPT.read_text()


def test_cover_letter_dropped_when_not_wanted():
    conn = make_conn()
    reply = json.dumps({"summary": "s", "bullets": [], "cover_letter": "unasked"})
    assert do_rewrite(FakeClient(reply), conn)["cover_letter"] is None


@pytest.mark.parametrize("bullets", [
    [{"id": "b1", "text": str(i)} for i in range(5)],
    [{"id": "nope", "text": "x"}],
])
def test_bad_reply_rejected(bullets):
    conn = make_conn()
    bad = json.dumps({"summary": "s", "bullets": bullets})
    good = json.dumps({"summary": "s", "bullets": [{"id": "b2", "text": "ok"}]})
    client = FakeClient(bad, good)
    out = do_rewrite(client, conn)
    assert len(client.calls) == 2 and out["bullets"][0]["id"] == "b2"
    client = FakeClient(bad, bad)
    with pytest.raises(tailor.TailorError):
        do_rewrite(client, conn)
    assert len(client.calls) == 2


def test_invalid_json_twice_raises():
    client = FakeClient("not json", "{")
    conn = make_conn()
    with pytest.raises(tailor.TailorError):
        do_rewrite(client, conn)
    assert len(client.calls) == 2
    assert conn.execute("SELECT COUNT(*) FROM tailorings").fetchone()[0] == 0
