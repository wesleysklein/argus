# ARGUS Development and Release

This document is for contributors and for reproducing verification. It assumes Python 3.11+, Git, and a normal user account (no root required to develop/test).

## Setup

```bash
cd argus
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/argus --version
```

The package uses a `src/` layout, `pyproject.toml`, setuptools, and the `argus` console script. Runtime dependency: `psutil`. Dev extras: pytest, pytest-cov, Ruff, mypy.

## Quality gates

Run all of these before committing or releasing:

```bash
.venv/bin/ruff format --check src tests
.venv/bin/ruff check src tests
.venv/bin/mypy src
.venv/bin/python -m pytest tests -q --cov=argus --cov-report=term-missing
```

- Coverage floor is 85% in `pyproject.toml`; the current suite is higher (see README/verification table). Treat the floor as a minimum, not a target.
- Formatting must be clean; run `ruff format src tests` only when you intend to format, then re-run checks/tests.
- mypy covers `src/` (tests are excluded from mypy but must remain Ruff-clean).
- Tests use temporary databases and mocked/simulated data. Do not add tests that depend on the host's real CPU/disk/sensors or leave processes running.

Current verified state (as of this writing): 154 tests passing; macOS coverage 95.96%; Linux coverage 95.56%. See README for the actual commands and environment.

## Repository map

```text
src/argus/
  cli.py                  command parsing, output, exit codes
  config.py               TOML loading/validation/defaults
  models.py               metric/incident/event dataclasses
  rules.py                pure rule evaluation/phase classification
  service.py              collection loop, shutdown, pruning
  simulate.py             labelled synthetic scenarios
  collectors/             isolated metric/process collectors
  monitoring/engine.py    stateful rule history and lifecycle
  incidents/diagnostics.py facts/hypotheses/actions
  incidents/manager.py    persistence/events/cooldowns
  storage/database.py     SQLite schema/transactions/integrity
  storage/repository.py   queries/decoding/pruning
  reporting/              terminal/Markdown/JSON renderers
tests/unit/               pure/config/collector/storage/reporting/CLI tests
tests/integration/        service restart/recovery/prune/persistence tests
examples/                 valid and intentionally invalid TOML
docs/                     architecture/config/troubleshooting/development
```

## Adding a collector

1. Create/extend a module under `src/argus/collectors/` with a class that accepts the shared context and returns a model sample or raises. Keep it isolated: one source failure must not prevent the cycle.
2. Use `CollectContext` for the previous snapshot, process specs, top count, command-line setting, and clock. Avoid global time/randomness; accept injection where tests need determinism.
3. Add it to `SystemCollector`'s aggregation and record failures in the snapshot `errors` map. Add the collector name to `KNOWN_COLLECTORS` if it is user-enableable, and document the metric.
4. Add unit tests with mocked psutil/OS data, including unavailable/error paths and any new model fields. Add a CLI/report test if user-visible output changes.
5. Run the quality gates. Keep the collector read-only and permission-tolerant.

Do not create empty modules or abstraction layers solely to match a proposed tree.

## Adding a metric/rule

1. Add the metric to `KNOWN_METRICS` (and process metric sets if applicable) in `config.py`.
2. Implement lookup in `rules.evaluate_rule`; return `None` for unavailable/missing data, never zero/healthy.
3. Add diagnostics/actions in `incidents/diagnostics.py` for the metric family, including missing/unavailable and synthetic cases. Keep facts separate from hypotheses.
4. Add validation expectations if the metric requires a target or has special threshold semantics; update `docs/configuration.md`.
5. Add tests for evaluation, sustained/recovery, missing data, process targets, and reporting. A new metric without tests is incomplete.

Process metrics must reference a target that exists in `[[monitored_processes]]`; disk metrics require a mount target; targets are invalid for CPU/memory/load/network metrics.

## Adding a report format/view

