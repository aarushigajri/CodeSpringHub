"""kb_public_data against a fake `csp references` (no cluster needed)."""

import json
import stat
import textwrap

import pytest

from codespringhub.core.config import settings
from codespringhub.services import references
from codespringhub.tools.knowledge import kb_public_data

REFS = [
    {
        "id": "ref:human_gencode50",
        "name": "Human GRCh38 / GENCODE v50",
        "organism": "human",
        "organism_label": "Human (Homo sapiens)",
        "organism_aliases": ["hg38", "human"],
        "assembly": "GRCh38",
        "annotation": "GENCODE v50",
        "release": "v50",
        "contents": ["STAR index", "GTF annotation"],
        "pipelines": ["bsr/rnaseq"],
        "default_for": [],
        "use": {"bsr/rnaseq": {"genome": "human_gencode50"}},
        "details": [
            {"pipeline": "bsr/rnaseq", "parameter": "genome", "value": "human_gencode50", "help": "Reference"}
        ],
        "available": True,
        "problems": [],
        "legacy": False,
    },
    {
        "id": "ref:peaks_mouse",
        "name": "Mouse GRCm39 / GENCODE M39 (bowtie2)",
        "organism": "mouse",
        "organism_aliases": ["mm39", "mouse"],
        "assembly": "GRCm39",
        "contents": ["bowtie2 index"],
        "pipelines": ["bsr/atac", "bsr/chip"],
        "default_for": [],
        "details": [{"pipeline": "bsr/atac", "parameter": "species", "value": "mouse", "help": ""}],
        "available": True,
        "problems": ["TSS BED is missing (optional: the TSS enrichment plot is skipped)"],
        "homer_genome": "mm39",
        "macs2_genome_size": "1.87e9",
    },
]


def write_csp(tmp_path, monkeypatch, body):
    script = tmp_path / "csp"
    script.write_text(textwrap.dedent(body))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CSH_PATHS__CSP_BIN", str(script))
    settings.cache_clear()
    return script


@pytest.fixture
def fake_csp(tmp_path, monkeypatch):
    data = tmp_path / "refs.json"
    data.write_text(json.dumps(REFS))
    calls = tmp_path / "calls"
    return write_csp(
        tmp_path,
        monkeypatch,
        f"""\
        #!/usr/bin/env python3
        import json, sys
        open({str(calls)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
        refs = json.load(open({str(data)!r}))
        args = sys.argv[2:]
        opt = dict(zip(args[::2], args[1::2]))
        if sys.argv[1] != "references":
            print(json.dumps({{"ok": False, "errors": ["unknown command"]}})); sys.exit(2)
        if opt.get("--pipeline") == "nope":
            print(json.dumps({{"ok": False, "errors": ["unknown pipeline 'nope'; see `csp catalog`"]}})); sys.exit(2)
        o = opt.get("--organism", "").lower()
        out = [r for r in refs if not o or o in r["organism_aliases"]]
        p = opt.get("--pipeline")
        out = [r for r in out if not p or any(x in (p, "bsr/" + p) for x in r["pipelines"])]
        warn = ["BSR keeps no Fruit fly (Drosophila melanogaster) reference for its pipelines; `csp refs` shows what is on disk."] if o == "fly" else []
        print(json.dumps({{"ok": True, "references": out, "total": len(out), "warnings": warn}}))
        """,
    )


def test_one_call_with_filters(fake_csp, tmp_path):
    refs = references.find(settings(), "hg38", "rnaseq")
    assert [r["id"] for r in refs] == ["ref:human_gencode50"]
    assert (tmp_path / "calls").read_text().splitlines() == ["references --organism hg38 --pipeline rnaseq"]


def test_only_the_allowlisted_fields(fake_csp):
    refs = {r["id"]: r for r in references.find(settings())}
    mouse = refs["ref:peaks_mouse"]
    assert "organism_aliases" not in mouse and "homer_genome" not in mouse and "use" not in mouse
    assert mouse["problems"] and mouse["available"] is True
    assert refs["ref:human_gencode50"]["details"][0]["value"] == "human_gencode50"


def test_tool(fake_csp):
    r = kb_public_data(organism="human")
    assert r["ok"] and r["data"]["total"] == 1
    assert not [w for w in r["warnings"] if "reference" in w]


def test_no_reference_keeps_csps_reason_without_its_own_commands(fake_csp):
    r = kb_public_data(organism="fly")
    assert r["data"]["total"] == 0
    warnings = [w for w in r["warnings"] if "reference" in w]
    assert warnings[0] == "BSR keeps no Fruit fly (Drosophila melanogaster) reference for its pipelines."
    assert "Ask BSR" in warnings[1]


def test_unknown_pipeline(fake_csp):
    assert kb_public_data(pipeline="nope")["error"]["code"] == "NOT_FOUND"


def test_old_csp_says_so(tmp_path, monkeypatch):
    write_csp(
        tmp_path,
        monkeypatch,
        """\
        #!/usr/bin/env python3
        import json, sys
        print(json.dumps({"ok": False, "errors": ["unknown command 'references'"]})); sys.exit(2)
        """,
    )
    err = kb_public_data()["error"]
    assert err["code"] == "BACKEND_ERROR" and "v1.5.0" in err["message"]


def test_csp_failure_is_backend_error(monkeypatch, tmp_path):
    monkeypatch.setenv("CSH_PATHS__CSP_BIN", str(tmp_path / "missing-csp"))
    settings.cache_clear()
    assert kb_public_data()["error"]["code"] == "BACKEND_ERROR"
