import json
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient

from jobscout._shared import llm
from jobscout.s03_tailor import render
from jobscout.app.web.app import app

from test_escalate import FakeClient
from test_runner import AUTH, add_job, setup_env

RESUME = {
    "name": "Ann Lee",
    "contact": {
        "email": "a@b.co", "phone": "(213) 373-4253", "location": "Los Angeles, CA",
        "links": ["https://example.com/ann", "https://github.com/ann"],
    },
    "summary": "Systems engineer.",
    "roles": [{
        "title": "Engineer", "org": "Org", "start": "2020-01", "end": "present",
        "bullets": [{"id": "b1", "text": "Did a thing"}, {"id": "b2", "text": "Did more"}],
    }],
    "skills": ["Linux", "Ansible"],
    "education": ["B.S. CS, Example U"],
    "certs": ["RHCSA"],
}


def load(resume):
    return yaml.safe_load(render.to_rendercv_yaml(resume))


def test_yaml_sections():
    data = load(RESUME)
    assert data["design"] == {"theme": "classic"}
    cv = data["cv"]
    assert cv["name"] == "Ann Lee" and cv["email"] == "a@b.co"
    assert cv["location"] == "Los Angeles, CA" and cv["phone"] == "+1 213-373-4253"
    assert cv["website"] == "https://example.com/ann"
    sec = cv["sections"]
    assert list(sec) == ["summary", "experience", "skills", "certifications", "education"]
    assert sec["summary"] == ["Systems engineer."]
    assert sec["experience"] == [{
        "company": "Org", "position": "Engineer", "start_date": "2020-01",
        "end_date": "present", "highlights": ["Did a thing", "Did more"],
    }]
    assert sec["skills"] == [{"label": "Skills", "details": "Linux, Ansible"}]
    assert sec["certifications"] == ["RHCSA"] and sec["education"] == ["B.S. CS, Example U"]


def test_yaml_omits_empty():
    data = load({
        "name": "X", "contact": {"email": "", "phone": "555-0100", "location": "", "links": ["ftp://x"]},
        "summary": "", "roles": [], "skills": [], "education": [], "certs": [],
    })
    assert data["cv"] == {"name": "X", "sections": {}}


@pytest.mark.parametrize("start,end,expected", [
    ("2020-01", "present", {"start_date": "2020-01", "end_date": "present"}),
    ("2019", "2020-06-30", {"start_date": "2019", "end_date": "2020-06-30"}),
    ("2018-03", "Present", {"start_date": "2018-03", "end_date": "present"}),
    ("2018-03", "Current", {"start_date": "2018-03", "end_date": "present"}),
    ("2018-03", " now ", {"start_date": "2018-03", "end_date": "present"}),
    ("2018-03", "", {"start_date": "2018-03", "end_date": "present"}),
    ("Jan 2020", "Present", {"date": "Jan 2020 – Present"}),
    ("2018", "Spring 2020", {"date": "2018 – Spring 2020"}),
    ("", "", {}),
])
def test_date_mapping(start, end, expected):
    role = {"title": "T", "org": "O", "start": start, "end": end, "bullets": []}
    entry = load({**RESUME, "roles": [role]})["cv"]["sections"]["experience"][0]
    assert {k: v for k, v in entry.items() if k not in ("company", "position")} == expected


def test_pdf_copies_to_output(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(out))
    seen = {}

    def fake_run(cmd, check, timeout):
        seen.update(cmd=cmd, check=check, timeout=timeout)
        assert yaml.safe_load(open(cmd[2]))["cv"]["name"] == "Ann Lee"
        (tmp_path_of(cmd) / "rendercv_output").mkdir()
        (tmp_path_of(cmd) / "rendercv_output" / "Ann_Lee_CV.pdf").write_bytes(b"%PDF-fake")

    def tmp_path_of(cmd):
        from pathlib import Path
        return Path(cmd[4])

    monkeypatch.setattr(subprocess, "run", fake_run)
    path = render.pdf(RESUME, {"id": 7, "company": "Acme & Sons, Inc."})
    from datetime import datetime
    assert path == str(out / f"7-acme-sons-inc-{datetime.now():%Y%m%d}.pdf")
    assert open(path, "rb").read() == b"%PDF-fake"
    assert seen["cmd"][:3] == ["rendercv", "render", seen["cmd"][2]]
    assert seen["cmd"][5] == "--quiet" and seen["check"] is True and seen["timeout"] == 120


def test_pdf_no_output_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    with pytest.raises(FileNotFoundError):
        render.pdf(RESUME, {"id": 1, "company": "A"})


# --- routes ---

DESC = "Intro\nRequirements\nLinux, Ansible, Terraform\nPreferred\nKubernetes"
BULLET = "Managed 200 Linux servers with Ansible, so patching finished in one night."


def make_job(conn):
    return add_job(conn, description=DESC, grp="match")


def draft(summary="Systems engineer with ten years running Linux fleets.", text=BULLET,
          cover=None):
    return json.dumps({
        "summary": summary, "bullets": [{"id": "example-role-1", "text": text}],
        "cover_letter": cover,
    })


def rewrite(client, job_id, fake, monkeypatch, **form):
    monkeypatch.setattr(llm, "chat_client", lambda: fake)
    return client.post(f"/jobs/{job_id}/rewrite", data=form, auth=AUTH, follow_redirects=False)


