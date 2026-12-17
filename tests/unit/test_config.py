"""Configuration parsing and validation tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import write_config

from argus.config import ConfigError, default_database_path, load_config, parse_config


def test_defaults_when_config_is_empty(tmp_path):
    config = parse_config({}, tmp_path / "argus.toml")
    assert config.monitoring.interval_seconds == 5
    assert set(config.monitoring.enabled_collectors) == {
        "cpu",
        "memory",
        "disk",
        "network",
        "sensors",
        "processes",
    }
    assert config.rules == ()
    assert config.process_specs == ()
    assert config.general.database_path.name == "argus.db"


def test_rule_by_name(tmp_path):
    config = parse_config(
        {
            "rules": [
                {
                    "name": "CPU",
                    "metric": "cpu_percent",
                    "operator": ">",
                    "warning": 80,
                    "critical": 95,
                }
            ]
        },
        tmp_path / "argus.toml",
    )
    assert config.rule_by_name("CPU").metric == "cpu_percent"
    assert config.rule_by_name("missing") is None


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ({"general": {"database_path": 123}}, "non-empty string"),
        ({"general": {"database_path": ""}}, "non-empty string"),
        ({"general": {"log_level": 5}}, "log_level must be a string"),
        ({"general": {"retention_days": 3651}}, "retention_days"),
        ({"monitoring": {"enabled_collectors": "cpu"}}, "array of strings"),
        ({"monitoring": {"enabled_collectors": ["cpu", 1]}}, "array of strings"),
        ({"monitoring": {"top_process_count": 0}}, "top_process_count"),
        ({"monitoring": {"unresponsive_after_seconds": 0}}, "unresponsive_after_seconds"),
        ({"collectors": {"processes": 3}}, "[processes] must be a table"),
        ({"collectors": {"processes": {"include_command_line": "yes"}}}, "include_command_line"),
        ({"monitored_processes": ["bad"]}, "must be a table"),
        ({"monitored_processes": [{"cmdline_contains": 3}]}, "cmdline_contains"),
        ({"rules": ["bad"]}, "must be a table"),
        (
            {
                "rules": [
                    {
                        "name": "",
                        "metric": "cpu_percent",
                        "warning": 1,
                        "critical": 2,
                    }
                ]
            },
            "name must be a non-empty string",
        ),
        (
            {
                "rules": [
                    {
                        "name": "R",
                        "metric": "cpu_percent",
                        "operator": 3,
                        "warning": 1,
                        "critical": 2,
                    }
                ]
            },
            "operator must be a string",
        ),
        (
            {
                "rules": [
                    {
                        "name": "R",
                        "metric": "cpu_percent",
                        "warning": "x",
                        "critical": 2,
                    }
                ]
            },
            "warning must be a number",
        ),
        (
            {
                "rules": [
                    {
                        "name": "R",
                        "metric": "cpu_percent",
                        "warning": 1,
                        "critical": 2,
                        "sustained": 0,
                    }
                ]
            },
            "sustained must be a positive integer",
        ),
        (
            {
                "rules": [
                    {
                        "name": "R",
                        "metric": "cpu_percent",
                        "warning": 1,
                        "critical": 2,
                        "recovery_samples": 0,
                    }
                ]
            },
            "recovery_samples",
        ),
        (
            {
                "rules": [
                    {
                        "name": "R",
                        "metric": "cpu_percent",
                        "warning": 1,
                        "critical": 2,
                        "cooldown_seconds": -1,
                    }
                ]
            },
            "cooldown_seconds",
        ),
        ({"unknown_top": 1}, "unknown top-level key"),
    ],
)
def test_invalid_config_values_are_rejected(tmp_path, body, needle):
    with pytest.raises(ConfigError) as exc:
        parse_config(body, tmp_path / "argus.toml")
    assert needle in str(exc.value)


def test_default_database_path_uses_xdg_on_linux(monkeypatch, tmp_path):
    monkeypatch.setattr("argus.config.sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert default_database_path() == tmp_path / "xdg" / "argus.db"


def test_load_config_discovers_argus_toml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "argus.toml").write_text("[monitoring]\ninterval_seconds = 2\n", encoding="utf-8")
    assert load_config().monitoring.interval_seconds == 2


def test_load_config_defaults_without_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert load_config().monitoring.interval_seconds == 5
    source = Path(__file__).parents[2] / "examples" / "argus.toml"
    config = load_config(source)
    assert len(config.rules) == 4
    assert {rule.metric for rule in config.rules} >= {
        "cpu_percent",
        "memory_percent",
        "disk_percent",
        "disk_write_mbps",
    }
    assert config.general.retention_days == 7
    assert config.monitoring.interval_seconds == 5


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path / "nope.toml")
    assert "file not found" in str(exc.value)


def test_invalid_toml(tmp_path):
    path = write_config(tmp_path, "this is not toml [[[")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "invalid TOML" in str(exc.value)


def test_relative_database_path_resolves_against_config_dir(tmp_path):
    path = write_config(tmp_path, '[general]\ndatabase_path = "data/argus.db"\n')
    config = load_config(path)
    assert config.general.database_path == (tmp_path / "data" / "argus.db").resolve()


def test_unknown_top_level_and_section_keys(tmp_path):
    body = """
[general]
database_path = "x.db"
bogus = 1

[monitoring]
interval_seconds = 5
unknown = 2

[collectors]
bogus = 1
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "unknown top-level key" in message or "unknown key" in message


def _body_dict(body: str) -> dict:
    import tomllib

    return tomllib.loads(body)


