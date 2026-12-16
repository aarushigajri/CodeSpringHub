"""@hub_tool: the one wrapper every tool goes through.

For each call it:
    1. makes a request ID (G4) and finds the user from the Unix login (C3)
    2. creates the person's folders on their first call (E1)
    3. runs the tool; HubError becomes an error envelope (D4), anything else BACKEND_ERROR
    4. adds request_id and fits the reply to the size limit (D3, D5)
    5. writes the audit and activity records with allowlisted inputs only (G2, G3)

Tool descriptions are structured (D7): purpose, when to use, when not to, one example.
"""

from __future__ import annotations

import functools
import inspect
import os
import time
import traceback
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from ..core import logging as hublog
from ..core import user_space
from ..core.config import Settings, settings
from ..core.envelope import fail, fit
from ..core.errors import BackendError, HubError
from ..core.identity import current_user
from ..core.ids import new_id

SESSION_ID = new_id("ses")  # one stdio process = one Claude connection
# Who made the call: "claude" over MCP, or "portal" when the person's own portal page calls a tool.
CHANNEL: ContextVar[str] = ContextVar("hub_channel", default="claude")
# Where that Claude runs: "cluster" when started by the cluster's own Claude settings (connect.py sets
# CODESPRING_CLIENT there); unset for Claude on a laptop, which starts the Hub over SSH.
CLIENT = os.environ.get("CODESPRING_CLIENT") or None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str
    func: Callable[..., dict[str, Any]]
    description: str
    log_args: tuple[str, ...]
    read_only: bool


REGISTRY: dict[str, ToolSpec] = {}
_space_ready: set[str] = set()
FIRST_USE_CREATED: dict[str, list[str]] = {}  # what first use created, for hub_help to report


def describe(purpose: str, use_when: str, not_for: str, example: str) -> str:
    return f"{purpose}\n\nUse when: {use_when}\nNot for: {not_for}\nExample: {example}"


def _ensure_space(cfg: Settings, user: str) -> list[str]:
    if user in _space_ready:
        return []
    created = user_space.ensure(cfg, user).created
    _space_ready.add(user)
    FIRST_USE_CREATED[user] = created
    return created


def _log_call(
    cfg: Settings,
    spec: ToolSpec,
    user: str,
    request_id: str,
    args: dict[str, Any],
    reply: dict[str, Any],
    duration_ms: int,
) -> None:
    attrs = {
        "event.name": "tool.call",
        "enduser.id": user,
        "session.id": SESSION_ID,
        "hub.channel": CHANNEL.get(),
        "hub.client": CLIENT if CHANNEL.get() == "claude" else None,
        "request.id": request_id,
        "gen_ai.tool.name": spec.name,
        "tool.category": spec.category,
        "tool.args": hublog.allowed_args(args, spec.log_args),
        "outcome": "ok" if reply["ok"] else "error",
        "error.type": None if reply["ok"] else reply["error"]["code"],
        "duration_ms": duration_ms,
        "reply.chars": hublog.size_of(reply),
    }
    rec = hublog.record(cfg, "tool call", attrs, "INFO" if reply["ok"] else "WARN")
    hublog.write(cfg, "audit", user, rec)
    hublog.write(cfg, "activity", user, rec)


def hub_tool(
    *,
    category: str,
    purpose: str,
    use_when: str,
    not_for: str,
    example: str,
    log_args: tuple[str, ...] = (),
    read_only: bool = True,
) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
    def decorate(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            cfg = settings()
            request_id = new_id("req")
            started = time.monotonic()
            user = current_user()
            try:
                bound = sig.bind(*args, **kwargs)
                bound.apply_defaults()
            except TypeError:
                bound = sig.bind_partial(*args, **kwargs)
            call_args = dict(bound.arguments)
            try:
                created = _ensure_space(cfg, user)
                reply = fn(*args, **kwargs)
                if created and reply.get("ok"):
                    reply.setdefault("warnings", []).append(
                        "First use: created your CodeSpring folders (" + ", ".join(created) + ")."
                    )
            except HubError as e:
                reply = fail(e)
            except Exception as e:  # noqa: BLE001 - every failure must come back as an envelope
                hublog.write(
                    cfg,
                    "app",
                    user,
                    hublog.record(
                        cfg,
                        "tool failed",
                        {
                            "request.id": request_id,
                            "gen_ai.tool.name": fn.__name__,
                            "error.type": type(e).__name__,
                            "exception.stacktrace": traceback.format_exc(limit=8),
                        },
                        "ERROR",
                    ),
                )
                reply = fail(BackendError(f"Something went wrong in the Hub (reference {request_id})."))
            reply["request_id"] = request_id
            reply = fit(reply, cfg.limits.max_reply_chars)
            _log_call(cfg, spec, user, request_id, call_args, reply, int((time.monotonic() - started) * 1000))
            return reply

        spec = ToolSpec(
            name=fn.__name__,
            category=category,
            func=wrapper,
            description=describe(purpose, use_when, not_for, example),
            log_args=log_args,
            read_only=read_only,
        )
        if spec.name in REGISTRY:
            raise ValueError(f"tool {spec.name} registered twice")
        REGISTRY[spec.name] = spec
        return wrapper

    return decorate


# The order Claude sees tool groups in (spec section E).
CATEGORY_ORDER = ("account", "kb", "my", "data", "run", "infer")


def enabled_tools(cfg: Settings | None = None) -> list[ToolSpec]:
    """Tools this install offers: registered and not switched off by a flag (I5)."""
    cfg = cfg or settings()
    order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    tools = [s for s in REGISTRY.values() if cfg.tool_enabled(s.name)]
    return sorted(tools, key=lambda s: order.get(s.category, len(order)))
