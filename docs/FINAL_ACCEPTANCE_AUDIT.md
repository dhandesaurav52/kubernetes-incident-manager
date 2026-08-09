# SkyOps Final Product Acceptance Audit

Date: 2026-08-09
Version audited: 0.1.0

## Executive conclusion

SkyOps can be shown as a technical preview of deterministic incident investigation and safe remediation workflow mechanics. SkyOps is not production-ready, not a complete self-hosted V1, and not ready to charge customers.

The repository contains a lightweight Python server, deterministic investigation engine, one-pass agent pipeline over evidence snapshots, a safe remediation state machine, static agent manifests, documentation, and tests. It does not contain a live Kubernetes collector/watch implementation, cluster registration API, production server deployment, full UI, Prometheus integration, live remediation executor, or live recovery synchronization.

## Product acceptance checklist

| Requirement | Classification | Evidence |
| --- | --- | --- |
| New Kubernetes user can install without internals | PARTIALLY READY | Static agent installer and docs exist; no production server install exists. |
| Installation creates namespace/resources/RBAC/config | PARTIALLY READY | Agent manifests create namespace, ServiceAccount, RBAC, Deployment; Secret/ConfigMap are documented commands. |
| No KillerCoda IPs required | READY | No KillerCoda references in production manifests. |
| No production localhost assumptions | READY | Loopback appears only in local examples/tests. |
| Images use configurable release strategy | PARTIALLY READY | Kustomize image tag exists; referenced image has not been verified/published here. |
| Agent starts successfully | NOT READY | Deployment exists, but image/runtime was not validated. |
| Agent connects to Kubernetes | NOT IMPLEMENTED | No live Kubernetes client/collector code exists. |
| Agent discovers cluster information | NOT IMPLEMENTED | No cluster identity/registration implementation exists. |
| Agent connects to SkyOps Server | PARTIALLY READY | Agent HTTP client and outbox exist for snapshot sync; no long-running in-cluster agent loop. |
| Agent registers cluster | NOT IMPLEMENTED | No `/api/clusters` registration endpoint exists. |
| Server stores cluster information | NOT IMPLEMENTED | No cluster persistence model/table exists. |
| Kubernetes incident is detected | PARTIALLY READY | Deterministic detection works from supplied Kubernetes-shaped snapshots, not live watch events. |
| Incident serialized correctly | READY | Incident dataclass serialization and tests exist. |
| Agent synchronizes incident to server | PARTIALLY READY | Snapshot-based one-pass sync works with outbox retry. |
| Server validates and persists incident | READY | Validation and SQLite persistence tests exist. |
| Incident appears in Web UI | NOT READY | API retrieval exists; static UI does not render incident records. |
| Investigation gathers Kubernetes evidence | PARTIALLY READY | Evidence extraction works from snapshots; live collection absent. |
| Root cause/diagnosis generated | READY | Deterministic diagnoses are generated for supported classes. |
| Incident timeline visible | NOT IMPLEMENTED | No timeline UI/API model beyond timestamps/audit for remediations. |
| Prometheus optional | NOT IMPLEMENTED | No Prometheus integration exists; core engine does not depend on it. |
| Prometheus enrichment configured/works | NOT IMPLEMENTED | No Prometheus code/config/query handling exists. |
| Prometheus failure does not break core | READY by absence | Core has no Prometheus dependency. |
| Remediation can be proposed | READY | Remediation API/state model exists. |
| Dry-run works | READY | Dry-run plan generation and API tests exist. |
| Human approval required | READY | Execution requires approval and operator header. |
| Remediation executes safely | PARTIALLY READY | State machine/executor interface is safe; real Kubernetes executor is not implemented. |
| Execution audited | READY | Remediation audit records are persisted. |
| Recovery actually verified | PARTIALLY READY | Verification interface/status exists; no live Kubernetes verification. |
| Incident becomes RESOLVED only after verification | NOT READY | Server can store RESOLVED incidents; automatic recovery transition is not implemented. |

## Required UI views

