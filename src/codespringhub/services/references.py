"""BSR's reference genomes and annotations, as the pipelines declare them (spec card kb_public_data).

Interim source, until csp has its own references command (to agree with James): every BSR
pipeline's reference parameter (genome, species or assembly) from `csp describe`, plus the labels
in a pipeline's references.tsv when it has one. Only keys, labels and organisms are read; file
paths never leave this module.
"""

from __future__ import annotations

import csv
import threading
import time
from pathlib import Path
from typing import Any

from ..core.config import Settings
from . import csp

REF_PARAMS = ("genome", "species", "assembly")
CACHE_SECONDS = 600
_NOT_REFERENCES = {"auto", "same", "custom", "none", ""}  # parameter values that are not a reference
_ORGANISMS = {"human", "mouse", "maize", "rat", "zebrafish", "fly", "worm", "yeast", "arabidopsis"}

_lock = threading.Lock()
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _labels(cfg: Settings, pipeline_id: str) -> dict[str, dict[str, str]]:
    tsv = Path(cfg.csp_bin).resolve().parents[1] / "pipelines" / pipeline_id / "references.tsv"
    if not tsv.is_file():
        return {}
    with tsv.open(newline="", encoding="utf-8") as fh:
        return {
            row["key"]: {"label": row.get("label", ""), "organism": row.get("species", "")}
            for row in csv.DictReader(fh, delimiter="\t")
            if row.get("key")
        }


def _organism(key: str, label: str, pipeline: dict[str, Any]) -> str:
    for word in (key.lower(), *label.lower().replace("/", " ").split()):
        for org in _ORGANISMS:
            if word.startswith(org):
                return org
    organisms = pipeline.get("organisms") or []
    return organisms[0] if len(organisms) == 1 else ""


def collect(cfg: Settings) -> list[dict[str, Any]]:
    key = str(cfg.csp_bin)
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    refs: dict[str, dict[str, Any]] = {}
    for summary in csp.catalog(cfg):
        if summary.get("scope") != "bsr":
            continue
        pipe = csp.describe(cfg, summary["id"])
        labels = _labels(cfg, pipe["id"])
        for pname in REF_PARAMS:
            spec = (pipe.get("params") or {}).get(pname)
            if not isinstance(spec, dict):
                continue
            keys = list(spec.get("choices") or ([spec["default"]] if spec.get("default") else []))
            for k in keys:
                k = str(k)
                if k.lower() in _NOT_REFERENCES:
                    continue
                info = labels.get(k, {})
                if not info and k.lower() in _ORGANISMS:
                    info = {
                        "label": f"BSR's installed {k} reference (per pipeline, see details)",
                        "organism": k,
                    }
                entry = refs.setdefault(
                    k,
                    {
                        "id": f"ref:{k}",
                        "name": info.get("label") or k,
                        "organism": info.get("organism") or _organism(k, info.get("label", ""), pipe),
                        "pipelines": [],
                        "default_for": [],
                        "details": [],
                    },
                )
                entry["pipelines"].append(pipe["id"])
                if spec.get("default") == k:
                    entry["default_for"].append(pipe["id"])
                entry["details"].append(
                    {"pipeline": pipe["id"], "parameter": pname, "help": spec.get("help", "")}
                )
    out = sorted(refs.values(), key=lambda r: (r["organism"], r["id"]))
    with _lock:
        _cache[key] = (time.monotonic(), out)
    return out


def find(cfg: Settings, organism: str | None = None, pipeline: str | None = None) -> list[dict[str, Any]]:
    refs = collect(cfg)
    if organism:
        o = organism.strip().lower()
        refs = [r for r in refs if r["organism"].lower() == o]
    if pipeline:
        p = pipeline.strip().lower()
        refs = [r for r in refs if any(x.lower() in (p, f"bsr/{p}") for x in r["pipelines"])]
    return refs
