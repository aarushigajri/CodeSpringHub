import datetime as dt
import json

from codespringhub.core import logging as hublog


def test_allowed_args_keeps_only_the_allowlist():
    args = {"topic": "runs", "query": "my secret question", "ids": [1, 2, 3], "n": 5, "long": "z" * 500}
    out = hublog.allowed_args(args, ("topic", "ids", "n", "long", "absent"))
    assert out == {"topic": "runs", "ids": "<list of 3>", "n": 5, "long": "z" * 120}
    assert "query" not in out


def test_record_fields(cfg):
    when = dt.datetime(2026, 12, 16, 15, 4, 5, 123000, tzinfo=dt.UTC)
    rec = hublog.record(cfg, "tool call", {"enduser.id": "u"}, when=when)
    assert rec["timestamp"] == "2026-12-16T15:04:05.123Z"
    assert rec["schema_version"] == 1
    assert rec["severity_number"] == 9
    assert rec["resource"]["service.name"] == "codespringhub"
    assert rec["attributes"] == {"enduser.id": "u"}


def test_write_streams(cfg):
    when = dt.datetime(2026, 12, 16, tzinfo=dt.UTC)
    rec = hublog.record(cfg, "x", {}, when=when)
    assert hublog.write(cfg, "audit", "alice", rec)
    assert hublog.write(cfg, "audit", "alice", rec)
    assert hublog.write(cfg, "activity", "alice", rec)
    audit = cfg.var_dir / "logs" / "audit" / "2026-12-16" / "alice.jsonl"
    lines = audit.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["body"] == "x"
    assert (cfg.var_dir / "users" / "alice" / "activity.jsonl").is_file()
    assert oct(audit.stat().st_mode & 0o777) in ("0o640", "0o600")


def test_write_failure_does_not_raise(cfg, capsys):
    cfg.var_dir.parent.mkdir(parents=True, exist_ok=True)
    cfg.var_dir.write_text("a file where the folder should be")
    assert hublog.write(cfg, "app", "alice", hublog.record(cfg, "x", {})) is False
    assert "log not written" in capsys.readouterr().err


def test_prune_by_retention(cfg):
    for stream, day in (
        ("app", "2026-01-01"),
        ("app", "2026-12-01"),
        ("audit", "2025-06-01"),
        ("audit", "2026-01-01"),
    ):
        (cfg.var_dir / "logs" / stream / day).mkdir(parents=True)
    removed = hublog.prune(cfg, today=dt.date(2026, 12, 16))
    assert sorted(p.name for p in removed) == ["2025-06-01", "2026-01-01"]
    assert (cfg.var_dir / "logs" / "audit" / "2026-01-01").is_dir()
    assert (cfg.var_dir / "logs" / "app" / "2026-12-01").is_dir()


def test_day_folders_are_shared_with_the_group(cfg):
    """Several people write into the same day's audit folder (like v1's var/events)."""
    rec = hublog.record(cfg, "tool call", {"event.name": "tool.call"}, "INFO")
    assert hublog.write(cfg, "audit", "alice", rec)
    day = next((cfg.var_dir / "logs" / "audit").iterdir())
    for folder in (day, day.parent, day.parent.parent):
        assert folder.stat().st_mode & 0o7777 == hublog.SHARED_DIR_MODE, folder
    assert hublog.write(cfg, "audit", "bob", rec)  # second writer reuses the folder untouched
    assert day.stat().st_mode & 0o7777 == hublog.SHARED_DIR_MODE
