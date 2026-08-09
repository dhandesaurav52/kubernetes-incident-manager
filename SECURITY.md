# SkyOps Security Guide

## Authentication

- Incident ingestion supports bearer-token authentication. The server CLI requires `SKYOPS_AGENT_TOKEN` unless `--allow-unauthenticated-agent` is explicitly used for local development.
- The agent sends `Authorization: Bearer <token>` when `SKYOPS_AGENT_TOKEN` is configured.
- Mutating remediation endpoints require `X-SkyOps-Operator` so audit records identify the human operator.

## Secrets and sensitive data

- Do not commit real credentials.
- Kubernetes Secret values are never collected by the investigation engine.
- ConfigMap and Secret references are recorded by metadata only.
- Log excerpts redact lines containing sensitive keywords such as secret, token, password, credential, and API key.

## CORS and exposed endpoints

The server does not emit permissive CORS headers by default. Expose it through a trusted ingress/proxy that enforces TLS, identity, and authorization.

## RBAC

The Kubernetes installer grants read-only incident-observation permissions and narrow Deployment remediation permissions. It does not grant cluster-admin, Secret access, RBAC mutation, NetworkPolicy mutation, arbitrary deletes, or cluster-wide configuration mutation.

## Current risks before production

- Full user authentication/authorization for the UI/API is not implemented.
- No TLS termination is built into the Python server.
- SQLite is suitable for demos/dev, not HA production.
- A real Kubernetes executor and collector need additional security review.
