# ARGUS Troubleshooting

Start with the smallest check that isolates configuration, storage, collection, and reporting:

```bash
argus --version
argus config validate --config argus.toml
argus doctor --config argus.toml
argus incidents list --config argus.toml
argus maintenance --config argus.toml --dry-run
```

`doctor` exits 0 when no critical check fails; warnings (for example, unavailable sensors or a collector error) are non-critical. Exit codes: `0` success/pass, `1` runtime/report error, `2` configuration/usage, `3` storage.

## No incidents are detected

Check these in order:

1. **Config validation.** `argus config validate --config argus.toml` exits 0 only if the schema, thresholds, collectors, process specs, and targets are valid. Exit 2 prints the problems.
2. **Rule targets.** Disk rules need the exact mount (for example `/`); process rules need a target matching a `[[monitored_processes]]` entry. A process rule without a matching monitored process is a config error.
3. **Sustained/recovery windows.** A breach must survive `sustained` consecutive samples. With `--interval 5` and `sustained = 3`, a short spike may never qualify. `recovery_samples` only affects when an open incident closes.
4. **Collector availability.** `argus status` shows `unavailable` or collection errors. A missing metric returns `None` (unknown), not zero; unknown data does not create or clear an incident. `argus doctor` lists collector errors as non-critical warnings.
5. **Synthetic vs real.** `--simulate` produces labelled synthetic data and is not a host measurement. For real checks, omit `--simulate` and use a real workload or the actual condition.
6. **Logging.** `argus monitor` logs incidents/notifications to stderr; raise `--log-level DEBUG` if needed. Cooldowns suppress repeated notifications but do not suppress incident records.
7. **Database path.** Confirm the path shown by `argus config validate`; a different `--config` may use a different database. `argus incidents list --config argus.toml` reads that database.

If a rule is valid and the metric is available but no incident appears, reproduce with a short `--duration` and inspect JSONL:

```bash
argus monitor --config argus.toml --interval 1 --duration 10 --json
```

Look for cycle lines and `{"type":"incident", ...}` lines. If cycles show values below threshold, the rule is not being violated. If values are unavailable, inspect the collector/error output.

## An incident is still active after the condition clears

- Recovery requires `recovery_samples` consecutive normal samples. Check the interval and window; a single good sample is not enough.
- A collector failure or missing metric breaks evidence and is not treated as normal. Wait for valid data or fix the collector.
- One active incident per rule is reused while the condition persists. Restarting ARGUS attaches to the stored active incident rather than opening a duplicate; that is expected.
- `--state active` vs `--state recovered` filters the list. Use `argus incidents show <id>` to inspect the lifecycle and `recovered_at`.
- Retention does not delete active incidents. Recovered incidents older than `incident_retention_days` may have been pruned; active ones are kept.
- If the incident was opened by `--simulate`, it is synthetic data in the same database; it behaves like any other incident for retention/reporting. Do not use synthetic incidents to diagnose a real host.

## Sensors are unavailable

Sensors are best-effort. Unsupported OS/psutil APIs or missing permissions produce an unavailable notice, not a crash. Check `argus doctor` and `argus status`; a non-critical sensors warning is expected on platforms without the sensor API. Do not install kernel modules or change system settings to make ARGUS work. If sensor data matters, use the platform's own tooling and keep ARGUS for the metrics it supports.

## Permission denied / incomplete process data

ARGUS does not require root. On macOS, process visibility and sensor access can be limited by permissions; on Linux, container/cgroup or kernel restrictions can limit data. Collector errors are recorded and reported; the cycle continues. Run ARGUS as a normal user with the access it needs, not automatically as root. If a process is invisible, check the OS/process permissions and whether the target name/PID is correct. Avoid broadening privileges globally to fix one collector.

## Database cannot be opened or is corrupt

Symptoms: exit 3 with `storage error: cannot open database ...: file is not a database`, or `doctor` reporting the database check failed.

1. Stop ARGUS/monitoring so nothing writes.
2. Copy the database and any `-wal`/`-shm` files to a backup location before changing anything.
3. Run `argus doctor --config argus.toml`; it reports integrity/size. `argus maintenance --dry-run` shows what would be pruned.
4. If the file is not a SQLite database or integrity fails, restore a backup if available. If not, plan for a fresh database: metrics/incidents for that path will be lost. Do not delete production data casually, and do not point a new config at the same path expecting the old data to reappear.
5. Check disk space, filesystem errors, and file permissions. SQLite needs write access for WAL/journal files; a read-only directory or full disk can cause storage errors.
6. After recovery, run `argus maintenance --dry-run` and a short `argus monitor --once` to confirm writes.

