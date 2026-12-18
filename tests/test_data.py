"""Data access (spec cards E4) on synthetic folders; csp's catalog is faked."""

import gzip
import json
import random
from pathlib import Path

import openpyxl
import pytest

from codespringhub import data_cli
from codespringhub.core.identity import current_user
from codespringhub.services import csp, data
from codespringhub.tools.data import data_describe, data_list, data_preview, data_register

CATALOG = [
    {
        "id": "bsr/rnaseq",
        "name": "Bulk RNA-seq",
        "scope": "bsr",
        "assay": "bulk RNA-seq",
        "organisms": ["human", "mouse"],
    },
    {
        "id": "bsr/atac",
        "name": "Bulk ATAC-seq",
        "scope": "bsr",
        "assay": "bulk ATAC-seq",
        "organisms": ["human", "mouse"],
    },
    {
        "id": "nf-core/cutandrun",
        "scope": "bsr",
        "assay": ["CUT&RUN", "CUT&Tag"],
        "organisms": ["human", "mouse"],
    },
]
SEQ_LEN = 50


def fastq(path, n, seed, quality="I"):
    rng = random.Random(seed)
    lines = []
    for i in range(n):
        seq = "".join(rng.choice("ACGT") for _ in range(SEQ_LEN))
        lines += [f"@read{i}", seq, "+", quality * SEQ_LEN]
    text = "\n".join(lines) + "\n"
    if path.name.endswith(".gz"):
        with gzip.open(path, "wt") as fh:
            fh.write(text)
    else:
        path.write_text(text)


@pytest.fixture(autouse=True)
def fake_catalog(monkeypatch):
    monkeypatch.setattr(csp, "catalog", lambda cfg: CATALOG)


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "grid" / "lab" / "ppard-run"
    (d / "fastq").mkdir(parents=True)
    fastq(d / "fastq" / "WT1_S1_R1_001.fastq.gz", 30, 1)
    fastq(d / "fastq" / "WT1_S1_R2_001.fastq.gz", 30, 2)
    fastq(d / "fastq" / "KO1_S2_R1_001.fastq.gz", 30, 3, quality="+")  # Q10
    (d / "samplesheet.csv").write_text("sample,condition,fastq_1\nWT1,WT,a.fq\nKO1,KO,b.fq\n")
    (d / "notes.txt").write_text("gene\tcount\nActb\t10\n")
    (d / ".hidden").write_text("x")
    (d / "work").mkdir()
    (d / "work" / "tmp.txt").write_text("cache")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["sample", "group"])
    sheet.append(["WT1", "WT"])
    sheet.append(["KO1", "KO"])
    book.save(d / "design.xlsx")
    return d


@pytest.fixture
def card(cfg, folder):
    return data.register(
        cfg, current_user(), folder, {"name": "PPARd CD8", "assay": "bulk rna-seq", "organism": "Mouse"}
    )


def no_path(reply, folder):
    assert str(folder) not in json.dumps(reply)


# ---- registering --------------------------------------------------------------------------------


def test_register_card(cfg, card, folder):
    assert card.id == f"ds:{current_user()}/ppard-cd8"
    assert (card.assay, card.organism) == ("bulk RNA-seq", "mouse")
    assert card.missing() == ["sample_count", "description"]
    assert card.file.stat().st_mode & 0o777 == 0o640


def test_register_refuses_duplicates_and_bad_input(cfg, card, folder, tmp_path):
    with pytest.raises(Exception, match="already registered"):
        data.register(cfg, current_user(), folder, {})
    with pytest.raises(Exception, match="not a folder"):
        data.register(cfg, current_user(), tmp_path / "nope", {})
    with pytest.raises(Exception, match="Unknown assay"):
        data.register(cfg, current_user(), tmp_path, {"assay": "telepathy"})


def test_cli_register_and_list(cfg, tmp_path, capsys):
    d = tmp_path / "grid" / "lab" / "second"
    d.mkdir(parents=True)
    assert data_cli.main(["register", str(d), "--assay", "CUT&RUN", "--samples", "4", "--sensitive"]) == 0
    assert data_cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert f"ds:{current_user()}/second" in out and "CUT&RUN" in out
    assert data_cli.main(["register", str(d)]) == 2


# ---- data_list ----------------------------------------------------------------------------------


