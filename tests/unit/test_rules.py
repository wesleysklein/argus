"""Rule evaluation and threshold phase tests."""

from __future__ import annotations

from helpers import make_process, make_snapshot

from argus.models import Comparator, ProcessTargetState
from argus.rules import Phase, Rule, evaluate_rule, phase_for


def target(
    *,
    found: bool = True,
    cpu_percent: float | None = 99.0,
    memory_percent: float | None = 12.0,
    unresponsive: bool = False,
) -> ProcessTargetState:
    return ProcessTargetState(
        target="name:demo-worker",
        found=found,
        pids=(123,) if found else (),
        cpu_percent=cpu_percent,
        memory_percent=memory_percent,
        memory_bytes=100 * 1024 * 1024,
        unresponsive=unresponsive,
        restarted=False,
    )


def make_rule(
    metric: str = "cpu_percent",
    operator: str = ">",
    warning: float = 80,
    critical: float = 95,
    target: str | None = None,
    sustained: int = 3,
) -> Rule:
    return Rule(
        name="Test rule",
        metric=metric,
        operator=Comparator(operator),
        warning=warning,
        critical=critical,
        target=target,
        sustained=sustained,
        recovery_samples=3,
    )


def test_comparators():
    assert Comparator.GT.matches(11, 10)
    assert not Comparator.GT.matches(10, 10)
    assert Comparator.GE.matches(10, 10)
    assert Comparator.LT.matches(9, 10)
    assert Comparator.LE.matches(10, 10)
    assert Comparator.EQ.matches(10, 10)
    assert Comparator.NE.matches(11, 10)
    assert not Comparator.NE.matches(10, 10)


def test_evaluate_simple_metrics():
    snapshot = make_snapshot(cpu=42.5, memory=60.0, swap=5.0)
    assert evaluate_rule(make_rule("cpu_percent"), snapshot, {}) == 42.5
    assert evaluate_rule(make_rule("load_avg_1"), snapshot, {}) == 1.0
    assert evaluate_rule(make_rule("load_avg_5"), snapshot, {}) == 2.0
    assert evaluate_rule(make_rule("load_avg_15"), snapshot, {}) == 3.0
    assert evaluate_rule(make_rule("memory_percent"), snapshot, {}) == 60.0
    assert evaluate_rule(make_rule("swap_percent"), snapshot, {}) == 5.0


def test_evaluate_disk_metrics_require_target():
    snapshot = make_snapshot(disk=77.0)
    assert evaluate_rule(make_rule("disk_percent", target="/"), snapshot, {}) == 77.0
    assert evaluate_rule(make_rule("disk_percent"), snapshot, {}) is None
    assert evaluate_rule(make_rule("disk_percent", target="/other"), snapshot, {}) is None
    assert evaluate_rule(make_rule("disk_read_mbps", target="/"), snapshot, {}) == 1.0
    assert evaluate_rule(make_rule("disk_write_mbps", target="/"), snapshot, {}) == 2.0


def test_evaluate_network_metrics():
    snapshot = make_snapshot()
    assert evaluate_rule(make_rule("network_up_mbps"), snapshot, {}) == 1.0
    assert evaluate_rule(make_rule("network_down_mbps"), snapshot, {}) == 2.0
    assert evaluate_rule(make_rule("network_up_mbps"), make_snapshot(network=None), {}) is None


def test_evaluate_process_metrics():
    process = make_process(cpu_percent=99.0, memory_percent=12.0)
    snapshot = make_snapshot(processes=(process,))
    targets = {"name:demo-worker": target()}
    assert (
        evaluate_rule(
            make_rule(
                "process_running", target="name:demo-worker", operator="==", warning=0, critical=0
            ),
            snapshot,
            targets,
        )
        == 1.0
    )
    assert (
        evaluate_rule(
            make_rule("process_cpu_percent", target="name:demo-worker"), snapshot, targets
        )
        == 99.0
    )
    assert (
        evaluate_rule(
            make_rule("process_memory_percent", target="name:demo-worker"), snapshot, targets
        )
        == 12.0
    )
    assert (
        evaluate_rule(
            make_rule(
                "process_unresponsive",
                target="name:demo-worker",
                operator=">",
                warning=0,
                critical=1,
            ),
            snapshot,
            targets,
        )
        == 0.0
    )

    missing = make_snapshot(processes=())
    missing_targets = {
        "name:demo-worker": target(found=False, cpu_percent=None, memory_percent=None)
    }
    assert (
        evaluate_rule(
            make_rule(
                "process_running", target="name:demo-worker", operator="==", warning=0, critical=0
            ),
            missing,
            missing_targets,
        )
        == 0.0
    )
    assert (
        evaluate_rule(
            make_rule("process_cpu_percent", target="name:demo-worker"), missing, missing_targets
        )
        is None
    )


def test_process_metrics_are_unknown_when_collector_fails():
    process = make_process()
    snapshot = make_snapshot(processes=(process,), errors={"processes": "AccessDenied"})
    targets = {"name:demo-worker": target()}
    assert (
        evaluate_rule(
            make_rule(
                "process_running", target="name:demo-worker", operator="==", warning=0, critical=0
            ),
            snapshot,
            targets,
        )
        is None
    )


def test_missing_snapshots_yield_none():
    assert evaluate_rule(make_rule(), make_snapshot(cpu=None), {}) is None
    assert evaluate_rule(make_rule("memory_percent"), make_snapshot(memory=None), {}) is None
    assert evaluate_rule(make_rule("swap_percent"), make_snapshot(swap=None), {}) is None


def test_phase_for_requires_sustained_window():
    rule = make_rule(sustained=3)
    assert phase_for([], rule) is None
    assert phase_for([90, 90], rule) is None
    assert phase_for([90, 90, None], rule) is None
    assert phase_for([90, 90, 90], rule) is Phase.WARNING
    assert phase_for([96, 96, 96], rule) is Phase.CRITICAL
    assert phase_for([10, 10, 10], rule) is Phase.NORMAL


def test_phase_for_uses_operator_direction():
    low_rule = make_rule(operator="<", warning=90, critical=80, sustained=2)
    assert phase_for([10, 10], low_rule) is Phase.CRITICAL
    assert phase_for([85, 85], low_rule) is Phase.WARNING
    assert phase_for([95, 95], low_rule) is Phase.NORMAL
