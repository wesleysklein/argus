"""Shared test helpers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from argus.config import load_config
from argus.models import (
    CpuSample,
    DiskSample,
    Incident,
    IncidentEvent,
    IncidentState,
    MemorySample,
    MetricSnapshot,
    NetworkSample,
    ProcessData,
    ProcessInfo,
    SensorsSample,
    Severity,
    SwapSample,
)

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def make_snapshot(
    *,
    cpu: float | None = 10.0,
    memory: float | None = 40.0,
    swap: float | None = 0.0,
    disk: float | None = 10.0,
    disk_mount: str = "/",
    processes: tuple[ProcessInfo, ...] = (),
    disks: tuple[DiskSample, ...] | None = None,
    network_sample: NetworkSample | None = None,
    timestamp: datetime | None = None,
    errors: dict[str, str] | None = None,
    synthetic: bool = False,
    network: tuple[int, int] | None = (1000, 2000),
) -> MetricSnapshot:
    """Build a deterministic snapshot with plausible defaults."""
    timestamp = timestamp or BASE
    disk_sample = DiskSample(
        mount=disk_mount,
        device="/dev/sda1",
        total_bytes=1000,
        used_bytes=int(1000 * (disk or 0) / 100),
        free_bytes=1000 - int(1000 * (disk or 0) / 100),
        percent=disk or 0.0,
        read_bytes=1000,
        write_bytes=2000,
        read_mbps=1.0,
        write_mbps=2.0,
    )
    return MetricSnapshot(
        timestamp=timestamp,
        hostname="test-host",
        cpu=(
            CpuSample(
                percent=cpu if cpu is not None else 0.0,
                load1=1.0,
                load5=2.0,
                load15=3.0,
                cores=8,
            )
            if cpu is not None
            else None
        ),
        memory=(
            MemorySample(
                total_bytes=1000,
                available_bytes=600,
                used_bytes=400,
                percent=memory if memory is not None else 0.0,
            )
            if memory is not None
            else None
        ),
        swap=(
            SwapSample(
                total_bytes=100, used_bytes=int(100 * (swap or 0) / 100), percent=swap or 0.0
            )
            if swap is not None
            else None
        ),
        disks=(disks if disks is not None else (disk_sample,)),
        network=(
            network_sample
            if network_sample is not None
            else NetworkSample(
                bytes_sent=network[0],
                bytes_recv=network[1],
                sent_mbps=1.0,
                recv_mbps=2.0,
            )
            if network is not None
            else None
        ),
        sensors=SensorsSample({}, False, "test"),
        processes=ProcessData(matches=processes, top=processes),
        uptime_seconds=1000.0,
        errors=dict(errors or {}),
        synthetic=synthetic,
    )


def make_incident(
    incident_id: str = "incident-1",
    *,
    state: IncidentState = IncidentState.ACTIVE,
    severity: Severity = Severity.WARNING,
    recovered_at: datetime | None = None,
    last_notified_at: datetime | None = None,
    started_at: datetime | None = None,
    updated_at: datetime | None = None,
    diagnostics: dict | None = None,
) -> Incident:
    return Incident(
        id=incident_id,
        rule_id="CPU",
        rule_name="CPU",
        severity=severity,
        state=state,
        started_at=started_at or BASE,
        detected_at=started_at or BASE,
        updated_at=updated_at or recovered_at or BASE,
        recovered_at=recovered_at,
        description="cpu_percent stayed > 95.0 for 3 consecutive samples",
        measurements={"value": 99.0, "phase": "critical"},
        diagnostics=diagnostics
        if diagnostics is not None
        else {
            "observations": ["Observed fact: CPU was 99.0%."],
            "hypotheses": ["Hypothesis: a runaway process."],
            "recommended_actions": ["Inspect the process list."],
            "root_cause": "not determined",
            "confidence": "unconfirmed",
        },
        last_notified_at=last_notified_at,
    )


def make_event(
    incident_id: str = "incident-1",
    to_state: str = "warning",
    *,
    timestamp=None,
    severity: Severity = Severity.WARNING,
    from_state: str = "normal",
) -> IncidentEvent:
    return IncidentEvent(
        id=f"event-{incident_id}-{to_state}",
        incident_id=incident_id,
        timestamp=timestamp or BASE,
        from_state=from_state,
        to_state=to_state,
        severity=severity,
        reason="test event",
        measurements={"value": 99.0},
    )


def make_process(
    pid: int = 123,
    name: str = "demo-worker",
    cpu_percent: float | None = 99.0,
    memory_percent: float | None = 10.0,
    cpu_time_total: float | None = 100.0,
    status: str = "running",
    matched_targets: tuple[str, ...] | None = None,
) -> ProcessInfo:
    return ProcessInfo(
        pid=pid,
        name=name,
        cpu_percent=cpu_percent,
        memory_percent=memory_percent,
        memory_bytes=100 * 1024 * 1024,
        status=status,
        create_time=1000.0,
        cpu_time_total=cpu_time_total,
        cmdline=None,
        matched_targets=matched_targets or (f"name:{name}",),
    )


def snapshots_for_cpu(
    values: Sequence[float | None],
    *,
    step: int = 10,
    start: datetime = BASE,
    **snapshot_kwargs,
) -> list[MetricSnapshot]:
    result = []
    for index, value in enumerate(values):
        result.append(
            make_snapshot(
                cpu=value,
                timestamp=start + timedelta(seconds=index * step),
                **snapshot_kwargs,
            )
        )
    return result


def write_config(tmp_path: Path, body: str, name: str = "argus.toml") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def load_text(tmp_path: Path, body: str, name: str = "argus.toml"):
    return load_config(write_config(tmp_path, body, name))


DEFAULT_HEAD = """
[general]
database_path = "{database}"
log_level = "WARNING"
retention_days = 7
incident_retention_days = 30

[monitoring]
interval_seconds = 1
enabled_collectors = ["cpu", "memory", "disk", "network", "sensors", "processes"]
top_process_count = 5
unresponsive_after_seconds = 10

[collectors.processes]
include_command_line = false
"""


def config_body(
    rules: str = "",
    specs: str = "",
    *,
    database: str = "argus.db",
    interval: float = 1.0,
) -> str:
    return (
        DEFAULT_HEAD.format(database=database)
        + f"""
[monitoring]
interval_seconds = {interval}
"""
        + specs
        + rules
    )