def test_list_empty_gives_register_hint(cfg):
    r = data_list()
    assert r["ok"] and r["data"]["total"] == 0
    assert "portal's data page" in r["say"]
    assert r["next"][0]["tool"] == "hub_open"


def test_list_and_filters(cfg, card):
    r = data_list()
    assert r["data"]["datasets"][0] == {
        "id": card.id,
        "name": "PPARd CD8",
        "assay": "bulk RNA-seq",
        "organism": "mouse",
        "sample_count": None,
        "sensitive": False,
        "added": card.added,
        "card_complete": False,
    }
    assert data_list(assay="BULK RNA-SEQ")["data"]["total"] == 1
    assert data_list(organism="human")["data"]["total"] == 0
    assert data_list(name="pparD")["data"]["total"] == 1
    assert data_list(limit=0)["error"]["code"] == "INVALID_INPUT"


def test_only_own_datasets(cfg, card):
    other = card.id.replace(current_user(), "someoneelse")
    assert data_describe(id=other)["error"]["code"] == "FORBIDDEN"
    assert data_preview(id=other, what="files")["error"]["code"] == "FORBIDDEN"
    assert (
        data_register(action="update", id=other, fields={"organism": "human"})["error"]["code"] == "FORBIDDEN"
    )
    assert data_describe(id="ds:../../etc")["error"]["code"] == "NOT_FOUND"
    assert data_describe(id=f"ds:{current_user()}/missing")["error"]["code"] == "NOT_FOUND"


# ---- data_describe ------------------------------------------------------------------------------


def test_describe(cfg, card, folder):
    r = data_describe(id=card.id)
    assert r["ok"], r
    d = r["data"]
    assert d["card"]["name"] == "PPARd CD8" and "location" not in d["card"]
    assert d["missing"] == ["sample_count", "description"]
    assert d["files"]["files"] == 6  # hidden file and work/ skipped
    assert d["files"]["by_type"]["fastq"]["count"] == 3
    assert d["files"]["by_type"]["table"]["count"] == 2
    assert [p["id"] for p in d["pipelines"]] == ["bsr/rnaseq"]
    assert "missing" in r["say"]
    no_path(r, folder)


def test_describe_moved_folder(cfg, card, folder):
    folder.rename(folder.with_name("moved"))
    r = data_describe(id=card.id)
    assert r["error"]["code"] == "BACKEND_ERROR"
    assert "Re-pick" in r["error"]["fix"]


def test_describe_without_csp(cfg, card, monkeypatch):
    def broken(cfg):
        raise OSError("down")

    monkeypatch.setattr(csp, "catalog", broken)
    r = data_describe(id=card.id)
    assert r["ok"] and r["data"]["pipelines"] == [] and r["warnings"]


# ---- data_preview -------------------------------------------------------------------------------


def test_preview_files(cfg, card, folder):
    r = data_preview(id=card.id, what="files")
    files = {f["file"]: f["type"] for f in r["data"]["files"]}
    assert files["fastq/WT1_S1_R1_001.fastq.gz"] == "fastq"
    assert files["design.xlsx"] == "table"
    assert ".hidden" not in files and "work/tmp.txt" not in files
    no_path(r, folder)


def test_preview_reads(cfg, card, folder):
    r = data_preview(id=card.id, what="reads", file="fastq/WT1_S1_R1_001.fastq.gz")
    d = r["data"]
    assert d["reads"] == 30 and d["reads_exact"]
    assert d["length"] == {"min": SEQ_LEN, "mean": float(SEQ_LEN), "max": SEQ_LEN}
    assert d["paired"] and d["mate"] == "fastq/WT1_S1_R2_001.fastq.gz"
    assert d["quality"]["mean_phred"] == 40.0 and d["quality"]["percent_q30"] == 100.0
    text = json.dumps(r)
    assert "@read" not in text and not any(c * 20 in text for c in "ACGT")

    single = data_preview(id=card.id, what="reads", file="fastq/KO1_S2_R1_001.fastq.gz")["data"]
    assert single["paired"] is False and single["quality"]["percent_q30"] == 0.0


def test_reads_sampling_cap_estimates_total(cfg, card, folder):
    fastq(folder / "fastq" / "big_R1.fastq", 5000, 9)
    entry = data.find_file(card, "fastq/big_R1.fastq")
    d = data.reads(entry, None, max_reads=2000)
    assert d["reads_sampled"] == 2000 and not d["reads_exact"]
    assert 4500 <= d["reads_estimate"] <= 5500
    assert "estimated" in d["note"]


