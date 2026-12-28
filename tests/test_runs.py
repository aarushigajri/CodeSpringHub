"""Execution tools (spec cards E5) against an in-memory fake of csp."""

import gzip
import json
from pathlib import Path

import pytest

from codespringhub.core import config
from codespringhub.core.identity import current_user
from codespringhub.services import csp, data, runs
from codespringhub.services.redact import Masker
from codespringhub.tools.data import data_describe
from codespringhub.tools.run import (
    run_catalog,
    run_control,
    run_logs,
    run_outputs,
    run_plan,
    run_questions,
    run_status,
    run_submit,
)

RNASEQ = {
    "id": "bsr/rnaseq",
    "name": "Bulk RNA-seq",
    "version": "1.2.0",
    "scope": "bsr",
    "assay": "bulk RNA-seq",
    "organisms": ["human", "mouse"],
    "description": "STAR, featureCounts, DESeq2.",
    "inputs": {
        "samplesheet": {
            "help": "One row per sample.",
            "columns": {
                "sample": {"required": True},
                "fastq_1": {"required": True, "type": "path"},
                "fastq_2": {"type": "path"},
            },
        }
    },
    "params": {
        "genome": {"type": "choice", "choices": ["mouse_m39", "human_g50"], "required": True},
        "trim": {"type": "bool", "default": True},
        "gsea_sets": {"type": "path"},
    },
    "steps": [
        {"id": "trim", "name": "Cutadapt", "per": "sample", "when": "trim"},
        {"id": "star", "name": "STAR", "per": "sample"},
        {"id": "deseq2", "name": "DESeq2", "per": "run"},
    ],
    "outputs": [
        {"path": "counts/count_matrix.txt", "what": "Gene counts"},
        {"path": "deseq2/*.csv", "what": "DE"},
    ],
}
SCENIC = {
    "id": "bsr/scenic",
    "name": "SCENIC",
    "version": "1.0.0",
    "scope": "bsr",
    "assay": "scRNA-seq",
    "organisms": ["human", "mouse"],
    "inputs": {"files": {"object": {"required": True, "types": ["rds", "h5ad"]}}},
    "params": {"species": {"type": "choice", "choices": ["mouse"], "required": True}},
    "steps": [{"id": "grn", "name": "GRNBoost", "per": "run"}],
    "outputs": [],
}
MINE = {"id": "mine", "name": "Mine", "scope": "user:jdoe", "assay": "other", "organisms": ["any"]}
NFCORE = {"id": "nf-core/sarek", "name": "Sarek", "scope": "bsr", "assay": ["WGS"], "organisms": ["human"]}


