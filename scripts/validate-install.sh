#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="${SKYOPS_NAMESPACE:-skyops}"
DEPLOYMENT="${SKYOPS_AGENT_DEPLOYMENT:-skyops-agent}"
SERVICE_ACCOUNT="${SKYOPS_AGENT_SERVICE_ACCOUNT:-skyops-agent}"
SECRET="${SKYOPS_AGENT_SECRET:-skyops-agent-auth}"
CONFIGMAP="${SKYOPS_AGENT_CONFIGMAP:-skyops-agent-config}"
HEALTH_PATH="${SKYOPS_AGENT_HEALTH_PATH:-/healthz}"
REMOTE_PORT="${SKYOPS_AGENT_REMOTE_PORT:-8080}"

fail() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

command -v kubectl >/dev/null 2>&1 || fail "kubectl is required"

info "checking namespace ${NAMESPACE}"
kubectl get namespace "${NAMESPACE}" >/dev/null

info "checking required Secret and ConfigMap"
kubectl -n "${NAMESPACE}" get secret "${SECRET}" >/dev/null
kubectl -n "${NAMESPACE}" get configmap "${CONFIGMAP}" >/dev/null

SERVER_URL="$(kubectl -n "${NAMESPACE}" get configmap "${CONFIGMAP}" -o jsonpath='{.data.SKYOPS_SERVER_URL}')"
CLUSTER_NAME="$(kubectl -n "${NAMESPACE}" get configmap "${CONFIGMAP}" -o jsonpath='{.data.SKYOPS_CLUSTER_NAME}')"
[ -n "${SERVER_URL}" ] || fail "SKYOPS_SERVER_URL is empty"
[ -n "${CLUSTER_NAME}" ] || fail "SKYOPS_CLUSTER_NAME is empty"

info "checking deployment rollout"
kubectl -n "${NAMESPACE}" rollout status deployment/"${DEPLOYMENT}" --timeout=120s

info "checking pods are Ready"
kubectl -n "${NAMESPACE}" wait --for=condition=Ready pod -l app.kubernetes.io/name="${DEPLOYMENT}" --timeout=120s

info "checking RBAC permissions"
for resource in pods services events namespaces nodes deployments.apps replicasets.apps daemonsets.apps statefulsets.apps jobs.batch cronjobs.batch; do
  kubectl auth can-i list "${resource}" --as="system:serviceaccount:${NAMESPACE}:${SERVICE_ACCOUNT}" >/dev/null || fail "service account cannot list ${resource}"
done
if kubectl auth can-i get secrets --as="system:serviceaccount:${NAMESPACE}:${SERVICE_ACCOUNT}" | grep -qx 'yes'; then
  fail "service account can read secrets, which is not expected"
fi

info "checking Kubernetes API access from agent service account"
kubectl -n "${NAMESPACE}" run skyops-rbac-check --rm -i --restart=Never \
  --image=bitnami/kubectl:1.30 \
  --overrides="{\"spec\":{\"serviceAccountName\":\"${SERVICE_ACCOUNT}\"}}" \
  --command -- kubectl get pods -A >/dev/null

info "checking configured server connectivity from inside the cluster"
kubectl -n "${NAMESPACE}" run skyops-server-connectivity-check --rm -i --restart=Never \
  --image=curlimages/curl:8.8.0 \
  --command -- sh -c "curl --fail --silent --show-error --max-time 10 '${SERVER_URL%/}/healthz' >/dev/null"

info "checking agent health endpoint from inside the cluster"
AGENT_POD_IP="$(kubectl -n "${NAMESPACE}" get pod -l app.kubernetes.io/name="${DEPLOYMENT}" -o jsonpath='{.items[0].status.podIP}')"
[ -n "${AGENT_POD_IP}" ] || fail "could not determine agent pod IP"
kubectl -n "${NAMESPACE}" run skyops-agent-health-check --rm -i --restart=Never \
  --image=curlimages/curl:8.8.0 \
  --command -- sh -c "curl --fail --silent --show-error --max-time 10 'http://${AGENT_POD_IP}:${REMOTE_PORT}${HEALTH_PATH}' >/dev/null"

info "installation validation passed"
