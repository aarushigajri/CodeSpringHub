"""kb_public_data against a fake csp (no cluster needed)."""

import json
import stat
import textwrap

import pytest

from codespringhub.core.config import settings
from codespringhub.services import references
from codespringhub.tools.knowledge import kb_public_data

CATALOG = {
    "ok": True,
    "pipelines": [
        {"id": "bsr/rnaseq", "scope": "bsr"},
        {"id": "bsr/atac", "scope": "bsr"},
        {"id": "mine/x", "scope": "user"},
    ],
}
DESCRIBE = {
    "bsr/rnaseq": {
        "id": "bsr/rnaseq",
        "organisms": ["human", "mouse"],
        "params": {"genome": {"type": "choice", "choices": ["human_g50", "mouse_m39"], "help": "Reference"}},
    },
    "bsr/atac": {
        "id": "bsr/atac",
        "organisms": ["human", "mouse"],
        "params": {
            "species": {"type": "choice", "choices": ["human", "mouse", "custom"], "default": "human"}
        },
    },
}


@pytest.fixture
def fake_csp(tmp_path, monkeypatch):
    home = tmp_path / "csp"
    (home / "bin").mkdir(parents=True)
    (home / "pipelines" / "bsr" / "rnaseq").mkdir(parents=True)
    (home / "pipelines" / "bsr" / "rnaseq" / "references.tsv").write_text(
        "key\tlabel\tspecies\tstar_index\n"
        "human_g50\tHuman GRCh38 / GENCODE v50\thuman\t/secret/star\n"
        "mouse_m39\tMouse GRCm39 / GENCODE M39\tmouse\t/secret/star2\n"
    )
    data = tmp_path / "csp.json"
    data.write_text(json.dumps({"catalog": CATALOG, "describe": DESCRIBE}))
    script = home / "bin" / "csp"
    script.write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env python3
        import json, sys
        d = json.load(open({str(data)!r}))
        if sys.argv[1] == "catalog":
            print(json.dumps(d["catalog"]))
        elif sys.argv[1] == "describe" and sys.argv[2] in d["describe"]:
            print(json.dumps({{"ok": True, "pipeline": d["describe"][sys.argv[2]]}}))
        else:
            print(json.dumps({{"ok": False, "errors": ["unknown pipeline"]}})); sys.exit(2)
        """)
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CSH_PATHS__CSP_BIN", str(script))
    settings.cache_clear()
    references._cache.clear()
    return script


def test_collect(fake_csp):
    refs = {r["id"]: r for r in references.collect(settings())}
    assert set(refs) == {"ref:human_g50", "ref:mouse_m39", "ref:human", "ref:mouse"}
    assert refs["ref:human_g50"]["name"] == "Human GRCh38 / GENCODE v50"
    assert refs["ref:human"]["default_for"] == ["bsr/atac"]
    assert "/secret" not in json.dumps(refs)


def test_filters(fake_csp):
    assert [r["id"] for r in references.find(settings(), "mouse", "rnaseq")] == ["ref:mouse_m39"]
    assert references.find(settings(), "maize") == []


def test_tool(fake_csp):
    r = kb_public_data(organism="human")
    assert r["ok"] and r["data"]["total"] == 2
    assert kb_public_data(organism="yeast")["warnings"]


def test_csp_failure_is_backend_error(monkeypatch, tmp_path):
    monkeypatch.setenv("CSH_PATHS__CSP_BIN", str(tmp_path / "missing-csp"))
    settings.cache_clear()
    references._cache.clear()
    assert kb_public_data()["error"]["code"] == "BACKEND_ERROR"
