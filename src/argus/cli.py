"""Command-line interface for ARGUS."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import psutil

from argus import __version__
from argus.collectors import SystemCollector
from argus.config import Config, ConfigError, load_config
from argus.models import Incident, IncidentEvent, MetricSnapshot, ProcessSpec
from argus.reporting.json_output import (
    event_to_dict,
    incident_to_dict,
    render_incident_json,
    snapshot_to_dict,
)
from argus.reporting.markdown import render_incident_markdown
from argus.reporting.terminal import (
    render_cycle_line,
    render_incident_terminal,
    render_status,
)
from argus.service import ArgusService, CycleResult
from argus.simulate import SCENARIOS, build_synthetic_snapshot
from argus.storage import Repository, StorageError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2
EXIT_STORAGE = 3

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="argus",
        description="Lightweight system monitoring and incident reporting.",
    )
    parser.add_argument("--version", action="version", version=f"argus {__version__}")
    parser.add_argument("--config", type=Path, default=None, help="path to argus.toml")
    parser.add_argument("--log-level", choices=LOG_LEVELS, default=None)
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="emit machine-readable output where supported",
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    common.add_argument("--log-level", choices=LOG_LEVELS, default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", parents=[common], help="show a live system snapshot")
    status.add_argument("--simulate", choices=SCENARIOS, default=None)
    status.set_defaults(func=cmd_status)

    monitor = commands.add_parser(
        "monitor", parents=[common], help="collect metrics and detect incidents"
    )
    monitor.add_argument("--interval", type=float, default=None, help="seconds between cycles")
    monitor.add_argument("--once", action="store_true", help="run a single cycle and exit")
    monitor.add_argument("--duration", type=float, default=None, help="stop after N seconds")
    monitor.add_argument(
        "--simulate",
        nargs="?",
        const="cpu",
        choices=SCENARIOS,
        default=None,
        help="use labelled synthetic data (optionally cpu|disk|process|mixed)",
    )
    monitor.add_argument(
        "--prune-every",
        type=int,
        default=30,
        help="run retention pruning every N cycles (default: 30)",
    )
    monitor.set_defaults(func=cmd_monitor)

    processes = commands.add_parser(
        "processes", parents=[common], help="show top or monitored processes"
    )
    processes.add_argument("--name", help="show processes matching this exact name")
    processes.add_argument("--top", type=int, default=None, help="number of top processes")
    processes.add_argument("--simulate", choices=SCENARIOS, default=None)
    processes.set_defaults(func=cmd_processes)

    metrics = commands.add_parser("metrics", parents=[common], help="show stored metric samples")
    metrics.add_argument("--limit", type=int, default=20)
    metrics.set_defaults(func=cmd_metrics)

    incidents = commands.add_parser(
        "incidents", parents=[common], help="list and inspect incidents"
    )
    incident_commands = incidents.add_subparsers(dest="incident_command", required=True)
    incident_list = incident_commands.add_parser("list", parents=[common], help="list incidents")
    incident_list.add_argument("--limit", type=int, default=20)
    incident_list.add_argument("--state", choices=("active", "recovered"))
    incident_list.set_defaults(func=cmd_incidents_list)
    incident_show = incident_commands.add_parser("show", parents=[common], help="show one incident")
    incident_show.add_argument("incident_id")
    incident_show.add_argument(
        "--format", choices=("terminal", "json", "markdown"), default="terminal"
    )
    incident_show.add_argument("--output")
    incident_show.set_defaults(func=cmd_incidents_show)
    incident_export = incident_commands.add_parser(
        "export", parents=[common], help="export one incident"
    )
    incident_export.add_argument("incident_id")
    incident_export.add_argument(
        "--format", choices=("terminal", "json", "markdown"), default="markdown"
    )
    incident_export.add_argument("--output", type=Path, default=None)
    incident_export.set_defaults(func=cmd_incidents_export)

    report = commands.add_parser(
        "report", parents=[common], help="show the latest or a specific incident report"
    )
    report.add_argument("incident_id", nargs="?", default=None)
    report.add_argument("--format", choices=("terminal", "json", "markdown"), default=None)
    report.add_argument("--output", type=Path, default=None)
    report.set_defaults(func=cmd_report)

    config_parser = commands.add_parser(
        "config", parents=[common], help="inspect or validate configuration"
    )
    config_commands = config_parser.add_subparsers(dest="config_command", required=True)
    config_validate = config_commands.add_parser(
        "validate", parents=[common], help="validate a TOML configuration"
    )
    config_validate.set_defaults(func=cmd_config_validate)

    doctor = commands.add_parser(
        "doctor", parents=[common], help="run environment and collection checks"
    )
    doctor.set_defaults(func=cmd_doctor)

    maintenance = commands.add_parser(
        "maintenance", parents=[common], help="apply retention pruning"
    )
    maintenance.add_argument("--dry-run", action="store_true", help="report without deleting")
    maintenance.set_defaults(func=cmd_maintenance)

    return parser


def _json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )


def _collect(
    config: Config,
    simulate: str | None,
    specs: tuple[ProcessSpec, ...] | None = None,
    top: int | None = None,
    include_command_line: bool | None = None,
) -> MetricSnapshot:
    if simulate is not None:
        return build_synthetic_snapshot(simulate)
    return SystemCollector().collect(
        config.process_specs if specs is None else specs,
        config.monitoring.top_process_count if top is None else top,
        config.processes.include_command_line
        if include_command_line is None
        else include_command_line,
    )


def _repository(config: Config) -> Repository:
    repository = Repository(config.general.database_path)
    repository.initialize()
    return repository


def _human_bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _config_summary(config: Config) -> dict[str, Any]:
    return {
        "source": str(config.source_path) if config.source_path else None,
        "database_path": str(config.general.database_path),
        "log_level": config.general.log_level,
        "retention_days": config.general.retention_days,
        "incident_retention_days": config.general.incident_retention_days,
        "interval_seconds": config.monitoring.interval_seconds,
        "enabled_collectors": list(config.monitoring.enabled_collectors),
        "top_process_count": config.monitoring.top_process_count,
        "unresponsive_after_seconds": config.monitoring.unresponsive_after_seconds,
        "include_command_line": config.processes.include_command_line,
        "rules": [
            {
                "name": rule.name,
                "metric": rule.metric,
                "operator": rule.operator.value,
                "warning": rule.warning,
                "critical": rule.critical,
                "target": rule.target,
                "sustained": rule.sustained,
                "recovery_samples": rule.recovery_samples,
                "cooldown_seconds": rule.cooldown_seconds,
            }
            for rule in config.rules
        ],
        "monitored_processes": [
            {
                "target": spec.target,
                "name": spec.name,
                "pid": spec.pid,
                "cmdline_contains": spec.cmdline_contains,
            }
            for spec in config.process_specs
        ],
    }


def _report_text(
    incident: Incident,
    events: list[IncidentEvent] | None,
    output_format: str,
) -> str:
    if output_format == "json":
        return render_incident_json(incident, events)
    if output_format == "markdown":
        return render_incident_markdown(incident, events)
    return render_incident_terminal(incident, events)


def _write(text: str, output: Path | None) -> None:
    if output is None:
        print(text)
        return
    output.write_text(text, encoding="utf-8")
    print(f"argus: wrote {output}", file=sys.stderr)


def cmd_status(args: argparse.Namespace, config: Config) -> int:
    snapshot = _collect(config, args.simulate)
    if _json(args):
        print(json.dumps(snapshot_to_dict(snapshot), indent=2, default=str))
    else:
        print(render_status(snapshot))
    if snapshot.cpu is None and snapshot.memory is None:
        return EXIT_ERROR
    return EXIT_OK


def cmd_monitor(args: argparse.Namespace, config: Config) -> int:
    interval = args.interval if args.interval is not None else config.monitoring.interval_seconds
    if interval <= 0:
        print("argus: --interval must be greater than zero", file=sys.stderr)
        return EXIT_CONFIG
    if args.duration is not None and args.duration < 0:
        print("argus: --duration cannot be negative", file=sys.stderr)
        return EXIT_CONFIG
    if args.prune_every < 1:
        print("argus: --prune-every must be at least 1", file=sys.stderr)
        return EXIT_CONFIG

    service = ArgusService(config)
    stop_event = threading.Event()

    def _handle_stop(_signum: int, _frame: object) -> None:
        stop_event.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)

    def emit(result: CycleResult) -> None:
        if _json(args):
            print(
                json.dumps(
                    {
                        "type": "cycle",
                        "timestamp": result.snapshot.timestamp.isoformat(),
                        "synthetic": result.snapshot.synthetic,
                        "snapshot": snapshot_to_dict(result.snapshot),
                        "incidents": [incident.id for incident in result.evaluation.incidents],
                        "events": [event_to_dict(event) for event in result.evaluation.events],
                    },
                    default=str,
                ),
                flush=True,
            )
            for incident in result.evaluation.incidents:
                print(
                    json.dumps(
                        {
                            "type": "incident",
                            "incident": incident_to_dict(incident),
                        },
                        default=str,
                    ),
                    flush=True,
                )
            return
        print(render_cycle_line(result.snapshot), flush=True)
        for incident in result.evaluation.incidents:
            events = [
                event for event in result.evaluation.events if event.incident_id == incident.id
            ]
            print(render_incident_terminal(incident, events))
            print()

    try:
        return service.run(
            interval=interval,
            once=args.once,
            duration=args.duration,
            simulate=args.simulate,
            stop_event=stop_event,
            emit=emit,
            prune_every=args.prune_every,
        )
    except StorageError as exc:
        print(f"argus: storage error: {exc}", file=sys.stderr)
        return EXIT_STORAGE


def cmd_processes(args: argparse.Namespace, config: Config) -> int:
    if args.top is not None and args.top < 1:
        print("argus: --top must be at least 1", file=sys.stderr)
        return EXIT_CONFIG
    specs = (ProcessSpec(name=args.name),) if args.name else ()
    snapshot = _collect(
        config,
        args.simulate,
        specs=specs,
        top=args.top,
        include_command_line=False,
    )
    processes = snapshot.processes.matches if specs else snapshot.processes.top
    if _json(args):
        print(
            json.dumps(
                {
                    "count": len(processes),
                    "synthetic": snapshot.synthetic,
                    "processes": [asdict(proc) for proc in processes],
                },
                indent=2,
                default=str,
            )
        )
    elif not processes:
        target = f" matching '{args.name}'" if args.name else ""
        print(f"No processes{target}.")
    else:
        header = f"Processes ({len(processes)})"
        if args.name:
            header += f" matching '{args.name}'"
        print(header)
        print(f"{'PID':<9} {'NAME':<24} {'CPU%':>7} {'MEM%':>7}  STATUS")
        for proc in processes:
            cpu = "?" if proc.cpu_percent is None else f"{proc.cpu_percent:.1f}"
            memory = "?" if proc.memory_percent is None else f"{proc.memory_percent:.1f}"
            print(f"{proc.pid:<9} {proc.name[:24]:<24} {cpu:>7} {memory:>7}  {proc.status}")
    return EXIT_OK


def cmd_metrics(args: argparse.Namespace, config: Config) -> int:
    if args.limit < 1:
        print("argus: --limit must be at least 1", file=sys.stderr)
        return EXIT_CONFIG
    repository = _repository(config)
    rows = repository.recent_metrics(args.limit)
    if _json(args):
        print(json.dumps(rows, indent=2, default=str))
        return EXIT_OK
    if not rows:
        print("No metrics recorded yet. Run `argus monitor` first.")
        return EXIT_OK
    print(f"Latest {len(rows)} metric sample(s) from {rows[0]['hostname']}")
    print(f"{'timestamp':<24} {'CPU':>7} {'MEM':>7} {'SWAP':>7}  {'DISKS':<28} UPTIME")
    for row in rows:
        cpu = (
            f"{row['cpu']['percent']:.1f}%"
            if row["cpu"] and row["cpu"]["percent"] is not None
            else "?"
        )
        memory = (
            f"{row['memory']['percent']:.1f}%"
            if row["memory"] and row["memory"]["percent"] is not None
            else "?"
        )
        swap = (
            f"{row['swap']['percent']:.1f}%"
            if row["swap"] and row["swap"]["percent"] is not None
            else "?"
        )
        disks = (
            ", ".join(
                f"{disk.get('mount')}:{disk.get('percent', 0):.1f}%" for disk in row["disks"][:2]
            )
            or "?"
        )
        uptime = "?"
        if row["uptime_seconds"] is not None:
            uptime = f"{row['uptime_seconds'] / 3600:.2f}h"
        print(
            f"{row['timestamp'].isoformat():<24} {cpu:>7} {memory:>7} {swap:>7}  "
            f"{disks[:28]:<28} {uptime}"
        )
    return EXIT_OK


def cmd_incidents_list(args: argparse.Namespace, config: Config) -> int:
    if args.limit < 1:
        print("argus: --limit must be at least 1", file=sys.stderr)
        return EXIT_CONFIG
    incidents = _repository(config).list_incidents(args.limit, args.state)
    if _json(args):
        print(json.dumps([incident_to_dict(incident) for incident in incidents], indent=2))
        return EXIT_OK
    if not incidents:
        print("No incidents recorded.")
        return EXIT_OK
    print(f"{'ID':<14} {'STARTED':<24} {'SEVERITY':<10} {'STATE':<10} RULE")
    for incident in incidents:
        print(
            f"{incident.id[:12]:<14} {incident.started_at.isoformat():<24} "
            f"{incident.severity.value:<10} {incident.state.value:<10} {incident.rule_name}"
        )
    return EXIT_OK


def _load_incident(repository: Repository, incident_id: str) -> Incident | None:
    incident = repository.get_incident(incident_id)
    if incident is None:
        print(f"argus: incident '{incident_id}' not found", file=sys.stderr)
        return None
    return incident


def _output_format(args: argparse.Namespace) -> str:
    if _json(args):
        return "json"
    return args.format or "terminal"


def cmd_incidents_show(args: argparse.Namespace, config: Config) -> int:
    repository = _repository(config)
    incident = _load_incident(repository, args.incident_id)
    if incident is None:
        return EXIT_ERROR
    events = repository.incident_events(incident.id)
    _write(_report_text(incident, events, _output_format(args)), args.output)
    return EXIT_OK


def cmd_incidents_export(args: argparse.Namespace, config: Config) -> int:
    repository = _repository(config)
    incident = _load_incident(repository, args.incident_id)
    if incident is None:
        return EXIT_ERROR
    events = repository.incident_events(incident.id)
    _write(_report_text(incident, events, _output_format(args)), args.output)
    return EXIT_OK


def cmd_report(args: argparse.Namespace, config: Config) -> int:
    repository = _repository(config)
    if args.incident_id is not None:
        incident = _load_incident(repository, args.incident_id)
        if incident is None:
            return EXIT_ERROR
    else:
        incidents = repository.list_incidents(limit=1)
        if not incidents:
            print("No incidents recorded.")
            return EXIT_OK
        incident = incidents[0]
    events = repository.incident_events(incident.id)
    output_format = _output_format(args)
    _write(_report_text(incident, events, output_format), args.output)
    return EXIT_OK


def cmd_config_validate(args: argparse.Namespace, config: Config) -> int:
    summary = _config_summary(config)
    if _json(args):
        print(json.dumps(summary, indent=2))
        return EXIT_OK
    print(f"Configuration OK: {summary['source'] or 'built-in defaults'}")
    print(f"  Database: {summary['database_path']}")
    print(f"  Interval: {summary['interval_seconds']}s")
    print(f"  Collectors: {', '.join(summary['enabled_collectors'])}")
    if summary["monitored_processes"]:
        targets = ", ".join(item["target"] for item in summary["monitored_processes"])
        print(f"  Monitored processes: {targets}")
    else:
        print("  Monitored processes: none")
    if summary["rules"]:
        print(f"  Rules ({len(summary['rules'])}):")
        for rule in summary["rules"]:
            target = f" on {rule['target']}" if rule["target"] else ""
            print(
                f"    - {rule['name']}: {rule['metric']}{target} "
                f"{rule['operator']} {rule['warning']}/{rule['critical']}, "
                f"sustained {rule['sustained']}, recovery {rule['recovery_samples']}, "
                f"cooldown {rule['cooldown_seconds']}s"
            )
    else:
        print("  Rules: none (metrics collected, no incidents detected)")
    return EXIT_OK


def _doctor_checks(config: Config) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, critical: bool = True) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "critical": critical})

    add("python", sys.version_info >= (3, 11), sys.version.split()[0])
    add("psutil", True, getattr(psutil, "__version__", "unknown"))
    add(
        "config",
        True,
        str(config.source_path) if config.source_path else "built-in defaults",
    )

    database_path = config.general.database_path
    if database_path.exists():
        try:
            integrity = Repository(database_path).integrity_check()
            add(
                "database",
                integrity == "ok",
                f"{integrity}, {_human_bytes(database_path.stat().st_size)}",
            )
        except StorageError as exc:
            add("database", False, str(exc))
    else:
        writable = database_path.parent.exists() and os.access(database_path.parent, os.W_OK)
        add(
            "database",
            writable,
            "not initialized; will be created on first monitor"
            if writable
            else "parent directory is not writable",
            critical=False,
        )

    try:
        snapshot = SystemCollector().collect(
            config.process_specs,
            config.monitoring.top_process_count,
            config.processes.include_command_line,
        )
    except Exception as exc:  # pragma: no cover - SystemCollector isolates sources
        add("collection", False, str(exc))
        return checks

    add(
        "cpu",
        snapshot.cpu is not None,
        f"{snapshot.cpu.percent:.1f}%" if snapshot.cpu else "unavailable",
    )
    add(
        "memory",
        snapshot.memory is not None,
        f"{snapshot.memory.percent:.1f}%" if snapshot.memory else "unavailable",
    )
    add("disk", bool(snapshot.disks), f"{len(snapshot.disks)} mount(s)")
    add(
        "network",
        snapshot.network is not None,
        "available" if snapshot.network else "unavailable",
    )
    add(
        "processes",
        "processes" not in snapshot.errors,
        f"{len(snapshot.processes.top)} top process(s)",
    )
    if snapshot.sensors.available:
        add("sensors", True, f"{len(snapshot.sensors.readings)} reading(s)", critical=False)
    else:
        add(
            "sensors",
            True,
            f"unavailable: {snapshot.sensors.reason}",
            critical=False,
        )
    for name, message in sorted(snapshot.errors.items()):
        add(f"collector:{name}", False, message, critical=False)
    return checks


def cmd_doctor(args: argparse.Namespace, config: Config) -> int:
    checks = _doctor_checks(config)
    if _json(args):
        print(json.dumps({"checks": checks}, indent=2))
    else:
        print("ARGUS doctor")
        for check in checks:
            if not check["ok"]:
                level = "FAIL" if check["critical"] else "WARN"
            elif check["critical"]:
                level = "OK"
            else:
                level = "WARN"
            print(f"  {check['name']:<26} {level:<4} {check['detail']}")
        failures = [check for check in checks if not check["ok"] and check["critical"]]
        warnings = [
            check
            for check in checks
            if (check["ok"] and not check["critical"])
            or (not check["ok"] and not check["critical"])
        ]
        print(
            f"\nResult: {'PASS' if not failures else 'FAIL'} "
            f"({len(failures)} error(s), {len(warnings)} warning(s))"
        )
    return (
        EXIT_OK
        if not any(not check["ok"] and check["critical"] for check in checks)
        else EXIT_ERROR
    )


def cmd_maintenance(args: argparse.Namespace, config: Config) -> int:
    repository = _repository(config)
    counts = repository.prune(
        config.general.retention_days,
        config.general.incident_retention_days,
        dry_run=args.dry_run,
    )
    verb = "Would prune" if args.dry_run else "Pruned"
    if _json(args):
        print(json.dumps({"dry_run": args.dry_run, **counts}, indent=2))
    else:
        print(
            f"{verb} {counts['metrics']} metric(s), {counts['incidents']} incident(s), "
            f"{counts['events']} event(s)."
        )
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"argus: configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    _configure_logging(args.log_level or config.general.log_level)
    try:
        return args.func(args, config)
    except ConfigError as exc:
        print(f"argus: configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except StorageError as exc:
        print(f"argus: storage error: {exc}", file=sys.stderr)
        return EXIT_STORAGE
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # keep CLI failures readable; traceback is logged
        logging.getLogger("argus").exception("unexpected failure")
        print(f"argus: unexpected error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
