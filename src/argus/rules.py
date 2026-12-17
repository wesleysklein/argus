"""Declarative monitoring rules and their evaluation against a snapshot."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from argus.models import Comparator, MetricSnapshot, ProcessTargetState


class Phase(StrEnum):
    NORMAL = "normal"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class Rule:
    """A threshold rule.

    Ordering operators (``>``, ``>=``, ``<``, ``<=``) require distinct warning and
    critical thresholds; ``==``/``!=`` require them to be equal. For ``<``/``<=``
    the warning threshold is the looser (higher) bound and critical the tighter one.
    """

    name: str
    metric: str
    operator: Comparator
    warning: float
    critical: float
    target: str | None = None
    sustained: int = 3
    recovery_samples: int = 3
    cooldown_seconds: int = 300


def evaluate_rule(
    rule: Rule,
    snapshot: MetricSnapshot,
    targets: Mapping[str, ProcessTargetState],
) -> float | None:
    """Return the current value for ``rule``, or ``None`` when unavailable.

    ``None`` means "no evidence", never "healthy". Callers must not treat it as a
    threshold breach or as recovery.
    """
    if rule.metric == "cpu_percent":
        return snapshot.cpu.percent if snapshot.cpu is not None else None
    if rule.metric == "load_avg_1":
        return snapshot.cpu.load1 if snapshot.cpu is not None else None
    if rule.metric == "load_avg_5":
        return snapshot.cpu.load5 if snapshot.cpu is not None else None
    if rule.metric == "load_avg_15":
        return snapshot.cpu.load15 if snapshot.cpu is not None else None
    if rule.metric == "memory_percent":
        return snapshot.memory.percent if snapshot.memory is not None else None
    if rule.metric == "swap_percent":
        return snapshot.swap.percent if snapshot.swap is not None else None
    if rule.metric in {"disk_percent", "disk_read_mbps", "disk_write_mbps"}:
        for disk in snapshot.disks:
            if disk.mount != rule.target:
                continue
            if rule.metric == "disk_percent":
                return disk.percent
            if rule.metric == "disk_read_mbps":
                return disk.read_mbps
            return disk.write_mbps
        return None
    if rule.metric in {"network_up_mbps", "network_down_mbps"}:
        if snapshot.network is None:
            return None
        if rule.metric == "network_up_mbps":
            return snapshot.network.sent_mbps
        return snapshot.network.recv_mbps
    if rule.metric.startswith("process_"):
        # A collector failure means "unknown", not "process missing".
        if "processes" in snapshot.errors:
            return None
        state = targets.get(rule.target or "")
        if state is None:
            return None
        if rule.metric == "process_running":
            return 1.0 if state.found else 0.0
        if rule.metric == "process_unresponsive":
            return 1.0 if state.unresponsive else 0.0
        if rule.metric == "process_cpu_percent":
            return state.cpu_percent
        return state.memory_percent
    return None


def phase_for(history: Sequence[float | None], rule: Rule) -> Phase | None:
    """Classify the most recent ``sustained`` samples.

    Returns ``None`` when the window is incomplete or contains an unavailable value,
    so missing data cannot create or clear an incident by itself.
    """
    recent = list(history)[-rule.sustained :]
    if len(recent) < rule.sustained:
        return None
    values: list[float] = []
    for value in recent:
        if value is None:
            return None
        values.append(value)
    if all(rule.operator.matches(value, rule.critical) for value in values):
        return Phase.CRITICAL
    if all(rule.operator.matches(value, rule.warning) for value in values):
        return Phase.WARNING
    return Phase.NORMAL
