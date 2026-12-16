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
from dataclasses import dataclass, field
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


# setgid + sticky, group rwx, others -wx: a "drop box". Everyone at CSHL runs the Hub under their own
# account, so anyone may add their own file, but only the admins' group can list the folder, and the
# files themselves are 0640 (the person and the admins' group). Sticky: nobody removes others' files.
SHARED_DIR_MODE = 0o3773


def shared_dir(path: Path, root: Path) -> None:
    """Create a folder that everyone writes into (a day's audit or app log, or var/users).

    Drop-box mode (SHARED_DIR_MODE): setgid so files get the admins' group, sticky so people can't
    delete or rename each other's files, and others may add files but not list them. Only folders made here are chmod-ed (never an existing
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
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o640)
        # In a drop-box folder anyone could make a file named after someone else first: never write
        # into a file that isn't this account's own (it could be readable by whoever made it).
        if os.fstat(fd).st_uid != os.geteuid():
            os.close(fd)
            raise PermissionError(f"{path.name} belongs to another account")
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)
        return True
    except Exception as e:  # noqa: BLE001 - logging must never take a reply down
        print(f"codespringhub: {stream} log not written ({type(e).__name__}: {e})", file=sys.stderr)
        return False


LOG_STREAMS = ("app", "audit")
DAYS_AHEAD = 7  # the daily job makes this many days' folders ahead, so the admin owns them


@dataclass
class Pruned:
    removed: list[Path] = field(default_factory=list)  # expired files and emptied day folders
    kept: list[Path] = field(default_factory=list)  # expired files the admin may not delete


def prepare_days(settings: Settings, today: dt.date | None = None, ahead: int = DAYS_AHEAD) -> list[Path]:
    """Make the app and audit day folders for today and the next days (G5). Run by the admin's
    daily job, so the admin owns every day folder: in a sticky folder its owner may delete anyone's
    file, which is what lets prune() remove everyone's expired logs. People never delete logs,
    not even their own, through the Hub."""
    today = today or utc_now().date()
    made: list[Path] = []
    for stream in LOG_STREAMS:
        for n in range(ahead + 1):
            day_dir = settings.var_dir / "logs" / stream / (today + dt.timedelta(days=n)).isoformat()
            if not day_dir.is_dir():
                shared_dir(day_dir, settings.var_dir)
                made.append(day_dir)
    return made


def _expired_days(settings: Settings, today: dt.date) -> list[Path]:
    days_kept = {"app": settings.app_retention_days, "audit": settings.audit_retention_days}
    out: list[Path] = []
    for stream in LOG_STREAMS:
        base = settings.var_dir / "logs" / stream
        if not base.is_dir():
            continue
        for day_dir in sorted(base.iterdir()):
            try:
                day = dt.date.fromisoformat(day_dir.name)
            except ValueError:
                continue
            if day_dir.is_dir() and (today - day).days > days_kept[stream]:
                out.append(day_dir)
    return out


def prune(settings: Settings, today: dt.date | None = None) -> Pruned:
    """Delete app and audit logs past their retention (G5). Run by the admin's daily job.

    A file the admin may not delete (in a day folder someone else made, before prepare_days ran)
    is kept and reported; the folder goes once it is empty."""
    today = today or utc_now().date()
    result = Pruned()
    for day_dir in _expired_days(settings, today):
        for f in sorted(day_dir.iterdir()):
            try:
                if f.is_dir() and not f.is_symlink():
                    shutil.rmtree(f)
                else:
                    f.unlink()
                result.removed.append(f)
            except FileNotFoundError:
                continue
            except PermissionError:
                result.kept.append(f)
        try:
            day_dir.rmdir()
            result.removed.append(day_dir)
        except OSError:
            continue  # not empty, or not ours to remove
    return result
