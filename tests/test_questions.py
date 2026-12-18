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
    assert ids[0] == "project" and set(ids) - set(questions.SPECIAL) <= REAL_PARAMS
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
        "1. What would you like to call this project?" in say
        and "Suggested: ppard-cd8 (your dataset's name)" in say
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
    assert "Your samples have no groups yet." in r["say"] and "Option 1: KO (2), WT (2)" in r["say"]
    ask = _ask(r)
    q = _flat(ask)
    g = q["groups"]["options"]
    assert g[0]["label"] == "KO (2), WT (2)" and g[-1]["value"] is None and g[-1]["label"] == "I'll tell you"
    assert g[0]["value"] == {s: {"condition": s[:2]} for s in ("KO1", "KO2", "WT1", "WT2")}
    assert {s["id"]: s["value"] for s in ask["settled"]}["deseq2_column"] == "condition"
    # the control is asked after the groups, in a later round, from the picked grouping
    where = {x["id"]: i for i, rnd in enumerate(ask["rounds"]) for x in rnd}
    assert where["deseq2_reference"] > where["groups"]
    ref = q["deseq2_reference"]
    assert ref["by"] == "groups" and [o["value"] for o in ref["options_by"]["1"]] == ["WT", "KO"]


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
        "label": "mouse_m39 (Recommended)",
        "value": "mouse_m39",
        "description": "Suggested from your dataset's organism: mouse.",
    }
    assert q["project"]["options"][0]["value"] == "ppard-cd8"
    assert [o["value"] for o in q["deseq2_column"]["options"]] == ["condition", ""]
    assert q["deseq2_column"]["options"][1]["label"] == "Skip differential expression"
    assert [o["value"] for o in q["deseq2_reference"]["options"]] == ["WT", "KO"]
    assert [o["value"] for o in q["run_mode"]["options"]] == ["all", "step"]
    # lists are multi-select, with "none" as its own option
    gsea = q["gsea_sets"]
    assert gsea["multi_select"] and gsea["options"][0]["value"] == [] and gsea["when"] == "deseq2_column"
    assert gsea["options"][0]["label"] == "No pathway analysis (Recommended)"
    assert [o["label"] for o in q["run_mode"]["options"]] == [
        "All at once (Recommended)",
        "One step at a time",
    ]
    assert q["run_mode"]["options"][1]["description"].startswith("It stops after each step")
    ref = q["deseq2_reference"]
    assert ref["by"] == "deseq2_column" and list(ref["options_by"]) == ["condition"]
    assert ref["options"][0]["label"] == "WT (Recommended)"
    # nothing to choose between: told, not asked
    settled = {s["id"]: s for s in ask["settled"]}
    assert "deseq2_covariates" in settled and settled["deseq2_covariates"]["value"] == []
    assert "deseq2_comparisons" in settled  # two groups: only one comparison possible
    assert "deseq2_covariates" not in q and "deseq2_comparisons" not in q


def test_file_options_only_if_the_pipeline_offers_them(bsr_file, sheet_card):
    q = _flat(_ask(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)))
    # FULL offers only Hallmark and KEGG: the file's GO BP and Reactome options are left out
    assert [o["value"] for o in q["gsea_sets"]["options"]] == [[], "MSigDB_Hallmark_2020"]
    # two group columns: the other one can be accounted for
    assert [o["value"] for o in q["deseq2_column"]["options"]] == ["condition", "batch", ""]


def test_say_is_unchanged_fallback(bsr_file, sheet_card):
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)
    assert r["say"].startswith("Before I plan this") and "data.ask.how" in r["next"][0]["why"]


# ---- the form the chat app draws (MCP elicitation), end to end through the real server ---------


