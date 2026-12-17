# ARGUS

Lightweight, read-only system monitoring and automated incident reporting for Linux and macOS.

ARGUS collects CPU, memory, swap, disk, network, uptime, process, and sensor data on a configurable interval. It evaluates declarative TOML rules with warning/critical thresholds, sustained samples, recovery samples, deduplication, and notification cooldowns. When a rule breaches, ARGUS records an incident, gathers diagnostics, and renders a report that separates observed facts from hypotheses. It never claims a root cause unless the evidence supports one.

The project is a CLI and library, not a web dashboard or GUI. Monitoring is read-only by default: ARGUS does not kill processes, change system settings, or execute commands from configuration.

**Status:** 0.1.0. Verified on macOS arm64 and Ubuntu 26.10 aarch64 (Lima/qemu) with 154 passing tests and 95%+ coverage. See [Verification](#verification-and-performance) for the actual commands and numbers.

## What ARGUS is and is not

**Is:**

- A local monitoring agent with a persistent SQLite history.
- A configurable rule engine for resource and process conditions.
- A diagnostic reporter that distinguishes facts, hypotheses, and recommended actions.
- A small, dependency-light Python package (`psutil` is the main third-party dependency).

**Is not:**

- A metrics backend, graphing service, or alerting webhook server.
- A replacement for Prometheus, node_exporter, or a full SIEM.
- A root-required tool or an automatic remediation system.
- A claim of root-cause analysis. Incidents say what was observed and what to check next.

## Features

| Area | What ARGUS provides |
| --- | --- |
| System metrics | CPU percent and load averages, physical memory, swap, disk usage and read/write rates, network counters/rates, uptime, sensors where supported |
| Process monitoring | Named, PID, or command-line targets; CPU/memory; missing-process detection; restart/PID changes; unresponsive detection based on no CPU-time progress |
| Incident rules | Warning and critical thresholds, operators, sustained samples, recovery samples, cooldowns, one active incident per rule, deduplication across restarts |
| Diagnostics | Observations, hypotheses, recommended actions, top processes, recent history, collector errors, synthetic-data notices, explicit "not determined" root cause |
| Persistence | SQLite WAL database, parameterized queries, retention pruning, dry-run maintenance, incident lifecycle events |
| Output | Terminal tables/text, Markdown, JSON, JSONL for monitoring cycles/incidents, `--output` files, `--json` machine-readable modes |
| Safety | Read-only by default, no root requirement, no external telemetry, no shell/eval/exec, no automatic process termination, no credentials collected |

## Architecture

```mermaid
flowchart LR
    CLI["argus CLI"] --> CFG["config.py<br/>TOML validation"]
    CFG --> COLL["SystemCollector<br/>collectors/*"]
    COLL --> SNAP["MetricSnapshot"]
    SNAP --> ENG["MonitoringEngine<br/>state, history, recovery"]
    RULES["rules.py<br/>threshold evaluation"] --> ENG
    ENG --> DIAG["incidents/diagnostics.py<br/>facts and hypotheses"]
    ENG --> MGR["IncidentManager<br/>events, cooldowns"]
    MGR --> REPO["storage/repository.py<br/>SQLite"]
    DB["storage/database.py<br/>schema, WAL, transactions"] --> REPO
    DIAG --> REPORT["reporting/*<br/>terminal, Markdown, JSON"]
    REPO --> REPORT
    SIM["simulate.py<br/>labelled synthetic scenarios"] --> SNAP
```

### Module map

| Path | Responsibility |
| --- | --- |
| `src/argus/cli.py` | Command parsing, exit codes, output formatting, doctor/maintenance orchestration |
| `src/argus/config.py` | TOML loading, schema validation, defaults, path resolution, process specs |
| `src/argus/models.py` | Frozen dataclasses for metrics, rules, incidents, events, targets |
| `src/argus/collectors/` | Isolated collectors for CPU, memory, disk, network, sensors, processes, and system aggregation |
| `src/argus/monitoring/engine.py` | Per-rule history, sustained/recovery logic, incident state transitions, restarts |
| `src/argus/rules.py` | Pure threshold evaluation and comparator matching |
| `src/argus/incidents/diagnostics.py` | Fact/hypothesis/action construction without root-cause claims |
| `src/argus/incidents/manager.py` | Persist cycles/incidents/events, apply notification cooldowns and reminders |
| `src/argus/storage/database.py` | SQLite schema, WAL, foreign keys, busy timeout, transactions, integrity check |
| `src/argus/storage/repository.py` | Metric/incident/event queries, JSON decoding, retention pruning |
| `src/argus/reporting/` | Terminal, Markdown, and JSON renderers |
| `src/argus/simulate.py` | Labelled synthetic CPU/disk/process/mixed scenarios |
| `src/argus/service.py` | Collection loop, graceful stop/duration handling, periodic pruning |

### Request flow

1. `argus monitor` loads and validates TOML, opens the SQLite database, and starts a loop.
2. `SystemCollector` runs isolated collectors. A collector failure is recorded in the snapshot's `errors` map; the cycle still completes.
3. Collectors produce a `MetricSnapshot`. Synthetic mode replaces real measurements with clearly labelled synthetic data.
4. `MonitoringEngine` evaluates each rule against its history. It detects warning/critical phases, sustained violations, escalations, downgrades, deduplication, recovery, and process restarts.
5. `IncidentManager` persists new/changed incidents and lifecycle events, logs notifications, and respects cooldowns/reminders.
6. The CLI renders the latest cycle, incident list, or a full report. JSON output is suitable for scripts.

## Installation

Requirements: Python 3.11 or newer, pip, and a working C toolchain only if psutil needs to build (prebuilt wheels are normally available). No root access is required.

```bash
cd argus
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/argus --version
```

For a normal user install without the development extras:

```bash
.venv/bin/pip install .
```

The distribution name is `argus-monitor`; the command is `argus`.

## Quick start

Validate an example configuration:

```bash
argus config validate --config examples/argus.toml
```

Show a live snapshot:

```bash
argus status --config examples/argus.toml
```

Run a labelled synthetic disk demo for a few seconds. Synthetic data is never read from or written to the real host:

```bash
argus monitor --config examples/argus.toml --simulate disk --duration 4 --interval 1 --json
```

Inspect what was recorded (use the incident ID from the JSONL or list output):

```bash
argus incidents list --config examples/argus.toml --json
argus incidents show <incident-id> --config examples/argus.toml
argus report <incident-id> --config examples/argus.toml --format markdown
```

Check the environment and collectors:

```bash
argus doctor --config examples/argus.toml
```

For a real monitoring run, use a real process or a controlled, bounded workload, then stop it cleanly. `argus monitor` runs until Ctrl-C or `--duration`; it stores every cycle and opens incidents when thresholds are sustained.

Example real run with a disk rule (thresholds are illustrative):

```bash
argus monitor --config ./argus.toml --interval 5
```

## Command reference

Global options: `--config PATH`, `--log-level`, `--json` (where supported). Exit codes: `0` success/pass, `1` runtime or report error, `2` configuration/usage error, `3` storage error.

| Command | Purpose | Useful options / examples |
| --- | --- | --- |
| `argus status` | Live snapshot | `--json`, `--simulate {cpu,disk,process,mixed}` |
| `argus monitor` | Collect and detect incidents | `--interval SECONDS`, `--once`, `--duration SECONDS`, `--simulate ...`, `--prune-every N`, `--json` |
| `argus processes` | Show top/monitored processes | `--name PROCESS`, `--top N`, `--json`, `--simulate ...` |
| `argus metrics` | Show stored samples | `--limit N` (default 20), `--json` |
| `argus incidents list` | List incidents | `--state active\|recovered`, `--limit N`, `--json` |
| `argus incidents show ID` | Show one incident | `--format terminal\|json\|markdown`, `--output FILE`, `--json` |
| `argus incidents export ID` | Export one incident | Same format/output options as `show` |
| `argus report [ID]` | Latest or specific incident report | `--format`, `--output FILE`, `--json`; omit ID for the latest |
| `argus config validate` | Validate TOML | `--json` |
| `argus doctor` | Environment/collection checks | `--json` |
| `argus maintenance` | Prune expired metrics and recovered incidents | `--dry-run`, `--json` |

Examples:

```bash
argus processes --top 10
argus metrics --limit 50 --json
argus incidents list --state active --json
argus incidents show <id> --format markdown --output report.md
argus report <id> --format json --output report.json
argus maintenance --dry-run --json
```

`argus monitor` writes cycle and incident JSONL lines to stdout when `--json` is used. Human output is the default. `--simulate` output is explicitly labelled synthetic and is intended for demos and tests; it does not measure the host.

## Configuration

ARGUS uses TOML. A minimal real-world shape:

```toml
[general]
database_path = "argus.db"
log_level = "INFO"
retention_days = 7
incident_retention_days = 30

[monitoring]
interval_seconds = 5
enabled_collectors = ["cpu", "memory", "disk", "network", "sensors", "processes"]
top_process_count = 5
unresponsive_after_seconds = 10

[collectors.processes]
include_command_line = false

[[monitored_processes]]
name = "demo-worker"

[[rules]]
name = "Root filesystem"
metric = "disk_percent"
operator = ">"
warning = 85
critical = 95
target = "/"
sustained = 3
recovery_samples = 3
cooldown_seconds = 300
```

Key points:

- Relative paths in the config resolve against the configuration file's directory.
- `enabled_collectors` is an allowlist; unknown collectors and duplicates are validation errors. At least one collector is required.
- A rule needs one of `name`, `pid`, or `cmdline_contains` for process targets; process specs must not duplicate.
- `sustained` is the number of consecutive samples above the threshold before a phase is considered established. `recovery_samples` is the number of consecutive normal samples required to recover.
- One active incident per rule is reused while the condition persists; restart/re-attach does not create a duplicate. Recovery closes it, and a new breach can open a new incident.
- Cooldowns apply to notifications/reminders. Notifications are local log messages by default; there is no external webhook in 0.1.0.
- Retention prunes old metrics and old recovered incidents. Active incidents are retained even when old.

See [docs/configuration.md](docs/configuration.md) for the full reference, validation rules, and examples.

## Example incident report

This is a real report from the Linux verification run using `--simulate disk`. It is synthetic demo data, not a measurement of the verification host. The report shows the corrected lifecycle behavior: the trigger retains the critical phase, while recovery is recorded separately.

```markdown
# Incident c94fafaa605b466aad282a58f7a7e280

**Rule:** Disk (`Disk`)
**Severity:** CRITICAL
**State:** recovered
**Started:** 2026-12-17T16:54:19.593605+00:00
**Detected:** 2026-12-17T16:54:19.593605+00:00
**Updated:** 2026-12-17T16:54:24.765149+00:00
**Duration:** 5.2s

_disk_percent on / stayed > 90 for 2 consecutive samples_

## Trigger

- `metric` = `disk_percent`
- `value` = `97`
- `operator` = `>`
- `warning` = `50`
- `critical` = `90`
- `target` = `/`
- `sustained_samples` = `2`
- `phase` = `critical`
- `recovered_phase` = `normal`
- `recovered_after_samples` = `2`

## Observed facts

- This incident is based on synthetic demo data, not measurements from this host.
- / utilization is 97.0% against a warning threshold of 50.0% and a critical threshold of 90.0%.
- Disk: 485.0 GB used of 500.0 GB (15.0 GB free).
- I/O rate: 1.5 Mbps read, 4.0 Mbps write.

## Hypotheses (unconfirmed)

- A writer or growth process may be filling the filesystem or sustaining I/O; the source is not identified.
- The measurement may reflect a legitimate backup, indexer, or log rotation window.

## Recommended actions

- Identify large files or active writers on / and check log growth, backups, and indexers.
- Free space or throttle a writer only after confirming the safe source.

Root cause: not determined (confidence: unconfirmed).

## Top processes

| PID | Name | CPU % | Memory % | Status |
| --- | --- | --- | --- | --- |
| 4242 | demo-worker | 5.0 | 8.0 | running |

## Lifecycle

| Time | From | To | Severity | Reason |
| --- | --- | --- | --- | --- |
| 2026-12-17T16:54:19.593605+00:00 | normal | critical | critical | Disk breached its critical threshold |
| 2026-12-17T16:54:24.765149+00:00 | critical | recovered | critical | Disk recovered |

Recovered at 2026-12-17T16:54:24.765149+00:00 after 5.2s.
```

## Verification and performance

Actual verification runs on this workspace:

| Check | macOS arm64 | Ubuntu 26.10 aarch64 (Lima/qemu) |
| --- | --- | --- |
| pytest | 154 passed | 154 passed |
| Coverage (`--cov=argus`) | 95.96% | 95.56% |
| `ruff check src tests` | clean | clean |
| `ruff format --check src tests` | clean | clean |
| `mypy src` | clean | clean |
| Clean non-editable install | not required | verified (`argus 0.1.0`) |
| Synthetic disk open/recover | verified | verified (1 open event, 1 recovery event, final state `recovered`) |
| Doctor | no critical failures | 10 checks, no failures |

Performance on the Linux verification VM (2 vCPU, 2 GiB RAM, Ubuntu 26.10 aarch64), synthetic disk scenario, 5 cycles at a 1-second interval:

- Monitor wall time: **5.19 s** including startup and interval sleeps.
- Peak child RSS: **21,764 KiB** (about 21 MiB).
- `argus status` cold start: **0.20 s**.

These are measurements from one VM, not benchmarks or guarantees. The monitor wall time is dominated by the configured interval and process startup; steady-state cost is one collection cycle per interval plus SQLite writes.

Testing:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest tests -q --cov=argus --cov-report=term-missing
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy src
```

The test suite uses mocked collectors, simulated clocks, and temporary SQLite databases. It does not rely on the development machine's real resources. `argus monitor --simulate` is labelled synthetic and never reads or writes real host metrics.

## Security and privacy

- ARGUS is read-only by default. It does not kill, signal, or modify processes.
- It does not require root. Some collectors (sensors, some process details) may be unavailable or limited without privileges; failures are recorded, not fatal.
- It does not execute shell commands, evaluate configuration expressions, or load plugins. There is no `shell=True`, `eval`, or `exec` path in the source.
- It does not transmit data externally by default. No telemetry, webhooks, or cloud endpoints are configured in 0.1.0.
- It does not collect passwords, tokens, or environment secrets. Process command lines are not included by default (`include_command_line = false`).
- SQLite uses parameterized queries, WAL, foreign keys, and a busy timeout. Retention pruning bounds storage growth.
- The database is a local file; protect it according to your host's permissions. ARGUS has no authentication or remote access in 0.1.0.
- Diagnostics explicitly separate observed facts from hypotheses and report `root_cause: "not determined"` with `confidence: "unconfirmed"` unless future evidence supports a stronger claim.

## Known limitations

- Sensors are best-effort. Availability differs by OS and permissions; unsupported sensor APIs produce an unavailable notice rather than a crash.
- CPU collection uses a short sampling window for the first sample; process CPU is derived from CPU-time deltas between cycles.
- Unresponsive detection is a heuristic (no CPU-time progress for a configured period), not a generic hang diagnosis.
- There are no built-in alert channels, webhooks, email, or a web UI. Notifications are local log entries.
- There is no OS service installer, scheduler integration, or remote agent management in 0.1.0.
- Single-host, single-process monitoring; SQLite is a single-writer store. There is no multi-tenant or clustered mode.
- No historical graphing/UI; use `metrics --json` or your own query tool against the SQLite schema.
- macOS process visibility/permissions and sensor availability vary. Linux platforms may expose more.
- Synthetic scenarios are demonstrations/tests, not host measurements.
- No automatic remediation is provided. Any future remediation must be explicitly enabled and separately reviewed.

## Repository structure

```text
argus/
├── .github/workflows/ci.yml
├── docs/
│   ├── architecture.md
│   ├── configuration.md
│   ├── development.md
│   └── troubleshooting.md
├── examples/
│   ├── argus-processes.toml
│   ├── argus.toml
│   └── bad-config.toml
├── src/argus/
│   ├── collectors/
│   ├── incidents/
│   ├── monitoring/
│   ├── reporting/
│   ├── storage/
│   ├── cli.py
│   ├── config.py
│   ├── models.py
│   ├── rules.py
│   ├── service.py
│   ├── simulate.py
│   └── __init__.py
├── tests/
│   ├── integration/
│   └── unit/
├── pyproject.toml
├── README.md
├── LICENSE
├── CHANGELOG.md
├── CONTRIBUTING.md
└── SECURITY.md
```

## Documentation

- [Architecture and design decisions](docs/architecture.md)
- [Configuration reference](docs/configuration.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Development and release](docs/development.md)
- [Security policy](SECURITY.md)
- [Contributing](CONTRIBUTING.md)

## License

MIT. See [LICENSE](LICENSE).