# Changelog

All notable changes, newest first. Versions follow semantic versioning (decision B6).

## 2.0.0.dev0 (unreleased)

- New v2 code base, built against the decision register.
- core/: settings (config.yaml plus CSH_ overrides), the reply envelope with fixed error codes and
  size limits, ULID request IDs, JSON Lines logs (app, audit, activity) in OpenTelemetry form,
  identity from the Unix login, and quiet first-use setup of each person's folders.
- tools/: the @hub_tool wrapper and hub_help.
- Public knowledge tools (E2): kb_search (SQLite full-text over page sections, rebuilt in memory when
  a page changes), kb_read (by section or page by page), kb_cores (close-match core names, starter
  note), kb_public_data (BSR references from `csp references`, csp v1.5.0 and later).
- Personal knowledge tools (E3): my_search and my_read over ~/CodeSpring (context page plus
  Markdown, text, PDF and Word documents; PDF/Word text cached per person), my_save (new notes or
  context-page edits, preview first, saved only after yes; earlier context kept in .history).
- Data access tools (E4): data_list, data_describe (card, missing fields, file summary by type,
  BSR pipelines that fit), data_preview (file listing; FASTQ summary from the first 10,000 reads:
  length, pairing, estimated count, mean Phred and % Q30, never sequences; first rows of CSV, TSV,
  text or Excel tables), data_register (card edits after a yes; marking sensitive is immediate).
  Dataset IDs are ds:<user>/<name>; sensitive datasets give summaries only.
- Execution tools (E5): run_catalog, run_plan, run_submit, run_status, run_outputs, run_logs,
  run_control, all through csp under the person's own account. run_plan builds csp's request from a
  dataset (its sample sheet, else FASTQ file names; groups and per-sample columns proposed in chat
  are marked), resolves dataset files for file inputs and path parameters, checks storage (input x 3
  for FASTQ pipelines, x 2 scRNA-seq, x 1 otherwise) and shows a preview; run_submit re-checks and
  refuses if the dataset changed. Paths are swapped for labels (<results>, ds:..., ~, <csp>).
- Inference (E6): infer_models lists BSR-approved models (csp pipelines with task inference and a
  complete model card) and shows one model's card. Models run through the run_ tools: run_plan refuses
  unapproved models and warns when the dataset's organism or assay is outside the intended use;
  run_outputs labels results as predictions and repeats the caution. run_catalog leaves models out.
  The proposed model card layout is in docs/model-card.md, to agree with James.
- Portal (H1-H6): each person's own web portal on the login node (127.0.0.1, one port), started by
  the new hub_open tool or by James's launcher (`codespring hub`, which calls
  codespringhub.portal_launch.open_portal, the same call as v1). Links work once and expire after 15
  minutes; the ticket travels in the #fragment and is stored only as a hash. Sign-in swaps it for an
  HttpOnly, SameSite=Strict session cookie; the server checks the Host header and needs an X-CSH
  header on every change. Pages follow the agreed mockup: Home is the "Your hub" node map (you in the
  middle, Datasets, Runs, Documents, Pipelines, Knowledge and Connection around you, a details panel
  with an action and "Ask Claude about this"); My space (context page editor with conflict check,
  earlier versions kept; document upload); Data (datasets, card editing, register with a folder
  picker over home plus portal.data_roots); Runs (view only: progress and logs); Pipelines;
  Knowledge (search, core facilities); Activity; Settings (connection checks). Dark and light
  themes; the map becomes a list at phone width. Reading goes through the same tools Claude uses
  (logged with hub.channel "portal"); portal changes are logged as portal actions with allowlisted
  fields only. No access log.
- CodeSpringApp stays separate: the launcher opens it (`codespring app`, or `codespring both` with the
  portal). The Hub never starts, stops or serves it; it only finds the running App and links to a
  run's results in it (the App project csp registered for that run). hub_open(target="app"), or a
  run's results, gives that link when the App is running and the launcher command otherwise.
  The "App" switch in the portal opens the App's own tab.
- data_register(action="start") and data_list now point to the portal's data page.
- New packages: fastapi (Python; httpx for tests only); react, react-dom, marked, dompurify, vite,
  @vitejs/plugin-react, typescript (portal, pinned in portal/package-lock.json).
- Runs are linked to their dataset, so data_describe lists them.
- Replies that are over the size limit keep one-item lists and shrink what is inside them.
- codespringhub-data: register a data folder from the shell (admin fallback; people use the portal).
- New package: openpyxl.
- core/plans: plan-then-yes store for anything that changes things (D6); plans expire after 2 hours
  and are refused if the target changed since the preview.
- New packages: pypdf, python-docx.
- Connect Claude: `codespring claude` in James's launcher gets Claude Desktop's settings from
  portal_launch.claude_config (SSH with the portal and CodeSpringApp ports forwarded; on a Mac through
  the reconnect helper, laptop/connect.py, carried over from v1), then claude_done records the setup
  and opens Settings. The portal's Connect Claude card (Settings, and the Home map's Connection node)
  shows not set up, waiting or connected, with manual and Claude Code settings. open_portal takes a page.
