"""Two-way planning: the person is asked (with suggestions) before a run is planned."""

import json
import shutil
import stat
from pathlib import Path

import pytest
import yaml

from codespringhub.core import config
from codespringhub.core.identity import current_user
from codespringhub.services import data, questions
from codespringhub.tools.run import run_plan, run_questions, run_submit
from test_runs import RNASEQ, fake, folder  # noqa: F401 - shared fixtures

REPO_FILE = Path(__file__).parents[1] / "knowledge/bsr/shared/run-questions/bsr-rnaseq.yaml"
# The real bsr/rnaseq settings the shipped file may name (csp v1.6.1).
REAL_PARAMS = {
    "genome", "trim", "adapter", "adapter_r2", "min_length", "fastqc_raw", "feature", "rsem_feature",
    "quantifiers", "deseq2_column", "deseq2_reference", "deseq2_comparisons", "deseq2_covariates",
    "deseq2_model", "gsea_sets",
}  # fmt: skip

FULL = {
    **RNASEQ,
    "params": {
        "genome": {"type": "choice", "choices": ["human_g50", "mouse_m39"], "required": True},
        "trim": {"type": "bool", "default": True},
        "quantifiers": {"type": "list", "default": [], "choices": ["rsem", "kallisto"]},
        "deseq2_column": {"type": "string"},
        "deseq2_reference": {"type": "string"},
        "deseq2_comparisons": {"type": "list"},
        "deseq2_covariates": {"type": "list"},
        "gsea_sets": {"type": "list", "default": [], "choices": ["MSigDB_Hallmark_2020", "KEGG_2021_Human"]},
    },
}


@pytest.fixture
def bsr_file(fake, cfg):  # noqa: F811
    fake.pipes["bsr/rnaseq"] = FULL
    dest = cfg.knowledge_dir / "bsr/shared/run-questions/bsr-rnaseq.yaml"
    dest.parent.mkdir(parents=True)
    shutil.copy(REPO_FILE, dest)
    return dest


@pytest.fixture
def sheet_card(folder, fake):  # noqa: F811
    (folder / "samplesheet.csv").write_text(
        "sample,fastq_1,fastq_2,condition,batch,replicate\n"
        + "".join(
            f"{s},fastq/{s}_S1_L001_R1_001.fastq.gz,fastq/{s}_S1_L001_R2_001.fastq.gz,{s[:2]},b{i % 2},{i}\n"
            for i, s in enumerate(("WT1", "WT2", "KO1", "KO2"))
        )
    )
    return data.register(
        config.settings(),
        current_user(),
        folder,
        {"name": "ppard cd8", "assay": "bulk RNA-seq", "organism": "mouse"},
    )


def by_id(r):
    return {q["id"]: q for q in r["data"]["questions"]}


def test_shipped_file_is_valid():
    raw = yaml.safe_load(REPO_FILE.read_text())
    assert raw["pipeline"] == "bsr/rnaseq"
    ids = [q["id"] for q in raw["questions"]]
    assert ids[0] == "project" and set(ids) - {"project", "run_mode"} <= REAL_PARAMS
    for q in raw["questions"]:
        how = q.get("suggest")
        assert how is None or how in questions.SUGGEST_KINDS or (isinstance(how, dict) and "value" in how), q
        assert q.get("when") in (None, *ids) and q["ask"] and q["label"]


def test_questions_with_suggestions(bsr_file, sheet_card):
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)
    assert r["ok"], r
    q = by_id(r)
    assert q["project"]["suggested"] == "ppard-cd8" and q["project"]["required"]
    assert (q["genome"]["suggested"], q["genome"]["suggested_from"]) == (
        "mouse_m39",
        "your dataset's organism: mouse",
    )
    assert q["deseq2_column"]["choices"] == ["condition", "batch"] and "suggested" not in q["deseq2_column"]
    assert q["deseq2_reference"]["choices"] == {"batch": ["b0", "b1"], "condition": ["KO", "WT"]}
    assert q["run_mode"]["suggested"] == "all"
    assert q["deseq2_comparisons"]["suggested_say"] == "every other group against the control"
    assert q["gsea_sets"]["suggested"] == [] and q["gsea_sets"]["when"] == "deseq2_column"
    say = r["say"]
    assert say.startswith("Before I plan this, a few quick choices.")
    assert (
        "1. What should we call this project?" in say and "Suggested: ppard-cd8 (your dataset's name)" in say
    )
    assert "Groups: condition: KO, WT; batch: b0, b1" in say
    assert r["next"][0]["tool"] == "run_plan" and "Don't plan before they reply" in r["next"][0]["why"]
    assert "kb:bsr/guidance/codespring-pipelines" in r["refs"]


