"""Registered datasets: cards that point at data on /grid/ (spec cards E4; decisions F5, F6).

A card lives in BSR's space for the person, var/users/<user>/datasets/<name>.yaml:

    id: ds:<user>/<name>        what Claude sees; never the path
    name, assay, organism, sample_count, description
    sensitivity: standard | sensitive    (sensitive = summaries only, never file contents)
    location: /grid/...         the folder; never returned to Claude
    added: YYYY-MM-DD

BSR's shared datasets (examples everyone can use) are cards in the knowledge folder,
<knowledge>/bsr/shared/datasets/<name>.yaml, with IDs ds:bsr/<name>. Everyone sees them in their
own list; nobody can change them through the Hub (BSR edits the file).

Data is never copied. Every read runs as the person, so normal cluster permissions apply, and all
work is light and capped so it is safe on the login node.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import io
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import IO, Any

import yaml

from ..core.config import Settings
from ..core.errors import BackendError, Forbidden, InvalidInput, NotFound
from . import csp

PREFIX = "ds:"
SHARED = "bsr"  # the owner part of a shared dataset's ID: ds:bsr/<name>
CARD_FIELDS = ("name", "assay", "organism", "sample_count", "description", "sensitivity")
REQUIRED_FIELDS = ("name", "assay", "organism", "sample_count", "description")
SENSITIVITY = ("standard", "sensitive")

# Assays a card may name: every assay in csp's catalog, plus these (used when csp is unreachable).
BASE_ASSAYS = (
    "bulk RNA-seq",
    "scRNA-seq",
    "bulk ATAC-seq",
    "scATAC-seq",
    "bulk ChIP-seq",
    "CUT&RUN",
    "CUT&Tag",
    "WGS",
    "WES",
    "DNA-seq",
    "amplicon",
    "CRISPR screen",
    "spatial",
    "methylation",
    "Hi-C",
    "long-read",
    "proteomics",
    "imaging",
    "other",
)

SKIP_DIRS = {"__pycache__", "node_modules", ".snakemake", "work", ".nextflow", "renv", ".Rproj.user"}
WALK_LIMIT = 50_000  # files counted for a summary before stopping
WALK_SECONDS = 10.0
READS_MAX = 10_000
READS_SECONDS = 20.0
TABLE_MAX_ROWS = 20
TABLE_MAX_COLS = 50
CELL_CHARS = 200
TABLE_COUNT_LIMIT = 1_000_000

_TYPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fastq", (".fastq", ".fq")),
    ("alignment", (".bam", ".cram", ".sam", ".bai", ".crai")),
    ("variants", (".vcf", ".bcf", ".tbi", ".csi")),
    ("table", (".csv", ".tsv", ".xlsx")),
    ("matrix", (".h5ad", ".h5", ".mtx", ".loom", ".rds")),
    ("sequence", (".fa", ".fasta", ".fna", ".2bit")),
    ("annotation", (".gtf", ".gff", ".gff3", ".bed", ".bigwig", ".bw", ".bedgraph", ".narrowpeak")),
    ("text", (".txt", ".md", ".json", ".yaml", ".yml", ".log", ".html", ".pdf", ".docx")),
)
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
_ORGANISM_RE = re.compile(r"^[a-z][a-z .()-]{0,59}$")


# ---- cards --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Card:
    id: str
    owner: str
    name: str
    location: Path
    assay: str | None
    organism: str | None
    sample_count: int | None
    description: str | None
    sensitivity: str
    added: str
    file: Path
    shared: bool = False

    @property
    def sensitive(self) -> bool:
        return self.sensitivity == "sensitive"

    def missing(self) -> list[str]:
        return [f for f in REQUIRED_FIELDS if getattr(self, f) in (None, "")]

    def public(self) -> dict[str, Any]:
        """The card as Claude sees it: no location."""
        return {
            "id": self.id,
            "name": self.name,
            "assay": self.assay,
            "organism": self.organism,
            "sample_count": self.sample_count,
            "description": self.description,
            "sensitivity": self.sensitivity,
            "added": self.added,
            **({"shared": True, "shared_by": "BSR"} if self.shared else {}),
        }


def _dir(cfg: Settings, user: str) -> Path:
    return cfg.var_dir / "users" / user / "datasets"


def _shared_dir(cfg: Settings) -> Path:
    return cfg.knowledge_dir / "bsr" / "shared" / "datasets"


def _read_card(path: Path, user: str, shared: bool = False) -> Card:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    key = path.stem
    return Card(
        id=f"{PREFIX}{user}/{key}",
        owner=user,
        name=str(data.get("name") or key),
        location=Path(str(data["location"])),
        assay=data.get("assay"),
        organism=data.get("organism"),
        sample_count=data.get("sample_count"),
        description=data.get("description"),
        sensitivity=str(data.get("sensitivity") or "standard"),
        added=str(data.get("added") or ""),
        file=path,
        shared=shared,
    )


def _cards_in(folder: Path, owner: str, shared: bool) -> list[Card]:
    out = []
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else []:
        if not _NAME_RE.match(path.stem):
            continue
        try:
            out.append(_read_card(path, owner, shared))
        except (OSError, yaml.YAMLError, KeyError):
            continue
    return out


def shared_cards(cfg: Settings) -> list[Card]:
    """BSR's shared datasets, which everyone can use."""
    return _cards_in(_shared_dir(cfg), SHARED, True)


