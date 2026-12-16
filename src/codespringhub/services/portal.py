"""Each person's portal on the cluster: find or start it, and open it with one-time links (H4, E1).

The portal is a small web server run as the person, on the login node, listening on 127.0.0.1 only.
Anyone else logged in to that node could reach the port, so nothing is served without a session
cookie, and a session is only given for a one-time ticket:

    hub_open (as the person)  ->  writes ~/.codespring/portal/tickets/<sha256 of ticket> (expiry)
    link  http://localhost:<port>/<page>#ticket=<ticket>      (the #fragment never reaches a server log)
    browser page              ->  POST /api/session {ticket}  ->  ticket used up, HttpOnly cookie set

The ticket file holds only a hash, so the link itself is never stored. With host_mode vm the portal
sits behind CSHL sign-in instead: plain links, no tickets, no tunnel.
"""

from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import secrets
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..core import user_space
from ..core.config import Settings
from ..core.errors import BackendError, Timeout

TICKET_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
PORT_SPAN = 50  # ports tried after the person's own, if it is taken
START_WAIT_SECONDS = 60


# ---- where things live --------------------------------------------------------------------------


def folder(cfg: Settings, user: str) -> Path:
    """~/.codespring/portal/ (private to the person)."""
    return user_space.paths_for(cfg, user).hidden / "portal"


def state_file(cfg: Settings, user: str) -> Path:
    """Written by the running portal. One per login node, because homes are shared across nodes."""
    return folder(cfg, user) / f"{socket.gethostname().split('.')[0]}.json"


def tickets_dir(cfg: Settings, user: str) -> Path:
    return folder(cfg, user) / "tickets"


def own_port(cfg: Settings, user: str) -> int:
    """The person's usual port: port_base + uid % 20000, so an SSH forward set up once keeps working."""
    return cfg.portal_port_base + pwd.getpwnam(user).pw_uid % 20000


def ssh_host(cfg: Settings) -> str:
    """The name a laptop on the CSHL network uses for the login node."""
    host = cfg.portal_ssh_host
    if "." in host:
        return host
    try:
        socket.gethostbyname(f"{host}.cshl.edu")
        return f"{host}.cshl.edu"
    except OSError:
        return host


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)


# ---- tickets and sessions -----------------------------------------------------------------------


