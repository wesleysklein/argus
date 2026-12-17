# ARGUS Configuration Reference

ARGUS reads TOML. Configuration is validated before collection; invalid input exits with code 2 and lists every detected problem. This document describes the 0.1.0 schema, defaults, validation rules, and examples.

## File layout and discovery

```toml
# argus.toml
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

- `argus --config PATH` selects a file. Relative paths inside the config resolve against the config file's directory.
- If `--config` is omitted, `./argus.toml` is used when present; otherwise built-in defaults are used (with the platform default database path).
- Top-level tables/arrays are `general`, `monitoring`, `collectors`, `monitored_processes`, and `rules`. Unknown keys are errors.

## General settings

| Key | Type | Default | Constraints / notes |
| --- | --- | --- | --- |
| `database_path` | string | Platform default | Non-empty string. Relative paths resolve against the config file. |
| `log_level` | string | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` (case-insensitive after trimming). |
| `retention_days` | integer | `7` | 1–3650. Metrics older than this are pruned by `maintenance` or during monitoring every `--prune-every` cycles. |
| `incident_retention_days` | integer | `90` | 1–3650. Recovered incidents older than this are pruned; active incidents are kept. |

Default database paths:

- macOS: `~/Library/Application Support/argus/argus.db`
- Linux: `$XDG_DATA_HOME/argus.db`, or `~/.local/share/argus.db` when `XDG_DATA_HOME` is unset

`argus config validate` prints the resolved database path, so you can confirm which file is used.

## Monitoring settings

| Key | Type | Default | Constraints / notes |
| --- | --- | --- | --- |
| `interval_seconds` | number (int/float) | `5` | Greater than 0 and at most 86400. The loop sleeps between cycles. |
| `enabled_collectors` | array of strings | all six collectors | Allowlist: `cpu`, `memory`, `disk`, `network`, `sensors`, `processes`. No duplicates; at least one entry; unknown names are errors. |
| `top_process_count` | integer | `5` | 1–100. Number of top processes carried in snapshots/reports. |
| `unresponsive_after_seconds` | number | `10` | Greater than 0 and at most 3600. Heuristic window for process unresponsive detection. |

`[collectors.processes]`

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `include_command_line` | boolean | `false` | When true, process command lines are collected/included. Off by default to avoid retaining sensitive arguments. |

Unknown keys inside `[collectors]` or `[collectors.processes]` are errors.

## Monitored processes

`[[monitored_processes]]` entries are tables with exactly one of:

| Key | Type | Notes |
| --- | --- | --- |
| `name` | non-empty string | Exact process name. |
| `pid` | positive integer | Numeric PID. |
| `cmdline_contains` | non-empty string | Substring match against the command line. |

Rules:

- Exactly one of the three keys must be present; zero or multiple is an error.
- `name` must be non-empty; `pid` must be a positive integer and not a boolean; `cmdline_contains` must be a non-empty string.
- Duplicate process targets are errors.
- Process rules must reference a target that matches a monitored process. A process rule without a matching spec is an error.
- Target syntax in rule `target`: `name:<exact name>`, `pid:<pid>`, or `cmdline_contains:<substring>`.

## Rules

```toml
[[rules]]
name = "CPU high"
metric = "cpu_percent"
operator = ">"
warning = 80
critical = 95
sustained = 2
recovery_samples = 3
cooldown_seconds = 300
```

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `name` | non-empty string | required | Unique rule name; used in reports/events. |
| `metric` | string | required | One of the supported metrics below. |
| `operator` | string | required | `>`, `>=`, `<`, `<=`, `==`, `!=`. |
| `warning` | number | required | Warning threshold. |
| `critical` | number | required | Critical threshold. |
| `target` | string | optional | Required for disk/process metrics; invalid for CPU/memory/load/network metrics. |
| `sustained` | integer | `3` | ≥1. Consecutive samples above threshold needed to establish a phase. |
| `recovery_samples` | integer | `3` | ≥1. Consecutive normal samples needed to recover. |
| `cooldown_seconds` | integer | `300` | ≥0. Notification/reminder cooldown for the rule. |

### Operators and threshold relationships

| Operator | Requirement |
| --- | --- |
| `>`, `>=` | `warning < critical` |
| `<`, `<=` | `warning > critical` (warning is the looser/higher bound; critical is tighter/lower) |
| `==`, `!=` | `warning == critical` |

For `==`/`!=`, the value is compared against the shared threshold. For `<`/`<=`, a low value breaches warning first, then critical. For `>`/`>=`, a high value breaches warning first, then critical.

Unknown metrics, invalid operators, non-numeric thresholds, invalid sustained/recovery/cooldown values, duplicate rule names, and invalid threshold relationships are configuration errors.

### Supported metrics

