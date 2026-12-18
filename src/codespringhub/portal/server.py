"""The portal's web server: sign-in, the JSON API the pages use, and the built pages.

CodeSpringApp is not served here: James's launcher opens it in its own tab (`codespring app`); the
portal only links to it (decided 2026-12-16).

Security, in order of what a request meets:
    Host check       only localhost / 127.0.0.1 / [::1] (stops DNS-rebinding pages reaching the port)
    session cookie   HttpOnly, SameSite=Strict, given only for a one-time ticket from hub_open
    X-CSH header     required on every changing request (a cross-site form can't send it)

Reading goes through the same tools Claude uses (same answers, same masking, same logs, marked
channel "portal"). Changes the person makes on a page are their own yes, so they are saved straight
away, with the earlier version kept, and logged as portal actions with allowlisted fields only.
Never logged: page text, document text, search words, file or folder names.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from .. import __version__
from ..core import logging as hublog
from ..core import user_space
from ..core.config import Settings
from ..core.errors import Forbidden, HubError, InvalidInput, NotFound
from ..services import codespringapp, connect, data, personal, runs
from ..services import portal as svc
from ..tools import registry

API_HEADER = "x-csh"
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
FOLDER_LIMIT = 500
ACTIVITY_LIMIT = 200
SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "frame-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>CodeSpringHub</title>
<body style="font-family:sans-serif;background:#0B1222;color:#E8EDF7;padding:3rem">
<h1>CodeSpringHub</h1><p>The portal's pages aren't built on this install yet. Tell BSR.</p></body>"""


def _host_ok(host: str | None) -> bool:
    if not host:
        return False
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    return name.lower() in ALLOWED_HOSTS


