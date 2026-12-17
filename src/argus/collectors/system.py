"""Orchestrates individual collectors into one metric snapshot."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import psutil

from argus.collectors.base import CollectContext
from argus.collectors.cpu import CpuCollector
from argus.collectors.disk import DiskCollector
from argus.collectors.memory import MemoryCollector, SwapCollector
from argus.collectors.network import NetworkCollector
from argus.collectors.processes import ProcessCollector
from argus.collectors.sensors import SensorsCollector
from argus.models import MetricSnapshot, ProcessData, ProcessSpec, SensorsSample


def _uptime(context: CollectContext) -> float:
    return context.clock() - psutil.boot_time()


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "unknown"


class SystemCollector:
    """Runs every enabled-ish collector and records per-source failures.

    Collectors are deliberately independent: one failing source cannot prevent
    metrics, incidents, or reporting from the remaining sources.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._cpu = CpuCollector()
        self._last: MetricSnapshot | None = None

    def collect(
        self,
        process_specs: tuple[ProcessSpec, ...] = (),
        top_process_count: int = 5,
        include_command_line: bool = False,
    ) -> MetricSnapshot:
        now = self._clock()
        context = CollectContext(
            previous=self._last,
            process_specs=tuple(process_specs),
            top_process_count=top_process_count,
            include_command_line=include_command_line,
            clock=lambda: now,
        )
        errors: dict[str, str] = {}

        def run(
            name: str,
            func: Callable[[CollectContext], Any],
            default: Any,
        ) -> Any:
            try:
                return func(context)
            except Exception as exc:  # isolate a single bad data source
                errors[name] = f"{type(exc).__name__}: {exc}"
                return default

        snapshot = MetricSnapshot(
            timestamp=datetime.fromtimestamp(now, tz=UTC),
            hostname=_hostname(),
            cpu=run("cpu", self._cpu.collect, None),
            memory=run("memory", MemoryCollector().collect, None),
            swap=run("swap", SwapCollector().collect, None),
            disks=run("disk", DiskCollector().collect, ()),
            network=run("network", NetworkCollector().collect, None),
            sensors=run(
                "sensors",
                SensorsCollector().collect,
                SensorsSample({}, False, "collector failed"),
            ),
            processes=run(
                "processes",
                ProcessCollector().collect,
                ProcessData((), ()),
            ),
            uptime_seconds=run("uptime", _uptime, None),
            errors=errors,
        )
        self._last = snapshot
        return snapshot
