# SkyOps Kubernetes Incident Manager

SkyOps is intended to be a Kubernetes incident-response platform. This repository currently provides the first supported Kubernetes installation path for the SkyOps Agent plus validation tooling. The application server and UI are not implemented in this checkout yet, so the agent installer requires an explicit SkyOps Server URL issued by your server deployment.

## Choose the right architecture

```text
Self-hosted single cluster

Kubernetes cluster
├─ SkyOps Server Service: http://skyops-server.skyops.svc.cluster.local:8080
└─ SkyOps Agent Deployment
   └─ sends registrations, incidents, remediation status, and health to the server Service

Self-hosted central server + multiple agents

Central SkyOps Server URL: https://skyops.example.com
├─ cluster-a: SkyOps Agent -> central server
├─ cluster-b: SkyOps Agent -> central server
└─ cluster-c: SkyOps Agent -> central server

Local development

Developer-built images and local clusters are allowed only for development. Do not use local images or node-specific addresses for production installs.
```

## Requirements

- A Kubernetes cluster reachable with `kubectl`.
- Permission to create a Namespace, ServiceAccount, ClusterRole, ClusterRoleBinding, ConfigMap, Secret, and Deployment.
- A SkyOps Server URL reachable from the cluster.
- An agent token issued by the SkyOps Server.

## Install the SkyOps Agent

Set the values for your cluster:

```bash
export SKYOPS_CLUSTER_NAME='prod-us-east-1'
export SKYOPS_SERVER_URL='https://skyops.example.com'
export SKYOPS_AGENT_TOKEN='<token-issued-by-skyops-server>'
```

Create the namespace and authentication secret:

```bash
kubectl create namespace skyops --dry-run=client -o yaml | kubectl apply -f -
kubectl -n skyops create secret generic skyops-agent-auth \
  --from-literal=SKYOPS_AGENT_TOKEN="${SKYOPS_AGENT_TOKEN}" \
  --dry-run=client -o yaml | kubectl apply -f -
```

Create the agent configuration:

```bash
kubectl -n skyops create configmap skyops-agent-config \
  --from-literal=SKYOPS_CLUSTER_NAME="${SKYOPS_CLUSTER_NAME}" \
  --from-literal=SKYOPS_SERVER_URL="${SKYOPS_SERVER_URL}" \
  --from-literal=SKYOPS_LOG_LEVEL='info' \
  --dry-run=client -o yaml | kubectl apply -f -
```

Install or upgrade SkyOps Agent. Re-running this command is safe and will not reset your Secret or ConfigMap values:

```bash
kubectl apply -k deploy/kubernetes/agent
```

Validate the installation:

```bash
./scripts/validate-install.sh
```

## Uninstall

```bash
kubectl delete -k deploy/kubernetes/agent
kubectl -n skyops delete secret skyops-agent-auth --ignore-not-found
```

If no other resources use the namespace, remove it:

```bash
kubectl delete namespace skyops --ignore-not-found
```

## Configuration

| Name | Required | Description |
| --- | --- | --- |
| `SKYOPS_CLUSTER_NAME` | Yes | Stable, human-readable name for this Kubernetes cluster. Use a unique value per cluster. |
| `SKYOPS_SERVER_URL` | Yes | URL the agent uses to reach the SkyOps Server. Use an in-cluster Service URL for single-cluster installs or an external HTTPS URL for a central server. |
| `SKYOPS_AGENT_TOKEN` | Yes | Token issued by the SkyOps Server. Store it only in the `skyops-agent-auth` Secret. |
| `SKYOPS_LOG_LEVEL` | No | Defaults to `info`. |

## RBAC permissions

The installer grants read-only `get`, `list`, and `watch` permissions for Kubernetes resources used for incident observation: Pods, Services, Events, Namespaces, Nodes, Deployments, ReplicaSets, DaemonSets, StatefulSets, Jobs, and CronJobs. It also grants narrowly scoped Deployment mutation permissions required for approved safe remediations: `patch`/`update` Deployments for rollout restart/rollback and `get`/`patch`/`update` on `deployments/scale` for bounded scaling. It does not grant Secret access or `cluster-admin`.

## Image strategy

Production manifests use `ghcr.io/skyops/skyops-agent:0.1.0` and `imagePullPolicy: IfNotPresent`. Release images should be published with immutable semantic-version tags. Locally built images are a development-only workflow and are not part of the supported production install.

## Limitations

- The SkyOps Server exists as a lightweight Python demo service, but no production server container/deployment is included.
- The Web UI is a minimal static remediation-safety page, not a full incident console.
- The installer cannot complete real cluster registration because the cluster registration API and live Kubernetes collector are not implemented yet.
- Health probes assume the future agent image exposes `/healthz` and `/readyz` on port `8080`; keep the manifest and agent implementation in sync.
- No Helm chart is provided because static Kustomize manifests are simpler and sufficient for the current repository shape.

