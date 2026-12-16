"""Public knowledge: page loading, cleaning, search, read, cores and the kb_ tools (spec cards E2)."""

import json
import os
import textwrap
from pathlib import Path

import pytest

from codespringhub.core.errors import Forbidden, InvalidInput, NotFound
from codespringhub.services import knowledge as kb
from codespringhub.tools.knowledge import kb_cores, kb_read, kb_search

CORES_YAML = """
cores:
- id: bsr
  name: Bioinformatics Shared Resource (BSR)
  kind: bsr
  description: Bioinformatics analysis and AI guidance.
  website: https://example.org/bsr
  contacts: [{name: Ada, email: ada@example.org}]
  on_hub: true
- id: microscopy
  name: Microscopy
  kind: core
  description: Light and electron microscopy.
  website: https://example.org/micro
  contacts: []
  on_hub: false
- id: flow-cytometry
  name: Flow Cytometry
  kind: core
  description: Cell analysis and sorting by flow cytometry.
  website: ""
  contacts: []
  on_hub: true
"""


def page(meta: str, body: str) -> str:
    return f"---\n{textwrap.dedent(meta).strip()}\n---\n\n{textwrap.dedent(body).strip()}\n"


@pytest.fixture
def knowledge(cfg):
    root = cfg.knowledge_dir
    files = {
        "bsr/shared/context.md": page(
            "title: BSR\nsource: bsr\nupdated: '2026-11-17'\nscope: public",
            """
            # BSR
            Intro line.

            ## Storage
            Plan 3x the raw data size for RNA-seq results.
            <!-- editor note: secret comment -->

            ## Conventions
            TODO: reference versions.
            - TODO: naming

            ## Contacts
            Ask Ada.
            """,
        ),
        "bsr/shared/guidance/long.md": page(
            "title: Long page\nsource: bsr\nupdated: '2026-12-01'",
            "# Long page\n\n" + "\n".join(f"Line {i} about alignment." for i in range(3000)),
        ),
        "bsr/shared/guidance/_TEMPLATE.md": page("title: Template", "# Template\ntemplate words zebra"),
        "bsr/internal/notes.md": page("title: Internal", "# Internal\nzebra internal secret"),
        "bsr/shared/internal/x.md": page("title: Hidden", "# Hidden\nzebra hidden"),
        "microscopy/shared/context.md": page(
            "title: Microscopy\nsource: microscopy",
            """
            # Microscopy
            ## What we do
            Confocal and electron microscopy.
            ## Services
            TODO: what labs can ask us for.
            """,
        ),
        "flow-cytometry/shared/context.md": page(
            "title: Flow Cytometry\nsource: flow-cytometry",
            """
            # Flow Cytometry
            ## Services
            Cell sorting on two sorters; analysis on three analysers.
            """,
        ),
        "flow-cytometry/shared/draft.md": page("title: Draft\nscope: internal", "# Draft\nzebra draft"),
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (root / "cores.yaml").write_text(CORES_YAML)
    return root


# ---- cleaning -----------------------------------------------------------------------------------


def test_clean_removes_todo_comments_and_empty_sections():
    text = kb.clean(
        "# T\n\n## A\nkeep. TODO: measure\n<!-- hide -->\n\n## B\nTODO: later\n- TODO x\n\n## C\nyes\n"
    )
    assert "hide" not in text and "TODO" not in text
    assert "## B" not in text
    assert "## A\nkeep.\n" in text and "## C\nyes" in text


def test_only_public_shared_pages_load(knowledge, cfg):
    ids = set(kb.index(cfg).pages)
    assert ids == {
        "kb:bsr/context",
        "kb:bsr/guidance/long",
        "kb:microscopy/context",
        "kb:flow-cytometry/context",
    }


# ---- search -------------------------------------------------------------------------------------


def test_search_finds_the_right_section(knowledge, cfg):
    r = kb.search(cfg, "storage for rna-seq results")
    top = r["results"][0]
    assert (top["id"], top["section"]) == ("kb:bsr/context", "Storage")
    assert "3x the raw data" in top["snippet"]
    assert len(top["snippet"]) <= kb.SNIPPET_CHARS


def test_search_never_returns_hidden_text(knowledge, cfg):
    for q in ("zebra", "secret comment", "reference versions", "template words"):
        assert kb.search(cfg, q)["results"] == [], q


def test_search_falls_back_to_any_word(knowledge, cfg):
    assert kb.search(cfg, "sorting nonsenseword")["results"][0]["id"] == "kb:flow-cytometry/context"


def test_search_filters_and_limit(knowledge, cfg):
    assert all(
        x["id"].startswith("kb:bsr/")
        for x in kb.search(cfg, "microscopy alignment storage", "bsr")["results"]
    )
    assert all(
        not x["id"].startswith("kb:bsr/") for x in kb.search(cfg, "microscopy sorting", "cores")["results"]
    )
    assert kb.search(cfg, "alignment", limit=1)["total"] == 1
    assert kb.search(cfg, "electron", core="microscopy")["results"][0]["id"] == "kb:microscopy/context"


def test_search_is_stable(knowledge, cfg):
    assert kb.search(cfg, "microscopy sorting storage") == kb.search(cfg, "microscopy sorting storage")


@pytest.mark.parametrize(
    ("args", "msg"),
    [
        ({"query": "x"}, "2 to 300"),
        ({"query": "ok words", "source": "web"}, "source"),
        ({"query": "ok words", "limit": 50}, "limit"),
        ({"query": "ok words", "core": "nope"}, "Unknown core"),
        ({"query": "!!! ???"}, "no words"),
    ],
)
def test_search_input_errors(knowledge, cfg, args, msg):
    with pytest.raises(InvalidInput, match=msg):
        kb.search(cfg, **args)


def test_index_rebuilds_when_a_page_changes(knowledge, cfg):
    assert kb.search(cfg, "pineapple")["results"] == []
    p = knowledge / "microscopy" / "shared" / "pineapple.md"
    p.write_text(page("title: Fruit", "# Fruit\npineapple imaging"))
    assert kb.search(cfg, "pineapple")["results"][0]["id"] == "kb:microscopy/pineapple"
    os.remove(p)
    assert kb.search(cfg, "pineapple")["results"] == []


# ---- read ---------------------------------------------------------------------------------------


def test_read_paging_rebuilds_the_page_exactly(knowledge, cfg):
    full = kb.index(cfg).pages["kb:bsr/guidance/long"].text
    parts, offset = [], 0
    while offset is not None:
        r = kb.read(cfg, "kb:bsr/guidance/long", None, offset, 5000)
        assert len(r["text"]) <= 5000
        parts.append(r["text"])
        offset = r["next_offset"]
    assert "".join(parts) == full
    assert len(parts) > 3


def test_read_section_and_headings(knowledge, cfg):
    r = kb.read(cfg, "kb:bsr/context", "storage", 0, 5000)
    assert r["text"].startswith("## Storage\nPlan 3x")
    assert "Contacts" not in r["text"]
    assert r["sections"] == ["Storage", "Contacts"]
    with pytest.raises(InvalidInput, match="No section") as e:
        kb.read(cfg, "kb:bsr/context", "Nope", 0, 5000)
    assert "Storage; Contacts" in e.value.fix


def test_read_errors(knowledge, cfg):
    with pytest.raises(NotFound):
        kb.read(cfg, "kb:bsr/missing", None, 0, 100)
    with pytest.raises(NotFound):
        kb.read(cfg, "bsr/context", None, 0, 100)
    with pytest.raises(Forbidden):
        kb.read(cfg, "kb:bsr/internal/notes", None, 0, 100)
    with pytest.raises(Forbidden):
        kb.read(cfg, "kb:~alice/notes", None, 0, 100)
    with pytest.raises(InvalidInput):
        kb.read(cfg, "kb:bsr/context", None, 10**6, 100)


# ---- cores --------------------------------------------------------------------------------------


def test_cores_list_and_close_match(knowledge, cfg):
    assert kb.cores(cfg)["total"] == 3
    assert kb.cores(cfg, "microscope")["cores"][0]["id"] == "microscopy"
    assert kb.cores(cfg, "flow")["cores"][0]["id"] == "flow-cytometry"
    with pytest.raises(NotFound):
        kb.cores(cfg, "quantum")


def test_core_detail_and_starter_note(knowledge, cfg):
    m = kb.cores(cfg, "microscopy")["cores"][0]
    assert m["note"] == kb.STARTER_NOTE
    assert m["services_detail"] == ""  # TODO-only section is hidden
    assert m["pages"] == [{"id": "kb:microscopy/context", "title": "Microscopy", "updated": ""}]
    f = kb.cores(cfg, "flow-cytometry")["cores"][0]
    assert "note" not in f
    assert f["services_detail"].startswith("Cell sorting")


def test_cores_service_filter(knowledge, cfg):
    assert [c["id"] for c in kb.cores(cfg, service="cell sorting")["cores"]] == ["flow-cytometry"]


def test_bsr_contacts_from_cores(knowledge, cfg):
    assert kb.bsr_contacts(cfg)["contacts"] == [{"name": "Ada", "email": "ada@example.org"}]


# ---- tools --------------------------------------------------------------------------------------


def test_kb_search_tool(knowledge, cfg):
    r = kb_search(query="storage rna-seq", source="bsr")
    assert r["ok"] and r["refs"][0] == "kb:bsr/context"
    assert r["next"][0]["tool"] == "kb_read"
    empty = kb_search(query="nothing matches this")
    assert empty["ok"] and empty["warnings"]


def test_kb_search_never_logs_the_query(knowledge, cfg):
    kb_search(query="my private question about storage")
    logged = "".join(p.read_text() for p in (cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    assert "private question" not in logged
    assert '"source":"all"' in logged


def test_kb_read_tool_pages_within_the_size_limit(knowledge, cfg):
    r = kb_read(id="kb:bsr/guidance/long")
    assert r["ok"] and r["data"]["next_offset"]
    assert len(json.dumps(r)) <= cfg.limits.max_reply_chars
    assert not any("shortened" in w for w in r["warnings"])  # paged, not truncated


def test_kb_read_tool_error(knowledge, cfg):
    r = kb_read(id="kb:bsr/internal/notes")
    assert r["error"]["code"] == "FORBIDDEN"


def test_kb_cores_tool(knowledge, cfg):
    r = kb_cores(core="bsr")
    assert r["say"].startswith("Bioinformatics Shared Resource (BSR): contact Ada (ada@example.org).")
    assert kb_cores(core="zzz")["error"]["code"] == "NOT_FOUND"


def test_migrated_repo_pages_load(monkeypatch):
    """The real knowledge folder in this repository parses and searches."""
    repo = Path(__file__).resolve().parents[1]
    from codespringhub.core.config import load_settings

    real = load_settings(env={}, install_root=repo)
    pages = kb.index(real).pages
    assert "kb:bsr/context" in pages
    assert all("TODO:" not in p.text for p in pages.values())
    assert kb.search(real, "storage")["results"]
