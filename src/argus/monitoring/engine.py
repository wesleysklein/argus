"""Incident detection, escalation, recovery, and deduplication."""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from argus.incidents.diagnostics import build_diagnostic
from argus.models import (
    EvaluationResult,
    Incident,
    IncidentEvent,
    IncidentState,
    MetricSnapshot,
    ProcessInfo,
    ProcessSpec,
    ProcessTargetState,
    Severity,
)
from argus.rules import Phase, Rule, evaluate_rule, phase_for

_IDLE_STATUSES = frozenset({"sleeping", "disk-sleep", "stopped", "zombie", "dead"})


@dataclass
class _RuleRuntime:
    rule: Rule
    history: deque[float | None] = field(default_factory=deque)
    normal_count: int = 0
    incident: Incident | None = None


@dataclass
class _PreviousProcess:
    pids: tuple[int, ...]
    cpu_times: dict[int, float]
    timestamp: datetime


class MonitoringEngine:
    """Evaluate rules against snapshots and maintain one incident per rule.

    The engine is stateful only through rule histories and process PID/CPU-time
    observations. It performs no I/O, which keeps lifecycle logic deterministic
    and testable with simulated snapshots and clocks.
    """

    def __init__(
        self,
        rules: tuple[Rule, ...] | list[Rule],
        process_specs: tuple[ProcessSpec, ...] | list[ProcessSpec] = (),
        unresponsive_after_seconds: float = 10.0,
    ) -> None:
        self.rules = tuple(rules)
        self.process_specs = tuple(process_specs)
        self.unresponsive_after_seconds = unresponsive_after_seconds
        self._runtime = {rule.name: _RuleRuntime(rule) for rule in self.rules}
        self._previous_processes: dict[str, _PreviousProcess] = {}

    def attach(self, incidents: Iterable[Incident]) -> None:
        """Re-attach persisted active incidents after a monitor restart."""
        for incident in incidents:
            runtime = self._runtime.get(incident.rule_id)
            if runtime is None or runtime.incident is not None:
                continue
            runtime.incident = incident
            runtime.normal_count = 0

    def evaluate(self, snapshot: MetricSnapshot) -> EvaluationResult:
        """Evaluate every rule and return incidents/events changed by this cycle."""
        targets, restarts = self._resolve_targets(snapshot)
        changed: list[Incident] = []
        events: list[IncidentEvent] = []

        for rule in self.rules:
            runtime = self._runtime[rule.name]
            value = evaluate_rule(rule, snapshot, targets)
            runtime.history.append(value)
            limit = rule.sustained + rule.recovery_samples + 50
            while len(runtime.history) > limit:
                runtime.history.popleft()

            phase = phase_for(runtime.history, rule)
            if phase is None:
                # Incomplete window or unavailable data: hold the current state.
                continue

            if runtime.incident is None:
                if phase is Phase.NORMAL:
                    runtime.normal_count = 0
                    continue
                incident = self._open_incident(runtime, snapshot, phase, targets, value)
                runtime.incident = incident
                runtime.normal_count = 0
                changed.append(incident)
                events.append(
                    self._event(
                        incident,
                        "normal",
                        phase.value,
                        f"{rule.name} breached its {phase.value} threshold",
                    )
                )
                continue

            incident = runtime.incident
            if phase is Phase.CRITICAL and incident.severity is Severity.WARNING:
                refreshed = self._refresh(incident, rule, snapshot, phase, targets, value)
                runtime.incident = refreshed
                changed.append(refreshed)
                events.append(
                    self._event(
                        refreshed,
                        "warning",
                        "critical",
                        f"{rule.name} escalated to critical",
                    )
                )
            elif phase is Phase.WARNING and incident.severity is Severity.CRITICAL:
                refreshed = self._refresh(incident, rule, snapshot, phase, targets, value)
                runtime.incident = refreshed
                changed.append(refreshed)
                events.append(
                    self._event(
                        refreshed,
                        "critical",
                        "warning",
                        f"{rule.name} downgraded to warning",
                    )
                )
            elif phase is Phase.NORMAL:
                runtime.normal_count += 1
                if runtime.normal_count >= rule.recovery_samples:
                    incident.state = IncidentState.RECOVERED
                    incident.recovered_at = snapshot.timestamp
                    incident.updated_at = snapshot.timestamp
                    incident.measurements["recovered_phase"] = "normal"
                    incident.measurements["recovered_after_samples"] = runtime.normal_count
                    changed.append(incident)
                    events.append(
                        self._event(
                            incident,
                            incident.severity.value,
                            "recovered",
                            f"{rule.name} recovered",
                        )
                    )
                    runtime.incident = None
                    runtime.normal_count = 0
            else:
                runtime.normal_count = 0

        return EvaluationResult(incidents=changed, events=events, restarts=restarts)

    def _resolve_targets(
        self, snapshot: MetricSnapshot
    ) -> tuple[dict[str, ProcessTargetState], list[str]]:
        if "processes" in snapshot.errors:
            return (
                {
                    spec.target: ProcessTargetState(
                        target=spec.target,
                        found=False,
                        pids=(),
                        cpu_percent=None,
                        memory_percent=None,
                        memory_bytes=None,
                        unresponsive=False,
                        restarted=False,
                    )
                    for spec in self.process_specs
                },
                [],
            )

        matches_by_target: dict[str, list[ProcessInfo]] = {
            spec.target: [] for spec in self.process_specs
        }
        for proc in snapshot.processes.matches:
            for target in proc.matched_targets:
                if target in matches_by_target:
                    matches_by_target[target].append(proc)

        states: dict[str, ProcessTargetState] = {}
        restarts: list[str] = []
        for spec in self.process_specs:
            target = spec.target
            matches = matches_by_target.get(target, [])
            found = bool(matches)
            previous = self._previous_processes.get(target)
            pids = tuple(sorted(proc.pid for proc in matches))
            restarted = (
                found and previous is not None and bool(previous.pids) and previous.pids != pids
            )

            unresponsive = False
            if found and previous is not None:
                elapsed = (snapshot.timestamp - previous.timestamp).total_seconds()
                active = [proc for proc in matches if proc.status not in _IDLE_STATUSES]
                if elapsed >= self.unresponsive_after_seconds and active:
                    unresponsive = all(
                        proc.cpu_time_total is not None
                        and proc.cpu_time_total == previous.cpu_times.get(proc.pid)
                        for proc in active
                    )

            cpu_values = [proc.cpu_percent for proc in matches if proc.cpu_percent is not None]
            memory_values = [
                proc.memory_percent for proc in matches if proc.memory_percent is not None
            ]
            memory_bytes = [proc.memory_bytes for proc in matches if proc.memory_bytes is not None]

            states[target] = ProcessTargetState(
                target=target,
                found=found,
                pids=pids,
                cpu_percent=max(cpu_values) if cpu_values else None,
                memory_percent=max(memory_values) if memory_values else None,
                memory_bytes=sum(memory_bytes) if memory_bytes else None,
                unresponsive=unresponsive,
                restarted=restarted,
                status=matches[0].status if matches else "not running",
            )
            if restarted:
                restarts.append(target)

            self._previous_processes[target] = _PreviousProcess(
                pids=pids,
                cpu_times={
                    proc.pid: proc.cpu_time_total
                    for proc in matches
                    if proc.cpu_time_total is not None
                },
                timestamp=snapshot.timestamp,
            )

        return states, restarts

    def _open_incident(
        self,
        runtime: _RuleRuntime,
        snapshot: MetricSnapshot,
        phase: Phase,
        targets: dict[str, ProcessTargetState],
        value: float | None,
    ) -> Incident:
        rule = runtime.rule
        now = snapshot.timestamp
        incident = Incident(
            id=uuid.uuid4().hex,
            rule_id=rule.name,
            rule_name=rule.name,
            severity=Severity.CRITICAL if phase is Phase.CRITICAL else Severity.WARNING,
            state=IncidentState.ACTIVE,
            started_at=now,
            detected_at=now,
            updated_at=now,
            description=self._description(rule, phase),
            measurements=self._measurements(rule, value, phase),
        )
        incident.diagnostics = build_diagnostic(
            incident,
            rule,
            snapshot,
            list(runtime.history)[-20:],
            targets,
        )
        return incident

    def _refresh(
        self,
        incident: Incident,
        rule: Rule,
        snapshot: MetricSnapshot,
        phase: Phase,
        targets: dict[str, ProcessTargetState],
        value: float | None,
    ) -> Incident:
        incident.severity = Severity.CRITICAL if phase is Phase.CRITICAL else Severity.WARNING
        incident.updated_at = snapshot.timestamp
        incident.description = self._description(rule, phase)
        incident.measurements = self._measurements(rule, value, phase)
        incident.diagnostics = build_diagnostic(
            incident,
            rule,
            snapshot,
            list(self._runtime[rule.name].history)[-20:],
            targets,
        )
        return incident

    @staticmethod
    def _measurements(
        rule: Rule,
        value: float | None,
        phase: Phase,
    ) -> dict[str, object]:
        return {
            "metric": rule.metric,
            "value": round(value, 6) if value is not None else None,
            "operator": rule.operator.value,
            "warning": rule.warning,
            "critical": rule.critical,
            "target": rule.target,
            "sustained_samples": rule.sustained,
            "phase": phase.value,
        }

    @staticmethod
    def _description(rule: Rule, phase: Phase) -> str:
        threshold = rule.critical if phase is Phase.CRITICAL else rule.warning
        target = f" on {rule.target}" if rule.target else ""
        return (
            f"{rule.metric}{target} stayed {rule.operator.value} {threshold:.4g} "
            f"for {rule.sustained} consecutive samples"
        )

    def _event(
        self,
        incident: Incident,
        from_state: str,
        to_state: str,
        reason: str,
    ) -> IncidentEvent:
        return IncidentEvent(
            incident_id=incident.id,
            timestamp=incident.updated_at,
            from_state=from_state,
            to_state=to_state,
            severity=incident.severity,
            reason=reason,
            measurements={
                "value": incident.measurements.get("value"),
                "target": incident.measurements.get("target"),
            },
        )
