"""Personal knowledge (spec cards E3), the plan store (D6), and the my_ tools."""

import datetime as dt
import json

import docx
import pytest

from codespringhub.core import plans, user_space
from codespringhub.core.errors import ConfirmRequired, NotFound, PlanExpired
from codespringhub.core.identity import current_user
from codespringhub.services import personal
from codespringhub.tools.personal import my_read, my_save, my_search


def make_pdf(text: str) -> bytes:
    """A one-page PDF with one line of text (no extra libraries)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.fixture
def space(cfg):
    sp = user_space.ensure(cfg, current_user())
    d = sp.docs_dir
    (d / "protocols").mkdir()
    (d / "protocols" / "rna.md").write_text(
        "---\ntitle: RNA extraction\n---\n# RNA extraction\n\n## Lysis\nUse TRIzol, 1 ml per 10 cm dish.\n\n## Cleanup\nColumn cleanup.\n"
    )
    (d / "ideas.txt").write_text("Try a spike-in control next time.\n")
    (d / "paper.pdf").write_bytes(make_pdf("Chromatin accessibility in neurons"))
    word = docx.Document()
    word.add_heading("Mouse colony plan", level=1)
    word.add_paragraph("Breed PPARd knockouts in March.")
    word.save(d / "colony.docx")
    (d / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0 not readable")
    (d / ".hidden.md").write_text("secret hidden")
    return sp


def user():
    return current_user()


# ---- documents and search -----------------------------------------------------------------------


def test_documents_and_types(cfg, space):
    ids = {d.id: d.type for d in personal.list_docs(space)}
    assert ids == {
        "my:context": "markdown",
        "my:docs/colony.docx": "word",
        "my:docs/ideas.txt": "text",
        "my:docs/old.doc": "other",
        "my:docs/paper.pdf": "pdf",
        "my:docs/protocols/rna.md": "markdown",
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("TRIzol lysis", "my:docs/protocols/rna.md"),
        ("spike-in control", "my:docs/ideas.txt"),
        ("chromatin accessibility neurons", "my:docs/paper.pdf"),
        ("PPARd knockouts", "my:docs/colony.docx"),
    ],
)
def test_search_every_type(cfg, space, query, expected):
    assert personal.search(cfg, user(), space, query)["results"][0]["id"] == expected


def test_hidden_files_are_not_searched(cfg, space):
    assert personal.search(cfg, user(), space, "secret hidden")["results"] == []


def test_new_file_is_found_at_once(cfg, space):
    assert personal.search(cfg, user(), space, "pomegranate")["results"] == []
    (space.docs_dir / "fruit.md").write_text("# Fruit\npomegranate assay")
    assert personal.search(cfg, user(), space, "pomegranate")["results"][0]["id"] == "my:docs/fruit.md"


def test_conversions_are_cached(cfg, space):
    personal.search(cfg, user(), space, "chromatin")
    cached = list((cfg.var_dir / "users" / user() / "converted").glob("*.txt"))
    assert len(cached) == 2  # the PDF and the Word file


# ---- read ---------------------------------------------------------------------------------------


def test_read_context_lists_documents(cfg, space):
    r = personal.read(cfg, user(), space, "my:context", None, 0, 5000)
    assert r["context_page_empty"] is True
    docs = {d["id"]: d for d in r["documents"]}
    assert docs["my:docs/protocols/rna.md"]["title"] == "RNA extraction"
    assert docs["my:docs/colony.docx"]["title"] == "Mouse colony plan"
    assert "problem" in docs["my:docs/old.doc"]
    assert "<!--" not in r["text"]  # template comments are hidden


def test_read_section_and_errors(cfg, space):
    r = personal.read(cfg, user(), space, "my:docs/protocols/rna.md", "Lysis", 0, 5000)
    assert "TRIzol" in r["text"] and "Column" not in r["text"]
    with pytest.raises(NotFound):
        personal.read(cfg, user(), space, "my:docs/missing.md", None, 0, 5000)
    with pytest.raises(NotFound):
        personal.read(cfg, user(), space, "kb:bsr/context", None, 0, 5000)
    with pytest.raises(Exception, match="can't be read"):
        personal.read(cfg, user(), space, "my:docs/old.doc", None, 0, 5000)


def test_context_is_empty():
    assert personal.context_is_empty(user_space.CONTEXT_TEMPLATE)
    assert not personal.context_is_empty(user_space.CONTEXT_TEMPLATE + "\nI study zebrafish.\n")


# ---- plans --------------------------------------------------------------------------------------


def test_plan_rules(cfg):
    p = plans.create(cfg, "alice", "my_save", {"x": 1}, "fp")
    with pytest.raises(ConfirmRequired):
        plans.load(cfg, "alice", p.id, "my_save", confirmed=False)
    with pytest.raises(NotFound):
        plans.load(cfg, "alice", p.id, "run_submit", confirmed=True)
    with pytest.raises(NotFound):
        plans.load(cfg, "alice", "../../etc/passwd", "my_save", confirmed=True)
    loaded = plans.load(cfg, "alice", p.id, "my_save", confirmed=True)
    with pytest.raises(PlanExpired):
        plans.check_unchanged(loaded, "other")
    plans.used(cfg, loaded)
    with pytest.raises(NotFound):
        plans.load(cfg, "alice", p.id, "my_save", confirmed=True)


def test_plan_expiry(cfg, monkeypatch):
    p = plans.create(cfg, "alice", "my_save", {}, "fp")
    later = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=cfg.plan_ttl_seconds + 1)
    monkeypatch.setattr(plans, "_now", lambda: later)
    with pytest.raises(PlanExpired):
        plans.load(cfg, "alice", p.id, "my_save", confirmed=True)


# ---- saving -------------------------------------------------------------------------------------


def test_edit_context_section_logic():
    raw = "# Me\n\n## Research area\nold text\n\n## Preferences\nR\n"
    new, before, after = personal.edit_context(raw, "Zebrafish fins", "research area")
    assert "## Research area\nZebrafish fins\n\n## Preferences\nR\n" in new
    assert (before, after) == ("old text", "Zebrafish fins")
    new2, before2, _ = personal.edit_context(raw, "Python", "Tools")
    assert new2.endswith("## Tools\nPython\n") and before2 == ""
    new3, _, _ = personal.edit_context(raw, "A loose line", None)
    assert new3.endswith("\n\nA loose line\n")


def test_my_save_new_note_needs_yes(cfg, space):
    r = my_save(action="new_note", title="Decision: GENCODE M39", content="Use M39 for mouse.")
    assert r["ok"] and r["data"]["plan_id"].startswith("plan_")
    assert "Save it?" in r["say"]
    target = space.docs_dir / "notes" / "decision-gencode-m39.md"
    assert not target.exists()
    assert my_save(plan_id=r["data"]["plan_id"])["error"]["code"] == "CONFIRM_REQUIRED"
    done = my_save(plan_id=r["data"]["plan_id"], confirmed=True)
    assert done["ok"] and done["data"]["id"] == "my:docs/notes/decision-gencode-m39.md"
    assert target.read_text().startswith('---\ntitle: "Decision: GENCODE M39"')
    assert target.stat().st_mode & 0o077 == 0
    assert my_save(plan_id=r["data"]["plan_id"], confirmed=True)["error"]["code"] == "NOT_FOUND"
    assert my_search(query="M39 mouse")["refs"][0] == "my:docs/notes/decision-gencode-m39.md"


def test_my_save_context_keeps_a_version(cfg, space):
    before = space.context_page.read_text()
    r = my_save(action="edit_context", content="Mouse CD8 T cells", section="Research area")
    assert r["data"]["preview"]["after"] == "Mouse CD8 T cells"
    done = my_save(plan_id=r["data"]["plan_id"], confirmed=True)
    assert "undone" in done["say"]
    assert "## Research area\nMouse CD8 T cells" in space.context_page.read_text()
    (version,) = list((space.visible / ".history" / "context.md").iterdir())
    assert version.read_text() == before
    assert my_read()["data"]["context_page_empty"] is False


def test_my_save_refuses_if_page_changed(cfg, space):
    r = my_save(action="edit_context", content="New line")
    space.context_page.write_text(space.context_page.read_text() + "\nI edited this myself.\n")
    out = my_save(plan_id=r["data"]["plan_id"], confirmed=True)
    assert out["error"]["code"] == "PLAN_EXPIRED"
    assert "New line" not in space.context_page.read_text()


def test_my_save_input_errors(cfg, space):
    assert my_save()["error"]["code"] == "INVALID_INPUT"
    assert my_save(action="new_note", content="x")["error"]["code"] == "INVALID_INPUT"
    assert my_save(action="new_note", title="t", content="x" * 50_001)["error"]["code"] == "INVALID_INPUT"


def test_nothing_personal_is_logged(cfg, space):
    my_search(query="TRIzol secret words")
    r = my_save(action="new_note", title="Private title", content="private content")
    my_save(plan_id=r["data"]["plan_id"], confirmed=True)
    my_read(id="my:docs/protocols/rna.md")
    logged = "".join(p.read_text() for p in (cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    for secret in ("TRIzol", "secret words", "Private title", "private content", "rna.md", "protocols"):
        assert secret not in logged
    calls = [json.loads(line)["attributes"] for line in logged.splitlines()]
    assert [c["gen_ai.tool.name"] for c in calls] == ["my_search", "my_save", "my_save", "my_read"]
    assert calls[2]["tool.args"] == {"confirmed": True}


def test_my_read_tool_says_when_context_is_empty(cfg, space):
    r = my_read()
    assert r["ok"] and "still empty" in r["say"]
    assert r["refs"] == ["my:context"]
