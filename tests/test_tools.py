"""The tool wrapper, hub_help's contract, and the server's tool list."""

import json

import pytest

from codespringhub.core.config import settings
from codespringhub.core.envelope import ok
from codespringhub.core.errors import InvalidInput
from codespringhub.core.identity import current_user
from codespringhub.server import build_server
from codespringhub.tools import registry
from codespringhub.tools.account import hub_help

ENVELOPE = {"ok", "data", "say", "next", "refs", "warnings", "request_id"}


def audit_lines(cfg):
    files = list((cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text().splitlines()]


@pytest.fixture
def temp_tool():
    added = []

    def make(fn, **kw):
        wrapped = registry.hub_tool(
            category="test", purpose="p", use_when="u", not_for="n", example="e", **kw
        )(fn)
        added.append(fn.__name__)
        return wrapped

    yield make
    for name in added:
        registry.REGISTRY.pop(name, None)


def test_hub_help_contract(cfg):
    r = hub_help()
    assert set(r) == ENVELOPE
    assert r["ok"] is True
    assert r["request_id"].startswith("req_")
    d = r["data"]
    assert set(d) == {"user", "setup", "topic", "summary", "tools", "next_step", "contacts"}
    assert d["user"] == current_user()
    assert "~/CodeSpring/context.md" in d["setup"]["repaired"]
    assert d["setup"]["context_page_empty"] is True
    assert {"name": "hub_help", "what": d["tools"][0]["what"]} in d["tools"]
    assert r["say"] == d["next_step"]


def test_hub_help_second_call_repairs_nothing(cfg):
    hub_help()
    assert hub_help()["data"]["setup"]["repaired"] == []


def test_hub_help_topic_filter(cfg):
    assert {t["name"] for t in hub_help(topic="runs")["data"]["tools"]} >= {"run_plan", "run_submit"}
    assert {t["name"] for t in hub_help(topic="knowledge")["data"]["tools"]} >= {"kb_search", "kb_read"}


def test_audit_records_allowlisted_args_only(cfg):
    hub_help(topic="data")
    (rec,) = audit_lines(cfg)
    a = rec["attributes"]
    assert a["gen_ai.tool.name"] == "hub_help"
    assert a["tool.args"] == {"topic": "data"}
    assert a["outcome"] == "ok"
    assert a["enduser.id"] == current_user()
    assert a["request.id"].startswith("req_")
    assert (cfg.var_dir / "users" / current_user() / "activity.jsonl").is_file()


def test_hub_error_becomes_error_envelope(cfg, temp_tool):
    def bad_input(query: str) -> dict:
        raise InvalidInput("query is empty", "Give a few words to search for.")

    r = temp_tool(bad_input, log_args=())(query="private words")
    assert r["ok"] is False
    assert r["error"]["code"] == "INVALID_INPUT"
    (rec,) = audit_lines(cfg)
    assert rec["attributes"]["error.type"] == "INVALID_INPUT"
    assert "private words" not in json.dumps(rec)


def test_unexpected_error_is_backend_error_and_logged(cfg, temp_tool):
    def broken() -> dict:
        raise RuntimeError("/secret/path exploded")

    r = temp_tool(broken)()
    assert r["error"]["code"] == "BACKEND_ERROR"
    assert r["request_id"] in r["error"]["message"]
    assert "/secret/path" not in json.dumps(r)
    app = list((cfg.var_dir / "logs" / "app").rglob("*.jsonl"))
    assert app and "RuntimeError" in app[0].read_text()


def test_size_limit_applies(monkeypatch, temp_tool):
    monkeypatch.setenv("CSH_LIMITS__MAX_REPLY_CHARS", "2000")
    settings.cache_clear()

    def huge() -> dict:
        return ok({"rows": ["x" * 100] * 500})

    r = temp_tool(huge)()
    assert len(json.dumps(r)) <= 2000
    assert r["warnings"]


def test_first_use_warning_on_other_tools(cfg, temp_tool):
    def plain() -> dict:
        return ok({})

    r = temp_tool(plain)()
    assert any("First use" in w for w in r["warnings"])


def test_flags_hide_tools(monkeypatch):
    monkeypatch.setenv("CSH_FLAGS__HUB_HELP", "false")
    settings.cache_clear()
    assert "hub_help" not in [t.name for t in registry.enabled_tools()]


def test_descriptions_are_structured():
    for spec in registry.REGISTRY.values():
        for part in ("Use when:", "Not for:", "Example:"):
            assert part in spec.description, spec.name


def test_server_lists_enabled_tools():
    import asyncio

    server = build_server()
    tools = asyncio.run(server.list_tools())
    assert [t.name for t in tools] == [
        "hub_help",
        "hub_open",
        "kb_search",
        "kb_read",
        "kb_cores",
        "kb_public_data",
        "my_search",
        "my_read",
        "my_save",
        "data_list",
        "data_describe",
        "data_preview",
        "data_register",
        "run_catalog",
        "run_questions",
        "run_plan",
        "run_submit",
        "run_status",
        "run_outputs",
        "run_logs",
        "run_control",
        "infer_models",
    ]
