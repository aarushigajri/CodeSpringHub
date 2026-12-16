"""BSR-approved models (spec card E6). A model is a csp pipeline with task "inference" and a
model card; it runs through the run_ tools like any pipeline.

The model card is a `model_card` block in pipeline.yaml (layout in docs/model-card.md, to agree
with James):

    model_card:
      predicts: what the output is
      intended_use: {organisms: [...], assays: [...], cell_types: [...], inputs: what goes in}
      training_data: ...
      validation: ...
      limits: ...
      citation: ...
      licence: ...
      approved_by: ...
      approved_on: YYYY-MM-DD

Only models from the shared install (BSR's, or a lab's after BSR review) with a complete card are
offered. A person's own model folder is never listed until BSR reviews it.
"""

from __future__ import annotations

from typing import Any

from ..core.config import Settings
from ..core.errors import Forbidden, NotFound
from . import csp
from .data import Card

CARD_FIELDS = (
    "predicts",
    "intended_use",
    "training_data",
    "validation",
    "limits",
    "citation",
    "licence",
    "approved_by",
    "approved_on",
)
INTENDED_USE_FIELDS = ("organisms", "assays", "inputs")  # cell_types is optional
INFERENCE_TASK = "inference"


def is_model(p: dict[str, Any]) -> bool:
    task = p.get("task") or []
    return INFERENCE_TASK in ([task] if isinstance(task, str) else task)


def approved_scope(p: dict[str, Any]) -> bool:
    scope = str(p.get("scope") or "")
    return scope == "bsr" or scope.startswith("lab:")


def missing_fields(m: dict[str, Any]) -> list[str]:
    card = m.get("model_card")
    if not isinstance(card, dict):
        return list(CARD_FIELDS)
    missing = [f for f in CARD_FIELDS if card.get(f) in (None, "", [], {})]
    use = card.get("intended_use")
    if isinstance(use, dict):
        missing += [f"intended_use.{f}" for f in INTENDED_USE_FIELDS if use.get(f) in (None, "", [])]
    return missing


def _tasks(p: dict[str, Any]) -> list[str]:
    task = p.get("task") or []
    return [t for t in ([task] if isinstance(task, str) else task) if t != INFERENCE_TASK]


def _summary(m: dict[str, Any]) -> dict[str, Any]:
    card = m["model_card"]
    use = card["intended_use"]
    return {
        "id": m["id"],
        "name": m.get("name"),
        "version": m.get("version"),
        "task": _tasks(m),
        "organisms": use.get("organisms", []),
        "intended_use": " ".join(str(card["predicts"]).split()),
    }


def list_models(cfg: Settings, task: str | None, organism: str | None) -> list[dict[str, Any]]:
    out = []
    for p in csp.catalog(cfg):
        if not is_model(p) or not approved_scope(p):
            continue
        if task and task.strip().lower() not in {t.lower() for t in _tasks(p)}:
            continue
        m = csp.describe(cfg, p["id"])
        if missing_fields(m):
            continue
        organisms = [str(o).lower() for o in m["model_card"]["intended_use"].get("organisms", [])]
        if organism and organism.strip().lower() not in organisms and "any" not in organisms:
            continue
        out.append(_summary(m))
    return sorted(out, key=lambda r: r["id"])


def get(cfg: Settings, model_id: str) -> dict[str, Any]:
    """The pipeline manifest of an offered model. Anything else is NOT_FOUND."""
    m = csp.describe(cfg, model_id)
    if not is_model(m):
        raise NotFound(f"{model_id!r} is a pipeline, not a model.", "Use run_catalog for pipelines.")
    if not approved_scope(m) or missing_fields(m):
        raise NotFound(
            f"{model_id!r} is not a BSR-approved model.", "See infer_models for the models on offer."
        )
    return m


def card(m: dict[str, Any]) -> dict[str, Any]:
    c = m["model_card"]
    use = c["intended_use"]
    return {
        "predicts": c["predicts"],
        "intended_use": {
            "organisms": use.get("organisms", []),
            "assays": use.get("assays", []),
            "cell_types": use.get("cell_types", []),
            "inputs": use.get("inputs"),
        },
        "training_data": c["training_data"],
        "validation": c["validation"],
        "limits": c["limits"],
        "version": m.get("version"),
        "citation": c["citation"],
        "licence": c["licence"],
        "approved_by": c["approved_by"],
        "approved_on": str(c["approved_on"]),
    }


def check_for_run(m: dict[str, Any]) -> None:
    """run_plan may run a model only if it is on offer."""
    if not approved_scope(m) or missing_fields(m):
        raise Forbidden(
            f"{m['id']} is not a BSR-approved model, so it can't be run from the Hub.",
            "Ask BSR to review it.",
        )


def out_of_scope(m: dict[str, Any], dataset: Card | None) -> list[str]:
    """Where the dataset falls outside the model's intended use (organism and assay; decided 2026-12-16)."""
    if dataset is None:
        return []
    use = m["model_card"]["intended_use"]
    organisms = [str(o).lower() for o in use.get("organisms", [])]
    assays = [str(a).lower() for a in use.get("assays", [])]
    notes = []
    if (
        dataset.organism
        and organisms
        and "any" not in organisms
        and dataset.organism.lower() not in organisms
    ):
        notes.append(f"organism {dataset.organism} (the model is meant for {', '.join(use['organisms'])})")
    if dataset.assay and assays and "any" not in assays and dataset.assay.lower() not in assays:
        notes.append(f"assay {dataset.assay} (the model is meant for {', '.join(use['assays'])})")
    return notes


def label(name: str | None, version: str | None) -> str:
    return f"These are predictions from {name} {version}, not measurements."
