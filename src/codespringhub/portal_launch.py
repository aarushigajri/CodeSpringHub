"""The call James's launcher makes for `codespring hub` / `codespring both` (same as v1's).

The launcher runs, on a login node as the person:

    <install>/.venv/bin/python -c "from codespringhub.portal_launch import open_portal; ..."

and reads {"link": "http://localhost:<port>/#ticket=<ticket>"} from the last line of output, then
tunnels that port from the laptop and opens the link. Switching the launcher from v1 to v2 means
changing only its HUB_ROOT and python path.

`codespring claude` makes two more calls: claude_config (the Claude Desktop settings to write on the
laptop) and, once they are written, claude_done (remember the setup, connect Claude on the cluster
too, then a link to the Connect page, which shows whether Claude has connected).
"""

from __future__ import annotations

from typing import Any

from .core import logging as hublog
from .core import user_space
from .core.config import Settings, settings
from .core.identity import current_user
from .services import connect, portal

PAGES = {"home": "/", "connect": "/connect", "settings": "/settings", "about": "/about"}


def _me(user: str | None, what: str) -> str:
    me = current_user()
    if user not in (None, me):
        raise PermissionError(f"{what} runs as the person it is for.")
    return me


def _launcher_event(cfg: Settings, me: str, action: str, fields: dict[str, Any]) -> None:
    rec = hublog.record(
        cfg,
        "portal action",
        {
            "event.name": "portal.action",
            "enduser.id": me,
            "hub.channel": "launcher",
            "portal.action": action,
            "portal.fields": fields,
            "outcome": "ok",
        },
        "INFO",
    )
    hublog.write(cfg, "audit", me, rec)
    hublog.write(cfg, "activity", me, rec)


def claude_config(host: str, laptop: str, user: str | None = None) -> dict[str, Any]:
    """The Claude Desktop entry `codespring claude` writes on the laptop (host: the login node the
    launcher reached; laptop: mac or windows). Changes nothing on the cluster."""
    cfg = settings()
    me = _me(user, "claude_config")
    return connect.setup_config(cfg, me, host, laptop)


def claude_done(host: str, laptop: str, user: str | None = None) -> dict[str, Any]:
    """Claude Desktop is set up on the laptop: remember it, set up Claude on the cluster as well
    (Code sessions over SSH run there and read the cluster's settings, not the laptop's), and open
    the portal's Connect page. A cluster problem never undoes the laptop setup: the page shows it."""
    cfg = settings()
    me = _me(user, "claude_done")
    user_space.ensure(cfg, me)
    connect.record_setup(cfg, me, host, laptop)
    try:
        cluster = "changed" if connect.setup_cluster(cfg, me)["changed"] else "already set up"
    except Exception as exc:  # noqa: BLE001 - reported on the Connect page, never fatal here
        cluster = f"failed: {exc}"
    _launcher_event(cfg, me, "claude_setup", {"laptop": laptop, "cluster": cluster})
    out = open_portal(me, page="connect")
    out["cluster"] = cluster
    return out


def open_portal(user: str | None = None, page: str = "home") -> dict[str, Any]:
    """Start the person's portal if needed and give a one-time link to one of its pages."""
    cfg = settings()
    me = _me(user, "open_portal")
    if page not in PAGES:
        raise ValueError(f"page must be one of {', '.join(PAGES)}")
    user_space.ensure(cfg, me)
    found, started = portal.ensure(cfg, me)
    ticket = portal.issue_ticket(cfg, me)
    _launcher_event(cfg, me, "launcher_open", {"started_now": started})
    return {
        "link": f"http://localhost:{found.port}{PAGES[page]}#ticket={ticket}",
        "port": found.port,
        "started_now": started,
        "expires_in_minutes": cfg.link_ttl_seconds // 60,
    }
