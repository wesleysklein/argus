# Contributing to ARGUS

Thanks for helping improve ARGUS. This project aims to be small, readable, and safely testable; contributions should preserve that balance.

## Before you start

- Read [README.md](README.md) and [docs/architecture.md](docs/architecture.md).
- Check for an open issue or open an issue describing the problem/feature and expected behavior.
- Keep changes focused. Avoid unrelated refactors, new dependencies, or abstraction layers unless they solve a real problem.
- Do not include credentials, personal data, generated databases, cache directories, or large fixtures.

## Development setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Requirements: Python 3.11+.

## Quality gates

```bash
.venv/bin/ruff format --check src tests
.venv/bin/ruff check src tests
.venv/bin/mypy src
.venv/bin/python -m pytest tests -q --cov=argus --cov-report=term-missing
```

All gates should pass. The coverage floor is 85%; add behavioral tests for behavior changes, not just coverage. Tests should use mocked collectors/simulated data and temporary databases where possible, and must not depend on the developer's host metrics or leave background processes.

## Changes

- **Collectors:** isolate failures; return `None`/record errors rather than crashing; keep read-only behavior.
- **Rules/metrics:** return `None` for unknown/unavailable data; document target/threshold semantics; update configuration docs.
- **Incidents/diagnostics:** preserve facts vs hypotheses; never claim root cause without evidence; keep lifecycle behavior covered by tests.
- **Storage:** use parameterized SQL; close connections; test malformed JSON/retention/corruption paths.
- **CLI:** preserve meaningful exit codes (0/1/2/3) and clear output; test `--json`/`--output` behavior.
- **Docs:** update README/docs/CHANGELOG when user-visible behavior, flags, defaults, or performance claims change. Do not publish unverified benchmarks.

## Commits and pull requests

- Small, real commits with clear messages are preferred.
- Run all quality gates locally; mention the commands/results in the PR.
- Describe behavior, tests, and any platform-specific limitations.
- If you change the schema, call out migration/upgrade implications explicitly; 0.1.0 has no automatic migration framework.
- Do not fabricate test results, benchmarks, commit dates, or development history.

## Security

Please report security issues privately rather than opening a public issue. See [SECURITY.md](SECURITY.md). ARGUS is read-only by default and does not collect secrets or transmit telemetry; changes that add network, execution, remediation, or privilege must be reviewed carefully and explicitly scoped.

## License

By contributing, you agree that your contributions are licensed under the MIT license. See [LICENSE](LICENSE).