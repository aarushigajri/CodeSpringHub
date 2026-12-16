"""Inference (spec card E6): infer_models, and models run through the run_ tools."""

import copy

import pytest

from codespringhub.services import models
from codespringhub.tools.infer import infer_models
from codespringhub.tools.run import run_catalog, run_outputs, run_plan, run_questions, run_submit
from test_runs import GROUPS, RNASEQ, card, fake, folder  # noqa: F401 - shared fixtures

CARD = {
    "predicts": "Gene essentiality scores for each gene.",
    "intended_use": {
        "organisms": ["mouse"],
        "assays": ["bulk RNA-seq"],
        "cell_types": ["CD8 T cells"],
        "inputs": "FASTQ per sample.",
    },
    "training_data": "Synthetic screens.",
    "validation": "Held-out screens, AUROC 0.8.",
    "limits": "Not for tissues.",
    "citation": "Doe et al. 2026",
    "licence": "MIT",
    "approved_by": "BSR",
    "approved_on": "2026-12-16",
}


def model(id_, scope="bsr", card=CARD, organisms=("mouse",), task=("inference", "gene-essentiality")):
    m = copy.deepcopy(RNASEQ)
    m.update(
        id=id_,
        name=f"Model {id_}",
        version="2.0.0",
        scope=scope,
        task=list(task),
        model_card=copy.deepcopy(card),
    )
    m["model_card"]["intended_use"]["organisms"] = list(organisms)
    return m


@pytest.fixture
def with_models(fake):
    incomplete = copy.deepcopy(CARD)
    incomplete.pop("validation")
    for m in (
        model("bsr/ess"),
        model("bsr/ess-human", organisms=("human",)),
        model("labs/smith/celltype", scope="lab:smith", task=("inference", "cell-type-annotation")),
        model("bsr/half", card=incomplete),
        model("mine-model", scope="user:jdoe"),
    ):
        fake.pipes[m["id"]] = m
    return fake


def test_only_approved_complete_models_are_listed(with_models):
    r = infer_models()
    assert [m["id"] for m in r["data"]["models"]] == ["bsr/ess", "bsr/ess-human", "labs/smith/celltype"]
    assert r["data"]["models"][0] == {
        "id": "bsr/ess",
        "name": "Model bsr/ess",
        "version": "2.0.0",
        "task": ["gene-essentiality"],
        "organisms": ["mouse"],
        "intended_use": "Gene essentiality scores for each gene.",
    }
    assert [m["id"] for m in infer_models(task="cell-type-annotation")["data"]["models"]] == [
        "labs/smith/celltype"
    ]
    assert [m["id"] for m in infer_models(organism="human")["data"]["models"]] == ["bsr/ess-human"]


def test_no_models_says_so(fake):
    r = infer_models()
    assert r["data"]["total"] == 0 and "no approved models" in r["say"]


def test_full_card(with_models, monkeypatch):
    from codespringhub.services import references

    monkeypatch.setattr(references, "find", lambda cfg, organism=None, pipeline=None: [])
    r = infer_models(id="bsr/ess")
    card_ = r["data"]["card"]
    assert set(card_) == {
        "predicts",
        "intended_use",
        "training_data",
        "validation",
        "limits",
        "version",
        "citation",
        "licence",
        "approved_by",
        "approved_on",
    }
    assert card_["version"] == "2.0.0" and "genome" in r["data"]["params"]
    assert r["next"][0]["tool"] == "run_questions"
    for hidden in ("bsr/half", "mine-model", "bsr/rnaseq", "bsr/nope"):
        assert infer_models(id=hidden)["error"]["code"] == "NOT_FOUND", hidden


def test_models_not_in_run_catalog(with_models):
    ids = [p["id"] for p in run_catalog()["data"]["pipelines"]]
    assert "bsr/ess" not in ids and "bsr/rnaseq" in ids


def test_card_fields_complete():
    assert models.missing_fields({"model_card": CARD}) == []
    assert models.missing_fields({}) == list(models.CARD_FIELDS)
    bad = copy.deepcopy(CARD)
    bad["intended_use"]["assays"] = []
    assert models.missing_fields({"model_card": bad}) == ["intended_use.assays"]


def plan_model(card, model_id="bsr/ess"):
    qid = (run_questions(pipeline=model_id, dataset_id=card.id).get("data") or {}).get("questions_id")
    return run_plan(
        pipeline=model_id,
        dataset_id=card.id,
        project="pred1",
        params={"genome": "mouse_m39"},
        groups=GROUPS,
        questions_id=qid,
    )


def test_in_scope_run_is_labelled(with_models, card, isolated):
    r = plan_model(card)
    assert r["ok"], r
    assert r["data"]["model"] == {"out_of_scope": []}
    assert "Output: predictions" in r["say"] and "CD8 T cells" in r["say"]
    assert "outside the model" not in r["say"]
    run_submit(plan_id=r["data"]["plan_id"], confirmed=True)
    out = run_outputs(run_id="ess-pred1")
    assert out["say"].startswith("These are predictions from Model bsr/ess 2.0.0")
    assert all(o["prediction"] for o in out["data"]["outputs"])
    assert "Caution" not in out["say"]


def test_out_of_scope_warns_and_cautions(with_models, card):
    r = plan_model(card, "bsr/ess-human")
    assert r["ok"], r
    assert "outside the model's intended use: organism mouse" in r["say"]
    run_submit(plan_id=r["data"]["plan_id"], confirmed=True)
    out = run_outputs(run_id="ess-human-pred1")
    assert "Caution: the input was outside the model's intended use (organism mouse" in out["say"]


def test_unapproved_models_cannot_run(with_models, card):
    assert plan_model(card, "bsr/half")["error"]["code"] == "FORBIDDEN"
    assert plan_model(card, "mine-model")["error"]["code"] == "FORBIDDEN"


def test_plain_pipeline_outputs_are_not_labelled(fake, card):
    r = run_plan(
        pipeline="bsr/rnaseq",
        dataset_id=card.id,
        project="exp1",
        params={"genome": "mouse_m39"},
        groups=GROUPS,
        questions_id=run_questions(pipeline="bsr/rnaseq", dataset_id=card.id)["data"]["questions_id"],
    )
    run_submit(plan_id=r["data"]["plan_id"], confirmed=True)
    out = run_outputs(run_id="rnaseq-exp1")
    assert "prediction" not in out["say"] and "model" not in out["data"]
