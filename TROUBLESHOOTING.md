# SkyOps Troubleshooting

## Agent Pod is not Ready

1. Check `kubectl -n skyops get pods`.
2. Check `kubectl -n skyops describe deployment skyops-agent`.
3. Verify `skyops-agent-config` has non-empty `SKYOPS_SERVER_URL` and `SKYOPS_CLUSTER_NAME`.
4. Verify `skyops-agent-auth` exists and contains `SKYOPS_AGENT_TOKEN`.
5. Run `./scripts/validate-install.sh`.

## Incidents are not appearing

- Confirm the server `/readyz` endpoint reports database connectivity.
- Confirm the agent can reach `SKYOPS_SERVER_URL` from inside the cluster.
- Confirm the server and agent use the same bearer token.
- Check the agent outbox; retained entries indicate sync failure rather than data loss.

## Remediation cannot execute

- Run dry run first.
- Approve with `X-SkyOps-Operator`.
- Confirm the action targets a Deployment and is one of the supported safe actions.
- Check the remediation audit record for failure details.

## Verification failed

A mutation can succeed while the workload remains broken. Inspect the remediation `verification_result` and the original incident evidence before retrying or rolling back.
