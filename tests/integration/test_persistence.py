"""Reminder logic, retention loops, and malformed/stale storage behavior."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime

import pytest
from helpers import (
    make_event,
    make_incident,
    make_snapshot,
    snapshots_for_cpu,
    write_config,
)

from argus.config import Rule, load_config
from argus.incidents.manager import IncidentManager
from argus.models import Comparator, EvaluationResult
from argus.service import ArgusService
from argus.storage.database import StorageError
from argus.storage.repository import Repository


class SequenceCollector:
    def __init__(self, snapshots):
        self._snapshots = list(snapshots)
        self._index = 0

    def collect(self, *args, **kwargs):
        if self._index >= len(self._snapshots):
            raise RuntimeError("sequence exhausted")
        snapshot = self._snapshots[self._index]
        self._index += 1
        return snapshot


def stored(repo: Repository, incident_id: str):
    incident = repo.get_incident(incident_id)
    assert incident is not None
    return incident


def test_manager_notifies_events_and_reminds_active_incidents(tmp_path):
    db = tmp_path / "argus.db"
    repo = Repository(db)
    repo.initialize()
    rule = Rule(
        name="CPU",
        metric="cpu_percent",
        operator=Comparator.GT,
        warning=80,
        critical=95,
        cooldown_seconds=300,
    )
    manager = IncidentManager(repo, [rule])
    snapshot = make_snapshot(cpu=90)

    # New incident with a lifecycle event: notify immediately (no duplicate reminder).
    first = make_incident("inc-1")
    manager.record_cycle(
        snapshot,
        EvaluationResult(
            incidents=[first],
            events=[make_event("inc-1", "warning")],
            restarts=[],
        ),
    )
    assert stored(repo, "inc-1").last_notified_at == snapshot.timestamp

    # New incident without an event: still persisted, then reminded by cooldown logic.
    second = make_incident("inc-2")
    manager.record_cycle(
        snapshot,
        EvaluationResult(incidents=[second], events=[], restarts=[]),
    )
    assert repo.get_incident("inc-2").last_notified_at == snapshot.timestamp

    # Incident whose rule has been removed: no reminder lookup crash.
    orphan = make_incident("inc-3")
    orphan.rule_id = "Missing"
    orphan.rule_name = "Missing"
    manager.record_cycle(
        snapshot,
        EvaluationResult(
            incidents=[orphan],
            events=[make_event("inc-3", "warning")],
            restarts=[],
        ),
    )
    assert repo.get_incident("inc-3").last_notified_at == snapshot.timestamp

    # Recent notifications are not re-sent on an otherwise quiet cycle.
    manager.record_cycle(
        snapshot,
        EvaluationResult(incidents=[], events=[], restarts=[]),
    )
    assert stored(repo, "inc-1").last_notified_at == snapshot.timestamp
    assert len(repo.active_incidents()) == 3


def test_service_prunes_during_loop(tmp_path):
    body = f"""
[general]
database_path = "{tmp_path / "argus.db"}"
log_level = "WARNING"
retention_days = 1
incident_retention_days = 30

[monitoring]
interval_seconds = 1
enabled_collectors = ["cpu"]
top_process_count = 5
unresponsive_after_seconds = 10

[collectors.processes]
include_command_line = false
"""
    config = load_config(write_config(tmp_path, body, name="argus.toml"))
    repo = Repository(config.general.database_path)
    repo.initialize()
    old = make_snapshot(timestamp=datetime(2020, 1, 1, tzinfo=UTC))
    repo.record_metric_only(old)

    service = ArgusService(
        config,
        repo,
        SequenceCollector(snapshots_for_cpu([50] * 20, step=1)),
    )
    code = service.run(
        interval=0.01,
        once=False,
        duration=0.15,
        simulate=None,
        stop_event=threading.Event(),
        emit=lambda result: None,
        prune_every=1,
    )
    assert code == 0
    timestamps = [row["timestamp"] for row in repo.recent_metrics(100)]
    assert all(row.year == 2026 for row in timestamps)


def test_repository_survives_malformed_json_columns(tmp_path):
    db = tmp_path / "argus.db"
    repo = Repository(db)
    repo.initialize()
    repo.record_metric_only(make_snapshot())

    with closing(sqlite3.connect(db)) as connection:
        connection.execute(
            "UPDATE metrics SET disks = 'not json', network = 'not json', "
            "sensors = 'not json', errors = 'not json' WHERE id = (SELECT MAX(id) FROM metrics)"
        )
        connection.commit()

    row = repo.recent_metrics(1)[0]
    assert row["disks"] == []
    assert row["network"] is None
    assert row["sensors"] == {"readings": {}, "available": False}
    assert row["errors"] == {}


def test_database_corrupt_integrity_and_nested_path(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("not a database", encoding="utf-8")
    with pytest.raises(StorageError):
        Repository(bad).integrity_check()
    with pytest.raises(StorageError):
        Repository(bad).initialize()

    nested = tmp_path / "deep" / "nested" / "argus.db"
    repo = Repository(nested)
    repo.initialize()
    assert nested.exists()
    assert repo.integrity_check() == "ok"


def test_synthetic_process_scenario_and_unknown_scenario():
    from argus.simulate import build_synthetic_snapshot

    snapshot = build_synthetic_snapshot("process")
    assert snapshot.synthetic is True
    assert snapshot.processes.top
    assert snapshot.processes.top[0].name == "demo-worker"
    assert snapshot.processes.top[0].cpu_percent == 99.0

    with pytest.raises(ValueError, match="synthetic scenario"):
        build_synthetic_snapshot("bogus")
