"""Report rendering tests for JSON, Markdown, and terminal output."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

from helpers import make_event, make_incident, make_process, make_snapshot

from argus.models import IncidentState, MemorySample, SensorsSample, Severity
from argus.reporting.json_output import (
    incident_to_dict,
    render_incident_json,
    snapshot_to_dict,
)
from argus.reporting.markdown import render_incident_markdown
from argus.reporting.terminal import render_cycle_line, render_incident_terminal, render_status


def test_snapshot_to_dict_is_json_serializable():
    snapshot = make_snapshot(
        cpu=99.0,
        memory=50.0,
        disk=80.0,
        processes=(make_process(),),
        synthetic=True,
        errors={"disk": "permission denied"},
    )
    data = snapshot_to_dict(snapshot)
    assert data["synthetic"] is True
    assert data["cpu"]["percent"] == 99.0
    assert data["memory"]["percent"] == 50.0
    assert data["disks"][0]["percent"] == 80.0
    assert data["processes"]["matches"][0]["name"] == "demo-worker"
    assert data["errors"] == {"disk": "permission denied"}
    json.dumps(data)


def test_render_status_shows_synthetic_and_errors():
    snapshot = make_snapshot(
        cpu=12.0,
        memory=30.0,
        disk=20.0,
        processes=(make_process(cpu_percent=1.0),),
        synthetic=True,
        errors={"sensors": "unavailable"},
    )
    text = render_status(snapshot)
    assert "SYNTHETIC DEMO DATA" in text
    assert "Collection errors" in text
    assert "sensors: unavailable" in text
    assert "Top processes" in text


def test_render_cycle_line_marks_synthetic_and_errors():
    synthetic = make_snapshot(
        cpu=50.0, memory=40.0, disk=10.0, synthetic=True, errors={"disk": "bad"}
    )
    line = render_cycle_line(synthetic)
    assert line.startswith("[synthetic] ")
    assert "ERR disk" in line

    real = make_snapshot(cpu=50.0, memory=40.0, disk=10.0)
    assert not render_cycle_line(real).startswith("[synthetic]")
    assert "ERR" not in render_cycle_line(real)


def test_incident_to_dict_and_json_render():
    incident = make_incident(
        state=IncidentState.RECOVERED,
        recovered_at=datetime(2026, 1, 1, 12, 5, tzinfo=UTC),
    )
    events = [
        make_event("incident-1", "warning"),
        make_event(
            "incident-1",
            "critical",
            severity=Severity.CRITICAL,
        ),
        make_event(
            "incident-1",
            "recovered",
            severity=Severity.CRITICAL,
        ),
    ]
    data = incident_to_dict(incident)
    assert data["state"] == "recovered"
    assert data["recovered_at"] is not None
    assert data["duration_seconds"] is not None

    payload = json.loads(render_incident_json(incident, events))
    assert payload["incident"]["state"] == "recovered"
    assert [event["to_state"] for event in payload["events"]] == [
        "warning",
        "critical",
        "recovered",
    ]


def test_markdown_includes_facts_hypotheses_and_lifecycle():
    incident = make_incident(
        state=IncidentState.RECOVERED,
        recovered_at=datetime(2026, 1, 1, 12, 5, tzinfo=UTC),
    )
    events = [
        make_event("incident-1", "warning"),
        make_event(
            "incident-1",
            "critical",
            severity=Severity.CRITICAL,
        ),
        make_event(
            "incident-1",
            "recovered",
            severity=Severity.CRITICAL,
        ),
    ]
    text = render_incident_markdown(incident, events)
    assert "Observed facts" in text
    assert "Hypotheses" in text
    assert "Recommended actions" in text
    assert "Root cause" in text
    assert "not determined" in text
    assert "Lifecycle" in text
    assert "recovered" in text


def test_terminal_includes_facts_hypotheses_and_recovery():
    incident = make_incident(
        state=IncidentState.RECOVERED,
        recovered_at=datetime(2026, 1, 1, 12, 5, tzinfo=UTC),
    )
    events = [
        make_event("incident-1", "warning"),
        make_event(
            "incident-1",
            "critical",
            severity=Severity.CRITICAL,
        ),
        make_event(
            "incident-1",
            "recovered",
            severity=Severity.CRITICAL,
        ),
    ]
    text = render_incident_terminal(incident, events)
    assert "Observed facts:" in text
    assert "Hypotheses (unconfirmed):" in text
    assert "Root cause:" in text
    assert "not determined" in text
    assert "Lifecycle:" in text
    assert "Recovered at" in text
    assert "Status: active" not in text


def test_terminal_active_incident_without_events():
    text = render_incident_terminal(make_incident())
    assert "Status: active" in text
    assert "Lifecycle:" not in text
    assert "Observed facts:" in text


def test_terminal_handles_missing_diagnostic_sections():
    incident = make_incident(diagnostics={})
    text = render_incident_terminal(incident)
    assert "(none recorded)" in text
    assert "Root cause: not determined" in text


def test_render_status_missing_disks_network_and_terabyte_memory():
    snapshot = replace(
        make_snapshot(
            cpu=10.0,
            memory=50.0,
            swap=None,
            disks=(),
            network=None,
        ),
        memory=MemorySample(
            total_bytes=2 * 1024**4,
            used_bytes=1 * 1024**4,
            available_bytes=1 * 1024**4,
            percent=50.0,
        ),
        sensors=SensorsSample({"cpu/temp": 45.0}, True, None),
        uptime_seconds=None,
    )
    text = render_status(snapshot)
    assert "2.0 TB" in text
    assert "(no disk data)" in text
    assert "Sensors  cpu/temp=45.0" in text
    assert "Uptime" not in text


def test_render_cycle_line_without_disks_or_network():
    snapshot = replace(make_snapshot(disks=(), network=None))
    line = render_cycle_line(snapshot)
    assert "?" in line
    assert " NET " not in line


def test_markdown_handles_empty_diagnostics_and_measurements():
    incident = replace(
        make_incident(),
        diagnostics={},
        measurements={},
    )
    text = render_incident_markdown(incident, [])
    assert "No measurements recorded." in text
    assert "No diagnostic observations were recorded." in text
    assert "None recorded." in text
    assert "Correlate with application logs" in text


def test_terminal_handles_non_dict_diagnostics():
    incident = make_incident(diagnostics=[])  # type: ignore[arg-type]
    text = render_incident_terminal(incident)
    assert "(none recorded)" in text
    assert "Root cause: not determined" in text
