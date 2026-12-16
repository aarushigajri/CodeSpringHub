"""Public knowledge: BSR's and the core facilities' shared pages (spec cards E2; F4, F7).

Pages are Markdown files with a front matter block, one per page:

    knowledge/<core>/shared/<path>.md      ->  page ID  kb:<core>/<path>
    knowledge/cores.yaml                   ->  the core facility list

Only shared/ sections with scope public are ever loaded. internal/, private/ and members/ are
never read here. TODO lines, "TODO: ..." to the end of a line, and HTML comments are removed before Claude sees anything.

Search is SQLite full-text (FTS5) over page sections, built in memory and rebuilt whenever a
page changes (checked on every call: a few dozen file stats). Nothing is written to disk, so
every person's Hub process can search without shared write access.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..core.config import Settings
from ..core.errors import Forbidden, InvalidInput, NotFound

ID_PREFIX = "kb:"
SNIPPET_CHARS = 300
_CLOSED_PARTS = {"internal", "private", "members", "_suggestions"}
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TODO = re.compile(r"^\s*(?:[-*>]\s*)*TODO\b")  # a line that is a TODO
_INLINE_TODO = re.compile(r"\s*\bTODO:.*$")  # "... text. TODO: measure" keeps "... text."
_WORD = re.compile(r"\w+", re.UNICODE)


# ---- pages ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Section:
    heading: str  # "" for the text before the first sub-heading
    level: int
    start: int  # character offset in Page.text
    end: int


@dataclass(frozen=True)
class Page:
    id: str
    core: str
    title: str
    source: str
    updated: str
    path: Path
    text: str
    sections: tuple[Section, ...] = field(default_factory=tuple)


def split_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---", 4)
    if end == -1:
        return {}, raw
    meta = yaml.safe_load(raw[4:end]) or {}
    body = raw[end + 4 :].lstrip("\n")
    return (meta if isinstance(meta, dict) else {}), body


def clean(body: str) -> str:
    """Remove HTML comments, TODO lines, and headings left with nothing under them."""
    lines = [_INLINE_TODO.sub("", ln) for ln in _COMMENT.sub("", body).splitlines() if not _TODO.match(ln)]
    lines = [ln for ln in lines if ln.strip() not in ("-", "*", ">")]
    out: list[str] = []
    for i, line in enumerate(lines):
        m = _HEADING.match(line)
        if m:
            level = len(m.group(1))
            has_content = False
            for nxt in lines[i + 1 :]:
                n = _HEADING.match(nxt)
                if n and len(n.group(1)) <= level:
                    break
                if nxt.strip() and not n:
                    has_content = True
                    break
                if n:
                    has_content = True  # a deeper heading; it decides for itself
                    break
            if not has_content and level > 1:
                continue
        out.append(line)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text + "\n" if text else ""


def sections_of(text: str) -> tuple[Section, ...]:
    marks: list[tuple[int, int, str]] = []  # (offset, level, heading)
    offset = 0
    for line in text.splitlines(keepends=True):
        m = _HEADING.match(line.rstrip("\n"))
        if m and len(m.group(1)) >= 2:
            marks.append((offset, len(m.group(1)), m.group(2)))
        offset += len(line)
    out: list[Section] = []
    first = marks[0][0] if marks else len(text)
    if text[:first].strip():
        out.append(Section("", 1, 0, first))
    for i, (start, level, heading) in enumerate(marks):
        end = len(text)
        for later_start, later_level, _ in marks[i + 1 :]:
            if later_level <= level:
                end = later_start
                break
        out.append(Section(heading, level, start, end))
    return tuple(out)


def page_id(core: str, rel: Path) -> str:
    return f"{ID_PREFIX}{core}/{rel.with_suffix('').as_posix()}"


def load_page(path: Path, core: str, rel: Path) -> Page | None:
    meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    if meta.get("scope", "public") != "public":
        return None
    text = clean(body)
    title = str(meta.get("title") or rel.stem)
    return Page(
        id=page_id(core, rel),
        core=core,
        title=title,
        source=str(meta.get("source") or core),
        updated=str(meta.get("updated") or ""),
        path=path,
        text=text,
        sections=sections_of(text),
    )


def page_files(root: Path) -> list[tuple[Path, str, Path]]:
    """(file, core, path inside shared/) for every public page candidate, in a stable order."""
    found = []
    for shared in sorted(root.glob("*/shared")):
        core = shared.parent.name
        if core.startswith((".", "_")):
            continue
        for path in sorted(shared.rglob("*.md")):
            rel = path.relative_to(shared)
            if any(p.startswith((".", "_")) or p in _CLOSED_PARTS for p in rel.parts):
                continue
            found.append((path, core, rel))
    return found


# ---- index --------------------------------------------------------------------------------------


@dataclass
class _Index:
    fingerprint: tuple[Any, ...]
    pages: dict[str, Page]
    db: sqlite3.Connection


_lock = threading.Lock()
_cache: dict[Path, _Index] = {}


def _fingerprint(root: Path, files: list[tuple[Path, str, Path]]) -> tuple[Any, ...]:
    stats = []
    for path, _, _ in files:
        st = path.stat()
        stats.append((str(path), st.st_mtime_ns, st.st_size))
    cores = root / "cores.yaml"
    if cores.is_file():
        st = cores.stat()
        stats.append((str(cores), st.st_mtime_ns, st.st_size))
    return tuple(stats)


def _build(root: Path, files: list[tuple[Path, str, Path]], fingerprint: tuple[Any, ...]) -> _Index:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute(
        "CREATE VIRTUAL TABLE sections USING fts5("
        "title, heading, body, page_id UNINDEXED, core UNINDEXED, ord UNINDEXED,"
        " tokenize='porter unicode61')"
    )
    pages: dict[str, Page] = {}
    for path, core, rel in files:
        page = load_page(path, core, rel)
        if page is None or not page.text:
            continue
        pages[page.id] = page
        for i, sec in enumerate(page.sections):
            db.execute(
                "INSERT INTO sections VALUES (?,?,?,?,?,?)",
                (page.title, sec.heading, page.text[sec.start : sec.end], page.id, core, i),
            )
    db.commit()
    return _Index(fingerprint, pages, db)


def index(cfg: Settings) -> _Index:
    root = cfg.knowledge_dir
    files = page_files(root)
    fp = _fingerprint(root, files)
    with _lock:
        cur = _cache.get(root)
        if cur is None or cur.fingerprint != fp:
            cur = _build(root, files, fp)
            _cache[root] = cur
        return cur


# ---- search ---------------------------------------------------------------------------------------


_SEARCH_SQL = (
    "SELECT page_id, heading, snippet(sections, 2, '', '', ' ... ', 40) AS snip,"
    " bm25(sections, 5.0, 3.0, 1.0) AS score FROM sections"
    " WHERE sections MATCH ?"
    " AND (? = 'all' OR (? = 'bsr' AND core = 'bsr') OR (? = 'cores' AND core != 'bsr'))"
    " AND (? IS NULL OR core = ?)"
    " ORDER BY score, page_id, CAST(ord AS INTEGER) LIMIT ?"
)


def _fts_query(query: str, joiner: str) -> str:
    words = _WORD.findall(query.lower())
    return f" {joiner} ".join(f'"{w}"' for w in words)


def search(
    cfg: Settings, query: str, source: str = "all", core: str | None = None, limit: int = 8
) -> dict[str, Any]:
    query = query.strip()
    if not 2 <= len(query) <= 300:
        raise InvalidInput("query must be 2 to 300 characters.", "Give a few words to search for.")
    if source not in ("all", "bsr", "cores"):
        raise InvalidInput("source must be all, bsr or cores.")
    if not 1 <= limit <= 20:
        raise InvalidInput("limit must be 1 to 20.")
    idx = index(cfg)
    if core is not None and core not in {p.core for p in idx.pages.values()}:
        raise InvalidInput(f"Unknown core {core!r}.", "Use kb_cores to find the core's ID.")
    if not _WORD.search(query):
        raise InvalidInput("query has no words to search for.")

    params = [source, source, source, core, core, limit]
    rows: list[Any] = []
    for joiner in ("AND", "OR"):  # all words first; any word if nothing matches all
        rows = idx.db.execute(_SEARCH_SQL, [_fts_query(query, joiner), *params]).fetchall()
        if rows:
            break
    results = []
    for pid, heading, snip, _ in rows:
        page = idx.pages[pid]
        results.append(
            {
                "id": pid,
                "title": page.title,
                "section": heading,
                "snippet": " ".join(snip.split())[:SNIPPET_CHARS],
                "source": page.source,
                "updated": page.updated,
            }
        )
    return {"results": results, "total": len(results)}


# ---- read -----------------------------------------------------------------------------------------


def _check_id(page_id_: str) -> None:
    if not page_id_.startswith(ID_PREFIX):
        raise NotFound(f"{page_id_!r} is not a knowledge page ID.", "IDs look like kb:bsr/context.")
    parts = page_id_[len(ID_PREFIX) :].split("/")
    if any(p in _CLOSED_PARTS or p.startswith("~") for p in parts):
        raise Forbidden("That page is not public.", "Ask the core or BSR directly.")


def read(cfg: Settings, page_id_: str, section: str | None, offset: int, chunk: int) -> dict[str, Any]:
    _check_id(page_id_)
    idx = index(cfg)
    page = idx.pages.get(page_id_)
    if page is None:
        raise NotFound(f"No page {page_id_}.", "Search with kb_search to find the right ID.")
    headings = [s.heading for s in page.sections if s.heading]
    text = page.text
    if section:
        wanted = section.strip().lstrip("#").strip().lower()
        match = next((s for s in page.sections if s.heading.lower() == wanted), None)
        if match is None:
            raise InvalidInput(f"No section {section!r} on this page.", "Sections: " + "; ".join(headings))
        text = page.text[match.start : match.end]
    if offset < 0 or offset > len(text):
        raise InvalidInput("offset is outside the page.", "Use next_offset from the previous reply.")
    end = min(len(text), offset + chunk)
    if end < len(text):
        cut = text.rfind("\n", offset + chunk // 2, end)
        if cut != -1:
            end = cut + 1
    return {
        "id": page.id,
        "title": page.title,
        "source": page.source,
        "updated": page.updated,
        "sections": headings,
        "section": section or None,
        "text": text[offset:end],
        "next_offset": end if end < len(text) else None,
    }


# ---- cores ----------------------------------------------------------------------------------------


def load_cores(cfg: Settings) -> list[dict[str, Any]]:
    path = cfg.knowledge_dir / "cores.yaml"
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = []
    for c in data.get("cores") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        out.append(
            {
                "id": str(c["id"]),
                "name": str(c.get("name", c["id"])),
                "kind": str(c.get("kind", "core")),
                "description": str(c.get("description", "")).strip(),
                "website": str(c.get("website", "")),
                "contacts": [
                    {"name": str(p.get("name", "")), "email": str(p.get("email", ""))}
                    for p in c.get("contacts") or []
                    if isinstance(p, dict)
                ],
                "on_hub": bool(c.get("on_hub", False)),
            }
        )
    return out


def _section_text(page: Page | None, heading: str) -> str:
    if page is None:
        return ""
    for s in page.sections:
        if s.heading.lower() == heading:
            body = page.text[s.start : s.end].split("\n", 1)
            return body[1].strip() if len(body) > 1 else ""
    return ""


def _match_core(cores: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    w = wanted.strip().lower()
    for c in cores:
        if w in (c["id"].lower(), c["name"].lower()):
            return c
    contains = [c for c in cores if w and (w in c["name"].lower() or w in c["id"].lower())]
    if len(contains) == 1:
        return contains[0]
    names = {c["name"].lower(): c for c in cores} | {c["id"].lower(): c for c in cores}
    close = difflib.get_close_matches(w, list(names), n=1, cutoff=0.75)
    if close:
        return names[close[0]]
    # One word close to a word of exactly one core's name ("microscope" -> Microscopy).
    hits = {
        c["id"]: c
        for c in cores
        for word in _WORD.findall(c["name"].lower())
        if len(word) > 3 and difflib.SequenceMatcher(None, w, word).ratio() >= 0.8
    }
    if len(hits) == 1:
        return next(iter(hits.values()))
    suggestions = [c["name"] for c in contains][:5] or [
        names[n]["name"] for n in difflib.get_close_matches(w, list(names), n=3, cutoff=0.4)
    ]
    raise NotFound(
        f"No core facility matches {wanted!r}.",
        ("Did you mean: " + ", ".join(suggestions) + "?") if suggestions else "List all with kb_cores.",
    )


STARTER_NOTE = (
    "This core is not on CodeSpringHub yet: its page is a starter BSR made from CSHL's public list "
    "and may be incomplete. Check its website or contact the core."
)


def cores(cfg: Settings, core: str | None = None, service: str | None = None) -> dict[str, Any]:
    idx = index(cfg)
    registry = load_cores(cfg)
    pages_by_core: dict[str, list[Page]] = {}
    for page in idx.pages.values():
        pages_by_core.setdefault(page.core, []).append(page)

    def context(c: dict[str, Any]) -> Page | None:
        return idx.pages.get(f"{ID_PREFIX}{c['id']}/context")

    def summary(c: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": c["id"],
            "name": c["name"],
            "services": c["description"],
            "website": c["website"],
            "contacts": c["contacts"],
            "on_hub": c["on_hub"],
            "shared_pages": len(pages_by_core.get(c["id"], [])),
        }

    if core:
        c = _match_core(registry, core)
        out = summary(c)
        out["services_detail"] = _section_text(context(c), "services")
        out["pages"] = [
            {"id": p.id, "title": p.title, "updated": p.updated}
            for p in sorted(pages_by_core.get(c["id"], []), key=lambda p: p.id)
        ]
        if not c["on_hub"]:
            out["note"] = STARTER_NOTE
        return {"cores": [out], "total": 1}

    chosen = registry
    if service:
        words = _WORD.findall(service.lower())
        if not words:
            raise InvalidInput("service needs at least one word.")

        def text_of(c: dict[str, Any]) -> str:
            return " ".join([c["name"], c["description"], _section_text(context(c), "services")]).lower()

        chosen = [c for c in registry if all(w in text_of(c) for w in words)]
    return {"cores": [summary(c) for c in chosen], "total": len(chosen)}


def bsr_contacts(cfg: Settings) -> dict[str, Any]:
    for c in load_cores(cfg):
        if c["kind"] == "bsr":
            return {"team": c["name"], "contacts": c["contacts"], "website": c["website"]}
    return {"team": "Bioinformatics Shared Resource (BSR)", "contacts": [], "website": ""}
