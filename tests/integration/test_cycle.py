"""Service-level integration tests across restarts and graceful shutdown."""

from __future__ import annotations

import threading
from datetime import timedelta

from helpers import (
    BASE,
    make_process,
    make_snapshot,
    snapshots_for_cpu,
    write_config,
)

from argus.config import load_config
from argus.service import ArgusService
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


def build_config(tmp_path, rules: str, *, db_name: str = "argus.db"):
    body = f"""
[general]
database_path = "{tmp_path / db_name}"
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

{rules}"""
    return load_config(write_config(tmp_path, body, name="argus.toml"))


CPU_RULES = """
[[rules]]
name = "CPU"
metric = "cpu_percent"
operator = ">"
warning = 80
critical = 95
sustained = 2
recovery_samples = 2
"""


def test_recovery_after_service_restart_and_dedup(tmp_path):
    config = build_config(tmp_path, CPU_RULES)
    repo = Repository(config.general.database_path)
    repo.initialize()

    high = snapshots_for_cpu([90, 90], start=BASE)
    service1 = ArgusService(config, repo, SequenceCollector(high))
    service1.run_once()
    second = service1.run_once()
    assert len(second.evaluation.incidents) == 1
    incident_id = second.evaluation.incidents[0].id
    assert repo.get_incident(incident_id).state.value == "active"

    # New process, same database: still-violating cycle must not reopen.
    service2 = ArgusService(
        config,
        repo,
        SequenceCollector(
            snapshots_for_cpu([90, 90, 10, 10, 10], start=BASE + timedelta(seconds=100))
        ),
    )
    results = [service2.run_once() for _ in range(5)]
    assert all(
        not result.evaluation.incidents or result.evaluation.incidents[0].id != incident_id
        for result in results[:2]
    )
    assert any(
        any(item.state.value == "recovered" for item in result.evaluation.incidents)
        for result in results
    )
    stored = repo.get_incident(incident_id)
    assert stored is not None
    assert stored.state.value == "recovered"
    assert stored.recovered_at is not None
    assert len(repo.recent_metrics(100)) == 7


def test_process_missing_recovery_end_to_end(tmp_path):
    rules = """
[[monitored_processes]]
name = "worker"

[[rules]]
name = "Worker missing"
metric = "process_running"
operator = "=="
warning = 0
critical = 0
target = "name:worker"
sustained = 2
recovery_samples = 2
"""
    config = build_config(tmp_path, rules)
    repo = Repository(config.general.database_path)
    repo.initialize()

    missing = make_snapshot(processes=())
    found = make_snapshot(processes=(make_process(name="worker"),))
    service1 = ArgusService(config, repo, SequenceCollector([missing, missing]))
    service1.run_once()
    opened = service1.run_once()
    assert len(opened.evaluation.incidents) == 1
    incident_id = opened.evaluation.incidents[0].id

    service2 = ArgusService(
        config,
        repo,
        SequenceCollector([found, found, found]),
    )
    service2.run_once()
    service2.run_once()
    final = service2.run_once()
    assert any(item.state.value == "recovered" for item in final.evaluation.incidents)
    assert repo.get_incident(incident_id).state.value == "recovered"


def test_graceful_stop_event_returns_cleanly(tmp_path):
    config = build_config(tmp_path, CPU_RULES)
    repo = Repository(config.general.database_path)
    repo.initialize()
    service = ArgusService(
        config,
        repo,
        SequenceCollector(snapshots_for_cpu([50] * 20)),
    )
    stop = threading.Event()
    emitted = []

    def emit(result):
        emitted.append(result)
        if len(emitted) >= 3:
            stop.set()

    code = service.run(
        interval=0.01,
        once=False,
        duration=None,
        simulate=None,
        stop_event=stop,
        emit=emit,
        prune_every=1000,
    )
    assert code == 0
    assert len(emitted) >= 3
    assert all(result.snapshot.synthetic is False for result in emitted)


def test_bounded_duration_returns_cleanly(tmp_path):
    config = build_config(tmp_path, CPU_RULES)
    repo = Repository(config.general.database_path)
    repo.initialize()
    service = ArgusService(
        config,
        repo,
        SequenceCollector(snapshots_for_cpu([50] * 50)),
    )
    emitted = []
    code = service.run(
        interval=0.01,
        once=False,
        duration=0.05,
        simulate=None,
        stop_event=threading.Event(),
        emit=emitted.append,
        prune_every=1000,
    )
    assert code == 0
    assert len(emitted) >= 2


def test_metrics_and_incidents_are_persisted(tmp_path):
    config = build_config(tmp_path, CPU_RULES)
    repo = Repository(config.general.database_path)
    repo.initialize()
    service = ArgusService(
        config,
        repo,
        SequenceCollector(snapshots_for_cpu([90, 90, 10, 10], start=BASE)),
    )
    for _ in range(4):
        service.run_once()

    assert len(repo.recent_metrics(100)) == 4
    assert len(repo.list_incidents()) == 1
    assert repo.integrity_check() == "ok"
