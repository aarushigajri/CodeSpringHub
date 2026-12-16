"""The call James's launcher makes for `codespring hub` / `codespring both` (same as v1's).

The launcher runs, on a login node as the person:

    <install>/.venv/bin/python -c "from codespringhub.portal_launch import open_portal; ..."

and reads {"link": "http://localhost:<port>/#ticket=<ticket>"} from the last line of output, then
tunnels that port from the laptop and opens the link. Switching the launcher from v1 to v2 means
changing only its HUB_ROOT and python path.
"""

from __future__ import annotations

from typing import Any

from .core import logging as hublog
from .core import user_space
from .core.config import settings
from .core.identity import current_user
from .services import portal


def open_portal(user: str | None = None) -> dict[str, Any]:
    """Start the person's portal if needed and give a one-time link to its home page."""
    cfg = settings()
    me = current_user()
    if user not in (None, me):
        raise PermissionError("open_portal runs as the person whose portal it opens.")
    user_space.ensure(cfg, me)
    found, started = portal.ensure(cfg, me)
    ticket = portal.issue_ticket(cfg, me)
    rec = hublog.record(
        cfg,
        "portal action",
        {
            "event.name": "portal.action",
            "enduser.id": me,
            "hub.channel": "launcher",
            "portal.action": "launcher_open",
            "portal.fields": {"started_now": started},
            "outcome": "ok",
        },
        "INFO",
    )
    hublog.write(cfg, "audit", me, rec)
    hublog.write(cfg, "activity", me, rec)
    return {
        "link": f"http://localhost:{found.port}/#ticket={ticket}",
        "port": found.port,
        "started_now": started,
        "expires_in_minutes": cfg.link_ttl_seconds // 60,
    }
