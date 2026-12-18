"""The portal: tickets, sign-in, the API, the /app/ pass-through, and hub_open (spec card E1, H4).

Nothing here starts a real portal or CodeSpringApp: processes are faked, and the only real servers
are tiny stand-ins for the App on 127.0.0.1, inside the throwaway home.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codespringhub.core import config, user_space
from codespringhub.core.errors import NotFound
from codespringhub.core.identity import current_user
from codespringhub.portal import server
from codespringhub.services import codespringapp, connect, csp, data, runs
from codespringhub.services import portal as svc
from codespringhub.tools.account import hub_open
from test_data import CATALOG

H = {"x-csh": "1"}


@pytest.fixture(autouse=True)
def fake_catalog(monkeypatch):
    monkeypatch.setattr(csp, "catalog", lambda cfg: CATALOG)


@pytest.fixture
def user():
    return current_user()


@pytest.fixture
def client(cfg, user, tmp_path):
    return TestClient(server.create_app(cfg, user, dist=tmp_path / "dist"), base_url="http://localhost:41234")


def sign_in(cfg, user, client):
    r = client.post("/api/session", json={"ticket": svc.issue_ticket(cfg, user)}, headers=H)
    assert r.status_code == 200, r.text
    return r


def activity(cfg, user):
    path = cfg.var_dir / "users" / user / "activity.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# ---- tickets and sessions -----------------------------------------------------------------------


def test_ticket_works_once_and_expires(cfg, user):
    t = svc.issue_ticket(cfg, user)
    assert svc.redeem_ticket(cfg, user, t)
    assert not svc.redeem_ticket(cfg, user, t)
    t2 = svc.issue_ticket(cfg, user)
    assert not svc.redeem_ticket(cfg, user, t2, now=time.time() + cfg.link_ttl_seconds + 1)
    assert not svc.redeem_ticket(cfg, user, "../../etc/passwd")
    # Only a hash is stored, never the ticket itself; the folder is private.
    t3 = svc.issue_ticket(cfg, user)
    folder = svc.tickets_dir(cfg, user)
    assert t3 not in [p.name for p in folder.iterdir()]
    assert folder.stat().st_mode & 0o777 == 0o700


def test_expired_tickets_are_tidied(cfg, user):
    svc.issue_ticket(cfg, user, now=time.time() - 10_000)
    svc.issue_ticket(cfg, user)
    assert len(list(svc.tickets_dir(cfg, user).iterdir())) == 1


def test_sessions():
    s = svc.Sessions(max_age=1)
    sid = s.new()
    assert s.valid(sid) and not s.valid("nope") and not s.valid(None)
    s._ids[sid] = time.time() - 1
    assert not s.valid(sid)


# ---- sign-in and guards -------------------------------------------------------------------------


def test_wrong_host_refused(cfg, user, tmp_path):
    c = TestClient(server.create_app(cfg, user, dist=tmp_path / "dist"), base_url="http://evil.example:41234")
    assert c.get("/api/session").status_code == 421


def test_api_needs_a_session(client):
    assert client.get("/api/me").status_code == 401


def test_sign_in_with_ticket(cfg, user, client):
    t = svc.issue_ticket(cfg, user)
    assert client.post("/api/session", json={"ticket": t}).status_code == 403  # header missing
    r = client.post("/api/session", json={"ticket": t}, headers=H)
    assert r.status_code == 200
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie
    me = client.get("/api/me").json()
    assert me["data"]["user"] == user and "hub_open" in me["data"]["tools"]
    # The same link again in a fresh browser does nothing.
    other = TestClient(client.app, base_url="http://localhost:41234")
    assert other.post("/api/session", json={"ticket": t}, headers=H).status_code == 401
    names = [r["attributes"].get("portal.action") for r in activity(cfg, user)]
    assert names.count("sign_in") == 2


def test_changes_need_the_header(cfg, user, client):
    sign_in(cfg, user, client)
    assert client.put("/api/context", json={"text": "x", "version": "y"}).status_code == 403


def test_security_headers(client):
    r = client.get("/")
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"


# ---- context page and documents -----------------------------------------------------------------


def test_context_edit_keeps_version_and_detects_conflicts(cfg, user, client):
    sign_in(cfg, user, client)
    got = client.get("/api/context").json()["data"]
    assert "## Research area" in got["text"]
    new = got["text"].replace("## Research area\n", "## Research area\nT cell metabolism\n")
    r = client.put("/api/context", json={"text": new, "version": got["version"]}, headers=H)
    assert r.status_code == 200 and r.json()["data"]["kept"]
    space = user_space.paths_for(cfg, user)
    assert "T cell metabolism" in space.context_page.read_text()
    # Saving again from the old version (e.g. Claude saved in between) is a conflict.
    r = client.put("/api/context", json={"text": "old tab", "version": got["version"]}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICT"
    logged = json.dumps(activity(cfg, user))
    assert "T cell metabolism" not in logged


def test_upload_and_list_documents(cfg, user, client):
    sign_in(cfg, user, client)
    r = client.put(
        "/api/docs/upload", params={"name": "../Lab protocol.md"}, content=b"# Protocol\n\nStep 1", headers=H
    )
    assert r.status_code == 200
    r2 = client.put("/api/docs/upload", params={"name": "Lab protocol.md"}, content=b"# Again", headers=H)
    assert r2.json()["data"]["name"] == "Lab protocol-2.md"  # never overwrites
    docs = client.get("/api/docs").json()["data"]["documents"]
    assert [d["name"] for d in docs] == ["Lab protocol-2.md", "Lab protocol.md"]
    space = user_space.paths_for(cfg, user)
    assert (space.docs_dir / "Lab protocol.md").stat().st_mode & 0o777 == 0o600
    read = client.get("/api/docs/read", params={"id": r.json()["data"]["id"]}).json()
    assert "Step 1" in json.dumps(read)
    bad = client.put("/api/docs/upload", params={"name": "x.exe"}, content=b"MZ", headers=H)
    assert bad.status_code == 400
    assert "Lab protocol" not in json.dumps(activity(cfg, user))


# ---- data and the folder picker -----------------------------------------------------------------


@pytest.fixture
def data_folder(isolated):
    d = Path(isolated["home"]) / "projects" / "ppard"
    (d / "fastq").mkdir(parents=True)
    (d / "fastq" / "a_R1.fastq.gz").write_bytes(b"")
    (Path(isolated["home"]) / ".secret").mkdir()
    return d


def test_folder_picker(cfg, user, client, data_folder, tmp_path):
    sign_in(cfg, user, client)
    top = client.get("/api/folders").json()["data"]
    home = str(Path(user_space.home_dir()).resolve())
    assert [f["path"] for f in top["folders"]] == [home]
    inside = client.get("/api/folders", params={"path": home}).json()["data"]
    names = [f["name"] for f in inside["folders"]]
    assert "projects" in names and ".secret" not in names and "CodeSpring" in names
    assert inside["parent"] is None
    sub = client.get("/api/folders", params={"path": str(data_folder)}).json()["data"]
    assert [f["name"] for f in sub["folders"]] == ["fastq"] and sub["parent"]
    outside = client.get("/api/folders", params={"path": str(tmp_path)})
    assert outside.status_code == 403


def test_register_and_edit_dataset(cfg, user, client, data_folder, tmp_path):
    sign_in(cfg, user, client)
    r = client.post(
        "/api/datasets",
        json={"folder": str(data_folder), "fields": {"assay": "bulk rna-seq", "organism": "mouse"}},
        headers=H,
    )
    assert r.status_code == 200, r.text
    ds = r.json()["data"]["card"]["id"]
    listed = client.get("/api/datasets").json()
    assert listed["data"]["datasets"][0]["id"] == ds
    card = data.get(cfg, user, ds)
    r = client.patch(
        "/api/dataset",
        json={"id": ds, "fields": {"sample_count": 6}, "version": data.fingerprint(card)},
        headers=H,
    )
    assert r.status_code == 200 and r.json()["data"]["card"]["sample_count"] == 6
    stale = client.patch(
        "/api/dataset", json={"id": ds, "fields": {"sample_count": 7}, "version": "old"}, headers=H
    )
    assert stale.status_code == 400
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert client.post("/api/datasets", json={"folder": str(outside)}, headers=H).status_code == 403
    recs = activity(cfg, user)
    assert any(
        r["attributes"].get("hub.channel") == "portal"
        and r["attributes"].get("gen_ai.tool.name") == "data_list"
        for r in recs
    )
    assert "ppard" not in json.dumps(recs)


def test_data_roots_extend_the_picker(cfg, user, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    (shared / "lab").mkdir(parents=True)
    monkeypatch.setenv("CSH_PORTAL__DATA_ROOTS", str(shared))
    config.settings.cache_clear()
    c = TestClient(
        server.create_app(config.settings(), user, dist=tmp_path / "dist"), base_url="http://localhost"
    )
    sign_in(config.settings(), user, c)
    top = c.get("/api/folders").json()["data"]["folders"]
    assert str(shared.resolve()) in [f["path"] for f in top]


def test_activity_page(cfg, user, client):
    sign_in(cfg, user, client)
    client.get("/api/datasets")
    events = client.get("/api/activity").json()["data"]["events"]
    assert events[0]["what"] == "data_list" and events[0]["channel"] == "portal"
    assert events[-1]["what"] == "sign_in"


def test_connection_checks(cfg, user, client):
    sign_in(cfg, user, client)
    checks = {c["name"]: c for c in client.get("/api/connection").json()["data"]["checks"]}
    assert checks["Cluster account"]["ok"] and not checks["Claude"]["ok"]


# ---- pages --------------------------------------------------------------------------------------


def test_pages_fall_back_to_index(cfg, user, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root></div>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("no")
    c = TestClient(server.create_app(cfg, user, dist=dist), base_url="http://localhost")
    assert c.get("/data").text == "<div id=root></div>"
    assert c.get("/runs/abc").text == "<div id=root></div>"
    assert "immutable" in c.get("/assets/app.js").headers["cache-control"]
    assert c.get("/../secret.txt").text != "no"
    assert c.get("/api/nothing").status_code == 404


def test_not_built_page(client):
    assert "aren't built" in client.get("/").text


# ---- CodeSpringApp: started if needed, one-click links -------------------------------------------


@pytest.fixture
def app_up(monkeypatch):
    """A running App on port 23456, never really started; project configs for one run."""
    monkeypatch.setattr(codespringapp, "ensure", lambda cfg: (codespringapp.App(1, 23456), False))
    monkeypatch.setattr(runs, "status", lambda cfg, run_id, wait_seconds=0: {"state": "complete"})
    configs = codespringapp.home() / "project_configs" / "rna"
    configs.mkdir(parents=True)
    (configs / "ppard_bsr_rnaseq.py").write_text('# codespring_run = 01AB-ppard\nanalysis_type = "rna"\n')


def _ticket_ok(link: str) -> bool:
    ticket = link.split("#ticket=")[1]
    path = codespringapp.home() / "open_tickets" / ticket
    return path.is_file() and (path.stat().st_mode & 0o777) == 0o600 and float(path.read_text()) > time.time()


def test_app_link_for_a_run(cfg, user, client, app_up):
    sign_in(cfg, user, client)
    d = client.get("/api/app", params={"run_id": "01AB-ppard"}).json()["data"]
    assert d["link"].startswith("http://localhost:23456/?project=rna%2Fppard_bsr_rnaseq&view=results#ticket=")
    assert _ticket_ok(d["link"])
    other = client.get("/api/app", params={"run_id": "other-run"}).json()
    assert other["data"]["link"].startswith("http://localhost:23456/#ticket=") and other["warnings"]


def test_app_starts_when_not_running(cfg, user, client, monkeypatch):
    sign_in(cfg, user, client)
    started = []
    monkeypatch.setattr(codespringapp, "_found", lambda suite: None)
    monkeypatch.setattr(
        codespringapp, "_start", lambda cfg: started.append(1) or codespringapp.App(9, 23457, True)
    )
    d = client.get("/api/app").json()["data"]
    assert started and d["started_now"] and d["link"].startswith("http://localhost:23457/#ticket=")


def test_outdated_shared_app_is_restarted(cfg, monkeypatch):
    old = codespringapp.App(9, 23457, shared=True)
    monkeypatch.setattr(codespringapp, "_found", lambda suite: (old, 0.0))
    monkeypatch.setattr(codespringapp, "_code_changed_since", lambda suite, when: True)
    monkeypatch.setattr(codespringapp, "_stop", lambda app, suite: True)
    monkeypatch.setattr(codespringapp, "_start", lambda cfg: codespringapp.App(10, 23457, True))
    assert codespringapp.ensure(cfg) == (codespringapp.App(10, 23457, True), True)
    # The launcher's own App is never stopped or restarted.
    mine = codespringapp.App(8, 23457, shared=False)
    monkeypatch.setattr(codespringapp, "_found", lambda suite: (mine, 0.0))
    assert codespringapp.ensure(cfg) == (mine, False)


def test_app_start_failure_is_a_clear_error(cfg, user, client, monkeypatch):
    sign_in(cfg, user, client)
    monkeypatch.setattr(codespringapp, "_found", lambda suite: None)
    r = client.get("/api/app")
    assert r.status_code >= 400 and "CodeSpringApp" in r.json()["error"]["message"]


def test_app_link_other_persons_run(cfg, user, client, monkeypatch):
    sign_in(cfg, user, client)

    def missing(cfg, run_id, wait_seconds=0):
        raise NotFound("No such run.")

    monkeypatch.setattr(runs, "status", missing)
    assert client.get("/api/app", params={"run_id": "theirs"}).status_code == 404


def test_portal_never_serves_the_app(client, cfg, user):
    sign_in(cfg, user, client)
    assert client.post("/app/x", headers=H).status_code in (404, 405)
    assert "aren't built" in client.get("/app/").text  # just a page path, nothing passed through


def test_running_app_is_found_from_its_files(isolated, monkeypatch):
    folder = codespringapp.home()
    folder.mkdir()
    (folder / "codespringweb_20643.url").write_text("http://localhost:20643/?token=x")
    (folder / "codespringweb_20643.pid").write_text("4242\n")
    monkeypatch.setattr(codespringapp, "_alive", lambda pid: pid == 4242)
    monkeypatch.setattr(codespringapp, "_answers", lambda port: port == 20643)
    assert codespringapp.running() == codespringapp.App(4242, 20643)
    monkeypatch.setattr(codespringapp, "_answers", lambda port: False)
    assert codespringapp.running() is None


# ---- hub_open -----------------------------------------------------------------------------------


@pytest.fixture
def portal_up(monkeypatch):
    monkeypatch.setattr(svc, "ensure", lambda cfg, user: (svc.Running(1, 41999, time.time()), False))
    monkeypatch.setattr(svc, "ports_forwarded", lambda cfg, user, port: False)
    monkeypatch.setattr(svc, "ssh_host", lambda cfg: "bamdev1.cshl.edu")
    monkeypatch.setattr(runs, "status", lambda cfg, run_id, wait_seconds=0: {"state": "complete"})


def test_hub_open_targets(cfg, user, portal_up, monkeypatch):
    monkeypatch.setattr(codespringapp, "running", lambda: None)
    r = hub_open()
    d = r["data"]
    assert d["link"].startswith("http://localhost:41999/#ticket=") and d["one_time"]
    assert d["expires_in_minutes"] == 15 and d["link"] in r["say"]
    assert d["tunnel_command"] == f"ssh -N -L 41999:localhost:41999 {user}@bamdev1.cshl.edu"
    assert "codespring hub" in r["say"]
    assert hub_open(page="data")["data"]["link"].startswith("http://localhost:41999/data#ticket=")
    run = hub_open(target="run", run_id="01AB-ppard", view="logs")["data"]["link"]
    assert run.startswith("http://localhost:41999/runs/01AB-ppard?view=logs#ticket=")


def test_hub_open_app_gives_a_one_click_link(cfg, user, portal_up, monkeypatch):
    monkeypatch.setattr(codespringapp, "ensure", lambda cfg: (codespringapp.App(1, 23456), False))
    monkeypatch.setattr(connect, "app_port", lambda user: 23456)
    r = hub_open(target="app")
    assert r["data"]["link"].startswith("http://localhost:23456/#ticket=") and r["data"]["one_time"]
    assert _ticket_ok(r["data"]["link"]) and r["data"]["link"] in r["say"]
    assert r["data"]["tunnel_command"] == f"ssh -N -L 23456:localhost:23456 {user}@bamdev1.cshl.edu"
    configs = codespringapp.home() / "project_configs" / "rna"
    configs.mkdir(parents=True)
    (configs / "ppard.py").write_text("# codespring_run = 01AB-ppard\n")
    monkeypatch.setattr(svc, "ports_forwarded", lambda cfg, user, port: True)
    r = hub_open(target="run", run_id="01AB-ppard", view="results")
    assert r["data"]["link"].startswith("http://localhost:23456/?project=rna%2Fppard&view=results#ticket=")
    assert not r["data"]["needs_tunnel"] and not r["warnings"]


def test_hub_open_link_signs_in_once(cfg, user, portal_up, client):
    ticket = hub_open()["data"]["link"].split("#ticket=")[1]
    assert client.post("/api/session", json={"ticket": ticket}, headers=H).status_code == 200
    other = TestClient(client.app, base_url="http://localhost:41999")
    assert other.post("/api/session", json={"ticket": ticket}, headers=H).status_code == 401


def test_hub_open_errors(cfg, portal_up, monkeypatch):
    assert hub_open(target="run")["error"]["code"] == "INVALID_INPUT"
    assert hub_open(page="nowhere")["error"]["code"] == "INVALID_INPUT"
    assert hub_open(target="hub", run_id="x")["error"]["code"] == "INVALID_INPUT"

    def missing(cfg, run_id, wait_seconds=0):
        raise NotFound("No such run.")

    monkeypatch.setattr(runs, "status", missing)
    assert hub_open(target="run", run_id="someone-elses")["error"]["code"] == "NOT_FOUND"


def test_hub_open_forwarded_needs_no_tunnel(cfg, portal_up, monkeypatch):
    monkeypatch.setattr(svc, "ports_forwarded", lambda cfg, user, port: True)
    d = hub_open()["data"]
    assert not d["needs_tunnel"] and d["tunnel_command"] is None


def test_hub_open_vm_gives_plain_url(monkeypatch):
    monkeypatch.setenv("CSH_HOST_MODE", "vm")
    monkeypatch.setenv("CSH_PORTAL__PUBLIC_URL", "https://hub.cshl.edu/")
    config.settings.cache_clear()
    d = hub_open(page="knowledge")["data"]
    assert d["link"] == "https://hub.cshl.edu/knowledge" and not d["one_time"] and not d["needs_tunnel"]


def test_hub_open_never_logs_the_link(cfg, user, portal_up):
    link = hub_open()["data"]["link"]
    logged = "".join(p.read_text() for p in (cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    assert link.split("#ticket=")[1] not in logged
    assert '"target":"hub"' in logged


def test_hub_open_timeout(cfg, monkeypatch):
    from codespringhub.core.errors import Timeout

    def slow(cfg, user):
        raise Timeout("The portal didn't start within 60 s.")

    monkeypatch.setattr(svc, "ensure", slow)
    assert hub_open()["error"]["code"] == "TIMEOUT"


# ---- the running portal -------------------------------------------------------------------------


def test_running_portal_is_reused(cfg, user, monkeypatch):
    found = svc.Running(5, 41999, time.time() + 3600)
    monkeypatch.setattr(svc, "running", lambda cfg, user: found)
    monkeypatch.setattr(svc, "start", lambda cfg, user: pytest.fail("should not start"))
    assert svc.ensure(cfg, user) == (found, False)


def test_portal_restarts_after_code_change(cfg, user, monkeypatch):
    old = svc.Running(5, 41999, 0.0)
    new = svc.Running(6, 41999, time.time())
    monkeypatch.setattr(svc, "running", lambda cfg, user: old)
    monkeypatch.setattr(svc, "stop", lambda found: True)
    monkeypatch.setattr(svc, "start", lambda cfg, user: new)
    assert svc.ensure(cfg, user) == (new, True)


def test_main_writes_and_removes_state(cfg, user):
    seen = {}

    def fake_run(app, **kw):
        seen.update(kw)
        seen["state"] = json.loads(svc.state_file(cfg, user).read_text())

    assert server.main(run=fake_run) == 0
    assert seen["host"] == "127.0.0.1" and seen["access_log"] is False
    assert seen["state"]["port"] == seen["port"]
    assert not svc.state_file(cfg, user).exists()


def _fake_proc(root, procs):
    """A fake /proc: {pid: (parent, comm, argv)}; uid is the test's own."""
    for pid, (ppid, comm, argv) in procs.items():
        d = root / str(pid)
        d.mkdir(parents=True)
        (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 0 0")
        (d / "comm").write_text(comm + "\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


def test_forwarding_only_counts_this_install(cfg, user, tmp_path):
    proc = tmp_path / "proc"
    other = "/grid/other-install/env/bin/codespringhub"
    mine = str(cfg.install_root / ".venv" / "bin" / "codespringhub")
    _fake_proc(
        proc, {10: (1, "sshd", ["sshd"]), 11: (10, "bash", ["bash"]), 12: (11, "python3", ["python3", other])}
    )
    port = svc.own_port(cfg, user)
    assert not svc.ports_forwarded(cfg, user, port, proc)  # a v1 Hub forwards v1's port, not ours
    _fake_proc(proc, {13: (11, "python3", ["python3", mine])})
    assert svc.ports_forwarded(cfg, user, port, proc)
    assert not svc.ports_forwarded(cfg, user, port + 1, proc)  # not on the usual port: not forwarded


# ---- the launcher's call ------------------------------------------------------------------------


def test_launcher_open_portal(cfg, user, portal_up, client):
    from codespringhub.portal_launch import open_portal

    out = open_portal(user)
    assert re.fullmatch(
        r"http://localhost:41999/#ticket=[A-Za-z0-9_-]{20,}", out["link"]
    )  # the launcher's pattern
    ticket = out["link"].split("#ticket=")[1]
    assert client.post("/api/session", json={"ticket": ticket}, headers=H).status_code == 200
    assert activity(cfg, user)[0]["attributes"]["hub.channel"] == "launcher"
    with pytest.raises(PermissionError):
        open_portal("someone-else")


def test_home_counts_only_own_datasets(cfg, user, client, tmp_path):
    """BSR's shared example shows on the Data page (marked shared), not in the person's own counts."""
    shared = cfg.knowledge_dir / "bsr" / "shared" / "datasets"
    shared.mkdir(parents=True)
    (tmp_path / "example").mkdir()
    (shared / "example.yaml").write_text(
        f"name: Example\nlocation: {tmp_path / 'example'}\nassay: bulk RNA-seq\n"
    )
    sign_in(cfg, user, client)
    assert client.get("/api/me").json()["data"]["counts"]["datasets"] == 0
    listed = client.get("/api/datasets").json()["data"]["datasets"]
    assert [(d["id"], d.get("shared")) for d in listed] == [("ds:bsr/example", True)]
