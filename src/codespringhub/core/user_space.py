"""Each person's folders, created quietly on first use (decisions F1, F2 and the E1 exception to D6).

    ~/CodeSpring/          what people see and edit: context.md and docs/
    ~/.codespring/         settings and keys (csp already reads it; its runs/ live here)
    <var>/users/<user>/    BSR's private space for the person: activity log, indexes, plans

Only empty folders and an empty context page are created; nothing that exists is ever changed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .identity import home_dir

__all__ = ["CONTEXT_TEMPLATE", "UserSpace", "ensure", "home_dir", "paths_for"]

CONTEXT_TEMPLATE = """---
title: My context
scope: personal
---

<!-- Claude reads this page before giving you personal advice. Keep it short. -->

## Research area

## Organisms and systems

## Usual assays and data

## Preferences
<!-- For example: R rather than Python, plots as PDF, adjusted p < 0.05 -->
"""


@dataclass
class UserSpace:
    visible: Path
    hidden: Path
    bsr: Path
    created: list[str] = field(default_factory=list)

    @property
    def context_page(self) -> Path:
        return self.visible / "context.md"

    @property
    def docs_dir(self) -> Path:
        return self.visible / "docs"


def _expand(template: str, home: str) -> Path:
    if template == "~" or template.startswith("~/"):
        return Path(home) / template[2:]
    return Path(template)


def paths_for(settings: Settings, user: str, home: str | None = None) -> UserSpace:
    home = home or home_dir()
    return UserSpace(
        visible=_expand(settings.user_visible_dir, home),
        hidden=_expand(settings.user_hidden_dir, home),
        bsr=settings.var_dir / "users" / user,
    )


def _mkdir(path: Path, mode: int, label: str, created: list[str]) -> None:
    if path.is_dir():
        return
    path.mkdir(parents=True, mode=mode)
    created.append(label)


def ensure(settings: Settings, user: str, home: str | None = None) -> UserSpace:
    """Create whatever is missing and report it in `.created` (labels, never full paths)."""
    space = paths_for(settings, user, home)
    created: list[str] = []
    _mkdir(space.visible, 0o700, "~/CodeSpring", created)
    _mkdir(space.docs_dir, 0o700, "~/CodeSpring/docs", created)
    _mkdir(space.hidden, 0o700, "~/.codespring", created)
    # 2750: the person, plus read for the admins' group that var/ hands down (setgid); nobody else.
    _mkdir(space.bsr, 0o2750, "BSR space", created)
    if not space.context_page.exists():
        fd = os.open(space.context_page, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(CONTEXT_TEMPLATE)
        created.append("~/CodeSpring/context.md")
    space.created = created
    return space
