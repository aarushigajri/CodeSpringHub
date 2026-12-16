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
  note), kb_public_data (BSR references from csp; interim until csp has a references command).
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
- Runs are linked to their dataset, so data_describe lists them.
- Replies that are over the size limit keep one-item lists and shrink what is inside them.
- codespringhub-data: register a data folder from the shell until the portal's folder picker exists.
- New package: openpyxl.
- core/plans: plan-then-yes store for anything that changes things (D6); plans expire after 2 hours
  and are refused if the target changed since the preview.
- New packages: pypdf, python-docx.
- knowledge/ migrated to Markdown with front matter; knowledge/cores.yaml replaces cshl_cores.yaml,
  support_contacts.yaml and each core's lab.yaml. scripts/migrate_v1_knowledge.py does the move.
- v1 code removed from this branch; it is kept on the `legacy/v1` branch and the `v1-final` tag.
