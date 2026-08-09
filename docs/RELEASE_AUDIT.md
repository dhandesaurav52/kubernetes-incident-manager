# SkyOps v0.1.0 Release Audit

## Can SkyOps be shown to a potential customer today?

Yes, as an honest technical preview demo of deterministic Kubernetes incident investigation and safe remediation workflow concepts. It should not be sold as production-ready.

## Can a customer install it?

Partially. A customer can apply the agent manifests, but the repository does not yet provide a production server image/deployment or a live Kubernetes collector/executor.

## Feature matrix

| Feature | Status | Notes |
| --- | --- | --- |
| Deterministic incident investigation | READY | Tested with Kubernetes-shaped evidence fixtures. |
| Incident persistence/API retrieval | READY | SQLite-backed demo implementation with tests. |
| Agent outbox retry | READY | Tested for server outage/recovery. |
| Server bearer token for agent ingestion | PARTIALLY READY | Implemented for incident ingestion; full user auth is not implemented. |
| Kubernetes agent installer | PARTIALLY READY | Static manifests exist; image availability and live cluster validation not proven here. |
| Remediation proposal/dry-run/approval/execution state machine | READY | Tested with fake executor. |
| Live Kubernetes remediation execution | NOT READY | Executor interface exists; real Kubernetes executor is not implemented. |
| Recovery verification against live cluster | NOT READY | Verification interface exists; no live collector/executor yet. |
| Operator UI | PARTIALLY READY | Static safety page only. |
| Production database/migrations | NOT READY | SQLite demo only; no Alembic/HA database. |
| Observability | PARTIALLY READY | Health/readiness/status endpoints exist; metrics/tracing absent. |
| AI assistance | NOT READY | Intentionally not implemented; deterministic core works without AI. |

## Must be fixed before charging money

1. Implement live Kubernetes collector/watch path.
2. Build and publish real server and agent images.
3. Add production server Kubernetes manifests.
4. Add real authn/authz for operators and API clients.
5. Implement real Kubernetes remediation executor with exhaustive safety tests.
6. Add live cluster integration/acceptance tests in CI.
7. Replace demo SQLite persistence with production database and migrations.
8. Add structured redacted logging, metrics, and tracing.
9. Expand UI into a real incident/remediation console.
10. Complete security review and threat model.