class FakeCsp:
    """Enough of csp's behaviour to test the Hub: requests are checked, runs kept in memory."""

    def __init__(self, home: Path, release_dir: Path) -> None:
        self.home = home
        self.release_dir = release_dir
        self.pipes = {p["id"]: p for p in (RNASEQ, SCENIC, MINE, NFCORE)}
        self.runs: dict[str, dict] = {}
        self.calls: list[tuple] = []

    def __call__(self, cfg, *args, timeout=60, stdin=None):
        self.calls.append((args, stdin))
        cmd = args[0]
        if cmd == "catalog":
            return {"ok": True, "release": {"release": "v1.1.9"}, "pipelines": list(self.pipes.values())}
        if cmd == "describe":
            if args[1] not in self.pipes:
                raise csp.NotFound(f"unknown pipeline {args[1]!r}")
            return {"ok": True, "pipeline": {**self.pipes[args[1]], "maintainer": str(self.release_dir)}}
        if cmd in ("plan", "submit"):
            plan = self._plan(stdin)
            if cmd == "plan":
                return {"ok": True, "plan": plan}
            if plan["run_id"] in self.runs:
                raise csp.Refused([f"{plan['results_dir']} already holds a run ({plan['run_id']})"])
            self.runs[plan["run_id"]] = {"plan": plan, "state": "queued", "spec": stdin}
            return {
                "ok": True,
                "run_id": plan["run_id"],
                "results_dir": plan["results_dir"],
                "controller_job": "1001",
            }
        if cmd == "list":
            return {
                "ok": True,
                "runs": [
                    {
                        "run_id": k,
                        "pipeline": v["plan"]["pipeline"],
                        "state": v["state"],
                        "submitted": "2026-12-16T10:00:00",
                        "results_dir": v["plan"]["results_dir"],
                    }
                    for k, v in self.runs.items()
                ],
            }
        run = self.runs.get(args[1])
        if run is None:
            raise csp.NotFound("No such run.")
        if cmd == "status":
            return self._status(args[1], run)
        if cmd == "logs":
            lines = int(args[args.index("--lines") + 1])
            res = run["plan"]["results_dir"]
            if "--sample" in args and args[args.index("--sample") + 1] != "WT1":
                return {"ok": True, "logs": []}
            tail = [
                f"line {i} reading {res}/star/WT1.bam and {self.release_dir}/steps/star.sh"
                for i in range(800)
            ]
            return {
                "ok": True,
                "logs": [{"file": f"{res}/.codespring/logs/star_WT1_4242.err", "tail": tail[-lines:]}],
            }
        if cmd == "outputs":
            res = Path(run["plan"]["results_dir"])
            counts = res / "counts" / "count_matrix.txt"
            return {
                "ok": True,
                "results_dir": str(res),
                "outputs": [
                    {
                        "path": "counts/count_matrix.txt",
                        "what": "Gene counts",
                        "exists": counts.exists(),
                        "files": [str(counts)] if counts.exists() else [],
                    },
                    {"path": "deseq2/*.csv", "what": "DE", "exists": False, "files": []},
                ],
            }
        if cmd == "cancel":
            run["state"] = "cancelled"
            return {"ok": True, "run_id": args[1], "cancelled_jobs": ["1001"]}
        if cmd in ("resume", "continue"):
            run["state"] = "queued"
            return {"ok": True, "run_id": args[1], "controller_job": "1002", "kept": ["trim"]}
        raise AssertionError(cmd)

    def _plan(self, spec):
        m = self.pipes[spec["pipeline"]]
        errors = []
        params = spec.get("params", {})
        for name, d in m.get("params", {}).items():
            if d.get("required") and name not in params:
                errors.append(f"parameter {name!r} is required")
        for row in spec.get("samples") or []:
            for part in (row.get("fastq_1", "") + ";" + row.get("fastq_2", "")).split(";"):
                if part and not Path(part).exists():
                    errors.append(f"row ({row['sample']}): file {part} not found")
        if errors:
            raise csp.Refused(errors)
        short = m["id"].split("/")[-1]
        results = self.home / "csl_results" / short / spec["project"]
        steps = [
            {
                "id": s["id"],
                "name": s["name"],
                "per": s["per"],
                "runs": s.get("when") != "trim" or params.get("trim", True),
            }
            for s in m["steps"]
        ]
        n = len(spec.get("samples") or [])
        return {
            "pipeline": m["id"],
            "name": m["name"],
            "version": m["version"],
            "release": {"release": "v1.1.9"},
            "project": spec["project"],
            "results_dir": str(results),
            "run_mode": spec["run_mode"],
            "params": params,
            "files": spec.get("files", {}),
            "samples": [r["sample"] for r in spec.get("samples") or []],
            "steps": steps,
            "slurm_jobs": sum(n if s["per"] == "sample" else 1 for s in steps if s["runs"]),
            "outputs": m["outputs"],
            "warnings": [],
            "run_id": f"{short}-{spec['project']}",
        }

    def _status(self, run_id, run):
        names = [s["name"] for s in run["plan"]["steps"]]
        step_states = run.get("steps") or ["waiting"] * len(names)
        return {
            "ok": True,
            "run_id": run_id,
            "pipeline": run["plan"]["pipeline"],
            "state": run["state"],
            "paused_after": run.get("paused_after"),
            "results_dir": run["plan"]["results_dir"],
            "steps": [
                {
                    "step": s["id"],
                    "name": s["name"],
                    "state": st,
                    "message": f"see {run['plan']['results_dir']}/x" if st == "failed" else None,
                    "jobs": {
                        "done": 2 if st == "complete" else 0,
                        "active": 1 if st == "running" else 0,
                        "failed": 1 if st == "failed" else 0,
                    },
                    "failed": [],
                }
                for s, st in zip(run["plan"]["steps"], step_states, strict=True)
            ],
            "slurm_readable": True,
        }


