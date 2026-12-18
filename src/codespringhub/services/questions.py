"""The questions BSR's Agent asks before planning a run, so the person chooses and the plan is theirs.

Where a pipeline's questions come from, first found wins:

    1. `questions:` in the pipeline's own csp description
    2. <knowledge>/bsr/shared/run-questions/<pipeline id with / as ->.yaml (BSR edits it, no code)
    3. automatic: project name, the pipeline's required settings, run mode

Each question gets a suggested answer, and says where it came from, in this order:
the person's last answer (only for questions marked `remember`, kept in their own ~/.codespring,
which BSR can't read), then the question file's suggestion (from the dataset, or a fixed value),
then the pipeline's default.

The samples come from the same place run_plan takes them (runs.dataset_rows): the pipeline's sample
sheet, else a CodeSpringApp design matrix, else the FASTQ names. With no groups there, `groups`
proposes groupings from the sample names.

How the person is asked, best first (run_questions tries them in this order):

    1. a form the chat app draws (MCP elicitation): form_model, answers back as data.answers.
       Not used while the samples need grouping: one page can't change later options.
    2. clickable rounds the chat asks with its own multiple-choice tool: picker, in data.ask
    3. a numbered list: say

All three use the same questions, suggestions and BSR's option wording from the question file.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml

from ..core import user_space
from ..core.config import Settings
from ..core.errors import HubError
from . import data, runs

SPECIAL = ("project", "run_mode", "groups", "extras")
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


def sample_groups(card: data.Card | None, m: dict[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    """(sample names, {column: its groups}) from the dataset's sample sheet, else its FASTQ names."""
    sheet_decl = (m.get("inputs") or {}).get("samplesheet")
    if card is None or not sheet_decl:
        return [], {}
    columns = sheet_decl.get("columns") or {}
    entries, _ = data.walk(card)
    try:
        rows = runs.dataset_rows(entries, columns)[0]  # the same rows run_plan will use
    except HubError:
        rows = []  # e.g. a design file naming a missing FASTQ: run_plan says so
    levels: dict[str, set[str]] = {}
    for r in rows:
        for k, v in runs._group_columns(r, columns).items():
            levels.setdefault(k, set()).add(v)
    # A column is a grouping if it splits the samples into 2 or more groups and some samples share one.
    return [str(r.get("sample", "")) for r in rows], {
        k: sorted(v) for k, v in levels.items() if 2 <= len(v) < len(rows) and k.lower() not in NOT_GROUPS
    }


REPLICATE_END = re.compile(r"[_\-.\s]*(?:rep|replicate|r)?\d+$", re.IGNORECASE)


