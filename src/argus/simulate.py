"""Synthetic snapshots for bounded, clearly labelled demonstrations.

Synthetic data is never presented as host measurements. Reports and JSON mark
the snapshot ``synthetic: true`` so demo incidents cannot be mistaken for real ones.
"""

from __future__ import annotations

from datetime import UTC, datetime

from argus.models import (
    CpuSample,
    DiskSample,
    MemorySample,
    MetricSnapshot,
    NetworkSample,
    ProcessData,
    ProcessInfo,
    SensorsSample,
    SwapSample,
)

DEMO_PROCESS_NAME = "demo-worker"
SCENARIOS = ("cpu", "disk", "process", "mixed")


def _process(cpu_percent: float, cpu_time: float = 100.0) -> ProcessInfo:
    return ProcessInfo(
        pid=4242,
        name=DEMO_PROCESS_NAME,
        cpu_percent=cpu_percent,
        memory_percent=8.0,
        memory_bytes=8 * 1024**3,
        status="running",
        create_time=1_700_000_000.0,
        cpu_time_total=cpu_time,
        cmdline=None,
        matched_targets=(f"name:{DEMO_PROCESS_NAME}",),
    )


def _snapshot(
    *,
    timestamp: datetime,
    cpu: float,
    memory: float,
    disk_percent: float,
    process_cpu: float,
) -> MetricSnapshot:
    disk = DiskSample(
        mount="/",
        device="/dev/sda1",
        total_bytes=500 * 1024**3,
        used_bytes=int(500 * 1024**3 * disk_percent / 100),
        free_bytes=int(500 * 1024**3 * (100 - disk_percent) / 100),
        percent=disk_percent,
        read_bytes=1000,
        write_bytes=2000,
        read_mbps=1.5,
        write_mbps=4.0,
    )
    process = _process(process_cpu)
    return MetricSnapshot(
        timestamp=timestamp,
        hostname="synthetic-host",
        cpu=CpuSample(percent=cpu, load1=cpu / 10, load5=cpu / 20, load15=cpu / 30, cores=8),
        memory=MemorySample(
            total_bytes=16 * 1024**3,
            available_bytes=int(16 * 1024**3 * (1 - memory / 100)),
            used_bytes=int(16 * 1024**3 * memory / 100),
            percent=memory,
        ),
        swap=SwapSample(total_bytes=2 * 1024**3, used_bytes=0, percent=0.0),
        disks=(disk,),
        network=NetworkSample(
            bytes_sent=1_000_000,
            bytes_recv=2_000_000,
            sent_mbps=1.5,
            recv_mbps=3.5,
        ),
        sensors=SensorsSample({}, False, "synthetic demo data"),
        processes=ProcessData(matches=(process,), top=(process,)),
        uptime_seconds=86_400,
        errors={},
        synthetic=True,
    )


def build_synthetic_snapshot(scenario: str = "cpu") -> MetricSnapshot:
    """Return a labelled snapshot for a demo scenario."""
    if scenario not in SCENARIOS:
        raise ValueError(
            f"unknown synthetic scenario '{scenario}'; choose from {', '.join(SCENARIOS)}"
        )
    now = datetime.now(UTC)
    if scenario == "cpu":
        return _snapshot(
            timestamp=now,
            cpu=93.0,
            memory=55.0,
            disk_percent=40.0,
            process_cpu=10.0,
        )
    if scenario == "disk":
        return _snapshot(
            timestamp=now,
            cpu=18.0,
            memory=60.0,
            disk_percent=97.0,
            process_cpu=5.0,
        )
    if scenario == "process":
        return _snapshot(
            timestamp=now,
            cpu=20.0,
            memory=70.0,
            disk_percent=45.0,
            process_cpu=99.0,
        )
    return _snapshot(timestamp=now, cpu=96.0, memory=88.0, disk_percent=97.0, process_cpu=99.0)