def test_one_group_column_suggests_it_and_its_control(bsr_file, sheet_card, folder):  # noqa: F811
    text = (
        (folder / "samplesheet.csv").read_text().replace(",batch", "").replace(",b0", "").replace(",b1", "")
    )
    (folder / "samplesheet.csv").write_text(text)
    q = by_id(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id))
    assert q["deseq2_column"]["suggested"] == "condition"
    assert (q["deseq2_reference"]["suggested"], q["deseq2_reference"]["suggested_from"]) == (
        "WT",
        "looks like a control in your sample sheet",
    )


def test_no_groups_asks_for_them(bsr_file, fake, folder):  # noqa: F811
    card = data.register(config.settings(), current_user(), folder, {"name": "p", "organism": "mouse"})
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)
    assert "Your samples (4) have no groups yet. Which group is each sample in" in r["say"]


def test_plan_asks_first(bsr_file, sheet_card, fake):  # noqa: F811
    r = run_plan(pipeline="bsr/rnaseq", dataset_id=sheet_card.id, project="x", params={"genome": "mouse_m39"})
    assert r["ok"] and r["data"]["needs_answers"] and "plan_id" not in r["data"]
    assert "Ask the person these first; no plan was made." in r["warnings"]
    assert not any(c[0][0] == "plan" for c in fake.calls)
    # a questions_id for another dataset, or a made-up one, doesn't count
    qid = run_questions(pipeline="bsr/rnaseq", dataset_id=None)["data"]["questions_id"]
    for bad in (qid, "plan_nope", "../x"):
        r = run_plan(
            pipeline="bsr/rnaseq",
            dataset_id=sheet_card.id,
            project="x",
            params={"genome": "mouse_m39"},
            questions_id=bad,
        )
        assert r["data"].get("needs_answers"), bad


def answered(card, **params):
    qid = run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)["data"]["questions_id"]
    return run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=card.id,
        project="ppard1",
        params={"genome": "mouse_m39", **params},
        run_mode="step",
        questions_id=qid,
    ), qid


def test_plan_shows_choices_apart_from_defaults(bsr_file, sheet_card):
    r, qid = answered(
        sheet_card,
        deseq2_column="condition",
        deseq2_reference="WT",
        deseq2_comparisons=[],
        gsea_sets=["MSigDB_Hallmark_2020"],
    )
    assert r["ok"], r
    say = r["say"]
    mine = say.split("Your choices:\n")[1].split("Samples")[0]
    assert "  Project: ppard1\n" in mine and "  Reference genome: mouse_m39\n" in mine
    assert "  Compare by: condition\n" in mine and "  Control group: WT\n" in mine
    assert "  Comparisons: every other group against the control\n" in mine
    assert "  Pathway analysis (GSEA): MSigDB_Hallmark_2020\n" in mine
    assert "  Run mode: pause after each step\n" in mine
    assert "BSR defaults (unchanged): trim=yes, quantifiers=none" in say
    assert say.endswith("Start it, or tell me what to change.")
    assert [n["tool"] for n in r["next"]] == ["run_submit", "run_plan"]
    # a change: same questions_id, new plan
    r2 = run_plan(
        pipeline="bsr/rnaseq", dataset_id=sheet_card.id, project="ppard1",
        params={"genome": "mouse_m39", "trim": False}, questions_id=qid,
    )  # fmt: skip
    assert r2["ok"] and "Other settings: trim=False" in r2["say"] and "trim=yes" not in r2["say"]


def test_answers_remembered_privately(bsr_file, sheet_card, isolated, cfg):
    r, _ = answered(sheet_card, gsea_sets=["KEGG_2021_Human"], deseq2_column="condition")
    run_submit(plan_id=r["data"]["plan_id"], confirmed=True)
    path = isolated["home"] / ".codespring" / "run-answers.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    kept = json.loads(path.read_text())["bsr/rnaseq"]
    assert kept == {"genome": "mouse_m39", "gsea_sets": ["KEGG_2021_Human"], "run_mode": "step"}
    assert "run-answers" not in " ".join(str(p) for p in (cfg.var_dir).rglob("*"))
    q = by_id(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id))
    assert (q["gsea_sets"]["suggested"], q["gsea_sets"]["suggested_from"]) == (
        ["KEGG_2021_Human"],
        "your last run",
    )
    assert q["run_mode"]["suggested"] == "step"
    assert q["project"]["suggested"] == "ppard-cd8"  # not remembered: it's per project
    # a remembered answer the pipeline no longer offers isn't suggested
    path.write_text(json.dumps({"bsr/rnaseq": {"genome": "mouse_old"}}))
    q = by_id(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id))
    assert q["genome"]["suggested"] == "mouse_m39"
    questions.forget(cfg, current_user())
    assert not path.exists()