- Two-way run planning (Aarushi and James): run_questions asks the person's choices before a plan,
  and run_plan makes no plan until they were asked (questions_id).
  - Questions: project name, genome, sample groups (when the sheet has none), compare by, control,
    comparisons, covariates, pathway gene sets, optional tools (RSEM, Kallisto, FastQC on untrimmed
    reads, one multi-select `extras`), run mode. Each has a suggested answer and where it came from
    (their last run, their dataset, BSR, the pipeline).
  - Where they live: a file per pipeline (knowledge/bsr/shared/run-questions/, BSR edits it without
    code: wording, order, suggestions, and each option's label and description, as v1 had them) or
    `questions:` in the pipeline's csp description; other pipelines get an automatic list.
  - Samples come from the same place run_plan takes them: the pipeline's sample sheet, else a
    CodeSpringApp design matrix (sample, group columns, filename as R1,R2, lanes split by ';'), else
    the FASTQ names. With no groups, the Hub proposes groupings from the sample names (without the
    replicate number, or by name part: Pt1_ecto -> ecto/euto, or Pt1/Pt2/Pt3); control, comparisons
    and covariates follow the picked grouping (`options_by`), and another name part can be a
    covariate (`adds`).
  - How they're asked, best first: a form the chat app draws (MCP elicitation, Claude's chat apps on
    spec 2026-07-28 and Claude Code), with the suggestions filled in and BSR's option wording as
    titled choices, answers back as `data.answers`; else clickable rounds with Claude's own
    multiple-choice tool (`data.ask`: up to 3 questions a round, 2 to 4 options each, the recommended
    one first, never in the same round as a question it depends on; `settled` told, `type_in` typed);
    else the numbered list (`say`). No form while the samples need grouping: one page can't change the
    control's options after a grouping is picked.
  - run_plan lists "Your choices" apart from "BSR defaults (unchanged)" and ends "Start it, or tell
    me what to change." Answers to `remember` questions are kept in the person's own
    ~/.codespring/run-answers.json (0600), never in BSR's space.
- Open in Claude: portal buttons open Claude Desktop with a ready question typed in
  (`claude://claude.ai/new?q=...`); the person reads it and sends it. Home panels, a dataset ("Run a
  pipeline on this", "Check the reads"), a run (how it's doing, why it failed, or reading the
  results) and Connect ("Open Claude and ask"). Questions name Hub IDs only, never paths, and are
  copied too in case Claude Desktop isn't installed.
- Shared datasets: BSR's example datasets are cards in knowledge/bsr/shared/datasets/ with IDs
  ds:bsr/<name>. Everyone sees them in data_list (marked shared) and can describe, preview and run
  pipelines on them, with results in their own space as usual; nobody can change or re-register them
  through the Hub. First one: ds:bsr/rnaseq-example, the 6-sample mouse RNA-seq example, planned from
  its design matrix (treatment: control vs treated). The portal's Data page marks them "shared by BSR" with no edit form,
  and Home counts only the person's own datasets.
- Connect page (/connect) replaces the Settings card: status, the five steps, what changes on the
  laptop, other ways (by hand, Claude Code), privacy. claude_done now opens it. claude_config also
  returns the preference line, where to paste it and a marker; the launcher copies the line to the
  clipboard and adds it once to Claude Code's ~/.claude/CLAUDE.md. hub_open can link connect and about.
- Portal look from the approved front-page mockup: bundled fonts (Inter, Space Grotesk, JetBrains
  Mono; no web requests), the tagline in the top bar, hairlines instead of boxed cards, calmer node
  map, Connect and About Hub at the foot of the menu, and an About Hub page (/about).
- Open to everyone at CSHL, not only BSR's group: shared log and records folders are drop boxes
  (3773: add your own, list nothing), files stay 0640, config.yaml is 644. The Hub never writes into a
  log file or records folder that isn't the account's own, never follows a link there, and with
  unreadable settings still answers Claude with a hub_help that says to contact BSR.
- CodeSpringApp opens with one click again (as in v1): the Hub starts the person's App from the shared
  install if none is running and links in with a one-time ticket; the launcher's `codespring hub`
  tunnel carries the App's port too.
- New npm packages: @fontsource-variable/inter, @fontsource/space-grotesk, @fontsource/jetbrains-mono.
- Log clean-up (G5) is admin-only: `codespringhub --log-maintenance` makes the coming week's log
  day folders (so the admin owns them) and deletes expired app and audit logs, listing any it may
  not delete. People never delete logs through the Hub.
- knowledge/ migrated to Markdown with front matter; knowledge/cores.yaml replaces cshl_cores.yaml,
  support_contacts.yaml and each core's lab.yaml. scripts/migrate_v1_knowledge.py does the move.
- v1 code removed from this branch; it is kept on the `legacy/v1` branch and the `v1-final` tag.
