"""Human-readable terminal rendering."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from argus.models import Incident, IncidentEvent, MetricSnapshot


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


def _disk_rows(snapshot: MetricSnapshot) -> list[str]:
    if not snapshot.disks:
        return ["  (no disk data)"]
    rows = []
    for disk in snapshot.disks:
        rows.append(
            f"  {disk.mount:<24} {disk.percent:5.1f}%  "
            f"{_bytes(disk.used_bytes):>10}/{_bytes(disk.total_bytes):<10}  "
            f"read {_num(disk.read_mbps)} Mbps  write {_num(disk.write_mbps)} Mbps"
        )
    return rows


def render_status(snapshot: MetricSnapshot) -> str:
    """Render a human-readable snapshot."""
    lines = [f"ARGUS status — {snapshot.hostname}", f"As of {snapshot.timestamp.isoformat()}"]
    if snapshot.synthetic:
        lines.append("SYNTHETIC DEMO DATA — not measured from this host")
    lines.append("")

    if snapshot.cpu is not None:
        loads = (
            f"{_num(snapshot.cpu.load1, 2)}/{_num(snapshot.cpu.load5, 2)}/"
            f"{_num(snapshot.cpu.load15, 2)}"
        )
        lines.append(
            f"CPU      {snapshot.cpu.percent:5.1f}%   load {loads}   "
            f"{snapshot.cpu.cores if snapshot.cpu.cores is not None else '?'} logical CPUs"
        )
    else:
        lines.append("CPU      unavailable")

    if snapshot.memory is not None:
        lines.append(
            f"Memory   {snapshot.memory.percent:5.1f}%   "
            f"{_bytes(snapshot.memory.used_bytes)}/{_bytes(snapshot.memory.total_bytes)} used  "
            f"({_bytes(snapshot.memory.available_bytes)} available)"
        )
    else:
        lines.append("Memory   unavailable")

    if snapshot.swap is not None:
        lines.append(
            f"Swap     {snapshot.swap.percent:5.1f}%   "
            f"{_bytes(snapshot.swap.used_bytes)}/{_bytes(snapshot.swap.total_bytes)} used"
        )
    else:
        lines.append("Swap     unavailable")

    lines.append("Disks")
    lines.extend(_disk_rows(snapshot))

    if snapshot.network is not None:
        lines.append(
            f"Network  up {_num(snapshot.network.sent_mbps)} Mbps   "
            f"down {_num(snapshot.network.recv_mbps)} Mbps"
        )
    else:
        lines.append("Network  unavailable")

    if snapshot.sensors.available:
        readings = ", ".join(
            f"{key}={value:.1f}" for key, value in list(snapshot.sensors.readings.items())[:8]
        )
        lines.append(f"Sensors  {readings}")
    else:
        lines.append(f"Sensors  unavailable: {snapshot.sensors.reason or 'no data'}")

    if snapshot.uptime_seconds is not None:
        lines.append(f"Uptime   {snapshot.uptime_seconds / 3600:.2f} hours")

    if snapshot.processes.top:
        lines.append("")
        lines.append("Top processes")
        lines.append("  PID      NAME                 CPU%    MEM%   STATUS")
        for proc in snapshot.processes.top[:5]:
            lines.append(
                f"  {proc.pid:<9} {proc.name[:20]:<20} {_num(proc.cpu_percent, 1):>6}   "
                f"{_num(proc.memory_percent, 1):>6}   {proc.status}"
            )

    if snapshot.errors:
        lines.append("")
        lines.append("Collection errors")
        lines.extend(f"  {name}: {message}" for name, message in sorted(snapshot.errors.items()))

    return "\n".join(lines)


def render_cycle_line(snapshot: MetricSnapshot) -> str:
    """Render a single one-line cycle summary for foreground monitoring."""
    prefix = "[synthetic] " if snapshot.synthetic else ""
    cpu = f"{snapshot.cpu.percent:.1f}%" if snapshot.cpu else "?"
    memory = f"{snapshot.memory.percent:.1f}%" if snapshot.memory else "?"
    swap = f"{snapshot.swap.percent:.1f}%" if snapshot.swap else "?"
    disk = "/".join(f"{disk.mount}:{disk.percent:.1f}%" for disk in snapshot.disks[:2]) or "?"
    network = ""
    if snapshot.network is not None:
        sent = snapshot.network.sent_mbps or 0.0
        recv = snapshot.network.recv_mbps or 0.0
        network = f" NET up {sent:.1f} down {recv:.1f}"
    error = ""
    if snapshot.errors:
        error = " ERR " + ",".join(sorted(snapshot.errors))
    return (
        f"{prefix}{snapshot.timestamp.strftime('%Y-%m-%dT%H:%M:%SZ')} "
        f"CPU {cpu} MEM {memory} SWP {swap} DSK {disk}{network}{error}"
    )


def _facts(incident: Incident) -> list[str]:
    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    facts = diagnostics.get("observations")
    return [str(fact) for fact in facts] if isinstance(facts, list) else []


def _hypotheses(incident: Incident) -> list[str]:
    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    values = diagnostics.get("hypotheses")
    return [str(value) for value in values] if isinstance(values, list) else []


def _actions(incident: Incident) -> list[str]:
    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    values = diagnostics.get("recommended_actions")
    return [str(value) for value in values] if isinstance(values, list) else []


def _top_processes(incident: Incident) -> list[dict[str, Any]]:
    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    values = diagnostics.get("top_processes")
    return (
        [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []
    )


def render_incident_terminal(
    incident: Incident,
    events: Sequence[IncidentEvent] | None = None,
) -> str:
    """Render a full incident report for terminal display."""
    lines = [
        f"Incident {incident.id} — {incident.rule_name}",
        f"Severity: {incident.severity.value.upper()}    State: {incident.state.value}",
        f"Started: {incident.started_at.isoformat()}    Updated: {incident.updated_at.isoformat()}",
        f"Description: {incident.description}",
        "",
        "Measurements:",
    ]
    for key, value in sorted(incident.measurements.items()):
        lines.append(f"  {key}: {value}")

    lines.extend(["", "Observed facts:"])
    lines.extend(f"  - {fact}" for fact in (_facts(incident) or ["(none recorded)"]))

    lines.extend(["", "Hypotheses (unconfirmed):"])
    lines.extend(f"  - {item}" for item in (_hypotheses(incident) or ["(none recorded)"]))

    lines.extend(["", "Recommended actions:"])
    lines.extend(f"  - {action}" for action in (_actions(incident) or ["(none recorded)"]))

    top = _top_processes(incident)
    if top:
        lines.extend(["", "Top processes:"])
        lines.append("  PID      NAME                 CPU%    MEM%   STATUS")
        for proc in top[:5]:
            cpu_value = proc.get("cpu_percent")
            memory_value = proc.get("memory_percent")
            cpu_text = _num(cpu_value, 1) if cpu_value is not None else "?"
            memory_text = _num(memory_value, 1) if memory_value is not None else "?"
            lines.append(
                f"  {proc.get('pid', '?'):<9} {str(proc.get('name', ''))[:20]:<20} "
                f"{cpu_text:>6}   {memory_text:>6}   {proc.get('status', '')}"
            )

    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    lines.extend(
        [
            "",
            f"Root cause: {diagnostics.get('root_cause', 'not determined')} "
            f"(confidence: {diagnostics.get('confidence', 'unconfirmed')}).",
        ]
    )

    if events:
        lines.extend(["", "Lifecycle:"])
        for event in events:
            lines.append(
                f"  {event.timestamp.isoformat()}  {event.from_state or 'start'} -> "
                f"{event.to_state}  {event.reason}"
            )

    if incident.state.value == "recovered":
        recovered_at = incident.recovered_at.isoformat() if incident.recovered_at else "unknown"
        duration = (
            f"{incident.duration_seconds:.1f}s"
            if incident.duration_seconds is not None
            else "unknown"
        )
        lines.extend(["", f"Recovered at {recovered_at} after {duration}."])
    else:
        lines.extend(["", "Status: active — no recovery detected yet."])

    return "\n".join(lines)
