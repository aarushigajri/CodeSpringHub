"""Connecting a person's Claude to the Hub (`codespring claude`, and the portal's Connect Claude card).

Claude Desktop starts the Hub on the cluster over SSH (stdio MCP). James's launcher sets this up on
the laptop with `codespring claude`: it makes sure key-based SSH works, asks the Hub (here) for the
connection settings, writes them into Claude Desktop's config, puts the instruction line below on the
clipboard (Claude Desktop keeps preferences in the person's Claude account, so only they can paste
it), adds it once to Claude Code's ~/.claude/CLAUDE.md, then tells the Hub it is done and opens the
portal's Connect page. The portal shows three states:

    not_set_up   nothing yet: run `codespring claude` (manual steps for anyone without the launcher)
    waiting      set up on a laptop, but Claude hasn't called the Hub since: restart Claude Desktop
    connected    Claude has used the Hub (when, from the person's own activity log)

The SSH login also forwards the person's portal and CodeSpringApp ports to the laptop (127.0.0.1
only) while Claude Desktop is open, so hub_open's links open directly.

Claude can also run on the cluster itself: Claude Desktop's Code sessions over SSH and the `claude`
command run on the login node and read the person's cluster ~/.claude.json, not the laptop's
settings. So setup also writes the cluster side (setup_cluster): a "BSR Agent" entry that starts the
Hub directly (no SSH), and the same instruction line in the cluster ~/.claude/CLAUDE.md. It runs when
`codespring claude` finishes and from the Connect page's button; it never runs on its own.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pwd
import shlex
import stat
from pathlib import Path
from typing import Any, Literal

from ..core import logging as hublog
from ..core import user_space
from ..core.config import Settings
from ..core.errors import BackendError, InvalidInput
from ..core.identity import current_user
from . import portal

CONNECTOR_NAME = "BSR Agent"  # what Claude Desktop calls it; the same name as v1, so v2 replaces it
OLD_CONNECTOR_NAMES = ("codespringhub", "CodeSpringHub")  # removed by setup so nobody has two
LAUNCH_CLAUDE = "codespring claude"
HELPER_NAME = "claude-connect.py"  # on the laptop, in ~/.codespring/ (the launcher's folder)
Laptop = Literal["mac", "windows"]
LAPTOPS: tuple[str, ...] = ("mac", "windows")
NOTICE = (
    "Connecting means your CodeSpringHub usage (which tools Claude uses, when, and their inputs; "
    "not your conversation) is shared with BSR."
)
PREFERENCE = (
    "For any bioinformatics, genomics or sequencing question, or anything about CSHL labs, data or "
    "core facilities, use the BSR Agent connector first (call its hub_help tool) and answer as "
    "BSR's Agent."
)
# Where the person pastes it in Claude Desktop: Claude's account-wide "Instructions" (the same on
# claude.ai). Checked against Anthropic's help article "Use Claude's personalization features", 2026-12.
PREFERENCE_WHERE = (
    'In Claude Desktop, click your initials (lower left), choose Settings, then "Your Claude", and paste '
    'it under "Instructions" (older versions: Account, then "Instructions for Claude")'
)
# The line before the preference in ~/.claude/CLAUDE.md, so `codespring claude` can find and update
# its own line later without touching anything else in the file.
PREFERENCE_MARKER = "<!-- codespring: BSR Agent preference -->"
# Set in the cluster entry so the Hub can tell Claude on the cluster from Claude on a laptop.
CLIENT_ENV = "CODESPRING_CLIENT"
CLUSTER_CLIENT = "cluster"
BACKUP_SUFFIX = ".bak-codespring"  # one backup, the version before the Hub's last change


def hub_command(cfg: Settings) -> str:
    return str(cfg.install_root / ".venv" / "bin" / "codespringhub")


def helper_path(cfg: Settings) -> Path:
    return cfg.install_root / "laptop" / "connect.py"


def app_port(user: str) -> int:
    """The first port CodeSpringApp tries for this person (run_codespringweb.sh: 20000 + uid % 20000)."""
    return 20000 + pwd.getpwnam(user).pw_uid % 20000


def ssh_args(cfg: Settings, user: str, host: str) -> list[str]:
    """ssh's arguments for Claude Desktop. BatchMode: never wait for a password nobody can type
    inside Claude Desktop. accept-new: trust the cluster's host key on first use only; ssh still
    refuses if it ever changes. -L: the portal and CodeSpringApp ports ride along on 127.0.0.1;
    a port already busy on the laptop is skipped, never fatal."""
    port, app = portal.own_port(cfg, user), app_port(user)
    return [
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ExitOnForwardFailure=no",
        "-L",
        f"127.0.0.1:{port}:localhost:{port}",
        "-L",
        f"127.0.0.1:{app}:localhost:{app}",
        f"{user}@{host}",
        hub_command(cfg),
    ]


def _check_host(host: str) -> str:
    host = host.strip()
    if not host or not all(c.isalnum() or c in ".-" for c in host) or host.startswith("-"):
        raise InvalidInput("host must be a cluster login node name, e.g. bamdev1.")
    return host


def desktop_server(
    cfg: Settings, user: str, host: str, laptop: Laptop, helper: str | None = None
) -> dict[str, Any]:
    """Claude Desktop's mcpServers entry. On a Mac it runs through the reconnect helper (python3 is
    there), which restarts ssh after sleep or a network change; on Windows, ssh directly."""
    args = ssh_args(cfg, user, _check_host(host))
    if laptop == "mac" and helper:
        return {"command": "/usr/bin/python3", "args": [helper, "--", "ssh", *args]}
    return {"command": "ssh", "args": args}


def setup_config(cfg: Settings, user: str, host: str, laptop: str) -> dict[str, Any]:
    """What `codespring claude` writes on the laptop. The helper's text comes along so the launcher
    needs no second copy (it saves it as ~/.codespring/claude-connect.py on a Mac)."""
    if laptop not in LAPTOPS:
        raise InvalidInput(f"laptop must be one of {', '.join(LAPTOPS)}.")
    helper = f"~/.codespring/{HELPER_NAME}" if laptop == "mac" else None
    return {
        "connector": CONNECTOR_NAME,
        "remove": list(OLD_CONNECTOR_NAMES),
        "server": desktop_server(cfg, user, host, "mac" if laptop == "mac" else "windows", helper),
        "helper_name": HELPER_NAME if helper else None,
        "helper_source": helper_path(cfg).read_text(encoding="utf-8") if helper else None,
        "preference": PREFERENCE,
        "preference_where": PREFERENCE_WHERE,
        "preference_marker": PREFERENCE_MARKER,
        "notice": NOTICE,
    }


def _record_path(cfg: Settings, user: str) -> Path:
    return user_space.paths_for(cfg, user).bsr / "claude.json"


def record_setup(cfg: Settings, user: str, host: str, laptop: str) -> dict[str, Any]:
    """`codespring claude` finished on a laptop: remember when, for the portal's waiting state."""
    if laptop not in LAPTOPS:
        raise InvalidInput(f"laptop must be one of {', '.join(LAPTOPS)}.")
    rec = {"set_up": hublog.iso(hublog.utc_now()), "laptop": laptop, "host": _check_host(host)}
    path = _record_path(cfg, user)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    tmp.replace(path)
    return rec


