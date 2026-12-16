"""Personal knowledge: the person's context page and documents in ~/CodeSpring/ (spec cards E3; F1, F3).

    ~/CodeSpring/context.md            ->  my:context
    ~/CodeSpring/docs/<path>.<ext>     ->  my:docs/<path>.<ext>

Markdown, plain text, PDF and Word (.docx) are readable. PDF and Word are converted to text once
and the text is cached in the person's BSR space; the original is never changed. Search is the
same in-memory full-text index as public knowledge, one per person, rebuilt when a file changes.

Saving (my_save) only ever creates a new note or edits the context page, after a confirmed plan,
and keeps the previous version in ~/CodeSpring/.history/ so it can be undone.

This runs as the person, inside their own folders. Nothing here is logged.
"""

from __future__ import annotations

import datetime as dt
import errno
import hashlib
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.config import Settings
from ..core.errors import BackendError, InvalidInput, NotFound, Quota
from ..core.user_space import UserSpace
from .knowledge import SNIPPET_CHARS, Section, _fts_query, sections_of, split_front_matter

CONTEXT_ID = "my:context"
DOC_PREFIX = "my:docs/"
TYPES = {".md": "markdown", ".markdown": "markdown", ".txt": "text", ".pdf": "pdf", ".docx": "word"}
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_DOCS = 2000
MAX_SAVE_CHARS = 50_000
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_H1 = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
_ANY_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)


# ---- documents ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Doc:
    id: str
    path: Path
    type: str
    size: int
    mtime_ns: int

    @property
    def updated(self) -> str:
        return dt.datetime.fromtimestamp(self.mtime_ns / 1e9, dt.UTC).date().isoformat()


def list_docs(space: UserSpace) -> list[Doc]:
    docs: list[Doc] = []
    if space.context_page.is_file():
        st = space.context_page.stat()
        docs.append(Doc(CONTEXT_ID, space.context_page, "markdown", st.st_size, st.st_mtime_ns))
    if space.docs_dir.is_dir():
        for path in sorted(space.docs_dir.rglob("*")):
            rel = path.relative_to(space.docs_dir)
            if any(part.startswith((".", "~$")) for part in rel.parts) or not path.is_file():
                continue
            kind = TYPES.get(path.suffix.lower(), "other")
            st = path.stat()
            docs.append(Doc(DOC_PREFIX + rel.as_posix(), path, kind, st.st_size, st.st_mtime_ns))
            if len(docs) > MAX_DOCS:
                break
    return docs


def _strip_comments(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _COMMENT.sub("", text)).strip() + "\n"


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError("the PDF is password-protected")
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(p for p in pages if p)


