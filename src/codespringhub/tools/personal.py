"""Personal knowledge tools (spec cards E3): my_search, my_read, my_save.

Personal text is never logged (G3): only counts, flags and whether a call was confirmed.
"""

from __future__ import annotations

from typing import Any, Literal

from ..core import plans, user_space
from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.errors import InvalidInput
from ..core.identity import current_user
from ..services import personal
from .registry import REGISTRY, hub_tool

READ_OVERHEAD = 4000  # room for the document list and other fields inside the size limit


def _space() -> tuple[str, user_space.UserSpace]:
    user = current_user()
    return user, user_space.paths_for(settings(), user)


@hub_tool(
    category="my",
    purpose="Search the person's own context page and documents (notes, protocols, papers) in ~/CodeSpring.",
    use_when="the question is about their own work, protocols, past decisions or notes.",
    not_for="CSHL or BSR guidance (kb_search). Never repeat what you find to anyone else.",
    example='my_search(query="library prep protocol")',
    log_args=("limit",),
)
def my_search(query: str, limit: int = 8) -> dict[str, Any]:
    user, space = _space()
    result = personal.search(settings(), user, space, query, limit)
    nxt: list[NextStep] = []
    if result["results"]:
        nxt.append({"tool": "my_read", "why": "read the best match before using it"})
    warnings = [] if result["results"] else ["Nothing in their own documents matches."]
    return ok(result, next=nxt, refs=[r["id"] for r in result["results"]], warnings=warnings)


@hub_tool(
    category="my",
    purpose="Read the person's context page (the default, with their document list) or one of their documents.",
    use_when="at the start of personal advice (no id: their context page), or after my_search gives an ID.",
    not_for="public pages (kb_read).",
    example='my_read() or my_read(id="my:docs/protocols/rna-extraction.pdf", section="Lysis")',
    log_args=("section", "offset"),
)
def my_read(id: str = personal.CONTEXT_ID, section: str | None = None, offset: int = 0) -> dict[str, Any]:
    cfg = settings()
    user, space = _space()
    chunk = max(1000, cfg.limits.max_reply_chars - READ_OVERHEAD)
    doc = personal.read(cfg, user, space, id, section, offset, chunk)
    nxt: list[NextStep] = []
    say = None
    if doc.get("context_page_empty"):
        say = "Your context page is still empty. Filling it in (research area, organisms, usual assays, preferences) helps me fit answers to your work."
        if "hub_open" in REGISTRY:
            nxt.append({"tool": "hub_open", "why": "open the portal to fill in the context page"})
    if doc["next_offset"] is not None:
        nxt.append({"tool": "my_read", "why": f"continue from offset {doc['next_offset']}"})
    return ok(doc, say=say, next=nxt, refs=[doc["id"]])


@hub_tool(
    category="my",
    purpose="Save a new note, or add to or edit the person's context page. Shows a preview first; saves only after they say yes.",
    use_when="the person asks you to remember or write something down, or agrees to a suggested context update.",
    not_for="editing their other documents (they do that themselves) or anything shared.",
    example='my_save(action="new_note", title="Decision: use GENCODE M39", content="...") '
    'then, after the yes, my_save(plan_id="plan_...", confirmed=true)',
    log_args=("action", "confirmed"),
    read_only=False,
)
def my_save(
    action: Literal["new_note", "edit_context"] | None = None,
    title: str | None = None,
    content: str | None = None,
    section: str | None = None,
    plan_id: str | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    cfg = settings()
    user, space = _space()

    if plan_id:
        plan = plans.load(cfg, user, plan_id, "my_save", confirmed)
        payload = plan.payload
        if payload["action"] == "new_note":
            current = personal.fingerprint_note(space.visible / payload["rel"])
        else:
            current = personal.fingerprint_context(space)
        plans.check_unchanged(plan, current)
        saved = personal.apply(space, payload)
        plans.used(cfg, plan)
        what = "note" if payload["action"] == "new_note" else "context page"
        undo = " The previous version is kept, so it can be undone." if saved["version"] else ""
        return ok(
            {"saved": True, **saved},
            say=f"Saved your {what}.{undo}",
            refs=[saved["id"]],
        )

    if action == "new_note":
        payload, fingerprint, preview = personal.plan_note(space, title, content)
    elif action == "edit_context":
        payload, fingerprint, preview = personal.plan_context(space, content, section)
    else:
        raise InvalidInput("action must be new_note or edit_context (or give a plan_id to confirm).")
    plan = plans.create(cfg, user, "my_save", payload, fingerprint)
    if action == "new_note":
        shown = preview["text"]
    else:
        shown = f"Before:\n{preview['before'] or '(nothing)'}\n\nAfter:\n{preview['after']}"
    say = f"Here is what I'll save to your {'notes' if action == 'new_note' else 'context page'}:\n\n{shown}\n\nSave it?"
    return ok(
        {"plan_id": plan.id, "expires_at": plan.expires_at, "preview": preview},
        say=say,
        next=[{"tool": "my_save", "why": "after the person says yes: my_save(plan_id=..., confirmed=true)"}],
    )
