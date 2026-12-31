from types import SimpleNamespace

from jobscout._shared import db
from jobscout.app import cli
from jobscout.s03_tailor import tailor
from jobscout._shared.settings import Bullet, Profile, Role, Settings, Skill

SKILLS = {
    "Linux": Skill(aliases=["RHEL"], held=True),
    "Ansible": Skill(held=True),
    "Kubernetes": Skill(aliases=["k8s"], held=True),
    "Python": Skill(held=True),
    "Bash": Skill(held=True),
    "Terraform": Skill(),
}


def settings():
    return Settings(skills=SKILLS)


def code(required=(), preferred=(), held=()):
    return {"required": list(required), "preferred": list(preferred), "held": list(held)}


def profile(*bullets, **kw):
    role = Role(id="r", title="SE", org="Org", start="2018", end="present", bullets=list(bullets))
    return Profile(name="Ann", roles=[role], **kw)


def b(id, text="x", tags=None, extra=False):
    return Bullet(id=id, text=text, tags=tags, extra=extra)


def ids(resume):
    return [x["id"] for x in resume["roles"][0]["bullets"]]


def test_tag_bullets_fills_none_and_keeps_manual():
    p = profile(
        b("a", "Patched RHEL with Ansible"),
        b("m", "Patched RHEL", tags=["Python"]),
        b("e", "Patched RHEL", tags=[]),
    )
    out = tailor.tag_bullets(p, SKILLS)
    tags = {x.id: x.tags for x in out.roles[0].bullets}
    assert tags == {"a": ["Ansible", "Linux"], "m": ["Python"], "e": []}
    assert p.roles[0].bullets[0].tags is None  # original untouched


def test_order_by_required_then_preferred_then_original():
    p = profile(
        b("none", "nothing"),
        b("pref", "Python", ),
        b("req1", "Linux"),
        b("req2", "Linux and Ansible"),
        b("req1b", "RHEL"),
        b("req1pref", "Linux and Python"),
    )
    r = tailor.select(p, code(required=["Linux", "Ansible"], preferred=["Python"]), settings())
    assert ids(r) == ["req2", "req1pref", "req1", "req1b", "pref"]


def test_caps_at_five_bullets():
    p = profile(*[b(f"b{i}", "Linux") for i in range(8)])
    r = tailor.select(p, code(required=["Linux"]), settings())
    assert ids(r) == ["b0", "b1", "b2", "b3", "b4"]


def test_extra_bullets_only_when_matching_required():
    p = profile(
        b("base", "nothing"),
        b("extra_hit", "Terraform work", extra=True),
        b("extra_pref", "Python work", extra=True),
        b("extra_miss", "Linux work", extra=True),
    )
    r = tailor.select(p, code(required=["Terraform"], preferred=["Python"]), settings())
    assert ids(r) == ["extra_hit", "base"]
    assert ids(tailor.select(p, code(), settings())) == ["base"]


def test_manual_tags_override_text():
    p = profile(b("m", "Linux admin", tags=["Python"]), b("t", "Linux admin"))
    r = tailor.select(p, code(required=["Linux"]), settings())
    assert ids(r) == ["t", "m"]
    r = tailor.select(p, code(required=["Python"]), settings())
    assert ids(r) == ["m", "t"]


def test_skills_job_held_first_then_other_held():
    r = tailor.select(
        profile(b("a")),
        code(required=["Terraform", "Python"], preferred=["Linux"], held=["Python"]),
        settings(),
    )
    assert r["skills"] == ["Linux", "Python", "Ansible", "Bash", "Kubernetes"]


def test_resume_shape():
    p = profile(
        b("a", "Linux"),
        education=["BS"],
        certs=["RHCSA"],
        summary="S",
    )
    p.contact.email = "a@b.c"
    r = tailor.select(p, code(), settings())
    assert r["name"] == "Ann" and r["summary"] == "S"
    assert r["contact"] == {"email": "a@b.c", "phone": "", "location": "", "links": []}
    assert r["roles"][0] == {
        "title": "SE", "org": "Org", "start": "2018", "end": "present",
        "bullets": [{"id": "a", "text": "Linux"}],
    }
    assert r["education"] == ["BS"] and r["certs"] == ["RHCSA"]


# seed_skills


class FakeClient:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        msg = SimpleNamespace(content=self.reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


GOOD = "skills:\n  Terraform:\n    aliases: [TF]\n    held: false\n    kind: skill\n"


def seeded_conn():
    conn = db.connect()
    for i in range(3):
        conn.execute(
            "INSERT INTO jobs(dedup_key, description) VALUES(?, ?)",
            (f"k{i}", f"Intro{i}\nRequirements\nTerraform{i}\nPreferred\nGo"),
        )
    conn.commit()
    return conn


def snapshot(conn):
    return [tuple(r) for r in conn.execute("SELECT * FROM kv ORDER BY key")], [
        tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")
    ]


def test_seed_skills_valid_reply_with_fence_and_db_unchanged():
    conn = seeded_conn()
    before = snapshot(conn)
    client = FakeClient(f"```yaml\n{GOOD}```")
    text, errors = tailor.seed_skills(conn, 2, client=client)
    assert errors == []
    assert text == GOOD.strip()
    assert snapshot(conn) == before
    call = client.calls[0]
    assert call["model"] == "worker"
    user = call["messages"][1]["content"]
    assert "Your Name" in user  # profile yaml
    assert "Terraform2" in user and "Terraform1" in user and "Terraform0" not in user
    assert "Go" not in user.split("postings:")[1]  # only the required part
    conn.close()


def test_seed_skills_invalid_reply_returns_errors():
    conn = seeded_conn()
    before = snapshot(conn)
    bad = "skills:\n  Terraform:\n    held: maybe\n    kind: wizard\n    colour: red\n"
    text, errors = tailor.seed_skills(conn, client=FakeClient(bad))
    assert text == bad.strip()
    assert len(errors) == 3
    assert snapshot(conn) == before
    _, errors = tailor.seed_skills(conn, client=FakeClient("just prose"))
    assert errors
    conn.close()


def test_cli_seed_skills(monkeypatch, capsys):
    conn = seeded_conn()
    conn.close()
    monkeypatch.setattr(tailor.llm, "chat_client", lambda: FakeClient(GOOD))
    assert cli.main(["seed-skills", "--jobs", "5"]) == 0
    assert "Terraform" in capsys.readouterr().out
    monkeypatch.setattr(tailor.llm, "chat_client", lambda: FakeClient("skills: 3"))
    assert cli.main(["seed-skills"]) == 1