def _word_text(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    lines: list[str] = []
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = (para.style.name if para.style is not None else "") or ""
        m = re.match(r"Heading (\d)", style)
        if style == "Title":
            lines.append(f"# {text}")
        elif m:
            lines.append("#" * min(6, int(m.group(1)) + 1) + f" {text}")
        else:
            lines.append(text)
    for table in document.tables:
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n\n".join(lines)


def _cache_path(cfg: Settings, user: str, doc: Doc) -> Path:
    key = hashlib.sha256(f"{doc.id}\0{doc.mtime_ns}\0{doc.size}".encode()).hexdigest()[:32]
    return cfg.var_dir / "users" / user / "converted" / f"{key}.txt"


@dataclass(frozen=True)
class Loaded:
    doc: Doc
    title: str
    text: str
    sections: tuple[Section, ...]
    problem: str | None = None


def load(cfg: Settings, user: str, doc: Doc) -> Loaded:
    """The document as text, or a reason it can't be read."""
    if doc.type == "other":
        return Loaded(
            doc, doc.path.name, "", (), "this file type can't be read (Markdown, text, PDF, Word only)"
        )
    if doc.size > MAX_FILE_BYTES:
        return Loaded(doc, doc.path.name, "", (), "the file is larger than 20 MB")
    try:
        if doc.type in ("markdown", "text"):
            raw = doc.path.read_text(encoding="utf-8", errors="replace")
            meta, body = split_front_matter(raw) if doc.type == "markdown" else ({}, raw)
            text = _strip_comments(body) if doc.id == CONTEXT_ID else body
        else:
            cache = _cache_path(cfg, user, doc)
            if cache.is_file():
                text = cache.read_text(encoding="utf-8")
            else:
                text = _pdf_text(doc.path) if doc.type == "pdf" else _word_text(doc.path)
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(text, encoding="utf-8")
            meta = {}
    except Exception as e:  # noqa: BLE001 - one unreadable file must not break search
        return Loaded(doc, doc.path.name, "", (), f"could not be read ({type(e).__name__})")
    if doc.type in ("pdf", "word") and not text.strip():
        return Loaded(
            doc, doc.path.name, "", (), "no text found (a scanned PDF needs text recognition first)"
        )
    h1 = _H1.search(text) or _ANY_HEADING.search(text)
    title = str(meta.get("title") or (h1.group(1) if h1 else "") or doc.path.stem)
    if doc.id == CONTEXT_ID:
        title = str(meta.get("title") or "My context")
    return Loaded(doc, title, text, sections_of(text))


def context_is_empty(text: str) -> bool:
    """True while the context page has only headings (the template)."""
    _, body = split_front_matter(text)
    return not [
        ln for ln in _strip_comments(body).splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    ]


# ---- index --------------------------------------------------------------------------------------


@dataclass
class _Index:
    fingerprint: tuple[Any, ...]
    docs: dict[str, Loaded]
    db: sqlite3.Connection


_lock = threading.Lock()
_cache: dict[str, _Index] = {}

_SEARCH_SQL = (
    "SELECT doc_id, heading, snippet(sections, 2, '', '', ' ... ', 40) AS snip,"
    " bm25(sections, 5.0, 3.0, 1.0) AS score FROM sections WHERE sections MATCH ?"
    " ORDER BY score, doc_id, CAST(ord AS INTEGER) LIMIT ?"
)


def index(cfg: Settings, user: str, space: UserSpace) -> _Index:
    docs = list_docs(space)
    fp = tuple((d.id, d.mtime_ns, d.size) for d in docs)
    key = str(space.visible)
    with _lock:
        cur = _cache.get(key)
        if cur is not None and cur.fingerprint == fp:
            return cur
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.execute(
            "CREATE VIRTUAL TABLE sections USING fts5("
            "title, heading, body, doc_id UNINDEXED, ord UNINDEXED, tokenize='porter unicode61')"
        )
        loaded: dict[str, Loaded] = {}
        for d in docs:
            item = load(cfg, user, d)
            loaded[d.id] = item
            for i, sec in enumerate(item.sections):
                db.execute(
                    "INSERT INTO sections VALUES (?,?,?,?,?)",
                    (item.title, sec.heading, item.text[sec.start : sec.end], d.id, i),
                )
        db.commit()
        cur = _Index(fp, loaded, db)
        _cache[key] = cur
        return cur


def search(cfg: Settings, user: str, space: UserSpace, query: str, limit: int = 8) -> dict[str, Any]:
    query = query.strip()
    if not 2 <= len(query) <= 300:
        raise InvalidInput("query must be 2 to 300 characters.", "Give a few words to search for.")
    if not 1 <= limit <= 20:
        raise InvalidInput("limit must be 1 to 20.")
    if not re.search(r"\w", query):
        raise InvalidInput("query has no words to search for.")
    idx = index(cfg, user, space)
    rows: list[Any] = []
    for joiner in ("AND", "OR"):
        rows = idx.db.execute(_SEARCH_SQL, [_fts_query(query, joiner), limit]).fetchall()
        if rows:
            break
    results = []
    for doc_id, heading, snip, _ in rows:
        item = idx.docs[doc_id]
        results.append(
            {
                "id": doc_id,
                "title": item.title,
                "section": heading,
                "snippet": " ".join(snip.split())[:SNIPPET_CHARS],
                "updated": item.doc.updated,
            }
        )
    return {"results": results, "total": len(results)}


def read(
    cfg: Settings, user: str, space: UserSpace, doc_id: str, section: str | None, offset: int, chunk: int
) -> dict[str, Any]:
    if doc_id != CONTEXT_ID and not doc_id.startswith(DOC_PREFIX):
        raise NotFound(f"{doc_id!r} is not one of your documents.", "IDs look like my:context or my:docs/...")
    idx = index(cfg, user, space)
    item = idx.docs.get(doc_id)
    if item is None:
        raise NotFound(
            "You have no document with that ID.", "Search with my_search, or read my:context for the list."
        )
    if item.problem:
        raise InvalidInput(
            f"{item.doc.path.name}: {item.problem}.", "Save it as PDF with text, Word (.docx) or text."
        )
    headings = [s.heading for s in item.sections if s.heading]
    text = item.text
    if section:
        wanted = section.strip().lstrip("#").strip().lower()
        match = next((s for s in item.sections if s.heading.lower() == wanted), None)
        if match is None:
            raise InvalidInput(f"No section {section!r} here.", "Sections: " + "; ".join(headings))
        text = item.text[match.start : match.end]
    if offset < 0 or offset > len(text):
        raise InvalidInput("offset is outside the document.", "Use next_offset from the previous reply.")
    end = min(len(text), offset + chunk)
    if end < len(text):
        cut = text.rfind("\n", offset + chunk // 2, end)
        if cut != -1:
            end = cut + 1
    out: dict[str, Any] = {
        "id": doc_id,
        "title": item.title,
        "type": item.doc.type,
        "updated": item.doc.updated,
        "sections": headings,
        "section": section or None,
        "text": text[offset:end],
        "next_offset": end if end < len(text) else None,
    }
    if doc_id == CONTEXT_ID:
        out["context_page_empty"] = context_is_empty(space.context_page.read_text(encoding="utf-8"))
        out["documents"] = [
            {
                "id": d.doc.id,
                "title": d.title,
                "type": d.doc.type,
                "updated": d.doc.updated,
                **({"problem": d.problem} if d.problem else {}),
            }
            for d in idx.docs.values()
            if d.doc.id != CONTEXT_ID
        ]
    return out


# ---- saving -------------------------------------------------------------------------------------


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slug(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return "-".join(words)[:60].strip("-") or "note"


def _check_content(content: str) -> None:
    if not content.strip():
        raise InvalidInput("content is empty.", "Give the text to save.")
    if len(content) > MAX_SAVE_CHARS:
        raise InvalidInput(f"content is longer than {MAX_SAVE_CHARS:,} characters.", "Save a shorter note.")


def note_target(space: UserSpace, title: str) -> Path:
    base = space.docs_dir / "notes"
    name = slug(title)
    path = base / f"{name}.md"
    n = 2
    while path.exists():
        path = base / f"{name}-{n}.md"
        n += 1
    return path


def note_text(title: str, content: str, today: str) -> str:
    safe_title = title.replace('"', "'")
    body = content.strip()
    if not body.startswith("# "):
        body = f"# {title}\n\n{body}"
    return f'---\ntitle: "{safe_title}"\nsource: me\nupdated: "{today}"\nscope: personal\n---\n\n{body}\n'


def _split_context_section(raw: str, section: str) -> tuple[int, int, int] | None:
    """(heading line start, body start, body end) of '## section' in raw, or None."""
    wanted = section.strip().lstrip("#").strip().lower()
    lines = raw.splitlines(keepends=True)
    pos = 0
    found: tuple[int, int] | None = None
    for line in lines:
        stripped = line.strip()
        if found is None and stripped.startswith("## ") and stripped[3:].strip().lower() == wanted:
            found = (pos, pos + len(line))
        elif found is not None and (stripped.startswith("## ") or stripped.startswith("# ")):
            return found[0], found[1], pos
        pos += len(line)
    return (found[0], found[1], len(raw)) if found else None


def edit_context(raw: str, content: str, section: str | None) -> tuple[str, str, str]:
    """(new page text, before, after) for adding to or replacing a section of the context page."""
    content = content.strip() + "\n"
    if section:
        span = _split_context_section(raw, section)
        if span:
            _, body_start, body_end = span
            before = raw[body_start:body_end]
            return (
                raw[:body_start] + content + "\n" + raw[body_end:].lstrip("\n"),
                before.strip(),
                content.strip(),
            )
        heading = section.strip().lstrip("#").strip()
        return raw.rstrip("\n") + f"\n\n## {heading}\n{content}", "", f"## {heading}\n{content}".strip()
    return raw.rstrip("\n") + f"\n\n{content}", "", content.strip()


def _history_path(space: UserSpace, target: Path) -> Path:
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    rel = target.relative_to(space.visible)
    return space.visible / ".history" / rel / f"{stamp}{target.suffix}"


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        tmp.replace(path)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise Quota(
                "Your home folder is full.", "Free some space in your home folder, then try again."
            ) from e
        raise BackendError("The note could not be saved.") from e


def save_version(space: UserSpace, target: Path) -> str | None:
    """Copy the current file into .history/ before it changes. Returns the version name."""
    if not target.is_file():
        return None
    hist = _history_path(space, target)
    _write_private(hist, target.read_text(encoding="utf-8"))
    return hist.name


def fingerprint_context(space: UserSpace) -> str:
    return _sha(space.context_page.read_text(encoding="utf-8")) if space.context_page.is_file() else "absent"


def fingerprint_note(target: Path) -> str:
    return "absent" if not target.exists() else "exists"


def plan_note(
    space: UserSpace, title: str | None, content: str | None
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    if not title or not title.strip():
        raise InvalidInput("title is required for a new note.")
    _check_content(content or "")
    target = note_target(space, title.strip())
    today = dt.datetime.now(dt.UTC).date().isoformat()
    text = note_text(title.strip(), content or "", today)
    rel = target.relative_to(space.visible).as_posix()
    payload = {"action": "new_note", "rel": rel, "text": text}
    preview = {
        "action": "new_note",
        "id": DOC_PREFIX + target.relative_to(space.docs_dir).as_posix(),
        "text": text,
    }
    return payload, fingerprint_note(target), preview


def plan_context(
    space: UserSpace, content: str | None, section: str | None
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    _check_content(content or "")
    raw = space.context_page.read_text(encoding="utf-8")
    new, before, after = edit_context(raw, content or "", section)
    payload = {"action": "edit_context", "text": new}
    preview = {
        "action": "edit_context",
        "id": CONTEXT_ID,
        "section": section,
        "before": before,
        "after": after,
    }
    return payload, _sha(raw), preview


def apply(space: UserSpace, payload: dict[str, Any]) -> dict[str, Any]:
    if payload["action"] == "new_note":
        target = space.visible / payload["rel"]
        if target.exists():
            raise InvalidInput("A note with that name appeared since the plan.", "Make a new plan.")
        _write_private(target, payload["text"])
        return {"id": DOC_PREFIX + target.relative_to(space.docs_dir).as_posix(), "version": None}
    target = space.context_page
    version = save_version(space, target)
    _write_private(target, payload["text"])
    return {"id": CONTEXT_ID, "version": version}
