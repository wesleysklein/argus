"""Diagnostic facts, hypotheses, and actions for every metric family."""

from __future__ import annotations

from dataclasses import replace

from helpers import make_incident, make_process, make_snapshot

from argus.incidents.diagnostics import build_diagnostic
from argus.models import (
    Comparator,
    DiskSample,
    MemorySample,
    NetworkSample,
    ProcessTargetState,
)
from argus.rules import Rule


def rule(
    metric: str,
    *,
    target: str | None = None,
    warning: float = 80,
    critical: float = 95,
) -> Rule:
    return Rule(
        name="Test",
        metric=metric,
        operator=Comparator.GT,
        warning=warning,
        critical=critical,
        target=target,
        sustained=2,
        recovery_samples=2,
    )


def incident(value: float, target: str | None = None):
    return replace(
        make_incident(),
        measurements={"value": value, "phase": "critical", "target": target},
    )


def target(
    *,
    found: bool = True,
    cpu_percent: float | None = 99.0,
    memory_percent: float | None = 99.0,
    unresponsive: bool = False,
) -> ProcessTargetState:
    return ProcessTargetState(
        target="name:worker",
        found=found,
        pids=(123,) if found else (),
        cpu_percent=cpu_percent if found else None,
        memory_percent=memory_percent if found else None,
        memory_bytes=1024**3 if found else None,
        unresponsive=unresponsive,
        restarted=False,
    )


def assert_diagnostic(diagnostic: dict, *, synthetic: bool | None = None) -> None:
    assert diagnostic["root_cause"] == "not determined"
    assert diagnostic["confidence"] == "unconfirmed"
    assert diagnostic["observations"]
    assert diagnostic["hypotheses"]
    assert diagnostic["recommended_actions"]
    assert diagnostic["affected_rule"]["metric"]
    assert diagnostic["host"]["hostname"] == "test-host"
    if synthetic is not None:
        assert diagnostic["synthetic"] is synthetic


def test_memory_diagnostic_includes_usage_and_top_consumers():
    snapshot = make_snapshot(
        memory=90,
        swap=10,
        processes=(make_process(name="worker", memory_percent=80, cpu_percent=5),),
    )
    diagnostic = build_diagnostic(
        incident(90),
        rule("memory_percent"),
        snapshot,
        [90.0, 90.0],
        {},
    )
    text = "\n".join(diagnostic["observations"])
    assert "Memory utilization is 90.0%" in text
    assert "Memory: " in text
    assert "Highest memory consumers" in text
    assert any("top memory consumers" in action for action in diagnostic["recommended_actions"])
    assert_diagnostic(diagnostic)


def test_swap_diagnostic_includes_swap_usage():
    snapshot = make_snapshot(memory=10, swap=90)
    diagnostic = build_diagnostic(
        incident(90),
        rule("swap_percent"),
        snapshot,
        [90.0],
        {},
    )
    assert any("swap" in observation.lower() for observation in diagnostic["observations"])
    assert_diagnostic(diagnostic)


def test_disk_diagnostic_includes_usage_io_and_tb():
    disks = (
        DiskSample(
            "/",
            "/dev/sda1",
            2 * 1024**4,
            int(2 * 1024**4 * 95 / 100),
            int(2 * 1024**4 * 5 / 100),
            95.0,
            1000,
            2000,
            99.0,
            88.0,
        ),
        DiskSample("/data", "/dev/sdb1", 1000, 100, 900, 10.0, 0, 0, 0.0, 0.0),
    )
    snapshot = make_snapshot(disk=95, disks=disks, memory=10)
    diagnostic = build_diagnostic(
        incident(95, "/"),
        rule("disk_percent", target="/"),
        snapshot,
        [95.0, 95.0],
        {},
    )
    text = "\n".join(diagnostic["observations"])
    assert "utilization is 95.0%" in text
    assert "Disk:" in text
    assert "I/O rate" in text
    assert "TB" in text
    assert any(
        "large files or active writers" in action for action in diagnostic["recommended_actions"]
    )
    assert_diagnostic(diagnostic)


def test_disk_diagnostic_with_missing_target_uses_generic_subject():
    snapshot = make_snapshot(disk=10)
    diagnostic = build_diagnostic(
        incident(10, "/missing"),
        rule("disk_percent", target="/missing"),
        snapshot,
        [10.0],
        {},
    )
    text = "\n".join(diagnostic["observations"])
    assert "/missing utilization is 10.0%" in text
    assert_diagnostic(diagnostic)


