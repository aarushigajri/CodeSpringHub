"""The questions BSR's Agent asks before planning a run, so the person chooses and the plan is theirs.

Where a pipeline's questions come from, first found wins:

    1. `questions:` in the pipeline's own csp description
    2. <knowledge>/bsr/shared/run-questions/<pipeline id with / as ->.yaml (BSR edits it, no code)
    3. automatic: project name, the pipeline's required settings, run mode

Each question gets a suggested answer, and says where it came from, in this order:
the person's last answer (only for questions marked `remember`, kept in their own ~/.codespring,
which BSR can't read), then the question file's suggestion (from the dataset, or a fixed value),
then the pipeline's default.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml

from ..core import user_space
from ..core.config import Settings
from . import data, runs

SPECIAL = ("project", "run_mode")
SUGGEST_KINDS = ("dataset_name", "organism", "group_column", "control_group", "default")
CONTROL_WORDS = (
    "control",
    "ctrl",
    "ctl",
    "wt",
    "wildtype",
    "wild_type",
    "vehicle",
    "veh",
    "untreated",
    "dmso",
    "mock",
    "sham",
    "naive",
    "baseline",
    "pbs",
    "scramble",
    "scr",
    "sgnt",
    "ntc",
)
# Sample-sheet columns that describe samples but are never groups to compare.
NOT_GROUPS = ("replicate", "rep", "replicate_id", "sample_id", "lane", "run", "read_length")
REMEMBER_FILE = "run-answers.json"
RUN_MODES = {"all": "all steps straight through", "step": "pause after each step"}


def _file_for(cfg: Settings, pipeline_id: str) -> Path:
    return cfg.knowledge_dir / "bsr" / "shared" / "run-questions" / (pipeline_id.replace("/", "-") + ".yaml")


def spec_for(cfg: Settings, m: dict[str, Any]) -> dict[str, Any]:
    """The pipeline's question list: {intro, see, questions, source}. Unknown settings are dropped."""
    raw: Any = None
    source = "automatic"
    if isinstance(m.get("questions"), list | dict):
        raw, source = m["questions"], "pipeline"
    else:
        path = _file_for(cfg, m["id"])
        if path.is_file():
            raw, source = yaml.safe_load(path.read_text(encoding="utf-8")) or {}, "bsr"
    if isinstance(raw, list):
        raw = {"questions": raw}
    params = m.get("params") or {}
    if not raw:
        qs = [
            {
                "id": "project",
                "label": "Project",
                "ask": "What should we call this project? It names the results folder.",
                "suggest": "dataset_name",
                "required": True,
            }
        ]
        qs += [
            {
                "id": n,
                "label": n,
                "ask": str(d.get("help") or f"Which {n}?"),
                "suggest": "organism" if n == "genome" else "default",
                "required": True,
            }
            for n, d in params.items()
            if (d or {}).get("required")
        ]
        qs.append(
            {
                "id": "run_mode",
                "label": "Run mode",
                "ask": "Run all steps straight through, or pause after each step so you can check it?",
                "suggest": {"value": "all"},
            }
        )
        raw = {"questions": qs}
    questions = [
        q
        for q in raw.get("questions") or []
        if isinstance(q, dict) and (q.get("id") in SPECIAL or q.get("id") in params)
    ]
    return {
        "intro": str(
            raw.get("intro")
            or "Before I plan this, a few quick choices. Say yes to take my suggestions, or change any of them."
        ),
        "see": [str(s) for s in raw.get("see") or []],
        "questions": questions,
        "source": source,
    }


# ---- what the dataset says ----------------------------------------------------------------------


