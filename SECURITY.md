# Security Policy

## Scope

ARGUS is a local, read-only monitoring CLI/library. Security-relevant areas include configuration parsing, process/command-line handling, SQLite access, file output paths, and any future network/execution/remediation feature.

This policy applies to ARGUS 0.1.0 and future versions unless stated otherwise.

## Security properties by design

- ARGUS does not require root and does not change system configuration.
- It does not execute commands from configuration, load plugins, or use shell/eval/exec paths.
- It does not collect passwords, tokens, or environment secrets. Process command lines are opt-in and off by default.
- It does not transmit monitoring data externally by default; notifications are local log records.
- It is read-only with respect to processes and system state. Output files are written only to caller-specified paths.
- SQLite uses parameterized queries, WAL, foreign keys, and per-operation connections. Retention and integrity checks are implemented.
- Diagnostics separate facts from hypotheses and do not claim root cause.

## Reporting a vulnerability

Please open a private security advisory or contact the maintainer directly with:

- ARGUS version and platform/architecture.
- Steps to reproduce, including configuration/commands and whether synthetic or real data was used.
- Observed impact and any logs (redact secrets, tokens, hostnames if needed).
- Suggested fix or mitigation, if known.

Do not include real credentials or sensitive production data in a report. Use a private channel; if none is available, open a draft/private issue rather than public details.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.0 | Initial release candidate; report issues promptly |

There is no long-term-support commitment for 0.1.0. Users should pin/verify versions and run `argus doctor`/tests on their platform.

## Safe testing

- Use temporary databases/configs and synthetic scenarios for demos.
- Avoid pointing ARGUS at production data unless you understand retention/backup implications.
- Do not run untrusted TOML with privileges; ARGUS does not execute configuration, but it does read host metrics and can write configured databases/output files.
- Keep dependencies updated; the runtime dependency is `psutil`, and development tools are pinned by ranges in `pyproject.toml`.

## Limitations and hardening

- The local SQLite database and output files inherit the host's filesystem permissions; protect them appropriately. ARGUS has no authentication/authorization or remote access.
- Sensor/process data may be unavailable or limited by OS/permissions; this is not a security failure by itself.
- No external alerting/webhook/encryption feature exists in 0.1.0. Adding one introduces a trust/network surface and should be a separate, reviewed feature.
- No automatic remediation exists; any future remediation must be explicitly enabled, scoped, and reviewed.
- A formal security audit has not been performed; this document describes design properties and safe-reporting guidance, not an audit certificate.