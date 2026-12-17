"""Configuration loading and validation for TOML files."""

from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from argus.models import Comparator, ProcessSpec
from argus.rules import Rule

KNOWN_COLLECTORS = frozenset({"cpu", "memory", "disk", "network", "sensors", "processes"})
KNOWN_METRICS = frozenset(
    {
        "cpu_percent",
        "load_avg_1",
        "load_avg_5",
        "load_avg_15",
        "memory_percent",
        "swap_percent",
        "disk_percent",
        "disk_read_mbps",
        "disk_write_mbps",
        "network_up_mbps",
        "network_down_mbps",
        "process_running",
        "process_cpu_percent",
        "process_memory_percent",
        "process_unresponsive",
    }
)
PROCESS_METRICS = frozenset(
    {
        "process_running",
        "process_cpu_percent",
        "process_memory_percent",
        "process_unresponsive",
    }
)
DISK_METRICS = frozenset({"disk_percent", "disk_read_mbps", "disk_write_mbps"})
TOP_LEVEL_KEYS = frozenset({"general", "monitoring", "collectors", "monitored_processes", "rules"})
GENERAL_KEYS = frozenset(
    {"database_path", "log_level", "retention_days", "incident_retention_days"}
)
MONITORING_KEYS = frozenset(
    {"interval_seconds", "enabled_collectors", "top_process_count", "unresponsive_after_seconds"}
)
COLLECTOR_KEYS = frozenset({"processes"})
PROCESS_COLLECTOR_KEYS = frozenset({"include_command_line"})
RULE_KEYS = frozenset(
    {
        "name",
        "metric",
        "operator",
        "warning",
        "critical",
        "target",
        "sustained",
        "recovery_samples",
        "cooldown_seconds",
    }
)
PROCESS_SPEC_KEYS = frozenset({"name", "pid", "cmdline_contains"})
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ConfigError(Exception):
    """Raised when a configuration file is missing or invalid."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("Invalid configuration:\n" + "\n".join(f"  - {e}" for e in errors))


@dataclass(frozen=True, slots=True)
class GeneralConfig:
    database_path: Path
    log_level: str
    retention_days: int
    incident_retention_days: int


@dataclass(frozen=True, slots=True)
class MonitoringConfig:
    interval_seconds: float
    enabled_collectors: tuple[str, ...]
    top_process_count: int
    unresponsive_after_seconds: float


@dataclass(frozen=True, slots=True)
class ProcessCollectorConfig:
    include_command_line: bool = False


@dataclass(frozen=True, slots=True)
class Config:
    general: GeneralConfig
    monitoring: MonitoringConfig
    processes: ProcessCollectorConfig
    rules: tuple[Rule, ...]
    process_specs: tuple[ProcessSpec, ...]
    source_path: Path | None = None

    def rule_by_name(self, name: str) -> Rule | None:
        """Return a rule by name, or ``None`` when it is not configured."""
        return next((rule for rule in self.rules if rule.name == name), None)


def default_database_path() -> Path:
    """Return the platform-appropriate default data directory."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "argus"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "argus.db"


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError as exc:
        raise ConfigError([f"{path}: cannot read file: {exc}"]) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError([f"{path}: invalid TOML: {exc}"]) from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{path}: top-level TOML value must be a table"])
    return data


def load_config(path: str | Path | None = None) -> Config:
    """Load a configuration file, or defaults when no file exists.

    When ``path`` is ``None``, ``./argus.toml`` is used if present. Relative paths
    inside the configuration resolve against the configuration file's directory.
    """
    if path is None:
        candidate = Path.cwd() / "argus.toml"
        if candidate.exists():
            path = candidate
        else:
            return parse_config({}, Path.cwd() / "argus.toml")
    config_path = Path(path).expanduser()
    if not config_path.is_absolute():
        config_path = (Path.cwd() / config_path).resolve()
    if not config_path.exists():
        raise ConfigError([f"{config_path}: file not found"])
    data = _load_toml(config_path)
    return parse_config(data, config_path)


