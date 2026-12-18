# CodeSpringHub v2

The MCP server and portal that connect Claude to Cold Spring Harbor Laboratory's own knowledge,
people's own notes and data, and BSR's pipelines on the cluster. Claude calls it as "BSR's Agent".

Every design choice is recorded in the decision register (sections A to I, with a spec card per
tool). Code is written only against decided rows. See `docs/architecture.md` for how the pieces fit.

v1 lives on the `legacy/v1` branch and the `v1-final` tag.

## Layout

```text
src/codespringhub/
  core/        settings, identity, reply envelope, errors, IDs, logs, first-use setup
  services/    the real work, shared by the tools and the portal
  tools/       what Claude sees: one module per category (hub_, kb_, my_, data_, run_, infer_)
  portal/      the portal's web server: sign-in, JSON API, the built pages (CodeSpringApp is linked, not served)
  portal_launch.py  the launcher's calls: open_portal() for `codespring hub`; claude_config() and
                    claude_done() for `codespring claude`
  server.py    the MCP server (stdio)
portal/                      the portal's pages (React, TypeScript, Vite); built into portal/dist
config/config.example.yaml   copy to config/config.yaml in each install
knowledge/                   BSR's and the core facilities' pages (lab knowledge never goes to GitHub)
tests/
```

## Develop

uv and Python 3.12 live in the shared tools folder, so every install uses the same ones:

```bash
export PATH=/grid/bsr/data/data/bsr_readable_data/CodeSpringHub-tools/bin:$PATH
export UV_PYTHON_INSTALL_DIR=/grid/bsr/data/data/bsr_readable_data/CodeSpringHub-tools/python
uv sync                 # exact versions from uv.lock
uv run pytest           # tests
uv run ruff check && uv run ruff format --check && uv run mypy
uv run pre-commit install   # once per clone: the same checks before every commit
uv run codespringhub --list-tools
scripts/build-portal.sh     # the portal's pages (needs Node 20+; loads nodejs/22.21.0 if needed)
```

The portal runs per person on the login node (127.0.0.1 only), started by `hub_open`, which hands
out one-time links. To work on the pages, run a portal and `PORTAL_PORT=<its port> npm run dev` in
`portal/`.

Claude connects to the Hub over SSH (stdio). On a laptop, `codespring claude` (James's launcher) sets
up key-based SSH once, adds **BSR Agent** to Claude Desktop (on a Mac through `laptop/connect.py`, which
reconnects after sleep or a network change), puts the instruction line ("use the BSR Agent connector
first") on the clipboard to paste into Claude's Instructions (Settings, Your Claude), adds that line once to
Claude Code's `~/.claude/CLAUDE.md` (marked, so a re-run updates it), and opens the portal's Connect
page. That page shows Not connected, Waiting for Claude or Connected, the steps, the same settings by
hand and the Claude Code commands.

Logs are cleaned only by the admin's daily job, never by people (not even their own):

```bash
uv run codespringhub --log-maintenance
```

It makes the next week's app and audit day folders, so the admin owns them and may delete anyone's
file in them, then deletes logs past their retention (app 90 days, audit 365). Files it may not
delete (in a folder someone else made) are listed and kept.

## Installs

| Install | Folder | Who |
| --- | --- | --- |
| v2-dev | `CodeSpringHub-v2-dev` (a working clone on the `v2` branch) | Aarushi and James |
| v2 (pilot) | `CodeSpringHub-v2/releases/<tag>` with a `current` link | pilot users |

Releases are read-only folders, like csp's; rolling back means switching `current` (decision I4).

v2-dev is shared by its developers through the bioinformatics group: everything outside `var/` is
group-writable (`2775` folders, `664` files) and git keeps new objects group-writable
(`core.sharedRepository=group`). /grid has no per-person ACLs, so this means anyone whose group is
bioinformatics can change the code every Hub user runs. Each developer, once:

```bash
git config --global --add safe.directory /grid/bsr/data/data/bsr_readable_data/CodeSpringHub-v2-dev
```

and `umask 002` in the shell before working there, so new files stay editable by the other
developer. Changes still go to GitHub (`v2` branch) and the checks must pass before a push.
Only hosting changes between the cluster and the VM: set `host_mode` in `config/config.yaml`.

### Permissions (every install)

Everyone at CSHL runs the Hub under their own account, most of them outside the bioinformatics group,
so an install must be open to them without exposing anyone's records:

| Path | Mode | Why |
| --- | --- | --- |
| code, `.venv`, `knowledge/`, `portal/dist` | readable by all (v2-dev: also group-writable) | the Hub runs as each person |
| `config/config.yaml` | `644` | read at start-up by every account; no secrets in it (`paths.secrets_file` holds those) |
| `var/` | `2771` | others may pass through, not list |
| `var/logs/`, its stream and day folders, `var/users/` | `3773` | drop boxes: anyone adds their own file or folder, only the group lists, sticky so nobody removes others' |
| log files, `var/users/<user>/` | `640`, `2750` | the person and BSR's group only |

The Hub never writes into a log file or uses a records folder that isn't the account's own (someone
could make one in a drop box first). If the settings can't be read, it still answers Claude, with one
`hub_help` that says to contact BSR. Check an install with
`find <install> \( -type f ! -perm -o=r -o -type d ! -perm -o=rx \) -not -path '*/var*'` (should print nothing).