def name_groupings(names: list[str]) -> list[dict[str, Any]]:
    """Ways the sample names split the samples into groups, most likely first (at most 3).

    Tried: each name without its replicate number (WT1, WT2, KO1 -> WT, KO), and each part of
    names made of the same number of parts (Pt1_ecto, Pt1_euto -> Pt1/Pt2.. and ecto/euto). A split
    counts if it makes 2 or more groups and some samples share a group. These are only proposals:
    the person picks one (or types their own) before anything is planned.
    """
    n = len(names)
    found: list[dict[str, Any]] = []
    seen: set[frozenset[frozenset[str]]] = set()

    def add(how: str, mapping: dict[str, str], part: int | None) -> None:
        sizes = Counter(mapping.values())
        if not 2 <= len(sizes) < n:
            return
        shape = frozenset(frozenset(s for s in names if mapping[s] == g) for g in sizes)
        if shape in seen:
            return
        seen.add(shape)
        found.append({"from": how, "groups": mapping, "part": part, "sizes": dict(sorted(sizes.items()))})

    if n < 3 or len(set(names)) < n:
        return []
    add("the names without their replicate number", {s: REPLICATE_END.sub("", s) or s for s in names}, None)
    parts = [[x for x in re.split(r"[_\-.\s]+", s) if x] for s in names]
    if len({len(p) for p in parts}) == 1 and len(parts[0]) > 1:
        for i in range(len(parts[0])):
            if all(p[i].isdigit() for p in parts):
                continue
            add(f"part {i + 1} of the names", {s: p[i] for s, p in zip(names, parts, strict=True)}, i + 1)
            add(
                f"part {i + 1} of the names, without its number",
                {s: REPLICATE_END.sub("", p[i]) or p[i] for s, p in zip(names, parts, strict=True)},
                i + 1,
            )
    # groups that all have replicates first, then fewer groups (a condition before a patient ID)
    found.sort(key=lambda g: (min(g["sizes"].values()) < 2, len(g["sizes"])))
    return found[:3]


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
    keep: list[str] = []
    for q in spec_for(cfg, m)["questions"]:
        if q.get("remember"):
            keep += (
                list(q["labels"]) if q["id"] == "extras" and isinstance(q.get("labels"), dict) else [q["id"]]
            )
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
    names, groups = sample_groups(card, m)
    n_samples = len(names)
    group_col = next(iter(groups)) if len(groups) == 1 else None
    by_name = [] if groups else name_groupings(names)
    out = []
    for q in spec["questions"]:
        qid = q["id"]
        if qid == "groups" and (groups or not names):
            continue  # the sample sheet already has groups (or there are no samples to group)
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
        if isinstance(q.get("options"), list):
            item["options"] = [o for o in q["options"] if isinstance(o, dict) and "label" in o]
        if isinstance(q.get("labels"), dict):
            item["labels"] = {str(k): str(v) for k, v in q["labels"].items()}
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
        if qid == "extras" and q.get("remember") and isinstance(q.get("labels"), dict):
            mine = {k: last[k] for k in q["labels"] if k in last}
            if mine:
                item["remembered"] = mine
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
        "sample_names": names,
        "group_columns": groups,
        "name_groupings": by_name,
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
        if q["id"] == "groups":
            for i, g in enumerate(qs.get("name_groupings") or [], 1):
                line += (
                    f"\n   Option {i}: "
                    + ", ".join(f"{k} ({v})" for k, v in g["sizes"].items())
                    + f" (from {g['from']})"
                )
            line += "\n   Samples: " + ", ".join(qs.get("sample_names") or [])
        elif q.get("options"):
            line += "\n   Options: " + "; ".join(str(o["label"]) for o in q["options"])
        elif isinstance(choices, list) and 1 < len(choices) <= 20 and q["id"] != "run_mode":
            line += "\n   Options: " + ", ".join(map(str, choices))
        elif isinstance(choices, dict):
            line += "\n   Groups: " + "; ".join(f"{c}: {', '.join(v)}" for c, v in choices.items())
        if q.get("when"):
            line += f"\n   (only if {next((x['label'] for x in qs['questions'] if x['id'] == q['when']), q['when'])} is set)"
        lines.append(line)
    if (
        not qs["group_columns"]
        and not any(q["id"] == "groups" for q in qs["questions"])
        and any(q["id"] == "deseq2_column" for q in qs["questions"])
        and qs["samples"]
    ):
        lines.append(
            f"{n + 1}. Your samples ({qs['samples']}) have no groups yet. Which group is each sample in, "
            "for example WT or KO?"
        )
    return "\n".join(lines)


# ---- the questions as clickable choices --------------------------------------------------------

PER_ROUND = 3  # questions per round: fits Claude Code's AskUserQuestion and claude.ai's picker
MAX_OPTIONS = 4  # options per question (the chat adds its own "Other" for typing an answer)
HOW = (
    "Ask these as clickable choices, as BSR's v1 did. If you have a tool that shows the person "
    "multiple-choice questions (AskUserQuestion, ask_user_input or similar), use it: never write the "
    "questions out as a list when you have one. First say in one sentence what will run on which data, "
    "and name `settled` as already decided. Then make one call per round in `rounds`, in order, waiting "
    "for each answer: use each question's header, question, multi_select and options exactly as given "
    "(option label and description; the recommended option is first; the chat adds 'Other' for a typed "
    "answer). Map each picked label to its option's `value`; for a multi_select question the answer "
    "is every picked value together (an empty list alone means none); a typed answer is used as typed. "
    "Dependent questions: when a question has `options_by`, use the list under the key of the option "
    "picked for the question named in `by` (the `key` of that option, or the picked value itself); if "
    "that list has one option, take it without asking; skip a question whose `when` question was "
    "answered with nothing. Building the sample sheet: the `groups` answer is the `groups` argument of "
    "run_plan as is (each sample's columns), with deseq2_column 'condition'; a covariate option with "
    "`adds` adds that column to each sample in groups and its name to deseq2_covariates. An `extras` "
    "option's value is run_plan params: merge every picked one (lists are joined). An option whose value "
    "is null means ask in plain words and wait. Ask `type_in` in plain words only after the rounds. "
    "Without a multiple-choice tool, show `say` word for word."
)