def sample_groups(card: data.Card | None, m: dict[str, Any]) -> tuple[int, dict[str, list[str]]]:
    """(number of samples, {column: its groups}) from the dataset's sample sheet, if it has one."""
    sheet_decl = (m.get("inputs") or {}).get("samplesheet")
    if card is None or not sheet_decl:
        return 0, {}
    columns = sheet_decl.get("columns") or {}
    entries, _ = data.walk(card)
    sheet = runs.find_sheet(entries, columns)
    if sheet is not None:
        rows = runs._read_rows(sheet)
    elif "fastq_1" in columns:
        rows, _ = runs.rows_from_fastqs(entries)
    else:
        rows = []
    levels: dict[str, set[str]] = {}
    for r in rows:
        for k, v in runs._group_columns(r, columns).items():
            levels.setdefault(k, set()).add(v)
    # A column is a grouping if it splits the samples into 2 or more groups and some samples share one.
    return len(rows), {
        k: sorted(v) for k, v in levels.items() if 2 <= len(v) < len(rows) and k.lower() not in NOT_GROUPS
    }


def _organism_genome(cfg: Settings, m: dict[str, Any], organism: str | None) -> str | None:
    if not organism:
        return None
    organism = organism.lower()
    choices = [str(c) for c in ((m.get("params") or {}).get("genome") or {}).get("choices") or []]
    try:
        from . import references

        refs = references.find(cfg, organism=organism, pipeline=m["id"])
    except Exception:  # noqa: BLE001 - fall back to the choice names
        refs = []
    ranked = sorted(
        (r for r in refs if r.get("available", True) and not r.get("legacy")),
        key=lambda r: m["id"] not in (r.get("default_for") or []),
    )
    for r in ranked:
        for d in r.get("details") or []:
            if d.get("pipeline") == m["id"] and d.get("parameter") == "genome" and d.get("value") in choices:
                return str(d["value"])
    for c in choices:
        if c.lower().startswith(organism):
            return c
    return None


def _control(levels: list[str]) -> str | None:
    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    words = {norm(w) for w in CONTROL_WORDS}
    hits = [
        lv
        for lv in levels
        if norm(lv) in words
        or any(norm(lv).startswith(w) for w in ("control", "ctrl", "vehicle", "untreated"))
    ]
    return hits[0] if len(hits) == 1 else None


def _project_name(card: data.Card | None) -> str | None:
    if card is None:
        return None
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", card.name).strip("-._")[:60]
    return name or None


# ---- remembered answers (the person's own, never BSR's) ----------------------------------------


def _remember_path(cfg: Settings, user: str) -> Path:
    return user_space.paths_for(cfg, user).hidden / REMEMBER_FILE


def remembered(cfg: Settings, user: str, pipeline_id: str) -> dict[str, Any]:
    try:
        out = json.loads(_remember_path(cfg, user).read_text(encoding="utf-8")).get(pipeline_id) or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return out if isinstance(out, dict) else {}


def remember(cfg: Settings, user: str, m: dict[str, Any], spec: dict[str, Any]) -> None:
    """Keep the answers to `remember` questions for next time (best effort, the person's own file)."""
    keep = [q["id"] for q in spec_for(cfg, m)["questions"] if q.get("remember")]
    if not keep:
        return
    path = _remember_path(cfg, user)
    try:
        allp = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if not isinstance(allp, dict):
            allp = {}
        mine: dict[str, Any] = {}
        for qid in keep:
            if qid == "run_mode":
                mine[qid] = spec.get("run_mode", "all")
            elif qid in (spec.get("params") or {}):
                mine[qid] = spec["params"][qid]
        allp[m["id"]] = mine
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(allp, fh, indent=1)
        tmp.replace(path)
    except OSError:
        pass


def forget(cfg: Settings, user: str, pipeline_id: str | None = None) -> None:
    path = _remember_path(cfg, user)
    if pipeline_id is None:
        path.unlink(missing_ok=True)
        return
    try:
        allp = json.loads(path.read_text(encoding="utf-8"))
        allp.pop(pipeline_id, None)
        path.write_text(json.dumps(allp, indent=1), encoding="utf-8")
    except (OSError, ValueError, AttributeError):
        pass


# ---- the questions, with suggestions ------------------------------------------------------------