| View | Classification |
| --- | --- |
| Overview | NOT IMPLEMENTED |
| Incidents | NOT IMPLEMENTED |
| Incident detail | NOT IMPLEMENTED |
| Clusters | NOT IMPLEMENTED |
| Workloads | NOT IMPLEMENTED |
| Nodes | NOT IMPLEMENTED |
| Metrics | NOT IMPLEMENTED |
| Alerts | NOT IMPLEMENTED |
| Remediations | PARTIALLY READY: static safety page only |
| Audit Log | PARTIALLY READY: remediation audit exists in API records, no UI view |
| Settings | NOT IMPLEMENTED |

The current UI is not a serious self-hosted DevOps product UI. It is a safety explainer page.

## Prometheus audit

Classification: NOT IMPLEMENTED.

No Prometheus configuration, connectivity, authentication, query handling, time windows, metric retrieval, or incident correlation exists. The deterministic core still works without Prometheus because no Prometheus dependency is present.

## Architecture support

| Architecture | Classification | Notes |
| --- | --- | --- |
| Single-cluster self-hosted deployment | PARTIALLY READY | Agent manifests exist; production server deployment/service does not. |
| Central SkyOps Server with multiple agents | PARTIALLY READY | Configurable server URL supports the shape; cluster registration/identity is absent. |

## Security audit

- API authentication: PARTIALLY READY. Agent incident ingestion can require bearer token; full user auth is absent.
- Agent authentication: PARTIALLY READY. Agent client sends bearer token when configured.
- Secrets: PARTIALLY READY. Real credentials are not committed; Secret values are not collected by investigation.
- CORS: READY. Server does not emit permissive CORS headers by default.
- RBAC: PARTIALLY READY. No cluster-admin/Secret access; remediation deployment patch/update permissions exist before real executor implementation.
- Logging: PARTIALLY READY. Default request logging is suppressed to avoid token/body leakage; structured redacted logs are absent.
- Database credentials: NOT APPLICABLE for current SQLite demo; production DB credentials are not implemented.

## Reliability audit

- Server restart: PARTIALLY READY. SQLite file persistence survives process restart, but no explicit restart test was added.
- Database restart: NOT READY. SQLite demo only; no external DB.
- Agent restart: PARTIALLY READY. File outbox persists if the same path/volume is retained; Kubernetes Deployment currently has no persistent volume for the outbox.
- Temporary server outage: READY in local tests. Outbox retains incidents and flushes after server recovery.
- Network failure: PARTIALLY READY. HTTP failures retain outbox entries; no backoff/jitter loop exists.
- Duplicate incidents/synchronization: READY in local tests via fingerprints/upserts.
- Recovery synchronization: NOT IMPLEMENTED.

## Reproducible acceptance test

`scripts/acceptance-test.sh` now encodes the requested acceptance flow. It intentionally fails with `NOT IMPLEMENTED` at cluster registration because the repository does not implement `/api/clusters`, live Kubernetes collection, live remediation execution, or recovery synchronization. Do not claim this acceptance test passes until those features exist and it has been run against a real cluster.

## What actually works

1. Local deterministic diagnosis from Kubernetes-shaped evidence fixtures.
2. Incident serialization, validation, and SQLite persistence.
3. Agent one-pass snapshot sync and outbox retry.
4. Safe remediation proposal/dry-run/approval/execution-state/audit workflow with injected executors.
5. Basic server health/readiness/status endpoints.
6. Static Kubernetes agent manifests and validation scripts.
7. Documentation sufficient to understand current technical-preview limitations.

## What is broken or missing

1. Live Kubernetes API collector/watch loop.
2. Cluster identity and registration.
3. Production server deployment and service manifests.
4. Full Web UI and all required major views.
5. Prometheus integration.
6. Live Kubernetes remediation executor.
7. Live recovery verification and automatic RESOLVED transition.
8. Multi-cluster identity/storage model.
9. Production database/migrations.
10. Real acceptance test pass on a clean cluster.

## Can SkyOps be demonstrated today?

Yes, as a local technical preview using fixtures and API flows. No, not as a complete self-hosted Kubernetes V1 that detects and resolves a live broken workload end-to-end.

## Top 5 blockers before charging customers

1. Implement live Kubernetes collector/watch and cluster registration.
2. Add production SkyOps Server deployment/image and cluster install path.
3. Build the real incident/remediation UI with incident detail, evidence, audit, and verification views.
4. Implement a real safe Kubernetes remediation executor plus live recovery verification.
5. Add production authentication/authorization, database migrations, and real-cluster CI acceptance tests.
