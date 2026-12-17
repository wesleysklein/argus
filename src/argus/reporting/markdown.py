"""Markdown incident reports."""

from __future__ import annotations

from typing import Any

from argus.models import Incident, IncidentEvent


def _kv_rows(incident: Incident) -> list[tuple[str, str]]:
    return [
        ("Rule", f"{incident.rule_name} (`{incident.rule_id}`)"),
        ("Severity", incident.severity.value.upper()),
        ("State", incident.state.value),
        ("Started", incident.started_at.isoformat()),
        ("Detected", incident.detected_at.isoformat()),
        ("Updated", incident.updated_at.isoformat()),
        (
            "Duration",
            f"{incident.duration_seconds:.1f}s"
            if incident.duration_seconds is not None
            else "running",
        ),
    ]


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return lines


def render_incident_markdown(
    incident: Incident,
    events: list[IncidentEvent] | None = None,
) -> str:
    lines = [f"# Incident {incident.id}", ""]
    for label, value in _kv_rows(incident):
        lines.append(f"**{label}:** {value}")
    lines.extend(["", f"_{incident.description}_", ""])

    measurements = incident.measurements if isinstance(incident.measurements, dict) else {}
    lines.extend(["## Trigger", ""])
    if measurements:
        lines.extend(f"- `{key}` = `{_display(value)}`" for key, value in measurements.items())
    else:
        lines.append("- No measurements recorded.")
    lines.append("")

    diagnostics = incident.diagnostics if isinstance(incident.diagnostics, dict) else {}
    lines.extend(["## Observed facts", ""])
    facts = diagnostics.get("observations")
    if isinstance(facts, list) and facts:
        lines.extend(f"- {fact}" for fact in facts)
    else:
        lines.append("- No diagnostic observations were recorded.")
    lines.append("")

    lines.extend(["## Hypotheses (unconfirmed)", ""])
    hypotheses = diagnostics.get("hypotheses")
    if isinstance(hypotheses, list) and hypotheses:
        lines.extend(f"- {hypothesis}" for hypothesis in hypotheses)
    else:
        lines.append("- None recorded.")
    lines.append("")

    lines.extend(["## Recommended actions", ""])
    actions = diagnostics.get("recommended_actions")
    if isinstance(actions, list) and actions:
        lines.extend(f"- {action}" for action in actions)
    else:
        lines.append("- Correlate with application logs and recent changes.")
    lines.append("")

    lines.append(
        f"Root cause: {diagnostics.get('root_cause', 'not determined')} "
        f"(confidence: {diagnostics.get('confidence', 'unconfirmed')})."
    )

    top_processes = diagnostics.get("top_processes")
    if isinstance(top_processes, list) and top_processes:
        lines.extend(["", "## Top processes", ""])
        rows: list[list[str]] = []
        for proc in top_processes:
            if not isinstance(proc, dict):
                continue
            rows.append(
                [
                    str(proc.get("pid", "?")),
                    str(proc.get("name", "")),
                    str(proc.get("cpu_percent")),
                    str(proc.get("memory_percent")),
                    str(proc.get("status", "")),
                ]
            )
        if rows:
            lines.extend(_table(["PID", "Name", "CPU %", "Memory %", "Status"], rows))

    if events:
        lines.extend(["", "## Lifecycle", ""])
        lines.extend(
            _table(
                ["Time", "From", "To", "Severity", "Reason"],
                [
                    [
                        event.timestamp.isoformat(),
                        str(event.from_state or ""),
                        event.to_state,
                        event.severity.value if event.severity else "",
                        event.reason,
                    ]
                    for event in events
                ],
            )
        )

    if incident.state.value == "recovered":
        recovered_at = incident.recovered_at.isoformat() if incident.recovered_at else "unknown"
        duration = (
            f"{incident.duration_seconds:.1f}s"
            if incident.duration_seconds is not None
            else "unknown"
        )
        lines.extend(["", f"Recovered at {recovered_at} after {duration}."])

    return "\n".join(lines).rstrip() + "\n"


def _display(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)