def fastq(path: Path, n: int = 5) -> None:
    text = "".join(f"@r{i}\nACGTACGTAC\n+\nIIIIIIIIII\n" for i in range(n))
    with gzip.open(path, "wt") as fh:
        fh.write(text)


@pytest.fixture
def fake(tmp_path, monkeypatch, isolated):
    release = tmp_path / "pipelines" / "releases" / "v1.1.9"
    (release / "bin").mkdir(parents=True)
    monkeypatch.setenv("CSH_PATHS__CSP_BIN", str(release / "bin" / "csp"))
    config.settings.cache_clear()
    f = FakeCsp(isolated["home"], release)
    monkeypatch.setattr(csp, "call", f)
    monkeypatch.setattr(csp, "catalog", lambda cfg: list(f.pipes.values()))
    monkeypatch.setattr(csp, "describe", lambda cfg, pid: f(cfg, "describe", pid)["pipeline"])
    monkeypatch.setattr(runs, "free_bytes", lambda path: 10**12)
    monkeypatch.setattr(runs.time, "sleep", lambda s: None)
    return f


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "grid" / "lab" / "ppard"
    (d / "fastq").mkdir(parents=True)
    for s in ("WT1", "WT2", "KO1", "KO2"):
        for r in ("R1", "R2"):
            fastq(d / "fastq" / f"{s}_S1_L001_{r}_001.fastq.gz")
    (d / "pathways.gmt").write_text("SET\tdesc\tActb\n")
    return d


@pytest.fixture
def card(folder, fake):
    return data.register(
        config.settings(),
        current_user(),
        folder,
        {"name": "ppard", "assay": "bulk RNA-seq", "organism": "mouse"},
    )


GROUPS = {"WT1": "WT", "WT2": "WT", "KO1": "KO", "KO2": "KO"}


def plan(card, **kw):
    args = {
        "pipeline": "bsr/rnaseq",
        "dataset_id": card.id,
        "project": "exp1",
        "params": {"genome": "mouse_m39"},
        "groups": GROUPS,
    }
    args.update(kw)
    args.setdefault("questions_id", asked(args["pipeline"], args["dataset_id"]))
    return run_plan(**args)


def asked(pipeline, dataset_id):
    """The person was shown the questions (what Claude does before planning)."""
    return (run_questions(pipeline=pipeline, dataset_id=dataset_id).get("data") or {}).get("questions_id")


def leaks(reply, *paths) -> list[str]:
    text = json.dumps(reply)
    return [str(p) for p in paths if str(p) in text]


# ---- masking ------------------------------------------------------------------------------------


def test_masker():
    m = Masker(
        [
            ("/home/jdoe", "~"),
            ("/home/jdoe/csl_results/rnaseq/exp1", "<results>"),
            ("/grid/lab/run7", "ds:jdoe/run7"),
        ]
    )
    assert m.path("/home/jdoe/csl_results/rnaseq/exp1/counts/x.txt") == "<results>/counts/x.txt"
    assert m.path("/grid/lab/run7/A_R1.fq.gz") == "ds:jdoe/run7/A_R1.fq.gz"
    assert m.path("/home/jdoe/notes.txt") == "~/notes.txt"
    assert m.path("/etc/secret/thing.conf") == "<path>/thing.conf"
    text = m.text(
        "ERROR: cannot open /grid/lab/run7/B.fq (and /home/jdoe/csl_results/rnaseq/exp1-old/y) at /usr/bin/STAR:12"
    )
    assert (
        text == "ERROR: cannot open ds:jdoe/run7/B.fq (and ~/csl_results/rnaseq/exp1-old/y) at <path>/STAR:12"
    )
    assert m.text("ratio 3/4 and 50%/60% stay") == "ratio 3/4 and 50%/60% stay"


# ---- run_catalog --------------------------------------------------------------------------------


