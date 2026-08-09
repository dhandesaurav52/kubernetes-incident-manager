#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="${SKYOPS_NAMESPACE:-skyops}"
DEMO_NAMESPACE="${SKYOPS_DEMO_NAMESPACE:-skyops-acceptance}"
SERVER_URL="${SKYOPS_SERVER_URL:-}"
TOKEN="${SKYOPS_AGENT_TOKEN:-}"
CLUSTER_NAME="${SKYOPS_CLUSTER_NAME:-acceptance-cluster}"

fail() { echo "FAIL: $*" >&2; exit 1; }
not_implemented() { echo "NOT IMPLEMENTED: $*" >&2; exit 2; }
info() { echo "==> $*"; }

command -v kubectl >/dev/null 2>&1 || fail "kubectl is required"
command -v python >/dev/null 2>&1 || fail "python is required"
[ -n "$SERVER_URL" ] || fail "SKYOPS_SERVER_URL is required"
[ -n "$TOKEN" ] || fail "SKYOPS_AGENT_TOKEN is required"

cleanup() {
  kubectl delete namespace "$DEMO_NAMESPACE" --ignore-not-found >/dev/null 2>&1 || true
}
trap cleanup EXIT

info "1. Install SkyOps agent resources"
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" create secret generic skyops-agent-auth --from-literal=SKYOPS_AGENT_TOKEN="$TOKEN" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" create configmap skyops-agent-config \
  --from-literal=SKYOPS_CLUSTER_NAME="$CLUSTER_NAME" \
  --from-literal=SKYOPS_SERVER_URL="$SERVER_URL" \
  --from-literal=SKYOPS_LOG_LEVEL=info \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -k deploy/kubernetes/agent

info "2. Wait for server readiness"
python - <<'PY'
import json, os, sys, time
from urllib.request import urlopen
base=os.environ['SKYOPS_SERVER_URL'].rstrip('/')
for _ in range(60):
    try:
        payload=json.load(urlopen(base + '/readyz', timeout=5))
        if payload.get('status') == 'ready':
            sys.exit(0)
    except Exception:
        pass
    time.sleep(5)
sys.exit('server did not become ready')
PY

info "3. Wait for agent readiness"
kubectl -n "$NAMESPACE" rollout status deployment/skyops-agent --timeout=180s
kubectl -n "$NAMESPACE" wait --for=condition=Ready pod -l app.kubernetes.io/name=skyops-agent --timeout=180s

info "4. Verify agent registration"
registration_status=$(python - <<'PY'
import json, os
from urllib.request import Request, urlopen
base=os.environ['SKYOPS_SERVER_URL'].rstrip('/')
token=os.environ['SKYOPS_AGENT_TOKEN']
try:
    req=Request(base + '/api/clusters', headers={'Authorization': 'Bearer ' + token})
    print(urlopen(req, timeout=5).status)
except Exception as exc:
    print(type(exc).__name__)
PY
)
if [ "$registration_status" != "200" ]; then
  not_implemented "cluster registration API is not implemented or not reachable; got ${registration_status}"
fi

info "5. Create deliberately broken workload"
kubectl create namespace "$DEMO_NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$DEMO_NAMESPACE" create deployment skyops-test-broken --image=nginx:does-not-exist --dry-run=client -o yaml | kubectl apply -f -

info "6. Verify Kubernetes reaches ErrImagePull/ImagePullBackOff"
reason=""
for _ in $(seq 1 60); do
  reason=$(kubectl -n "$DEMO_NAMESPACE" get pods -l app=skyops-test-broken -o jsonpath='{.items[0].status.containerStatuses[0].state.waiting.reason}' 2>/dev/null || true)
  if [ "$reason" = "ErrImagePull" ] || [ "$reason" = "ImagePullBackOff" ]; then
    break
  fi
  sleep 5
done
[ "$reason" = "ErrImagePull" ] || [ "$reason" = "ImagePullBackOff" ] || fail "workload did not reach image pull failure; last reason=${reason:-none}"

info "7-20. Verify SkyOps detection through resolution"
not_implemented "live Kubernetes collector, cluster registration, remediation executor, and recovery synchronization are required before full acceptance can pass"
