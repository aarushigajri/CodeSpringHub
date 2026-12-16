"""Account tools (spec card E1): hub_help and hub_open."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from ..core import user_space
from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.errors import InvalidInput
from ..core.identity import current_user
from ..services import codespringapp, connect, portal, runs
from ..services.knowledge import bsr_contacts
from ..services.personal import context_is_empty
from .registry import FIRST_USE_CREATED, REGISTRY, enabled_tools, hub_tool

Topic = Literal["overview", "knowledge", "data", "runs", "inference", "account"]

TOPIC_CATEGORIES: dict[str, tuple[str, ...]] = {
    "overview": ("account", "kb", "my", "data", "run", "infer"),
    "knowledge": ("kb", "my"),
    "data": ("data",),
    "runs": ("run",),
    "inference": ("infer",),
    "account": ("account",),
}

CLUSTER_WARNING = {
    "not_set_up": "Claude on the cluster (Code sessions over SSH, Claude Code on a login node) isn't set up to use BSR Agent yet.",
    "update": "Claude on the cluster has an out-of-date BSR Agent setup.",
    "unreadable": "Your Claude settings on the cluster (~/.claude.json) can't be read, so the Hub left them alone.",
}

TOPIC_SUMMARY: dict[str, str] = {
    "overview": "Ask about CSHL guidance and core facilities, your own notes, your data, and BSR's pipelines.",
    "knowledge": "Search BSR's guidance and core facility pages, and your own context page and documents.",
    "data": "List, describe and preview the datasets you registered; register new ones in the portal.",
    "runs": "Plan and run BSR's pipelines on your data under your own Slurm account, and follow them.",
    "inference": "Run BSR-approved models; every result is labelled as a prediction.",
    "account": "Who you are on the Hub, your setup, and links to the portal and CodeSpringApp.",
}


@hub_tool(
    category="account",
    purpose="Say who the person is on the Hub, check their setup (quietly repairing missing folders), "
    "and suggest their next useful step.",
    use_when="the first Hub call in a chat, 'what can you do?', 'who am I?', or something seems broken.",
    not_for="knowledge, data or run questions (use the kb_, my_, data_ and run_ tools).",
    example='hub_help(topic="runs")',
    log_args=("topic",),
)
def hub_help(topic: Topic = "overview") -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    space = user_space.ensure(cfg, user)
    repaired = FIRST_USE_CREATED.pop(user, []) + space.created

    cats = TOPIC_CATEGORIES[topic]
    tools = [
        {"name": t.name, "what": t.description.split("\n", 1)[0]}
        for t in enabled_tools()
        if t.category in cats
    ]

    next_steps: list[NextStep] = []
    context_empty = context_is_empty(space.context_page.read_text(encoding="utf-8"))
    if context_empty:
        next_step = "Fill in your context page so answers fit your work."
        if "hub_open" in REGISTRY:
            next_steps.append({"tool": "hub_open", "why": "open the portal to fill in your context page"})
    else:
        next_step = "Ask a question, or tell me about the data you want to analyse."

    # Claude on the cluster reads the cluster's own settings. Only reported: the Hub changes them
    # when the person asks (`codespring claude` or the Connect page's Set up button).
    warnings: list[str] = []
    cluster = connect.cluster_status(cfg, user)["state"]
    if cluster != "set_up":
        warnings.append(
            CLUSTER_WARNING.get(cluster, CLUSTER_WARNING["not_set_up"])
            + " Press Set up under Claude on the cluster on the portal's Connect page."
        )
        if "hub_open" in REGISTRY:
            next_steps.append(
                {
                    "tool": "hub_open",
                    "why": "open the Connect page (page=connect) to set up Claude on the cluster",
                }
            )

    data = {
        "user": user,
        "setup": {
            "ok": True,
            "repaired": repaired,
            "context_page_empty": context_empty,
            "cluster_claude": cluster,
        },
        "topic": topic,
        "summary": TOPIC_SUMMARY[topic],
        "tools": tools,
        "next_step": next_step,
        "contacts": bsr_contacts(cfg),
    }
    return ok(data, say=next_step, next=next_steps, warnings=warnings)


Target = Literal["hub", "app", "run"]
Page = Literal["home", "knowledge", "data", "activity", "connect", "settings", "about"]
View = Literal["results", "progress", "logs"]

# Portal pages (the front end's routes). A run's progress and logs open /runs/<id>.
PAGES = {
    "home": "/",
    "knowledge": "/knowledge",
    "data": "/data",
    "activity": "/activity",
    "connect": "/connect",
    "settings": "/settings",
    "about": "/about",
}


@hub_tool(
    category="account",
    purpose="Give the person a one-click link to their CodeSpringHub portal or a run's progress or logs "
    "or to CodeSpringApp or a run's results in it (one-time, 15 minutes; starts the portal or the App "
    "if needed).",
    use_when="the person wants to fill in their context page, register data, upload documents, see "
    "their activity, open CodeSpringApp, or look at a run's results, progress or logs.",
    not_for="answering questions (use the other tools); never write portal links, launcher or ssh commands yourself.",
    example='hub_open(target="run", run_id="01JF3K-ppard_cd8", view="results")',
    log_args=("target", "page", "view", "run_id"),
)
def hub_open(
    target: Target = "hub",
    page: Page = "home",
    run_id: str | None = None,
    view: View = "results",
) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    if target not in ("hub", "app", "run"):
        raise InvalidInput("target must be hub, app or run.")
    if page not in PAGES:
        raise InvalidInput(f"page must be one of {', '.join(PAGES)}.")
    if view not in ("results", "progress", "logs"):
        raise InvalidInput("view must be results, progress or logs.")
    if target == "run":
        if not run_id:
            raise InvalidInput("run_id is required to open a run.", "List runs with run_status.")
        runs.status(cfg, run_id)  # NOT_FOUND unless it is one of the person's own runs
    elif run_id:
        raise InvalidInput("run_id goes with target=run only.")

    # CodeSpringApp: started if needed, opened with a one-time link (as in v1).
    if target == "app" or (target == "run" and view == "results"):
        return _open_app(run_id)

    path = PAGES[page] if target == "hub" else f"/runs/{quote(str(run_id), safe='')}?view={view}"
    what = "your CodeSpringHub portal" if target == "hub" else f"the {view} of {run_id}"

    if cfg.host_mode == "vm":
        link = (cfg.portal_public_url or "").rstrip("/") + path
        data = {
            "link": link,
            "one_time": False,
            "expires_in_minutes": None,
            "started_now": False,
            "needs_tunnel": False,
            "tunnel_command": None,
        }
        return ok(data, say=f"Open {what}: {link}", refs=[run_id] if run_id else [])

    found, started = portal.ensure(cfg, user)
    ticket = portal.issue_ticket(cfg, user)
    link = f"http://localhost:{found.port}{path}#ticket={ticket}"
    forwarded = portal.ports_forwarded(cfg, user, found.port)
    tunnel = (
        None if forwarded else f"ssh -N -L {found.port}:localhost:{found.port} {user}@{portal.ssh_host(cfg)}"
    )
    minutes = cfg.link_ttl_seconds // 60
    say = f"Open {what}: {link}\n(The link works once and expires in {minutes} minutes.)"
    if tunnel:
        say += (
            f"\nIf the page doesn't load, run `{codespringapp.LAUNCH_HUB}` on your laptop instead: it opens "
            f"the connection and a fresh link. Without the launcher, run this first and leave it open:\n{tunnel}"
        )
    data = {
        "link": link,
        "one_time": True,
        "expires_in_minutes": minutes,
        "started_now": started,
        "needs_tunnel": tunnel is not None,
        "tunnel_command": tunnel,
        "launcher_command": codespringapp.LAUNCH_HUB,
    }
    return ok(data, say=say, refs=[run_id] if run_id else [])


def _open_app(run_id: str | None) -> dict[str, Any]:
    cfg = settings()
    project = codespringapp.project_for_run(run_id) if run_id else None
    warnings: list[str] = []
    if run_id and project is None:
        warnings.append("CodeSpringApp has no page for this run yet, so it opens at its start page.")
    opened = codespringapp.open_link(cfg, project)
    link = str(opened["link"])
    what = f"{run_id}'s results in CodeSpringApp" if run_id and project else "CodeSpringApp"
    minutes = opened["expires_in_minutes"]
    say = f"Open {what}: {link}\n(The link works once and expires in {minutes} minutes.)"
    port = int(str(opened["port"]))
    user = current_user()
    tunnel = None
    if not portal.ports_forwarded(cfg, user, portal.own_port(cfg, user)) or port != connect.app_port(user):
        tunnel = f"ssh -N -L {port}:localhost:{port} {user}@{portal.ssh_host(cfg)}"
        say += (
            f"\nIf the page doesn't load, run `{codespringapp.LAUNCH_APP}` on your laptop instead. Without the "
            f"launcher, run this first and leave it open:\n{tunnel}"
        )
    data = {
        "link": link,
        "one_time": True,
        "expires_in_minutes": minutes,
        "started_now": opened["started_now"],
        "needs_tunnel": tunnel is not None,
        "tunnel_command": tunnel,
        "project_found": project is not None if run_id else None,
    }
    return ok(data, say=say, refs=[run_id] if run_id else [], warnings=warnings)