## Core deterministic incident pipeline

SkyOps now includes a deterministic Python pipeline for the first product milestone: **DETECT → INVESTIGATE → DIAGNOSE**. It does not call this rule-based logic "AI diagnosis". AI summarization can be added later as an optional layer, but the current incident engine works without AI, external network access, or an AI provider.

```text
Kubernetes-shaped evidence snapshot
  ↓
SkyOps Agent pipeline
  ↓ detects incidents and writes unsent incidents to an outbox
Deterministic InvestigationEngine
  ↓ produces incident, severity, state, root cause, evidence, confidence, affected resources, next action
SkyOps HTTP Server
  ↓ validates incident payloads and idempotently upserts by fingerprint
SQLite persistence
  ↓
GET /api/incidents for UI or API retrieval
```

### Supported initial incident classes

The deterministic engine currently recognizes:

- `ImagePullFailure` from `ImagePullBackOff` and `ErrImagePull` container states.
- `CrashLoopBackOff` from explicit waiting reason or repeated restarts.
- `OOMKilled` from terminated or last-terminated container state.
- `FailedContainer` from non-zero terminated container exit codes.
- `ReadinessFailure` from Pod readiness conditions or readiness probe events.
- `LivenessFailure` from liveness probe events.
- `SchedulingFailure` from unscheduled Pod conditions.
- `DeploymentUnavailable` from unavailable Deployment replicas.
- `NodePressure` from `MemoryPressure`, `DiskPressure`, or `PIDPressure` node conditions.
- `ConfigurationReferenceFailure` from ConfigMap/Secret-related Pod events.

### Run the pipeline locally with fixture evidence

Start the server:

```bash
SKYOPS_AGENT_TOKEN=dev-token python -m skyops.server --host 127.0.0.1 --port 8080 --db /tmp/skyops.db
```

Run one agent detection/sync pass against a Kubernetes-shaped evidence fixture:

```bash
python -m skyops.agent \
  --snapshot tests/fixtures/image_pull_snapshot.json \
  --server-url http://127.0.0.1:8080 \
  --token dev-token \
  --outbox /tmp/skyops-outbox.jsonl
```

Retrieve incidents, as the UI would:

```bash
python - <<'PY'
import json
from urllib.request import urlopen
print(json.dumps(json.load(urlopen('http://127.0.0.1:8080/api/incidents')), indent=2))
PY
```

Local loopback addresses are used only for this local development example. Kubernetes installation documentation uses explicit server URLs or stable in-cluster Service discovery.

## Safe remediation workflow

SkyOps remediation is deliberately gated:

```text
DETECT → INVESTIGATE → DIAGNOSE → RECOMMEND → DRY RUN → APPROVE/REJECT → EXECUTE → VERIFY → AUDIT
```

Every remediation record includes incident ID, remediation ID, proposed action, target resource, reason, evidence, risk level, expected outcome, created timestamp, operator, approval status, execution status, verification status, and an audit record.

Supported safe remediation actions are limited to Deployment-scoped operations:

- `restart_workload` / `rollout_restart`: patch the Deployment Pod template annotation to trigger a rollout.
- `scale_deployment`: update `deployments/scale` within caller-provided bounds.
- `rollback_deployment`: roll back a Deployment to an explicit previous revision.

Unsupported unsafe operations are rejected, including arbitrary deletes, Secret modification, RBAC changes, NetworkPolicy changes, and cluster-wide configuration changes.

### Remediation API

All mutating remediation endpoints require `X-SkyOps-Operator` so the audit trail records the human operator.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/remediations` | Create or idempotently return a remediation proposal. |
| `GET` | `/api/remediations` | List remediation proposals. |
| `GET` | `/api/remediations/{id}` | Retrieve one remediation proposal. |
| `POST` | `/api/remediations/{id}/dry-run` | Record the exact planned Kubernetes change before approval. |
| `POST` | `/api/remediations/{id}/approve` | Approve a remediation for execution. |
| `POST` | `/api/remediations/{id}/reject` | Reject a remediation; rejected remediations cannot be approved later. |
| `POST` | `/api/remediations/{id}/execute` | Execute only after dry run and approval; duplicate successful execution is idempotent. |
| `POST` | `/api/remediations/{id}/rollback` | Roll back a successfully executed remediation through the configured executor. |

Execution and verification are separate statuses. SkyOps does not mark an incident recovered simply because a mutation succeeded; verification must also succeed. The default server executor is a safe no-op that records failure instead of mutating a cluster until a real Kubernetes executor is explicitly configured.
