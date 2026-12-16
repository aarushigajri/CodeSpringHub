"""Move v1's public knowledge into v2's format (decision A4, F7). Run once per install.

    uv run python scripts/migrate_v1_knowledge.py --from <v1 install>/knowledge --to knowledge [--dry-run]

What it does:
  - writes knowledge/cores.yaml: BSR and every core facility (name, website, contacts, on_hub),
    from each v1 lab.yaml (kind: core)
  - copies each core's shared/**/*.md to <core>/shared/, adding a front matter block
    (title, source, updated, scope: public). Files starting with "_" or "." are skipped.
  - never reads or copies internal/, private/ or members/ sections, datasets or pipeline lists
  - never overwrites a page that already has front matter (re-running is safe)

v1's datasets.yaml and pipelines.yaml are not migrated: datasets are re-registered as v2 cards
(F5) and pipelines come from csp (B3).
"""

from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

import yaml

SKIP_DIRS = {"internal", "private", "members", "_suggestions", ".git"}


def first_heading(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def last_changed(path: Path) -> str:
    """Date of the page's last commit in its v1 history, else its file date."""
    try:
        cmd = ["git", "-C", str(path.parent), "log", "-1", "--format=%cs", "--", path.name]
        # git from PATH with fixed arguments
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)  # noqa: S603
        out = proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    if out:
        return out
    return dt.date.fromtimestamp(path.stat().st_mtime).isoformat()


def has_front_matter(path: Path) -> bool:
    return path.is_file() and path.read_text(encoding="utf-8").startswith("---\n")


def with_front_matter(text: str, title: str, source: str, updated: str) -> str:
    meta = yaml.safe_dump(
        {"title": title, "source": source, "updated": updated, "scope": "public"},
        sort_keys=False,
        allow_unicode=True,
    )
    return f"---\n{meta}---\n\n{text.lstrip()}"


def core_entry(core_id: str, lab: dict) -> dict:
    contacts = [
        {"name": str(c.get("name", "")), "email": str(c.get("email", ""))}
        for c in lab.get("contacts") or []
        if isinstance(c, dict)
    ]
    return {
        "id": core_id,
        "name": str(lab.get("name", core_id)),
        "kind": "bsr" if core_id == "bsr" else "core",
        "description": str(lab.get("description", "")).strip(),
        "website": str(lab.get("website", "")),
        "contacts": contacts,
        # A core is "on the Hub" once its staff group is set; until then BSR keeps a starter page.
        "on_hub": core_id == "bsr" or bool(lab.get("unix_group")),
    }


def shared_pages(shared: Path):
    for path in sorted(shared.rglob("*.md")):
        rel = path.relative_to(shared)
        if any(part in SKIP_DIRS or part.startswith((".", "_")) for part in rel.parts):
            continue
        yield path, rel


def migrate(src: Path, dst: Path, dry_run: bool) -> list[str]:
    report: list[str] = []
    cores = []
    for lab_file in sorted(src.glob("*/lab.yaml")):
        core_id = lab_file.parent.name
        lab = yaml.safe_load(lab_file.read_text(encoding="utf-8")) or {}
        if lab.get("kind") != "core":
            report.append(f"skip {core_id}: not a core facility (labs are not public knowledge)")
            continue
        cores.append(core_entry(core_id, lab))
        for path, rel in shared_pages(lab_file.parent / "shared"):
            target = dst / core_id / "shared" / rel
            if has_front_matter(target):
                report.append(f"keep {target.relative_to(dst)} (already migrated)")
                continue
            text = path.read_text(encoding="utf-8")
            if text.startswith("---\n"):
                report.append(f"keep {core_id}/{rel}: already has front matter")
                new = text
            else:
                new = with_front_matter(text, first_heading(text, rel.stem), core_id, last_changed(path))
            report.append(f"write {target.relative_to(dst)}")
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new, encoding="utf-8")

    cores.sort(key=lambda c: (c["kind"] != "bsr", c["name"].lower()))
    registry = {
        "source": "Migrated from CodeSpringHub v1 lab.yaml files; edit freely, keep the structure.",
        "cores": cores,
    }
    if (dst / "cores.yaml").exists():
        report.append("keep cores.yaml (already exists; edit it by hand)")
        return report
    report.append(f"write cores.yaml ({len(cores)} cores)")
    if not dry_run:
        dst.mkdir(parents=True, exist_ok=True)
        header = (
            "# CSHL core facilities on CodeSpringHub (kb_cores). BSR first. on_hub false = a starter page\n"
            "# BSR keeps until the core's staff take it over. Contacts are public work emails only.\n"
        )
        (dst / "cores.yaml").write_text(
            header + yaml.safe_dump(registry, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--from", dest="src", required=True, type=Path, help="v1 knowledge folder")
    parser.add_argument("--to", dest="dst", required=True, type=Path, help="v2 knowledge folder")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not args.src.is_dir():
        print(f"not a folder: {args.src}", file=sys.stderr)
        return 2
    for line in migrate(args.src, args.dst, args.dry_run):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