class _Guard(BaseHTTPMiddleware):
    """Host check and security headers on everything."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not _host_ok(request.headers.get("host")):
            return Response("Wrong host.", status_code=421)
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response


def _envelope(reply: dict[str, Any]) -> JSONResponse:
    status = 200
    if not reply.get("ok"):
        status = {
            "NOT_FOUND": 404,
            "FORBIDDEN": 403,
            "INVALID_INPUT": 400,
            "QUOTA": 507,
            "TIMEOUT": 504,
        }.get(reply.get("error", {}).get("code", ""), 502)
    return JSONResponse(reply, status_code=status)


def _hub_error(e: HubError) -> JSONResponse:
    return _envelope({"ok": False, "error": e.as_dict()})


def create_app(cfg: Settings, user: str, *, dist: Path | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(_Guard)
    sessions = svc.Sessions()
    cookie = svc.cookie_name(user)
    dist = dist or cfg.install_root / "portal" / "dist"
    space = user_space.ensure(cfg, user)

    # ---- helpers -------------------------------------------------------------------------------

    def signed_in(request: Request) -> bool:
        return sessions.valid(request.cookies.get(cookie))

    def need_session(request: Request) -> None:
        if not signed_in(request):
            raise HTTPException(401, "Open the portal again from Claude (hub_open); links work once.")
        if request.method not in ("GET", "HEAD") and request.headers.get(API_HEADER) != "1":
            raise HTTPException(403, "Missing portal header.")

    def tool(name: str, **kwargs: Any) -> JSONResponse:
        spec = registry.REGISTRY.get(name)
        if spec is None or not cfg.tool_enabled(name):
            raise HTTPException(404, "That part of the Hub is switched off.")
        token = registry.CHANNEL.set("portal")
        try:
            return _envelope(spec.func(**{k: v for k, v in kwargs.items() if v is not None}))
        finally:
            registry.CHANNEL.reset(token)

    def action(name: str, fields: dict[str, Any], outcome: str = "ok") -> None:
        rec = hublog.record(
            cfg,
            "portal action",
            {
                "event.name": "portal.action",
                "enduser.id": user,
                "hub.channel": "portal",
                "portal.action": name,
                "portal.fields": fields,
                "outcome": outcome,
            },
            "INFO",
        )
        hublog.write(cfg, "audit", user, rec)
        hublog.write(cfg, "activity", user, rec)

    def roots() -> list[Path]:
        out = [Path(user_space.home_dir()).resolve()]
        for r in cfg.data_roots:
            try:
                out.append(r.resolve())
            except OSError:
                continue
        return out

    def inside_roots(path: Path) -> bool:
        return any(path == r or path.is_relative_to(r) for r in roots())

    async def body(request: Request) -> dict[str, Any]:
        try:
            out = await request.json()
        except ValueError:
            raise HTTPException(400, "Expected JSON.") from None
        if not isinstance(out, dict):
            raise HTTPException(400, "Expected a JSON object.")
        return out

    def ok(data_: Any, say: str | None = None) -> JSONResponse:
        return JSONResponse({"ok": True, "data": data_, "say": say})

    # ---- sign-in -------------------------------------------------------------------------------

    @app.post("/api/session")
    async def session(request: Request) -> Response:
        payload = await body(request)
        if request.headers.get(API_HEADER) != "1":
            raise HTTPException(403, "Missing portal header.")
        if not svc.redeem_ticket(cfg, user, str(payload.get("ticket", ""))):
            if signed_in(request):  # a reload of the same link while already signed in
                return ok({"signed_in": True})
            action("sign_in", {}, "error")
            raise HTTPException(401, "This link has been used or has expired. Ask Claude for a new one.")
        response = ok({"signed_in": True})
        response.set_cookie(
            cookie,
            sessions.new(),
            max_age=sessions.max_age,
            httponly=True,
            samesite="strict",
            path="/",
        )
        action("sign_in", {})
        return response

    @app.get("/api/session")
    def session_state(request: Request) -> JSONResponse:
        return ok({"signed_in": signed_in(request)})

    # ---- me and overview -----------------------------------------------------------------------

    @app.get("/api/me")
    def me(request: Request) -> JSONResponse:
        need_session(request)
        docs = personal.list_docs(space)
        context_empty = personal.context_is_empty(space.context_page.read_text(encoding="utf-8"))
        cards = [c for c in data.cards(cfg, user) if not c.shared]  # the person's own; BSR's are extra
        return ok(
            {
                "user": user,
                "version": __version__,
                "host_mode": cfg.host_mode,
                "environment": cfg.environment,
                "counts": {
                    "datasets": len(cards),
                    "datasets_incomplete": sum(1 for c in cards if c.missing()),
                    "documents": max(0, len(docs) - 1),
                    "runs": len(runs.records(cfg, user)),
                },
                "context_empty": context_empty,
                "claude": connect.status(cfg, user)["state"],
                "tools": [t.name for t in registry.enabled_tools(cfg)],
            }
        )

    # ---- context page and documents ------------------------------------------------------------

    def context_version(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    @app.get("/api/context")
    def context_get(request: Request) -> JSONResponse:
        need_session(request)
        text = space.context_page.read_text(encoding="utf-8")
        return ok({"text": text, "version": context_version(text)})

    @app.put("/api/context")
    async def context_put(request: Request) -> JSONResponse:
        need_session(request)
        payload = await body(request)
        text = payload.get("text")
        if not isinstance(text, str):
            raise HTTPException(400, "text is required.")
        if len(text) > personal.MAX_SAVE_CHARS:
            return _hub_error(InvalidInput(f"The page is over {personal.MAX_SAVE_CHARS:,} characters."))
        current = space.context_page.read_text(encoding="utf-8")
        if payload.get("version") != context_version(current):
            action("context_save", {}, "conflict")
            return JSONResponse(
                {
                    "ok": False,
                    "error": {
                        "code": "CONFLICT",
                        "message": "Your context page changed since you opened it (maybe Claude saved to it).",
                        "fix": "Reload to see the new version, then make your change again.",
                    },
                },
                status_code=409,
            )
        saved = personal.apply(
            space, {"action": "edit_context", "text": text if text.endswith("\n") else text + "\n"}
        )
        action("context_save", {})
        new = space.context_page.read_text(encoding="utf-8")
        return ok(
            {"version": context_version(new), "kept": saved["version"]}, "Saved. The earlier version is kept."
        )

    @app.get("/api/docs")
    def docs_list(request: Request) -> JSONResponse:
        need_session(request)
        rows = [
            {"id": d.id, "name": d.path.name, "type": d.type, "size": d.size, "updated": d.updated}
            for d in personal.list_docs(space)
            if d.id != personal.CONTEXT_ID
        ]
        return ok({"documents": rows, "total": len(rows), "types": sorted(personal.TYPES)})

    @app.get("/api/docs/read")
    def docs_read(request: Request, id: str, section: str | None = None, offset: int = 0) -> JSONResponse:
        need_session(request)
        return tool("my_read", id=id, section=section, offset=offset)

    @app.get("/api/docs/search")
    def docs_search(request: Request, q: str) -> JSONResponse:
        need_session(request)
        return tool("my_search", query=q)

    @app.put("/api/docs/upload")
    async def docs_upload(request: Request, name: str) -> JSONResponse:
        need_session(request)
        clean = SAFE_NAME.sub("_", Path(name).name).strip(" .")
        suffix = Path(clean).suffix.lower()
        if not clean or suffix not in personal.TYPES:
            return _hub_error(InvalidInput("Upload Markdown, text, PDF or Word (.docx) files."))
        raw = await request.body()
        if len(raw) > personal.MAX_FILE_BYTES:
            return _hub_error(InvalidInput(f"Files can be up to {personal.MAX_FILE_BYTES // 2**20} MB."))
        if not raw:
            return _hub_error(InvalidInput("The file is empty."))
        space.docs_dir.mkdir(parents=True, exist_ok=True)
        stem, n = Path(clean).stem, 2
        target = space.docs_dir / clean
        while target.exists():
            target = space.docs_dir / f"{stem}-{n}{suffix}"
            n += 1
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        action("doc_upload", {"type": personal.TYPES[suffix], "bytes": len(raw)})
        doc_id = personal.DOC_PREFIX + target.relative_to(space.docs_dir).as_posix()
        return ok({"id": doc_id, "name": target.name}, f"Added {target.name}. Claude can read it now.")

    # ---- knowledge -----------------------------------------------------------------------------

    @app.get("/api/knowledge/search")
    def kb_search(request: Request, q: str, source: str = "all", core: str | None = None) -> JSONResponse:
        need_session(request)
        return tool("kb_search", query=q, source=source, core=core)

    @app.get("/api/knowledge/read")
    def kb_read(request: Request, id: str, section: str | None = None, offset: int = 0) -> JSONResponse:
        need_session(request)
        return tool("kb_read", id=id, section=section, offset=offset)

    @app.get("/api/knowledge/cores")
    def kb_cores(request: Request, core: str | None = None) -> JSONResponse:
        need_session(request)
        return tool("kb_cores", core=core)

    # ---- data ----------------------------------------------------------------------------------

    @app.get("/api/datasets")
    def datasets(request: Request) -> JSONResponse:
        need_session(request)
        return tool("data_list", limit=200)

    @app.get("/api/dataset")
    def dataset(request: Request, id: str) -> JSONResponse:
        need_session(request)
        return tool("data_describe", id=id)

    @app.get("/api/dataset/preview")
    def dataset_preview(
        request: Request, id: str, what: str = "files", file: str | None = None, rows: int = 10
    ) -> JSONResponse:
        need_session(request)
        return tool("data_preview", id=id, what=what, file=file, rows=rows)

    @app.patch("/api/dataset")
    async def dataset_patch(request: Request) -> JSONResponse:
        need_session(request)
        payload = await body(request)
        fields = payload.get("fields")
        if not isinstance(fields, dict) or not fields:
            return _hub_error(InvalidInput("fields is required."))
        try:
            card = data.get(cfg, user, str(payload.get("id", "")))
            if payload.get("version") and payload["version"] != data.fingerprint(card):
                raise InvalidInput(
                    "The card changed since you opened it.", "Reload, then make your change again."
                )
            clean = data.check_fields(cfg, fields)
            card = data.update(card, clean)
        except HubError as e:
            action(
                "dataset_update",
                {"fields": sorted(k for k in fields if re.fullmatch(r"[a-z_]{1,30}", k))},
                e.code,
            )
            return _hub_error(e)
        action("dataset_update", {"fields": sorted(clean)})
        return ok(
            {"card": card.public(), "missing": card.missing(), "version": data.fingerprint(card)}, "Saved."
        )

    @app.post("/api/datasets")
    async def dataset_register(request: Request) -> JSONResponse:
        need_session(request)
        payload = await body(request)
        fields = payload.get("fields") or {}
        if not isinstance(fields, dict):
            return _hub_error(InvalidInput("fields must be an object."))
        try:
            folder = Path(str(payload.get("folder", ""))).resolve()
            if not inside_roots(folder):
                raise Forbidden("Pick a folder under your home or the data areas listed in the picker.")
            card = data.register(cfg, user, folder, fields)
        except HubError as e:
            action("dataset_register", {}, e.code)
            return _hub_error(e)
        action("dataset_register", {"fields": sorted(k for k in fields if re.fullmatch(r"[a-z_]{1,30}", k))})
        return ok({"card": card.public(), "missing": card.missing()}, f"Registered {card.id}.")

    @app.get("/api/folders")
    def folders(request: Request, path: str | None = None) -> JSONResponse:
        """The folder picker: folder names only, readable ones, hidden ones skipped."""
        need_session(request)
        if not path:
            return ok(
                {"path": None, "parent": None, "folders": [{"name": str(r), "path": str(r)} for r in roots()]}
            )
        where = Path(path).resolve()
        if not inside_roots(where):
            return _hub_error(Forbidden("That folder isn't in the picker's areas."))
        if not where.is_dir() or not os.access(where, os.R_OK | os.X_OK):
            return _hub_error(NotFound("That folder isn't there or you can't read it."))
        found: list[dict[str, str]] = []
        more = False
        try:
            with os.scandir(where) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    try:
                        if not entry.is_dir() or not os.access(entry.path, os.R_OK | os.X_OK):
                            continue
                    except OSError:
                        continue
                    if len(found) >= FOLDER_LIMIT:
                        more = True
                        break
                    found.append({"name": entry.name, "path": str(where / entry.name)})
        except OSError:
            return _hub_error(NotFound("That folder can't be listed."))
        found.sort(key=lambda f: f["name"].lower())
        parent = str(where.parent) if where not in roots() and inside_roots(where.parent) else None
        registered = {str(c.location): c.id for c in data.cards(cfg, user)}
        return ok(
            {
                "path": str(where),
                "parent": parent,
                "folders": found,
                "more": more,
                "registered_as": registered.get(str(where)),
            }
        )

    # ---- runs, pipelines, models ---------------------------------------------------------------

    @app.get("/api/runs")
    def runs_list(request: Request) -> JSONResponse:
        need_session(request)
        return tool("run_status")

    @app.get("/api/run")
    def run(request: Request, id: str) -> JSONResponse:
        need_session(request)
        return tool("run_status", run_id=id)

    @app.get("/api/run/logs")
    def run_logs(
        request: Request, id: str, step: str | None = None, sample: str | None = None, lines: int = 60
    ) -> JSONResponse:
        need_session(request)
        return tool("run_logs", run_id=id, step=step, sample=sample, lines=lines)

    @app.get("/api/run/outputs")
    def run_outputs(request: Request, id: str, output: str | None = None, rows: int = 10) -> JSONResponse:
        need_session(request)
        return tool("run_outputs", run_id=id, output=output, rows=rows)

    @app.get("/api/pipelines")
    def pipelines(request: Request, id: str | None = None) -> JSONResponse:
        need_session(request)
        return tool("run_catalog", id=id)

    @app.get("/api/models")
    def models(request: Request, id: str | None = None) -> JSONResponse:
        need_session(request)
        return tool("infer_models", id=id)

    # ---- activity and connection ---------------------------------------------------------------

    @app.get("/api/activity")
    def activity(request: Request, limit: int = 50) -> JSONResponse:
        need_session(request)
        limit = max(1, min(ACTIVITY_LIMIT, limit))
        path = hublog.stream_path(cfg, "activity", user, hublog.utc_now())
        rows: list[dict[str, Any]] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError:
            lines = []
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            a = rec.get("attributes", {})
            rows.append(
                {
                    "time": rec.get("timestamp"),
                    "what": a.get("gen_ai.tool.name") or a.get("portal.action"),
                    "channel": a.get("hub.channel", "claude"),
                    "outcome": a.get("outcome"),
                    "error": a.get("error.type"),
                    "args": a.get("tool.args") or a.get("portal.fields") or {},
                }
            )
        return ok({"events": rows})

    @app.get("/api/connection")
    def connection(request: Request) -> JSONResponse:
        need_session(request)
        checks: list[dict[str, Any]] = [{"name": "Cluster account", "ok": True, "detail": user}]
        claude = connect.status(cfg, user)
        last = claude["last_used"]
        checks.append(
            {
                "name": "Claude",
                "ok": claude["state"] == "connected",
                "detail": {
                    "connected": f"last used {_ago(last)}" if last else "connected",
                    "waiting": "set up on your laptop; restart Claude Desktop and ask it something",
                    "not_set_up": f"not connected yet; run `{connect.LAUNCH_CLAUDE}` on your laptop",
                }[claude["state"]],
            }
        )
        cluster = connect.cluster_status(cfg, user)
        cluster["last_used_ago"] = _ago(cluster["last_used"]) if cluster["last_used"] else None
        checks.append(
            {
                "name": "Claude on the cluster",
                "ok": cluster["state"] == "set_up",
                "detail": {
                    "set_up": "set up for Code sessions on the cluster",
                    "update": "out of date; press Set up on the Connect page",
                    "not_set_up": "not set up; press Set up on the Connect page",
                    "unreadable": "your ~/.claude.json can't be read; tell BSR",
                }[cluster["state"]],
            }
        )
        try:
            free = runs.free_bytes(Path(user_space.home_dir()))
            checks.append({"name": "Home folder", "ok": True, "detail": f"{data.human(free)} free"})
        except OSError:
            checks.append({"name": "Home folder", "ok": False, "detail": "couldn't check free space"})
        checks.append(
            {
                "name": "Pipelines (csp)",
                "ok": cfg.csp_bin.exists(),
                "detail": "ready" if cfg.csp_bin.exists() else "not found; tell BSR",
            }
        )
        found = codespringapp.running()
        checks.append(
            {
                "name": "CodeSpringApp",
                "ok": True,
                "detail": f"running on port {found.port}" if found else "starts when you open it",
            }
        )
        claude["last_used_ago"] = _ago(last) if last else None
        claude["set_up_ago"] = _ago(claude["set_up"]) if claude["set_up"] else None
        return ok(
            {
                "checks": checks,
                "claude": {**claude, **connect.manual(cfg, user)},
                "cluster": cluster,
                "checked": hublog.iso(hublog.utc_now()),
            }
        )

    @app.post("/api/connection/cluster")
    def connection_cluster(request: Request) -> JSONResponse:
        """The Connect page's Set up button: connect Claude on the cluster to the Hub."""
        need_session(request)
        try:
            done = connect.setup_cluster(cfg, user)
        except HubError as e:
            action("claude_cluster_setup", {}, e.code)
            return _hub_error(e)
        action("claude_cluster_setup", {"changed": done["changed"], "removed": len(done["removed"])})
        return ok({**done, "status": connect.cluster_status(cfg, user)})

    # ---- CodeSpringApp (started if needed, opened with a one-time link) --------------------

    @app.get("/api/app")
    def app_open(request: Request, run_id: str | None = None) -> JSONResponse:
        """A one-click link into the person's App (at a run's results when given), starting it if
        needed. The portal never serves or passes through the App: the browser opens it directly."""
        need_session(request)
        project = None
        warnings: list[str] = []
        try:
            if run_id:
                runs.check_run_id(run_id)
                runs.status(cfg, run_id)  # NOT_FOUND unless it is the person's own run
                project = codespringapp.project_for_run(run_id)
                if project is None:
                    warnings.append(
                        "CodeSpringApp has no page for this run, so the link opens the App's start page."
                    )
            opened = codespringapp.open_link(cfg, project)
        except HubError as e:
            return _hub_error(e)
        if opened["port"] != connect.app_port(user):
            warnings.append(
                f"CodeSpringApp is on port {opened['port']}, not your usual one, so it may not load. "
                f"If not, run `{codespringapp.LAUNCH_APP}` on your laptop."
            )
        return JSONResponse(
            {
                "ok": True,
                "data": {
                    "link": opened["link"],
                    "started_now": opened["started_now"],
                    "command": codespringapp.LAUNCH_APP,
                    "launcher": codespringapp.LAUNCHER_URL,
                },
                "warnings": warnings,
            }
        )

    # ---- the pages -----------------------------------------------------------------------------

    @app.get("/api/{rest:path}")
    def api_missing(rest: str) -> Response:
        raise HTTPException(404, "No such API.")

    @app.api_route("/{rest:path}", methods=["GET", "HEAD"])
    def page(rest: str) -> Response:
        """Built files from portal/dist; every other path is a page of the single-page app."""
        if rest and dist.is_dir():
            candidate = (dist / rest).resolve()
            if candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                cache = "public, max-age=31536000, immutable" if rest.startswith("assets/") else "no-store"
                return FileResponse(candidate, headers={"Cache-Control": cache})
        index = dist / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-store"})
        return HTMLResponse(NOT_BUILT)

    return app


def _ago(ts: str, now: float | None = None) -> str:
    try:
        when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return ts
    s = max(0, int((time.time() if now is None else now) - when))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            n = s // size
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "just now"


def main(argv: list[str] | None = None, run: Callable[..., None] | None = None) -> int:
    """codespringhub-portal: run the person's portal on this login node (started by hub_open)."""
    import uvicorn

    from ..core.config import settings
    from ..core.identity import current_user

    cfg = settings()
    if cfg.host_mode != "cluster":
        print("codespringhub-portal runs per person on the cluster; host_mode is", cfg.host_mode)
        return 2
    user = current_user()
    port = svc.pick_port(cfg, user)
    svc.write_state(cfg, user, port)
    try:
        (run or uvicorn.run)(
            create_app(cfg, user),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,  # URLs carry search words and ids; the Hub's own logs are allowlisted
            proxy_headers=False,
            server_header=False,
        )
    finally:
        svc.state_file(cfg, user).unlink(missing_ok=True)
    return 0