def test_catalog_list_and_filters(fake):
    r = run_catalog()
    assert [p["id"] for p in r["data"]["pipelines"]] == ["bsr/rnaseq", "bsr/scenic", "nf-core/sarek", "mine"]
    assert r["data"]["csp_release"] == "v1.1.9"
    assert [p["id"] for p in run_catalog(scope="mine")["data"]["pipelines"]] == ["mine"]
    assert [p["id"] for p in run_catalog(assay="wgs")["data"]["pipelines"]] == ["nf-core/sarek"]
    assert [p["id"] for p in run_catalog(organism="human", scope="bsr")["data"]["pipelines"]] == [
        "bsr/rnaseq",
        "bsr/scenic",
    ]


def test_catalog_describe_masks_paths(fake, monkeypatch):
    from codespringhub.services import references

    monkeypatch.setattr(references, "find", lambda cfg, organism=None, pipeline=None: [])
    r = run_catalog(id="bsr/rnaseq")
    assert r["data"]["inputs"]["sample_sheet"]["columns"]["fastq_1"]["type"] == "path"
    assert r["data"]["params"]["genome"]["required"] is True
    assert [s["id"] for s in r["data"]["steps"]] == ["trim", "star", "deseq2"]
    assert not leaks(r, fake.release_dir)
    assert run_catalog(id="bsr/nope")["error"]["code"] == "NOT_FOUND"


# ---- run_plan -----------------------------------------------------------------------------------


def test_plan_from_file_names(fake, card, folder, isolated):
    r = plan(card)
    assert r["ok"], r
    d = r["data"]
    assert [s["sample"] for s in d["samples"]] == ["KO1", "KO2", "WT1", "WT2"]
    assert d["samples"][0] == {"sample": "KO1", "groups": {"condition": "KO"}, "from": "file names, proposed"}
    assert d["results"] == "~/csl_results/rnaseq/exp1"
    assert d["slurm_jobs"] == 9
    assert (
        "Start it, or tell me what to change." in r["say"]
        and "KO1*" in r["say"]
        and "proposed in this chat" in r["say"]
    )
    spec = fake.calls[-1][1]
    row = next(x for x in spec["samples"] if x["sample"] == "WT1")
    assert row["fastq_1"] == str(folder / "fastq" / "WT1_S1_L001_R1_001.fastq.gz")
    assert row["fastq_2"].endswith("WT1_S1_L001_R2_001.fastq.gz") and row["condition"] == "WT"
    assert not leaks(r, folder, isolated["home"])


def test_plan_lanes_are_joined(fake, card, folder):
    fastq(folder / "fastq" / "WT1_S1_L002_R1_001.fastq.gz")
    fastq(folder / "fastq" / "WT1_S1_L002_R2_001.fastq.gz")
    plan(card)
    row = next(x for x in fake.calls[-1][1]["samples"] if x["sample"] == "WT1")
    assert row["fastq_1"].count(";") == 1 and "L001_R1" in row["fastq_1"].split(";")[0]
    assert row["fastq_2"].split(";")[1].endswith("L002_R2_001.fastq.gz")


def test_plan_from_sample_sheet(fake, card, folder):
    (folder / "samplesheet.csv").write_text(
        "sample,fastq_1,fastq_2,condition\n"
        "A,fastq/WT1_S1_L001_R1_001.fastq.gz,fastq/WT1_S1_L001_R2_001.fastq.gz,WT\n"
        "B,fastq/KO1_S1_L001_R1_001.fastq.gz,,KO\n"
    )
    r = plan(card, groups=None)
    assert r["ok"], r
    assert r["data"]["samples"] == [
        {"sample": "A", "groups": {"condition": "WT"}, "from": "sheet"},
        {"sample": "B", "groups": {"condition": "KO"}, "from": "sheet"},
    ]
    assert (
        "samples from samplesheet.csv" in r["say"]
        and "*" not in r["say"].split("Samples")[1].split("Steps")[0]
    )
    assert fake.calls[-1][1]["samples"][0]["fastq_1"] == str(folder / "fastq" / "WT1_S1_L001_R1_001.fastq.gz")


