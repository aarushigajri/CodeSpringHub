"""Calls to James's csp, the only way the Hub touches pipelines (decision B3).

csp prints one JSON object per command; exit 0 = ok, 2 = request refused ("errors"), 1 = failure.
The Hub never builds Slurm commands itself.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from ..core.config import Settings
from ..core.errors import BackendError, InvalidInput, NotFound, Timeout

DEFAULT_TIMEOUT = 60


def call(
    cfg: Settings, *args: str, timeout: int = DEFAULT_TIMEOUT, stdin: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Run one csp command. `stdin` is sent as JSON (csp plan - / csp submit - read the SPEC there)."""
    try:
        proc = subprocess.run(  # noqa: S603 - fixed program from settings, arguments are a list
            [str(cfg.csp_bin), *args],
            input=json.dumps(stdin) if stdin is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise Timeout(f"csp {args[0]} took longer than {timeout} s.") from e
    except OSError as e:
        raise BackendError("The pipeline tool (csp) could not be started.", "Tell BSR.") from e
    try:
        out: dict[str, Any] = json.loads(proc.stdout)
    except ValueError as e:
        raise BackendError(f"csp {args[0]} gave an unreadable reply.", "Tell BSR.") from e
    if proc.returncode not in (0, 2):
        raise BackendError(f"csp {args[0]} failed.", "Try again; if it keeps failing, tell BSR.")
    if proc.returncode == 2 or out.get("ok") is False:
        errors = [str(x) for x in out.get("errors", [])] or ["refused"]
        if any("unknown pipeline" in x.lower() or "no pipeline" in x.lower() for x in errors):
            raise NotFound("; ".join(errors), "List the pipelines with run_catalog.")
        if any(x.lower().startswith("no run ") for x in errors):
            raise NotFound("No such run.", "List your runs with run_status.")
        raise Refused(errors)
    return out


class Refused(InvalidInput):
    """csp refused the request; `errors` are its reasons, one per line."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def catalog(cfg: Settings) -> list[dict[str, Any]]:
    return list(call(cfg, "catalog").get("pipelines", []))


def describe(cfg: Settings, pipeline_id: str) -> dict[str, Any]:
    return dict(call(cfg, "describe", pipeline_id)["pipeline"])
