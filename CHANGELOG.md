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
- core/plans: plan-then-yes store for anything that changes things (D6); plans expire after 2 hours
  and are refused if the target changed since the preview.
- New packages: pypdf, python-docx.
- knowledge/ migrated to Markdown with front matter; knowledge/cores.yaml replaces cshl_cores.yaml,
  support_contacts.yaml and each core's lab.yaml. scripts/migrate_v1_knowledge.py does the move.
- v1 code removed from this branch; it is kept on the `legacy/v1` branch and the `v1-final` tag.