def _valid(value: Any, decl: dict[str, Any]) -> bool:
    choices = decl.get("choices")
    if not choices:
        return True
    values = value if isinstance(value, list) else [value]
    return all(v in choices for v in values)


def build(cfg: Settings, user: str, m: dict[str, Any], card: data.Card | None) -> dict[str, Any]:
    spec = spec_for(cfg, m)
    params = m.get("params") or {}
    last = remembered(cfg, user, m["id"])
    n_samples, groups = sample_groups(card, m)
    group_col = next(iter(groups)) if len(groups) == 1 else None
    out = []
    for q in spec["questions"]:
        qid = q["id"]
        decl = params.get(qid) or {}
        item: dict[str, Any] = {
            "id": qid,
            "label": str(q.get("label") or qid),
            "ask": " ".join(str(q.get("ask") or "").split()),
            "required": bool(q.get("required")),
        }
        if q.get("when"):
            item["when"] = str(q["when"])
        if q.get("header"):
            item["header"] = str(q["header"])[:12]
        if isinstance(q.get("picks"), list):
            item["picks"] = list(q["picks"])
        if decl.get("help"):
            item["help"] = " ".join(str(decl["help"]).split())
        if decl.get("type"):
            item["type"] = decl["type"]
        choices: Any = decl.get("choices")
        if qid == "run_mode":
            choices = list(RUN_MODES)
        elif qid == "deseq2_column" and groups:
            choices = list(groups)
        elif qid in ("deseq2_reference", "deseq2_comparisons") and groups:
            choices = groups  # {column: its groups}
        elif qid == "deseq2_covariates" and groups:
            choices = list(groups)
        if choices:
            item["choices"] = choices

        value: Any = None
        source: str | None = None
        if q.get("remember") and qid in last and (qid == "run_mode" or _valid(last[qid], decl)):
            value, source = last[qid], "your last run"
        else:
            how = q.get("suggest")
            if isinstance(how, dict) and "value" in how:
                value, source = how["value"], "BSR's usual choice"
                if how.get("say"):
                    item["suggested_say"] = str(how["say"])
            elif how == "dataset_name":
                value, source = _project_name(card), "your dataset's name"
            elif how == "organism":
                value = _organism_genome(cfg, m, card.organism if card else None)
                source = f"your dataset's organism: {card.organism}" if value and card else None
            elif how == "group_column":
                value, source = group_col, ("your sample sheet" if group_col else None)
            elif how == "control_group" and group_col:
                value = _control(groups[group_col])
                source = "looks like a control in your sample sheet" if value else None
            elif how == "default" and "default" in decl:
                value, source = decl["default"], "pipeline default"
        if (
            value not in (None, "", [])
            or "suggested_say" in item
            or (q.get("suggest") == "default" and "default" in decl)
        ):
            item["suggested"] = value
            item["suggested_from"] = source
        out.append(item)
    return {
        "pipeline": m["id"],
        "intro": spec["intro"],
        "questions": out,
        "samples": n_samples,
        "group_columns": groups,
        "see": spec["see"],
        "source": spec["source"],
    }


def show(v: Any) -> str:
    if v is None or v == "":
        return "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list):
        return ", ".join(map(str, v)) if v else "none"
    if v in RUN_MODES:
        return RUN_MODES[v]
    return str(v)


def say(qs: dict[str, Any]) -> str:
    """The questions as Claude should show them: numbered, each with its suggestion."""
    lines = [qs["intro"], ""]
    n = 0
    for q in qs["questions"]:
        n += 1
        line = f"{n}. {q['ask']}"
        if "suggested" in q:
            line += f"\n   Suggested: {q.get('suggested_say') or show(q['suggested'])}"
            if q.get("suggested_from"):
                line += f" ({q['suggested_from']})"
        elif q["required"]:
            line += "\n   (needed)"
        choices = q.get("choices")
        if isinstance(choices, list) and 1 < len(choices) <= 20 and q["id"] != "run_mode":
            line += "\n   Options: " + ", ".join(map(str, choices))
        elif isinstance(choices, dict):
            line += "\n   Groups: " + "; ".join(f"{c}: {', '.join(v)}" for c, v in choices.items())
        if q.get("when"):
            line += f"\n   (only if {next((x['label'] for x in qs['questions'] if x['id'] == q['when']), q['when'])} is set)"
        lines.append(line)
    if not qs["group_columns"] and any(q["id"] == "deseq2_column" for q in qs["questions"]) and qs["samples"]:
        lines.append(
            f"{n + 1}. Your samples ({qs['samples']}) have no groups yet. Which group is each sample in, "
            "for example WT or KO?"
        )
    return "\n".join(lines)


