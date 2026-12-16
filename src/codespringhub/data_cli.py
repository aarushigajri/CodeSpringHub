"""codespringhub-data: register a data folder from the shell, until the portal's folder picker exists.

Run it as yourself on the cluster; it writes the same card the portal will:

    codespringhub-data register /grid/.../my-run --assay "bulk RNA-seq" --organism mouse --samples 12
    codespringhub-data list
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core import user_space
from .core.config import ConfigError, settings
from .core.errors import HubError
from .core.identity import current_user
from .services import data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="codespringhub-data", description="Register data folders with CodeSpringHub."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="register a folder you can read")
    reg.add_argument("folder", type=Path)
    reg.add_argument("--name")
    reg.add_argument("--assay")
    reg.add_argument("--organism")
    reg.add_argument("--samples", type=int, dest="sample_count")
    reg.add_argument("--description")
    reg.add_argument(
        "--sensitive", action="store_true", help="Claude sees summaries only, never file contents"
    )
    sub.add_parser("list", help="your registered datasets")
    args = parser.parse_args(argv)

    try:
        cfg = settings()
        user = current_user()
        user_space.ensure(cfg, user)
        if args.command == "list":
            for c in data.cards(cfg, user):
                print(f"{c.id}\t{c.assay or '-'}\t{c.organism or '-'}\t{c.location}")
            return 0
        fields = {
            k: v
            for k, v in {
                "name": args.name,
                "assay": args.assay,
                "organism": args.organism,
                "sample_count": args.sample_count,
                "description": args.description,
                "sensitivity": "sensitive" if args.sensitive else None,
            }.items()
            if v is not None
        }
        card = data.register(cfg, user, args.folder, fields)
    except (HubError, ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"Registered {card.id}")
    if card.missing():
        print(f"Card still missing: {', '.join(card.missing())} (Claude can fill these in with you).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