def test_unknown_collector_metric_and_operator(tmp_path):
    body = """
[monitoring]
enabled_collectors = ["cpu", "bogus"]

[[rules]]
name = "Bad"
metric = "bogus_metric"
operator = "~"
warning = 10
critical = 20
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "unknown collector 'bogus'" in message
    assert "metric must be one of" in message
    assert "operator must be one of" in message


def test_duplicate_rule_names_and_unknown_rule_keys(tmp_path):
    body = """
[[rules]]
name = "Same"
metric = "cpu_percent"
operator = ">"
warning = 10
critical = 20

[[rules]]
name = "Same"
metric = "memory_percent"
operator = ">"
warning = 10
critical = 20

[[rules]]
name = "Extra"
metric = "cpu_percent"
operator = ">"
warning = 10
critical = 20
bogus = 1
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "duplicate rule name" in message
    assert "unknown key 'bogus'" in message


def test_disk_rule_requires_target_and_non_disk_rule_rejects_target(tmp_path):
    body = """
[[rules]]
name = "Disk"
metric = "disk_percent"
operator = ">"
warning = 90
critical = 95

[[rules]]
name = "CPU with target"
metric = "cpu_percent"
operator = ">"
warning = 80
critical = 95
target = "/"
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "target is required for metric 'disk_percent'" in message
    assert "target is only valid for disk and process metrics" in message


def test_process_rule_requires_monitored_target(tmp_path):
    body = """
[[rules]]
name = "Worker missing"
metric = "process_running"
operator = "=="
warning = 0
critical = 0
target = "name:worker"
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "target 'name:worker' has no monitored process" in str(exc.value)


def test_process_specs_and_targets(tmp_path):
    body = """
[[monitored_processes]]
name = "worker"

[[monitored_processes]]
pid = 4242

[[monitored_processes]]
cmdline_contains = "python --serve"

[[rules]]
name = "Worker CPU"
metric = "process_cpu_percent"
operator = ">"
warning = 80
critical = 95
target = "name:worker"
sustained = 2
"""
    config = parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert [spec.target for spec in config.process_specs] == [
        "name:worker",
        "pid:4242",
        "cmd:python --serve",
    ]
    assert config.rules[0].target == "name:worker"


def test_process_spec_requires_exactly_one_selector(tmp_path):
    body = """
[[monitored_processes]]
name = "worker"
pid = 1
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "exactly one of name, pid, or cmdline_contains" in str(exc.value)


def test_duplicate_process_targets(tmp_path):
    body = """
[[monitored_processes]]
name = "worker"

[[monitored_processes]]
name = "worker"
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "duplicate process target" in str(exc.value)


def test_operator_threshold_semantics(tmp_path):
    valid_lt = """
[[rules]]
name = "Low CPU"
metric = "cpu_percent"
operator = "<"
warning = 90
critical = 80
"""
    config = parse_config(_body_dict(valid_lt), tmp_path / "argus.toml")
    assert config.rules[0].operator.value == "<"

    invalid_gt = (
        valid_lt.replace('operator = "<"', 'operator = ">"')
        .replace("warning = 90", "warning = 95")
        .replace("critical = 80", "critical = 80")
    )
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(invalid_gt), tmp_path / "argus.toml")
    assert "warning must be less than critical" in str(exc.value)

    invalid_eq = """
[[rules]]
name = "Missing"
metric = "process_running"
operator = "=="
warning = 0
critical = 1
target = "name:x"
"""
    # target error also present; the threshold error must still be reported.
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(invalid_eq), tmp_path / "argus.toml")
    assert "warning and critical must be equal" in str(exc.value)


def test_numeric_bounds_and_types(tmp_path):
    body = """
[general]
retention_days = 0
incident_retention_days = 0
log_level = "verbose"

[monitoring]
interval_seconds = 0
top_process_count = 0
unresponsive_after_seconds = -1
enabled_collectors = []
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "retention_days must be between" in message
    assert "incident_retention_days must be between" in message
    assert "interval_seconds must be between" in message
    assert "top_process_count must be between" in message
    assert "unresponsive_after_seconds must be between" in message
    assert "log_level must be one of" in message
    assert "at least one collector" in message


def test_booleans_are_not_integers(tmp_path):
    body = """
[general]
retention_days = true
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "retention_days must be an integer" in str(exc.value)


def test_non_numeric_thresholds_and_missing_thresholds(tmp_path):
    body = """
[[rules]]
name = "Bad numbers"
metric = "cpu_percent"
operator = ">"
warning = "high"
critical = 20
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "warning must be a number" in str(exc.value)

    body2 = """
[[rules]]
name = "Missing critical"
metric = "cpu_percent"
operator = ">"
warning = 10
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body2), tmp_path / "argus.toml")
    assert "critical must be a number" in str(exc.value)


def test_invalid_process_spec_types(tmp_path):
    body = """
[[monitored_processes]]
pid = 0

[[monitored_processes]]
name = 3
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "pid must be a positive integer" in message
    assert "name must be a non-empty string" in message


def test_non_list_rules_and_processes(tmp_path):
    body = """
rules = "nope"
monitored_processes = "nope"
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    message = str(exc.value)
    assert "[[rules]] must be an array" in message
    assert "[[monitored_processes]] must be an array" in message


def test_collectors_must_not_be_empty_or_duplicated(tmp_path):
    body = """
[monitoring]
enabled_collectors = ["cpu", "cpu"]
"""
    with pytest.raises(ConfigError) as exc:
        parse_config(_body_dict(body), tmp_path / "argus.toml")
    assert "contains duplicates" in str(exc.value)