def cards(cfg: Settings, user: str) -> list[Card]:
    """The person's own datasets, then BSR's shared ones."""
    return _cards_in(_dir(cfg, user), user, False) + shared_cards(cfg)


def get(cfg: Settings, user: str, dataset_id: str) -> Card:
    """The person's own card, or one of BSR's shared ones. Anyone else's is FORBIDDEN."""
    if not dataset_id.startswith(PREFIX) or dataset_id.count("/") != 1:
        raise NotFound(
            f"{dataset_id!r} is not a dataset ID.", "IDs look like ds:<user>/<name>; see data_list."
        )
    owner, key = dataset_id[len(PREFIX) :].split("/")
    if owner == SHARED and _NAME_RE.match(key) and (_shared_dir(cfg) / f"{key}.yaml").is_file():
        return _read_card(_shared_dir(cfg) / f"{key}.yaml", SHARED, True)
    if owner != user:
        raise Forbidden(
            "That dataset belongs to someone else.", "For now each person sees only their own data."
        )
    if not _NAME_RE.match(key):
        raise NotFound(f"No dataset {dataset_id!r}.", "See data_list.")
    path = _dir(cfg, user) / f"{key}.yaml"
    if not path.is_file():
        raise NotFound(f"No dataset {dataset_id!r}.", "See data_list.")
    return _read_card(path, user)


def fingerprint(card: Card) -> str:
    return hashlib.sha256(card.file.read_bytes()).hexdigest()


def _write_card(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)
    tmp.replace(path)


def _card_data(card: Card) -> dict[str, Any]:
    return {
        "name": card.name,
        "location": str(card.location),
        "assay": card.assay,
        "organism": card.organism,
        "sample_count": card.sample_count,
        "description": card.description,
        "sensitivity": card.sensitivity,
        "added": card.added,
    }


# ---- field checks -------------------------------------------------------------------------------


def assays(cfg: Settings) -> list[str]:
    """Allowed assay names: csp's catalog plus BASE_ASSAYS, first spelling wins."""
    names: dict[str, str] = {}
    try:
        catalog = csp.catalog(cfg)
    except Exception:  # noqa: BLE001 - the fallback list still works
        catalog = []
    for p in catalog:
        values = p.get("assay") or []
        for a in [values] if isinstance(values, str) else values:
            names.setdefault(str(a).lower(), str(a))
    for a in BASE_ASSAYS:
        names.setdefault(a.lower(), a)
    return list(names.values())


