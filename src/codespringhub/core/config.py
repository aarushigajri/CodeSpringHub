"""Settings: one config.yaml per install, overridable by environment variables (decision B5).

Look-up order, last wins:
    1. built-in defaults (the same values as config/config.example.yaml)
    2. <install>/config/config.yaml, or the file named by CODESPRINGHUB_CONFIG
    3. environment variables CSH_<KEY>, with "__" between levels (CSH_LIMITS__MAX_REPLY_CHARS=10000)

The install folder is CODESPRINGHUB_HOME, or the folder this package was installed from.
Secrets are never read from here; `paths.secrets_file` only names where they live.
"""

from __future__ import annotations

import copy
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml

ENV_PREFIX = "CSH_"
HostMode = Literal["cluster", "vm"]

DEFAULTS: dict[str, Any] = {
    "host_mode": "cluster",
    "login_node": "bamdev1",
    "environment": "dev",
    "paths": {
        "var_dir": "var",
        "knowledge_dir": "knowledge",
        "csp_bin": "/grid/bsr/data/data/bsr_readable_data/pipelines/current/bin/csp",
        "codespringapp_dir": "/grid/bsr/data/data/bsr_readable_data/CodeSpringSuite/CodeSpringApp",
        "secrets_file": "",
    },
    "user_space": {"visible_dir": "~/CodeSpring", "hidden_dir": "~/.codespring"},
    "limits": {"max_reply_chars": 20000, "max_table_rows": 50, "max_read_lines": 2000, "max_files": 200},
    "timeouts": {"plan_ttl_seconds": 7200, "link_ttl_seconds": 900},
    "logging": {"app_retention_days": 90, "audit_retention_days": 365},
    "portal": {
        "port_base": 41000,
        "ssh_host": "",
        "public_url": "",
        "data_roots": [],
    },
    "flags": {},
}


class ConfigError(ValueError):
    """The settings file or an override is invalid. Raised at start-up, never mid-call."""


@dataclass(frozen=True)
class Limits:
    max_reply_chars: int
    max_table_rows: int
    max_read_lines: int
    max_files: int


@dataclass(frozen=True)
class Settings:
    install_root: Path
    host_mode: HostMode
    login_node: str
    environment: str
    var_dir: Path
    knowledge_dir: Path
    csp_bin: Path
    secrets_file: Path | None
    user_visible_dir: str
    user_hidden_dir: str
    limits: Limits
    plan_ttl_seconds: int
    link_ttl_seconds: int
    app_retention_days: int
    audit_retention_days: int
    portal_port_base: int = 41000
    portal_ssh_host: str = ""
    portal_public_url: str = ""
    data_roots: tuple[Path, ...] = ()
    codespringapp_dir: Path = Path("/grid/bsr/data/data/bsr_readable_data/CodeSpringSuite/CodeSpringApp")
    flags: Mapping[str, bool] = field(default_factory=dict)

    def tool_enabled(self, name: str) -> bool:
        """I5: a tool is on unless the install's flags switch it off."""
        return self.flags.get(name, True)


def default_install_root() -> Path:
    env = os.environ.get("CODESPRINGHUB_HOME")
    if env:
        return Path(env).expanduser().resolve()
    # src/codespringhub/core/config.py -> the install (repository) folder
    return Path(__file__).resolve().parents[3]


def _merge(base: dict[str, Any], extra: Mapping[str, Any], where: str) -> None:
    for key, value in extra.items():
        if key not in base:
            raise ConfigError(f"{where}: unknown setting {key!r}")
        if isinstance(base[key], dict) and key != "flags":
            if not isinstance(value, Mapping):
                raise ConfigError(f"{where}: {key!r} must be a mapping")
            _merge(base[key], value, f"{where}.{key}")
        else:
            base[key] = value


def _coerce(raw: str, like: Any, name: str) -> Any:
    if isinstance(like, bool):
        low = raw.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
        raise ConfigError(f"{name}: expected true or false, got {raw!r}")
    if isinstance(like, int):
        try:
            return int(raw)
        except ValueError as e:
            raise ConfigError(f"{name}: expected a whole number, got {raw!r}") from e
    return raw


