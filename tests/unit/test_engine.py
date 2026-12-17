"""Incident lifecycle, escalation, recovery, and dedup tests."""

from __future__ import annotations

from datetime import timedelta

from helpers import BASE, make_process, make_snapshot, snapshots_for_cpu

from argus.models import Comparator, Incident, IncidentState, ProcessSpec, Severity
from argus.monitoring.engine import MonitoringEngine
from argus.rules import Rule


def cpu_rule(
    *,
    warning: float = 80,
    critical: float = 95,
    sustained: int = 3,
    recovery: int = 3,
) -> Rule:
    return Rule(
        name="CPU",
        metric="cpu_percent",
        operator=Comparator.GT,
        warning=warning,
        critical=critical,
        sustained=sustained,
        recovery_samples=recovery,
    )


def run(values, rule=None, specs=(), **snapshot_kwargs):
    engine = MonitoringEngine([rule or cpu_rule()], specs)
    results = [
        engine.evaluate(snapshot) for snapshot in snapshots_for_cpu(values, **snapshot_kwargs)
    ]
    return engine, results


def all_incidents(results):
    return [incident for result in results for incident in result.incidents]


def unique_incidents(results):
    """Return incidents by id, using the latest (mutated) object for each."""
    latest: dict[str, Incident] = {}
    for result in results:
        for incident in result.incidents:
            latest[incident.id] = incident
    return list(latest.values())


def test_warning_opens_only_after_sustained_samples():
    _, results = run([85, 85, 85])
    assert results[0].incidents == []
    assert results[1].incidents == []
    assert len(results[2].incidents) == 1
    incident = results[2].incidents[0]
    assert incident.severity is Severity.WARNING
    assert incident.state is IncidentState.ACTIVE
    assert incident.measurements["value"] == 85.0
    assert incident.measurements["phase"] == "warning"
    assert results[2].events[0].from_state == "normal"
    assert results[2].events[0].to_state == "warning"


def test_critical_escalation_without_duplicate_incident():
    _, results = run([85, 85, 85, 96, 96, 96, 96])
    incidents = unique_incidents(results)
    assert len(incidents) == 1
    assert incidents[0].severity is Severity.CRITICAL
    events = [event for result in results for event in result.events]
    assert [(event.to_state, event.severity) for event in events][:2] == [
        ("warning", Severity.WARNING),
        ("critical", Severity.CRITICAL),
    ]
    assert results[6].incidents == []


def test_recovery_after_recovery_samples():
    _, results = run([85, 85, 85, 0, 0, 0])
    recovered = [
        item for item in unique_incidents(results) if item.state is IncidentState.RECOVERED
    ]
    assert len(recovered) == 1
    incident = recovered[0]
    assert incident.recovered_at is not None
    assert incident.duration_seconds is not None
    assert incident.measurements["recovered_after_samples"] == 3
    assert incident.measurements["phase"] in {"warning", "critical"}
    assert incident.measurements["recovered_phase"] == "normal"
    assert results[-1].events[-1].to_state == "recovered"


def test_data_gap_delays_but_does_not_prevent_recovery():
    _, results = run([85, 85, 85, None, 0])
    assert not [item for item in all_incidents(results) if item.state is IncidentState.RECOVERED]

    engine = MonitoringEngine([cpu_rule()])
    for snapshot in snapshots_for_cpu([85, 85, 85, None, 0, 0, 0]):
        engine.evaluate(snapshot)
    # The None in the window keeps the incident active until enough healthy
    # samples follow the gap.
    assert (
        engine.evaluate(make_snapshot(cpu=0, timestamp=BASE + timedelta(seconds=70))).incidents
        == []
    )
    recovered = [
        incident
        for result in (
            engine.evaluate(make_snapshot(cpu=0, timestamp=BASE + timedelta(seconds=seconds)))
            for seconds in (80, 90)
        )
        for incident in result.incidents
        if incident.state is IncidentState.RECOVERED
    ]
    assert recovered


def test_critical_downgrades_to_warning():
    _, results = run([96, 96, 96, 90, 90, 90])
    incidents = unique_incidents(results)
    assert len(incidents) == 1
    assert incidents[0].severity is Severity.WARNING
    events = [event for result in results for event in result.events]
    assert ("critical", Severity.CRITICAL) in [(event.to_state, event.severity) for event in events]
    assert ("warning", Severity.WARNING) in [(event.to_state, event.severity) for event in events]
    assert any(result.events and result.events[0].to_state == "warning" for result in results)


