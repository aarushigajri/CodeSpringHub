"""Runs: turn a dataset and settings into csp's SPEC, check it, start and follow runs (spec cards E5).

Everything goes through csp (decision B3); the Hub never builds Slurm commands. Claude passes
dataset IDs; this module fills in the real paths, and redact.Masker swaps them back for labels
before anything is returned.

Samples (decided 2026-12-16):
    1. a sample sheet in the dataset that has the pipeline's required columns (paths in it are
       taken relative to the dataset folder), otherwise
    2. rows built from FASTQ file names (sample = name before _S1/_L001/_R1; lanes joined
       with ";"; R2 files as fastq_2), otherwise
    3. rows given in `groups` (for pipelines whose sheet has no FASTQ columns, e.g. scRNA-seq).
    `groups` adds or overrides per-sample columns: {"A": "WT"} sets condition; {"A": {"mark":
    "H3K27me3"}} sets any column. Values from `groups` are marked as proposed in the preview.

Storage (decided 2026-12-16): needed = input size x 3 for FASTQ pipelines, x 2 for scRNA-seq,
x 1 for pipelines that take files; compared with free space where results go. Results go to
csp's default, ~/csl_results/<pipeline>/<project>.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core import user_space
from ..core.config import Settings
from ..core.errors import Forbidden, InvalidInput, NotFound, Quota
from . import csp, data
from .redact import Masker

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SCOPES = ("bsr", "nf-core", "lab", "mine")
INFERENCE_TASK = "inference"
STATE_NAMES = {"complete": "finished"}
SHEET_NAMES = ("samplesheet", "sample_sheet", "samples", "design", "metadata")
MAX_SHEET_ROWS = 5000
STORAGE_MARGIN = 0.2  # warn when less than 20% of free space would be left
DIR_SIZE_LIMIT = 50_000
_FASTQ_NAME = re.compile(
    r"^(?P<sample>.+?)(?:_S\d+)?(?:_L(?P<lane>\d{3}))?[._](?P<read>R[12]|[12])(?:_\d{3})?$"
)
_FASTQ_EXT = re.compile(r"\.(?:fastq|fq)(?:\.gz)?$", re.IGNORECASE)


# ---- labels -------------------------------------------------------------------------------------


def csp_home(cfg: Settings) -> Path:
    return cfg.csp_bin.resolve().parents[1]


def masker(cfg: Settings, *extra: tuple[str, str]) -> Masker:
    home = user_space.home_dir()  # via user_space, so tests can point it at a throwaway home
    roots = [(home, "~"), (str(Path(home).resolve()), "~")]
    roots += [(str(csp_home(cfg)), "<csp>"), (str(cfg.csp_bin.parents[1]), "<csp>")]
    return Masker([*roots, *extra])


# ---- catalog ------------------------------------------------------------------------------------


def _scope_of(p: dict[str, Any]) -> str:
    scope = str(p.get("scope") or "")
    if scope.startswith("user:"):
        return "mine"
    if scope.startswith("lab:"):
        return "lab"
    return "nf-core" if str(p.get("id", "")).startswith("nf-core/") else "bsr"


def _assays(p: dict[str, Any]) -> list[str]:
    a = p.get("assay") or []
    return [str(a)] if isinstance(a, str) else [str(x) for x in a]


def catalog(cfg: Settings, assay: str | None, organism: str | None, scope: str | None) -> dict[str, Any]:
    if scope and scope not in SCOPES:
        raise InvalidInput(f"scope must be one of {', '.join(SCOPES)}.")
    out = csp.call(cfg, "catalog")
    rows = []
    for p in out.get("pipelines", []):
        if INFERENCE_TASK in (p.get("task") or []):
            continue  # models are listed by infer_models (spec card E6)
        kind = _scope_of(p)
        if scope and kind != scope:
            continue
        if assay and assay.strip().lower() not in {a.lower() for a in _assays(p)}:
            continue
        organisms = [str(o).lower() for o in p.get("organisms", [])]
        if organism and organism.strip().lower() not in organisms and "any" not in organisms:
            continue
        description = " ".join(str(p.get("description") or "").split())
        rows.append(
            {
                "id": p["id"],
                "name": p.get("name"),
                "version": p.get("version"),
                "assay": _assays(p),
                "tasks": p.get("task", []),
                "organisms": p.get("organisms", []),
                "description": description if len(description) <= 300 else description[:299] + "…",
                "scope": kind,
            }
        )
    rows.sort(key=lambda r: (SCOPES.index(r["scope"]), r["id"]))
    return {"pipelines": rows, "csp_release": (out.get("release") or {}).get("release")}


def describe(cfg: Settings, pipeline_id: str) -> dict[str, Any]:
    from . import references

    m = csp.describe(cfg, pipeline_id)
    inputs = m.get("inputs") or {}
    sheet = inputs.get("samplesheet")
    files = inputs.get("files") or {}
    out: dict[str, Any] = {
        "id": m["id"],
        "name": m.get("name"),
        "version": m.get("version"),
        "assay": _assays(m),
        "organisms": m.get("organisms", []),
        "description": " ".join(str(m.get("description") or "").split()),
        "inputs": {
            "sample_sheet": (
                {
                    "help": " ".join(str(sheet.get("help") or "").split()),
                    "columns": {
                        c: {
                            k: v for k, v in (d or {}).items() if k in ("required", "type", "choices", "help")
                        }
                        for c, d in (sheet.get("columns") or {}).items()
                    },
                }
                if sheet
                else None
            ),
            "files": {
                n: {k: v for k, v in (d or {}).items() if k in ("required", "types", "help")}
                for n, d in files.items()
            },
        },
        "params": {
            n: {
                k: v
                for k, v in (d or {}).items()
                if k in ("type", "choices", "default", "required", "help", "min", "max")
            }
            for n, d in (m.get("params") or {}).items()
        },
        "steps": [
            {"id": s["id"], "name": s.get("name", s["id"]), "per": s.get("per", "run"), "when": s.get("when")}
            for s in m.get("steps", [])
        ],
        "outputs": [o if isinstance(o, dict) else {"path": o} for o in m.get("outputs", [])],
    }
    try:
        out["references"] = references.find(cfg, pipeline=m["id"])
    except Exception:  # noqa: BLE001 - the description is still useful without them
        out["references"] = []
    return masker(cfg).any(out)  # type: ignore[no-any-return]


# ---- building the request -----------------------------------------------------------------------


@dataclass
class Built:
    spec: dict[str, Any]
    pipeline: dict[str, Any]
    samples: list[dict[str, Any]]  # for the preview: sample, group columns, source
    sheet: str | None
    inputs: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    masker: Masker = field(default_factory=Masker)


def _read_rows(entry: data.Entry) -> list[dict[str, str]]:
    """Every row of a CSV, TSV, text or Excel sheet, as dicts (header = first row)."""
    if entry.rel.lower().endswith(".xlsx"):
        import openpyxl

        book = openpyxl.load_workbook(entry.path, read_only=True, data_only=True)
        try:
            it = book.worksheets[0].iter_rows(values_only=True)
            header = [str(h).strip() if h is not None else "" for h in next(it, ())]
            rows = []
            for row in it:
                if all(v is None for v in row):
                    continue
                rows.append(
                    {h: ("" if v is None else str(v).strip()) for h, v in zip(header, row, strict=False) if h}
                )
                if len(rows) >= MAX_SHEET_ROWS:
                    break
            return rows
        finally:
            book.close()
    text = entry.path.read_text(encoding="utf-8", errors="replace")
    first = text.splitlines()[0] if text else ""
    delim = "\t" if "\t" in first else ","
    out = []
    for r in csv.DictReader(io.StringIO(text), delimiter=delim):
        out.append({(k or "").strip(): (v or "").strip() for k, v in r.items() if k})
        if len(out) >= MAX_SHEET_ROWS:
            break
    return out


def _header(entry: data.Entry) -> list[str]:
    try:
        rows = data.table(entry, 1)
    except InvalidInput:
        return []
    return [str(c).strip() for c in rows.get("columns", [])]


def find_sheet(entries: list[data.Entry], columns: dict[str, Any]) -> data.Entry | None:
    """The dataset's sample sheet: a table with every required column of the pipeline's sheet."""
    required = {c for c, d in columns.items() if (d or {}).get("required")} | {"sample"}
    candidates = []
    for e in entries:
        if data.file_type(e.rel) != "table" or e.size > 5_000_000:
            continue
        if required <= set(_header(e)):
            name = e.rel.rsplit("/", 1)[-1].lower()
            rank = next((i for i, s in enumerate(SHEET_NAMES) if name.startswith(s)), len(SHEET_NAMES))
            candidates.append((rank, e.rel.count("/"), e.rel, e))
    return sorted(candidates, key=lambda c: c[:3])[0][3] if candidates else None


def find_design(entries: list[data.Entry]) -> data.Entry | None:
    """A CodeSpringApp design matrix: a table with `sample` and `filename` (R1,R2 for paired-end)."""
    found = []
    for e in entries:
        kind = data.file_type(e.rel)
        if kind not in ("table", "text") or e.size > 5_000_000:
            continue  # CodeSpringApp writes design_matrix.txt, tab-separated
        if kind == "text":
            try:
                with e.path.open(encoding="utf-8", errors="replace") as fh:
                    first = fh.readline()
            except OSError:
                continue
            header = [c.strip() for c in first.replace(",", "\t").split("\t")]
        else:
            header = _header(e)
        if {"sample", "filename"} <= set(header):
            name = e.rel.rsplit("/", 1)[-1].lower()
            found.append((not name.startswith("design"), e.rel.count("/"), e.rel, e))
    return sorted(found, key=lambda c: c[:3])[0][3] if found else None


def rows_from_design(design: data.Entry, entries: list[data.Entry]) -> list[dict[str, str]]:
    """Sample rows from a design matrix, as BSR's guidance writes it: `filename` is R1,R2 for
    paired-end, lanes separated by ';' (R1,R2;R1,R2). File names are found anywhere in the dataset."""
    by_name: dict[str, list[data.Entry]] = {}
    for e in entries:
        by_name.setdefault(e.rel.rsplit("/", 1)[-1], []).append(e)
    rows = []
    for r in _read_rows(design):
        files = r.pop("filename", "")
        r1: list[str] = []
        r2: list[str] = []
        for lane in [x for x in files.split(";") if x.strip()]:
            parts = [x.strip() for x in lane.split(",") if x.strip()]
            for read, name in zip((r1, r2), parts[:2], strict=False):
                hits = by_name.get(name.rsplit("/", 1)[-1], [])
                if len(hits) != 1:
                    raise InvalidInput(
                        f"The design file {design.rel} names {name!r}, which is "
                        + ("in the dataset more than once." if hits else "not in the dataset."),
                        "Correct the design file, or add a sample sheet with full paths.",
                    )
                read.append(str(hits[0].path))
        rows.append({**r, "fastq_1": ";".join(r1), "fastq_2": ";".join(r2)})
    return rows


def dataset_rows(
    entries: list[data.Entry], columns: dict[str, Any]
) -> tuple[list[dict[str, str]], str | None, str, list[str]]:
    """(rows, the sheet they came from, "sheet" or "file names", warnings): the pipeline's own sample
    sheet, else a CodeSpringApp design matrix, else FASTQ file names."""
    sheet = find_sheet(entries, columns)
    if sheet is not None:
        return _read_rows(sheet), sheet.rel, "sheet", []
    if "fastq_1" not in columns:
        return [], None, "", []
    design = find_design(entries)
    if design is not None:
        return rows_from_design(design, entries), design.rel, "sheet", []
    rows, warns = rows_from_fastqs(entries)
    return rows, None, "file names", warns


def rows_from_fastqs(entries: list[data.Entry]) -> tuple[list[dict[str, str]], list[str]]:
    """Sample rows from FASTQ names. Returns (rows, warnings)."""
    samples: dict[str, dict[str, list[tuple[str, str]]]] = {}
    bare_pairs = False
    for e in entries:
        name = e.rel.rsplit("/", 1)[-1]
        if not _FASTQ_EXT.search(name) or name.lower().startswith("undetermined"):
            continue
        base = _FASTQ_EXT.sub("", name)
        m = _FASTQ_NAME.match(base)
        if m:
            sample, read = m.group("sample"), m.group("read")[-1]
            bare_pairs |= not m.group("read").startswith("R")
            key = base[: m.start("read")] + base[m.end("read") :]
        else:
            sample, read, key = re.sub(r"(?:_S\d+)?(?:_L\d{3})?(?:_\d{3})?$", "", base), "1", base
        samples.setdefault(sample, {"1": [], "2": []})[read].append((key + "\0" + e.rel, str(e.path)))
    rows = []
    for sample in sorted(samples):
        r1 = [p for _, p in sorted(samples[sample]["1"])]
        r2 = [p for _, p in sorted(samples[sample]["2"])]
        if r2 and len(r1) != len(r2):
            raise InvalidInput(
                f"Sample {sample!r} has {len(r1)} R1 and {len(r2)} R2 files.",
                "Add a sample sheet to the dataset that pairs them.",
            )
        rows.append({"sample": sample, "fastq_1": ";".join(r1), "fastq_2": ";".join(r2)})
    warnings = []
    if bare_pairs:
        warnings.append(
            "Read pairs were matched from _1/_2 at the end of file names; check these are read 1 and 2, not replicates."
        )
    return rows, warnings


def resolve_file(cfg: Settings, user: str, value: str, default: data.Card | None) -> tuple[Path, str]:
    """A dataset file reference -> (real path, label). "ds:<user>/<name>/<file>" or a name in the dataset."""
    if value.startswith(data.PREFIX):
        parts = value[len(data.PREFIX) :].split("/", 2)
        if len(parts) < 2:
            raise InvalidInput(f"{value!r} is not a dataset file; use ds:<user>/<name>/<file>.")
        card = data.get(cfg, user, f"{data.PREFIX}{parts[0]}/{parts[1]}")
        rel = parts[2] if len(parts) == 3 else "."
    elif default is not None:
        card, rel = default, value
    else:
        raise InvalidInput(f"{value!r}: name a file in one of your datasets (ds:<user>/<name>/<file>).")
    root = card.location
    path = (root / rel).resolve() if rel not in (".", "") else root
    if path != root and root not in path.parents:
        raise InvalidInput(f"{value!r} is outside the dataset.")
    if not path.exists():
        raise InvalidInput(f"No file {rel!r} in {card.id}.", "Check with data_preview what=files.")
    label = card.id if path == root else f"{card.id}/{path.relative_to(root)}"
    return path, label


def _path_values(value: str, root: Path) -> list[Path]:
    out = []
    for part in value.split(";"):
        part = part.strip()
        if part:
            p = Path(part).expanduser()
            out.append(p if p.is_absolute() else (root / p))
    return out


def build(
    cfg: Settings,
    user: str,
    pipeline_id: str,
    card: data.Card | None,
    project: str,
    params: dict[str, Any],
    groups: dict[str, Any] | None,
    files: dict[str, str] | None,
    run_mode: str,
) -> Built:
    if not ID_RE.match(project or ""):
        raise InvalidInput(
            "project must be letters, digits, . _ - (up to 80 characters, starting with a letter or digit)."
        )
    if run_mode not in ("all", "step"):
        raise InvalidInput("run_mode must be all or step.")
    m = csp.describe(cfg, pipeline_id)
    inputs = m.get("inputs") or {}
    sheet_decl = inputs.get("samplesheet")
    files_decl = inputs.get("files") or {}
    mask = masker(cfg)
    if card is not None:
        mask.add(str(card.location), card.id)
    built = Built(spec={}, pipeline=m, samples=[], sheet=None, masker=mask)

    # samples
    rows: list[dict[str, str]] | None = None
    sources: dict[str, str] = {}
    if sheet_decl:
        if card is None:
            raise InvalidInput(f"{pipeline_id} needs a dataset (dataset_id).")
        columns = sheet_decl.get("columns") or {}
        entries, _ = data.walk(card)
        rows, built.sheet, origin, warns = dataset_rows(entries, columns)
        built.warnings += warns
        if origin == "sheet":
            for r in rows:
                for c, d in columns.items():
                    if (d or {}).get("type") == "path" and r.get(c):
                        r[c] = ";".join(str(p) for p in _path_values(r[c], card.location))
        sources = {r.get("sample", ""): origin for r in rows} if origin else {}
        rows = _apply_groups(cfg, user, rows, groups, columns, card, sources)
        if not rows:
            raise InvalidInput(
                "No samples found in this dataset.",
                "Add a sample sheet to the dataset, or give the samples in groups.",
            )
        for r in rows:
            for c, d in columns.items():
                if (d or {}).get("type") == "path" and r.get(c):
                    built.inputs += _path_values(r[c], card.location)
        built.samples = [
            {
                "sample": r.get("sample"),
                "groups": _group_columns(r, columns),
                "from": sources.get(r.get("sample", ""), "groups"),
            }
            for r in rows
        ]
    elif groups:
        raise InvalidInput(f"{pipeline_id} takes files, not samples; leave groups out.")

    # files
    resolved_files: dict[str, str] = {}
    for name, value in (files or {}).items():
        if name not in files_decl:
            raise InvalidInput(
                f"Unknown input file {name!r}.", f"Expected: {', '.join(files_decl) or 'none'}."
            )
        path, label = resolve_file(cfg, user, str(value), card)
        resolved_files[name] = str(path)
        built.inputs.append(path)
        mask.add(str(path), label)
    for name, d in files_decl.items():
        if (
            (d or {}).get("required")
            and name not in resolved_files
            and card is not None
            and len(files_decl) == 1
            and "dir" in (d.get("types") or [])
        ):
            # one required folder input and a dataset that is that folder: use the dataset itself
            resolved_files[name] = str(card.location)
            built.inputs.append(card.location)

    # parameters: file paths must come from the person's datasets
    clean_params: dict[str, Any] = {}
    decl = m.get("params") or {}
    for name, value in (params or {}).items():
        if decl.get(name, {}).get("type") == "path" and value not in (None, ""):
            path, label = resolve_file(cfg, user, str(value), card)
            clean_params[name] = str(path)
            built.inputs.append(path)
            mask.add(str(path), label)
        else:
            clean_params[name] = value

    spec: dict[str, Any] = {
        "pipeline": pipeline_id,
        "project": project,
        "params": clean_params,
        "run_mode": run_mode,
    }
    if rows is not None:
        spec["samples"] = rows
    if resolved_files:
        spec["files"] = resolved_files
    built.spec = spec
    return built


def _group_columns(row: dict[str, str], columns: dict[str, Any]) -> dict[str, str]:
    """Columns of a sample row that are not file paths (the groups and per-sample settings)."""
    paths = {c for c, d in columns.items() if (d or {}).get("type") == "path"}
    return {k: v for k, v in row.items() if k != "sample" and k not in paths and v not in ("", None)}


def _apply_groups(
    cfg: Settings,
    user: str,
    rows: list[dict[str, str]],
    groups: dict[str, Any] | None,
    columns: dict[str, Any],
    card: data.Card,
    sources: dict[str, str],
) -> list[dict[str, str]]:
    if not groups:
        return rows
    by_name = {r.get("sample", ""): r for r in rows}
    paths = {c for c, d in columns.items() if (d or {}).get("type") == "path"}
    for sample, value in groups.items():
        values = {"condition": value} if isinstance(value, str | int | float) else value
        if not isinstance(values, dict):
            raise InvalidInput(f"groups[{sample!r}] must be a group name or an object of columns.")
        row = by_name.get(sample)
        if row is None:
            if rows and any(s != "groups" for s in sources.values()):
                raise InvalidInput(
                    f"groups names a sample that isn't in the dataset: {sample!r}.",
                    f"Samples are: {', '.join(sorted(by_name)[:50])}.",
                )
            row = {"sample": sample}
            rows.append(row)
            by_name[sample] = row
        for col, v in values.items():
            col = str(col).strip()
            if col == "sample" or not re.match(r"^[A-Za-z][A-Za-z0-9_]{0,39}$", col):
                raise InvalidInput(f"groups: {col!r} is not a usable column name.")
            if col in paths:
                path, _ = resolve_file(cfg, user, str(v), card)
                row[col] = str(path)
            else:
                row[col] = str(v)
        sources[sample] = (
            "proposed" if sources.get(sample) in (None, "groups") else sources[sample] + ", proposed"
        )
    missing = [r.get("sample") for r in rows if r.get("sample") not in groups]
    if missing and len(missing) < len(rows):
        raise InvalidInput(
            "groups must cover every sample or none.", f"Missing: {', '.join(str(s) for s in missing[:20])}."
        )
    return rows


# ---- storage ------------------------------------------------------------------------------------


def input_bytes(paths: list[Path]) -> int:
    total = 0
    seen: set[Path] = set()
    for p in paths:
        if p in seen:
            continue
        seen.add(p)
        try:
            if p.is_dir():
                count = 0
                for dirpath, _dirs, names in os.walk(p):
                    for n in names:
                        total += (Path(dirpath) / n).stat().st_size
                        count += 1
                    if count > DIR_SIZE_LIMIT:
                        break
            else:
                total += p.stat().st_size
        except OSError:
            continue
    return total


def storage_factor(m: dict[str, Any]) -> int:
    declared = m.get("storage_factor")
    if isinstance(declared, int | float) and declared > 0:
        return int(declared) if float(declared).is_integer() else declared  # type: ignore[return-value]
    sheet = (m.get("inputs") or {}).get("samplesheet") or {}
    if "scRNA-seq" in _assays(m):
        return 2
    return 3 if "fastq_1" in (sheet.get("columns") or {}) else 1


def free_bytes(path: Path) -> int:
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    st = os.statvfs(p)
    return st.f_bavail * st.f_frsize


def storage(m: dict[str, Any], inputs: list[Path], results_dir: Path) -> dict[str, Any]:
    size = input_bytes(inputs)
    factor = storage_factor(m)
    needed = size * factor
    free = free_bytes(results_dir)
    out = {
        "input": data.human(size),
        "needed_estimate": data.human(needed),
        "free": data.human(free),
        "factor": factor,
        "enough": needed <= free,
        "needed_bytes": needed,
        "free_bytes": free,
    }
    if needed > free:
        raise Quota(
            f"Not enough space: this run needs about {out['needed_estimate']} (input {out['input']} x {factor}), "
            f"and {out['free']} is free where results go.",
            "Free up space in your home folder, or ask BSR about a larger results area.",
        )
    return out


# ---- plans --------------------------------------------------------------------------------------


def fingerprint(built: Built, card: data.Card | None) -> str:
    h = hashlib.sha256(json.dumps(built.spec, sort_keys=True, default=str).encode())
    if card is not None:
        h.update(data.fingerprint(card).encode())
    for p in sorted(set(built.inputs)):
        try:
            st = p.stat()
            h.update(f"{p}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
        except OSError:
            h.update(f"{p}\0missing\n".encode())
    return h.hexdigest()


def csp_plan(cfg: Settings, spec: dict[str, Any], mask: Masker) -> dict[str, Any]:
    try:
        return dict(csp.call(cfg, "plan", "-", stdin=spec, timeout=120)["plan"])
    except csp.Refused as e:
        reasons = [mask.text(x) for x in e.errors]
        raise InvalidInput("The pipeline refused this request:\n- " + "\n- ".join(reasons)) from None


# ---- run records (which dataset a run used) -----------------------------------------------------


def _records(cfg: Settings, user: str) -> Path:
    return cfg.var_dir / "users" / user / "runs"


def record(cfg: Settings, user: str, run_id: str, info: dict[str, Any]) -> None:
    folder = _records(cfg, user)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{run_id}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(info, fh)


def records(cfg: Settings, user: str) -> dict[str, dict[str, Any]]:
    folder = _records(cfg, user)
    out = {}
    for p in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return out


def check_run_id(run_id: str) -> None:
    if not ID_RE.match(run_id or ""):
        raise NotFound("No such run.", "List your runs with run_status.")


def run_masker(cfg: Settings, user: str, run_id: str, results_dir: str | None) -> Masker:
    mask = masker(cfg)
    if results_dir:
        mask.add(results_dir, "<results>")
        with contextlib.suppress(OSError):
            mask.add(str(Path(results_dir).resolve()), "<results>")
    rec = records(cfg, user).get(run_id) or {}
    if rec.get("dataset_id"):
        try:
            card = data.get(cfg, user, rec["dataset_id"])
            mask.add(str(card.location), card.id)
        except (NotFound, Forbidden):
            pass
    return mask


# ---- following runs -----------------------------------------------------------------------------


def state_name(state: str) -> str:
    return STATE_NAMES.get(state, state)


def snapshot(st: dict[str, Any]) -> tuple[Any, ...]:
    return (
        st.get("state"),
        tuple((s["step"], s["state"], tuple(sorted(s["jobs"].items()))) for s in st.get("steps", [])),
    )


def status(cfg: Settings, run_id: str, wait_seconds: int = 0, poll: float = 5.0) -> dict[str, Any]:
    check_run_id(run_id)
    st = csp.call(cfg, "status", run_id)
    if wait_seconds > 0 and st.get("state") in ("queued", "running"):
        first = snapshot(st)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
            st = csp.call(cfg, "status", run_id)
            if snapshot(st) != first:
                break
    return st


def elapsed(started: str | None, now: dt.datetime | None = None) -> str | None:
    if not started:
        return None
    try:
        t = dt.datetime.fromisoformat(started)
    except ValueError:
        return None
    now = now or (dt.datetime.now(t.tzinfo) if t.tzinfo else dt.datetime.now())
    secs = max(0, int((now - t).total_seconds()))
    h, rem = divmod(secs, 3600)
    return f"{h}h {rem // 60:02d}m" if h else f"{rem // 60}m"


def job_id_of(file: str) -> str | None:
    m = re.search(r"_(\d{3,})\.(?:out|err|log)$", file)
    return m.group(1) if m else None