def test_tailor_page_shows_bullets(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    assert client.get(f"/jobs/{job_id}/tailor").status_code == 401
    r = client.get(f"/jobs/{job_id}/tailor", auth=AUTH)
    assert r.status_code == 200
    assert BULLET in r.text and "Rewrite with LLM" in r.text and "cover_letter" in r.text
    assert "Tailor" in client.get(f"/jobs/{job_id}", auth=AUTH).text
    assert client.get("/jobs/999/tailor", auth=AUTH).status_code == 404


def test_rewrite_shows_diff_and_cover_letter(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    fake = FakeClient(draft(text="Managed 200 Linux servers with Ansible.", cover="Dear team"))
    r = rewrite(client, job_id, fake, monkeypatch, cover_letter="on")
    assert r.status_code == 303
    page = client.get(r.headers["location"], auth=AUTH)
    assert page.status_code == 200
    assert "diff" in page.text.lower() and "Dear team" in page.text
    assert "No problems found" in page.text and "disabled" not in page.text
    assert "Retry" in page.text


def test_rewrite_error_keeps_page_usable(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    r = rewrite(client, job_id, FakeClient(RuntimeError("boom")), monkeypatch)
    assert r.status_code == 502 and "boom" in r.text and "Rewrite with LLM" in r.text


def test_approve_refused_on_problems(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    calls = []
    monkeypatch.setattr(render, "pdf", lambda *a: calls.append(a))
    fake = FakeClient(draft(text="Managed 300 Linux servers with Terraform."))
    r = rewrite(client, job_id, fake, monkeypatch)
    page = client.get(r.headers["location"], auth=AUTH)
    assert "disabled" in page.text and "Terraform" in page.text
    tid = r.headers["location"].split("tid=")[1]
    r = client.post(f"/tailorings/{tid}/approve", auth=AUTH, follow_redirects=False)
    assert r.status_code == 400 and "Terraform" in r.text
    assert calls == []
    row = conn.execute("SELECT * FROM tailorings WHERE id=?", (tid,)).fetchone()
    assert row["approved"] == 0 and row["pdf_path"] is None
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "new"


def test_approve_clean_draft(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    out = tmp_path / "out"
    out.mkdir()
    pdf = out / "x.pdf"
    pdf.write_bytes(b"%PDF-fake")
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(out))
    got = []
    monkeypatch.setattr(render, "pdf", lambda resume, job: got.append((resume, job)) or str(pdf))
    fake = FakeClient(draft(summary="Linux engineer.", text="Managed 200 Linux servers with Ansible.",
                            cover="Dear team"))
    r = rewrite(client, job_id, fake, monkeypatch, cover_letter="on")
    tid = int(r.headers["location"].split("tid=")[1])
    r = client.post(f"/tailorings/{tid}/approve", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(f"tid={tid}")
    resume, job = got[0]
    assert resume["summary"] == "Linux engineer." and job["id"] == job_id
    texts = [b["text"] for role in resume["roles"] for b in role["bullets"]]
    assert "Managed 200 Linux servers with Ansible." in texts and BULLET not in texts
    row = conn.execute("SELECT * FROM tailorings WHERE id=?", (tid,)).fetchone()
    assert row["approved"] == 1 and row["pdf_path"] == str(pdf)
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "tailored"
    page = client.get(r.headers["location"], auth=AUTH).text
    assert f"/files/{tid}" in page and "Dear team" in page and "clipboard" in page
    assert "https://x.test/apply" in page and "Are you authorized to work in the US?" in page
    f = client.get(f"/files/{tid}", auth=AUTH)
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf"
    assert f.content == b"%PDF-fake"


def test_approve_render_failure_changes_nothing(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)

    def boom(resume, job):
        raise subprocess.CalledProcessError(1, "rendercv")

    monkeypatch.setattr(render, "pdf", boom)
    r = rewrite(client, job_id, FakeClient(draft(text="Managed 200 Linux servers.")), monkeypatch)
    tid = r.headers["location"].split("tid=")[1]
    r = client.post(f"/tailorings/{tid}/approve", auth=AUTH, follow_redirects=False)
    assert r.status_code == 502 and "PDF render failed" in r.text
    assert conn.execute("SELECT approved, pdf_path FROM tailorings").fetchone()[:] == (0, None)
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "new"
    r = client.post(f"/jobs/{job_id}/approve-plain", auth=AUTH, follow_redirects=False)
    assert r.status_code == 502
    assert conn.execute("SELECT COUNT(*) FROM tailorings").fetchone()[0] == 1


def test_approve_plain(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    client = TestClient(app)
    out = tmp_path / "out"
    out.mkdir()
    (out / "p.pdf").write_bytes(b"%PDF-plain")
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(out))
    monkeypatch.setattr(render, "pdf", lambda resume, job: str(out / "p.pdf"))
    r = client.post(f"/jobs/{job_id}/approve-plain", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    row = conn.execute("SELECT * FROM tailorings").fetchone()
    assert row["approved"] == 1 and row["pdf_path"] == str(out / "p.pdf")
    assert json.loads(row["draft_json"])["name"] == "Your Name"
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "tailored"
    assert f"/files/{row['id']}" in client.get(r.headers["location"], auth=AUTH).text
    assert client.post("/jobs/999/approve-plain", auth=AUTH).status_code == 404


def test_files_404s(monkeypatch, tmp_path):
    conn = setup_env(monkeypatch, tmp_path)
    job_id = make_job(conn)
    out = tmp_path / "out"
    out.mkdir()
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"nope")
    monkeypatch.setenv("JOBSCOUT_OUTPUT", str(out))
    ids = {}
    for name, path in {"none": None, "missing": str(out / "gone.pdf"), "outside": str(outside)}.items():
        cur = conn.execute(
            "INSERT INTO tailorings(job_id, approved, pdf_path) VALUES(?, 1, ?)", (job_id, path)
        )
        ids[name] = cur.lastrowid
    conn.commit()
    client = TestClient(app)
    assert client.get(f"/files/{ids['none']}").status_code == 401
    for tid in [*ids.values(), 999]:
        assert client.get(f"/files/{tid}", auth=AUTH).status_code == 404
