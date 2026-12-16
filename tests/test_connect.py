"""Connecting Claude: `codespring claude`'s two calls and the portal's Connect Claude card."""

from __future__ import annotations

import json
import re

import pytest

from codespringhub.core import logging as hublog
from codespringhub.core.errors import InvalidInput
from codespringhub.portal_launch import claude_config, claude_done
from codespringhub.services import connect
from test_portal import H, activity, client, portal_up, sign_in, user  # noqa: F401 - fixtures


@pytest.fixture
def helper(cfg):
    path = cfg.install_root / "laptop" / "connect.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# the reconnect helper\n")
    return path


def claude_call(cfg, user, when):
    rec = hublog.record(cfg, "tool call", {"event.name": "tool.call", "hub.channel": "claude"}, when=when)
    assert hublog.write(cfg, "activity", user, rec)


def test_ssh_carries_the_hub_and_both_ports(cfg, user):
    args = connect.ssh_args(cfg, user, "bamdev1")
    assert args[-2:] == [f"{user}@bamdev1", str(cfg.install_root / ".venv" / "bin" / "codespringhub")]
    assert "BatchMode=yes" in args and "StrictHostKeyChecking=accept-new" in args
    forwards = [args[i + 1] for i, a in enumerate(args) if a == "-L"]
    port = connect.portal.own_port(cfg, user)
    assert f"127.0.0.1:{port}:localhost:{port}" in forwards
    app = connect.app_port(user)  # CodeSpringApp's 20000 + uid % 20000
    assert 20000 <= app < 40000 and f"127.0.0.1:{app}:localhost:{app}" in forwards


def test_mac_runs_through_the_reconnect_helper(cfg, user, helper):
    out = claude_config("bamdev1", "mac")
    assert out["connector"] == "BSR Agent" and "codespringhub" in out["remove"]
    server = out["server"]
    assert server["command"] == "/usr/bin/python3"
    assert server["args"][:3] == ["~/.codespring/claude-connect.py", "--", "ssh"]
    assert out["helper_name"] == "claude-connect.py"
    assert out["helper_source"] == "# the reconnect helper\n"


def test_windows_runs_ssh_directly(cfg, user):
    out = claude_config("bamdev2", "windows")
    assert out["server"]["command"] == "ssh"
    assert out["helper_source"] is None
    assert f"{user}@bamdev2" in out["server"]["args"]
    # The preference line the launcher copies and adds to Claude Code's CLAUDE.md under its marker.
    assert "BSR Agent connector first" in out["preference"] and "\n" not in out["preference"]
    assert out["preference_marker"].startswith("<!--") and "personal preferences" in out["preference_where"]


@pytest.mark.parametrize(("host", "laptop"), [("bamdev1", "linux"), ("-oProxyCommand=x", "mac"), ("", "mac")])
def test_config_refuses_odd_input(cfg, user, helper, host, laptop):
    with pytest.raises(InvalidInput):
        claude_config(host, laptop)


def test_config_is_only_for_yourself(cfg, user):
    with pytest.raises(PermissionError):
        claude_config("bamdev1", "mac", user="someone-else")
    with pytest.raises(PermissionError):
        claude_done("bamdev1", "mac", user="someone-else")


def test_states(cfg, user):
    assert connect.status(cfg, user)["state"] == "not_set_up"
    claude_call(cfg, user, hublog.utc_now() - hublog.dt.timedelta(days=3))
    assert connect.status(cfg, user)["state"] == "connected"  # Claude Code on the cluster, say
    connect.record_setup(cfg, user, "bamdev1", "mac")  # a new laptop set up since
    st = connect.status(cfg, user)
    assert st["state"] == "waiting" and st["laptop"] == "mac"
    claude_call(cfg, user, hublog.utc_now() + hublog.dt.timedelta(seconds=1))
    assert connect.status(cfg, user)["state"] == "connected"


def test_portal_calls_do_not_count_as_claude(cfg, user):
    rec = hublog.record(cfg, "tool call", {"event.name": "tool.call", "hub.channel": "portal"})
    hublog.write(cfg, "activity", user, rec)
    assert connect.last_claude_call(cfg, user) is None


def test_claude_done_records_and_opens_connect(cfg, user, portal_up, client):
    out = claude_done("bamdev1", "windows")
    assert re.fullmatch(r"http://localhost:41999/connect#ticket=[A-Za-z0-9_-]{20,}", out["link"])
    assert connect.setup_record(cfg, user)["laptop"] == "windows"
    actions = [e["attributes"].get("portal.action") for e in activity(cfg, user)]
    assert "claude_setup" in actions
    ticket = out["link"].split("#ticket=")[1]
    assert client.post("/api/session", json={"ticket": ticket}, headers=H).status_code == 200


def test_connection_card(cfg, user, client):
    sign_in(cfg, user, client)
    data = client.get("/api/connection").json()["data"]
    card = data["claude"]
    assert card["state"] == "not_set_up" and card["launcher_command"] == "codespring claude"
    assert json.loads(card["desktop_json"])["mcpServers"]["BSR Agent"]["command"] == "ssh"
    assert card["claude_code_cluster"].endswith(str(cfg.install_root / ".venv" / "bin" / "codespringhub"))
    assert "not your conversation" in card["notice"]
    checks = {c["name"]: c for c in data["checks"]}
    assert "codespring claude" in checks["Claude"]["detail"]
    assert client.get("/api/me").json()["data"]["claude"] == "not_set_up"

    connect.record_setup(cfg, user, "bamdev1", "mac")
    data = client.get("/api/connection").json()["data"]
    assert data["claude"]["state"] == "waiting" and data["claude"]["set_up_ago"] == "just now"
    assert "restart Claude Desktop" in {c["name"]: c for c in data["checks"]}["Claude"]["detail"]