def _hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def issue_ticket(cfg: Settings, user: str, now: float | None = None) -> str:
    """A new one-time ticket, valid for timeouts.link_ttl_seconds."""
    folder_ = tickets_dir(cfg, user)
    _private_dir(folder_.parent)
    _private_dir(folder_)
    now = time.time() if now is None else now
    for old in folder_.iterdir():  # tidy expired ones
        try:
            if float(old.read_text()) < now:
                old.unlink()
        except (OSError, ValueError):
            continue
    ticket = secrets.token_urlsafe(32)
    fd = os.open(folder_ / _hash(ticket), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(str(now + cfg.link_ttl_seconds))
    return ticket


def redeem_ticket(cfg: Settings, user: str, ticket: str, now: float | None = None) -> bool:
    """True once for a valid, unexpired ticket; the ticket is used up either way."""
    if not TICKET_RE.match(ticket or ""):
        return False
    path = tickets_dir(cfg, user) / _hash(ticket)
    claimed = path.with_name(path.name + f".used{os.getpid()}")
    try:
        path.rename(claimed)  # atomic: two requests racing for one ticket can't both win
    except OSError:
        return False
    try:
        expiry = float(claimed.read_text())
    except (OSError, ValueError):
        expiry = 0.0
    claimed.unlink(missing_ok=True)
    return (time.time() if now is None else now) <= expiry


class Sessions:
    """Browser sessions of one running portal (in memory: a restarted portal needs a new link)."""

    def __init__(self, max_age: int = 12 * 3600) -> None:
        self.max_age = max_age
        self._ids: dict[str, float] = {}

    def new(self) -> str:
        sid = secrets.token_urlsafe(32)
        self._ids[sid] = time.time() + self.max_age
        return sid

    def valid(self, sid: str | None) -> bool:
        if not sid:
            return False
        expiry = self._ids.get(sid)
        if expiry is None:
            return False
        if expiry < time.time():
            self._ids.pop(sid, None)
            return False
        return True


def cookie_name(user: str) -> str:
    return "csh_portal_" + re.sub(r"[^A-Za-z0-9_]", "_", user)


# ---- the running portal -------------------------------------------------------------------------


@dataclass(frozen=True)
class Running:
    pid: int
    port: int
    started: float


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


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def code_mtime(cfg: Settings) -> float:
    """Newest change to the code a running portal serves (Python package and built web app)."""
    package = Path(__file__).resolve().parents[1]
    newest = 0.0
    for root in (package, cfg.install_root / "portal" / "dist"):
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for n in names:
                if n.endswith(".pyc"):
                    continue
                try:
                    newest = max(newest, (Path(dirpath) / n).stat().st_mtime)
                except OSError:
                    continue
    return newest


def running(cfg: Settings, user: str) -> Running | None:
    try:
        state = json.loads(state_file(cfg, user).read_text())
        found = Running(int(state["pid"]), int(state["port"]), float(state["started"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not _alive(found.pid) or not _answers(found.port):
        return None
    return found


def stop(found: Running, wait_seconds: float = 10) -> bool:
    """Stop a portal process. Only ever a real portal of this account (guards a reused pid)."""
    if found.pid == os.getpid() or "codespringhub-portal" not in _cmdline(found.pid):
        return False
    try:
        os.kill(found.pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if not _alive(found.pid):
            return True
        time.sleep(0.2)
    return False


def start(cfg: Settings, user: str, wait_seconds: int = START_WAIT_SECONDS) -> Running:
    """Start the portal detached (it outlives this chat) and wait until it answers."""
    command = cfg.install_root / ".venv" / "bin" / "codespringhub-portal"
    if not command.exists():
        raise BackendError("The portal isn't installed here.", "Tell BSR.")
    _private_dir(folder(cfg, user))
    log = folder(cfg, user) / "portal.log"
    with log.open("a") as fh:
        subprocess.Popen(  # noqa: S603 - fixed program from the install
            ["setsid", str(command)],  # noqa: S607 - setsid from the system path
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=fh,
            cwd=user_space.home_dir(),
            start_new_session=True,
        )
    log.chmod(0o600)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        time.sleep(0.5)
        found = running(cfg, user)
        if found:
            return found
    raise Timeout(
        f"The portal didn't start within {wait_seconds} s.",
        "Ask again in a minute; if it keeps failing, tell BSR.",
    )


def ensure(cfg: Settings, user: str) -> tuple[Running, bool]:
    """The person's portal, started (or restarted after a code change) if needed. (portal, started_now)."""
    found = running(cfg, user)
    if found and code_mtime(cfg) > found.started and stop(found):
        found = None
    if found:
        return found, False
    return start(cfg, user), True


def pick_port(cfg: Settings, user: str) -> int:
    """The person's own port if free, else the next free one in a small span."""
    first = own_port(cfg, user)
    for port in range(first, first + PORT_SPAN):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise BackendError("No free port for the portal on this node.", "Tell BSR.")


def write_state(cfg: Settings, user: str, port: int) -> None:
    _private_dir(folder(cfg, user))
    path = state_file(cfg, user)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"pid": os.getpid(), "port": port, "started": time.time()}, fh)
    tmp.replace(path)


def ports_forwarded(cfg: Settings, user: str, port: int, proc: Path = Path("/proc")) -> bool:
    """True when the laptop already forwards this portal's port: the portal is on the person's usual
    port, and this Hub (or another Hub of this same install, for this account on this node) was
    started straight from an SSH login, as the Claude Desktop extension does with that port forwarded.
    Hubs of other installs (v1, another release) forward their own ports, so they don't count."""
    if port != own_port(cfg, user):
        return False
    me = os.getpid()
    if _started_by_ssh(me, proc):
        return True
    try:
        pids = [int(p.name) for p in proc.iterdir() if p.name.isdigit() and int(p.name) != me]
    except OSError:
        return False
    root = cfg.install_root.resolve()
    return any(_is_hub(pid, proc, root) and _started_by_ssh(pid, proc) for pid in pids)


_SHELLS = {"bash", "sh", "dash", "zsh", "ksh", "tcsh", "csh", "env"}


def _parent(pid: int, proc: Path) -> int:
    return int((proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[1])


def _started_by_ssh(pid: int, proc: Path) -> bool:
    try:
        pid = _parent(pid, proc)
        for _ in range(4):
            comm = (proc / str(pid) / "comm").read_text().strip()
            if comm.startswith("sshd"):
                return True
            if comm not in _SHELLS:
                return False
            pid = _parent(pid, proc)
    except (OSError, ValueError, IndexError):
        return False
    return False


def _is_hub(pid: int, proc: Path, install_root: Path) -> bool:
    """An MCP Hub process of this account, run from this install."""
    try:
        if (proc / str(pid)).stat().st_uid != os.getuid():
            return False
        argv = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    for a in argv[:2]:
        path = Path(a.decode(errors="replace"))
        if path.name == "codespringhub" and path.is_absolute() and path.is_relative_to(install_root):
            return True
    return False