1. Add a renderer in `src/argus/reporting/` that takes models and returns a string; keep it side-effect free.
2. Wire it into the CLI command choices/`--format`/`--output` handling and ensure `--json` precedence is intentional.
3. Add tests for empty/missing diagnostics, non-dict values, recovery state, and file/stdout behavior.
4. Update README/docs command reference and examples.

## Testing patterns

- `tests/helpers.py` builds deterministic snapshots/incidents/events with `BASE`, `make_snapshot`, `snapshots_for_cpu`, etc.
- `SequenceCollector` in integration tests supplies precomputed cycles; `ArgusService.run` can be driven with `stop_event`, `duration`, `emit`, and `prune_every`.
- Use `tmp_path` for databases/configs; clean up via pytest fixtures, not global state.
- Test exit codes, JSON shapes, error paths, retention, malformed JSON, restart/recovery, and synthetic labeling.
- Prefer behavioral assertions over line counts; coverage is a floor.
- For CLI tests, call `argus.cli.main` in-process with `capsys`; use `subprocess` only when testing `python -m argus`/installation behavior.

## Linux verification

The project is verified on Ubuntu 26.10 aarch64 in a Lima VM (qemu driver) with a clean virtual environment:

```bash
# On the host, with a running Lima Linux instance:
limactl copy -r ~/Projects/argus <vm>:/tmp/argus
limactl shell <vm> -- bash -lc '
  cd /tmp/argus &&
  python3 -m venv .venv &&
  .venv/bin/pip install -e ".[dev]" &&
  .venv/bin/python -m pytest tests -q --cov=argus --cov-report=term-missing &&
  .venv/bin/ruff check src tests &&
  .venv/bin/ruff format --check src tests &&
  .venv/bin/mypy src
'
```

Also verify a non-editable install (`pip install .` or the built wheel) and a real/synthetic lifecycle on Linux: open an incident, recover it, inspect the report, and confirm metrics/maintenance/doctor work. If Lima/qemu is unavailable, use any clean Linux container/VM; record the actual OS/arch and results rather than claiming macOS-only verification.

## Release checklist

1. Run `ruff format --check`, `ruff check`, `mypy src`, and `pytest --cov`; confirm the coverage floor and no unexpected failures/warnings that indicate leaked resources.
2. Test a clean non-editable install in a fresh venv (`pip install .`), run `argus --version`, a short `status`, and a synthetic incident/recovery.
3. Run a Linux VM check (Ubuntu/most recent supported release, native arch or emulation as appropriate) and record OS/arch/results.
4. Verify `argus config validate` on valid and invalid examples; verify exit codes (0/1/2/3).
5. Check docs match flags/defaults/exit codes; update CHANGELOG and version if releasing.
6. Scan for credentials/secrets, generated databases/cache artifacts, and unintended files; `.gitignore` covers common caches/`*.db`.
7. Make small, real commits with clear messages. Do not fabricate dates/history or claim tests/benchmarks that were not run.
8. Do not publish externally without explicit authorization.

## Architecture decisions and tradeoffs

- **Pure rule evaluation + stateful engine:** threshold logic is testable without time/DB; state/history/lifecycle lives in one place.
- **Bounded history deque:** prevents unbounded per-rule memory while retaining enough context for sustained/recovery/diagnostics.
- **JSON blobs in metrics:** simpler schema for varying disks/network/sensors; decoded with defaults and parameterized writes. Normalized columns would add complexity for little current benefit.
- **SQLite:** zero external services, transactional, local; not suitable for distributed/clustered history.
- **Log-only notifications:** avoids external endpoints/credentials by default; makes cooldowns/reminders observable without a webhook service.
- **Synthetic mode:** explicit and labelled; enables safe demos/tests without touching host data.
- **No automatic remediation:** keeps ARGUS read-only and avoids irreversible actions from configuration.
- **No migration framework yet:** schema version is recorded; 0.1.0 assumes a fresh/compatible database. Future schema changes need an explicit migration/upgrade path.