def check_fields(cfg: Settings, fields: dict[str, Any]) -> dict[str, Any]:
    """Validated and normalised card fields. Unknown fields or bad values are INVALID_INPUT."""
    unknown = sorted(set(fields) - set(CARD_FIELDS))
    if unknown:
        raise InvalidInput(
            f"Unknown card fields: {', '.join(unknown)}.", f"Fields are {', '.join(CARD_FIELDS)}."
        )
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if key == "name":
            v = str(value).strip()
            if not 1 <= len(v) <= 80:
                raise InvalidInput("name must be 1 to 80 characters.")
            out[key] = v
        elif key == "assay":
            allowed = assays(cfg)
            match = {a.lower(): a for a in allowed}.get(str(value).strip().lower())
            if match is None:
                raise InvalidInput(f"Unknown assay {value!r}.", f"Use one of: {', '.join(allowed)}.")
            out[key] = match
        elif key == "organism":
            v = " ".join(str(value).lower().split())
            if not _ORGANISM_RE.match(v):
                raise InvalidInput("organism should be a plain name, e.g. mouse, human, zebrafish.")
            out[key] = v
        elif key == "sample_count":
            if (
                isinstance(value, bool)
                or not isinstance(value, int | str)
                or not str(value).strip().isdigit()
            ):
                raise InvalidInput("sample_count must be a whole number.")
            n = int(value)
            if not 1 <= n <= 100_000:
                raise InvalidInput("sample_count must be between 1 and 100,000.")
            out[key] = n
        elif key == "description":
            v = str(value).strip()
            if len(v) > 2000:
                raise InvalidInput("description must be at most 2,000 characters.")
            out[key] = v
        elif key == "sensitivity":
            v = str(value).strip().lower()
            if v not in SENSITIVITY:
                raise InvalidInput("sensitivity must be standard or sensitive.")
            out[key] = v
    return out


def _slug(name: str) -> str:
    words = re.findall(r"[a-z0-9]+", name.lower())
    return "-".join(words)[:60].strip("-") or "dataset"


# ---- registering and updating -------------------------------------------------------------------


def register(cfg: Settings, user: str, folder: Path, fields: dict[str, Any]) -> Card:
    """Add a card for a folder the person can read (the portal picker, or codespringhub-data)."""
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise InvalidInput(f"{folder} is not a folder.")
    if not os.access(folder, os.R_OK | os.X_OK):
        raise Forbidden(f"You can't read {folder}.", "Check the folder's permissions.")
    if folder == Path("/") or len(folder.parts) < 3:
        raise InvalidInput("Pick the dataset's own folder, not a top-level one.")
    for existing in cards(cfg, user):
        if existing.location == folder and existing.shared:
            raise InvalidInput(
                f"That folder is BSR's shared dataset {existing.id}; everyone can already use it.",
                f"Use {existing.id} as it is.",
            )
        if existing.location == folder:
            raise InvalidInput(f"That folder is already registered as {existing.id}.")
    clean = check_fields(cfg, {"name": folder.name, **fields})
    base = _slug(clean["name"])
    key, n = base, 2
    while (_dir(cfg, user) / f"{key}.yaml").exists():
        key, n = f"{base[:56]}-{n}", n + 1
    data = {
        "name": clean["name"],
        "location": str(folder),
        "assay": clean.get("assay"),
        "organism": clean.get("organism"),
        "sample_count": clean.get("sample_count"),
        "description": clean.get("description"),
        "sensitivity": clean.get("sensitivity", "standard"),
        "added": dt.date.today().isoformat(),
    }
    path = _dir(cfg, user) / f"{key}.yaml"
    _write_card(path, data)
    return _read_card(path, user)