def _call_with_form(dataset_id, answer, mode):
    import anyio
    import mcp_types as t
    from mcp.client.client import Client

    from codespringhub.server import build_server

    seen = {}
    use_cb = answer != "no-form"

    async def cb(ctx, params):
        seen["schema"] = params.requested_schema
        seen["message"] = params.message
        if answer is None:
            return t.ElicitResult(action="decline")
        return t.ElicitResult(action="accept", content=answer(params.requested_schema))

    async def go():
        async with Client(build_server(), elicitation_callback=cb if use_cb else None, mode=mode) as c:
            tools = {x.name: x for x in (await c.list_tools()).tools}
            assert set(tools["run_questions"].input_schema["properties"]) == {"pipeline", "dataset_id"}
            r = await c.call_tool("run_questions", {"pipeline": "bsr/rnaseq", "dataset_id": dataset_id})
            return json.loads(r.content[0].text)

    return anyio.run(go), seen


def _consts(prop):
    """A form field's choices, plain (enum) or titled (oneOf / items.anyOf)."""
    p = prop.get("items", prop)
    return p["enum"] if "enum" in p else [x["const"] for x in p.get("oneOf") or p.get("anyOf")]


def _titles(prop):
    p = prop.get("items", prop)
    return {x["const"]: x["title"] for x in p.get("oneOf") or p.get("anyOf") or []}


def _defaults(schema):
    return {k: v["default"] for k, v in schema["properties"].items() if "default" in v}


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_form_answers_go_straight_to_plan(bsr_file, sheet_card, mode):
    def answer(schema):
        a = _defaults(schema)
        a.update(deseq2_column="condition", deseq2_reference="WT", gsea_sets=["MSigDB_Hallmark_2020"])
        return a

    r, seen = _call_with_form(sheet_card.id, answer, mode)
    props = seen["schema"]["properties"]
    assert _consts(props["genome"]) == ["mouse_m39", "human_g50"]  # the dataset's organism first
    assert props["genome"]["default"] == "mouse_m39" and props["project"]["default"] == "ppard-cd8"
    assert _consts(props["deseq2_column"]) == ["condition", "batch", "skip"]
    assert _titles(props["deseq2_column"])["skip"] == "Skip differential expression"
    # the same words as the chat's options
    assert _titles(props["run_mode"]) == {"all": "All at once", "step": "One step at a time"}
    assert _titles(props["gsea_sets"])["MSigDB_Hallmark_2020"] == "MSigDB Hallmark"
    assert props["gsea_sets"]["type"] == "array" and props["gsea_sets"]["default"] == []
    assert _consts(props["run_mode"]) == ["all", "step"] and "Nothing starts" in seen["message"]
    assert r["ok"] and r["data"]["answered_in_form"]
    a = r["data"]["answers"]
    assert a["project"] == "ppard-cd8" and a["run_mode"] == "all"
    assert a["params"]["genome"] == "mouse_m39" and a["params"]["deseq2_column"] == "condition"
    assert a["params"]["gsea_sets"] == ["MSigDB_Hallmark_2020"] and a["params"]["deseq2_reference"] == "WT"
    assert r["say"].startswith("Your choices:") and r["next"][0]["tool"] == "run_plan"
    assert "don't ask again" in r["next"][0]["why"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_skip_in_form_drops_the_comparison(bsr_file, sheet_card, mode):
    def answer(schema):
        return {**_defaults(schema), "deseq2_column": "skip", "gsea_sets": ["KEGG_2021_Human"]}

    r, _ = _call_with_form(sheet_card.id, answer, mode)
    p = r["data"]["answers"]["params"]
    assert "deseq2_column" not in p and "gsea_sets" not in p and p["genome"] == "mouse_m39"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_no_form_or_declined_falls_back_to_chat(bsr_file, sheet_card, mode):
    r, seen = _call_with_form(sheet_card.id, "no-form", mode)
    assert "schema" not in seen and r["ok"] and "answers" not in r["data"] and r["data"]["ask"]["rounds"]
    assert r["say"].startswith("Before I plan this")
    r, seen = _call_with_form(sheet_card.id, None, mode)
    assert "schema" in seen and "answers" not in r["data"]
    assert any("closed the choices form" in w for w in r["warnings"])


def test_form_plans_with_its_answers(bsr_file, sheet_card, fake):  # noqa: F811
    def answer(schema):
        return {**_defaults(schema), "deseq2_column": "condition", "deseq2_reference": "WT"}

    r, _ = _call_with_form(sheet_card.id, answer, "auto")
    a = r["data"]["answers"]
    p = run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=sheet_card.id,
        project=a["project"],
        params=a["params"],
        run_mode=a["run_mode"],
        questions_id=r["data"]["questions_id"],
    )
    assert p["ok"] and "plan_id" in p["data"], p


