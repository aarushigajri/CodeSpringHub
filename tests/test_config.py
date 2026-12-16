from pathlib import Path

import pytest

from codespringhub.core.config import ConfigError, load_settings


def test_defaults_without_a_file(tmp_path):
    s = load_settings(env={}, install_root=tmp_path)
    assert s.host_mode == "cluster"
    assert s.login_node == "bamdev1"
    assert s.limits.max_reply_chars == 20000
    assert s.plan_ttl_seconds == 7200
    assert s.var_dir == tmp_path / "var"
    assert s.tool_enabled("anything")


def test_file_then_env_override(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("host_mode: vm\nlimits:\n  max_reply_chars: 5000\nflags:\n  run_submit: false\n")
    s = load_settings(
        config_file=f,
        env={"CSH_LIMITS__MAX_TABLE_ROWS": "10", "CSH_FLAGS__KB_SEARCH": "off", "CSH_LOGIN_NODE": "bamdev2"},
        install_root=tmp_path,
    )
    assert s.host_mode == "vm"
    assert s.limits.max_reply_chars == 5000
    assert s.limits.max_table_rows == 10
    assert s.login_node == "bamdev2"
    assert not s.tool_enabled("run_submit")
    assert not s.tool_enabled("kb_search")


def test_example_file_matches_defaults(tmp_path):
    example = Path(__file__).resolve().parents[1] / "config" / "config.example.yaml"
    assert load_settings(config_file=example, env={}, install_root=tmp_path) == load_settings(
        env={}, install_root=tmp_path
    )


@pytest.mark.parametrize(
    ("text", "env", "message"),
    [
        ("colour: blue\n", {}, "unknown setting"),
        ("host_mode: laptop\n", {}, "host_mode"),
        ("limits:\n  max_files: 0\n", {}, "positive"),
        ("limits: [1]\n", {}, "mapping"),
        ("{bad yaml", {}, "not valid YAML"),
        ("", {"CSH_LIMITS__MAX_FILES": "many"}, "whole number"),
        ("", {"CSH_NOPE": "1"}, "unknown setting"),
        ("", {"CSH_FLAGS__X": "maybe"}, "true or false"),
    ],
)
def test_bad_settings_are_refused(tmp_path, text, env, message):
    f = tmp_path / "c.yaml"
    f.write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_settings(config_file=f, env=env, install_root=tmp_path)


def test_named_file_must_exist(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_settings(config_file=tmp_path / "missing.yaml", env={}, install_root=tmp_path)