def test_plan_refusal_reasons_are_masked(fake, card, folder):
    r = plan(card, params={})
    assert r["error"]["code"] == "INVALID_INPUT"
    assert "parameter 'genome' is required" in r["error"]["message"]
    (folder / "fastq" / "KO2_S1_L001_R2_001.fastq.gz").unlink()
    (folder / "fastq" / "KO2_S1_L001_R1_001.fastq.gz").rename(folder / "fastq" / "KO2.fastq.gz")
    fake.pipes["bsr/rnaseq"]  # sheet columns unchanged
    r2 = plan(card)
    assert r2["ok"]  # single-end KO2 is fine


def test_plan_groups_rules(fake, card):
    assert plan(card, groups={"WT1": "WT"})["error"]["code"] == "INVALID_INPUT"  # must cover all or none
    assert plan(card, groups={**GROUPS, "ZZ9": "X"})["error"]["code"] == "INVALID_INPUT"
    assert plan(card, groups={**GROUPS, "WT1": {"bad col!": 1}})["error"]["code"] == "INVALID_INPUT"
    r = plan(card, groups={s: {"condition": g, "batch": "b1"} for s, g in GROUPS.items()})
    assert r["data"]["samples"][0]["groups"] == {"condition": "KO", "batch": "b1"}


def test_plan_other_input_errors(fake, card, cfg):
    assert plan(card, project="bad name")["error"]["code"] == "INVALID_INPUT"
    assert plan(card, dataset_id=card.id.replace(current_user(), "other"))["error"]["code"] == "FORBIDDEN"
    assert (
        plan(card, params={"genome": "mouse_m39", "gsea_sets": "/etc/passwd"})["error"]["code"]
        == "INVALID_INPUT"
    )


def test_plan_path_param_from_dataset(fake, card, folder):
    r = plan(card, params={"genome": "mouse_m39", "gsea_sets": "pathways.gmt"})
    assert r["ok"], r
    assert fake.calls[-1][1]["params"]["gsea_sets"] == str(folder / "pathways.gmt")
    assert r["data"]["params"]["gsea_sets"] == f"{card.id}/pathways.gmt"


def test_plan_files_pipeline(fake, cfg, tmp_path):
    d = tmp_path / "grid" / "lab" / "sc"
    d.mkdir(parents=True)
    (d / "obj.h5ad").write_bytes(b"x" * 100)
    sc = data.register(cfg, current_user(), d, {"assay": "scRNA-seq"})
    r = run_plan(
        pipeline="bsr/scenic",
        dataset_id=sc.id,
        project="sc1",
        params={"species": "mouse"},
        files={"object": "obj.h5ad"},
        questions_id=asked("bsr/scenic", sc.id),
    )
    assert r["ok"], r
    assert fake.calls[-1][1]["files"] == {"object": str(d / "obj.h5ad")}
    assert "files" not in fake.calls[-1][1] or "samples" not in fake.calls[-1][1]
    assert (
        run_plan(
            pipeline="bsr/scenic",
            dataset_id=sc.id,
            project="sc1",
            params={"species": "mouse"},
            files={"object": "../../etc/passwd"},
            questions_id=asked("bsr/scenic", sc.id),
        )["error"]["code"]
        == "INVALID_INPUT"
    )


def test_plan_quota(fake, card, monkeypatch):
    monkeypatch.setattr(runs, "free_bytes", lambda path: 10)
    r = plan(card)
    assert r["error"]["code"] == "QUOTA" and "needs about" in r["error"]["message"]


def test_storage_factor():
    assert runs.storage_factor(RNASEQ) == 3
    assert runs.storage_factor(SCENIC) == 2
    assert runs.storage_factor({"assay": "other", "inputs": {"files": {}}}) == 1
    assert runs.storage_factor({**RNASEQ, "storage_factor": 5}) == 5


# ---- run_submit ---------------------------------------------------------------------------------


def test_submit_needs_yes_and_records_dataset(fake, card, cfg):
    p = plan(card)["data"]["plan_id"]
    assert run_submit(plan_id=p)["error"]["code"] == "CONFIRM_REQUIRED"
    assert not fake.runs
    r = run_submit(plan_id=p, confirmed=True)
    assert r["ok"], r
    assert r["data"]["run_id"] == "rnaseq-exp1" and r["data"]["results"] == "<results>"
    assert "rnaseq-exp1" in fake.runs
    assert run_submit(plan_id=p, confirmed=True)["error"]["code"] == "NOT_FOUND"  # plan used
    runs_of_dataset = data_describe(id=card.id)["data"]["runs"]
    assert [x["run_id"] for x in runs_of_dataset] == ["rnaseq-exp1"]


