"""SQLite persistence, lifecycle updates, and retention tests."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from helpers import BASE, make_event, make_incident, make_process, make_snapshot

from argus.models import DiskSample, IncidentState, SensorsSample
from argus.storage.database import StorageError
from argus.storage.repository import Repository


def open_repo(tmp_path):
    repo = Repository(tmp_path / "argus.db")
    repo.initialize()
    return repo


def test_record_cycle_and_incident_roundtrip(tmp_path):
    repo = open_repo(tmp_path)
    snapshot = make_snapshot(
        cpu=99.0,
        memory=50.0,
        disk=80.0,
        processes=(make_process(),),
        errors={"disk": "permission denied"},
    )
    incident = make_incident()
    event = make_event(incident.id, "warning")
    repo.record_cycle(snapshot, [incident], [event])

    metrics = repo.recent_metrics(5)
    assert len(metrics) == 1
    assert metrics[0]["cpu"]["percent"] == 99.0
    assert metrics[0]["memory"]["percent"] == 50.0
    assert metrics[0]["disks"][0]["percent"] == 80.0
    assert metrics[0]["errors"] == {"disk": "permission denied"}
    assert metrics[0]["synthetic"] is False

    stored = repo.get_incident(incident.id)
    assert stored is not None
    assert stored.state.value == "active"
    assert stored.measurements["value"] == 99.0
    assert stored.diagnostics["observations"]
    assert stored.last_notified_at is None

    events = repo.incident_events(incident.id)
    assert len(events) == 1
    assert events[0].to_state == "warning"
    assert [item.id for item in repo.active_incidents()] == [incident.id]


def test_mark_notified_and_recovery_update(tmp_path):
    repo = open_repo(tmp_path)
    incident = make_incident()
    repo.record_cycle(make_snapshot(), [incident], [make_event(incident.id, "warning")])
    notified_at = BASE + timedelta(minutes=1)
    repo.mark_notified(incident.id, notified_at)
    assert repo.get_incident(incident.id).last_notified_at == notified_at

    recovered = replace(
        incident,
        state=IncidentState.RECOVERED,
        recovered_at=BASE + timedelta(minutes=5),
        updated_at=BASE + timedelta(minutes=5),
    )
    repo.record_cycle(
        make_snapshot(),
        [recovered],
        [make_event(incident.id, "recovered", timestamp=BASE + timedelta(minutes=5))],
    )
    stored = repo.get_incident(incident.id)
    assert stored.state.value == "recovered"
    assert stored.recovered_at == BASE + timedelta(minutes=5)
    assert stored.last_notified_at == notified_at
    assert len(repo.incident_events(incident.id)) == 2
    assert repo.active_incidents() == []


def test_record_incidents_without_metric(tmp_path):
    repo = open_repo(tmp_path)
    incident = make_incident()
    repo.record_incidents([incident], [make_event(incident.id, "warning")])
    assert repo.recent_metrics(5) == []
    assert repo.get_incident(incident.id) is not None


def test_recent_metrics_newest_first_and_limited(tmp_path):
    repo = open_repo(tmp_path)
    for index in range(3):
        repo.record_metric_only(
            make_snapshot(cpu=float(index), timestamp=BASE + timedelta(seconds=index))
        )
    assert len(repo.recent_metrics(2)) == 2
    assert repo.recent_metrics(2)[0]["cpu"]["percent"] == 2.0
    assert repo.recent_metrics(0) == repo.recent_metrics(1)


def test_prune_dry_run_then_delete(tmp_path):
    repo = open_repo(tmp_path)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    old_incident = make_incident(
        "old",
        state=IncidentState.RECOVERED,
        started_at=old,
        updated_at=old,
        recovered_at=old,
    )
    repo.record_cycle(
        make_snapshot(timestamp=old),
        [old_incident],
        [make_event("old", "recovered", timestamp=old)],
    )
    repo.record_metric_only(make_snapshot(timestamp=old))

    recent = make_incident("recent")
    recent_now = datetime.now(UTC)
    repo.record_cycle(
        make_snapshot(timestamp=recent_now),
        [replace(recent, started_at=recent_now, detected_at=recent_now, updated_at=recent_now)],
        [make_event("recent", "warning", timestamp=recent_now)],
    )

    dry = repo.prune(1, 30, dry_run=True)
    assert dry == {"metrics": 2, "incidents": 1, "events": 1}
    assert repo.get_incident("old") is not None
    assert len(repo.recent_metrics(100)) == 3

    pruned = repo.prune(1, 30)
    assert pruned == {"metrics": 2, "incidents": 1, "events": 1}
    assert repo.get_incident("old") is None
    assert repo.get_incident("recent") is not None
    assert len(repo.recent_metrics(100)) == 1


def test_prune_keeps_active_incidents_even_when_old(tmp_path):
    repo = open_repo(tmp_path)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    active = make_incident(
        "active-old",
        state=IncidentState.ACTIVE,
        started_at=old,
        updated_at=old,
    )
    repo.record_cycle(
        make_snapshot(timestamp=old),
        [active],
        [make_event("active-old", "warning", timestamp=old)],
    )
    repo.record_metric_only(make_snapshot(timestamp=old))

    pruned = repo.prune(1, 30)
    assert pruned["incidents"] == 0
    assert repo.get_incident("active-old") is not None
    assert repo.recent_metrics(100) == []


def test_empty_database(tmp_path):
    repo = open_repo(tmp_path)
    assert repo.recent_metrics(10) == []
    assert repo.list_incidents() == []
    assert repo.active_incidents() == []
    assert repo.get_incident("missing") is None
    assert repo.prune(1, 30, dry_run=True) == {"metrics": 0, "incidents": 0, "events": 0}


def test_incident_list_filters_and_ordering(tmp_path):
    repo = open_repo(tmp_path)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    recovered = make_incident(
        "recovered",
        state=IncidentState.RECOVERED,
        started_at=old,
        updated_at=old,
        recovered_at=old,
    )
    active = make_incident("active")
    repo.record_cycle(make_snapshot(timestamp=old), [recovered], [])
    repo.record_cycle(make_snapshot(), [active], [])

    assert [item.id for item in repo.list_incidents()] == ["active", "recovered"]
    assert [item.id for item in repo.list_incidents(state="active")] == ["active"]
    assert len(repo.list_incidents(state="recovered")) == 1


def test_json_blobs_roundtrip_for_complex_snapshot(tmp_path):
    repo = open_repo(tmp_path)

    snapshot = replace(
        make_snapshot(
            disks=(
                DiskSample("/", "/dev/sda1", 1000, 400, 600, 40.0, 10, 20, 1.0, 2.0),
                DiskSample("/data", "/dev/sdb1", 2000, 1000, 1000, 50.0, 30, 40, 3.0, 4.0),
            ),
            processes=(make_process(pid=7, name="worker"),),
            synthetic=True,
            errors={"processes": "AccessDenied"},
        ),
        sensors=SensorsSample({"cpu/temp": 45.0}, True, None),
    )
    repo.record_cycle(snapshot, [], [])

    stored = repo.recent_metrics(1)[0]
    assert len(stored["disks"]) == 2
    assert stored["disks"][1]["mount"] == "/data"
    assert stored["sensors"]["readings"] == {"cpu/temp": 45.0}
    assert stored["synthetic"] is True
    assert stored["errors"] == {"processes": "AccessDenied"}


def test_corrupt_database_raises_storage_error(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("this is not a sqlite database", encoding="utf-8")
    with pytest.raises(StorageError):
        Repository(bad).initialize()


def test_integrity_check_and_database_size(tmp_path):
    repo = open_repo(tmp_path)
    repo.record_metric_only(make_snapshot())
    assert repo.integrity_check() == "ok"
    assert repo.database_size() > 0


def test_parameterized_queries_handle_quoted_ids(tmp_path):
    repo = open_repo(tmp_path)
    incident = make_incident("bad'; DROP TABLE incidents;--")
    repo.record_cycle(make_snapshot(), [incident], [make_event(incident.id, "warning")])
    assert repo.get_incident(incident.id) is not None
    assert len(repo.list_incidents()) == 1
    assert repo.integrity_check() == "ok"


def test_direct_sql_retention_update(tmp_path):
    repo = open_repo(tmp_path)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    repo.record_metric_only(make_snapshot(timestamp=old))
    with closing(sqlite3.connect(repo.database.path)) as connection:
        connection.execute("UPDATE metrics SET ts = ?", (old.isoformat(timespec="microseconds"),))
    assert len(repo.recent_metrics(10)) == 1
    assert repo.prune(1, 30)["metrics"] == 1
    assert repo.recent_metrics(10) == []
