# ARGUS Architecture

This document explains how ARGUS is designed, why the boundaries are where they are, and what tradeoffs were accepted. It describes 0.1.0 as implemented and tested on macOS arm64 and Ubuntu 26.10 aarch64.

## Goals and non-goals

Goals:

- Observe a host read-only at a configurable interval.
- Detect configurable resource and process conditions with sustained/recovery semantics.
- Keep a queryable history and a clear incident lifecycle.
- Produce reports that separate observation from inference.
- Remain small, testable, and safe without root or external services.

Non-goals:

- A metrics backend, graphing UI, alerting webhook dispatcher, or distributed agent fleet.
- Automatic remediation, process termination, or configuration changes.
- Root-cause claims. Diagnostics may offer hypotheses and next checks, not certainty.
- Multi-tenancy, clustering, or remote authentication.

## Layered design

```text
CLI / service
  -> configuration validation
  -> collectors (isolated, best-effort)
  -> MetricSnapshot
  -> rule evaluation (pure)
  -> monitoring engine (stateful)
  -> incident manager (persistence + cooldowns)
  -> SQLite repository
  -> renderers (terminal / Markdown / JSON)
```

Dependencies point inward: collectors depend on models and the collect context; the engine depends on rules/models; persistence depends on models; reporting depends on models; the CLI depends on all layers but contains no collection logic. `argus.service` coordinates the loop and shutdown.

### Modules

| Module | Responsibility | Key constraint |
| --- | --- | --- |
| `cli.py` | Argument parsing, exit codes, output selection, doctor/maintenance | No collection logic; thin orchestration |
| `config.py` | TOML parse, schema validation, defaults, path resolution | Fail before monitoring; unknown keys rejected |
| `models.py` | Frozen metric/incident/event dataclasses | Timezone-aware timestamps; no I/O |
| `collectors/base.py` | `CollectContext`, previous snapshot, process specs, clock | Deterministic injection points |
| `collectors/cpu.py` | CPU percent/load, first-sample window | Isolated failure |
| `collectors/memory.py` | Memory/swap | Isolated failure |
| `collectors/disk.py` | Mount usage and I/O counters, device fallback | Isolated failure |
| `collectors/network.py` | Counters and derived rates | Isolated failure |
| `collectors/sensors.py` | Thermal/fan sensors when available | Explicit unsupported handling |
| `collectors/processes.py` | Top/selected processes, CPU deltas, targets, restart hints | Permissions/permissions errors isolated |
| `collectors/system.py` | Aggregates collectors, records errors, builds snapshot | One bad source never blocks the cycle |
| `monitoring/engine.py` | History, phases, sustained/recovery, state transitions, restarts | Bounded per-rule history |
| `rules.py` | Pure value lookup and phase classification | `None` means unknown, not healthy |
| `incidents/diagnostics.py` | Facts, hypotheses, actions, top processes | No root-cause claims |
| `incidents/manager.py` | Persist cycles/incidents/events, log notifications, reminders | Local-only notifications |
| `storage/database.py` | Schema, WAL, foreign keys, busy timeout, transactions, integrity | Connections closed per operation |
| `storage/repository.py` | Queries, JSON decoding, pruning | Parameterized SQL; malformed JSON falls back to defaults |
| `reporting/*` | Terminal/Markdown/JSON rendering | No side effects |
| `simulate.py` | Labelled synthetic scenarios | Never reads/writes host metrics |
| `service.py` | Loop, duration/stop, periodic prune, graceful shutdown | No busy-waiting |

## Data flow

1. **Load configuration.** `load_config` reads TOML, validates all keys/ranges/allowlists, resolves relative paths, and returns frozen config objects. Invalid input exits with code 2 before a database or collector runs.
2. **Collect.** `SystemCollector` constructs per-source collectors and calls each with a `CollectContext`. The context carries the previous snapshot (for CPU/network/process deltas), process specs, top count, command-line setting, and clock. Each collector returns `None` or raises; the aggregator records the error and continues.
3. **Snapshot.** A `MetricSnapshot` contains CPU, memory, swap, disks, network, sensors, process data, uptime, errors, hostname, timestamp, and a synthetic flag. It is a pure value object.
4. **Evaluate.** The engine keeps a bounded `deque` of values per rule (at least `sustained + recovery_samples + 50`). `evaluate_rule` returns the current value or `None` for missing data/unsupported targets. `phase_for` classifies only complete windows; `None` means "no evidence", never healthy.
5. **Transition.** Warning/critical phases update or create incidents. Severity changes are honored (warning→critical escalation, critical→warning downgrade). A normal phase increments a recovery counter; after `recovery_samples`, the incident becomes recovered with `recovered_at`. A new breach after recovery opens a new incident.
6. **Persist.** `IncidentManager.record_cycle` writes the metric, upserts incidents, inserts lifecycle events, logs notifications, and applies cooldowns/reminders. SQLite writes are transactional.
7. **Report.** `report`, `incidents show/export`, or `metrics` read from SQLite and render terminal/Markdown/JSON. `monitor --json` emits cycle/incident JSONL.