def _short(label: str, most: int = 12) -> str:
    """A chip-sized header: whole words that fit, else the first word cut."""
    out = ""
    for w in label.split():
        if len((out + " " + w).strip()) > most:
            break
        out = (out + " " + w).strip()
    return out or label[:most]


def _picked(value: Any, sugg: Any, multi: bool) -> bool:
    if isinstance(sugg, dict) or isinstance(value, dict):
        return bool(value == sugg)
    if multi and isinstance(sugg, list) and isinstance(value, list):
        return (bool(value) and all(v in sugg for v in value)) or value == sugg
    if multi and isinstance(sugg, list):
        return value in sugg
    return bool(value == sugg)


def _mark(opts: list[dict[str, Any]], q: dict[str, Any], multi: bool) -> list[dict[str, Any]]:
    """Put the suggested option first, labelled (Recommended), with where the suggestion came from."""
    if "suggested" not in q:
        return opts
    sugg = q["suggested"]
    if sugg not in (None, "", [], {}) and not any(_picked(o.get("value"), sugg, multi) for o in opts):
        # e.g. the person's last answer isn't among BSR's usual options: offer it as well
        opts = [{"label": q.get("suggested_say") or show(sugg), "value": sugg}, *opts]
    top, rest = [], []
    for o in opts:
        if _picked(o.get("value"), sugg, multi) and not o["label"].endswith(")"):
            o = {**o, "label": o["label"] + " (Recommended)"}
            src = str(q.get("suggested_from") or "")
            if (
                src
                and src not in ("pipeline default", "BSR's usual choice")
                and src not in o.get("description", "")
            ):
                o["description"] = (o.get("description", "") + " Suggested from " + src + ".").strip()
            top.append(o)
        else:
            rest.append(o)
    return top + rest


def _sample_list(names: list[str], most: int = 4) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _group_option(i: int, g: dict[str, Any]) -> dict[str, Any]:
    sizes = g["sizes"]
    label = ", ".join(f"{k} ({v})" for k, v in sizes.items())
    first = next(iter(sizes))
    eg = [s for s, v in g["groups"].items() if v == first]
    return {
        "key": str(i),
        "label": label if len(label) <= 60 else label[:57] + "...",
        "description": f"From {g['from']}; for example {first}: {_sample_list(eg, 3)}.",
        "value": {s: {"condition": v} for s, v in g["groups"].items()},
    }


def _ref_options(levels: list[str]) -> list[dict[str, Any]]:
    ctl = _control(levels)
    ordered = ([ctl] if ctl else []) + [v for v in levels if v != ctl]
    opts = [
        {"label": v, "value": v, "description": "The baseline the other groups are compared against."}
        for v in ordered[:MAX_OPTIONS]
    ]
    if ctl:
        opts[0] = {**opts[0], "label": ctl + " (Recommended)", "description": "Looks like a control."}
    return opts


def _comparison_options(levels: list[str], ref: str | None) -> list[dict[str, Any]]:
    if len(levels) == 2:
        return [
            {
                "label": "The other group vs the control",
                "value": [],
                "description": f"{levels[0]} and {levels[1]}: one comparison.",
            }
        ]
    others = [v for v in levels if v != ref]
    opts: list[dict[str, Any]] = [
        {
            "label": "Every other group vs the control (Recommended)",
            "value": [],
            "description": ", ".join(others) + f" each against {ref or 'the control'}.",
        }
    ]
    if len(others) > 1:
        opts += [
            {"label": f"Only {o}", "value": [o], "description": f"{o} against {ref or 'the control'} only."}
            for o in others[: MAX_OPTIONS - 1]
        ]
    return opts


