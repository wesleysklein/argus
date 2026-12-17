"""End-to-end CLI behavior tests."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from helpers import make_snapshot, write_config

from argus.cli import main
from argus.models import SensorsSample
from argus.storage.repository import Repository


def make_config(
    tmp_path: Path,
    rules: str = "",
    *,
    collectors: str = '["cpu", "memory", "disk", "network", "sensors", "processes"]',
    name: str = "argus.toml",
    db_name: str = "argus.db",
    specs: str = "",
) -> Path:
    db = tmp_path / db_name
    body = f"""
[general]
database_path = "{db}"
log_level = "WARNING"
retention_days = 7
incident_retention_days = 30

[monitoring]
interval_seconds = 1
enabled_collectors = {collectors}
top_process_count = 5
unresponsive_after_seconds = 10

[collectors.processes]
include_command_line = false

{specs}{rules}"""
    return write_config(tmp_path, body, name)


def disk_rules() -> str:
    return """
[[rules]]
name = "Disk"
metric = "disk_percent"
operator = ">"
warning = 50
critical = 90
target = "/"
sustained = 2
recovery_samples = 2
"""


def cpu_rules(warning: float = 80, critical: float = 95) -> str:
    return f"""
[[rules]]
name = "CPU"
metric = "cpu_percent"
operator = ">"
warning = {warning}
critical = {critical}
sustained = 2
recovery_samples = 2
"""


def run_cli(capsys, *args: str) -> tuple[int, str, str]:
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def json_lines(stdout: str) -> list[dict]:
    return [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]


def test_version_and_help(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "argus 0.1.0" in capsys.readouterr().out


def test_config_validate_valid_and_invalid(capsys, tmp_path):
    config = make_config(tmp_path, disk_rules())
    code, out, _ = run_cli(capsys, "config", "validate", "--config", str(config))
    assert code == 0
    assert "Valid" in out or "valid" in out.lower()

    bad = tmp_path / "bad.toml"
    bad.write_text("[general]\nretention_days = 0\n", encoding="utf-8")
    code, out, err = run_cli(capsys, "config", "validate", "--config", str(bad))
    assert code == 2
    assert "retention_days" in (out + err)


def test_status_json_real_and_synthetic(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "status", "--config", str(config), "--json")
    assert code == 0
    payload = json.loads(out)
    assert payload["hostname"]
    assert payload["cpu"] is not None
    assert payload["synthetic"] is False

    code, out, _ = run_cli(capsys, "status", "--config", str(config), "--simulate", "cpu", "--json")
    assert code == 0
    synthetic = json.loads(out)
    assert synthetic["synthetic"] is True
    assert synthetic["cpu"]["percent"] == 93.0


def test_monitor_once_writes_metric(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--once",
        "--json",
    )
    assert code == 0
    assert json_lines(out)

    code, out, _ = run_cli(capsys, "metrics", "--config", str(config), "--json")
    assert code == 0
    metrics = json.loads(out)
    assert isinstance(metrics, list)
    assert any(row["synthetic"] and row["disks"][0]["percent"] == 97.0 for row in metrics)


def test_monitor_creates_incident_and_reports(capsys, tmp_path):
    config = make_config(tmp_path, disk_rules())
    code, out, err = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--duration",
        "2",
        "--interval",
        "1",
        "--json",
    )
    assert code == 0
    events = json_lines(out)
    incident_events = [line for line in events if line.get("type") == "incident"]
    assert incident_events, err
    incident = incident_events[0]["incident"]
    assert incident["severity"] == "critical"
    assert incident["state"] == "active"
    assert incident["diagnostics"]["root_cause"] == "not determined"

    code, out, _ = run_cli(capsys, "incidents", "list", "--config", str(config), "--json")
    assert code == 0
    incidents = json.loads(out)
    assert len(incidents) == 1
    assert incidents[0]["id"] == incident["id"]

    incident_id = incidents[0]["id"]
    code, out, _ = run_cli(
        capsys, "incidents", "show", incident_id, "--config", str(config), "--json"
    )
    assert code == 0
    show = json.loads(out)
    assert show["incident"]["id"] == incident_id
    assert show["events"]

    code, out, _ = run_cli(
        capsys, "report", incident_id, "--config", str(config), "--format", "markdown"
    )
    assert code == 0
    assert "Observed facts" in out
    assert "Root cause" in out
    assert "not determined" in out

    export_path = tmp_path / "export.json"
    code, out, _ = run_cli(
        capsys,
        "incidents",
        "export",
        incident_id,
        "--config",
        str(config),
        "--format",
        "json",
        "--output",
        str(export_path),
    )
    assert code == 0
    exported = json.loads(export_path.read_text(encoding="utf-8"))
    assert exported["incident"]["id"] == incident_id


def test_incident_show_text_does_not_crash(capsys, tmp_path):
    config = make_config(tmp_path, disk_rules())
    run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--duration",
        "2",
        "--interval",
        "1",
    )
    code, out, _err = run_cli(capsys, "incidents", "list", "--config", str(config), "--json")
    incident_id = json.loads(out)[0]["id"]
    code, out, _ = run_cli(capsys, "incidents", "show", incident_id, "--config", str(config))
    assert code == 0
    assert "Observed facts:" in out
    assert "Root cause:" in out


def test_warning_severity_and_dedup_across_restart(capsys, tmp_path):
    config = make_config(tmp_path, cpu_rules(80, 95))
    run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "cpu",
        "--duration",
        "2",
        "--interval",
        "1",
    )
    _code, out, _ = run_cli(capsys, "incidents", "list", "--config", str(config), "--json")
    incidents = json.loads(out)
    assert len(incidents) == 1
    assert incidents[0]["severity"] == "warning"

    # Restart while the synthetic condition persists: no duplicate incident.
    run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "cpu",
        "--duration",
        "1",
        "--interval",
        "1",
    )
    _code, out, _ = run_cli(capsys, "incidents", "list", "--config", str(config), "--json")
    assert len(json.loads(out)) == 1


def test_missing_incident_and_empty_report(capsys, tmp_path):
    config = make_config(tmp_path)
    code, _, err = run_cli(capsys, "incidents", "show", "does-not-exist", "--config", str(config))
    assert code == 1
    assert "not found" in err

    code, out, _ = run_cli(capsys, "report", "--config", str(config))
    assert code == 0
    assert "No incidents recorded." in out


def test_doctor_json_and_corrupt_database(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config), "--json")
    assert code == 0
    data = json.loads(out)
    checks = data["checks"]
    assert all(check["ok"] for check in checks if check.get("critical"))
    assert any(check["name"] == "python" for check in checks)

    bad = tmp_path / "bad.db"
    bad.write_text("not a database", encoding="utf-8")
    bad_config = make_config(tmp_path, name="bad.toml", db_name="bad.db")
    code, _, err = run_cli(capsys, "metrics", "--config", str(bad_config))
    assert code == 3
    assert "storage error" in err.lower()


def test_maintenance_dry_run_and_prune(capsys, tmp_path):
    config = make_config(tmp_path, disk_rules())
    repo = Repository(tmp_path / "argus.db")
    repo.initialize()

    from helpers import make_snapshot

    repo.record_metric_only(make_snapshot(timestamp=datetime(2020, 1, 1, tzinfo=UTC)))
    code, out, _ = run_cli(capsys, "maintenance", "--config", str(config), "--dry-run", "--json")
    assert code == 0
    dry = json.loads(out)
    assert dry["metrics"] >= 1

    code, out, _ = run_cli(capsys, "maintenance", "--config", str(config), "--json")
    assert code == 0
    assert json.loads(out)["metrics"] >= 1
    assert repo.recent_metrics(100) == []


def test_processes_json_and_monitor_json_no_rules(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "processes", "--config", str(config), "--json")
    assert code == 0
    payload = json.loads(out)
    assert payload

    code, out, _ = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "mixed",
        "--duration",
        "1",
        "--interval",
        "1",
        "--json",
    )
    assert code == 0
    cycles = [line for line in json_lines(out) if line.get("type") == "cycle"]
    assert cycles
    assert all(line["synthetic"] is True for line in cycles)


def test_invalid_interval_and_missing_config_exit(capsys, tmp_path):
    config = make_config(tmp_path)
    code, _, err = run_cli(capsys, "monitor", "--config", str(config), "--interval", "0", "--once")
    assert code == 2
    assert "interval_seconds" in err.lower() or "interval" in err.lower()

    code, _, err = run_cli(capsys, "status", "--config", str(tmp_path / "missing.toml"))
    assert code == 2
    assert "not found" in err.lower() or "error" in err.lower()


def test_human_bytes_units(capsys, tmp_path):
    from argus.cli import _human_bytes

    assert _human_bytes(None) == "unknown"
    assert _human_bytes(0) == "0 B"
    assert _human_bytes(1023) == "1023 B"
    assert _human_bytes(1024) == "1.0 KB"
    assert _human_bytes(1024**2) == "1.0 MB"
    assert _human_bytes(1024**4) == "1.0 TB"


def test_status_with_no_cpu_or_memory_returns_error(capsys, tmp_path, monkeypatch):
    config = make_config(tmp_path)
    monkeypatch.setattr(
        "argus.cli._collect",
        lambda *args, **kwargs: replace(
            make_snapshot(cpu=None, memory=None, swap=None, disks=()),
            uptime_seconds=None,
        ),
    )
    code, out, _ = run_cli(capsys, "status", "--config", str(config))
    assert code == 1
    assert "CPU" in out and "Memory" in out and "unavailable" in out


def test_monitor_validation_bounds(capsys, tmp_path):
    config = make_config(tmp_path)
    code, _, err = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--once",
        "--duration",
        "-1",
    )
    assert code == 2
    assert "duration" in err.lower()

    code, _, err = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--once",
        "--prune-every",
        "0",
    )
    assert code == 2
    assert "prune-every" in err.lower()


def test_processes_terminal_empty_and_top_bound(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "processes", "--config", str(config))
    assert code == 0
    assert "Processes (" in out

    code, out, _ = run_cli(
        capsys, "processes", "--config", str(config), "--name", "no-such-process"
    )
    assert code == 0
    assert "No processes" in out

    code, _, err = run_cli(capsys, "processes", "--config", str(config), "--top", "0")
    assert code == 2
    assert "top" in err.lower()


def test_metrics_empty_terminal_nulls_and_limit_bound(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "metrics", "--config", str(config))
    assert code == 0
    assert "No metrics recorded yet" in out

    repo = Repository(tmp_path / "argus.db")
    repo.initialize()
    repo.record_metric_only(
        replace(
            make_snapshot(cpu=None, memory=None, swap=None, disks=()),
            uptime_seconds=None,
        )
    )
    code, out, _ = run_cli(capsys, "metrics", "--config", str(config))
    assert code == 0
    assert "Latest 1" in out
    assert "?" in out

    code, _, err = run_cli(capsys, "metrics", "--config", str(config), "--limit", "0")
    assert code == 2
    assert "limit" in err.lower()


def test_incidents_list_empty_and_limit_bound(capsys, tmp_path):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "incidents", "list", "--config", str(config))
    assert code == 0
    assert "No incidents recorded." in out

    code, _, err = run_cli(capsys, "incidents", "list", "--config", str(config), "--limit", "0")
    assert code == 2
    assert "limit" in err.lower()


def test_missing_export_and_report_exit_one(capsys, tmp_path):
    config = make_config(tmp_path)
    code, _, err = run_cli(capsys, "incidents", "export", "missing", "--config", str(config))
    assert code == 1
    assert "not found" in err

    code, _, err = run_cli(capsys, "report", "missing", "--config", str(config))
    assert code == 1
    assert "not found" in err


def test_config_validate_json_with_processes_and_no_rules(capsys, tmp_path):
    config = make_config(
        tmp_path,
        "",
        specs='[[monitored_processes]]\nname = "worker"\n',
    )
    code, out, _ = run_cli(capsys, "config", "validate", "--config", str(config), "--json")
    assert code == 0
    data = json.loads(out)
    assert data["rules"] == []
    assert data["monitored_processes"][0]["target"] == "name:worker"

    code, out, _ = run_cli(capsys, "config", "validate", "--config", str(config))
    assert code == 0
    assert "Monitored processes: name:worker" in out
    assert "Rules: none" in out


def test_doctor_terminal_and_fake_sensors_with_collector_error(capsys, tmp_path, monkeypatch):
    config = make_config(tmp_path)
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config))
    assert code == 0
    assert "Result: PASS" in out
    assert "sensors" in out

    class FakeCollector:
        def collect(self, *args, **kwargs):
            return replace(
                make_snapshot(),
                sensors=SensorsSample({"cpu/temp": 45.0}, True, None),
                errors={"disk": "permission denied"},
            )

    monkeypatch.setattr("argus.cli.SystemCollector", lambda: FakeCollector())
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config), "--json")
    assert code == 0
    checks = json.loads(out)["checks"]
    assert any(check["name"] == "sensors" and check["ok"] for check in checks)
    assert any(
        check["name"] == "collector:disk" and not check["ok"] and not check["critical"]
        for check in checks
    )
    assert all(check["ok"] for check in checks if check["critical"])

    code, out, _ = run_cli(capsys, "doctor", "--config", str(config))
    assert code == 0
    assert "Result: PASS" in out
    assert "collector:disk" in out


def test_doctor_with_corrupt_database_fails(capsys, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("not a database", encoding="utf-8")
    config = make_config(tmp_path, name="bad.toml", db_name="bad.db")
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config))
    assert code == 1
    assert "FAIL" in out


def test_monitor_storage_error_exit_three(capsys, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("not a database", encoding="utf-8")
    config = make_config(tmp_path, name="bad.toml", db_name="bad.db")
    code, _, err = run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--once",
    )
    assert code == 3
    assert "storage error" in err.lower()


def test_python_dash_m_argus_version(capsys):
    result = subprocess.run(
        [sys.executable, "-m", "argus", "--version"],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "argus 0.1.0" in result.stdout


def test_incidents_list_terminal_rows_and_empty_report(capsys, tmp_path):
    config = make_config(tmp_path, disk_rules())
    run_cli(
        capsys,
        "monitor",
        "--config",
        str(config),
        "--simulate",
        "disk",
        "--duration",
        "2",
        "--interval",
        "1",
    )
    code, out, _ = run_cli(capsys, "incidents", "list", "--config", str(config))
    assert code == 0
    assert "Disk" in out
    assert "critical" in out.lower()

    empty = make_config(tmp_path, name="empty.toml", db_name="empty.db")
    code, out, _ = run_cli(capsys, "report", "--config", str(empty))
    assert code == 0
    assert "No incidents recorded." in out


def test_doctor_database_integrity_failure(capsys, tmp_path, monkeypatch):
    config = make_config(tmp_path, name="fresh.toml", db_name="fresh.db")
    Repository(tmp_path / "fresh.db").initialize()
    monkeypatch.setattr(
        "argus.cli.Repository.integrity_check",
        lambda self: "database disk image is malformed",
    )
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config), "--json")
    assert code == 1
    checks = json.loads(out)["checks"]
    database = next(check for check in checks if check["name"] == "database")
    assert database["ok"] is False


def test_doctor_collector_exception(capsys, tmp_path, monkeypatch):
    config = make_config(tmp_path, name="fresh.toml", db_name="fresh.db")
    Repository(tmp_path / "fresh.db").initialize()

    class BoomCollector:
        def collect(self, *args, **kwargs):
            raise RuntimeError("collector exploded")

    monkeypatch.setattr("argus.cli.SystemCollector", lambda: BoomCollector())
    code, out, _ = run_cli(capsys, "doctor", "--config", str(config), "--json")
    assert code == 1
    checks = json.loads(out)["checks"]
    collection = next(check for check in checks if check["name"] == "collection")
    assert collection["ok"] is False
