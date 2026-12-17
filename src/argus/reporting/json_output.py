"""JSON serialization and rendering for snapshots and incidents."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from typing import Any

from argus.models import Incident, IncidentEvent, MetricSnapshot


def _datetime(value: datetime) -> str:
    return value.isoformat()


def event_to_dict(event: IncidentEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "incident_id": event.incident_id,
        "timestamp": _datetime(event.timestamp),
        "from_state": event.from_state,
        "to_state": event.to_state,
        "severity": event.severity.value if event.severity is not None else None,
        "reason": event.reason,
        "measurements": event.measurements,
    }


def incident_to_dict(incident: Incident) -> dict[str, Any]:
    return {
        "id": incident.id,
        "rule_id": incident.rule_id,
        "rule_name": incident.rule_name,
        "severity": incident.severity.value,
        "state": incident.state.value,
        "started_at": _datetime(incident.started_at),
        "detected_at": _datetime(incident.detected_at),
        "updated_at": _datetime(incident.updated_at),
        "recovered_at": _datetime(incident.recovered_at) if incident.recovered_at else None,
        "duration_seconds": incident.duration_seconds,
        "description": incident.description,
        "measurements": incident.measurements,
        "diagnostics": incident.diagnostics,
    }


def render_incident_json(
    incident: Incident,
    events: list[IncidentEvent] | None = None,
) -> str:
    payload: dict[str, Any] = {"incident": incident_to_dict(incident)}
    if events is not None:
        payload["events"] = [event_to_dict(event) for event in events]
    return json.dumps(payload, indent=2, default=str)


def _optional_sample(sample: Any) -> Any:
    return None if sample is None else asdict(sample)


def snapshot_to_dict(snapshot: MetricSnapshot) -> dict[str, Any]:
    return {
        "timestamp": _datetime(snapshot.timestamp),
        "hostname": snapshot.hostname,
        "cpu": _optional_sample(snapshot.cpu),
        "memory": _optional_sample(snapshot.memory),
        "swap": _optional_sample(snapshot.swap),
        "disks": [asdict(disk) for disk in snapshot.disks],
        "network": _optional_sample(snapshot.network),
        "sensors": {
            "readings": dict(snapshot.sensors.readings),
            "available": snapshot.sensors.available,
            "reason": snapshot.sensors.reason,
        },
        "processes": {
            "matches": [asdict(proc) for proc in snapshot.processes.matches],
            "top": [asdict(proc) for proc in snapshot.processes.top],
        },
        "uptime_seconds": snapshot.uptime_seconds,
        "errors": dict(snapshot.errors),
        "synthetic": snapshot.synthetic,
    }
