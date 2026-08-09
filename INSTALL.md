# SkyOps Installation Guide

SkyOps v0.1.0 provides a supported static Kubernetes installer for the SkyOps Agent. The server and UI can run as the lightweight Python service in this repository for demos and development; a production server deployment is not yet provided.

## Prerequisites

- Kubernetes 1.27 or newer is the intended support target for v0.1.0 manifests.
- `kubectl` with permission to create Namespace, ServiceAccount, ClusterRole, ClusterRoleBinding, ConfigMap, Secret, and Deployment resources.
- A reachable SkyOps Server URL.
- An agent token generated for that server.

## Install agent

```bash
export SKYOPS_CLUSTER_NAME='demo-cluster'
export SKYOPS_SERVER_URL='https://skyops.example.com'
export SKYOPS_AGENT_TOKEN='<token-issued-by-skyops-server>'

kubectl create namespace skyops --dry-run=client -o yaml | kubectl apply -f -
kubectl -n skyops create secret generic skyops-agent-auth \
  --from-literal=SKYOPS_AGENT_TOKEN="${SKYOPS_AGENT_TOKEN}" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n skyops create configmap skyops-agent-config \
  --from-literal=SKYOPS_CLUSTER_NAME="${SKYOPS_CLUSTER_NAME}" \
  --from-literal=SKYOPS_SERVER_URL="${SKYOPS_SERVER_URL}" \
  --from-literal=SKYOPS_LOG_LEVEL='info' \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -k deploy/kubernetes/agent
```

## Upgrade

Update image tags through Kustomize and re-apply:

```bash
kubectl apply -k deploy/kubernetes/agent
```

The Kustomize bundle does not overwrite the cluster-specific Secret or ConfigMap.

## Uninstall

```bash
kubectl delete -k deploy/kubernetes/agent
kubectl -n skyops delete secret skyops-agent-auth --ignore-not-found
kubectl delete namespace skyops --ignore-not-found
```

## Validation

```bash
./scripts/validate-install.sh
```

If a real Kubernetes cluster is available, run the smoke test:

```bash
./scripts/smoke-test.sh
```