def test_preview_tables(cfg, card):
    csv_r = data_preview(id=card.id, what="table", file="samplesheet.csv", rows=1)["data"]
    assert csv_r["columns"] == ["sample", "condition", "fastq_1"]
    assert csv_r["rows"] == [["WT1", "WT", "a.fq"]] and csv_r["n_rows"] == 2
    txt = data_preview(id=card.id, what="table", file="notes.txt")["data"]
    assert txt["columns"] == ["gene", "count"]
    xl = data_preview(id=card.id, what="table", file="design.xlsx")["data"]
    assert xl["columns"] == ["sample", "group"] and xl["n_rows"] == 2


def test_preview_input_errors(cfg, card):
    for kwargs in (
        {"what": "table"},
        {"what": "table", "file": "../secret.csv"},
        {"what": "table", "file": "nope.csv"},
        {"what": "reads", "file": "samplesheet.csv"},
        {"what": "table", "file": "fastq/WT1_S1_R1_001.fastq.gz"},
        {"what": "table", "file": "samplesheet.csv", "rows": 21},
    ):
        assert data_preview(id=card.id, **kwargs)["error"]["code"] == "INVALID_INPUT", kwargs


def test_sensitive_gives_summaries_only(cfg, card):
    r = data_register(action="update", id=card.id, fields={"sensitivity": "sensitive"})
    assert r["ok"] and "plan_id" not in r["data"]
    assert data_preview(id=card.id, what="table", file="samplesheet.csv")["error"]["code"] == "FORBIDDEN"
    assert (
        data_preview(id=card.id, what="reads", file="fastq/WT1_S1_R1_001.fastq.gz")["error"]["code"]
        == "FORBIDDEN"
    )
    assert data_preview(id=card.id, what="files")["ok"]
    assert data_describe(id=card.id)["ok"]


# ---- data_register ------------------------------------------------------------------------------


def test_register_start_points_to_portal(cfg):
    r = data_register(action="start")
    assert r["ok"] and r["data"]["portal_ready"] is True
    assert r["next"][0]["tool"] == "hub_open"


def test_register_start_without_portal_gives_command(cfg, monkeypatch):
    from codespringhub.tools import registry

    monkeypatch.delitem(registry.REGISTRY, "hub_open")
    r = data_register(action="start")
    assert r["data"]["portal_ready"] is False and "codespringhub-data register" in r["say"]


def test_update_needs_a_yes(cfg, card):
    r = data_register(action="update", id=card.id, fields={"sample_count": 12, "description": "CD8 T cells"})
    assert r["data"]["changes"]["sample_count"] == {"before": None, "after": 12}
    assert "Save it?" in r["say"]
    assert data.get(cfg, current_user(), card.id).sample_count is None
    plan_id = r["data"]["plan_id"]
    assert data_register(plan_id=plan_id)["error"]["code"] == "CONFIRM_REQUIRED"
    done = data_register(plan_id=plan_id, confirmed=True)
    assert done["ok"] and done["data"]["missing"] == []
    assert data_list()["data"]["datasets"][0]["card_complete"] is True


def test_update_refused_if_card_changed(cfg, card):
    r = data_register(action="update", id=card.id, fields={"organism": "human"})
    data.update(card, {"description": "changed elsewhere"})
    assert data_register(plan_id=r["data"]["plan_id"], confirmed=True)["error"]["code"] == "PLAN_EXPIRED"


def test_unmarking_sensitive_needs_a_yes(cfg, card):
    data_register(action="update", id=card.id, fields={"sensitivity": "sensitive"})
    r = data_register(action="update", id=card.id, fields={"sensitivity": "standard"})
    assert "plan_id" in r["data"]
    assert data.get(cfg, current_user(), card.id).sensitive
    data_register(plan_id=r["data"]["plan_id"], confirmed=True)
    assert not data.get(cfg, current_user(), card.id).sensitive


def test_mixed_update_marks_sensitive_at_once(cfg, card):
    r = data_register(action="update", id=card.id, fields={"sensitivity": "sensitive", "sample_count": 2})
    assert data.get(cfg, current_user(), card.id).sensitive
    assert list(r["data"]["changes"]) == ["sample_count"]