# ---- the questions as clickable choices --------------------------------------------------------

PER_ROUND = 3  # questions per round: fits Claude Code's AskUserQuestion and claude.ai's picker
MAX_OPTIONS = 4  # options per question (the chat adds its own "Other" for typing an answer)
HOW = (
    "If you have a tool that shows the person clickable multiple-choice questions (such as AskUserQuestion "
    "or ask_user_input), ask with it instead of showing `say`. First tell the person in a sentence or two "
    "what will run on which data, and list `settled` as already decided. Then make one call per round in "
    "`rounds` (ask `type_in` first, in plain words, since later rounds may depend on it), using each question's header, question, multi_select and options as given (the suggested "
    "option is first). Map each picked label back to its option's `value`; a typed answer is used as "
    "given. Skip a question whose `when` question was answered with nothing, and adapt later options if "
    "an earlier answer changes them (another column to compare means other groups). Without such a tool, show `say` word for word."
)


def _short(label: str, most: int = 12) -> str:
    """A chip-sized header: whole words that fit, else the first word cut."""
    out = ""
    for w in label.split():
        if len((out + " " + w).strip()) > most:
            break
        out = (out + " " + w).strip()
    return out or label[:most]


def _word(v: Any, q: dict[str, Any], ref: str | None) -> str | None:
    """How to say one option, where `show` alone wouldn't say it well."""
    if q["id"] == "deseq2_column" and v == "":
        return "Skip differential expression"
    if q["id"] == "deseq2_comparisons" and isinstance(v, list):
        return (
            f"only {', '.join(v)} vs {ref or 'the control'}" if v else "every other group against the control"
        )
    if q.get("suggested_say") and v == q.get("suggested"):
        return str(q["suggested_say"])
    return None


def _option(value: Any, q: dict[str, Any], say_as: str | None = None) -> dict[str, Any]:
    label = say_as or show(value)
    opt: dict[str, Any] = {"label": label, "value": value}
    sugg = q.get("suggested")
    if "suggested" in q and (value == sugg or (isinstance(sugg, list) and sugg and value in sugg)):
        opt["label"] = label + " (suggested)"
        if q.get("suggested_from"):
            opt["description"] = "Suggested from " + q["suggested_from"]
    return opt


def _values(q: dict[str, Any], qs: dict[str, Any], group_col: str | None) -> tuple[list[Any], bool]:
    """(candidate answers, more than one may be picked) for one question."""
    qid, choices, kind = q["id"], q.get("choices"), q.get("type")
    groups = qs["group_columns"]
    if qid == "run_mode":
        return list(RUN_MODES), False
    if qid == "deseq2_column":
        return [*groups, ""], False  # "" = skip differential expression
    if qid == "deseq2_reference":
        return list(groups.get(group_col or "", [])), False
    if qid == "deseq2_comparisons":
        ref = q.get("_reference")
        others = [g for g in groups.get(group_col or "", []) if g != ref]
        return [[]] + ([[g] for g in others] if len(others) > 1 else []), False
    if qid == "deseq2_covariates":
        return [c for c in groups if c != group_col], True
    if kind == "bool":
        return [True, False], False
    if isinstance(choices, list):
        return list(choices), kind == "list"
    return [], kind == "list"


