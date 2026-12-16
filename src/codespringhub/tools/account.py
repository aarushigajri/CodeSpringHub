"""Account tools (spec cards E1): hub_help now; hub_open comes with the portal."""

from __future__ import annotations

from typing import Any, Literal

from ..core import user_space
from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.identity import current_user
from ..services.knowledge import bsr_contacts
from .registry import FIRST_USE_CREATED, REGISTRY, enabled_tools, hub_tool

Topic = Literal["overview", "knowledge", "data", "runs", "inference", "account"]

TOPIC_CATEGORIES: dict[str, tuple[str, ...]] = {
    "overview": ("account", "kb", "my", "data", "run", "infer"),
    "knowledge": ("kb", "my"),
    "data": ("data",),
    "runs": ("run",),
    "inference": ("infer",),
    "account": ("account",),
}

TOPIC_SUMMARY: dict[str, str] = {
    "overview": "Ask about CSHL guidance and core facilities, your own notes, your data, and BSR's pipelines.",
    "knowledge": "Search BSR's guidance and core facility pages, and your own context page and documents.",
    "data": "List, describe and preview the datasets you registered; register new ones in the portal.",
    "runs": "Plan and run BSR's pipelines on your data under your own Slurm account, and follow them.",
    "inference": "Run BSR-approved models; every result is labelled as a prediction.",
    "account": "Who you are on the Hub, your setup, and links to the portal and CodeSpringApp.",
}


def _context_is_empty(text: str) -> bool:
    body = [
        ln
        for ln in text.splitlines()
        if ln.strip() and not ln.startswith(("#", "<!--", "---", "title:", "scope:"))
    ]
    return not body


@hub_tool(
    category="account",
    purpose="Say who the person is on the Hub, check their setup (quietly repairing missing folders), "
    "and suggest their next useful step.",
    use_when="the first Hub call in a chat, 'what can you do?', 'who am I?', or something seems broken.",
    not_for="knowledge, data or run questions (use the kb_, my_, data_ and run_ tools).",
    example='hub_help(topic="runs")',
    log_args=("topic",),
)
def hub_help(topic: Topic = "overview") -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    space = user_space.ensure(cfg, user)
    repaired = FIRST_USE_CREATED.pop(user, []) + space.created

    cats = TOPIC_CATEGORIES[topic]
    tools = [
        {"name": t.name, "what": t.description.split("\n", 1)[0]}
        for t in enabled_tools()
        if t.category in cats
    ]

    next_steps: list[NextStep] = []
    context_empty = _context_is_empty(space.context_page.read_text(encoding="utf-8"))
    if context_empty:
        next_step = "Fill in your context page so answers fit your work."
        if "hub_open" in REGISTRY:
            next_steps.append({"tool": "hub_open", "why": "open the portal to fill in your context page"})
    else:
        next_step = "Ask a question, or tell me about the data you want to analyse."

    data = {
        "user": user,
        "setup": {"ok": True, "repaired": repaired, "context_page_empty": context_empty},
        "topic": topic,
        "summary": TOPIC_SUMMARY[topic],
        "tools": tools,
        "next_step": next_step,
        "contacts": bsr_contacts(cfg),
    }
    return ok(data, say=next_step, next=next_steps)
