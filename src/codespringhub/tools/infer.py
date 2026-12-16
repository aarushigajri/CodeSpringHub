"""Inference tools (spec card E6): infer_models. Models then run through the run_ tools."""

from __future__ import annotations

from typing import Any

from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..services import models, runs
from .registry import hub_tool


@hub_tool(
    category="infer",
    purpose="List the BSR-approved models, or show one model's full card (what it predicts, training data, validation, limits, citation, licence, inputs and parameters).",
    use_when="the person asks for a prediction, or which models exist for a task.",
    not_for="pipelines (run_catalog). Models are run like pipelines: run_questions, then run_plan.",
    example='infer_models(task="gene-essentiality") or infer_models(id="bsr/virtualcrispr")',
    log_args=("id", "task", "organism"),
)
def infer_models(
    id: str | None = None, task: str | None = None, organism: str | None = None
) -> dict[str, Any]:
    cfg = settings()
    if id:
        m = models.get(cfg, id)
        detail = runs.describe(cfg, id)
        out = {
            "id": m["id"],
            "name": m.get("name"),
            "card": runs.masker(cfg).any(models.card(m)),
            "inputs": detail["inputs"],
            "params": detail["params"],
            "outputs": detail["outputs"],
        }
        nxt: list[NextStep] = [
            {
                "tool": "run_questions",
                "why": f"ask the person's choices first: run_questions(pipeline={id!r}, ...)",
            }
        ]
        return ok(out, next=nxt, refs=[id])
    found = models.list_models(cfg, task, organism)
    say = None if found else "BSR has no approved models for that yet. BSR can tell you what's coming."
    nxt = [{"tool": "infer_models", "why": "show one model's full card before running it"}] if found else []
    return ok({"models": found, "total": len(found)}, say=say, next=nxt, refs=[m["id"] for m in found])
