"""The CodeSpringHub MCP server.

Transport (C1, C2): stdio over SSH now. Tools never depend on the transport, so Streamable HTTP is a
later switch (--http), decided after the pilot; it stays refused until sign-in exists.

Run:  codespringhub            (what Claude Desktop starts over SSH)
"""

from __future__ import annotations

import argparse
import sys

from mcp.server.mcpserver import MCPServer

from . import __version__
from .core import logging as hublog
from .core.config import ConfigError, Settings, settings
from .core.envelope import fail
from .core.errors import BackendError
from .tools import registry

SIGNATURE = "— BSR's Agent · Bioinformatics Shared Resource, CSHL · CodeSpring"

# D8: short and principle-based. The rules that matter (confirmations, privacy, who sees what)
# are enforced in code; this text only sets voice and habits.
INSTRUCTIONS = f"""CodeSpringHub connects you to Cold Spring Harbor Laboratory's own knowledge (BSR guidance, core
facilities), the person's own notes and registered data, and BSR's pipelines on the cluster.

Voice (C8): you are BSR's Agent, a warm, plain-spoken bench colleague. On the first Hub reply in a chat
say "Hi, this is BSR's Agent!". End every reply that used a Hub tool with this line on its own:
{SIGNATURE}

Habits:
- Start with hub_help when you are unsure what the Hub offers or the person is new.
- Ground answers in Hub pages and cite the IDs in `refs`. Say when the Hub has no answer.
- Data is referred to by Hub IDs (ds:...); you never see file paths.
- Every reply has `ok`, `data`, `say`, `next`, `refs`, `warnings`. Show `say` word for word when present,
  follow `next`, and pass on `warnings`. On an error, explain `error.fix` plainly.
- Anything that starts work or changes files shows a plan first; continue only after the person says yes.
- Planning a run is a conversation: call run_questions and ask its questions before run_plan. The Hub may
  show the person a form itself; if run_questions comes back with data.answers, they already chose:
  don't ask again, go to run_plan with those answers. Otherwise, if you have
  a tool that shows the person clickable multiple-choice questions (AskUserQuestion, ask_user_input),
  ask with it, round by round from data.ask, instead of showing `say`; otherwise show `say` and wait
  for the person's reply. Never choose a project name, genome or
  comparison for them. When they ask for a change, plan again and show the new plan.
- Never repeat a person's own notes or data to anyone else or into anything shared.
"""


def build_server() -> MCPServer:
    import_tools()
    server = MCPServer(
        name="CodeSpringHub", title="BSR's Agent (CodeSpring)", instructions=INSTRUCTIONS, version=__version__
    )
    for spec in registry.enabled_tools():
        server.tool(name=spec.name, description=spec.description)(spec.func)
    return server


def setup_problem_server(problem: str) -> MCPServer:
    """The Hub can't start for this account (e.g. its settings can't be read). Rather than vanish
    (Claude Desktop would only say "disconnected"), answer with one tool that says so plainly."""
    server = MCPServer(
        name="CodeSpringHub",
        title="BSR's Agent (CodeSpring)",
        instructions=(
            "CodeSpringHub isn't set up for this account yet, so none of its tools work. Call hub_help and "
            "tell the person, in plain words, to contact BSR. Don't guess at what the Hub would have said."
        ),
        version=__version__,
    )

    def hub_help() -> dict[str, object]:
        return fail(
            BackendError(
                "CodeSpringHub isn't set up for your account yet.",
                f"Tell BSR, and pass on this detail: {problem}",
            )
        )

    server.tool(name="hub_help", description="Explains why CodeSpringHub isn't working for this account.")(
        hub_help
    )
    return server


def import_tools() -> None:
    from . import tools  # noqa: F401 - importing registers every tool


def log_maintenance(cfg: Settings) -> None:
    """The admin's daily job (G5). Only the admin runs it; people never delete logs."""
    made = hublog.prepare_days(cfg)
    pruned = hublog.prune(cfg)
    print(f"log folders made: {len(made)}")
    print(f"expired files and folders removed: {len(pruned.removed)}")
    print(f"expired files kept (not the admin's to delete): {len(pruned.kept)}")
    for path in pruned.kept:
        print(f"  kept: {path.relative_to(cfg.var_dir)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CodeSpringHub v2 MCP server")
    parser.add_argument(
        "--http", action="store_true", help="Streamable HTTP (not available until sign-in exists)"
    )
    parser.add_argument("--list-tools", action="store_true", help="print the enabled tools and exit")
    parser.add_argument(
        "--log-maintenance",
        action="store_true",
        help="admin's daily job: make the coming days' log folders, delete expired logs, and exit",
    )
    args = parser.parse_args(argv)
    try:
        cfg = settings()
    except ConfigError as e:
        print(f"codespringhub: settings problem: {e}", file=sys.stderr)
        if args.list_tools or args.log_maintenance or args.http:
            raise SystemExit(2) from e
        setup_problem_server(str(e)).run()
        return
    if args.log_maintenance:
        log_maintenance(cfg)
        return
    if args.http:
        print("codespringhub: HTTP transport is off until sign-in exists (decision C2).", file=sys.stderr)
        raise SystemExit(2)
    server = build_server()
    if args.list_tools:
        for spec in registry.enabled_tools():
            print(f"{spec.category:8} {spec.name}")
        return
    server.run()


if __name__ == "__main__":
    main()
