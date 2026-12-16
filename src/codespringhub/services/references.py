"""BSR's reference genomes and annotations, from `csp references` (spec card kb_public_data).

James's csp (v1.5.0 and later) lists every reference its pipelines use, one entry per reference,
with no file paths: what it is (assembly, annotation, release, contents), its organism (csp's names,
with aliases so "worm" or "fly" still match), which pipelines use it and with which parameter
value, whether it is installed, and any problems. The Hub passes on an allowlist of those fields.
"""

from __future__ import annotations

import re
from typing import Any

from ..core.config import Settings
from ..core.errors import BackendError
from . import csp

# What Claude sees of each reference. organism_aliases (only for matching) and pipeline-internal
# settings (homer_genome, macs2_genome_size, ...) stay out; `use` repeats what details already say.
FIELDS = (
    "id",
    "name",
    "organism",
    "organism_label",
    "assembly",
    "annotation",
    "release",
    "contents",
    "pipelines",
    "default_for",
    "details",
    "available",
    "problems",
    "legacy",
    "note",
)
DETAIL_FIELDS = ("pipeline", "parameter", "value", "help")
_CSP_HINT = re.compile(r";?\s*`csp [^`]*`[^.;]*")  # "...; `csp refs` shows what is on disk." is for BSR


def _shape(ref: dict[str, Any]) -> dict[str, Any]:
    out = {k: ref[k] for k in FIELDS if k in ref}
    out["details"] = [{k: d[k] for k in DETAIL_FIELDS if k in d} for d in ref.get("details", [])]
    return out


def lookup(
    cfg: Settings, organism: str | None = None, pipeline: str | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """References matching the filters, plus csp's warnings (e.g. no reference for that organism)."""
    args = ["references"]
    if organism:
        args += ["--organism", organism.strip()]
    if pipeline:
        args += ["--pipeline", pipeline.strip()]
    try:
        reply = csp.call(cfg, *args)
    except csp.Refused as e:
        if any("unknown command" in x for x in e.errors):
            raise BackendError(
                "BSR's pipeline tool (csp) on the cluster is too old to list references (needs v1.5.0).",
                "Tell BSR.",
            ) from e
        raise
    warnings = [_CSP_HINT.sub("", str(w)).rstrip() for w in reply.get("warnings", [])]
    warnings = [w if w.endswith(".") else w + "." for w in warnings if w]
    return [_shape(r) for r in reply.get("references", [])], warnings


def find(cfg: Settings, organism: str | None = None, pipeline: str | None = None) -> list[dict[str, Any]]:
    return lookup(cfg, organism, pipeline)[0]
