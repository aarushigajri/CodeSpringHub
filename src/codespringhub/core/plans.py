"""Plans: "show what will happen, then act only after a yes" (decision D6).

A tool that changes something first stores a plan and shows its preview. The person says yes;
Claude calls the tool again with the plan_id and confirmed=true. The plan is then checked:

    - it belongs to this person and this tool
    - it has not expired (2 hours by default)
    - what it would change has not changed since (a fingerprint the tool supplies)

Plans live in the person's BSR space (var/users/<user>/plans/) and are deleted once used.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import ConfirmRequired, NotFound, PlanExpired
from .ids import new_id


@dataclass(frozen=True)
class Plan:
    id: str
    tool: str
    user: str
    created: dt.datetime
    expires: dt.datetime
    payload: dict[str, Any]
    fingerprint: str

    @property
    def expires_at(self) -> str:
        return self.expires.strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir(cfg: Settings, user: str) -> Path:
    return cfg.var_dir / "users" / user / "plans"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def create(cfg: Settings, user: str, tool: str, payload: dict[str, Any], fingerprint: str) -> Plan:
    now = _now()
    plan = Plan(
        id=new_id("plan"),
        tool=tool,
        user=user,
        created=now,
        expires=now + dt.timedelta(seconds=cfg.plan_ttl_seconds),
        payload=payload,
        fingerprint=fingerprint,
    )
    folder = _dir(cfg, user)
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "id": plan.id,
        "tool": tool,
        "user": user,
        "created": plan.created.isoformat(),
        "expires": plan.expires.isoformat(),
        "payload": payload,
        "fingerprint": fingerprint,
    }
    fd = os.open(folder / f"{plan.id}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    _prune(folder, now)
    return plan


def _prune(folder: Path, now: dt.datetime) -> None:
    """Remove expired plans (best-effort)."""
    for path in folder.glob("plan_*.json"):
        try:
            if dt.datetime.fromisoformat(json.loads(path.read_text())["expires"]) < now:
                path.unlink()
        except (OSError, ValueError, KeyError):
            continue


def load(cfg: Settings, user: str, plan_id: str, tool: str, confirmed: bool) -> Plan:
    """The stored plan, checked. Raises CONFIRM_REQUIRED, NOT_FOUND or PLAN_EXPIRED."""
    if not confirmed:
        raise ConfirmRequired(
            "This plan has not been confirmed.",
            "Show the preview, and call again with confirmed=true only after the person says yes.",
        )
    if not plan_id.startswith("plan_") or "/" in plan_id or "\\" in plan_id:
        raise NotFound("No such plan.", "Make a new plan.")
    path = _dir(cfg, user) / f"{plan_id}.json"
    if not path.is_file():
        raise NotFound("No such plan (it may have been used already).", "Make a new plan.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["tool"] != tool or data["user"] != user:
        raise NotFound("That plan is for another tool.", "Make a new plan with this tool.")
    expires = dt.datetime.fromisoformat(data["expires"])
    if expires < _now():
        path.unlink(missing_ok=True)
        raise PlanExpired("The plan expired.", "Make a new plan and show it again.")
    return Plan(
        id=data["id"],
        tool=data["tool"],
        user=data["user"],
        created=dt.datetime.fromisoformat(data["created"]),
        expires=expires,
        payload=data["payload"],
        fingerprint=data["fingerprint"],
    )


def check_unchanged(plan: Plan, current_fingerprint: str) -> None:
    if plan.fingerprint != current_fingerprint:
        raise PlanExpired(
            "What this plan would change has changed since it was shown.",
            "Make a new plan and show the new preview.",
        )


def used(cfg: Settings, plan: Plan) -> None:
    (_dir(cfg, plan.user) / f"{plan.id}.json").unlink(missing_ok=True)
