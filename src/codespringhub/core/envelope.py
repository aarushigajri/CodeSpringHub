"""The one reply shape every tool returns (decisions D3, D4, D5).

    {"ok": true,  "data": ..., "say": "...", "next": [...], "refs": [...], "warnings": [...],
     "request_id": "req_..."}
    {"ok": false, "error": {"code": "NOT_FOUND", "message": "...", "fix": "..."}, ..., "request_id": "req_..."}

data      the result, for Claude to use
say       a sentence ready to show the person word for word (links, previews), or null
next      suggested next calls: [{"tool": "run_status", "why": "..."}]
refs      IDs the answer is based on (document IDs, dataset IDs, run IDs), for citing
warnings  short notes Claude should pass on (for example "reply shortened")
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from .errors import HubError

TRUNCATED_WARNING = "Reply shortened to fit the size limit. Ask for less: add a filter, pick a section, or read the next page."


class NextStep(TypedDict):
    tool: str
    why: str


def ok(
    data: Any = None,
    *,
    say: str | None = None,
    next: list[NextStep] | None = None,
    refs: list[str] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """A successful reply. The tool wrapper adds request_id and applies the size limit."""
    return {
        "ok": True,
        "data": data,
        "say": say,
        "next": next or [],
        "refs": refs or [],
        "warnings": warnings or [],
    }


def fail(error: HubError) -> dict[str, Any]:
    return {
        "ok": False,
        "error": error.as_dict(),
        "data": None,
        "say": None,
        "next": [],
        "refs": [],
        "warnings": [],
    }


def size(reply: dict[str, Any]) -> int:
    return len(json.dumps(reply, ensure_ascii=False, default=str))


def _largest(node: Any, path: tuple[Any, ...] = ()) -> tuple[int, tuple[Any, ...], Any]:
    """The biggest list or string inside node, as (serialized size, path, value)."""
    best: tuple[int, tuple[Any, ...], Any] = (-1, (), None)
    if isinstance(node, dict):
        items: Any = node.items()
    elif isinstance(node, list):
        items = enumerate(node)
    else:
        return best
    for key, value in items:
        # A one-item list is never halved (that would empty it); what is inside it is shrunk instead.
        if isinstance(value, str) or (isinstance(value, list) and len(value) > 1):
            s = len(json.dumps(value, ensure_ascii=False, default=str))
            if s > best[0]:
                best = (s, (*path, key), value)
        if isinstance(value, dict | list):
            inner = _largest(value, (*path, key))
            if inner[0] > best[0]:
                best = inner
    return best


def _set(root: Any, path: tuple[Any, ...], value: Any) -> None:
    node = root
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def fit(reply: dict[str, Any], max_chars: int) -> dict[str, Any]:
    """Shrink reply["data"] until the whole reply fits max_chars (D5), keeping it valid JSON.

    The largest list is halved or the largest string is cut, again and again. If that is not
    enough, data is dropped. A warning always says it happened.
    """
    if size(reply) <= max_chars:
        return reply
    reply = json.loads(json.dumps(reply, default=str))  # a private, plain-JSON copy
    if TRUNCATED_WARNING not in reply["warnings"]:
        reply["warnings"].append(TRUNCATED_WARNING)
    for _ in range(200):
        excess = size(reply) - max_chars
        if excess <= 0:
            return reply
        if not isinstance(reply.get("data"), dict | list):
            if isinstance(reply.get("data"), str):
                reply["data"] = reply["data"][: max(0, len(reply["data"]) - excess - 20)] + " [...]"
                continue
            break
        s, path, value = _largest(reply["data"])
        if s <= 0 or not path:
            break
        if isinstance(value, list):
            _set(reply["data"], path, value[: len(value) // 2])
        else:
            _set(reply["data"], path, value[: max(0, len(value) - excess - 20)] + " [...]")
    if size(reply) > max_chars:
        reply["data"] = None
    return reply
