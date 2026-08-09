# SkyOps Operations Guide

## Health and readiness

Server endpoints:

- `/healthz`: process health.
- `/readyz`: readiness; currently checks SQLite database connectivity.
- `/status`: process, database, and agent-authentication status.

Agent install validation:

```bash
./scripts/validate-install.sh
```

## Reliability behavior

- Agent outbox retains incidents when the server is unavailable.
- Duplicate incidents are deduplicated by stable fingerprint and merged by the server.
- Duplicate successful remediation execution is idempotent and does not repeat executor mutation.
- Failed remediation execution records failure and does not mark verification successful.

## Backups

The demo server stores data in SQLite. Back up the configured database file before upgrades. A production database backend and migrations are not implemented yet.

## Logs

The server suppresses default request logging to avoid accidental token/body leakage in embedded/demo use. Add structured redacted logging before production operation.