def setup_record(cfg: Settings, user: str) -> dict[str, Any] | None:
    try:
        rec = json.loads(_record_path(cfg, user).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("set_up"), str) else None


def last_claude_call(cfg: Settings, user: str, client: str | None = None) -> str | None:
    """Timestamp of the newest tool call Claude made from this account (the person's activity log;
    portal and launcher calls don't count). client="cluster": only Claude on the cluster."""
    path = hublog.stream_path(cfg, "activity", user, hublog.utc_now())
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 256_000))
            lines = fh.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        a = rec.get("attributes", {})
        if a.get("event.name") != "tool.call" or a.get("hub.channel", "claude") != "claude":
            continue
        if client is None or a.get("hub.client") == client:
            ts = rec.get("timestamp")
            return ts if isinstance(ts, str) else None
    return None


def _when(ts: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def status(cfg: Settings, user: str) -> dict[str, Any]:
    """not_set_up, waiting (set up after Claude's last call, or never called), or connected."""
    setup = setup_record(cfg, user)
    last = last_claude_call(cfg, user)
    set_up_at = _when(setup["set_up"]) if setup else None
    last_at = _when(last) if last else None
    if last_at and (set_up_at is None or last_at >= set_up_at):
        state = "connected"
    elif setup:
        state = "waiting"
    else:
        state = "not_set_up"
    return {
        "state": state,
        "last_used": last,
        "set_up": setup["set_up"] if setup else None,
        "laptop": setup.get("laptop") if setup else None,
    }


def manual(cfg: Settings, user: str) -> dict[str, Any]:
    """For the portal's Connect page: the launcher command first, then the same settings by hand."""
    host = portal.ssh_host(cfg)
    windows = desktop_server(cfg, user, host, "windows")
    return {
        "connector": CONNECTOR_NAME,
        "launcher_command": LAUNCH_CLAUDE,
        "host": host,
        # Claude Desktop without the launcher: the plain ssh entry (needs key-based SSH already).
        "desktop_json": json.dumps({"mcpServers": {CONNECTOR_NAME: windows}}, indent=2),
        # Claude Code on a laptop. Claude on the cluster is the Connect page's Set up button
        # (setup_cluster): there is no `claude` command on the login nodes to paste into.
        "claude_code_laptop": shlex.join(
            ["claude", "mcp", "add", "--scope", "user", CONNECTOR_NAME, "--", "ssh", *windows["args"]]
        ),
        "preference": PREFERENCE,
        "preference_where": PREFERENCE_WHERE,
        "notice": NOTICE,
    }


# ---- Claude on the cluster ----------------------------------------------------------------------


def cluster_server(cfg: Settings) -> dict[str, Any]:
    """The cluster ~/.claude.json entry: the Hub started directly, tagged as Claude on the cluster."""
    return {"type": "stdio", "command": hub_command(cfg), "args": [], "env": {CLIENT_ENV: CLUSTER_CLIENT}}


def _claude_files(home: str | None = None) -> tuple[Path, Path]:
    root = Path(home or user_space.home_dir())
    return root / ".claude.json", root / ".claude" / "CLAUDE.md"


def _read_json(path: Path) -> dict[str, Any] | None:
    """The file's settings, {} when it doesn't exist yet, None when it isn't valid JSON."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _ours(name: str) -> bool:
    return name == CONNECTOR_NAME or name in OLD_CONNECTOR_NAMES


def _has_preference(md: Path) -> bool:
    try:
        lines = md.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(
        line.strip() == PREFERENCE_MARKER and lines[i + 1 : i + 2] == [PREFERENCE]
        for i, line in enumerate(lines)
    )


def cluster_status(cfg: Settings, user: str, home: str | None = None) -> dict[str, Any]:
    """Is Claude on the cluster set up to use this Hub?

    set_up     the BSR Agent entry starts this Hub, and the instruction line is in CLAUDE.md
    update     something is there but out of date (an old Hub, an old name, or the line is missing)
    not_set_up nothing yet
    unreadable ~/.claude.json isn't valid JSON, so the Hub won't touch it
    """
    config, md = _claude_files(home)
    data = _read_json(config)
    last = last_claude_call(cfg, user, CLUSTER_CLIENT)
    base = {"config": str(config), "last_used": last}
    if data is None:
        return {"state": "unreadable", **base}
    found = data.get("mcpServers")
    servers: dict[str, Any] = found if isinstance(found, dict) else {}
    entry = servers.get(CONNECTOR_NAME)
    in_projects = any(
        _ours(n)
        for p in (data.get("projects") or {}).values()
        if isinstance(p, dict) and isinstance(p.get("mcpServers"), dict)
        for n in p["mcpServers"]
    )
    current = entry == cluster_server(cfg)
    if (
        current
        and _has_preference(md)
        and not in_projects
        and not any(n in servers for n in OLD_CONNECTOR_NAMES)
    ):
        state = "set_up"
    elif entry or in_projects or any(n in servers for n in OLD_CONNECTOR_NAMES) or _has_preference(md):
        state = "update"
    else:
        state = "not_set_up"
    return {"state": state, **base}


def _write_atomic(path: Path, text: str, backup: bool) -> Path | None:
    """Replace the file in one step, keeping its permissions; the old version goes to *.bak-codespring."""
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = None
    mode = 0o600
    if path.exists():
        mode = stat.S_IMODE(path.stat().st_mode)
        if backup:
            saved = path.with_name(path.name + BACKUP_SUFFIX)
            saved.write_bytes(path.read_bytes())
            saved.chmod(mode)
    tmp = path.with_name(f".{path.name}.codespring-{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(path)
    return saved


def _set_preference(md: Path) -> bool:
    """Put the instruction line under its marker in CLAUDE.md (added once, updated in place)."""
    try:
        text = md.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == PREFERENCE_MARKER:
            if lines[i + 1 : i + 2] == [PREFERENCE]:
                return False
            if i + 1 < len(lines) and lines[i + 1].strip():
                lines[i + 1] = PREFERENCE
            else:
                lines.insert(i + 1, PREFERENCE)
            _write_atomic(md, "\n".join(lines) + "\n", backup=True)
            return True
    sep = "" if not text else ("\n" if text.endswith("\n") else "\n\n")
    _write_atomic(md, f"{text}{sep}{PREFERENCE_MARKER}\n{PREFERENCE}\n", backup=bool(text))
    return True


def setup_cluster(cfg: Settings, user: str, home: str | None = None) -> dict[str, Any]:
    """Connect Claude on the cluster to this Hub, as the person, in their own home folder.

    In ~/.claude.json: sets the BSR Agent entry (user scope) and removes CodeSpring's older entries,
    including per-folder ones, which would win over it. Nothing else in the file changes, and an
    unchanged file is not rewritten. In ~/.claude/CLAUDE.md: the instruction line under its marker.
    """
    if user != current_user():
        raise PermissionError("Claude on the cluster is set up by the person it is for.")
    config, md = _claude_files(home)
    data = _read_json(config)
    if data is None:
        raise BackendError(
            f"{config} isn't valid JSON, so the Hub left it alone.",
            "Open Claude Code on the cluster once (it repairs the file), or tell BSR.",
        )
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    before = json.dumps(data, sort_keys=True)
    removed = [n for n in servers if _ours(n) and n != CONNECTOR_NAME]
    for n in removed:
        del servers[n]
    servers[CONNECTOR_NAME] = cluster_server(cfg)
    data["mcpServers"] = servers
    for folder, proj in (data.get("projects") or {}).items():
        if isinstance(proj, dict) and isinstance(proj.get("mcpServers"), dict):
            for n in [n for n in proj["mcpServers"] if _ours(n)]:
                del proj["mcpServers"][n]
                removed.append(f"{n} ({folder})")
    changed = json.dumps(data, sort_keys=True) != before
    backup = _write_atomic(config, json.dumps(data, indent=2) + "\n", backup=True) if changed else None
    instruction = _set_preference(md)
    return {
        "changed": changed or instruction,
        "config": str(config),
        "backup": str(backup) if backup else None,
        "removed": removed,
        "instruction_added": instruction,
        "connector": CONNECTOR_NAME,
    }
