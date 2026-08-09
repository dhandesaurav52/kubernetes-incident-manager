# SkyOps Agent Kubernetes Installer

This directory contains the supported static Kubernetes installer for the SkyOps Agent. `configmap.example.yaml` documents the required keys but is not applied by Kustomize because upgrades must not overwrite cluster-specific configuration.

It is intentionally not a Helm chart yet: the repository does not currently contain enough templated variation to justify Helm complexity. Use Kustomize, which is built into `kubectl`, for repeatable installs and upgrades.

## Architecture modes

### Local development

Local development is for contributors who are iterating on images. It may use locally built images and local clusters, but those steps are development-only and are not required for production installs.

### Self-hosted single cluster

Run the SkyOps Server in the same cluster and configure the agent with the in-cluster Service URL, for example `http://skyops-server.skyops.svc.cluster.local:8080`. The server Service must exist before the agent can register.

### Self-hosted central server + multiple agents

Run one SkyOps Server centrally and install this agent into each monitored cluster. Each cluster must set a unique `SKYOPS_CLUSTER_NAME` and the explicit `SKYOPS_SERVER_URL` for the central server.

## Required configuration

Create the authentication Secret before applying the installer:

```bash
kubectl create namespace skyops --dry-run=client -o yaml | kubectl apply -f -
kubectl -n skyops create secret generic skyops-agent-auth \
  --from-literal=SKYOPS_AGENT_TOKEN='<replace-with-token-issued-by-server>' \
  --dry-run=client -o yaml | kubectl apply -f -
```

Configure the server endpoint and cluster name without editing generated cluster resources:

```bash
kubectl -n skyops create configmap skyops-agent-config \
  --from-literal=SKYOPS_CLUSTER_NAME='<unique-cluster-name>' \
  --from-literal=SKYOPS_SERVER_URL='https://skyops.example.com' \
  --from-literal=SKYOPS_LOG_LEVEL='info' \
  --dry-run=client -o yaml | kubectl apply -f -
```

Then install or upgrade the agent. Re-running this command is safe and will not reset your Secret or ConfigMap values:

```bash
kubectl apply -k deploy/kubernetes/agent
```

## Uninstall

```bash
kubectl delete -k deploy/kubernetes/agent
kubectl -n skyops delete secret skyops-agent-auth --ignore-not-found
```

The namespace is part of the kustomization. If you store other resources in `skyops`, review them before deleting the namespace.

## Images

Production manifests reference `ghcr.io/skyops/skyops-agent:0.1.0` with `IfNotPresent`. Release builds should publish immutable semantic-version tags and may additionally publish a moving development tag. Do not use locally built images for production installs.

## RBAC

The agent is granted read-only `get`, `list`, and `watch` access to Kubernetes resources used for incident observation. It is also granted narrow Deployment mutation permissions for explicitly approved safe remediations: rollout restart/rollback via Deployment patch/update and bounded scaling via the `deployments/scale` subresource. It is not granted `cluster-admin`, wildcard permissions, arbitrary deletes, RBAC mutation, NetworkPolicy mutation, or Secret access.
