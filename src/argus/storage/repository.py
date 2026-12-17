"""Persistence for metric samples, incidents, and lifecycle events."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from argus.models import Incident, IncidentEvent, IncidentState, MetricSnapshot, Severity
from argus.storage.database import Database


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _parse(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


def _loads(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _json(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


class Repository:
    """Transactional storage with parameterized queries and retention pruning."""

    def __init__(self, path: str | Path) -> None:
        self.database = Database(Path(path).expanduser())

    def initialize(self) -> None:
        self.database.initialize()

    def record_cycle(
        self,
        snapshot: MetricSnapshot,
        incidents: list[Incident],
        events: list[IncidentEvent],
    ) -> None:
        with self.database.transaction() as connection:
            self._insert_metric(connection, snapshot)
            self._write_incidents(connection, incidents, events)

    def record_incidents(
        self,
        incidents: list[Incident],
        events: list[IncidentEvent],
    ) -> None:
        """Persist incident state and lifecycle events without writing a metric."""
        with self.database.transaction() as connection:
            self._write_incidents(connection, incidents, events)

    def _insert_metric(self, connection: sqlite3.Connection, snapshot: MetricSnapshot) -> None:
        cpu = snapshot.cpu
        memory = snapshot.memory
        swap = snapshot.swap
        disks = [
            {
                "mount": disk.mount,
                "device": disk.device,
                "total_bytes": disk.total_bytes,
                "used_bytes": disk.used_bytes,
                "free_bytes": disk.free_bytes,
                "percent": disk.percent,
                "read_bytes": disk.read_bytes,
                "write_bytes": disk.write_bytes,
                "read_mbps": disk.read_mbps,
                "write_mbps": disk.write_mbps,
            }
            for disk in snapshot.disks
        ]
        sensors = {
            "readings": dict(snapshot.sensors.readings),
            "available": snapshot.sensors.available,
            "reason": snapshot.sensors.reason,
        }
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO metrics (
                    ts, host, cpu_percent, load1, load5, load15,
                    memory_total_bytes, memory_available_bytes, memory_used_bytes, memory_percent,
                    swap_total_bytes, swap_used_bytes, swap_percent, uptime_seconds,
                    disks, network, sensors, errors, synthetic
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _iso(snapshot.timestamp),
                    snapshot.hostname,
                    cpu.percent if cpu is not None else None,
                    cpu.load1 if cpu is not None else None,
                    cpu.load5 if cpu is not None else None,
                    cpu.load15 if cpu is not None else None,
                    memory.total_bytes if memory is not None else None,
                    memory.available_bytes if memory is not None else None,
                    memory.used_bytes if memory is not None else None,
                    memory.percent if memory is not None else None,
                    swap.total_bytes if swap is not None else None,
                    swap.used_bytes if swap is not None else None,
                    swap.percent if swap is not None else None,
                    snapshot.uptime_seconds,
                    _json(disks),
                    _json(asdict(snapshot.network) if snapshot.network is not None else {}),
                    _json(sensors),
                    _json(dict(snapshot.errors)),
                    int(snapshot.synthetic),
                ),
            )

    def _write_incidents(
        self,
        connection: sqlite3.Connection,
        incidents: list[Incident],
        events: list[IncidentEvent],
    ) -> None:
        for incident in incidents:
            self._upsert_incident(connection, incident)
        for event in events:
            self._insert_event(connection, event)

    def _upsert_incident(self, connection: sqlite3.Connection, incident: Incident) -> None:
        connection.execute(
            """
            INSERT INTO incidents (
                id, rule_id, rule_name, severity, state, started_at, detected_at,
                updated_at, recovered_at, description, measurements, diagnostics
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                severity = excluded.severity,
                state = excluded.state,
                updated_at = excluded.updated_at,
                recovered_at = excluded.recovered_at,
                description = excluded.description,
                measurements = excluded.measurements,
                diagnostics = excluded.diagnostics
            """,
            (
                incident.id,
                incident.rule_id,
                incident.rule_name,
                incident.severity.value,
                incident.state.value,
                _iso(incident.started_at),
                _iso(incident.detected_at),
                _iso(incident.updated_at),
                _iso(incident.recovered_at) if incident.recovered_at else None,
                incident.description,
                _json(incident.measurements),
                _json(incident.diagnostics),
            ),
        )

    def _insert_event(self, connection: sqlite3.Connection, event: IncidentEvent) -> None:
        connection.execute(
            """
            INSERT INTO incident_events (
                incident_id, ts, from_state, to_state, severity, reason, measurements
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.incident_id,
                _iso(event.timestamp),
                event.from_state,
                event.to_state,
                event.severity.value if event.severity is not None else None,
                event.reason,
                _json(event.measurements),
            ),
        )

    def _row_to_incident(self, row: sqlite3.Row) -> Incident:
        return Incident(
            id=row["id"],
            rule_id=row["rule_id"],
            rule_name=row["rule_name"],
            severity=Severity(row["severity"]),
            state=IncidentState(row["state"]),
            started_at=_parse(row["started_at"]),
            detected_at=_parse(row["detected_at"]),
            updated_at=_parse(row["updated_at"]),
            recovered_at=_parse(row["recovered_at"]) if row["recovered_at"] else None,
            description=row["description"],
            measurements=_loads(row["measurements"], {}),
            diagnostics=_loads(row["diagnostics"], {}),
            last_notified_at=(_parse(row["last_notified_at"]) if row["last_notified_at"] else None),
        )

    def _row_to_event(self, row: sqlite3.Row) -> IncidentEvent:
        return IncidentEvent(
            id=row["id"],
            incident_id=row["incident_id"],
            timestamp=_parse(row["ts"]),
            from_state=row["from_state"],
            to_state=row["to_state"],
            severity=Severity(row["severity"]) if row["severity"] else None,
            reason=row["reason"],
            measurements=_loads(row["measurements"], {}),
        )

    def record_metric_only(self, snapshot: MetricSnapshot) -> None:
        """Store a cycle with no incident changes (used by lightweight callers)."""
        self.record_cycle(snapshot, [], [])

    def recent_metrics(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return the newest metric samples first, decoded for display/JSON."""
        limit = max(1, min(limit, 1000))
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM metrics ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_metric(row) for row in rows]

    def _row_to_metric(self, row: sqlite3.Row) -> dict[str, Any]:
        cpu = None
        if row["cpu_percent"] is not None or row["load1"] is not None:
            cpu = {
                "percent": row["cpu_percent"],
                "load1": row["load1"],
                "load5": row["load5"],
                "load15": row["load15"],
            }
        memory = None
        if row["memory_total_bytes"] is not None:
            memory = {
                "total_bytes": row["memory_total_bytes"],
                "available_bytes": row["memory_available_bytes"],
                "used_bytes": row["memory_used_bytes"],
                "percent": row["memory_percent"],
            }
        swap = None
        if row["swap_total_bytes"] is not None:
            swap = {
                "total_bytes": row["swap_total_bytes"],
                "used_bytes": row["swap_used_bytes"],
                "percent": row["swap_percent"],
            }
        return {
            "timestamp": _parse(row["ts"]),
            "hostname": row["host"],
            "cpu": cpu,
            "memory": memory,
            "swap": swap,
            "uptime_seconds": row["uptime_seconds"],
            "disks": _loads(row["disks"], []),
            "network": _loads(row["network"], None),
            "sensors": _loads(row["sensors"], {"readings": {}, "available": False}),
            "errors": _loads(row["errors"], {}),
            "synthetic": bool(row["synthetic"]),
        }

    def list_incidents(self, limit: int = 50, state: str | None = None) -> list[Incident]:
        limit = max(1, min(limit, 1000))
        sql = "SELECT * FROM incidents"
        params: list[Any] = []
        if state is not None:
            sql += " WHERE state = ?"
            params.append(state)
        sql += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        with self.database.transaction() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [self._row_to_incident(row) for row in rows]

    def get_incident(self, incident_id: str) -> Incident | None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM incidents WHERE id = ?", (incident_id,)
            ).fetchone()
        return self._row_to_incident(row) if row is not None else None

    def incident_events(self, incident_id: str) -> list[IncidentEvent]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM incident_events WHERE incident_id = ? ORDER BY ts, id",
                (incident_id,),
            ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def active_incidents(self) -> list[Incident]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM incidents WHERE state = 'active' ORDER BY started_at"
            ).fetchall()
        return [self._row_to_incident(row) for row in rows]

    def mark_notified(self, incident_id: str, timestamp: datetime) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE incidents SET last_notified_at = ? WHERE id = ?",
                (_iso(timestamp), incident_id),
            )

    def prune(
        self,
        retention_days: int,
        incident_retention_days: int,
        *,
        dry_run: bool = False,
    ) -> dict[str, int]:
        """Delete expired metrics and recovered incidents; active incidents are kept."""
        now = datetime.now(UTC)
        metric_cutoff = _iso(now - timedelta(days=retention_days))
        incident_cutoff = _iso(now - timedelta(days=incident_retention_days))
        if dry_run:
            with self.database.transaction() as connection:
                metrics = connection.execute(
                    "SELECT COUNT(*) FROM metrics WHERE ts < ?", (metric_cutoff,)
                ).fetchone()[0]
                incidents = connection.execute(
                    "SELECT COUNT(*) FROM incidents WHERE state = 'recovered' AND started_at < ?",
                    (incident_cutoff,),
                ).fetchone()[0]
                events = connection.execute(
                    "SELECT COUNT(*) FROM incident_events e "
                    "JOIN incidents i ON i.id = e.incident_id "
                    "WHERE i.state = 'recovered' AND i.started_at < ?",
                    (incident_cutoff,),
                ).fetchone()[0]
            return {"metrics": int(metrics), "incidents": int(incidents), "events": int(events)}

        with self.database.transaction() as connection:
            events = connection.execute(
                "SELECT COUNT(*) FROM incident_events e "
                "JOIN incidents i ON i.id = e.incident_id "
                "WHERE i.state = 'recovered' AND i.started_at < ?",
                (incident_cutoff,),
            ).fetchone()[0]
            metrics = connection.execute(
                "DELETE FROM metrics WHERE ts < ?", (metric_cutoff,)
            ).rowcount
            incidents = connection.execute(
                "DELETE FROM incidents WHERE state = 'recovered' AND started_at < ?",
                (incident_cutoff,),
            ).rowcount
        return {
            "metrics": int(metrics),
            "incidents": int(incidents),
            "events": int(events),
        }

    def integrity_check(self) -> str:
        return self.database.integrity_check()

    def database_size(self) -> int:
        try:
            return self.database.path.stat().st_size
        except OSError:
            return 0
