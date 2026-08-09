#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="${SKYOPS_NAMESPACE:-skyops}"
DEMO_NAMESPACE="${SKYOPS_DEMO_NAMESPACE:-skyops-demo}"
SERVER_URL="${SKYOPS_SERVER_URL:-}"
TOKEN="${SKYOPS_AGENT_TOKEN:-}"

fail() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

command -v kubectl >/dev/null 2>&1 || fail "kubectl is required for the real-cluster smoke test"
[ -n "$SERVER_URL" ] || fail "SKYOPS_SERVER_URL is required"
[ -n "$TOKEN" ] || fail "SKYOPS_AGENT_TOKEN is required"

info "installing SkyOps agent"
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" create secret generic skyops-agent-auth --from-literal=SKYOPS_AGENT_TOKEN="$TOKEN" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" create configmap skyops-agent-config \
  --from-literal=SKYOPS_CLUSTER_NAME="${SKYOPS_CLUSTER_NAME:-smoke-cluster}" \
  --from-literal=SKYOPS_SERVER_URL="$SERVER_URL" \
  --from-literal=SKYOPS_LOG_LEVEL=info \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -k deploy/kubernetes/agent
kubectl -n "$NAMESPACE" rollout status deployment/skyops-agent --timeout=180s

info "creating deliberately broken workload"
kubectl create namespace "$DEMO_NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$DEMO_NAMESPACE" create deployment skyops-broken-image --image=example.invalid/skyops/missing:v0 --dry-run=client -o yaml | kubectl apply -f -

info "waiting for ImagePullBackOff or ErrImagePull"
for _ in $(seq 1 60); do
  reason=$(kubectl -n "$DEMO_NAMESPACE" get pods -l app=skyops-broken-image -o jsonpath='{.items[0].status.containerStatuses[0].state.waiting.reason}' 2>/dev/null || true)
  if [ "$reason" = "ImagePullBackOff" ] || [ "$reason" = "ErrImagePull" ]; then
    echo "Detected broken workload state: $reason"
    break
  fi
  sleep 5
done
[ "${reason:-}" = "ImagePullBackOff" ] || [ "${reason:-}" = "ErrImagePull" ] || fail "broken workload did not enter image pull failure state"

info "checking server readiness and incident API"
python - <<'PY'
import json, os, sys, time
from urllib.request import Request, urlopen
base=os.environ['SKYOPS_SERVER_URL'].rstrip('/')
token=os.environ['SKYOPS_AGENT_TOKEN']
for _ in range(60):
    try:
        status=json.load(urlopen(base + '/readyz', timeout=5))
        if status.get('status') == 'ready':
            break
    except Exception:
        time.sleep(5)
else:
    sys.exit('server did not become ready')
req=Request(base + '/api/incidents', headers={'Authorization': 'Bearer ' + token})
print(json.dumps(json.load(urlopen(req, timeout=5)), indent=2))
PY

info "cleanup demo workload"
kubectl delete namespace "$DEMO_NAMESPACE" --ignore-not-found
info "smoke test completed; inspect incidents/remediations in SkyOps before uninstalling"
