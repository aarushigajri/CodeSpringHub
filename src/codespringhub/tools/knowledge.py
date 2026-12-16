"""Public knowledge tools (spec cards E2): kb_search, kb_read, kb_cores, kb_public_data."""

from __future__ import annotations

from typing import Any, Literal

from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.errors import InvalidInput
from ..services import knowledge, references
from .registry import hub_tool

READ_OVERHEAD = 3000  # room for the reply's other fields inside the size limit


@hub_tool(
    category="kb",
    purpose="Find public CSHL knowledge pages: BSR guidance, pipeline guides, and core facilities' shared pages.",
    use_when="before giving advice that CSHL or BSR guidance might cover; cite the page IDs you use.",
    not_for="the person's own notes (my_search), their datasets (data_list) or the pipeline list (run_catalog).",
    example='kb_search(query="storage for RNA-seq results", source="bsr")',
    log_args=("source", "core", "limit"),
)
def kb_search(
    query: str,
    source: Literal["all", "bsr", "cores"] = "all",
    core: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    result = knowledge.search(settings(), query, source, core, limit)
    nxt: list[NextStep] = []
    if result["results"]:
        nxt.append({"tool": "kb_read", "why": f"read {result['results'][0]['id']} before citing it"})
    warnings = [] if result["results"] else ["No public page matches. Say so rather than guessing."]
    return ok(result, next=nxt, refs=[r["id"] for r in result["results"]], warnings=warnings)


@hub_tool(
    category="kb",
    purpose="Read one public knowledge page, a section at a time or page by page.",
    use_when="after kb_search or kb_cores gives a page ID, and before citing guidance.",
    not_for="the person's own documents (my_read).",
    example='kb_read(id="kb:bsr/guidance/codespring-pipelines", section="Storage")',
    log_args=("id", "section", "offset"),
)
def kb_read(id: str, section: str | None = None, offset: int = 0) -> dict[str, Any]:
    cfg = settings()
    chunk = max(1000, cfg.limits.max_reply_chars - READ_OVERHEAD)
    page = knowledge.read(cfg, id, section, offset, chunk)
    nxt: list[NextStep] = []
    if page["next_offset"] is not None:
        nxt.append({"tool": "kb_read", "why": f"continue from offset {page['next_offset']}"})
    return ok(page, next=nxt, refs=[page["id"]])


@hub_tool(
    category="kb",
    purpose="List CSHL's core facilities, or show one in detail: services, contacts, website, shared pages.",
    use_when="a question touches a core's service, or 'who do I ask about ...'.",
    not_for="searching guidance text (kb_search).",
    example='kb_cores(core="microscopy") or kb_cores(service="cell sorting")',
    log_args=("core", "service"),
)
def kb_cores(core: str | None = None, service: str | None = None) -> dict[str, Any]:
    result = knowledge.cores(settings(), core, service)
    say = None
    nxt: list[NextStep] = []
    if core:
        c = result["cores"][0]
        who = ", ".join(f"{p['name']} ({p['email']})" for p in c["contacts"]) or "its website"
        say = f"{c['name']}: contact {who}." + (f" Website: {c['website']}" if c["website"] else "")
        if c["pages"]:
            nxt.append({"tool": "kb_read", "why": f"read {c['pages'][0]['id']}"})
    return ok(result, say=say, next=nxt, refs=[f"kb:{c['id']}/context" for c in result["cores"]])


@hub_tool(
    category="kb",
    purpose="List the reference genomes and annotations BSR keeps for its pipelines, and which pipelines use them.",
    use_when="choosing a genome or annotation for an analysis, or 'which mouse genome do you have?'.",
    not_for="the person's own data (data_list).",
    example='kb_public_data(organism="mouse", pipeline="rnaseq")',
    log_args=("organism", "pipeline"),
)
def kb_public_data(organism: str | None = None, pipeline: str | None = None) -> dict[str, Any]:
    if organism is not None and not organism.strip():
        raise InvalidInput("organism is empty.")
    refs, warnings = references.lookup(settings(), organism, pipeline)
    if not refs:
        warnings.append("No BSR reference matches. Ask BSR before using any other reference.")
    nxt: list[NextStep] = (
        [{"tool": "run_catalog", "why": "see the pipeline's full parameters"}] if refs else []
    )
    return ok({"references": refs, "total": len(refs)}, next=nxt, warnings=warnings)
