# SkyOps Architecture

SkyOps is an incident-response platform, not a generic dashboard or Prometheus/Grafana replacement.

```text
Kubernetes evidence
  ↓
Agent detection and outbox
  ↓
Deterministic investigation engine
  ↓
Incident API and SQLite persistence
  ↓
Operator UI / API retrieval
  ↓
Safe remediation proposal
  ↓
Dry run → approval/rejection → execution → verification
  ↓
Audit history
```

## Core components

- `skyops.investigation`: deterministic rules for supported Kubernetes failure classes.
- `skyops.agent`: one-pass agent pipeline, incident serialization, bearer-token sync, and durable outbox retry.
- `skyops.server`: HTTP API, health/readiness/status endpoints, SQLite persistence, incident and remediation APIs.
- `skyops.remediation`: safe remediation model, validation, dry-run plans, approval/execution states, verification states, and audit events.
- `web/index.html`: minimal operator-facing remediation safety view.
- `deploy/kubernetes/agent`: static Kubernetes installer.

## Incident lifecycle

`DETECTED → INVESTIGATING → DIAGNOSED → REMEDIATION_RECOMMENDED → RESOLVED → FAILED`

The current engine emits diagnosed incidents from evidence snapshots. Resolution is stored through the persistence layer, but automatic live recovery synchronization still requires a Kubernetes collector/executor.