def test_name_groupings():
    assert questions.name_groupings(["S1", "S2", "S3", "S4"]) == []
    names = ["Pt1_ecto", "Pt1_euto", "Pt2_ecto", "Pt2_euto", "Pt3_ecto", "Pt3_euto"]
    found = questions.name_groupings(names)
    assert [g["sizes"] for g in found] == [{"ecto": 3, "euto": 3}, {"Pt1": 2, "Pt2": 2, "Pt3": 2}]
    assert found[0]["from"] == "part 2 of the names" and found[1]["part"] == 1
    assert questions.name_groupings(["WT_rep1", "WT_rep2", "KO_rep1", "KO_rep2"])[0]["sizes"] == {
        "KO": 2,
        "WT": 2,
    }


def test_sample_sheet_from_names_end_to_end(bsr_file, fake, tmp_path):  # noqa: F811
    d = tmp_path / "grid" / "lab" / "endo"
    (d / "fastq").mkdir(parents=True)
    names = ["Pt1_ecto", "Pt1_euto", "Pt2_ecto", "Pt2_euto", "Pt3_ecto", "Pt3_euto"]
    for s in names:
        for rd in ("R1", "R2"):
            (d / "fastq" / f"{s}_S1_L001_{rd}_001.fastq.gz").write_bytes(b"x")
    card = data.register(config.settings(), current_user(), d, {"name": "endo", "organism": "human"})
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)
    ask = _ask(r)
    q = _flat(ask)
    groups = q["groups"]["options"][0]
    assert groups["label"] == "ecto (3), euto (3)"
    cov = q["deseq2_covariates"]
    assert cov["multi_select"] and cov["options"][0]["value"] == []
    pt = next(o for o in cov["options"] if o["value"] == ["names_part1"])
    assert pt["label"] == "Pt1, Pt2, Pt3" and pt["adds"]["names_part1"]["Pt2_euto"] == "Pt2"
    # what Claude sends after the clicks: groups as picked, plus the covariate column it adds
    rows = {s: {**v, "names_part1": pt["adds"]["names_part1"][s]} for s, v in groups["value"].items()}
    out = run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=card.id,
        project="endo1",
        params={
            "genome": "human_g50",
            "deseq2_column": "condition",
            "deseq2_reference": "euto",
            "deseq2_covariates": ["names_part1"],
        },
        groups=rows,
        questions_id=r["data"]["questions_id"],
    )
    assert out["ok"], out
    sent = fake.calls[-1][1]["samples"]
    assert {x["sample"]: (x["condition"], x["names_part1"]) for x in sent}["Pt3_ecto"] == ("ecto", "Pt3")
    assert "  Also account for: names_part1\n" in out["say"]


def test_extras_one_multi_select_and_remembered(bsr_file, sheet_card, isolated):
    q = _flat(_ask(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)))
    ex = q["extras"]
    assert ex["multi_select"] and ex["header"] == "Extras"
    assert [o["value"] for o in ex["options"]] == [
        {},
        {"quantifiers": ["rsem"]},
        {"quantifiers": ["kallisto"]},
        {"fastqc_raw": True},
    ]
    assert ex["options"][0]["label"] == "None, the standard run (Recommended)"
    r, _ = answered(sheet_card, quantifiers=["rsem"])
    assert "  Extra quantifiers: rsem\n" in r["say"]
    run_submit(plan_id=r["data"]["plan_id"], confirmed=True)
    kept = json.loads((isolated["home"] / ".codespring" / "run-answers.json").read_text())["bsr/rnaseq"]
    assert kept["quantifiers"] == ["rsem"]
    ex = _flat(_ask(run_questions(pipeline="bsr/rnaseq", dataset_id=sheet_card.id)))["extras"]
    assert ex["options"][1]["label"] == "RSEM (your last run)"