def _table(
    data: Mapping[str, Any], key: str, errors: list[str], default: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    value = data.get(key, default)
    if value is None:
        return {}
    if not isinstance(value, dict):
        errors.append(f"[{key}] must be a table")
        return {}
    return value


def _keys(table: Mapping[str, Any], allowed: frozenset[str], label: str, errors: list[str]) -> None:
    for key in sorted(set(table) - allowed):
        errors.append(f"{label}: unknown key '{key}'")


def _number(value: Any, label: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{label} must be a number")
        return None
    return float(value)


def _integer(value: Any, label: str, errors: list[str]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(f"{label} must be an integer")
        return None
    return value


def _resolve_path(raw: str, source: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (source.parent / path).resolve()
    return path


def parse_config(data: Mapping[str, Any], source: Path) -> Config:
    """Validate parsed TOML data and return a frozen configuration."""
    errors: list[str] = []
    if not isinstance(data, dict):
        raise ConfigError([f"{source}: top-level TOML value must be a table"])

    unknown_top = sorted(set(data) - TOP_LEVEL_KEYS)
    for key in unknown_top:
        errors.append(f"unknown top-level key '{key}'")

    general_raw = _table(data, "general", errors)
    _keys(general_raw, GENERAL_KEYS, "[general]", errors)

    monitoring_raw = _table(data, "monitoring", errors)
    _keys(monitoring_raw, MONITORING_KEYS, "[monitoring]", errors)

    collectors_raw = _table(data, "collectors", errors)
    _keys(collectors_raw, COLLECTOR_KEYS, "[collectors]", errors)
    process_collector_raw = _table(collectors_raw, "processes", errors)
    _keys(process_collector_raw, PROCESS_COLLECTOR_KEYS, "[collectors.processes]", errors)

    # General settings with defaults.
    database_raw = general_raw.get("database_path")
    if database_raw is None:
        database_path = default_database_path()
    elif isinstance(database_raw, str) and database_raw.strip():
        database_path = _resolve_path(database_raw, source)
    else:
        errors.append("[general].database_path must be a non-empty string")
        database_path = default_database_path()

    log_level_raw = general_raw.get("log_level", "INFO")
    if not isinstance(log_level_raw, str):
        errors.append("[general].log_level must be a string")
        log_level = "INFO"
    else:
        log_level = log_level_raw.strip().upper()
        if log_level not in LOG_LEVELS:
            errors.append(f"[general].log_level must be one of {', '.join(sorted(LOG_LEVELS))}")
            log_level = "INFO"

    retention = _integer(general_raw.get("retention_days", 7), "[general].retention_days", errors)
    if retention is None:
        retention = 7
    elif retention <= 0 or retention > 3650:
        errors.append("[general].retention_days must be between 1 and 3650")
        retention = 7

    incident_retention = _integer(
        general_raw.get("incident_retention_days", 90),
        "[general].incident_retention_days",
        errors,
    )
    if incident_retention is None:
        incident_retention = 90
    elif incident_retention <= 0 or incident_retention > 3650:
        errors.append("[general].incident_retention_days must be between 1 and 3650")
        incident_retention = 90

    # Monitoring settings with defaults.
    interval_raw = _number(
        monitoring_raw.get("interval_seconds", 5),
        "[monitoring].interval_seconds",
        errors,
    )
    interval = 5.0 if interval_raw is None else interval_raw
    if interval <= 0 or interval > 86400:
        errors.append("[monitoring].interval_seconds must be between 0 and 86400")
        interval = 5.0

    collectors_raw = monitoring_raw.get("enabled_collectors", sorted(KNOWN_COLLECTORS))
    if not isinstance(collectors_raw, list) or not all(
        isinstance(item, str) for item in collectors_raw
    ):
        errors.append("[monitoring].enabled_collectors must be an array of strings")
        collectors: tuple[str, ...] = tuple(sorted(KNOWN_COLLECTORS))
    else:
        collectors = tuple(collectors_raw)
        unknown = sorted(set(collectors) - KNOWN_COLLECTORS)
        for name in unknown:
            errors.append(f"[monitoring].enabled_collectors: unknown collector '{name}'")
        if len(set(collectors)) != len(collectors):
            errors.append("[monitoring].enabled_collectors contains duplicates")
        if not collectors:
            errors.append("[monitoring].enabled_collectors must contain at least one collector")

    top_process_count = _integer(
        monitoring_raw.get("top_process_count", 5),
        "[monitoring].top_process_count",
        errors,
    )
    if top_process_count is None:
        top_process_count = 5
    elif not 1 <= top_process_count <= 100:
        errors.append("[monitoring].top_process_count must be between 1 and 100")
        top_process_count = 5

    unresponsive_raw = _number(
        monitoring_raw.get("unresponsive_after_seconds", 10),
        "[monitoring].unresponsive_after_seconds",
        errors,
    )
    unresponsive_after = 10.0 if unresponsive_raw is None else unresponsive_raw
    if unresponsive_after <= 0 or unresponsive_after > 3600:
        errors.append("[monitoring].unresponsive_after_seconds must be between 0 and 3600")
        unresponsive_after = 10.0

    include_command_line = process_collector_raw.get("include_command_line", False)
    if not isinstance(include_command_line, bool):
        errors.append("[collectors.processes].include_command_line must be true or false")
        include_command_line = False

    # Monitored processes.
    specs: list[ProcessSpec] = []
    raw_specs = data.get("monitored_processes", [])
    if not isinstance(raw_specs, list):
        errors.append("[[monitored_processes]] must be an array of tables")
        raw_specs = []
    seen_targets: set[str] = set()
    for index, raw in enumerate(raw_specs):
        label = f"monitored_processes[{index}]"
        if not isinstance(raw, dict):
            errors.append(f"{label} must be a table")
            continue
        _keys(raw, PROCESS_SPEC_KEYS, label, errors)
        proc_name = raw.get("name")
        proc_pid = raw.get("pid")
        proc_cmdline = raw.get("cmdline_contains")
        provided = [item for item in (proc_name, proc_pid, proc_cmdline) if item is not None]
        if len(provided) != 1:
            errors.append(f"{label}: exactly one of name, pid, or cmdline_contains is required")
            continue
        if proc_name is not None and (not isinstance(proc_name, str) or not proc_name.strip()):
            errors.append(f"{label}.name must be a non-empty string")
            continue
        if proc_pid is not None and (
            isinstance(proc_pid, bool) or not isinstance(proc_pid, int) or proc_pid <= 0
        ):
            errors.append(f"{label}.pid must be a positive integer")
            continue
        if proc_cmdline is not None and (not isinstance(proc_cmdline, str) or not proc_cmdline):
            errors.append(f"{label}.cmdline_contains must be a non-empty string")
            continue
        spec = ProcessSpec(
            name=proc_name,
            pid=proc_pid,
            cmdline_contains=proc_cmdline,
        )
        if spec.target in seen_targets:
            errors.append(f"{label}: duplicate process target '{spec.target}'")
            continue
        seen_targets.add(spec.target)
        specs.append(spec)

    # Rules.
    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list):
        errors.append("[[rules]] must be an array of tables")
        raw_rules = []
    rules: list[Rule] = []
    seen_names: set[str] = set()
    for index, raw in enumerate(raw_rules):
        label = f"rules[{index}]"
        if not isinstance(raw, dict):
            errors.append(f"{label} must be a table")
            continue
        _keys(raw, RULE_KEYS, label, errors)
        rule_name = raw.get("name")
        rule_metric = raw.get("metric")
        operator_raw = raw.get("operator")
        warning = _number(raw.get("warning"), f"{label}.warning", errors)
        critical = _number(raw.get("critical"), f"{label}.critical", errors)
        target = raw.get("target")
        sustained = _integer(raw.get("sustained", 3), f"{label}.sustained", errors)
        recovery = _integer(raw.get("recovery_samples", 3), f"{label}.recovery_samples", errors)
        cooldown = _integer(raw.get("cooldown_seconds", 300), f"{label}.cooldown_seconds", errors)

        if not isinstance(rule_name, str) or not rule_name.strip():
            errors.append(f"{label}.name must be a non-empty string")
            rule_name = ""
        elif rule_name in seen_names:
            errors.append(f"{label}: duplicate rule name '{rule_name}'")
        else:
            seen_names.add(rule_name)
        if not isinstance(rule_metric, str) or rule_metric not in KNOWN_METRICS:
            errors.append(f"{label}.metric must be one of: {', '.join(sorted(KNOWN_METRICS))}")
            rule_metric = ""
        if not isinstance(operator_raw, str):
            errors.append(f"{label}.operator must be a string")
            operator = Comparator.GT
        else:
            try:
                operator = Comparator(operator_raw)
            except ValueError:
                errors.append(
                    f"{label}.operator must be one of: {', '.join(c.value for c in Comparator)}"
                )
                operator = Comparator.GT

        if warning is None or critical is None:
            sustained = 3 if sustained is None else sustained
            recovery = 3 if recovery is None else recovery
            cooldown = 300 if cooldown is None else cooldown
            continue

        if sustained is None or sustained < 1:
            errors.append(f"{label}.sustained must be a positive integer")
            sustained = 3
        if recovery is None or recovery < 1:
            errors.append(f"{label}.recovery_samples must be a positive integer")
            recovery = 3
        if cooldown is None or cooldown < 0:
            errors.append(f"{label}.cooldown_seconds must be zero or positive")
            cooldown = 300

        if target is not None and not isinstance(target, str):
            errors.append(f"{label}.target must be a string when provided")
            target = None
        if target is None and (rule_metric in PROCESS_METRICS or rule_metric in DISK_METRICS):
            errors.append(f"{label}.target is required for metric '{rule_metric}'")
        if target is not None and (
            rule_metric not in PROCESS_METRICS and rule_metric not in DISK_METRICS
        ):
            errors.append(f"{label}.target is only valid for disk and process metrics")

        if operator in (Comparator.EQ, Comparator.NE):
            if warning != critical:
                errors.append(f"{label}: warning and critical must be equal for {operator_raw}")
        elif operator in (Comparator.LT, Comparator.LE):
            if not warning > critical:
                errors.append(f"{label}: for {operator_raw}, warning must be greater than critical")
        elif not warning < critical:
            errors.append(f"{label}: warning must be less than critical for {operator_raw}")

        rules.append(
            Rule(
                name=rule_name,
                metric=rule_metric,
                operator=operator,
                warning=warning,
                critical=critical,
                target=target,
                sustained=sustained,
                recovery_samples=recovery,
                cooldown_seconds=cooldown,
            )
        )

    # Process metrics require a matching monitored process target.
    for rule in rules:
        if rule.metric in PROCESS_METRICS and rule.target not in seen_targets:
            errors.append(f"rule '{rule.name}': target '{rule.target}' has no monitored process")

    if errors:
        raise ConfigError(errors)

    return Config(
        general=GeneralConfig(
            database_path=database_path,
            log_level=log_level,
            retention_days=retention,
            incident_retention_days=incident_retention,
        ),
        monitoring=MonitoringConfig(
            interval_seconds=interval,
            enabled_collectors=collectors,
            top_process_count=top_process_count,
            unresponsive_after_seconds=unresponsive_after,
        ),
        processes=ProcessCollectorConfig(include_command_line=include_command_line),
        rules=tuple(rules),
        process_specs=tuple(specs),
        source_path=source,
    )
