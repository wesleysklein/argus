"""Disk utilisation and per-device I/O rates."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import psutil

from argus.collectors.base import CollectContext
from argus.models import DiskSample

MB = 1_000_000


def _rate(
    previous_bytes: int | None,
    current_bytes: int,
    elapsed_seconds: float,
) -> float | None:
    """Return a megabit-per-second rate, or ``None`` when history is unavailable."""
    if previous_bytes is None or elapsed_seconds <= 0:
        return None
    delta = max(0, current_bytes - previous_bytes)
    return delta * 8 / elapsed_seconds / 1_000_000


def _counter_for_device(device: str | None, counters: dict[str, Any]) -> Any | None:
    """Find the I/O counter that best matches a mounted device."""
    if not device or not counters:
        return None
    name = Path(device).name
    if name in counters:
        return counters[name]
    stripped = re.sub(r"\d+$", "", name)
    candidates = [name]
    if stripped and stripped != name:
        candidates.append(stripped)
    for candidate in candidates:
        if candidate in counters:
            return counters[candidate]
    # Whole-disk counters often omit the partition suffix (e.g. disk2s1 -> disk2).
    for key, value in counters.items():
        if len(key) >= 3 and len(name) >= len(key) and name.startswith(key):
            return value
    return None


class DiskCollector:
    def collect(self, context: CollectContext) -> tuple[DiskSample, ...]:
        partitions = psutil.disk_partitions(all=False)
        if not partitions:
            raise RuntimeError("no disk partitions reported")
        counters_raw = psutil.disk_io_counters(perdisk=True) or {}
        counters: dict[str, Any] = {str(key): value for key, value in counters_raw.items()}

        previous_mounts = (
            {disk.mount: disk for disk in context.previous.disks} if context.previous else {}
        )
        elapsed = 0.0
        if context.previous is not None:
            elapsed = context.clock() - context.previous.timestamp.timestamp()
        samples: list[DiskSample] = []

        for partition in partitions:
            mount = partition.mountpoint
            try:
                usage = psutil.disk_usage(mount)
            except (OSError, RuntimeError):
                # Unreadable or disappearing mounts are normal in containers.
                continue
            counter = _counter_for_device(partition.device, counters)
            previous = previous_mounts.get(mount)
            read_bytes = int(getattr(counter, "read_bytes", 0) or 0)
            write_bytes = int(getattr(counter, "write_bytes", 0) or 0)
            if elapsed > 0:
                read_mbps = _rate(previous.read_bytes if previous else None, read_bytes, elapsed)
                write_mbps = _rate(previous.write_bytes if previous else None, write_bytes, elapsed)
            else:
                read_mbps = None
                write_mbps = None
            samples.append(
                DiskSample(
                    mount=mount,
                    device=partition.device or None,
                    total_bytes=usage.total,
                    used_bytes=usage.used,
                    free_bytes=usage.free,
                    percent=usage.percent,
                    read_bytes=read_bytes,
                    write_bytes=write_bytes,
                    read_mbps=read_mbps,
                    write_mbps=write_mbps,
                )
            )

        if not samples:
            raise RuntimeError("no readable disk mounts")
        return tuple(samples)
