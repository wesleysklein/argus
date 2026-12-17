# Changelog

All notable changes to ARGUS are documented here. The format follows Keep a Changelog, and the project aims to follow Semantic Versioning.

## [0.1.0] - 2026-12-17

Initial public-release candidate.

### Added

- Read-only system collectors for CPU percent/load, memory, swap, disk usage/I/O, network counters/rates, uptime, processes, and best-effort sensors.
- Process monitoring by name, PID, or command-line substring, including missing-process, CPU/memory, restart, and unresponsive heuristics.
- Declarative TOML rules with warning/critical thresholds, operators, sustained samples, recovery samples, cooldowns, deduplication, restart attach, and recovery.
- SQLite persistence with WAL, foreign keys, parameterized queries, lifecycle events, retention pruning, dry-run maintenance, and integrity checks.
- Diagnostics that separate observed facts, hypotheses, and recommended actions; no root-cause claims.
- Terminal, Markdown, and JSON reports; JSONL monitoring output; `--output` files; `doctor` and `maintenance` commands.
- Labelled synthetic scenarios (`cpu`, `disk`, `process`, `mixed`) for demos/tests that never read or write host metrics.
- Pytest suite with mocked collectors/simulated clocks, integration restart/recovery/pruning tests, CLI/exit-code coverage, Ruff, mypy, and a GitHub Actions quality workflow.
- Documentation: README, architecture, configuration reference, troubleshooting, development guide, security policy, contributing guide, and MIT license.

### Fixed

- `argus incidents show` now accepts `--output` and honors `--json`; export/report JSON modes are consistent.
- `argus maintenance --json` emits machine-readable counts.
- Recovery now preserves the trigger phase in incident measurements and records `recovered_phase`/`recovered_after_samples` separately, preventing reports whose trigger says `normal` while severity is critical.
- Human-readable byte formatting no longer reports 1024 TB values for 1 TiB/2 TiB/3 TiB totals.
- Various CLI validation bounds, empty-list/terminal paths, doctor integrity/collector failure paths, and test cleanup issues found during verification.

### Verified

- 154 tests passing on macOS arm64 and Ubuntu 26.10 aarch64 (Lima/qemu).
- Coverage above 95% on both platforms (95.96% macOS; 95.56% Linux).
- Ruff check/format and mypy clean.
- Clean non-editable install verified in a fresh Linux virtual environment.
- Synthetic disk incident open/recovery verified on Linux, including lifecycle events and Markdown report.
- Measured Linux performance: 5 cycles at 1 s interval in 5.19 s wall, about 21 MiB peak child RSS; `argus status` cold start about 0.20 s. Environment-specific, not a benchmark.