def test_update_input_errors(cfg, card):
    assert data_register()["error"]["code"] == "INVALID_INPUT"
    assert data_register(action="update", id=card.id)["error"]["code"] == "INVALID_INPUT"
    for bad in (
        {"location": "/etc"},
        {"sample_count": "many"},
        {"sample_count": 0},
        {"sensitivity": "secret"},
    ):
        assert data_register(action="update", id=card.id, fields=bad)["error"]["code"] == "INVALID_INPUT", bad


def test_nothing_identifying_is_logged(cfg, card, folder):
    data_list(name="PPARd")
    data_preview(id=card.id, what="table", file="samplesheet.csv")
    r = data_register(action="update", id=card.id, fields={"description": "secret project"})
    data_register(plan_id=r["data"]["plan_id"], confirmed=True)
    logged = "".join(p.read_text() for p in (cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    for secret in ("PPARd", "samplesheet", "secret project", str(folder), "WT1"):
        assert secret not in logged
    args = [json.loads(line)["attributes"]["tool.args"] for line in logged.splitlines()]
    assert args[2] == {"action": "update", "id": card.id, "fields": ["description"], "confirmed": False}


# ---- BSR's shared datasets ----------------------------------------------------------------------

SHIPPED = Path(__file__).parents[1] / "knowledge/bsr/shared/datasets"


@pytest.fixture
def shared(cfg, folder):
    """A shared card like the shipped one, pointing at the test folder."""
    import shutil

    import yaml

    copy = folder.parent / "bsr-example"
    shutil.copytree(folder, copy)
    raw = yaml.safe_load((SHIPPED / "rnaseq-example.yaml").read_text())
    raw["location"] = str(copy)
    dest = cfg.knowledge_dir / "bsr/shared/datasets"
    dest.mkdir(parents=True)
    (dest / "rnaseq-example.yaml").write_text(yaml.safe_dump(raw))
    return "ds:bsr/rnaseq-example"


def test_shipped_shared_cards_are_complete(cfg):
    import yaml

    names = sorted(p.stem for p in SHIPPED.glob("*.yaml"))
    assert "rnaseq-example" in names
    for path in SHIPPED.glob("*.yaml"):
        raw = yaml.safe_load(path.read_text())
        assert raw["location"].startswith("/grid/") and raw["sensitivity"] == "standard"
        for f in data.REQUIRED_FIELDS:
            assert raw.get(f) not in (None, ""), (path.name, f)
        assert data.check_fields(cfg, {k: raw[k] for k in data.CARD_FIELDS if k in raw})


def test_everyone_sees_shared_datasets(cfg, shared, card, monkeypatch):
    rows = data_list()["data"]["datasets"]
    ids = [r["id"] for r in rows]
    assert ids == [card.id, shared]  # own first, then BSR's
    row = rows[1]
    assert (
        row["shared"]
        and row["shared_by"] == "BSR"
        and row["sample_count"] == 6
        and row["organism"] == "mouse"
    )
    assert "shared" not in rows[0]
    # another person sees it too, without registering anything
    monkeypatch.setattr("codespringhub.tools.data.current_user", lambda: "someoneelse")
    monkeypatch.setattr("codespringhub.tools.registry.current_user", lambda: "someoneelse")
    assert [r["id"] for r in data_list()["data"]["datasets"]] == [shared]
    d = data_describe(id=shared)
    assert d["ok"] and d["data"]["card"]["shared"] and d["data"]["files"]


def test_shared_dataset_can_be_read_not_changed(cfg, shared, folder):
    r = data_describe(id=shared)
    assert r["ok"] and r["data"]["card"]["name"] == "BSR RNA-seq example"
    no_path(r, folder.parent / "bsr-example")
    assert data_preview(id=shared, what="files")["ok"]
    for fields in ({"organism": "human"}, {"sensitivity": "sensitive"}):
        assert data_register(action="update", id=shared, fields=fields)["error"]["code"] == "FORBIDDEN"
    assert data.get(cfg, current_user(), shared).organism == "mouse"


def test_shared_folder_isnt_registered_again(cfg, shared, folder):
    with pytest.raises(Exception, match="BSR's shared dataset ds:bsr/rnaseq-example"):
        data.register(cfg, current_user(), folder.parent / "bsr-example", {"name": "mine"})


def test_shared_ids_are_checked(cfg, shared):
    assert data_describe(id="ds:bsr/missing")["error"]["code"] == "FORBIDDEN"
    assert data_describe(id="ds:bsr/../x")["error"]["code"] in ("NOT_FOUND", "FORBIDDEN")