| Metric | Meaning | Target |
| --- | --- | --- |
| `cpu_percent` | Total CPU utilization | Not used |
| `load_avg_1`, `load_avg_5`, `load_avg_15` | OS load averages | Not used |
| `memory_percent` | Physical memory utilization | Not used |
| `swap_percent` | Swap utilization | Not used |
| `disk_percent` | Filesystem utilization | Required: mount, e.g. `/` |
| `disk_read_mbps` | Disk read rate | Required: mount |
| `disk_write_mbps` | Disk write rate | Required: mount |
| `network_up_mbps` | Transmit rate | Not used |
| `network_down_mbps` | Receive rate | Not used |
| `process_running` | Target is running (`1`) or not (`0`) | Required and must match a monitored process |
| `process_cpu_percent` | Target CPU percent | Required and must match a monitored process |
| `process_memory_percent` | Target memory percent | Required and must match a monitored process |
| `process_unresponsive` | Target is unresponsive (`1`) or not (`0`) | Required and must match a monitored process |

Important semantics:

- `None` means unavailable/unknown. A missing disk mount, collector failure, or unmatched process target is not treated as zero or healthy. It cannot create or clear an incident by itself.
- Disk metrics look up the snapshot disk whose mount equals the target. If the mount is absent, the value is unavailable.
- Process rules use the resolved target state. A process collector failure is unknown; a target absent from a successful process collection is not running (`process_running = 0`).
- `process_unresponsive` is a heuristic based on no CPU-time progress for the configured window, not a general hang diagnosis.

## Validation examples

A deliberately invalid configuration (`examples/bad-config.toml`) includes `retention_days = 0`, `interval_seconds = 0`, an unknown collector, an invalid operator (`~`), and inverted warning/critical thresholds for `>`. Running:

```bash
argus config validate --config examples/bad-config.toml
```

exits 2 and prints the problems. Other common errors:

- `[general].database_path must be a non-empty string`
- `[monitoring].enabled_collectors must be an array of strings`
- `[monitoring].top_process_count must be between 1 and 100`
- `rules[0].warning must be a number`
- `rules[0]: warning and critical must be equal for ==`
- `rules[0]: for >, warning must be less than critical`
- `rule 'X': target 'name:worker' has no monitored process`
- `monitored_processes[0]: exactly one of name, pid, or cmdline_contains is required`

## Retention and maintenance

`argus maintenance` prunes:

- metrics with timestamps older than `retention_days`;
- recovered incidents with start times older than `incident_retention_days`, including their events via foreign-key cascade.

Active incidents are always retained. `--dry-run` reports counts without deleting. `--json` emits `{"dry_run": bool, "metrics": n, "incidents": n, "events": n}`.

During `argus monitor`, pruning runs every `--prune-every` cycles (default 30) in addition to explicit maintenance. Retention protects against unbounded storage growth but is not a backup; keep external backups if history matters.

## Exit codes and error behavior

| Code | Meaning |
| --- | --- |
| 0 | Success / valid config / doctor pass |
| 1 | Runtime/report error (missing incident, unavailable core status) |
| 2 | Configuration/usage/validation error |
| 3 | Storage error (cannot open/read/write database) |

Configuration errors are printed with an `Invalid configuration:` header and bullet points. Storage errors are printed as `storage error: ...`. Monitoring continues with partial data when a collector fails; the error is recorded in the snapshot and reports/doctor surface it.

## Additional examples

CPU:

```toml
[[rules]]
name = "CPU saturation"
metric = "cpu_percent"
operator = ">"
warning = 85
critical = 95
sustained = 3
recovery_samples = 3
```

Memory with a lower-bound check (swap-style low-memory policy is not built in; use a threshold appropriate to your memory model):

```toml
[[rules]]
name = "Memory pressure"
metric = "memory_percent"
operator = ">"
warning = 90
critical = 97
sustained = 2
recovery_samples = 2
```

Process missing:

```toml
[[monitored_processes]]
name = "demo-worker"

[[rules]]
name = "Demo worker missing"
metric = "process_running"
operator = "=="
warning = 0
critical = 0
target = "name:demo-worker"
sustained = 2
recovery_samples = 2
```

Disk I/O:

```toml
[[rules]]
name = "Disk write saturation"
metric = "disk_write_mbps"
operator = ">"
warning = 100
critical = 500
target = "/"
sustained = 3
recovery_samples = 3
```

Network:

```toml
[[rules]]
name = "Network receive spike"
metric = "network_down_mbps"
operator = ">"
warning = 200
critical = 800
sustained = 2
recovery_samples = 2
```

For a full valid example, see `examples/argus.toml` and `examples/argus-processes.toml`. `examples/bad-config.toml` is intentionally invalid for validation demos.