def test_form_asks_optional_tools_as_ticks(bsr_file, sheet_card):
    def answer(schema):
        return {**_defaults(schema), "extras": ["RSEM", "Kallisto", "FastQC on untrimmed reads"]}

    r, seen = _call_with_form(sheet_card.id, answer, "auto")
    ex = seen["schema"]["properties"]["extras"]
    assert ex["type"] == "array" and ex["default"] == []
    assert "groups" not in seen["schema"]["properties"]
    p = r["data"]["answers"]["params"]
    assert p["quantifiers"] == ["rsem", "kallisto"] and p["fastqc_raw"] is True and "extras" not in p
    assert "- Extra quantifiers: rsem, kallisto" in r["say"]


def test_no_form_while_samples_need_grouping(bsr_file, fake, folder):  # noqa: F811
    card = data.register(config.settings(), current_user(), folder, {"name": "p", "organism": "mouse"})
    r, seen = _call_with_form(card.id, lambda schema: _defaults(schema), "auto")
    assert "schema" not in seen and "answers" not in r["data"]
    assert any(q["id"] == "groups" for rnd in r["data"]["ask"]["rounds"] for q in rnd)


def test_design_matrix_is_read_like_a_sample_sheet(bsr_file, fake, tmp_path):  # noqa: F811
    """A CodeSpringApp design matrix (BSR's guidance format) gives the groups to questions and plan alike."""
    d = tmp_path / "grid" / "lab" / "example"
    (d / "fastq").mkdir(parents=True)
    (d / "manifest").mkdir()
    lines = ["sample\ttreatment\tfilename"]
    for s in ("control1", "control2", "treated1", "treated2"):
        for rd in ("R1", "R2"):
            (d / "fastq" / f"{s}_{rd}_001.fastq.gz").write_bytes(b"x")
        lines.append(f"{s[:-1]}_{s[-1]}\t{s[:-1]}\t{s}_R1_001.fastq.gz,{s}_R2_001.fastq.gz")
    (d / "manifest" / "design_matrix.txt").write_text("\n".join(lines) + "\n")
    card = data.register(config.settings(), current_user(), d, {"name": "example", "organism": "mouse"})
    r = run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)
    assert r["data"]["group_columns"] == {"treatment": ["control", "treated"]}
    assert not any(q["id"] == "groups" for q in r["data"]["questions"])
    q = _flat(_ask(r))
    assert q["deseq2_column"]["options"][0]["label"] == "treatment (Recommended)"
    p = run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=card.id,
        project="ex1",
        params={"genome": "mouse_m39", "deseq2_column": "treatment", "deseq2_reference": "control"},
        questions_id=r["data"]["questions_id"],
    )
    assert p["ok"], p
    assert "samples from manifest/design_matrix.txt" in p["say"]
    row = next(x for x in fake.calls[-1][1]["samples"] if x["sample"] == "treated_2")
    assert row["treatment"] == "treated"
    assert row["fastq_1"] == str(d / "fastq" / "treated2_R1_001.fastq.gz")
    assert row["fastq_2"] == str(d / "fastq" / "treated2_R2_001.fastq.gz")
    # a file the design names but the dataset doesn't have: run_plan says which
    (d / "manifest" / "design_matrix.txt").write_text(
        "\n".join([*lines, "x_1\tcontrol\tmissing_R1.fastq.gz"]) + "\n"
    )
    bad = run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=card.id,
        project="ex2",
        params={"genome": "mouse_m39"},
        questions_id=run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)["data"]["questions_id"],
    )
    assert (
        bad["error"]["code"] == "INVALID_INPUT"
        and "'missing_R1.fastq.gz', which is not in the dataset" in bad["error"]["message"]
    )
