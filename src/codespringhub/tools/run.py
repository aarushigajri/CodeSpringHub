"""Execution tools (spec cards E5): run_catalog, run_questions, run_plan, run_submit, run_status,
run_outputs, run_logs, run_control.

Planning is two-way: run_questions gives the person a few choices (project name, genome, what to
compare...) with suggested answers; run_plan only plans once they have been asked, and shows their
choices apart from BSR's defaults so they can change any of them.

All work goes through csp under the person's own account. Paths never reach Claude: they are
swapped for labels (<results>, ds:<user>/<name>, ~, <csp>). Sample names and log text are never
logged (G3).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve

from ..core import plans
from ..core.config import settings
from ..core.envelope import NextStep, ok
from ..core.errors import HubError, InvalidInput, PlanExpired
from ..core.identity import current_user
from ..services import csp, data, models, questions, runs
from .registry import REGISTRY, hub_tool

NEXT_BY_STATE: dict[str, list[NextStep]] = {
    "queued": [{"tool": "run_status", "why": "check again with wait_seconds=45"}],
    "running": [{"tool": "run_status", "why": "check again with wait_seconds=45"}],
    "finished": [{"tool": "run_outputs", "why": "see what the run produced"}],
    "failed": [
        {"tool": "run_logs", "why": "read the failed step's log"},
        {"tool": "run_control", "why": "action=resume once the cause is fixed"},
    ],
    "stopped": [{"tool": "run_control", "why": "action=resume to restart it; finished work is kept"}],
    "cancelled": [{"tool": "run_control", "why": "action=resume if they want it back"}],
    "paused": [{"tool": "run_control", "why": "action=continue to run the next step"}],
}


@hub_tool(
    category="run",
    purpose="List the pipelines the person can use (BSR's first), or describe one: inputs, parameters, steps, outputs, references.",
    use_when="before proposing any analysis, or to check a pipeline's parameters before run_plan.",
    not_for="runs (run_status).",
    example='run_catalog(assay="bulk RNA-seq") or run_catalog(id="bsr/rnaseq")',
    log_args=("id", "assay", "organism", "scope"),
)
def run_catalog(
    id: str | None = None,
    assay: str | None = None,
    organism: str | None = None,
    scope: Literal["bsr", "nf-core", "lab", "mine"] | None = None,
) -> dict[str, Any]:
    cfg = settings()
    nxt: list[NextStep] = [
        {"tool": "run_questions", "why": "ask the person's choices for the chosen pipeline and dataset"}
    ]
    if id:
        return ok(runs.describe(cfg, id), next=nxt, refs=[id])
    out = runs.catalog(cfg, assay, organism, scope)
    warnings = [] if out["pipelines"] else ["No pipeline matches those filters."]
    return ok(out, next=nxt, refs=[p["id"] for p in out["pipelines"]], warnings=warnings)


def plan_name(built: runs.Built) -> str | None:
    name = built.pipeline.get("name")
    return str(name) if name else None


def _choices(
    built: runs.Built,
    plan: dict[str, Any],
    labels: dict[str, str],
    given: dict[str, Any],
    worded: dict[str, tuple[Any, str]],
) -> tuple[list[str], list[str], list[str]]:
    """(the person's choices, other settings given, BSR defaults left as they are) for the preview."""
    mask = built.masker
    params = plan.get("params") or {}
    mine = [f"  {labels.get('project', 'Project')}: {plan['project']}"]
    for qid, label in labels.items():
        if qid in ("project", "run_mode"):
            continue
        if qid in given:
            value = params.get(qid, given[qid])
            said = worded[qid][1] if qid in worded and worded[qid][0] == value else None
            mine.append(f"  {label}: {said or questions.show(mask.any(value))}")
    if "run_mode" in labels:
        mine.append(f"  {labels['run_mode']}: {questions.show(plan['run_mode'])}")
    other = [f"{k}={mask.any(v)}" for k, v in params.items() if k in given and k not in labels]
    decl = built.pipeline.get("params") or {}
    defaults = [
        f"{k}={questions.show(mask.any(d['default']))}"
        for k, d in decl.items()
        if k not in given and isinstance(d, dict) and "default" in d
    ]
    return mine, other, defaults


def _preview(
    built: runs.Built,
    plan: dict[str, Any],
    store: dict[str, Any],
    card: data.Card | None,
    labels: dict[str, str],
    given: dict[str, Any],
    worded: dict[str, tuple[Any, str]],
) -> str:
    mask = built.masker
    mine, other, defaults = _choices(built, plan, labels, given, worded)
    lines = [
        f"Pipeline: {plan.get('name')} ({plan['pipeline']} {plan.get('version')}, csp {(plan.get('release') or {}).get('release')})",
        f"Dataset: {card.id if card else '(none)'}"
        + (f", samples from {built.sheet}" if built.sheet else ""),
        "Your choices:",
        *mine,
    ]
    if "run_mode" not in labels:
        lines.append(f"  Mode: {questions.show(plan['run_mode'])}")
    if built.samples:
        proposed = any("proposed" in s["from"] for s in built.samples)
        lines.append(
            f"Samples ({len(built.samples)}):"
            + (" (* = proposed in this chat, please check)" if proposed else "")
        )
        for s in built.samples[:60]:
            groups = ", ".join(f"{k}={v}" for k, v in s["groups"].items())
            star = "*" if "proposed" in s["from"] else ""
            lines.append(f"  - {s['sample']}{star}" + (f": {groups}" if groups else ""))
        if len(built.samples) > 60:
            lines.append(f"  - ... and {len(built.samples) - 60} more")
    if plan.get("files"):
        lines.append("Files: " + ", ".join(f"{k}={mask.path(v)}" for k, v in plan["files"].items()))
    if other:
        lines.append("Other settings: " + ", ".join(other))
    if defaults:
        lines.append("BSR defaults (unchanged): " + ", ".join(defaults))
    run_steps = [s["name"] for s in plan["steps"] if s["runs"]]
    skipped = [s["name"] for s in plan["steps"] if not s["runs"]]
    lines.append("Steps: " + ", ".join(run_steps) + (f" (skipped: {', '.join(skipped)})" if skipped else ""))
    lines.append(f"Slurm jobs: about {plan['slurm_jobs']}, under your own account")
    lines.append(f"Results: {mask.path(plan['results_dir'])}")
    lines.append(
        f"Storage: needs about {store['needed_estimate']} (input {store['input']} x {store['factor']}); {store['free']} free"
    )
    return "\n".join(lines)


def _ask(
    cfg: Any, user: str, pipeline: str, dataset_id: str | None, card: data.Card | None
) -> dict[str, Any]:
    m = csp.describe(cfg, pipeline)
    if models.is_model(m):
        models.check_for_run(m)
    qs = questions.build(cfg, user, m, card)
    token = plans.create(cfg, user, "run_questions", {"pipeline": pipeline, "dataset_id": dataset_id}, "")
    qs["questions_id"] = token.id
    qs["ask"] = questions.picker(qs)
    return ok(
        qs,
        say=questions.say(qs),
        next=[
            {
                "tool": "run_plan",
                "why": "after the person answers (or says yes to the suggestions): "
                f"run_plan(..., questions_id={token.id!r}) with their answers. Don't plan before they reply. "
                "Ask with clickable choices if you can (data.ask.how).",
            }
        ],
        refs=[r for r in (pipeline, dataset_id, *qs["see"]) if r],
    )


def _form(pipeline: str, dataset_id: str | None, ctx: Context) -> Any:
    """Ask in a form the chat app draws itself (MCP elicitation), when the app can show one.

    Returns None (no form) when the app didn't declare form elicitation or anything goes wrong, so
    run_questions falls back to asking in the chat.
    """
    try:
        caps = ctx.client_capabilities
        el = caps.elicitation if caps is not None else None
        if el is None or (el.form is None and el.url is not None):
            return None
        cfg = settings()
        user = current_user()
        card = data.get(cfg, user, dataset_id) if dataset_id else None
        m = csp.describe(cfg, pipeline)
        qs = questions.build(cfg, user, m, card)
        if not questions.form_fits(qs):
            return None  # the samples need grouping first: asked in clickable rounds in the chat
        return Elicit(questions.FORM_MESSAGE.format(pipeline=pipeline), questions.form_model(qs))
    except Exception:  # noqa: BLE001 - a form is a nicety; the chat questions still work
        return None


@hub_tool(
    category="run",
    purpose="The choices to ask the person before planning a run (project name, genome, what to compare, "
    "extras, run mode), each with a suggested answer and where it came from. Changes nothing.",
    use_when="once the pipeline and dataset are known, before run_plan. If the chat app can show forms, "
    "the person answers in one here and the reply has data.answers: plan with them. Otherwise ask with "
    "clickable choices (data.ask) if your chat has a multiple-choice tool, else show `say`; wait.",
    not_for="planning the run itself (run_plan, with the questions_id and the answers).",
    example='run_questions(pipeline="bsr/rnaseq", dataset_id="ds:jdoe/ppard-cd8")',
    log_args=("pipeline", "dataset_id"),
)
def run_questions(
    pipeline: str,
    dataset_id: str | None = None,
    form: Annotated[ElicitationResult[Any], Resolve(_form)] = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    card = data.get(cfg, user, dataset_id) if dataset_id else None
    reply = _ask(cfg, user, pipeline, dataset_id, card)
    if not reply.get("ok"):
        return reply
    content = form.data if isinstance(form, AcceptedElicitation) else None
    if content is not None:
        return _answered(reply, content.model_dump() if hasattr(content, "model_dump") else dict(content))
    if form is not None and getattr(form, "action", None) in ("decline", "cancel"):
        reply.setdefault("warnings", []).append(
            "The person closed the choices form without answering. Ask them in the chat instead."
        )
    return reply


def _answered(reply: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    """The person answered in the form the chat app drew: hand Claude their answers for run_plan."""
    qs = reply["data"]
    answers = questions.form_answers(qs, content)
    qs["answers"] = answers
    qs["answered_in_form"] = True
    reply["say"] = questions.say_answers(qs, answers)
    reply["next"] = [
        {
            "tool": "run_plan",
            "why": "the person already chose in the form, so don't ask again: "
            f"run_plan(pipeline, dataset_id, project={answers['project']!r}, params=data.answers.params, "
            f"run_mode={answers['run_mode']!r}, questions_id={qs['questions_id']!r}) and show the plan. "
            "If they left something needed blank, ask only that.",
        }
    ]
    return reply


def _asked(cfg: Any, user: str, questions_id: str | None, pipeline: str, dataset_id: str | None) -> bool:
    """True if the person was shown this pipeline's questions for this dataset (in the last 2 hours)."""
    if not questions_id:
        return False
    try:
        token = plans.load(cfg, user, questions_id, "run_questions", True)
    except HubError:
        return False
    return token.payload == {"pipeline": pipeline, "dataset_id": dataset_id}


@hub_tool(
    category="run",
    purpose="Plan a run with the person's answers and show exactly what would happen (their choices, "
    "BSR's defaults, samples, steps, jobs, storage). Changes nothing.",
    use_when="after run_questions, once the person has answered. Again after any change they ask for. "
    "Always before run_submit.",
    not_for="starting the run (run_submit, after a yes).",
    example='run_plan(pipeline="bsr/rnaseq", dataset_id="ds:jdoe/ppard-cd8", project="ppard1", '
    'params={"genome": "mouse_m39", "deseq2_column": "condition", "deseq2_reference": "WT"}, '
    'questions_id="plan_...")',
    log_args=("pipeline", "dataset_id", "run_mode", "params:keys"),
)
def run_plan(
    pipeline: str,
    dataset_id: str | None,
    project: str | None = None,
    params: dict[str, Any] | None = None,
    groups: dict[str, Any] | None = None,
    files: dict[str, str] | None = None,
    run_mode: Literal["all", "step"] = "all",
    questions_id: str | None = None,
) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    card = data.get(cfg, user, dataset_id) if dataset_id else None
    if not project or not _asked(cfg, user, questions_id, pipeline, dataset_id):
        # Not asked yet: the person chooses first.
        reply = _ask(cfg, user, pipeline, dataset_id, card)
        reply["data"]["needs_answers"] = True
        reply.setdefault("warnings", []).append("Ask the person these first; no plan was made.")
        return reply
    built = runs.build(cfg, user, pipeline, card, project, params or {}, groups, files, run_mode)
    is_model = models.is_model(built.pipeline)
    outside: list[str] = []
    if is_model:
        models.check_for_run(built.pipeline)
        outside = models.out_of_scope(built.pipeline, card)
    plan = runs.csp_plan(cfg, built.spec, built.masker)
    results_dir = Path(plan["results_dir"])
    store = runs.storage(built.pipeline, built.inputs, results_dir)
    warnings = built.warnings + [built.masker.text(w) for w in plan.get("warnings", [])]
    if store["free_bytes"] - store["needed_bytes"] < runs.STORAGE_MARGIN * store["free_bytes"]:
        warnings.append("This run would use most of the free space where results go.")
    if outside:
        warnings.append(
            "This dataset is outside the model's intended use: "
            + "; ".join(outside)
            + ". Its predictions may not be reliable here; BSR can talk it through with you."
        )
    stored = plans.create(
        cfg,
        user,
        "run_submit",
        {
            "spec": built.spec,
            "dataset_id": dataset_id,
            "proposed": any("proposed" in s["from"] for s in built.samples),
            "model": (
                {"name": plan_name(built), "version": built.pipeline.get("version"), "out_of_scope": outside}
                if is_model
                else None
            ),
        },
        runs.fingerprint(built, card),
    )
    labels = questions.labels(cfg, built.pipeline)
    preview = _preview(built, plan, store, card, labels, params or {}, questions.worded(cfg, built.pipeline))
    if is_model:
        use = built.pipeline["model_card"]["intended_use"]
        preview += "\nOutput: predictions, labelled with the model and its version"
        if use.get("cell_types"):
            preview += (
                f"\nModel is meant for: {', '.join(map(str, use['cell_types']))} (please check this fits)"
            )
    if warnings:
        preview += "\n\nPlease note:\n" + "\n".join(f"- {w}" for w in warnings)
    preview += "\n\nStart it, or tell me what to change."
    out = {
        "plan_id": stored.id,
        "expires_at": stored.expires_at,
        "pipeline": {"id": plan["pipeline"], "name": plan.get("name"), "version": plan.get("version")},
        "csp_release": (plan.get("release") or {}).get("release"),
        "samples": built.samples,
        "params": built.masker.any(plan.get("params")),
        "steps": plan["steps"],
        "slurm_jobs": plan["slurm_jobs"],
        "results": built.masker.path(plan["results_dir"]),
        "run_id": plan["run_id"],
        "storage": {k: v for k, v in store.items() if not k.endswith("_bytes")},
        "warnings": warnings,
        "model": {"out_of_scope": outside} if is_model else None,
    }
    return ok(
        out,
        say=preview,
        next=[
            {
                "tool": "run_submit",
                "why": "only after the person says yes: run_submit(plan_id=..., confirmed=true)",
            },
            {
                "tool": "run_plan",
                "why": "if they want a change: plan again with the same questions_id and show the new plan",
            },
        ],
        refs=[r for r in (pipeline, dataset_id) if r],
    )


@hub_tool(
    category="run",
    purpose="Start a run from a plan the person has said yes to. Runs under their own Slurm account.",
    use_when="only after the person says yes to a run_plan preview in this chat.",
    not_for="planning (run_plan) or restarting a run (run_control).",
    example='run_submit(plan_id="plan_...", confirmed=true)',
    log_args=("plan_id", "confirmed"),
    read_only=False,
)
def run_submit(plan_id: str, confirmed: bool = False) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    plan = plans.load(cfg, user, plan_id, "run_submit", confirmed)
    spec = plan.payload["spec"]
    dataset_id = plan.payload.get("dataset_id")
    card = data.get(cfg, user, dataset_id) if dataset_id else None
    # Re-check: the dataset, its files and the request must be what the person saw.
    m = csp.describe(cfg, spec["pipeline"])
    mask = runs.masker(cfg, *([(str(card.location), card.id)] if card else []))
    rebuilt = runs.Built(spec=spec, pipeline=m, samples=[], sheet=None, masker=mask)
    rebuilt.inputs = _inputs_of(spec, m)
    plans.check_unchanged(plan, runs.fingerprint(rebuilt, card))
    checked = runs.csp_plan(cfg, spec, mask)
    runs.storage(m, rebuilt.inputs, Path(checked["results_dir"]))
    try:
        out = csp.call(cfg, "submit", "-", stdin=spec, timeout=120)
    except csp.Refused as e:
        reasons = "; ".join(mask.text(x) for x in e.errors)
        fix = (
            "Plan again with another project name, or resume the earlier run with run_control."
            if "already" in reasons
            else None
        )
        raise InvalidInput(reasons, fix) from None
    plans.used(cfg, plan)
    questions.remember(cfg, user, m, spec)
    started = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    runs.record(
        cfg,
        user,
        out["run_id"],
        {
            "run_id": out["run_id"],
            "pipeline": spec["pipeline"],
            "project": spec["project"],
            "dataset_id": dataset_id,
            "submitted": started,
            "groups_proposed": plan.payload.get("proposed", False),
            "model": plan.payload.get("model"),
        },
    )
    mask.add(out["results_dir"], "<results>")
    say = (
        f"Started {out['run_id']} (controller job {out.get('controller_job')}). "
        "I can check on it any time; it also appears in CodeSpringApp."
    )
    return ok(
        {"run_id": out["run_id"], "state": "queued", "results": "<results>", "started": started},
        say=say,
        next=[{"tool": "run_status", "why": f"run_status(run_id={out['run_id']!r}, wait_seconds=45)"}],
        refs=[out["run_id"]],
    )


def _inputs_of(spec: dict[str, Any], m: dict[str, Any]) -> list[Path]:
    cols = ((m.get("inputs") or {}).get("samplesheet") or {}).get("columns") or {}
    paths = [c for c, d in cols.items() if (d or {}).get("type") == "path"]
    out = [
        Path(p) for r in spec.get("samples") or [] for c in paths for p in str(r.get(c) or "").split(";") if p
    ]
    out += [Path(v) for v in (spec.get("files") or {}).values()]
    decl = m.get("params") or {}
    out += [
        Path(str(v))
        for k, v in (spec.get("params") or {}).items()
        if decl.get(k, {}).get("type") == "path" and v
    ]
    return out


@hub_tool(
    category="run",
    purpose="Show one run's progress (each step, Slurm jobs, elapsed time, what to do next), or list all the person's runs.",
    use_when='after submitting, or "how are my runs doing?". wait_seconds waits for a change before answering.',
    not_for="log text (run_logs).",
    example='run_status(run_id="rnaseq-ppard1", wait_seconds=45)',
    log_args=("run_id", "wait_seconds"),
)
def run_status(run_id: str | None = None, wait_seconds: int = 0) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    if not 0 <= wait_seconds <= 60:
        raise InvalidInput("wait_seconds must be between 0 and 60.")
    recs = runs.records(cfg, user)
    if not run_id:
        listing = csp.call(cfg, "list").get("runs", [])
        rows = [
            {
                "run_id": r["run_id"],
                "pipeline": r["pipeline"],
                "project": (recs.get(r["run_id"]) or {}).get("project"),
                "dataset_id": (recs.get(r["run_id"]) or {}).get("dataset_id"),
                "state": runs.state_name(r["state"]),
                "started": r.get("submitted"),
            }
            for r in listing
        ]
        say = None if rows else "You have no runs yet."
        return ok({"runs": rows, "total": len(rows)}, say=say, refs=[r["run_id"] for r in rows])

    st = runs.status(cfg, run_id, wait_seconds)
    mask = runs.run_masker(cfg, user, run_id, st.get("results_dir"))
    state = runs.state_name(st["state"])
    steps = [
        {
            "step": s["step"],
            "name": s["name"],
            "state": s["state"],
            "message": mask.text(s["message"]) if s.get("message") else None,
            "jobs_done": s["jobs"]["done"],
            "jobs_running": s["jobs"]["active"],
            "jobs_failed": s["jobs"]["failed"],
        }
        for s in st.get("steps", [])
    ]
    jobs = {k: sum(s[f"jobs_{k}"] for s in steps) for k in ("done", "running", "failed")}
    rec = recs.get(run_id) or {}
    started = rec.get("submitted")
    # Skipped steps never run: leave them out of both counts, so "0 of 7" is not reported as "4 of 11".
    run_steps = [s for s in steps if s["state"] != "skipped"]
    done_steps = sum(1 for s in run_steps if s["state"] == "complete")
    current = next((s["name"] for s in steps if s["state"] in ("running", "failed")), None)
    line = f"{run_id} is {state}: {done_steps} of {len(run_steps)} steps done"
    if current:
        line += f", {current} {'failed' if state == 'failed' else 'in progress'}"
    if st.get("paused_after"):
        line += f" (paused after {st['paused_after']})"
    out = {
        "run_id": run_id,
        "pipeline": st.get("pipeline"),
        "dataset_id": rec.get("dataset_id"),
        "state": state,
        "steps": steps,
        "jobs": jobs,
        "started": started,
        "elapsed": runs.elapsed(started),
        "slurm_readable": st.get("slurm_readable", True),
    }
    warnings = (
        []
        if st.get("slurm_readable", True)
        else ["Couldn't read the Slurm queue just now; job counts may be stale."]
    )
    return ok(out, say=line + ".", next=NEXT_BY_STATE.get(state, []), refs=[run_id], warnings=warnings)


@hub_tool(
    category="run",
    purpose="Show what a run produced: each declared output, whether it exists, and its size; or preview one small table or text output.",
    use_when="a run has finished, or to see partial results.",
    not_for="opening the Results Explorer (hub_open).",
    example='run_outputs(run_id="rnaseq-ppard1", output="deseq2/results.csv", rows=10)',
    log_args=("run_id", "output", "rows"),
)
def run_outputs(run_id: str, output: str | None = None, rows: int = 10) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    runs.check_run_id(run_id)
    out = csp.call(cfg, "outputs", run_id)
    mask = runs.run_masker(cfg, user, run_id, out.get("results_dir"))
    items = []
    for o in out.get("outputs", []):
        files = [Path(f) for f in o.get("files", [])]
        size = 0
        for f in files:
            try:
                size += f.stat().st_size if f.is_file() else 0
            except OSError:
                continue
        items.append(
            {
                "output": o["path"],
                "what": o.get("what"),
                "location": f"<results>/{o['path']}",
                "exists": bool(o.get("exists")),
                "files": len(files),
                "size": data.human(size),
            }
        )
    result: dict[str, Any] = {"run_id": run_id, "outputs": items}
    if output:
        match = next((o for o in out.get("outputs", []) if o["path"] == output), None)
        if match is None:
            raise InvalidInput(f"Unknown output {output!r}.", "Use one of the outputs listed by run_outputs.")
        if not match.get("files"):
            raise InvalidInput(f"{output!r} doesn't exist yet.")
        if not 1 <= rows <= data.TABLE_MAX_ROWS:
            raise InvalidInput(f"rows must be between 1 and {data.TABLE_MAX_ROWS}.")
        path = Path(match["files"][0])
        entry = data.Entry(path.name, path, path.stat().st_size)
        kind = data.file_type(path.name)
        if kind == "table" or path.name.endswith((".txt", ".txt.gz")):
            preview = data.table(entry, rows)
        elif kind == "text" and not path.name.endswith((".pdf", ".docx")):
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:60]
            preview = {"file": path.name, "first_lines": [line[:300] for line in lines]}
        else:
            raise InvalidInput(f"{output!r} is not a table or text file.", "Open it in the Results Explorer.")
        preview["file"] = mask.path(str(path))
        result["preview"] = mask.any(preview)
    ready = [i for i in items if i["exists"]]
    say = f"{len(ready)} of {len(items)} outputs are ready."
    model = (runs.records(cfg, user).get(run_id) or {}).get("model")
    if model:
        for i in items:
            i["prediction"] = True
        result["model"] = model
        say = models.label(model.get("name"), model.get("version")) + " " + say
        if model.get("out_of_scope"):
            say += (
                " Caution: the input was outside the model's intended use ("
                + "; ".join(model["out_of_scope"])
                + "); BSR can talk the results through with you."
            )
    nxt: list[NextStep] = []
    if "hub_open" in REGISTRY:
        nxt.append({"tool": "hub_open", "why": "open the run in the Results Explorer"})
    return ok(result, say=say, next=nxt, refs=[run_id])


@hub_tool(
    category="run",
    purpose="Show the end of a run's logs (the controller, or one step or sample), with paths swapped for labels.",
    use_when="a step failed or is slow and you need the reason.",
    not_for="progress (run_status).",
    example='run_logs(run_id="rnaseq-ppard1", step="star", lines=60)',
    log_args=("run_id", "step", "lines"),
)
def run_logs(
    run_id: str, step: str | None = None, sample: str | None = None, lines: int = 60
) -> dict[str, Any]:
    cfg = settings()
    user = current_user()
    runs.check_run_id(run_id)
    if not 1 <= lines <= 500:
        raise InvalidInput("lines must be between 1 and 500.")
    st = csp.call(cfg, "status", run_id)
    if step and step not in {s["step"] for s in st.get("steps", [])}:
        raise InvalidInput(
            f"Unknown step {step!r}.", f"Steps: {', '.join(s['step'] for s in st.get('steps', []))}."
        )
    args = ["logs", run_id, "--lines", str(lines)]
    if step:
        args += ["--step", step]
    if sample:
        args += ["--sample", sample]
    out = csp.call(cfg, *args)
    if (step or sample) and not out.get("logs"):
        raise InvalidInput(
            "No logs for that step and sample yet.",
            "Check the sample name with run_status or the step's jobs.",
        )
    mask = runs.run_masker(cfg, user, run_id, st.get("results_dir"))
    logs: list[dict[str, Any]] = [
        {
            "file": mask.path(entry["file"]),
            "slurm_job": runs.job_id_of(entry["file"]),
            "step": step,
            "sample": sample,
            "lines": [mask.text(line) for line in entry.get("tail", [])],
        }
        for entry in out.get("logs", [])
    ]
    # Keep the end of each log (where errors are) within the reply size limit.
    budget = max(2000, cfg.limits.max_reply_chars - 3000)
    warnings: list[str] = []
    while sum(len(line) + 4 for log in logs for line in log["lines"]) > budget:
        longest = max(logs, key=lambda log: len(log["lines"]))
        if len(longest["lines"]) <= 1:
            break
        longest["lines"] = longest["lines"][len(longest["lines"]) // 4 or 1 :]
        warnings = ["Showing only the last lines of the log, to fit the reply size limit."]
    nxt: list[NextStep] = [{"tool": "run_control", "why": "action=resume once the cause is fixed"}]
    return ok({"run_id": run_id, "logs": logs}, next=nxt, refs=[run_id], warnings=warnings)


@hub_tool(
    category="run",
    purpose="Cancel, resume or continue a run. The first call shows what will happen; it acts only with confirmed=true after the person's yes.",
    use_when="the person asks to stop a run, retry a failed or stopped one, or go on after a pause in step mode.",
    not_for="starting a new run (run_plan).",
    example='run_control(run_id="rnaseq-ppard1", action="resume") then, after the yes, '
    'run_control(run_id="rnaseq-ppard1", action="resume", confirmed=true)',
    log_args=("run_id", "action", "confirmed"),
    read_only=False,
)
def run_control(
    run_id: str, action: Literal["cancel", "resume", "continue"], confirmed: bool = False
) -> dict[str, Any]:
    cfg = settings()
    runs.check_run_id(run_id)
    st = csp.call(cfg, "status", run_id)
    state = runs.state_name(st["state"])
    allowed = {
        "cancel": ("queued", "running", "paused"),
        "resume": ("failed", "stopped", "cancelled"),
        "continue": ("paused",),
    }
    if action not in allowed:
        raise InvalidInput("action must be cancel, resume or continue.")
    if state not in allowed[action]:
        raise InvalidInput(
            f"{run_id} is {state}; {action} works only when it is {' or '.join(allowed[action])}."
        )
    steps = st.get("steps", [])
    kept = [s["name"] for s in steps if s["state"] in ("complete", "skipped")]
    rerun = [s["name"] for s in steps if s["state"] not in ("complete", "skipped")]
    active = sum(s["jobs"]["active"] for s in steps)
    if action == "cancel":
        what = f"Cancel {run_id}: stop its controller and {active} running or queued Slurm job(s). Finished work stays on disk."
    elif action == "resume":
        what = f"Resume {run_id}: start a new controller job. Kept: {', '.join(kept) or 'nothing'}. To run: {', '.join(rerun) or 'nothing'}."
    else:
        what = f"Continue {run_id} after {st.get('paused_after') or 'the pause'}: run the next step."
    if not confirmed:
        return ok(
            {
                "run_id": run_id,
                "action": action,
                "state": state,
                "kept": kept,
                "to_run": rerun,
                "jobs_to_cancel": active,
            },
            say=what + f"\n\n{action.capitalize()} it?",
            next=[{"tool": "run_control", "why": "after the yes, call again with confirmed=true"}],
            refs=[run_id],
        )
    try:
        out = csp.call(cfg, action, run_id)
    except csp.Refused as e:
        raise PlanExpired("; ".join(e.errors), "Check run_status and ask again.") from None
    new_state = "cancelled" if action == "cancel" else "queued"
    done = {"cancel": "Cancelled", "resume": "Resumed", "continue": "Continued"}[action]
    return ok(
        {"run_id": run_id, "state": new_state, **({"kept": out.get("kept")} if out.get("kept") else {})},
        say=f"{done} {run_id}.",
        next=[{"tool": "run_status", "why": f"run_status(run_id={run_id!r}, wait_seconds=45)"}]
        if action != "cancel"
        else [],
        refs=[run_id],
    )
