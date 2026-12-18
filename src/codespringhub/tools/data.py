"""Data access tools (spec cards E4): data_list, data_describe, data_preview, data_register.

Claude sees datasets only by Hub ID (ds:<user>/<name>), never paths. Each person sees only their
own datasets for now. Sensitive datasets give summaries only (F6). Names, values and file names
are never logged (G3).
"""

from __future__ import annotations

from typing import Any, Literal

from ..core import plans
from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.errors import Forbidden, InvalidInput
from ..core.identity import current_user
from ..services import data, runs
from .registry import REGISTRY, hub_tool


def _register_hint() -> str:
    cfg = settings()
    command = cfg.install_root / ".venv" / "bin" / "codespringhub-data"
    return (
        "The portal's folder picker isn't ready yet. For now, register a folder by running this on the "
        f"cluster as yourself:\n\n{command} register /path/to/your/data/folder\n\n"
        "Then I can fill in the rest of its card with you."
    )


@hub_tool(
    category="data",
    purpose="List the person's registered datasets, plus BSR's shared example datasets that everyone can "
    "use (marked shared), with their Hub IDs, assay, organism and samples.",
    use_when='"what data do I have?", or to find a dataset ID before describing, previewing or running.',
    not_for="public references (kb_public_data).",
    example='data_list(assay="bulk RNA-seq")',
    log_args=("assay", "organism", "limit"),
)
def data_list(
    assay: str | None = None, organism: str | None = None, name: str | None = None, limit: int = 50
) -> dict[str, Any]:
    if not 1 <= limit <= 200:
        raise InvalidInput("limit must be between 1 and 200.")
    found = data.cards(settings(), current_user())
    if assay:
        found = [c for c in found if (c.assay or "").lower() == assay.strip().lower()]
    if organism:
        found = [c for c in found if (c.organism or "") == " ".join(organism.lower().split())]
    if name:
        found = [c for c in found if name.strip().lower() in c.name.lower()]
    rows = [
        {
            "id": c.id,
            "name": c.name,
            "assay": c.assay,
            "organism": c.organism,
            "sample_count": c.sample_count,
            "sensitive": c.sensitive,
            "added": c.added,
            "card_complete": not c.missing(),
            **({"shared": True, "shared_by": "BSR"} if c.shared else {}),
        }
        for c in found[:limit]
    ]
    if not rows:
        filtered = bool(assay or organism or name)
        nxt: list[NextStep] = []
        if not filtered:
            if "hub_open" in REGISTRY:
                nxt.append({"tool": "hub_open", "why": "open the portal's data page to register a folder"})
            else:
                nxt.append({"tool": "data_register", "why": "action=start shows how to register a folder"})
        say = (
            "No datasets match those filters."
            if filtered
            else "You have no registered datasets yet. "
            + ("Register a folder on the portal's data page." if "hub_open" in REGISTRY else _register_hint())
        )
        return ok({"datasets": [], "total": 0}, say=say, next=nxt)
    return ok(
        {"datasets": rows, "total": len(found)},
        next=[{"tool": "data_describe", "why": "see one dataset's card and files"}],
        refs=[c.id for c in found[:limit]],
    )


@hub_tool(
    category="data",
    purpose="Show one dataset's card, missing card fields, a summary of its files, and BSR pipelines that fit it.",
    use_when='before planning an analysis, or "what\'s in this dataset?".',
    not_for="looking at rows or reads (data_preview).",
    example='data_describe(id="ds:jdoe/ppard-cd8")',
    log_args=("id",),
)
def data_describe(id: str) -> dict[str, Any]:
    cfg = settings()
    card = data.get(cfg, current_user(), id)
    entries, complete = data.walk(card)
    warnings: list[str] = []
    try:
        pipelines = data.fitting_pipelines(cfg, card)
    except Exception:  # noqa: BLE001 - the card is still useful without csp
        pipelines = []
        warnings.append("Couldn't reach the pipeline catalog just now; fitting pipelines are not shown.")
    if not complete:
        warnings.append("Very large folder: the file summary covers only part of it.")
    missing = card.missing()
    out = {
        "card": card.public(),
        "missing": missing,
        "files": data.summary(entries, complete),
        "pipelines": pipelines,
        "runs": [
            {"run_id": r["run_id"], "pipeline": r.get("pipeline"), "started": r.get("submitted")}
            for r in runs.records(cfg, current_user()).values()
            if r.get("dataset_id") == card.id
        ],
    }
    nxt: list[NextStep] = []
    say = None
    if missing:
        say = f"This dataset's card is missing: {', '.join(missing)}. Can you tell me?"
        nxt.append({"tool": "data_register", "why": "action=update to fill in the missing fields"})
    if pipelines:
        nxt.append({"tool": "run_catalog", "why": f"describe {pipelines[0]['id']}, which fits this dataset"})
    nxt.append({"tool": "data_preview", "why": "list files, or check reads or a sample sheet"})
    return ok(out, say=say, next=nxt, refs=[card.id], warnings=warnings)


