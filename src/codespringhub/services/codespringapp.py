"""CodeSpringApp (James's Shiny app): one-click links into the person's App, starting it if needed.

As in v1, the Hub starts the person's App from BSR's shared install (run_codespringweb.sh, under
their own account, on this login node) when none is running, and keeps it running after the last tab
closes. A link carries a one-time ticket in its #fragment: the Hub writes
~/.codespringweb/open_tickets/<ticket> (an expiry time, readable only by the person) and the App
swaps it for a browser key, so one click opens it signed in. The App's port (20000 + uid % 20000)
reaches the laptop through Claude Desktop's SSH login or the launcher's `codespring hub` tunnel.

An App the person started with the launcher (`codespring app`) is used as it is; starting another
would stop it (run_codespringweb.sh stops a person's other Apps). A shared App started before its
code last changed still serves the old code, so it is restarted.
"""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from ..core import user_space
from ..core.config import Settings
from ..core.errors import BackendError

LAUNCH_APP = "codespring app"
LAUNCH_HUB = "codespring hub"
LAUNCHER_URL = "https://github.com/jamesrouse1/CodeSpringLauncher"
_RUN_MARK = "# codespring_run = "
START_SECONDS = 120


def home() -> Path:
    return Path(user_space.home_dir()) / ".codespringweb"


@dataclass(frozen=True)
class App:
    pid: int
    port: int
    shared: bool = False  # started from BSR's shared install (by the Hub), not the launcher's copy


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return False


def _answers(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def _found(suite: Path | None) -> tuple[App, float] | None:
    """The person's App on this node (newest first) if it is up and answering, with its start time."""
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
        pid_file = url_file.with_suffix(".pid")
        try:
            pid = int(pid_file.read_text().split()[0])
            started = pid_file.stat().st_mtime  # written as the App starts
        except (OSError, ValueError, IndexError):
            continue
        if port.isdigit() and _alive(pid) and _answers(int(port)):
            shared = suite is not None and str(suite) in _cmdline(pid)
            return App(pid, int(port), shared), started
    return None


def running(suite: Path | None = None) -> App | None:
    """The person's running App, if any (`suite`: the shared install, to tell which kind it is)."""
    found = _found(suite)
    return found[0] if found else None


def _code_changed_since(suite: Path, when: float) -> bool:
    for path in [suite / "app.R", *sorted((suite / "R").glob("*.R"))]:
        try:
            if path.stat().st_mtime > when:
                return True
        except OSError:
            continue
    return False


def _stop(app: App, suite: Path, wait_seconds: float = 10) -> bool:
    """Stop an outdated shared App. Only a process that really is the shared App (a pid can be reused)."""
    cmd = _cmdline(app.pid)
    if app.pid == os.getpid() or "runApp" not in cmd or str(suite) not in cmd:
        return False
    try:
        os.kill(app.pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if not _alive(app.pid):
            return True
        time.sleep(0.2)
    return False


def _start(cfg: Settings, wait_seconds: int = START_SECONDS) -> App:
    script = cfg.codespringapp_dir / "run_codespringweb.sh"
    if not script.is_file():
        raise BackendError("CodeSpringApp isn't installed for the Hub. Tell BSR.")
    log_dir = Path(user_space.home_dir()) / ".codespring"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "codespringapp-start.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CSL_")}
    # Like the portal, the App keeps running after the last tab closes, so a later link finds it
    # where it was (its own default is to stop 5 minutes after the last browser session ends).
    env["CSL_WEB_IDLE_SHUTDOWN_SECONDS"] = "0"
    with log.open("w") as fh:
        subprocess.Popen(  # noqa: S603 - a fixed script from the shared install, no shell
            ["setsid", "bash", str(script)],  # noqa: S607 - setsid and bash from the system PATH
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=fh,
            env=env,
            cwd=user_space.home_dir(),
            start_new_session=True,
        )
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        time.sleep(2)
        app = running(cfg.codespringapp_dir)
        if app:
            return app
    raise BackendError(f"CodeSpringApp didn't start within {wait_seconds} seconds. Its log: {log}")


def ensure(cfg: Settings) -> tuple[App, bool]:
    """The person's App, started (or restarted, if outdated) when needed; True when started now."""
    found = _found(cfg.codespringapp_dir)
    if found:
        app, started = found
        if not (app.shared and _code_changed_since(cfg.codespringapp_dir, started)):
            return app, False
        if not _stop(app, cfg.codespringapp_dir):
            return app, False  # couldn't stop it: the old code still opens
    return _start(cfg), True


def issue_ticket(cfg: Settings) -> str:
    """A one-time ticket the App accepts until the link expires (the same lifetime as portal links)."""
    folder = home() / "open_tickets"
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    ticket = secrets.token_urlsafe(32)
    fd = os.open(folder / ticket, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(f"{time.time() + cfg.link_ttl_seconds:.0f}\n")
    return ticket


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


def link(app: App, project: str | None = None, view: str = "results", ticket: str | None = None) -> str:
    """A link into the App, at a project's view when given; with a ticket it signs the browser in."""
    query = "?" + urlencode({"project": project, "view": view}) if project else ""
    return f"http://localhost:{app.port}/{query}" + (f"#ticket={ticket}" if ticket else "")


def open_link(cfg: Settings, project: str | None = None, view: str = "results") -> dict[str, object]:
    """Start the App if needed and give a one-time, one-click link into it."""
    app, started = ensure(cfg)
    return {
        "link": link(app, project, view, issue_ticket(cfg)),
        "port": app.port,
        "started_now": started,
        "expires_in_minutes": cfg.link_ttl_seconds // 60,
    }
