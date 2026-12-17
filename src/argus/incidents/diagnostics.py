"""Incident diagnostics.

The module deliberately keeps two lists separate: observations are measurements
from this cycle, while hypotheses are unconfirmed explanations. Reports never
state a root cause unless the caller supplies evidence, which ARGUS does not do.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from argus.models import Incident, MetricSnapshot, ProcessTargetState
from argus.rules import Rule


def _bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _num(value: float | None, digits: int = 1) -> str:
    return "unknown" if value is None else f"{value:.{digits}f}"


def _top_processes(snapshot: MetricSnapshot, limit: int = 5) -> list[dict[str, Any]]:
    ordered = sorted(
        snapshot.processes.top,
        key=lambda item: (item.cpu_percent or 0.0, item.memory_percent or 0.0),
        reverse=True,
    )
    return [
        {
            "pid": proc.pid,
            "name": proc.name,
            "cpu_percent": proc.cpu_percent,
            "memory_percent": proc.memory_percent,
            "status": proc.status,
        }
        for proc in ordered[:limit]
    ]


def _cpu_facts(snapshot: MetricSnapshot, rule: Rule, value: float | None) -> list[str]:
    facts = [
        f"CPU utilization is {_num(value)}% against a warning threshold of "
        f"{rule.warning:.1f}% and a critical threshold of {rule.critical:.1f}%."
    ]
    if snapshot.cpu is not None:
        loads = [
            f"{_num(snapshot.cpu.load1, 2)}",
            f"{_num(snapshot.cpu.load5, 2)}",
            f"{_num(snapshot.cpu.load15, 2)}",
        ]
        facts.append(
            f"Load averages (1/5/15): {loads[0]}/{loads[1]}/{loads[2]} on "
            f"{snapshot.cpu.cores if snapshot.cpu.cores is not None else 'unknown'} logical CPUs."
        )
    top = sorted(
        snapshot.processes.top,
        key=lambda item: (item.cpu_percent or 0.0, item.memory_percent or 0.0),
        reverse=True,
    )[:3]
    if top:
        facts.append(
            "Highest CPU consumers: "
            + "; ".join(
                f"{proc.name} (pid {proc.pid}, {_num(proc.cpu_percent)}% CPU)" for proc in top
            )
            + "."
        )
    return facts


def _memory_facts(snapshot: MetricSnapshot, rule: Rule, value: float | None) -> list[str]:
    facts = [
        f"Memory utilization is {_num(value)}% against a warning threshold of "
        f"{rule.warning:.1f}% and a critical threshold of {rule.critical:.1f}%."
    ]
    memory = snapshot.memory
    if memory is not None:
        facts.append(
            f"Memory: {_bytes(memory.used_bytes)} used of {_bytes(memory.total_bytes)} "
            f"({_bytes(memory.available_bytes)} available)."
        )
    if snapshot.swap is not None:
        facts.append(
            f"Swap: {_bytes(snapshot.swap.used_bytes)} used of "
            f"{_bytes(snapshot.swap.total_bytes)} ({snapshot.swap.percent:.1f}%)."
        )
    top = sorted(
        snapshot.processes.top,
        key=lambda item: (item.memory_percent or 0.0, item.cpu_percent or 0.0),
        reverse=True,
    )[:3]
    if top:
        facts.append(
            "Highest memory consumers: "
            + "; ".join(
                f"{proc.name} (pid {proc.pid}, {_num(proc.memory_percent)}% memory)" for proc in top
            )
            + "."
        )
    return facts


def _disk_facts(snapshot: MetricSnapshot, rule: Rule, value: float | None) -> list[str]:
    facts = [
        f"{rule.target or 'the target filesystem'} utilization is {_num(value)}% against "
        f"a warning threshold of {rule.warning:.1f}% and a critical threshold of "
        f"{rule.critical:.1f}%."
    ]
    disk = next((item for item in snapshot.disks if item.mount == rule.target), None)
    if disk is not None:
        facts.append(
            f"Disk: {_bytes(disk.used_bytes)} used of {_bytes(disk.total_bytes)} "
            f"({_bytes(disk.free_bytes)} free)."
        )
        if disk.read_mbps is not None or disk.write_mbps is not None:
            facts.append(
                f"I/O rate: {_num(disk.read_mbps)} Mbps read, {_num(disk.write_mbps)} Mbps write."
            )
    return facts


def _network_facts(snapshot: MetricSnapshot, rule: Rule, value: float | None) -> list[str]:
    facts = [
        f"{'Transmit' if rule.metric == 'network_up_mbps' else 'Receive'} rate is "
        f"{_num(value)} Mbps against a warning threshold of {rule.warning:.1f} Mbps "
        f"and a critical threshold of {rule.critical:.1f} Mbps."
    ]
    if snapshot.network is not None:
        facts.append(
            f"Total counters: {_bytes(snapshot.network.bytes_sent)} sent, "
            f"{_bytes(snapshot.network.bytes_recv)} received."
        )
    return facts


def _process_facts(
    snapshot: MetricSnapshot,
    rule: Rule,
    value: float | None,
    targets: Mapping[str, ProcessTargetState],
) -> list[str]:
    state = targets.get(rule.target or "")
    label = rule.target or "unknown target"
    if state is None:
        return [f"Target '{label}' was not resolved by the process collector."]
    if not state.found:
        return [f"Target '{label}' is not running (matched PIDs: none)."]
    pids = ", ".join(str(pid) for pid in state.pids) or "none"
    facts = [
        f"Target '{label}' is running with PID(s) {pids}.",
        f"Observed process metric value: {_num(value)} "
        f"(warning {rule.warning:.1f}, critical {rule.critical:.1f}).",
        f"CPU: {_num(state.cpu_percent)}%; memory: {_num(state.memory_percent)}% "
        f"({_bytes(state.memory_bytes)}); status: {state.status}.",
    ]
    if state.restarted:
        facts.append("The target changed PIDs since the previous cycle, indicating a restart.")
    if state.unresponsive:
        facts.append(
            f"The target produced no CPU-time progress for at least "
            f"{rule.sustained} collection interval(s) while in an active state."
        )
    return facts


def _hypotheses_for(metric: str) -> list[str]:
    if metric == "cpu_percent":
        return [
            "Sustained demand from one or more processes is causing the high CPU reading; "
            "the specific producer is not yet attributed.",
            "A short workload or a measurement artifact may be contributing; the sustained "
            "window makes a single spike less likely, but not impossible.",
        ]
    if metric == "memory_percent":
        return [
            "Memory pressure or a growing process footprint is present; the allocation "
            "source is not identified.",
            "Cache or page-cache behavior may be influencing the available-memory figure.",
        ]
    if metric == "swap_percent":
        return [
            "Swap is being used, which can indicate memory pressure; the cause is not determined."
        ]
    if metric in {"disk_percent", "disk_read_mbps", "disk_write_mbps"}:
        return [
            "A writer or growth process may be filling the filesystem or sustaining I/O; "
            "the source is not identified.",
            "The measurement may reflect a legitimate backup, indexer, or log rotation window.",
        ]
    if metric in {"network_up_mbps", "network_down_mbps"}:
        return [
            "A network transfer, backup, or remote peer may be driving the rate; the source "
            "is not identified.",
        ]
    if metric == "process_running":
        return [
            "The process exited, was restarted under a different identity, or is not visible "
            "to the monitoring user because of permissions.",
        ]
    if metric == "process_cpu_percent":
        return [
            "The monitored process is consuming CPU at or above the configured threshold; "
            "the reason for the consumption is not determined."
        ]
    if metric == "process_memory_percent":
        return [
            "The monitored process is using substantial memory; a leak or legitimate "
            "workload cannot be distinguished from this data alone."
        ]
    if metric == "process_unresponsive":
        return [
            "The process may be blocked, hung, or waiting on I/O; a legitimate idle or "
            "stalled state is also possible.",
        ]
    return ["Multiple conditions may contribute; this is an unconfirmed hypothesis."]


def _actions_for(metric: str, target: str | None) -> list[str]:
    subject = target or "the monitored target"
    if metric == "cpu_percent":
        return [
            "Inspect the top CPU consumers with `argus processes` and correlate with recent "
            "deployments, scheduled jobs, or load.",
            "Confirm whether sustained demand is expected before changing anything.",
        ]
    if metric == "memory_percent":
        return [
            "Inspect top memory consumers and review application logs for allocation growth.",
            "Check swap behavior and available memory before considering a restart.",
        ]
    if metric == "swap_percent":
        return [
            "Review memory pressure and top memory consumers; confirm whether swap usage "
            "is expected for the workload.",
        ]
    if metric in {"disk_percent", "disk_read_mbps", "disk_write_mbps"}:
        return [
            f"Identify large files or active writers on {subject} and check "
            "log growth, backups, and indexers.",
            "Free space or throttle a writer only after confirming the safe source.",
        ]
    if metric in {"network_up_mbps", "network_down_mbps"}:
        return [
            "Identify active connections/transfers and correlate with backup or sync jobs.",
            "Confirm whether the transfer is expected before limiting it.",
        ]
    if metric == "process_running":
        return [
            f"Verify that {subject} is expected to be running and check "
            "service/supervisor status and logs.",
            "Confirm the configured name, PID, or command-line fragment still matches the process.",
        ]
    if metric == "process_cpu_percent":
        return [
            f"Inspect the CPU behavior of {subject} and its recent logs.",
            "Confirm whether the usage is expected workload or an unhealthy loop.",
        ]
    if metric == "process_memory_percent":
        return [
            f"Inspect memory usage of {subject} and review for growth over time.",
            "Coordinate any restart with the process owner.",
        ]
    if metric == "process_unresponsive":
        return [
            f"Check the state, threads, and recent logs of {subject}.",
            "If it is genuinely hung, coordinate a restart with the process owner; do not "
            "terminate it automatically.",
        ]
    return [
        "Correlate with application logs and recent changes.",
        "Treat this as a lead, not a confirmed cause.",
    ]


def build_diagnostic(
    incident: Incident,
    rule: Rule,
    snapshot: MetricSnapshot,
    history: Sequence[float | None],
    targets: Mapping[str, ProcessTargetState],
) -> dict[str, Any]:
    """Build a structured, non-speculative diagnostic for an incident."""
    value = incident.measurements.get("value")
    if rule.metric == "cpu_percent":
        facts = _cpu_facts(snapshot, rule, value)
    elif rule.metric == "memory_percent":
        facts = _memory_facts(snapshot, rule, value)
    elif rule.metric in {"disk_percent", "disk_read_mbps", "disk_write_mbps"}:
        facts = _disk_facts(snapshot, rule, value)
    elif rule.metric in {"network_up_mbps", "network_down_mbps"}:
        facts = _network_facts(snapshot, rule, value)
    elif rule.metric.startswith("process_"):
        facts = _process_facts(snapshot, rule, value, targets)
    else:
        facts = [f"Measured {rule.metric} is {_num(value)} against the configured thresholds."]

    if snapshot.errors:
        facts.append(
            "Collector errors: "
            + "; ".join(f"{name}: {message}" for name, message in sorted(snapshot.errors.items()))
            + "."
        )
    if snapshot.synthetic:
        facts.insert(
            0,
            "This incident is based on synthetic demo data, not measurements from this host.",
        )

    actions = _actions_for(rule.metric, rule.target)

    return {
        "generated_at": snapshot.timestamp.isoformat(),
        "root_cause": "not determined",
        "confidence": "unconfirmed",
        "synthetic": snapshot.synthetic,
        "observations": facts,
        "hypotheses": _hypotheses_for(rule.metric),
        "recommended_actions": actions,
        "metric_history": [{"value": item} for item in list(history)[-20:]],
        "top_processes": _top_processes(snapshot),
        "affected_rule": {
            "name": rule.name,
            "metric": rule.metric,
            "operator": rule.operator.value,
            "warning": rule.warning,
            "critical": rule.critical,
            "target": rule.target,
            "sustained_samples": rule.sustained,
            "recovery_samples": rule.recovery_samples,
            "cooldown_seconds": rule.cooldown_seconds,
        },
        "host": {
            "hostname": snapshot.hostname,
            "uptime_seconds": snapshot.uptime_seconds,
            "load1": snapshot.cpu.load1 if snapshot.cpu is not None else None,
            "load5": snapshot.cpu.load5 if snapshot.cpu is not None else None,
            "load15": snapshot.cpu.load15 if snapshot.cpu is not None else None,
        },
    }
