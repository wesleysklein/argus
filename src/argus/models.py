"""Core data structures shared by collectors, the rule engine, and storage."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class Severity(StrEnum):
    WARNING = "warning"
    CRITICAL = "critical"


class IncidentState(StrEnum):
    ACTIVE = "active"
    RECOVERED = "recovered"


class Comparator(StrEnum):
    GT = ">"
    GE = ">="
    LT = "<"
    LE = "<="
    EQ = "=="
    NE = "!="

    def matches(self, value: float, threshold: float) -> bool:
        """Return whether ``value`` satisfies the comparison against ``threshold``."""
        if self is Comparator.GT:
            return value > threshold
        if self is Comparator.GE:
            return value >= threshold
        if self is Comparator.LT:
            return value < threshold
        if self is Comparator.LE:
            return value <= threshold
        if self is Comparator.EQ:
            return value == threshold
        return value != threshold


@dataclass(frozen=True, slots=True)
class CpuSample:
    """CPU utilisation and system load averages."""

    percent: float
    load1: float | None = None
    load5: float | None = None
    load15: float | None = None
    cores: int | None = None


@dataclass(frozen=True, slots=True)
class MemorySample:
    """Physical memory usage."""

    total_bytes: int
    available_bytes: int
    used_bytes: int
    percent: float


@dataclass(frozen=True, slots=True)
class SwapSample:
    """Swap usage."""

    total_bytes: int
    used_bytes: int
    percent: float


@dataclass(frozen=True, slots=True)
class DiskSample:
    """A mounted filesystem and its device I/O counters, when available."""

    mount: str
    device: str | None
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float
    read_bytes: int = 0
    write_bytes: int = 0
    read_mbps: float | None = None
    write_mbps: float | None = None


@dataclass(frozen=True, slots=True)
class NetworkSample:
    """Aggregate network traffic and rates."""

    bytes_sent: int
    bytes_recv: int
    sent_mbps: float | None = None
    recv_mbps: float | None = None


@dataclass(frozen=True, slots=True)
class SensorsSample:
    """Temperature/fan readings, or a reason they are unavailable."""

    readings: Mapping[str, float]
    available: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    """A process or one of the processes matching a monitored target."""

    pid: int
    name: str
    cpu_percent: float | None
    memory_percent: float | None
    memory_bytes: int | None
    status: str
    create_time: float | None
    cpu_time_total: float | None
    cmdline: tuple[str, ...] | None = None
    matched_targets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProcessData:
    """Processes matching configured targets plus the top consumers for context."""

    matches: tuple[ProcessInfo, ...]
    top: tuple[ProcessInfo, ...]


@dataclass(frozen=True, slots=True)
class ProcessSpec:
    """A process selection rule. Exactly one of name/pid/cmdline_contains is set."""

    name: str | None = None
    pid: int | None = None
    cmdline_contains: str | None = None

    @property
    def target(self) -> str:
        """Return the stable, human-readable identity used by rules and reports."""
        if self.pid is not None:
            return f"pid:{self.pid}"
        if self.name is not None:
            return f"name:{self.name}"
        return f"cmd:{self.cmdline_contains}"


@dataclass(frozen=True, slots=True)
class ProcessTargetState:
    """Resolved state for one configured process target."""

    target: str
    found: bool
    pids: tuple[int, ...]
    cpu_percent: float | None
    memory_percent: float | None
    memory_bytes: int | None
    unresponsive: bool
    restarted: bool
    status: str = "unknown"


@dataclass(frozen=True, slots=True)
class MetricSnapshot:
    """One complete collection cycle.

    Collectors that cannot provide a value return ``None`` or an empty collection and
    record a human-readable reason in ``errors``. The snapshot is still usable.
    """

    timestamp: datetime
    hostname: str
    cpu: CpuSample | None
    memory: MemorySample | None
    swap: SwapSample | None
    disks: tuple[DiskSample, ...]
    network: NetworkSample | None
    sensors: SensorsSample
    processes: ProcessData
    uptime_seconds: float | None
    errors: Mapping[str, str] = field(default_factory=dict)
    synthetic: bool = False


@dataclass(slots=True)
class Incident:
    """An active or recovered rule incident with its diagnostic context."""

    id: str
    rule_id: str
    rule_name: str
    severity: Severity
    state: IncidentState
    started_at: datetime
    detected_at: datetime
    updated_at: datetime
    recovered_at: datetime | None = None
    description: str = ""
    measurements: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    last_notified_at: datetime | None = None

    @property
    def duration_seconds(self) -> float | None:
        """Return elapsed seconds for a recovered incident, else ``None``."""
        if self.recovered_at is None:
            return None
        return (self.recovered_at - self.started_at).total_seconds()


@dataclass(slots=True)
class IncidentEvent:
    """A lifecycle transition for an incident."""

    incident_id: str
    timestamp: datetime
    from_state: str | None
    to_state: str
    severity: Severity | None
    reason: str
    measurements: dict[str, Any] = field(default_factory=dict)
    id: int | None = None


@dataclass(slots=True)
class EvaluationResult:
    """Incidents and events created or changed by one evaluation."""

    incidents: list[Incident]
    events: list[IncidentEvent]
    restarts: list[str]