def picker(qs: dict[str, Any]) -> dict[str, Any]:
    """The questions as rounds of clickable choices, for a chat that has a multiple-choice tool.

    Each question has 2 to 4 options, the suggested one first. A question with nothing to choose
    between is told (in `settled`), not asked; one with no options at all is typed (in `type_in`).
    """
    by_id = {q["id"]: q for q in qs["questions"]}
    group_col = (by_id.get("deseq2_column") or {}).get("suggested") or (
        next(iter(qs["group_columns"])) if len(qs["group_columns"]) == 1 else None
    )
    ref = (by_id.get("deseq2_reference") or {}).get("suggested")
    asked: list[dict[str, Any]] = []
    settled: list[dict[str, Any]] = []
    type_in: list[dict[str, Any]] = []
    for q in qs["questions"]:
        q = {**q, "_reference": ref}
        values, multi = _values(q, qs, group_col)
        has_sugg = "suggested" in q
        sugg = q.get("suggested")
        if multi:
            # options are single values plus "none" ([]); the person may tick several
            want = [*(sugg if isinstance(sugg, list) else []), *q.get("picks", []), *values]
            seen: list[Any] = [[]]
            for v in want:
                if v in values and v not in seen:
                    seen.append(v)
        else:
            want = ([sugg] if has_sugg else []) + list(q.get("picks", [])) + values
            seen = []
            for v in want:
                if v not in seen and (v in values or (has_sugg and v == sugg)):
                    seen.append(v)
        if q["id"] == "project" and sugg:
            seen = [sugg, f"{sugg}-{date.today().isoformat()}"]
        seen = seen[:MAX_OPTIONS]
        item: dict[str, Any] = {
            "id": q["id"],
            "header": q.get("header") or _short(q["label"]),
            "question": q["ask"],
            "multi_select": multi,
        }
        if q.get("when"):
            item["when"] = q["when"]
        item["options"] = [_option(v, q, _word(v, q, ref)) for v in seen]
        if len(seen) >= 2:
            asked.append(item)
        elif len(seen) == 1 and (
            (has_sugg and seen[0] == sugg)
            or (multi and seen == [[]] and (qs["group_columns"] or q["id"] != "deseq2_covariates"))
        ):
            settled.append(
                {"id": q["id"], "label": q["label"], "value": seen[0], "say": item["options"][0]["label"]}
            )
        else:
            type_in.append(
                {"id": q["id"], "label": q["label"], "question": q["ask"], "required": q["required"]}
            )
    rounds = [asked[i : i + PER_ROUND] for i in range(0, len(asked), PER_ROUND)]
    return {"how": HOW, "rounds": rounds, "settled": settled, "type_in": type_in}


def labels(cfg: Settings, m: dict[str, Any]) -> dict[str, str]:
    """{question id: label}, for the plan's "Your choices"."""
    return {q["id"]: str(q.get("label") or q["id"]) for q in spec_for(cfg, m)["questions"]}


def worded(cfg: Settings, m: dict[str, Any]) -> dict[str, tuple[Any, str]]:
    """{question id: (value, how to say it)} for fixed suggestions worded in the question file."""
    out = {}
    for q in spec_for(cfg, m)["questions"]:
        how = q.get("suggest")
        if isinstance(how, dict) and "value" in how and how.get("say"):
            out[q["id"]] = (how["value"], str(how["say"]))
    return out


# ---- the questions as a form the chat app draws (MCP elicitation) -------------------------------

SKIP = "skip"  # the "don't compare" choice for deseq2_column (an empty string can't be picked in a form)
FORM_MESSAGE = (
    "A few choices before BSR's Agent plans your {pipeline} run. The suggested answers are filled in; "
    "change any you like. Nothing starts until you've seen the plan and said yes."
)


def _enum(values: list[Any]) -> Any:
    return Literal[tuple(str(v) for v in values)]