@hub_tool(
    category="data",
    purpose="Look inside a dataset without reading it whole: list its files, summarise FASTQ reads, or show a table's columns and first rows.",
    use_when="checking a sample sheet's columns, read lengths, pairing or file types before planning a run.",
    not_for="analysis results (run_outputs). Never shows read sequences.",
    example='data_preview(id="ds:jdoe/ppard-cd8", what="table", file="samplesheet.csv")',
    log_args=("id", "what", "rows"),
)
def data_preview(
    id: str,
    what: Literal["files", "reads", "table"],
    file: str | None = None,
    rows: int = 10,
) -> dict[str, Any]:
    cfg = settings()
    card = data.get(cfg, current_user(), id)
    if what == "files":
        entries, complete = data.walk(card)
        cap = cfg.limits.max_files
        listing = [
            {"file": e.rel, "type": data.file_type(e.rel), "size": data.human(e.size)} for e in entries[:cap]
        ]
        warnings = []
        if len(entries) > cap or not complete:
            warnings.append(f"Showing the first {cap} files; data_describe has the full summary.")
        return ok(
            {
                "files": listing,
                "shown": len(listing),
                "total": len(entries) if complete else f"{len(entries)}+",
            },
            next=[{"tool": "data_preview", "why": "what=reads or what=table on one of these files"}],
            refs=[card.id],
            warnings=warnings,
        )
    if what not in ("reads", "table"):
        raise InvalidInput("what must be files, reads or table.")
    if card.sensitive:
        raise Forbidden(
            "This dataset is marked sensitive, so I can see summaries only, not file contents.",
            "Use data_describe for the file summary, or data_preview with what=files.",
        )
    entry = data.find_file(card, file)
    if what == "reads":
        if data.file_type(entry.rel) != "fastq":
            raise InvalidInput(f"{entry.rel!r} is not a FASTQ file.")
        entries, _ = data.walk(card)
        mate = data.mate_of(entry.rel, {e.rel for e in entries})
        result = data.reads(entry, mate)
    else:
        if not 1 <= rows <= data.TABLE_MAX_ROWS:
            raise InvalidInput(f"rows must be between 1 and {data.TABLE_MAX_ROWS}.")
        result = data.table(entry, rows)
    nxt: list[NextStep] = [{"tool": "data_describe", "why": "the card and pipelines that fit"}]
    if "run_questions" in REGISTRY:
        nxt.append({"tool": "run_questions", "why": "ask the person's choices for a run on this dataset"})
    return ok(result, next=nxt, refs=[card.id])


@hub_tool(
    category="data",
    purpose="Start registering a dataset, or fill in and fix a dataset's card. Card changes are shown first and saved only after a yes.",
    use_when="the person wants to add data (action=start), or a card has missing or wrong fields (action=update).",
    not_for="moving or changing files.",
    example='data_register(action="update", id="ds:jdoe/ppard-cd8", fields={"organism": "mouse", "sample_count": 12}) '
    'then, after the yes, data_register(plan_id="plan_...", confirmed=true)',
    log_args=("action", "id", "fields:keys", "confirmed"),
    read_only=False,
)
def data_register(
    action: Literal["start", "update"] | None = None,
    id: str | None = None,
    fields: dict[str, Any] | None = None,
    plan_id: str | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    cfg = settings()
    user = current_user()

    if plan_id:
        plan = plans.load(cfg, user, plan_id, "data_register", confirmed)
        card = data.get(cfg, user, plan.payload["id"])
        plans.check_unchanged(plan, data.fingerprint(card))
        card = data.update(card, plan.payload["fields"])
        plans.used(cfg, plan)
        return ok(
            {"card": card.public(), "missing": card.missing()},
            say="Updated the dataset's card.",
            refs=[card.id],
        )

    if action == "start":
        if "hub_open" in REGISTRY:
            return ok(
                {"portal_ready": True},
                say="You register a folder yourself on the portal's data page (a folder picker, then a short card).",
                next=[
                    {"tool": "hub_open", "why": 'hub_open(target="hub", page="data") to open the data page'}
                ],
            )
        return ok({"portal_ready": False}, say=_register_hint())
    if action != "update":
        raise InvalidInput("action must be start or update (or give a plan_id to confirm).")
    if not id:
        raise InvalidInput("id is required for update.")
    if not fields:
        raise InvalidInput("fields is required for update.", f"Fields are {', '.join(data.CARD_FIELDS)}.")
    card = data.get(cfg, user, id)
    data.check_editable(card)
    clean = data.check_fields(cfg, fields)
    diff = data.changes(card, clean)
    if not diff:
        return ok(
            {"card": card.public(), "changed": {}},
            say="The card already says that; nothing to change.",
            refs=[card.id],
        )

    # Marking a dataset sensitive only adds protection, so it takes effect at once (spec card E4).
    marked = False
    if diff.get("sensitivity", {}).get("after") == "sensitive":
        card = data.update(card, {"sensitivity": "sensitive"})
        diff.pop("sensitivity")
        marked = True
    if not diff:
        return ok(
            {"card": card.public(), "changed": {"sensitivity": "sensitive"}},
            say="Marked this dataset sensitive. From now on I'll see summaries only, never its file contents.",
            refs=[card.id],
        )
    plan = plans.create(
        cfg,
        user,
        "data_register",
        {"id": card.id, "fields": {k: v["after"] for k, v in diff.items()}},
        data.fingerprint(card),
    )
    lines = [
        f"- {k}: {v['before'] if v['before'] not in (None, '') else '(empty)'} -> {v['after']}"
        for k, v in diff.items()
    ]
    say = ("Marked this dataset sensitive now (that only adds protection).\n\n" if marked else "") + (
        f"Here is the change to {card.name}'s card:\n\n" + "\n".join(lines) + "\n\nSave it?"
    )
    return ok(
        {"plan_id": plan.id, "expires_at": plan.expires_at, "changes": diff},
        say=say,
        next=[
            {
                "tool": "data_register",
                "why": "after the person says yes: data_register(plan_id=..., confirmed=true)",
            }
        ],
        refs=[card.id],
    )