ARGUS does not silently overwrite a corrupt database. `integrity_check` failures are surfaced; schema changes are not migrated automatically in 0.1.0.

## Maintenance removed data I expected to keep

Retention deletes metrics older than `retention_days` and recovered incidents older than `incident_retention_days` (events cascade). Active incidents are retained. `--dry-run` reports counts before deletion. Use backups for anything you must keep; retention is not archival. Check the config values and the resolved database path, and run `--dry-run --json` before enabling pruning in production.

## High memory or CPU usage by ARGUS

Measure first: `argus status`, `argus metrics --json`, and the OS process list. Typical contributors:

- Short intervals plus many rules/processes increase collection frequency and SQLite writes; raise the interval or reduce collectors/rules.
- Large process tables/top counts and command-line collection increase memory/CPU; keep `top_process_count` modest and `include_command_line = false` unless needed.
- Database growth: run `argus maintenance --dry-run --json`, then prune with appropriate retention. Retention bounds growth but is not a substitute for backups.
- In-memory rule history is bounded per rule; diagnostics use at most the last 20 values. Persistent growth is more likely SQLite or the host workload than ARGUS.
- The Linux verification measured about 21 MiB peak child RSS for a 5-cycle synthetic run; that is environment-specific, not a ceiling. If you see sustained growth, capture `ps`/RSS over time and check for leaks before changing retention.

The test suite uses mocked data; a heavy host or a large process count is a different workload. Do not infer ARGUS's production footprint from one demo.

## CLI errors and output

| Symptom | Likely cause / fix |
| --- | --- |
| Exit 2, `Invalid configuration` | Fix the listed TOML issues; run `argus config validate` |
| Exit 2, `file not found` | Check `--config` path; relative paths resolve against the config file for DB paths, but the config path itself is relative to the current directory |
| Exit 3, `storage error` | Database path/permissions/corruption; see above; stop writers before repairs |
| Exit 1, `not found` | Incident ID typo or different database; list with the same `--config` |
| Empty `metrics` | No cycles recorded, wrong DB path, or retention pruned them; run a short monitor and inspect `--json` |
| `incidents list` shows old data | Different config/DB, or retention kept old recovered incidents; check path and filters |
| `--output` fails | Parent directory must exist and be writable; ARGUS does not create directories for output files |
| JSON parse errors | Ensure `--json` is supported by that command and output is not mixed with logs; logs go to stderr, JSON to stdout |
| `argus report` with no ID | It prints the latest incident, or `No incidents recorded.` when empty |

`--json` is available where the command help says so. Some commands (for example, `maintenance`) now support `--json`; check `--help` for the exact command surface.

## Platform notes

- **macOS:** sensors may be unavailable; process visibility/sensors can be permission-limited. Default DB is under `~/Library/Application Support/argus/`.
- **Linux:** psutil/proc access works for ordinary users in most cases; containers may hide processes or limit sensors. Default DB is under the XDG data location (`$XDG_DATA_HOME/argus.db` or `~/.local/share/argus.db`).
- **WSL/other:** not a primary verification target in 0.1.0; behavior depends on psutil and OS permissions. Treat unsupported sensor/process details as unavailable, not fatal.

## Logs

Logging goes to stderr at the configured level. There is no built-in log file in 0.1.0; redirect if needed:

```bash
argus monitor --config argus.toml >monitor.out 2>monitor.err
```

Notifications/reminders are log records. There are no webhook/email channels in 0.1.0.

## Testing failures

Use a virtual environment with the dev extras:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest tests -q --cov=argus --cov-report=term-missing
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy src
```

- Python 3.11+ is required.
- Coverage failure below 85% means the configured floor was not met; add behavioral tests, not silent exclusions.
- Ruff/mypy failures are release blockers; run the same commands locally and in CI.
- Tests use temporary databases/mocked collectors. If a test fails only on your machine, check platform-specific sensor/process behavior and whether a collector was unavailable; unit tests should not depend on host resources.
- If a test passes locally but fails in CI, compare Python version, OS, dependency versions, and the clean-install path (`pip install .` rather than editable).

## Performance questions

The measured Linux example: 5 synthetic cycles at a 1-second interval took 5.19 s wall including startup/sleeps, with about 21 MiB peak child RSS; `argus status` cold start was about 0.20 s. These are not benchmarks. Measure your own interval/collector/rules/database size. Reduce collection frequency/collectors, prune old data, and avoid `--simulate` for real load tests.