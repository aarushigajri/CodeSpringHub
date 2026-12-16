# Architecture

## One call, end to end

```text
Claude Desktop (laptop)
  └─ SSH (person's own key) ─► bamdev1: codespringhub (runs as the person)          C1, C3
        └─ MCP tool call ─► @hub_tool wrapper                                           tools/registry.py
              1. request ID (ULID), user from the Unix login                            G4, C3
              2. first call: create ~/CodeSpring, ~/.codespring, BSR space              E1, F1, F2
              3. tool → services/ → csp, files, indexes                                 B3
              4. reply envelope {ok, data, say, next, refs, warnings, request_id}       D3, D4
              5. fit to 20,000 characters                                               D5
              6. audit + activity log, allowlisted inputs only                          G2, G3
```

## Rules enforced in code, not just in Claude's instructions (D8)

| Rule | Where |
| --- | --- |
| Identity is the Unix login only | `core/identity.py` |
| Anything that starts work or changes files needs a confirmed plan (2 h) | services (with run_ and my_save) |
| Replies never exceed the size limit | `core/envelope.fit` |
| Logs never hold chat, question text, document text or results | `core/logging.allowed_args` |
| Unfinished tools can be switched off per install | `config.yaml` flags |

## Where things live

| What | Where |
| --- | --- |
| Install settings | `config/config.yaml` (template `config/config.example.yaml`) |
| App and audit logs | `var/logs/{app,audit}/<date>/<user>.jsonl` |
| Person's activity, indexes, plans | `var/users/<user>/` |
| Person's notes and documents | `~/CodeSpring/` |
| Person's settings, keys, csp runs | `~/.codespring/` |
| Pipelines | csp's shared install; the Hub keeps no copy |

## Moving to the VM

Set `host_mode: vm`. That changes the portal address, links and paths only (C5). Rebuild the
environment from `uv.lock` with the same uv version.
