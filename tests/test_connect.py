"""Connecting Claude: `codespring claude`'s two calls and the portal's Connect Claude card."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from codespringhub.core import logging as hublog
from codespringhub.core.errors import BackendError, InvalidInput
from codespringhub.portal_launch import claude_config, claude_done
from codespringhub.services import connect
from codespringhub.tools import registry
from codespringhub.tools.account import hub_help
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
    assert out["preference_marker"].startswith("<!--") and '"Instructions"' in out["preference_where"]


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


def test_claude_done_records_and_opens_connect(cfg, user, portal_up, client, isolated):
    out = claude_done("bamdev1", "windows")
    assert out["cluster"] == "changed"  # Claude on the cluster set up in the same step
    assert connect.cluster_status(cfg, user)["state"] == "set_up"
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
    assert "claude_code_cluster" not in card  # no `claude` command on the cluster: the Set up button
    assert data["cluster"]["state"] == "not_set_up"
    assert "not your conversation" in card["notice"]
    checks = {c["name"]: c for c in data["checks"]}
    assert "codespring claude" in checks["Claude"]["detail"]
    assert client.get("/api/me").json()["data"]["claude"] == "not_set_up"

    connect.record_setup(cfg, user, "bamdev1", "mac")
    data = client.get("/api/connection").json()["data"]
    assert data["claude"]["state"] == "waiting" and data["claude"]["set_up_ago"] == "just now"
    assert "restart Claude Desktop" in {c["name"]: c for c in data["checks"]}["Claude"]["detail"]


# ---- Claude on the cluster ----------------------------------------------------------------------


def claude_json(isolated):
    return isolated["home"] / ".claude.json"


def claude_md(isolated):
    return isolated["home"] / ".claude" / "CLAUDE.md"


def test_cluster_setup_from_nothing(cfg, user, isolated):
    assert connect.cluster_status(cfg, user)["state"] == "not_set_up"
    out = connect.setup_cluster(cfg, user)
    assert out["changed"] and out["backup"] is None and out["instruction_added"]
    entry = json.loads(claude_json(isolated).read_text())["mcpServers"]["BSR Agent"]
    assert entry == {
        "type": "stdio",
        "command": str(cfg.install_root / ".venv" / "bin" / "codespringhub"),
        "args": [],
        "env": {"CODESPRING_CLIENT": "cluster"},
    }
    assert (claude_json(isolated).stat().st_mode & 0o777) == 0o600
    md = claude_md(isolated).read_text().splitlines()
    assert md == [connect.PREFERENCE_MARKER, connect.PREFERENCE]
    assert connect.cluster_status(cfg, user)["state"] == "set_up"
    # Running it again changes nothing and makes no backup.
    again = connect.setup_cluster(cfg, user)
    assert not again["changed"] and again["backup"] is None
    assert not claude_json(isolated).with_name(".claude.json.bak-codespring").exists()


def test_cluster_setup_replaces_old_entries_and_keeps_the_rest(cfg, user, isolated):
    old = {
        "numStartups": 12,
        "mcpServers": {
            "BSR Agent": {"type": "stdio", "command": "/old/CodeSpringHub/env/bin/codespringhub", "args": []},
            "codespringhub": {"command": "ssh"},
            "other": {"command": "keep-me"},
        },
        "projects": {
            "/some/folder": {"mcpServers": {"CodeSpringHub": {"command": "x"}, "mine": {"command": "y"}}}
        },
    }
    claude_json(isolated).write_text(json.dumps(old))
    claude_json(isolated).chmod(0o644)
    claude_md(isolated).parent.mkdir()
    claude_md(isolated).write_text(
        f"# My notes\n\n{connect.PREFERENCE_MARKER}\nan older instruction\n\nmore notes\n"
    )
    assert connect.cluster_status(cfg, user)["state"] == "update"

    out = connect.setup_cluster(cfg, user)
    assert out["changed"] and sorted(out["removed"]) == ["CodeSpringHub (/some/folder)", "codespringhub"]
    new = json.loads(claude_json(isolated).read_text())
    assert new["numStartups"] == 12 and new["mcpServers"]["other"] == {"command": "keep-me"}
    assert set(new["mcpServers"]) == {"BSR Agent", "other"}
    assert new["mcpServers"]["BSR Agent"] == connect.cluster_server(cfg)
    assert new["projects"]["/some/folder"]["mcpServers"] == {"mine": {"command": "y"}}
    assert (claude_json(isolated).stat().st_mode & 0o777) == 0o644  # permissions kept
    assert json.loads(Path(out["backup"]).read_text()) == old  # the previous version, saved
    assert claude_md(isolated).read_text() == (
        f"# My notes\n\n{connect.PREFERENCE_MARKER}\n{connect.PREFERENCE}\n\nmore notes\n"
    )
    assert connect.cluster_status(cfg, user)["state"] == "set_up"


def test_cluster_setup_appends_to_an_existing_claude_md(cfg, user, isolated):
    claude_md(isolated).parent.mkdir()
    claude_md(isolated).write_text("# Personal instructions\n- be brief")
    connect.setup_cluster(cfg, user)
    assert claude_md(isolated).read_text() == (
        f"# Personal instructions\n- be brief\n\n{connect.PREFERENCE_MARKER}\n{connect.PREFERENCE}\n"
    )


def test_cluster_setup_leaves_a_broken_file_alone(cfg, user, isolated):
    claude_json(isolated).write_text("{not json")
    assert connect.cluster_status(cfg, user)["state"] == "unreadable"
    with pytest.raises(BackendError):
        connect.setup_cluster(cfg, user)
    assert claude_json(isolated).read_text() == "{not json"
    assert not claude_md(isolated).exists()


def test_cluster_setup_is_only_for_yourself(cfg, user):
    with pytest.raises(PermissionError):
        connect.setup_cluster(cfg, "someone-else")


def test_cluster_calls_are_told_apart(cfg, user, monkeypatch):
    claude_call(cfg, user, hublog.utc_now())  # Claude on a laptop
    assert connect.last_claude_call(cfg, user) and connect.last_claude_call(cfg, user, "cluster") is None
    monkeypatch.setattr(registry, "CLIENT", "cluster")
    hub_help()
    last = [e for e in activity(cfg, user) if e["attributes"].get("event.name") == "tool.call"][-1]
    assert last["attributes"]["hub.client"] == "cluster"
    assert connect.last_claude_call(cfg, user, "cluster") is not None


def test_hub_help_points_to_cluster_setup(cfg, user):
    r = hub_help()
    assert r["data"]["setup"]["cluster_claude"] == "not_set_up"
    assert any("Claude on the cluster" in w for w in r["warnings"])
    assert any(n["tool"] == "hub_open" and "Connect page" in n["why"] for n in r["next"])
    connect.setup_cluster(cfg, user)
    r = hub_help()
    assert r["data"]["setup"]["cluster_claude"] == "set_up" and r["warnings"] == []


def test_portal_set_up_button(cfg, user, client, isolated):
    sign_in(cfg, user, client)
    checks = {c["name"]: c for c in client.get("/api/connection").json()["data"]["checks"]}
    assert checks["Claude on the cluster"]["ok"] is False
    r = client.post("/api/connection/cluster", json={}, headers=H)
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["changed"] and d["status"]["state"] == "set_up"
    assert "claude_cluster_setup" in [e["attributes"].get("portal.action") for e in activity(cfg, user)]
    checks = {c["name"]: c for c in client.get("/api/connection").json()["data"]["checks"]}
    assert checks["Claude on the cluster"]["ok"] is True
    # Without the portal header, or broken settings: refused, nothing written.
    assert client.post("/api/connection/cluster", json={}).status_code == 403
    claude_json(isolated).write_text("{broken")
    assert client.post("/api/connection/cluster", json={}, headers=H).status_code == 502
