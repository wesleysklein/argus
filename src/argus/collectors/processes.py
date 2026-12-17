"""Process collection for monitored targets and top-process context.

Process CPU is derived from CPU-time deltas between cycles. That avoids psutil's
per-process priming behaviour and makes the first cycle explicitly unavailable
rather than a misleading zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import psutil

from argus.collectors.base import CollectContext
from argus.models import ProcessData, ProcessInfo, ProcessSpec


@dataclass(frozen=True, slots=True)
class _RawProcess:
    pid: int
    name: str
    cpu_percent: float | None
    memory_percent: float | None
    memory_bytes: int | None
    status: str
    create_time: float | None
    cpu_time_total: float | None
    cmdline: tuple[str, ...] | None


def _spec_matches(spec: ProcessSpec, proc: _RawProcess) -> bool:
    if spec.pid is not None:
        return proc.pid == spec.pid
    if spec.name is not None:
        return proc.name == spec.name
    if spec.cmdline_contains is not None:
        return any(spec.cmdline_contains in argument for argument in proc.cmdline or ())
    return False


class ProcessCollector:
    def collect(self, context: CollectContext) -> ProcessData:
        need_cmdline = context.include_command_line or any(
            spec.cmdline_contains is not None for spec in context.process_specs
        )
        attrs = [
            "pid",
            "name",
            "cpu_times",
            "memory_info",
            "memory_percent",
            "status",
            "create_time",
        ]
        if need_cmdline:
            attrs.append("cmdline")

        previous: dict[int, tuple[float, datetime]] = {}
        if context.previous is not None:
            for proc in (*context.previous.processes.matches, *context.previous.processes.top):
                if proc.cpu_time_total is not None:
                    previous[proc.pid] = (proc.cpu_time_total, context.previous.timestamp)

        now_dt = datetime.fromtimestamp(context.clock(), tz=UTC)
        raw_processes: list[_RawProcess] = []

        for proc in psutil.process_iter(attrs=attrs, ad_value=None):
            info = proc.info
            pid = info.get("pid")
            if pid is None:
                continue
            cpu_times = info.get("cpu_times")
            cpu_time_total: float | None = None
            if cpu_times is not None:
                try:
                    cpu_time_total = float(cpu_times.user + cpu_times.system)
                except (AttributeError, TypeError):
                    cpu_time_total = None

            cpu_percent: float | None = None
            prior = previous.get(pid)
            if cpu_time_total is not None and prior is not None:
                prior_cpu, prior_time = prior
                elapsed = now_dt.timestamp() - prior_time.timestamp()
                if elapsed > 0 and cpu_time_total >= prior_cpu:
                    cpu_percent = (cpu_time_total - prior_cpu) / elapsed * 100.0

            memory_info = info.get("memory_info")
            memory_bytes = int(memory_info.rss) if memory_info is not None else None
            memory_percent = info.get("memory_percent")
            raw_cmdline = info.get("cmdline")
            cmdline = tuple(raw_cmdline) if raw_cmdline else None

            raw_processes.append(
                _RawProcess(
                    pid=pid,
                    name=info.get("name") or "",
                    cpu_percent=cpu_percent,
                    memory_percent=(float(memory_percent) if memory_percent is not None else None),
                    memory_bytes=memory_bytes,
                    status=info.get("status") or "unknown",
                    create_time=info.get("create_time"),
                    cpu_time_total=cpu_time_total,
                    cmdline=cmdline if need_cmdline else None,
                )
            )

        processed: list[ProcessInfo] = []
        for raw in raw_processes:
            targets = tuple(
                spec.target for spec in context.process_specs if _spec_matches(spec, raw)
            )
            processed.append(
                ProcessInfo(
                    pid=raw.pid,
                    name=raw.name,
                    cpu_percent=raw.cpu_percent,
                    memory_percent=raw.memory_percent,
                    memory_bytes=raw.memory_bytes,
                    status=raw.status,
                    create_time=raw.create_time,
                    cpu_time_total=raw.cpu_time_total,
                    cmdline=raw.cmdline if context.include_command_line else None,
                    matched_targets=targets,
                )
            )

        matches = tuple(proc for proc in processed if proc.matched_targets)
        top = tuple(
            sorted(
                processed,
                key=lambda item: (item.cpu_percent or 0.0, item.memory_percent or 0.0),
                reverse=True,
            )[: context.top_process_count]
        )
        return ProcessData(matches=matches, top=top)