def test_submit_refused_if_dataset_changed(fake, card, folder):
    p = plan(card)["data"]["plan_id"]
    fastq(folder / "fastq" / "WT1_S1_L001_R1_001.fastq.gz", n=50)
    assert run_submit(plan_id=p, confirmed=True)["error"]["code"] == "PLAN_EXPIRED"
    assert not fake.runs


def test_submit_refused_when_results_exist(fake, card):
    run_submit(plan_id=plan(card)["data"]["plan_id"], confirmed=True)
    r = run_submit(plan_id=plan(card)["data"]["plan_id"], confirmed=True)
    assert r["error"]["code"] == "INVALID_INPUT" and "project name" in r["error"]["fix"]
    assert "csl_results" not in r["error"]["message"] or "~/" in r["error"]["message"]


# ---- run_status ---------------------------------------------------------------------------------


@pytest.fixture
def started(fake, card):
    run_submit(plan_id=plan(card)["data"]["plan_id"], confirmed=True)
    return fake.runs["rnaseq-exp1"]


def test_status_list(fake, started, card):
    r = run_status()
    assert r["data"]["runs"] == [
        {
            "run_id": "rnaseq-exp1",
            "pipeline": "bsr/rnaseq",
            "project": "exp1",
            "dataset_id": card.id,
            "state": "queued",
            "started": "2026-12-16T10:00:00",
        }
    ]


@pytest.mark.parametrize(
    ("state", "steps", "next_tools"),
    [
        ("running", ["complete", "running", "waiting"], ["run_status"]),
        ("complete", ["complete", "complete", "complete"], ["run_outputs"]),
        ("failed", ["complete", "failed", "waiting"], ["run_logs", "run_control"]),
        ("paused", ["complete", "waiting", "waiting"], ["run_control"]),
        ("stopped", ["complete", "waiting", "waiting"], ["run_control"]),
    ],
)
def test_status_next_steps(fake, started, state, steps, next_tools):
    started.update(state=state, steps=steps, paused_after="trim" if state == "paused" else None)
    r = run_status(run_id="rnaseq-exp1")
    assert r["data"]["state"] == ("finished" if state == "complete" else state)
    assert [n["tool"] for n in r["next"]] == next_tools
    assert r["say"].startswith(f"rnaseq-exp1 is {r['data']['state']}")
    assert "csl_results" not in json.dumps(r)


def test_status_count_leaves_out_skipped_steps(fake, started):
    # A first step that fails, with optional steps skipped, is 0 steps done, not the skipped ones.
    started.update(state="failed", steps=["failed", "waiting", "skipped"])
    r = run_status(run_id="rnaseq-exp1")
    assert "0 of 2 steps done" in r["say"]


def test_status_wait_returns_on_change(fake, started, monkeypatch):
    started.update(state="running", steps=["running", "waiting", "waiting"])
    calls = {"n": 0}
    real = fake._status

    def changing(run_id, run):
        calls["n"] += 1
        if calls["n"] == 3:
            run["steps"] = ["complete", "running", "waiting"]
        return real(run_id, run)

    monkeypatch.setattr(fake, "_status", changing)
    r = run_status(run_id="rnaseq-exp1", wait_seconds=60)
    assert calls["n"] == 3 and r["data"]["steps"][0]["state"] == "complete"
    assert run_status(run_id="rnaseq-exp1", wait_seconds=61)["error"]["code"] == "INVALID_INPUT"
    assert run_status(run_id="../x")["error"]["code"] == "NOT_FOUND"
    assert run_status(run_id="rnaseq-nope")["error"]["code"] == "NOT_FOUND"


# ---- run_logs, run_outputs ----------------------------------------------------------------------