def test_network_diagnostic_includes_rates():
    snapshot = make_snapshot(
        network_sample=NetworkSample(
            bytes_sent=1,
            bytes_recv=2,
            sent_mbps=99.0,
            recv_mbps=88.0,
        )
    )
    diagnostic = build_diagnostic(
        incident(99),
        rule("network_up_mbps"),
        snapshot,
        [99.0],
        {},
    )
    text = "\n".join(diagnostic["observations"])
    assert "Transmit rate is 99.0 Mbps" in text
    assert "Total counters" in text
    assert_diagnostic(diagnostic)


def test_process_cpu_diagnostic_includes_target_state():
    snapshot = make_snapshot(
        processes=(make_process(name="worker", cpu_percent=99, memory_percent=10),)
    )
    diagnostic = build_diagnostic(
        incident(99, "name:worker"),
        rule("process_cpu_percent", target="name:worker"),
        snapshot,
        [99.0, 99.0],
        {"name:worker": target()},
    )
    text = "\n".join(diagnostic["observations"])
    assert "name:worker" in text
    assert "99.0%" in text
    assert any(
        "CPU behavior of name:worker" in action for action in diagnostic["recommended_actions"]
    )
    assert_diagnostic(diagnostic)


def test_process_missing_diagnostic_mentions_not_running():
    snapshot = make_snapshot(processes=())
    diagnostic = build_diagnostic(
        incident(0, "name:worker"),
        rule("process_running", target="name:worker", warning=0, critical=0),
        snapshot,
        [0.0, 0.0],
        {"name:worker": target(found=False, cpu_percent=None, memory_percent=None)},
    )
    text = "\n".join(diagnostic["observations"])
    assert "not running" in text or "missing" in text.lower()
    assert any("expected to be running" in action for action in diagnostic["recommended_actions"])
    assert_diagnostic(diagnostic)


def test_process_unresponsive_diagnostic():
    snapshot = make_snapshot(processes=(make_process(name="worker", cpu_percent=0.0),))
    diagnostic = build_diagnostic(
        incident(1, "name:worker"),
        rule("process_unresponsive", target="name:worker", warning=0, critical=1),
        snapshot,
        [1.0, 1.0],
        {"name:worker": target(unresponsive=True, cpu_percent=0.0)},
    )
    text = "\n".join(diagnostic["observations"])
    assert "CPU-time progress" in text
    assert any("state, threads" in action for action in diagnostic["recommended_actions"])
    assert_diagnostic(diagnostic)


def test_process_memory_diagnostic():
    snapshot = make_snapshot(
        processes=(make_process(name="worker", cpu_percent=1.0, memory_percent=99),)
    )
    diagnostic = build_diagnostic(
        incident(99, "name:worker"),
        rule("process_memory_percent", target="name:worker"),
        snapshot,
        [99.0, 99.0],
        {"name:worker": target(memory_percent=99.0)},
    )
    text = "\n".join(diagnostic["observations"])
    assert "memory" in text.lower()
    assert any(
        "memory usage of name:worker" in action for action in diagnostic["recommended_actions"]
    )
    assert_diagnostic(diagnostic)


def test_unknown_metric_uses_generic_facts_and_actions():
    snapshot = make_snapshot(cpu=50, memory=40)
    diagnostic = build_diagnostic(
        incident(42),
        rule("bogus_metric", warning=40, critical=41),
        snapshot,
        [42.0],
        {},
    )
    assert any("Measured bogus_metric" in observation for observation in diagnostic["observations"])
    assert any(
        "Correlate with application logs" in action for action in diagnostic["recommended_actions"]
    )
    assert_diagnostic(diagnostic)


def test_synthetic_and_collector_errors_are_visible():
    snapshot = make_snapshot(
        memory=99,
        synthetic=True,
        errors={"disk": "permission denied"},
    )
    diagnostic = build_diagnostic(
        incident(99),
        rule("memory_percent"),
        snapshot,
        [99.0],
        {},
    )
    assert diagnostic["synthetic"] is True
    assert diagnostic["observations"][0].startswith("This incident is based on synthetic")
    assert any("Collector errors" in observation for observation in diagnostic["observations"])
    assert_diagnostic(diagnostic, synthetic=True)


def test_terabyte_bytes_are_not_reported_as_thousand_tb():
    snapshot = make_snapshot(
        memory=83,
        swap=0,
    )

    snapshot = replace(
        snapshot,
        memory=MemorySample(
            total_bytes=3 * 1024**4,
            used_bytes=int(3 * 1024**4 * 83 / 100),
            available_bytes=int(3 * 1024**4 * 17 / 100),
            percent=83.0,
        ),
    )
    diagnostic = build_diagnostic(
        incident(83),
        rule("memory_percent"),
        snapshot,
        [83.0],
        {},
    )
    text = "\n".join(diagnostic["observations"])
    assert "2.5 TB" in text
    assert "1747.0 TB" not in text