def form_fields(qs: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """{question id: (type, Field)} for an elicitation form: suggestions as defaults, choices as lists."""
    from pydantic import Field

    by_id = {q["id"]: q for q in qs["questions"]}
    groups: dict[str, list[str]] = qs["group_columns"]
    group_col = (by_id.get("deseq2_column") or {}).get("suggested") or (
        next(iter(groups)) if len(groups) == 1 else None
    )
    ref = (by_id.get("deseq2_reference") or {}).get("suggested")
    fields: dict[str, tuple[Any, Any]] = {}
    for q in qs["questions"]:
        qid, kind = q["id"], q.get("type")
        sugg = q.get("suggested")
        meta: dict[str, Any] = {"title": q["label"], "description": q["ask"]}
        choices = q.get("choices") if isinstance(q.get("choices"), list) else None
        if qid == "deseq2_column" and groups:
            choices = [*groups, SKIP]
            sugg = sugg or SKIP
        elif qid == "deseq2_reference" and group_col in groups:
            choices = groups[group_col]
        elif qid == "deseq2_comparisons":
            others = [g for g in groups.get(group_col or "", []) if g != ref]
            if len(others) < 2:
                continue  # one comparison at most: nothing to choose
            choices = others
            meta["description"] = "Leave all unticked to compare every other group against the control."
        elif qid == "deseq2_covariates":
            choices = [c for c in groups if c != group_col]
            if groups and not choices:
                continue  # no other column to account for
        if kind == "bool":
            fields[qid] = (bool, Field(default=bool(sugg), **meta))
        elif kind == "list" and choices:
            limit = 6 if qid == "gsea_sets" else None
            default = [str(v) for v in (sugg or []) if v in choices]
            fields[qid] = (list[_enum(choices)], Field(default=default, max_length=limit, **meta))  # type: ignore[misc]
        elif choices:
            if sugg in choices:
                fields[qid] = (_enum(choices), Field(default=str(sugg), **meta))
            elif q["required"]:
                fields[qid] = (_enum(choices), Field(**meta))
            else:
                fields[qid] = (_enum(choices) | None, Field(default=None, **meta))
        elif kind == "list":
            meta["description"] = q["ask"] + " Separate several with commas."
            fields[qid] = (str, Field(default=", ".join(map(str, sugg or [])), **meta))
        elif sugg not in (None, "") or not q["required"]:
            fields[qid] = (str, Field(default="" if sugg is None else str(sugg), **meta))
        else:
            fields[qid] = (str, Field(min_length=1, **meta))
    return fields


def form_model(qs: dict[str, Any]) -> Any:
    from pydantic import create_model

    return create_model("RunChoices", **form_fields(qs))  # type: ignore[call-overload]


def form_answers(qs: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    """The form's answers as run_plan's arguments: {project, params, run_mode}."""
    types_ = {q["id"]: q.get("type") for q in qs["questions"]}
    project = str(content.get("project") or "").strip() or None
    run_mode = content.get("run_mode") or "all"
    params: dict[str, Any] = {}
    for qid, v in content.items():
        if qid in ("project", "run_mode"):
            continue
        if qid == "deseq2_column" and v == SKIP:
            v = ""
        if types_.get(qid) == "list" and isinstance(v, str):
            v = [s.strip() for s in v.split(",") if s.strip()]
        if v in ("", None):
            continue
        params[qid] = v
    if not params.get("deseq2_column"):
        for k in ("deseq2_reference", "deseq2_comparisons", "deseq2_covariates", "gsea_sets"):
            params.pop(k, None)
    return {"project": project, "params": params, "run_mode": run_mode}


def say_answers(qs: dict[str, Any], answers: dict[str, Any]) -> str:
    labels_ = {q["id"]: q["label"] for q in qs["questions"]}
    lines = ["Your choices:", f"- {labels_.get('project', 'Project')}: {answers['project']}"]
    for qid, v in answers["params"].items():
        lines.append(f"- {labels_.get(qid, qid)}: {show(v)}")
    lines.append(f"- {labels_.get('run_mode', 'Run mode')}: {show(answers['run_mode'])}")
    return "\n".join(lines)
