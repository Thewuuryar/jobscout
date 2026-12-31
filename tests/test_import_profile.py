import json
from types import SimpleNamespace

import httpx
import openai
import pdfplumber
import pytest

from jobscout._shared import db
from jobscout.app import cli
from jobscout.s03_tailor import tailor
from jobscout._shared.settings import Profile, save_profile


class FakeClient:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        msg = SimpleNamespace(content=self.reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


GOOD = (
    "name: Jane Doe\n"
    "roles:\n"
    "  - id: r1\n"
    "    title: Engineer\n"
    "    org: Acme\n"
    "    start: '2020'\n"
    "    end: present\n"
    "    bullets:\n"
    "      - id: b1\n"
    "        text: Patched servers with Ansible Tower\n"
)


def kv_rows():
    conn = db.connect()
    try:
        return [tuple(r) for r in conn.execute("SELECT * FROM kv ORDER BY key")]
    finally:
        conn.close()


@pytest.fixture
def fake(monkeypatch):
    def make(reply):
        client = FakeClient(reply)
        monkeypatch.setattr(tailor.llm, "chat_client", lambda: client)
        return client

    return make


def test_valid_yaml_printed_without_errors_and_profile_unchanged(fake, tmp_path, capsys):
    conn = db.connect()
    assert save_profile(conn, "name: Saved Person\n") == []
    conn.close()
    before = kv_rows()
    (tmp_path / "resume.txt").write_text("Jane Doe, Engineer at Acme", encoding="utf-8")
    (tmp_path / "notes.md").write_text("Patched servers with Ansible Tower", encoding="utf-8")
    client = fake(f"```yaml\n{GOOD}```")
    assert cli.main(["import-profile", str(tmp_path / "resume.txt"), str(tmp_path / "notes.md")]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == GOOD.strip()
    assert "error" not in out.err
    assert kv_rows() == before
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["model"] == "worker"
    system, user = call["messages"][0]["content"], call["messages"][1]["content"]
    assert json.dumps(Profile.model_json_schema()) in system
    assert "word for word" in system and "never AAP" in system
    assert "resume.txt" in user and "Jane Doe, Engineer at Acme" in user
    assert "notes.md" in user and "Patched servers" in user


def test_invalid_yaml_prints_errors_and_exits_1(fake, tmp_path, capsys):
    before = kv_rows()
    f = tmp_path / "resume.txt"
    f.write_text("anything", encoding="utf-8")
    fake("roles: 3\n")
    assert cli.main(["import-profile", str(f)]) == 1
    out = capsys.readouterr()
    assert "roles: 3" in out.out
    assert "error: name:" in out.err and "error: roles:" in out.err
    assert kv_rows() == before


def test_model_error_prints_one_line_and_exits_1(fake, tmp_path, capsys):
    f = tmp_path / "resume.txt"
    f.write_text("anything", encoding="utf-8")
    client = fake(GOOD)

    def boom(**kw):
        raise openai.APIConnectionError(
            request=httpx.Request("POST", "http://litellm/v1/chat/completions")
        )

    client.chat.completions.create = boom
    assert cli.main(["import-profile", str(f)]) == 1
    out = capsys.readouterr()
    assert out.err.startswith("error: model call failed:")
    assert "Traceback" not in out.err
    assert out.out == ""


def test_missing_file_errors_without_model_call(fake, tmp_path, capsys):
    client = fake(GOOD)
    good = tmp_path / "a.txt"
    good.write_text("x", encoding="utf-8")
    assert cli.main(["import-profile", str(good), str(tmp_path / "nope.txt")]) == 1
    assert "nope.txt" in capsys.readouterr().err
    assert client.calls == []


def test_pdf_goes_through_pdfplumber(fake, tmp_path, monkeypatch):
    opened = []

    class Page:
        def extract_text(self):
            return "PDF resume text"

    class Pdf:
        pages = [Page(), Page()]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(path):
        opened.append(str(path))
        return Pdf()

    monkeypatch.setattr(pdfplumber, "open", fake_open)
    f = tmp_path / "cv.PDF"
    f.write_bytes(b"%PDF-not-real")
    client = fake(GOOD)
    assert cli.main(["import-profile", str(f)]) == 0
    assert opened == [str(f)]
    user = client.calls[0]["messages"][1]["content"]
    assert "cv.PDF" in user and "PDF resume text\nPDF resume text" in user