def _generic(q: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """Options for a question the file gives no options for: from the pipeline's own choices."""
    kind, choices = q.get("type"), q.get("choices")
    multi = kind == "list"
    if q["id"] == "run_mode":
        values: list[Any] = list(RUN_MODES)
    elif kind == "bool":
        values = [True, False]
    elif isinstance(choices, list):
        values = list(choices)
    else:
        values = []
    sugg = q.get("suggested")
    if "suggested" in q and not multi and sugg not in values and sugg not in (None, ""):
        values = [sugg, *values]
    if multi and isinstance(sugg, list):
        values = [*sugg, *values]  # the suggested ones first
    seen: list[Any] = []
    for v in values:
        if v not in seen:
            seen.append(v)
    if q["id"] == "genome" and isinstance(sugg, str) and "_" in sugg:
        kind = sugg.split("_", 1)[0]  # the suggested reference's organism first
        seen.sort(key=lambda v: not str(v).startswith(kind + "_"))
    opts = [{"label": show(v), "value": v} for v in seen]
    if multi:
        opts = [{"label": "None", "value": []}, *opts]
    return opts, multi


def picker(qs: dict[str, Any]) -> dict[str, Any]:
    """The questions as rounds of clickable choices (v1's way), for a chat with a multiple-choice tool.

    Each asked question has 2 to 4 options with descriptions, the recommended one first. Questions that
    depend on an earlier answer carry `options_by`. One with nothing to choose between is told
    (`settled`); one with no options at all is typed (`type_in`).
    """
    by_id = {q["id"]: q for q in qs["questions"]}
    sheet = qs["group_columns"]
    named = qs.get("name_groupings") or []
    from_names = "groups" in by_id
    col = (by_id.get("deseq2_column") or {}).get("suggested") or (
        next(iter(sheet)) if len(sheet) == 1 else None
    )
    asked: list[dict[str, Any]] = []
    settled: list[dict[str, Any]] = []
    type_in: list[dict[str, Any]] = []

    def settle(q: dict[str, Any], value: Any, say: str) -> None:
        settled.append({"id": q["id"], "label": q["label"], "value": value, "say": say})

    for q in qs["questions"]:
        qid = q["id"]
        multi = False
        item: dict[str, Any] = {
            "id": qid,
            "header": q.get("header") or _short(q["label"]),
            "question": q["ask"],
        }
        if q.get("when"):
            item["when"] = q["when"]
        opts: list[dict[str, Any]]
        if qid == "groups":
            opts = [_group_option(i, g) for i, g in enumerate(named[: MAX_OPTIONS - 1], 1)]
            if not opts:
                type_in.append(
                    {
                        "id": qid,
                        "label": q["label"],
                        "question": q["ask"] + " Samples: " + _sample_list(qs["sample_names"], 12) + ".",
                        "required": False,
                    }
                )
                continue
            opts.append(
                {
                    "label": "I'll tell you",
                    "value": None,
                    "description": "Say which samples go together, in a message.",
                }
            )
        elif qid == "deseq2_column" and from_names:
            settle(q, "condition", "the groups you choose for the samples")
            continue
        elif qid == "deseq2_column":
            opts = [{"label": c, "value": c, "description": "Groups: " + ", ".join(sheet[c])} for c in sheet]
            opts = [
                *opts[: MAX_OPTIONS - 1],
                {"label": "Skip differential expression", "value": "", "description": "Counts only."},
            ]
        elif qid in ("deseq2_reference", "deseq2_comparisons"):
            sets = (
                {str(i): sorted(g["sizes"]) for i, g in enumerate(named[: MAX_OPTIONS - 1], 1)}
                if from_names
                else dict(sheet)
            )
            if not sets:
                continue  # nothing to compare yet: the groups are typed first
            make = (
                _ref_options
                if qid == "deseq2_reference"
                else (lambda lv: _comparison_options(lv, _control(lv)))
            )
            item["by"] = "groups" if from_names else "deseq2_column"
            item["options_by"] = {k: make(v) for k, v in sets.items()}
            first = "1" if from_names else (col or next(iter(sets)))
            opts = item["options_by"].get(first) or next(iter(item["options_by"].values()))
            if all(len(v) == 1 for v in item["options_by"].values()):
                settle(q, opts[0]["value"], opts[0]["label"].replace(" (Recommended)", ""))
                continue
            item["multi_select"] = False
            item["options"] = opts
            asked.append(item)  # even if this grouping's list has one option: another's may not
            continue
        elif qid == "deseq2_covariates":
            multi = True
            opts = [
                {"label": "None (Recommended)", "value": [], "description": "Compare the groups as they are."}
            ]
            if from_names:
                # never the grouping picked for the comparison: one list per groups answer
                by_key: dict[str, list[dict[str, Any]]] = {}
                for i in range(1, len(named[: MAX_OPTIONS - 1]) + 1):
                    extra = []
                    for j, g in enumerate(named, 1):
                        if j == i or g["part"] is None:
                            continue
                        name = f"names_part{g['part']}"
                        extra.append(
                            {
                                "label": ", ".join(g["sizes"])
                                if len(g["sizes"]) <= 4
                                else f"part {g['part']} of the names",
                                "value": [name],
                                "adds": {name: g["groups"]},
                                "description": f"From {g['from']}, e.g. a patient, mouse or batch. "
                                "Pick it if samples were collected in pairs or batches.",
                            }
                        )
                    by_key[str(i)] = [opts[0], *extra][:MAX_OPTIONS]
                if all(len(v) == 1 for v in by_key.values()):
                    settle(q, [], "nothing else")
                    continue
                item.update(by="groups", options_by=by_key, multi_select=True, options=by_key.get("1", opts))
                asked.append(item)
                continue
            else:
                opts += [
                    {"label": c, "value": [c], "description": "Groups: " + ", ".join(sheet[c])}
                    for c in sheet
                    if c != col
                ]
            if len(opts) == 1:
                settle(q, [], "nothing else")
                continue
        elif q.get("options"):
            multi = bool(q.get("multi_select", q.get("type") == "list" or qid == "extras"))
            opts = [dict(o) for o in q["options"] if o.get("value", "") is None or _valid_option(o, q)]
            if qid == "extras" and q.get("remembered"):
                mine = q["remembered"]
                for o in opts:
                    v = o.get("value") or {}
                    if v and all(
                        mine.get(k) == x or (isinstance(x, list) and set(x) <= set(mine.get(k) or []))
                        for k, x in v.items()
                    ):
                        o["label"] += " (your last run)"
        else:
            opts, multi = _generic(q)
        if qid == "project":
            sugg = q.get("suggested")
            opts = (
                [
                    {"label": str(sugg), "value": sugg, "description": "From your dataset's name."},
                    {
                        "label": f"{sugg}-{date.today().isoformat()}",
                        "value": f"{sugg}-{date.today().isoformat()}",
                        "description": "With today's date, to keep runs apart.",
                    },
                ]
                if sugg
                else []
            )
            if not opts:
                type_in.append({"id": qid, "label": q["label"], "question": q["ask"], "required": True})
                continue
        opts = _mark(opts, q, multi)[:MAX_OPTIONS]
        item["multi_select"] = multi
        item["options"] = opts
        if len(opts) >= 2:
            asked.append(item)
        elif len(opts) == 1:
            settle(q, opts[0]["value"], opts[0]["label"].replace(" (Recommended)", ""))
        else:
            type_in.append({"id": qid, "label": q["label"], "question": q["ask"], "required": q["required"]})

    # rounds of up to PER_ROUND; a question never shares a round with the one it depends on
    rounds: list[list[dict[str, Any]]] = []
    for item in asked:
        needs = {item.get("by"), item.get("when")} - {None}
        if not rounds or len(rounds[-1]) >= PER_ROUND or needs & {x["id"] for x in rounds[-1]}:
            rounds.append([])
        rounds[-1].append(item)
    return {"how": HOW, "rounds": rounds, "settled": settled, "type_in": type_in}


def _valid_option(o: dict[str, Any], q: dict[str, Any]) -> bool:
    """A file option is offered only if the pipeline still accepts its value."""
    v = o.get("value")
    choices = q.get("choices")
    if q["id"] == "extras" or not isinstance(choices, list):
        return True
    values = v if isinstance(v, list) else [v]
    return all(x in choices for x in values)


def labels(cfg: Settings, m: dict[str, Any]) -> dict[str, str]:
    """{question id: label}, for the plan's "Your choices"."""
    out: dict[str, str] = {}
    for q in spec_for(cfg, m)["questions"]:
        if q["id"] in ("groups", "extras"):
            if isinstance(q.get("labels"), dict):
                out.update({str(k): str(v) for k, v in q["labels"].items()})
            continue
        out[q["id"]] = str(q.get("label") or q["id"])
    return out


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


def _scalar(v: Any) -> bool:
    return isinstance(v, str | int | float) and not isinstance(v, bool)


def _titled(choices: list[Any], titles: dict[str, str], multi: bool) -> Any:
    """Form choices with titles (the spec's oneOf/anyOf of const + title) instead of a bare enum."""
    consts = [{"const": str(c), "title": titles.get(str(c), str(c))} for c in choices]

    def edit(schema: dict[str, Any]) -> None:
        target = schema.get("items", schema) if multi else schema
        target.pop("enum", None)
        target["anyOf" if multi else "oneOf"] = consts

    return edit


def form_fits(qs: dict[str, Any]) -> bool:
    """A one-page form can't change the control's options after a grouping is picked, so when the
    samples still need grouping (the `groups` question) the chat asks in rounds instead."""
    return not any(q["id"] == "groups" for q in qs["questions"])


def _extras_options(q: dict[str, Any]) -> list[dict[str, Any]]:
    return [o for o in q.get("options") or [] if isinstance(o.get("value"), dict) and o["value"]]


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
        if qid == "groups":
            continue  # see form_fits
        if qid == "extras":
            opts = _extras_options(q)
            if opts:
                mine = q.get("remembered") or {}
                ticked = [
                    o["label"]
                    for o in opts
                    if all(
                        mine.get(k) == x or (isinstance(x, list) and set(x) <= set(mine.get(k) or []))
                        for k, x in o["value"].items()
                    )
                ]
                meta["description"] = (
                    q["ask"] + " " + " ".join(f"{o['label']}: {o.get('description', '')}" for o in opts)
                )
                fields[qid] = (list[_enum([o["label"] for o in opts])], Field(default=ticked, **meta))  # type: ignore[misc]
            continue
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
        if qid == "genome" and choices and isinstance(sugg, str) and "_" in sugg:
            kind_ = sugg.split("_", 1)[0]  # the dataset's organism first, as in the chat
            choices = sorted(choices, key=lambda v: not str(v).startswith(kind_ + "_"))
        if choices:
            # the same words as the chat's clickable options (BSR's labels), not the raw values
            titles = {str(o["value"]): o["label"] for o in q.get("options") or [] if _scalar(o.get("value"))}
            if qid == "run_mode":
                titles = {**{k: v[0].upper() + v[1:] for k, v in RUN_MODES.items()}, **titles}
            titles[SKIP] = "Skip differential expression"
            if any(titles.get(str(c), str(c)) != str(c) for c in choices):
                meta["json_schema_extra"] = _titled(choices, titles, kind == "list")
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
    extras = next((q for q in qs["questions"] if q["id"] == "extras"), None)
    for qid, v in content.items():
        if qid in ("project", "run_mode"):
            continue
        if qid == "extras" and extras is not None:
            for o in _extras_options(extras):
                if o["label"] in (v or []):
                    for k, x in o["value"].items():
                        old = params.get(k)
                        params[k] = (
                            [*old, *[i for i in x if i not in old]]
                            if isinstance(old, list) and isinstance(x, list)
                            else x
                        )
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
    for q in qs["questions"]:
        labels_.update(q.get("labels") or {})
    lines = ["Your choices:", f"- {labels_.get('project', 'Project')}: {answers['project']}"]
    for qid, v in answers["params"].items():
        lines.append(f"- {labels_.get(qid, qid)}: {show(v)}")
    lines.append(f"- {labels_.get('run_mode', 'Run mode')}: {show(answers['run_mode'])}")
    return "\n".join(lines)
