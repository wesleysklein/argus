"""Collector tests with mocked psutil data."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from helpers import make_snapshot

import argus.collectors.cpu as cpu_module
import argus.collectors.disk as disk_module
import argus.collectors.memory as memory_module
import argus.collectors.network as network_module
import argus.collectors.processes as processes_module
import argus.collectors.sensors as sensors_module
import argus.collectors.system as system_module
from argus.collectors.base import CollectContext
from argus.collectors.cpu import CpuCollector
from argus.collectors.disk import DiskCollector
from argus.collectors.memory import MemoryCollector, SwapCollector
from argus.collectors.network import NetworkCollector
from argus.collectors.processes import ProcessCollector
from argus.collectors.sensors import SensorsCollector
from argus.collectors.system import SystemCollector
from argus.models import (
    MetricSnapshot,
    ProcessSpec,
)


def ctx(
    *,
    previous: MetricSnapshot | None = None,
    specs: tuple[ProcessSpec, ...] = (),
    top: int = 5,
    include_command_line: bool = False,
    clock: float = 1_000_000.0,
) -> CollectContext:
    return CollectContext(
        previous=previous,
        process_specs=specs,
        top_process_count=top,
        include_command_line=include_command_line,
        clock=lambda: clock,
    )


def snapshot_at(timestamp: datetime, **kwargs) -> MetricSnapshot:
    return MetricSnapshot(
        timestamp=timestamp,
        hostname="test-host",
        uptime_seconds=1000.0,
        errors={},
        synthetic=False,
        **kwargs,
    )


def test_cpu_first_sample_uses_short_interval_and_loads(monkeypatch):
    calls: list[float | None] = []

    def fake_cpu_percent(interval: float | None = None) -> float:
        calls.append(interval)
        return 12.5

    monkeypatch.setattr(cpu_module.psutil, "cpu_percent", fake_cpu_percent)
    monkeypatch.setattr(cpu_module.os, "getloadavg", lambda: (1.0, 2.0, 3.0))
    monkeypatch.setattr(cpu_module.psutil, "cpu_count", lambda logical=True: 8)

    collector = CpuCollector()  # constructor primes the counter with interval=None
    sample = collector.collect(ctx())

    assert calls == [None, 0.1]
    assert sample.percent == 12.5
    assert (sample.load1, sample.load5, sample.load15) == (1.0, 2.0, 3.0)
    assert sample.cores == 8

    second = collector.collect(ctx(clock=1_000_010.0))
    assert calls[-1] is None
    assert second.percent == 12.5


def test_cpu_load_failure_yields_none(monkeypatch):
    monkeypatch.setattr(cpu_module.psutil, "cpu_percent", lambda interval=None: 5.0)

    def broken_loadavg():
        raise OSError("unavailable")

    monkeypatch.setattr(cpu_module.os, "getloadavg", broken_loadavg)
    sample = CpuCollector().collect(ctx())
    assert sample.percent == 5.0
    assert sample.load1 is None


def test_memory_and_swap_collectors(monkeypatch):
    class FakeMemory:
        total = 1000
        available = 400
        percent = 60.0

    class FakeSwap:
        total = 200
        used = 50
        percent = 25.0

    monkeypatch.setattr(memory_module.psutil, "virtual_memory", lambda: FakeMemory())
    monkeypatch.setattr(memory_module.psutil, "swap_memory", lambda: FakeSwap())

    memory = MemoryCollector().collect(ctx())
    assert memory.percent == 60.0
    assert memory.total_bytes == 1000
    assert memory.used_bytes == 600
    assert memory.available_bytes == 400

    swap = SwapCollector().collect(ctx())
    assert swap.percent == 25.0
    assert swap.total_bytes == 200
    assert swap.used_bytes == 50


def test_disk_rates_compute_between_cycles(monkeypatch):
    class FakeUsage:
        def __init__(self, total: int, used: int, free: int, percent: float):
            self.total = total
            self.used = used
            self.free = free
            self.percent = percent

    class FakeCounter:
        def __init__(self, read: int, write: int):
            self.read_bytes = read
            self.write_bytes = write

    partitions = [
        type("Partition", (), {"mountpoint": "/", "device": "/dev/sda1"})(),
        type("Partition", (), {"mountpoint": "/unreadable", "device": "/dev/sdb1"})(),
    ]
    counters = {"sda1": FakeCounter(1000, 2000), "sdb1": FakeCounter(0, 0)}

    def fake_usage(mount: str):
        if mount == "/":
            return FakeUsage(1000, 400, 600, 40.0)
        raise OSError("gone")

    monkeypatch.setattr(disk_module.psutil, "disk_partitions", lambda all=False: partitions)
    monkeypatch.setattr(disk_module.psutil, "disk_usage", fake_usage)
    monkeypatch.setattr(disk_module.psutil, "disk_io_counters", lambda perdisk=False: counters)

    collector = DiskCollector()
    first = collector.collect(ctx(clock=1_000.0))
    assert len(first) == 1
    assert first[0].mount == "/"
    assert first[0].percent == 40.0
    assert first[0].read_mbps is None
    assert first[0].write_mbps is None

    counters["sda1"] = FakeCounter(3000, 5000)
    previous = make_snapshot(disks=first, timestamp=datetime.fromtimestamp(1000.0, tz=UTC))
    second = collector.collect(ctx(previous=previous, clock=1_002.0))
    assert second[0].read_mbps == pytest.approx(0.008)
    assert second[0].write_mbps == pytest.approx(0.012)


def test_disk_device_suffix_fallback(monkeypatch):
    class FakeUsage:
        total = 100
        used = 50
        free = 50
        percent = 50.0

    class FakeCounter:
        read_bytes = 0
        write_bytes = 0

    partitions = [type("P", (), {"mountpoint": "/", "device": "/dev/sda1"})()]
    monkeypatch.setattr(disk_module.psutil, "disk_partitions", lambda all=False: partitions)
    monkeypatch.setattr(disk_module.psutil, "disk_usage", lambda mount: FakeUsage())
    monkeypatch.setattr(
        disk_module.psutil,
        "disk_io_counters",
        lambda perdisk=False: {"sda": FakeCounter()},
    )
    sample = DiskCollector().collect(ctx())[0]
    assert sample.device == "/dev/sda1"


def test_disk_without_partitions_raises(monkeypatch):
    monkeypatch.setattr(
        __import__("argus.collectors.disk", fromlist=["psutil"]).psutil,
        "disk_partitions",
        lambda all=False: [],
    )
    with pytest.raises(RuntimeError, match="no disk partitions"):
        DiskCollector().collect(ctx())


def test_disk_with_no_readable_mounts_raises(monkeypatch):
    partitions = [type("P", (), {"mountpoint": "/bad", "device": "/dev/sdb1"})()]

    def fake_usage(mount: str):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(
        __import__("argus.collectors.disk", fromlist=["psutil"]).psutil,
        "disk_partitions",
        lambda all=False: partitions,
    )
    monkeypatch.setattr(
        __import__("argus.collectors.disk", fromlist=["psutil"]).psutil,
        "disk_usage",
        fake_usage,
    )
    with pytest.raises(RuntimeError, match="no readable disk mounts"):
        DiskCollector().collect(ctx())


def test_network_rates_compute_between_cycles(monkeypatch):
    class FakeCounters:
        def __init__(self, sent: int, recv: int):
            self.bytes_sent = sent
            self.bytes_recv = recv

    monkeypatch.setattr(
        network_module.psutil,
        "net_io_counters",
        lambda pernic=False: FakeCounters(1000, 2000),
    )
    collector = NetworkCollector()
    first = collector.collect(ctx(clock=1_000.0))
    assert first.sent_mbps is None
    assert first.recv_mbps is None

    monkeypatch.setattr(
        network_module.psutil,
        "net_io_counters",
        lambda pernic=False: FakeCounters(3000, 5000),
    )
    previous = make_snapshot(network_sample=first, timestamp=datetime.fromtimestamp(1000.0, tz=UTC))
    second = collector.collect(ctx(previous=previous, clock=1_002.0))
    assert second.sent_mbps == pytest.approx(0.008)
    assert second.recv_mbps == pytest.approx(0.012)


def test_sensors_available_empty_and_errors(monkeypatch):
    monkeypatch.setattr(
        sensors_module.psutil,
        "sensors_thermal_fans",
        lambda: {"cpu": {"temp1": 45.0, "fan1": 2000}},
        raising=False,
    )
    sample = SensorsCollector().collect(ctx())
    assert sample.available is True
    assert sample.readings["cpu/temp1"] == 45.0
    assert sample.readings["cpu/fan1"] == 2000.0

    monkeypatch.setattr(sensors_module.psutil, "sensors_thermal_fans", lambda: {}, raising=False)
    empty = SensorsCollector().collect(ctx())
    assert empty.available is False
    assert "no thermal" in (empty.reason or "")

    def unsupported():
        raise AttributeError("unsupported")

    monkeypatch.setattr(
        sensors_module.psutil,
        "sensors_thermal_fans",
        unsupported,
        raising=False,
    )
    unsupported = SensorsCollector().collect(ctx())
    assert unsupported.available is False
    assert "not supported" in (unsupported.reason or "")

    def boom():
        raise OSError("no sensors")

    monkeypatch.setattr(
        sensors_module.psutil,
        "sensors_thermal_fans",
        boom,
        raising=False,
    )
    unavailable = SensorsCollector().collect(ctx())
    assert unavailable.available is False
    assert "unavailable" in (unavailable.reason or "")


def _fake_process(
    pid: int,
    name: str,
    cpu_total: float,
    memory_percent: float = 1.0,
    status: str = "running",
    cmdline: tuple[str, ...] | None = None,
) -> Any:
    return type(
        "Proc",
        (),
        {
            "info": {
                "pid": pid,
                "name": name,
                "cpu_times": type("Times", (), {"user": cpu_total / 2, "system": cpu_total / 2})(),
                "memory_info": type("Mem", (), {"rss": 1024 * 1024})(),
                "memory_percent": memory_percent,
                "status": status,
                "create_time": 1000.0,
                "cmdline": cmdline,
            }
        },
    )()


def test_process_cpu_derived_from_previous_cycle(monkeypatch):
    procs = [
        _fake_process(1, "worker", 0.0, 10.0),
        _fake_process(2, "other", 0.0, 20.0, "sleeping"),
    ]
    monkeypatch.setattr(
        processes_module.psutil,
        "process_iter",
        lambda attrs=None, ad_value=None: procs,
    )
    collector = ProcessCollector()
    first = collector.collect(ctx(specs=(ProcessSpec(name="worker"),), clock=1_000.0))
    assert len(first.matches) == 1
    assert first.matches[0].pid == 1
    assert first.matches[0].cpu_percent is None
    assert len(first.top) == 2

    for proc in procs:
        proc.info["cpu_times"].user = 0.0
        proc.info["cpu_times"].system = 0.0
    procs[0].info["cpu_times"].user = 5.0
    procs[0].info["cpu_times"].system = 5.0
    procs[1].info["cpu_times"].user = 1.0
    procs[1].info["cpu_times"].system = 1.0

    second = collector.collect(
        ctx(
            previous=make_snapshot(
                processes=first.top, timestamp=datetime.fromtimestamp(1000.0, tz=UTC)
            ),
            specs=(ProcessSpec(name="worker"),),
            clock=1_010.0,
        )
    )
    assert second.matches[0].cpu_percent == pytest.approx(100.0)
    assert second.matches[0].matched_targets == ("name:worker",)
    assert second.matches[0].cmdline is None
    assert second.top[0].pid == 1


def test_process_top_sorted_by_cpu_then_memory(monkeypatch):
    procs = [
        _fake_process(1, "low", 0.0, 1.0),
        _fake_process(2, "mid", 0.0, 2.0),
        _fake_process(3, "high", 0.0, 3.0),
    ]
    monkeypatch.setattr(
        processes_module.psutil, "process_iter", lambda attrs=None, ad_value=None: procs
    )
    collector = ProcessCollector()
    first = collector.collect(ctx(specs=(), top=2, clock=1_000.0))
    assert first.top[0].name == "high"
    assert first.top[1].name == "mid"

    for proc in procs:
        proc.info["cpu_times"].user = 0.0
        proc.info["cpu_times"].system = 0.0
    procs[0].info["cpu_times"].user = 5.0
    procs[0].info["cpu_times"].system = 5.0
    procs[1].info["cpu_times"].user = 10.0
    procs[1].info["cpu_times"].system = 10.0
    procs[2].info["cpu_times"].user = 15.0
    procs[2].info["cpu_times"].system = 15.0
    second = collector.collect(
        ctx(
            previous=make_snapshot(
                processes=first.top, timestamp=datetime.fromtimestamp(1000.0, tz=UTC)
            ),
            specs=(),
            top=2,
            clock=1_010.0,
        )
    )
    assert [proc.name for proc in second.top] == ["high", "mid"]
    assert second.top[0].cpu_percent == pytest.approx(300.0)


def test_process_cmdline_retained_only_when_requested(monkeypatch):
    procs = [_fake_process(1, "worker", 0.0, cmdline=("python", "script.py", "secret"))]
    monkeypatch.setattr(
        processes_module.psutil, "process_iter", lambda attrs=None, ad_value=None: procs
    )
    collector = ProcessCollector()

    hidden = collector.collect(
        ctx(specs=(ProcessSpec(cmdline_contains="secret"),), include_command_line=False)
    )
    assert hidden.matches[0].matched_targets == ("cmd:secret",)
    assert hidden.matches[0].cmdline is None

    visible = collector.collect(
        ctx(specs=(ProcessSpec(cmdline_contains="secret"),), include_command_line=True)
    )
    assert visible.matches[0].cmdline == ("python", "script.py", "secret")


def test_processes_empty(monkeypatch):
    monkeypatch.setattr(
        processes_module.psutil, "process_iter", lambda attrs=None, ad_value=None: []
    )
    data = ProcessCollector().collect(ctx(specs=(ProcessSpec(name="worker"),)))
    assert data.matches == ()
    assert data.top == ()


def test_system_collector_isolates_failures(monkeypatch):
    def boom(self, context):
        raise RuntimeError("memory collector exploded")

    monkeypatch.setattr(system_module.MemoryCollector, "collect", boom)
    now = {"value": 1_700_000_000.0}

    def clock() -> float:
        now["value"] += 10.0
        return now["value"]

    collector = SystemCollector(clock=clock)
    first = collector.collect()
    second = collector.collect()

    assert first.errors["memory"].startswith("RuntimeError")
    assert first.memory is None
    assert first.cpu is not None
    assert first.disks
    assert first.processes.top
    assert "uptime" not in first.errors
    assert first.uptime_seconds is not None
    assert first.disks[0].read_mbps is None
    assert second.disks[0].read_mbps is not None