## Incident lifecycle

The normal lifecycle is:

```text
NORMAL --breach sustained--> WARNING --escalate--> CRITICAL --recover samples--> RECOVERED
```

Supported transitions:

- NORMAL → WARNING and NORMAL → CRITICAL on sustained breach.
- WARNING → CRITICAL on escalation.
- CRITICAL → WARNING on downgrade (severity changes are recorded; the incident stays open).
- Any open state → RECOVERED after consecutive normal samples.
- RECOVERED → new incident on a later breach (new ID, new lifecycle).

Rules:

- One active incident per rule; while active, subsequent cycles do not reopen it. Restarting the process attaches to the stored active incident and preserves its ID/start time when the condition persists.
- If a rule is absent from the restored engine state, the first violating cycle can open/reopen as appropriate; tests cover attach-after-restart.
- Recovery requires `recovery_samples` consecutive normal samples. An unavailable metric (`None`) breaks evidence and does not count as normal or recovery.
- Each state change emits an event with from/to state, severity, reason, measurements, and timestamp. Events are stored in `incident_events`.
- On recovery, trigger measurements keep the phase that caused the incident (`critical`/`warning`); `recovered_phase` records the normal phase and `recovered_after_samples` records the count. This avoids a report whose trigger says `normal` while severity is critical.

### Process incidents

Process rules use `ProcessTargetState` for a target. The engine tracks PIDs and CPU-time totals to detect restarts and missing processes. A collector failure for processes yields `None` (unknown), not "missing"; a target absent from a successful process collection yields `process_running = 0` and can open a missing-process incident. Unresponsive is based on no CPU-time progress for the configured period, not a generic hang diagnosis.

## Diagnostics

`build_diagnostic` receives the incident, rule, current snapshot, recent history, and target states. It builds:

- **Observed facts:** threshold/value, host utilization, disk usage/IO, network counters/rates, process state/PIDs/CPU/memory, top consumers, collector errors, and a synthetic-data notice when applicable.
- **Hypotheses:** plausible explanations explicitly marked unconfirmed, including benign explanations such as backups or log rotation.
- **Recommended actions:** concrete, safe next checks; no automatic remediation.
- **Root cause/confidence:** `not determined` / `unconfirmed` by default.
- **Top processes and affected rule metadata** for reports/JSON.

The diagnostics layer never writes state and never claims causation. Reporting preserves the distinction. Collector errors are visible rather than silently dropped.

## Persistence

SQLite schema (version 1):

- `metrics`: one row per collected cycle. Core scalars are columns; disks, network, sensors, and errors are JSON text for flexibility. `synthetic` distinguishes demo data.
- `incidents`: one row per incident, including rule ID/name, severity/state, start/detect/update/recovered timestamps, description, measurements JSON, diagnostics JSON, and `last_notified_at`.
- `incident_events`: lifecycle events with incident ID, timestamp, from/to state, severity, reason, and measurements JSON. Deleting a recovered incident cascades events via foreign keys.

Implementation properties:

- WAL journal, foreign keys on, busy timeout, and per-operation connections that are closed.
- Parameterized SQL; no string-built values.
- JSON columns are decoded with fallbacks (`[]` for disks, `None` for network, empty sensors/errors) so a malformed blob does not crash a read.
- Retention deletes metrics older than `retention_days` and recovered incidents older than `incident_retention_days`, cascading their events. Active incidents are retained. `maintenance --dry-run` reports counts without deleting.
- `integrity_check` surfaces corruption as a storage error (`doctor` exit 1; monitor exit 3). A corrupt database is not silently overwritten.
- There is no migration framework in 0.1.0: schema version is recorded, and `CREATE TABLE IF NOT EXISTS` handles a fresh or compatible database. Breaking schema changes require an explicit migration/reset plan in a future release.

## Configuration and validation

Configuration is TOML, parsed with `tomllib` (standard library on 3.11+). Validation is strict:

