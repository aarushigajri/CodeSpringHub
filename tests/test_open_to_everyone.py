"""Everyone at CSHL runs the Hub under their own account, most of them outside BSR's group. Its shared
folders are drop boxes (add your own, list nothing, read nobody else's), and nothing anyone leaves
there can make another person's Hub write into it."""

import asyncio
import os
import sys

import pytest

from codespringhub.core import logging as hublog
from codespringhub.core import user_space
from codespringhub.core.config import ConfigError, load_settings
from codespringhub.core.errors import BackendError

OTHER_UID = os.geteuid() + 1


def test_shared_folders_are_drop_boxes(cfg):
    assert hublog.write(cfg, "audit", "alice", hublog.record(cfg, "x", {}))
    space = user_space.ensure(cfg, "alice")
    for folder in (cfg.var_dir / "logs", cfg.var_dir / "logs" / "audit", space.bsr.parent):
        mode = folder.stat().st_mode & 0o7777
        assert mode == 0o3773, (folder, oct(mode))  # others: add (w) and enter (x), never list (r)
    day = next((cfg.var_dir / "logs" / "audit").iterdir())
    log = next(day.iterdir())
    assert log.stat().st_mode & 0o777 == 0o640  # the person and BSR's group; nobody else
    assert space.bsr.stat().st_mode & 0o7777 == 0o2750


def test_never_writes_into_someone_elses_file(cfg, monkeypatch, capsys):
    rec = hublog.record(cfg, "x", {})
    assert hublog.write(cfg, "audit", "alice", rec)
    monkeypatch.setattr(os, "geteuid", lambda: OTHER_UID)  # now "alice.jsonl" isn't this account's
    path = next((cfg.var_dir / "logs" / "audit").iterdir()) / "alice.jsonl"
    before = path.read_text()
    assert hublog.write(cfg, "audit", "alice", rec) is False
    assert path.read_text() == before and "belongs to another account" in capsys.readouterr().err


def test_never_follows_a_planted_link(cfg, isolated):
    target = isolated["home"] / ".bashrc"
    target.write_text("# mine\n")
    rec = hublog.record(cfg, "x", {})
    path = hublog.stream_path(cfg, "app", "alice", hublog.utc_now())
    hublog.shared_dir(path.parent, cfg.var_dir)
    path.symlink_to(target)
    assert hublog.write(cfg, "app", "alice", rec) is False
    assert target.read_text() == "# mine\n"


def test_records_folder_made_by_someone_else_is_refused(cfg, monkeypatch):
    space = user_space.ensure(cfg, "alice")
    assert space.bsr.is_dir()
    monkeypatch.setattr(os, "geteuid", lambda: OTHER_UID)
    with pytest.raises(BackendError, match="belongs to someone else"):
        user_space.ensure(cfg, "alice")


def test_closed_shared_folders_give_a_clear_error(cfg):
    users = cfg.var_dir / "users"
    users.mkdir(parents=True)
    users.chmod(0o555)  # as for someone outside the group before the folders were opened
    try:
        with pytest.raises(BackendError, match="can't keep records") as e:
            user_space.ensure(cfg, "alice")
        assert "Tell BSR" in e.value.fix
    finally:
        users.chmod(0o755)


def test_unreadable_settings_say_so(tmp_path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "config.yaml"
    path.write_text("environment: dev\n")
    path.chmod(0)
    try:
        with pytest.raises(ConfigError, match="readable by all"):
            load_settings(install_root=tmp_path, env={})
    finally:
        path.chmod(0o644)


def test_hub_explains_instead_of_vanishing(tmp_path):
    """With settings it can't read, the Hub still answers: hub_help says to contact BSR."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "config.yaml"
    path.write_text("environment: dev\n")
    path.chmod(0)

    async def talk() -> tuple[int, str]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from codespringhub.server import main; main()"],
            env={**os.environ, "CODESPRINGHUB_HOME": str(tmp_path)},
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            out = await s.call_tool("hub_help", {})
            return len(tools.tools), out.content[0].text

    try:
        count, text = asyncio.run(talk())
    finally:
        path.chmod(0o644)
    assert count == 1 and "isn't set up for your account" in text and "Tell BSR" in text