def _apply_env(data: dict[str, Any], env: Mapping[str, str]) -> None:
    for name, raw in env.items():
        if not name.startswith(ENV_PREFIX):
            continue
        keys = name[len(ENV_PREFIX) :].lower().split("__")
        node: Any = data
        for key in keys[:-1]:
            if not isinstance(node, dict) or key not in node:
                raise ConfigError(f"{name}: unknown setting")
            node = node[key]
        last = keys[-1]
        if keys[0] == "flags" and len(keys) == 2:
            node[last] = _coerce(raw, True, name)
        elif not isinstance(node, dict) or last not in node or isinstance(node[last], dict):
            raise ConfigError(f"{name}: unknown setting")
        else:
            node[last] = _coerce(raw, node[last], name)


def _path(root: Path, value: str) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else (root / p)


def _positive(data: Mapping[str, Any], section: str) -> None:
    for key, value in data[section].items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ConfigError(f"{section}.{key} must be a positive whole number")


def load_settings(
    config_file: Path | None = None,
    env: Mapping[str, str] | None = None,
    install_root: Path | None = None,
) -> Settings:
    """Read and check the settings. Raises ConfigError with a readable message."""
    env = os.environ if env is None else env
    root = install_root or default_install_root()
    data = copy.deepcopy(DEFAULTS)

    path = config_file or (
        Path(env["CODESPRINGHUB_CONFIG"])
        if env.get("CODESPRINGHUB_CONFIG")
        else root / "config" / "config.yaml"
    )
    if path.is_file():
        try:
            loaded = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError as e:
            raise ConfigError(f"{path}: not valid YAML ({e})") from e
        except OSError as e:
            # Every CSHL account runs the Hub, so the settings file must be readable by all (no secrets
            # live in it; they go in paths.secrets_file).
            raise ConfigError(
                f"{path}: can't be read by this account ({e.strerror}); it must be readable by all"
            ) from e
        if not isinstance(loaded, dict):
            raise ConfigError(f"{path}: must be a mapping of settings")
        _merge(data, loaded, str(path))
    elif config_file is not None:
        raise ConfigError(f"{path}: file not found")

    _apply_env(data, env)

    if data["host_mode"] not in ("cluster", "vm"):
        raise ConfigError("host_mode must be cluster or vm")
    for section in ("limits", "timeouts", "logging"):
        _positive(data, section)
    flags = data["flags"]
    if not isinstance(flags, dict) or not all(isinstance(v, bool) for v in flags.values()):
        raise ConfigError("flags must map tool names to true or false")

    portal = data["portal"]
    roots = portal["data_roots"]
    if isinstance(roots, str):
        roots = [r for r in roots.split(",") if r.strip()]
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        raise ConfigError("portal.data_roots must be a list of folders")
    if not all(Path(r.strip()).expanduser().is_absolute() for r in roots):
        raise ConfigError("portal.data_roots must be absolute folders")
    if not isinstance(portal["port_base"], int) or not 1024 <= portal["port_base"] <= 45000:
        raise ConfigError("portal.port_base must be a whole number from 1024 to 45000")

    paths = data["paths"]
    return Settings(
        install_root=root,
        host_mode=data["host_mode"],
        login_node=str(data["login_node"]),
        environment=str(data["environment"]),
        var_dir=_path(root, paths["var_dir"]),
        knowledge_dir=_path(root, paths["knowledge_dir"]),
        csp_bin=_path(root, paths["csp_bin"]),
        secrets_file=_path(root, paths["secrets_file"]) if paths["secrets_file"] else None,
        user_visible_dir=str(data["user_space"]["visible_dir"]),
        user_hidden_dir=str(data["user_space"]["hidden_dir"]),
        limits=Limits(**data["limits"]),
        plan_ttl_seconds=data["timeouts"]["plan_ttl_seconds"],
        link_ttl_seconds=data["timeouts"]["link_ttl_seconds"],
        app_retention_days=data["logging"]["app_retention_days"],
        audit_retention_days=data["logging"]["audit_retention_days"],
        portal_port_base=portal["port_base"],
        portal_ssh_host=str(portal["ssh_host"] or data["login_node"]),
        portal_public_url=str(portal["public_url"]).rstrip("/"),
        data_roots=tuple(Path(r.strip()).expanduser() for r in roots),
        codespringapp_dir=_path(root, paths["codespringapp_dir"]),
        flags=dict(flags),
    )


@cache
def settings() -> Settings:
    """The process-wide settings, read once at start-up."""
    return load_settings()
