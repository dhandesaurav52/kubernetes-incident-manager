from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol
import hashlib
import json

from .models import utc_now


class RemediationAction(str, Enum):
    RESTART_WORKLOAD = "restart_workload"
    ROLLOUT_RESTART = "rollout_restart"
    SCALE_DEPLOYMENT = "scale_deployment"
    ROLLBACK_DEPLOYMENT = "rollback_deployment"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ExecutionStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    DRY_RUN_COMPLETE = "DRY_RUN_COMPLETE"
    EXECUTING = "EXECUTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class VerificationStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


SAFE_ACTIONS = {action.value for action in RemediationAction}


@dataclass(frozen=True)
class TargetResource:
    kind: str
    namespace: str
    name: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "namespace": self.namespace, "name": self.name}


@dataclass(frozen=True)
class RemediationPlan:
    remediation_id: str
    incident_id: str
    proposed_action: str
    target_resource: TargetResource
    reason: str
    evidence: list[dict[str, Any]]
    risk_level: RiskLevel
    expected_outcome: str
    created_at: str
    operator: str | None
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    execution_status: ExecutionStatus = ExecutionStatus.NOT_STARTED
    verification_status: VerificationStatus = VerificationStatus.NOT_STARTED
    audit_record: list[dict[str, Any]] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    dry_run_plan: dict[str, Any] | None = None
    execution_result: dict[str, Any] | None = None
    verification_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "remediation_id": self.remediation_id,
            "incident_id": self.incident_id,
            "proposed_action": self.proposed_action,
            "target_resource": self.target_resource.to_dict(),
            "reason": self.reason,
            "evidence": self.evidence,
            "risk_level": self.risk_level.value,
            "expected_outcome": self.expected_outcome,
            "created_at": self.created_at,
            "operator": self.operator,
            "approval_status": self.approval_status.value,
            "execution_status": self.execution_status.value,
            "verification_status": self.verification_status.value,
            "audit_record": self.audit_record,
            "parameters": self.parameters,
            "dry_run_plan": self.dry_run_plan,
            "execution_result": self.execution_result,
            "verification_result": self.verification_result,
        }


def remediation_id_for(incident_id: str, action: str, target: dict[str, Any]) -> str:
    payload = json.dumps([incident_id, action, target], sort_keys=True, separators=(",", ":"))
    return "REM-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8].upper()


def audit_event(action: str, operator: str | None, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"timestamp": utc_now(), "action": action, "operator": operator, "message": message, "details": details or {}}


def validate_target(action: str, target: dict[str, Any], parameters: dict[str, Any]) -> tuple[bool, str]:
    if action not in SAFE_ACTIONS:
        return False, "unsupported remediation action"
    if target.get("kind") != "Deployment":
        return False, "only Deployment targets are supported for safe remediation actions"
    if not target.get("namespace") or not target.get("name"):
        return False, "target namespace and name are required"
    if action == RemediationAction.SCALE_DEPLOYMENT.value:
        replicas = parameters.get("replicas")
        min_replicas = int(parameters.get("min_replicas", 1))
        max_replicas = int(parameters.get("max_replicas", 10))
        if not isinstance(replicas, int):
            return False, "scale_deployment requires integer replicas"
        if replicas < min_replicas or replicas > max_replicas:
            return False, "requested replicas are outside configured bounds"
    if action == RemediationAction.ROLLBACK_DEPLOYMENT.value and not parameters.get("revision"):
        return False, "rollback_deployment requires a target revision"
    return True, "ok"


def build_dry_run_plan(remediation: dict[str, Any]) -> dict[str, Any]:
    action = remediation["proposed_action"]
    target = remediation["target_resource"]
    parameters = remediation.get("parameters") or {}
    base = {
        "will_change": True,
        "target": target,
        "safety": "Requires explicit approval before execution. Does not modify Secrets, RBAC, NetworkPolicies, or cluster-wide settings.",
    }
    if action in {RemediationAction.RESTART_WORKLOAD.value, RemediationAction.ROLLOUT_RESTART.value}:
        return base | {
            "operation": "patch deployment pod-template annotation to trigger a rollout restart",
            "patch": {"spec": {"template": {"metadata": {"annotations": {"skyops.io/restarted-at": "<execution timestamp>"}}}}},
            "expected_kubernetes_effect": "Deployment creates a new ReplicaSet and replaces Pods according to its rollout strategy.",
        }
    if action == RemediationAction.SCALE_DEPLOYMENT.value:
        return base | {
            "operation": "update deployment scale subresource within configured bounds",
            "replicas": parameters["replicas"],
            "bounds": {"min": int(parameters.get("min_replicas", 1)), "max": int(parameters.get("max_replicas", 10))},
            "expected_kubernetes_effect": "Deployment controller converges to the requested replica count.",
        }
    if action == RemediationAction.ROLLBACK_DEPLOYMENT.value:
        return base | {
            "operation": "roll back deployment to a previous revision",
            "revision": parameters["revision"],
            "expected_kubernetes_effect": "Deployment controller creates Pods from the selected previous ReplicaSet template.",
        }
    raise ValueError(f"unsupported action {action}")


class RemediationExecutor(Protocol):
    def execute(self, remediation: dict[str, Any]) -> dict[str, Any]:
        ...

    def rollback(self, remediation: dict[str, Any]) -> dict[str, Any]:
        ...

    def verify(self, remediation: dict[str, Any]) -> dict[str, Any]:
        ...


class NoopSafeExecutor:
    """Safe default executor: it never mutates a cluster unless a real executor is injected."""

    def execute(self, remediation: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "message": "no Kubernetes remediation executor is configured", "changed": False}

    def rollback(self, remediation: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "message": "no Kubernetes remediation executor is configured", "changed": False}

    def verify(self, remediation: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "message": "verification unavailable because no Kubernetes executor is configured"}
