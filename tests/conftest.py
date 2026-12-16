"""Every test runs against a throwaway install folder and a throwaway home folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from codespringhub.core import config, user_space
from codespringhub.tools import registry

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    install = tmp_path / "install"
    home = tmp_path / "home"
    install.mkdir()
    home.mkdir()
    for name in list(__import__("os").environ):
        if name.startswith("CSH_") or name.startswith("CODESPRINGHUB_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("CODESPRINGHUB_HOME", str(install))
    # Tests never start the real CodeSpringApp: its install is a folder that doesn't exist.
    monkeypatch.setenv("CSH_PATHS__CODESPRINGAPP_DIR", str(tmp_path / "no-codespringapp"))
    monkeypatch.setattr(user_space, "home_dir", lambda: str(home))
    config.settings.cache_clear()
    registry._space_ready.clear()
    registry.FIRST_USE_CREATED.clear()
    yield {"install": install, "home": home}
    config.settings.cache_clear()


@pytest.fixture
def cfg():
    return config.settings()
