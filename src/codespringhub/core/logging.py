"""Structured logs (decisions G1 to G6).

Three streams, all JSON Lines (one JSON record per line):
    app       errors and timing, for the admins           var/logs/app/<date>/<user>.jsonl
    audit     who used which tool when, for BSR            var/logs/audit/<date>/<user>.jsonl
    activity  the person's own history (person + admins)   var/users/<user>/activity.jsonl

Each process writes only its own user's files, so people never write into each other's files.
Records follow the OpenTelemetry log data model: timestamp, severity, body, resource and
attributes with OpenTelemetry attribute names, plus a schema_version.

Never logged (G3): the chat, question text, document text, file names, results. Tool inputs pass
through the tool's allowlist first. Logging is best-effort: a failed write never breaks a reply.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from .. import __version__
from .config import Settings

SCHEMA_VERSION = 1
SERVICE_NAME = "codespringhub"
Stream = Literal["app", "audit", "activity"]
_SEVERITY = {"DEBUG": 5, "INFO": 9, "WARN": 13, "ERROR": 17}
_MAX_VALUE_CHARS = 120
_FIELD_NAME = re.compile(r"^[a-z_]{1,30}$")


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso(ts: dt.datetime) -> str:
    """UTC ISO 8601 with milliseconds and a Z, e.g. 2026-12-16T15:04:05.123Z."""
    return ts.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def stream_path(settings: Settings, stream: Stream, user: str, when: dt.datetime) -> Path:
    if stream == "activity":
        return settings.var_dir / "users" / user / "activity.jsonl"
    return settings.var_dir / "logs" / stream / when.strftime("%Y-%m-%d") / f"{user}.jsonl"


def allowed_args(args: Mapping[str, Any], allow: Iterable[str]) -> dict[str, Any]:
    """Keep only allowlisted inputs, as short scalars (G3).

    "name:keys" logs only the keys of a dict input (e.g. which card fields changed, never values),
    and only keys that look like field names.
    """
    out: dict[str, Any] = {}
    for key in allow:
        if key.endswith(":keys"):
            name = key[: -len(":keys")]
            value = args.get(name)
            if isinstance(value, dict):
                out[name] = sorted(k for k in value if isinstance(k, str) and _FIELD_NAME.match(k))
            continue
        if key not in args or args[key] is None:
            continue
        value = args[key]
        if isinstance(value, bool | int | float):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:_MAX_VALUE_CHARS]
        elif isinstance(value, list | tuple | set | dict):
            out[key] = f"<{type(value).__name__} of {len(value)}>"
        else:
            out[key] = f"<{type(value).__name__}>"
    return out


def size_of(value: Any) -> int:
    """Characters in value's JSON form (for the reply.chars attribute)."""
    return len(json.dumps(value, ensure_ascii=False, default=str))


def record(
    settings: Settings,
    body: str,
    attributes: Mapping[str, Any],
    severity: str = "INFO",
    when: dt.datetime | None = None,
) -> dict[str, Any]:
    ts = when or utc_now()
    return {
        "schema_version": SCHEMA_VERSION,
        "timestamp": iso(ts),
        "severity_text": severity,
        "severity_number": _SEVERITY[severity],
        "body": body,
        "resource": {
            "service.name": SERVICE_NAME,
            "service.version": __version__,
            "deployment.environment": settings.environment,
            "host.mode": settings.host_mode,
        },
        "attributes": dict(attributes),
    }


SHARED_DIR_MODE = 0o3770  # setgid + sticky: the group adds files, only a file's owner removes it


def shared_dir(path: Path, root: Path) -> None:
    """Create a folder that everyone in the install's group writes into (a day's audit or app log).

    Like v1's var/events: group rwx, nobody else, setgid so files keep the group, sticky so people
    can't delete or rename each other's files. Only folders made here are chmod-ed (never an existing
    one, which on GPFS may carry an inherited ACL that a chmod would replace)."""
    root.mkdir(parents=True, exist_ok=True)  # var/ itself is set up with the install, never chmod-ed here
    missing: list[Path] = []
    p = path
    while not p.is_dir() and p != root and root in p.parents:
        missing.append(p)
        p = p.parent
    for folder in reversed(missing):
        try:
            folder.mkdir()
        except FileExistsError:
            continue  # someone else made it a moment ago; theirs has the same mode
        folder.chmod(SHARED_DIR_MODE)
    path.mkdir(parents=True, exist_ok=True)


def write(settings: Settings, stream: Stream, user: str, rec: Mapping[str, Any]) -> bool:
    """Append one record. Returns False (and says why on stderr) instead of raising."""
    try:
        when = dt.datetime.fromisoformat(str(rec["timestamp"]).replace("Z", "+00:00"))
        path = stream_path(settings, stream, user, when)
        if stream == "activity":
            path.parent.mkdir(parents=True, exist_ok=True)  # the person's own folder (user_space)
        else:
            shared_dir(path.parent, settings.var_dir)
        line = json.dumps(rec, ensure_ascii=False, default=str, separators=(",", ":")) + "\n"
        # 0o640: the person and the admins' group can read it; nobody else. On GPFS the folder's
        # inherited ACL decides, so the mode is never changed afterwards (a chmod would replace it).
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)
        return True
    except Exception as e:  # noqa: BLE001 - logging must never take a reply down
        print(f"codespringhub: {stream} log not written ({type(e).__name__}: {e})", file=sys.stderr)
        return False


def prune(settings: Settings, today: dt.date | None = None) -> list[Path]:
    """Delete app and audit day-folders past their retention (G5). Run by the admins' daily job."""
    today = today or utc_now().date()
    removed: list[Path] = []
    for stream, days in (("app", settings.app_retention_days), ("audit", settings.audit_retention_days)):
        base = settings.var_dir / "logs" / stream
        if not base.is_dir():
            continue
        for day_dir in sorted(base.iterdir()):
            try:
                day = dt.date.fromisoformat(day_dir.name)
            except ValueError:
                continue
            if (today - day).days > days:
                shutil.rmtree(day_dir)
                removed.append(day_dir)
    return removed
