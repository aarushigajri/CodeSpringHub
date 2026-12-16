"""BSR's contacts, from knowledge/support_contacts.yaml."""

from __future__ import annotations

from typing import Any

import yaml

from ..core.config import Settings


def bsr_contacts(cfg: Settings) -> dict[str, Any]:
    path = cfg.knowledge_dir / "support_contacts.yaml"
    if not path.is_file():
        return {"team": "Bioinformatics Shared Resource (BSR)", "contacts": []}
    data = yaml.safe_load(path.read_text()) or {}
    contacts = [
        {"name": str(c.get("name", "")), "email": str(c.get("email", ""))}
        for c in data.get("contacts", [])
        if isinstance(c, dict)
    ]
    return {"team": str(data.get("team", "BSR")), "contacts": contacts}
