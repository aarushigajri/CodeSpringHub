"""CodeSpringApp (James's Shiny app): find the person's running App and link into it (decided 2026-12-16).

The Hub never starts, stops or passes through the App. People open it with James's launcher
(`codespring app`, or `codespring both` for the App and the Hub portal), which installs the current
App under ~/.codespring/runtime, starts it with a private token and opens it through its own SSH
tunnel. The Hub only reads where that App is listening (~/.codespringweb/codespringweb_<port>.url and
.pid, written by run_codespringweb.sh) so it can offer a link to a run's results in the browser that
already has the App open (the App's sign-in cookie is already there).
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from ..core import user_space

LAUNCH_APP = "codespring app"
LAUNCH_HUB = "codespring hub"
LAUNCHER_URL = "https://github.com/jamesrouse1/CodeSpringLauncher"
_RUN_MARK = "# codespring_run = "


def home() -> Path:
    return Path(user_space.home_dir()) / ".codespringweb"


@dataclass(frozen=True)
class App:
    pid: int
    port: int


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _answers(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def running() -> App | None:
    """The person's App on this node, newest first, if it is up and answering."""
    folder = home()
    if not folder.is_dir():
        return None
    files = []
    for url_file in folder.glob("codespringweb_*.url"):
        try:
            files.append((url_file.stat().st_mtime, url_file))
        except OSError:
            continue
    for _, url_file in sorted(files, reverse=True):
        port = url_file.stem.rsplit("_", 1)[-1]
        try:
            pid = int(url_file.with_suffix(".pid").read_text().split()[0])
        except (OSError, ValueError, IndexError):
            continue
        if port.isdigit() and _alive(pid) and _answers(int(port)):
            return App(pid, int(port))
    return None


def project_for_run(run_id: str) -> str | None:
    """The App project csp registered for a run ("<key>/<name>"), read from the App's own project
    configs (csp writes "# codespring_run = <run_id>" as their first line; the name may have had
    "_<pipeline>" added on a clash, so this is more reliable than guessing from the project)."""
    root = home() / "project_configs"
    if not root.is_dir():
        return None
    wanted = _RUN_MARK + run_id
    for path in sorted(root.glob("*/*.py")):
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                first = fh.readline().strip()
        except OSError:
            continue
        if first == wanted:
            return f"{path.parent.name}/{path.stem}"
    return None


def link(app: App, project: str | None = None, view: str = "results") -> str:
    """A link into the running App, at a project's view when given. It works in the browser that
    already has the App open (the launcher tunnels the same port number when it is free)."""
    query = "?" + urlencode({"project": project, "view": view}) if project else ""
    return f"http://localhost:{app.port}/{query}"
