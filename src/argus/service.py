"""Orchestration for collection, detection, persistence, and output."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from argus.collectors import SystemCollector
from argus.config import Config
from argus.incidents.manager import IncidentManager
from argus.models import EvaluationResult, MetricSnapshot
from argus.monitoring.engine import MonitoringEngine
from argus.simulate import build_synthetic_snapshot
from argus.storage import Repository


@dataclass
class CycleResult:
    snapshot: MetricSnapshot
    evaluation: EvaluationResult


Emit = Callable[[CycleResult], None]


class ArgusService:
    """Coordinates one monitoring cycle and the bounded/foreground loop."""

    def __init__(
        self,
        config: Config,
        repository: Repository | None = None,
        collector: SystemCollector | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.repository = repository or Repository(config.general.database_path)
        self.collector = collector or SystemCollector()
        self.logger = logger or logging.getLogger("argus")
        self.engine = MonitoringEngine(
            config.rules,
            config.process_specs,
            config.monitoring.unresponsive_after_seconds,
        )
        self.manager = IncidentManager(self.repository, config.rules, logger=self.logger)
        self._ready = False

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        self.repository.initialize()
        self.engine.attach(self.repository.active_incidents())
        self._ready = True

    def collect(self, simulate: str | None = None) -> MetricSnapshot:
        if simulate is not None:
            return build_synthetic_snapshot(simulate)
        return self.collector.collect(
            self.config.process_specs,
            self.config.monitoring.top_process_count,
            self.config.processes.include_command_line,
        )

    def run_once(self, simulate: str | None = None) -> CycleResult:
        self._ensure_ready()
        snapshot = self.collect(simulate)
        evaluation = self.engine.evaluate(snapshot)
        self.manager.record_cycle(snapshot, evaluation)
        return CycleResult(snapshot=snapshot, evaluation=evaluation)

    def run(
        self,
        *,
        interval: float,
        once: bool,
        duration: float | None,
        simulate: str | None,
        stop_event: threading.Event,
        emit: Emit,
        prune_every: int = 30,
    ) -> int:
        """Run until ``once``, ``duration``, or ``stop_event`` is set.

        The loop performs at least one cycle. Sleeping via ``Event.wait`` keeps
        shutdown responsive instead of blocking until the next interval.
        """
        self._ensure_ready()
        started = time.monotonic()
        since_prune = 0
        while not stop_event.is_set():
            result = self.run_once(simulate)
            since_prune += 1
            emit(result)
            if once or (duration is not None and time.monotonic() - started >= duration):
                break
            if since_prune >= prune_every:
                counts = self.repository.prune(
                    self.config.general.retention_days,
                    self.config.general.incident_retention_days,
                )
                self.logger.info("pruned expired data: %s", counts)
                since_prune = 0
            stop_event.wait(interval)
        return 0