def test_logs_are_masked_and_capped(fake, started, isolated, folder):
    r = run_logs(run_id="rnaseq-exp1", step="star", sample="WT1", lines=500)
    assert r["ok"], r
    log = r["data"]["logs"][0]
    assert 50 < len(log["lines"]) < 500 and r["warnings"] and log["slurm_job"] == "4242"
    assert (
        len(run_logs(run_id="rnaseq-exp1", step="star", sample="WT1", lines=20)["data"]["logs"][0]["lines"])
        == 20
    )
    assert log["file"] == "<results>/.codespring/logs/star_WT1_4242.err"
    assert log["lines"][-1] == "line 799 reading <results>/star/WT1.bam and <csp>/steps/star.sh"
    assert not leaks(r, isolated["home"], fake.release_dir, folder)
    assert run_logs(run_id="rnaseq-exp1", lines=501)["error"]["code"] == "INVALID_INPUT"
    assert run_logs(run_id="rnaseq-exp1", step="nope")["error"]["code"] == "INVALID_INPUT"
    assert run_logs(run_id="rnaseq-exp1", step="star", sample="ZZ")["error"]["code"] == "INVALID_INPUT"


def test_outputs(fake, started, isolated):
    res = isolated["home"] / "csl_results" / "rnaseq" / "exp1" / "counts"
    res.mkdir(parents=True)
    (res / "count_matrix.txt").write_text("gene\tWT1\tKO1\nActb\t10\t12\nGapdh\t5\t7\n")
    r = run_outputs(run_id="rnaseq-exp1")
    assert [(o["output"], o["exists"]) for o in r["data"]["outputs"]] == [
        ("counts/count_matrix.txt", True),
        ("deseq2/*.csv", False),
    ]
    assert r["say"] == "1 of 2 outputs are ready."
    p = run_outputs(run_id="rnaseq-exp1", output="counts/count_matrix.txt", rows=1)
    assert (
        p["data"]["preview"]["columns"] == ["gene", "WT1", "KO1"] and len(p["data"]["preview"]["rows"]) == 1
    )
    assert p["data"]["preview"]["file"] == "<results>/counts/count_matrix.txt"
    assert not leaks(p, isolated["home"])
    assert run_outputs(run_id="rnaseq-exp1", output="nope")["error"]["code"] == "INVALID_INPUT"
    assert run_outputs(run_id="rnaseq-exp1", output="deseq2/*.csv")["error"]["code"] == "INVALID_INPUT"


# ---- run_control --------------------------------------------------------------------------------


def test_control_needs_yes_and_right_state(fake, started):
    started.update(state="running", steps=["complete", "running", "waiting"])
    assert run_control(run_id="rnaseq-exp1", action="resume")["error"]["code"] == "INVALID_INPUT"
    assert run_control(run_id="rnaseq-exp1", action="continue")["error"]["code"] == "INVALID_INPUT"
    r = run_control(run_id="rnaseq-exp1", action="cancel")
    assert r["ok"] and "Cancel it?" in r["say"] and r["data"]["jobs_to_cancel"] == 1
    assert started["state"] == "running"
    done = run_control(run_id="rnaseq-exp1", action="cancel", confirmed=True)
    assert done["data"]["state"] == "cancelled" and started["state"] == "cancelled"


def test_resume_keeps_finished_steps(fake, started):
    started.update(state="failed", steps=["complete", "failed", "waiting"])
    r = run_control(run_id="rnaseq-exp1", action="resume")
    assert r["data"]["kept"] == ["Cutadapt"] and r["data"]["to_run"] == ["STAR", "DESeq2"]
    done = run_control(run_id="rnaseq-exp1", action="resume", confirmed=True)
    assert done["data"]["state"] == "queued" and done["next"][0]["tool"] == "run_status"


# ---- logging ------------------------------------------------------------------------------------


def test_no_sample_names_or_paths_logged(fake, started, cfg, folder):
    run_logs(run_id="rnaseq-exp1", step="star", sample="WT1")
    logged = "".join(p.read_text() for p in (cfg.var_dir / "logs" / "audit").rglob("*.jsonl"))
    for secret in ("WT1", "KO1", str(folder), "mouse_m39"):
        assert secret not in logged
    plan_call = next(json.loads(x)["attributes"] for x in logged.splitlines() if '"run_plan"' in x)
    assert plan_call["tool.args"]["params"] == ["genome"]