def test_pipeline_description_wins(bsr_file, fake, sheet_card):  # noqa: F811
    fake.pipes["bsr/rnaseq"] = {
        **FULL,
        "questions": [{"id": "project", "ask": "Name?", "label": "Name"}, {"id": "nonsense", "ask": "?"}],
    }
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)
    assert [q["id"] for q in r["data"]["questions"]] == ["project"] and r["data"]["source"] == "pipeline"


def test_automatic_questions_without_a_file(fake, cfg, tmp_path):  # noqa: F811
    d = tmp_path / "grid" / "lab" / "sc"
    d.mkdir(parents=True)
    (d / "obj.h5ad").write_bytes(b"x")
    sc = data.register(cfg, current_user(), d, {"name": "sc", "organism": "mouse"})
    r = run_questions(pipeline="bsr/scenic", dataset_id=sc.id)
    assert r["data"]["source"] == "automatic"
    assert [q["id"] for q in r["data"]["questions"]] == ["project", "species", "run_mode"]


def _ask(r):
    return r["data"]["ask"]


def _flat(ask):
    return {q["id"]: q for rnd in ask["rounds"] for q in rnd}


def test_questions_as_clickable_rounds(bsr_file, sheet_card, folder):  # noqa: F811
    text = (
        (folder / "samplesheet.csv").read_text().replace(",batch", "").replace(",b0", "").replace(",b1", "")
    )
    (folder / "samplesheet.csv").write_text(text)
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)
    ask = _ask(r)
    assert "AskUserQuestion" in ask["how"] and "say" in ask["how"]
    assert all(1 <= len(rnd) <= questions.PER_ROUND for rnd in ask["rounds"])
    q = _flat(ask)
    for item in q.values():
        assert 2 <= len(item["options"]) <= questions.MAX_OPTIONS, item
        assert len(item["header"]) <= 12 and item["question"]
    # the suggestion comes first and is marked
    assert q["genome"]["options"][0] == {
        "label": "mouse_m39 (suggested)",
        "value": "mouse_m39",
        "description": "Suggested from your dataset's organism: mouse",
    }
    assert q["project"]["options"][0]["value"] == "ppard-cd8"
    assert [o["value"] for o in q["deseq2_column"]["options"]] == ["condition", ""]
    assert q["deseq2_column"]["options"][1]["label"] == "Skip differential expression"
    assert [o["value"] for o in q["deseq2_reference"]["options"]] == ["WT", "KO"]
    assert [o["value"] for o in q["run_mode"]["options"]] == ["all", "step"]
    # lists are multi-select, with "none" as its own option
    gsea = q["gsea_sets"]
    assert gsea["multi_select"] and gsea["options"][0]["value"] == [] and gsea["when"] == "deseq2_column"
    assert gsea["options"][0]["label"] == "none (suggested)"
    # nothing to choose between: told, not asked
    settled = {s["id"]: s for s in ask["settled"]}
    assert "deseq2_covariates" in settled and settled["deseq2_covariates"]["value"] == []
    assert "deseq2_comparisons" in settled  # two groups: only one comparison possible
    assert "deseq2_covariates" not in q and "deseq2_comparisons" not in q


def test_picks_from_the_question_file_come_first(bsr_file, sheet_card):
    q = _flat(_ask(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)))
    # FULL offers only these two libraries; the file's picks lead
    assert [o["value"] for o in q["gsea_sets"]["options"]] == [[], "MSigDB_Hallmark_2020", "KEGG_2021_Human"]
    # two group columns: the other one can be accounted for
    assert [o["value"] for o in q["deseq2_column"]["options"]] == ["condition", "batch", ""]


def test_say_is_unchanged_fallback(bsr_file, sheet_card):
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)
    assert r["say"].startswith("Before I plan this") and "data.ask.how" in r["next"][0]["why"]