def changes(card: Card, clean: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Fields that would change: {field: {"before": x, "after": y}}."""
    return {k: {"before": getattr(card, k), "after": v} for k, v in clean.items() if getattr(card, k) != v}


def check_editable(card: Card) -> None:
    if card.shared:
        raise Forbidden(
            "That's one of BSR's shared datasets, so its card can't be changed here.",
            "Ask BSR if something on it is wrong.",
        )


def update(card: Card, clean: dict[str, Any]) -> Card:
    check_editable(card)
    data = _card_data(card)
    data.update(clean)
    _write_card(card.file, data)
    return _read_card(card.file, card.owner)


# ---- files --------------------------------------------------------------------------------------


def _ext(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".gz"):
        lower = lower[:-3]
    return PurePath(lower).suffix


def file_type(name: str) -> str:
    ext = _ext(name)
    for kind, exts in _TYPES:
        if ext in exts:
            return kind
    return "other"


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


@dataclass(frozen=True)
class Entry:
    rel: str
    path: Path
    size: int


def _readable_root(card: Card) -> Path:
    root = card.location
    if not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
        raise BackendError(
            "This dataset's folder can't be read any more (it was moved, deleted or its permissions changed).",
            "Re-pick the folder in the portal, or ask BSR.",
        )
    return root


def walk(card: Card, limit: int = WALK_LIMIT, seconds: float = WALK_SECONDS) -> tuple[list[Entry], bool]:
    """Files under the dataset (hidden files and tool caches skipped). Returns (entries, complete)."""
    root = _readable_root(card)
    start = time.monotonic()
    out: list[Entry] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            p = Path(dirpath) / name
            try:
                size = p.stat().st_size
            except OSError:
                continue
            out.append(Entry(str(p.relative_to(root)), p, size))
            if len(out) >= limit or time.monotonic() - start > seconds:
                return out, False
    return out, True


def summary(entries: list[Entry], complete: bool) -> dict[str, Any]:
    by_type: dict[str, dict[str, Any]] = {}
    for e in entries:
        t = by_type.setdefault(file_type(e.rel), {"count": 0, "bytes": 0})
        t["count"] += 1
        t["bytes"] += e.size
    for t in by_type.values():
        t["size"] = human(t["bytes"])
    total = sum(e.size for e in entries)
    return {
        "files": len(entries),
        "total_size": human(total),
        "total_bytes": total,
        "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1]["bytes"])),
        "complete": complete,
    }


def find_file(card: Card, name: str | None) -> Entry:
    if not name:
        raise InvalidInput(
            "Give file=<name> from the files listing.", "Call data_preview with what=files first."
        )
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts or any(part.startswith(".") for part in rel.parts):
        raise InvalidInput("file must be a name from the files listing.")
    root = _readable_root(card)
    path = root / rel
    if not path.is_file():
        raise InvalidInput(f"No file {name!r} in this dataset.", "Call data_preview with what=files.")
    return Entry(str(rel), path, path.stat().st_size)


# ---- reads (FASTQ) ------------------------------------------------------------------------------

_MATE = re.compile(r"(?<=[._])(R?)([12])(?=[._])")


def mate_of(rel: str, names: set[str]) -> str | None:
    """The other file of a read pair (…_R1_… ↔ …_R2_…, …_1.fastq ↔ …_2.fastq), if present."""
    folder, _, base = rel.rpartition("/")
    for m in reversed(list(_MATE.finditer(base))):
        other = "2" if m.group(2) == "1" else "1"
        cand = base[: m.start(2)] + other + base[m.end(2) :]
        full = f"{folder}/{cand}" if folder else cand
        if full in names:
            return full
    return None


def _counting_open(path: Path) -> tuple[IO[str], Any]:
    raw = path.open("rb")
    if path.name.lower().endswith(".gz"):
        return io.TextIOWrapper(gzip.GzipFile(fileobj=raw), encoding="ascii", errors="replace"), raw
    return io.TextIOWrapper(raw, encoding="ascii", errors="replace"), raw


def _two_figures(x: float) -> int:
    """Round an estimate to two significant figures (1,234,567 -> 1,200,000)."""
    if x < 100:
        return round(x)
    digits = len(str(int(x))) - 2
    return int(round(x, -digits))


def reads(
    entry: Entry, mate: str | None, max_reads: int = READS_MAX, seconds: float = READS_SECONDS
) -> dict[str, Any]:
    """Statistics from at most the first max_reads reads. Never returns sequences or names."""
    lengths: list[int] = []
    q_sum = q_bases = q30 = 0
    start = time.monotonic()
    text, raw = _counting_open(entry.path)
    reached_end = False
    try:
        with text:
            while len(lengths) < max_reads:
                header = text.readline()
                if not header:
                    reached_end = True
                    break
                seq = text.readline().rstrip("\r\n")
                plus = text.readline()
                qual = text.readline().rstrip("\r\n")
                if not header.startswith("@") or not plus.startswith("+") or len(qual) != len(seq):
                    raise InvalidInput(f"{entry.rel!r} doesn't look like a FASTQ file.")
                lengths.append(len(seq))
                for ch in qual:
                    q = ord(ch) - 33
                    q_sum += q
                    q30 += q >= 30
                q_bases += len(qual)
                if time.monotonic() - start > seconds:
                    break
            consumed = raw.tell()
    except (OSError, EOFError, gzip.BadGzipFile) as e:
        raise InvalidInput(f"{entry.rel!r} could not be read as FASTQ ({type(e).__name__}).") from e
    n = len(lengths)
    if n == 0:
        raise InvalidInput(f"{entry.rel!r} has no reads.")
    if reached_end:
        count: dict[str, Any] = {"reads": n, "reads_exact": True}
    else:
        count = {
            "reads_estimate": _two_figures(entry.size / consumed * n) if consumed else None,
            "reads_exact": False,
        }
    return {
        "file": entry.rel,
        "size": human(entry.size),
        "reads_sampled": n,
        **count,
        "length": {"min": min(lengths), "mean": round(sum(lengths) / n, 1), "max": max(lengths)},
        "paired": mate is not None,
        "mate": mate,
        "quality": {
            "encoding": "Phred+33",
            "mean_phred": round(q_sum / q_bases, 1) if q_bases else None,
            "percent_q30": round(100 * q30 / q_bases, 1) if q_bases else None,
        },
        "note": (
            f"From the first {n:,} reads"
            + ("" if reached_end else "; the total is estimated from file size")
            + ". Sequences are never shown."
        ),
    }


# ---- tables -------------------------------------------------------------------------------------


def _cell(value: Any) -> str:
    s = "" if value is None else str(value)
    return s if len(s) <= CELL_CHARS else s[: CELL_CHARS - 1] + "…"


def table(entry: Entry, rows: int) -> dict[str, Any]:
    """Column names and the first rows of a CSV, TSV, text or Excel table."""
    ext = _ext(entry.rel)
    if ext == ".xlsx":
        return _excel(entry, rows)
    if ext not in (".csv", ".tsv", ".txt"):
        raise InvalidInput(f"{entry.rel!r} is not a table (CSV, TSV, text or Excel).")
    opener = gzip.open if entry.rel.lower().endswith(".gz") else open
    try:
        with opener(entry.path, "rt", encoding="utf-8", errors="replace", newline="") as fh:
            sample = fh.read(64_000)
            fh.seek(0)
            if ext == ".tsv":
                delim = "\t"
            elif ext == ".csv":
                delim = ","
            else:
                try:
                    delim = csv.Sniffer().sniff(sample, delimiters=",\t;| ").delimiter
                except csv.Error:
                    delim = "\t"
            reader = csv.reader(fh, delimiter=delim)
            header = next(reader, [])
            first: list[list[str]] = []
            total = 0
            for row in reader:
                total += 1
                if len(first) < rows:
                    first.append([_cell(v) for v in row[:TABLE_MAX_COLS]])
                if total >= TABLE_COUNT_LIMIT:
                    break
    except (OSError, EOFError, gzip.BadGzipFile, csv.Error) as e:
        raise InvalidInput(f"{entry.rel!r} could not be read as a table ({type(e).__name__}).") from e
    return {
        "file": entry.rel,
        "columns": [_cell(c) for c in header[:TABLE_MAX_COLS]],
        "n_columns": len(header),
        "rows": first,
        "n_rows": total if total < TABLE_COUNT_LIMIT else f"{TABLE_COUNT_LIMIT:,}+",
    }


def _excel(entry: Entry, rows: int) -> dict[str, Any]:
    import openpyxl

    try:
        book = openpyxl.load_workbook(entry.path, read_only=True, data_only=True)
    except Exception as e:
        raise InvalidInput(f"{entry.rel!r} could not be read as Excel ({type(e).__name__}).") from e
    try:
        sheet = book.worksheets[0]
        it = sheet.iter_rows(values_only=True)
        header = [_cell(v) for v in next(it, ())][:TABLE_MAX_COLS]
        first: list[list[str]] = []
        total = 0
        for row in it:
            if all(v is None for v in row):
                continue
            total += 1
            if len(first) < rows:
                first.append([_cell(v) for v in row[:TABLE_MAX_COLS]])
        return {
            "file": entry.rel,
            "sheet": sheet.title,
            "sheets": len(book.worksheets),
            "columns": header,
            "n_columns": len(header),
            "rows": first,
            "n_rows": total,
        }
    finally:
        book.close()


# ---- pipelines that fit -------------------------------------------------------------------------


def fitting_pipelines(cfg: Settings, card: Card) -> list[dict[str, Any]]:
    if not card.assay:
        return []
    out = []
    for p in csp.catalog(cfg):
        values = p.get("assay") or []
        names = {str(a).lower() for a in ([values] if isinstance(values, str) else values)}
        organisms = {str(o).lower() for o in p.get("organisms", [])}
        if card.assay.lower() not in names:
            continue
        if card.organism and organisms and "any" not in organisms and card.organism not in organisms:
            continue
        out.append({"id": p["id"], "name": p.get("name"), "scope": p.get("scope")})
    out.sort(key=lambda p: (p["scope"] != "bsr", not str(p["id"]).startswith("bsr/"), p["id"]))
    return out