- Unknown top-level/table keys are errors.
- Numeric/boolean type checks reject booleans where numbers are expected (Python's `bool` is an `int` subclass).
- Ranges and allowlists are enforced (collectors, metrics, log levels, retention, interval, process counts, cooldown).
- Rule names and process targets must be unique; process specs require exactly one of `name`, `pid`, or `cmdline_contains`.
- Operator/threshold relationships are validated (ordering operators need distinct bounds; equality operators need equal bounds).
- Invalid configs exit 2 with actionable messages; defaults are applied only for valid missing optional values, not to hide errors.

Relative paths resolve against the config file's directory. Database paths may be absolute or relative.

## Reporting and output formats

- **Terminal:** human-readable status, cycle line, incident list, and incident report with facts/hypotheses/actions/lifecycle.
- **Markdown:** stable headings, tables for top processes/lifecycle, trigger measurements, root-cause line.
- **JSON:** structured snapshot/incident/event objects; `report --json` and `incidents export --json`.
- **JSONL:** `monitor --json` writes one JSON object per line; cycle lines and `{"type":"incident","incident":...}` events. This is suitable for piping into logs/collectors.
- `--output FILE` writes to a file; stdout remains the default. Parent directories are the caller's responsibility.

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Success / doctor pass |
| 1 | Runtime or report error (for example, missing incident, unavailable core status) |
| 2 | Configuration/usage/validation error |
| 3 | Storage error (cannot open/read/write database) |

## Synthetic data

`--simulate` selects labelled synthetic scenarios (`cpu`, `disk`, `process`, `mixed`). Synthetic snapshots carry `synthetic=True` and reports state that the data is not from the host. Synthetic mode is for demos, tests, and UI/report checks. It does not read real host metrics and should not be used to diagnose a production host.

## Performance and resource behavior

- One collection cycle per interval; the loop sleeps until the next boundary rather than busy-waiting.
- Per-rule history is a bounded deque; diagnostics use at most the last 20 values.
- SQLite writes are batched per cycle; retention bounds table growth. Maintenance can prune on a cycle interval (`--prune-every`).
- Process collection is bounded by the configured top count and selected specs; the OS still returns process tables to psutil.
- Measured on the Linux verification VM (2 vCPU/2 GiB), a 5-cycle synthetic disk run took 5.19 s wall (including 1 s interval sleeps and startup) with about 21 MiB peak child RSS; `argus status` cold start was about 0.20 s. These are environment-specific observations, not guarantees.

## Security and privacy design

- Read-only by default: no process signals, no file writes outside the configured database/output paths, no system changes.
- No root requirement; collectors degrade gracefully when permissions are insufficient.
- No shell/eval/exec/plugin loading; no arbitrary commands from TOML.
- No external network calls or telemetry in 0.1.0; notifications are local log records.
- Process command lines are opt-in (`include_command_line`) and off by default; passwords/tokens/environment secrets are not collected.
- SQLite uses parameterized queries, WAL, foreign keys, and busy timeouts; output files are written by the CLI to caller-specified paths.
- Diagnostics never assert root cause; sensitive data is limited to metric values, process names/PIDs (and opt-in cmdlines), and collector errors.

## Tradeoffs and known limitations

- SQLite is a deliberate choice for a single-host, local, zero-extra-service store. It is not a distributed time-series database.
- JSON blobs for disks/network/sensors/errors trade normalized columns for schema simplicity; they are decoded on read with defaults.
- Rules are threshold-based, not ML/statistical anomaly detection. Sustained/recovery windows reduce transient-spike noise.
- Process unresponsiveness is a CPU-progress heuristic, not a general hang detector.
- Sensors are best-effort and platform/permission dependent.
- Notifications are log-only; no webhook/email/alert-manager integration exists in 0.1.0.
- There is no GUI/historian UI; use `metrics --json` or query SQLite directly.
- There is no migration framework yet; schema changes need explicit handling.
- The simulator is a test/demo tool, not a measurement source.

## Testing philosophy

Tests use mocked collectors and synthetic snapshots, temporary SQLite databases, and injected clocks/sequences where useful. They cover configuration validation, pure rule evaluation, stateful engine transitions/restarts/recovery, persistence/pruning/malformed JSON, reporting variants, CLI behavior/exit codes, and service-level restart/recovery. Coverage is a floor, not the goal: behavioral tests are preferred. The suite passes on macOS arm64 and Linux aarch64 with Ruff and mypy clean.