def test_attach_active_incident_after_restart():
    _engine1, results = run([85, 85, 85])
    incident = results[2].incidents[0]

    engine2 = MonitoringEngine([cpu_rule()])
    engine2.attach([incident])
    still_open = engine2.evaluate(make_snapshot(cpu=85, timestamp=BASE + timedelta(seconds=60)))
    assert still_open.incidents == []

    recovered = False
    for offset in (70, 80, 90, 100):
        result = engine2.evaluate(make_snapshot(cpu=0, timestamp=BASE + timedelta(seconds=offset)))
        recovered = recovered or any(
            item.state is IncidentState.RECOVERED for item in result.incidents
        )
    assert recovered


def test_attach_ignores_unknown_rules():
    orphan = Incident(
        id="orphan",
        rule_id="NotConfigured",
        rule_name="NotConfigured",
        severity=Severity.WARNING,
        state=IncidentState.ACTIVE,
        started_at=BASE,
        detected_at=BASE,
        updated_at=BASE,
    )
    engine = MonitoringEngine([cpu_rule()])
    engine.attach([orphan])
    assert engine.evaluate(make_snapshot(cpu=0)).incidents == []


def test_no_rules_produces_no_incidents():
    engine = MonitoringEngine([])
    assert engine.evaluate(make_snapshot(cpu=99)).incidents == []


def test_process_missing_opens_and_recovers():
    rule = Rule(
        name="Worker missing",
        metric="process_running",
        operator=Comparator.EQ,
        warning=0,
        critical=0,
        target="name:worker",
        sustained=2,
        recovery_samples=2,
    )
    engine = MonitoringEngine([rule], [ProcessSpec(name="worker")])
    missing = make_snapshot(processes=())
    found = make_snapshot(processes=(make_process(name="worker"),))

    engine.evaluate(missing)
    second = engine.evaluate(missing)
    assert len(second.incidents) == 1
    assert second.incidents[0].severity is Severity.CRITICAL

    still_active = engine.evaluate(missing)
    assert still_active.incidents == []

    engine.evaluate(found)
    recovered = engine.evaluate(found)
    assert any(item.state is IncidentState.RECOVERED for item in recovered.incidents)


def test_process_unresponsive_detected_after_cpu_time_stagnates():
    rule = Rule(
        name="Worker hung",
        metric="process_unresponsive",
        operator=Comparator.GT,
        warning=0.1,
        critical=0.5,
        target="name:worker",
        sustained=2,
    )
    engine = MonitoringEngine([rule], [ProcessSpec(name="worker")], unresponsive_after_seconds=10)
    process = make_process(name="worker", cpu_time_total=100.0, status="running")
    first = make_snapshot(processes=(process,), timestamp=BASE)
    second = make_snapshot(processes=(process,), timestamp=BASE + timedelta(seconds=10))
    third = make_snapshot(processes=(process,), timestamp=BASE + timedelta(seconds=20))

    assert engine.evaluate(first).incidents == []
    assert engine.evaluate(second).incidents == []
    third_result = engine.evaluate(third)
    assert len(third_result.incidents) == 1
    assert third_result.incidents[0].severity is Severity.CRITICAL


def test_process_restart_is_reported():
    engine = MonitoringEngine([cpu_rule()], [ProcessSpec(name="demo-worker")])
    engine.evaluate(make_snapshot(processes=(make_process(pid=1),), timestamp=BASE))
    result = engine.evaluate(
        make_snapshot(processes=(make_process(pid=2),), timestamp=BASE + timedelta(seconds=10))
    )
    assert result.restarts == ["name:demo-worker"]


def test_process_metrics_unknown_when_collector_fails():
    rule = Rule(
        name="Worker missing",
        metric="process_running",
        operator=Comparator.EQ,
        warning=0,
        critical=0,
        target="name:worker",
        sustained=1,
    )
    engine = MonitoringEngine([rule], [ProcessSpec(name="worker")])
    snapshot = make_snapshot(
        processes=(),
        errors={"processes": "AccessDenied"},
        timestamp=BASE,
    )
    assert engine.evaluate(snapshot).incidents == []


def test_process_cpu_rule_opens_on_high_usage():
    rule = Rule(
        name="Worker CPU",
        metric="process_cpu_percent",
        operator=Comparator.GT,
        warning=80,
        critical=95,
        target="name:worker",
        sustained=2,
    )
    engine = MonitoringEngine([rule], [ProcessSpec(name="worker")])
    process = make_process(name="worker", cpu_percent=99.0)
    engine.evaluate(make_snapshot(processes=(process,), timestamp=BASE))
    result = engine.evaluate(
        make_snapshot(processes=(process,), timestamp=BASE + timedelta(seconds=10))
    )
    assert len(result.incidents) == 1
    assert result.incidents[0].severity is Severity.CRITICAL


def test_unavailable_cpu_does_not_open_incident():
    engine = MonitoringEngine([cpu_rule()])
    for offset in range(5):
        result = engine.evaluate(
            make_snapshot(cpu=None, timestamp=BASE + timedelta(seconds=offset))
        )
        assert result.incidents == []
