from __future__ import annotations

import json
import tempfile
import threading
from pathlib import Path
from urllib import error, request

from skyops.investigation import InvestigationEngine
from skyops.agent import load_snapshot
from skyops.server import make_server

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class FakeExecutor:
    def __init__(self, execute_ok=True, verify_ok=True, rollback_ok=True):
        self.execute_ok = execute_ok
        self.verify_ok = verify_ok
        self.rollback_ok = rollback_ok
        self.execute_calls = 0
        self.rollback_calls = 0

    def execute(self, remediation):
        self.execute_calls += 1
        return {"ok": self.execute_ok, "changed": self.execute_ok, "message": "execute called", "call": self.execute_calls}

    def verify(self, remediation):
        return {"ok": self.verify_ok, "message": "deployment available replicas verified" if self.verify_ok else "deployment did not recover"}

    def rollback(self, remediation):
        self.rollback_calls += 1
        return {"ok": self.rollback_ok, "changed": self.rollback_ok, "message": "rollback called", "call": self.rollback_calls}


class RunningServer:
    def __init__(self, executor):
        self.tmp = tempfile.NamedTemporaryFile()
        self.server = make_server("127.0.0.1", 0, self.tmp.name, executor=executor)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.close()


def post_json(base_url, path, payload=None, operator="alice"):
    headers = {"Content-Type": "application/json"}
    if operator is not None:
        headers["X-SkyOps-Operator"] = operator
    req = request.Request(f"{base_url}{path}", data=json.dumps(payload or {}).encode(), headers=headers, method="POST")
    with request.urlopen(req, timeout=5) as response:
        return response.status, json.loads(response.read())


def post_json_error(base_url, path, payload=None, operator="alice"):
    try:
        post_json(base_url, path, payload, operator)
    except error.HTTPError as exc:
        return exc.code, json.loads(exc.read())
    raise AssertionError("request unexpectedly succeeded")


def sample_incident():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    return next(item for item in InvestigationEngine().investigate(snapshot) if item.incident_class == "ImagePullFailure").to_dict()


def remediation_payload(action="rollout_restart", parameters=None):
    incident = sample_incident()
    return {
        "incident_id": incident["incident_id"],
        "proposed_action": action,
        "target_resource": {"kind": "Deployment", "namespace": "shop", "name": "api"},
        "reason": "Restart workload after operator verifies image fix is available.",
        "evidence": incident["evidence"],
        "risk_level": "MEDIUM",
        "expected_outcome": "Deployment rolls out healthy replacement pods and the incident clears.",
        "parameters": parameters or {},
    }


def create_remediation(base_url, payload=None):
    status, body = post_json(base_url, "/api/remediations", payload or remediation_payload())
    assert status == 201
    return body


def test_dry_run_records_exact_change_plan_and_audit_trail():
    with RunningServer(FakeExecutor()) as server:
        rem = create_remediation(server.base_url)
        status, dry = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
    assert status == 200
    assert dry["execution_status"] == "DRY_RUN_COMPLETE"
    assert dry["dry_run_plan"]["operation"] == "patch deployment pod-template annotation to trigger a rollout restart"
    assert dry["dry_run_plan"]["target"] == {"kind": "Deployment", "namespace": "shop", "name": "api"}
    assert any(event["action"] == "dry_run" for event in dry["audit_record"])


def test_approval_then_execution_verifies_recovery():
    executor = FakeExecutor(execute_ok=True, verify_ok=True)
    with RunningServer(executor) as server:
        rem = create_remediation(server.base_url)
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        _, approved = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve", operator="sre")
        status, executed = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute", operator="sre")
    assert approved["approval_status"] == "APPROVED"
    assert status == 200
    assert executed["execution_status"] == "SUCCEEDED"
    assert executed["verification_status"] == "SUCCEEDED"
    assert executor.execute_calls == 1
    assert any(event["action"] == "executed" for event in executed["audit_record"])
    assert any(event["action"] == "verified" for event in executed["audit_record"])


def test_rejection_blocks_later_approval():
    with RunningServer(FakeExecutor()) as server:
        rem = create_remediation(server.base_url)
        _, rejected = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/reject", operator="sre")
        code, body = post_json_error(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve", operator="sre")
    assert rejected["approval_status"] == "REJECTED"
    assert code == 409
    assert "cannot be approved" in body["error"]


def test_execution_requires_operator_approval_and_dry_run():
    with RunningServer(FakeExecutor()) as server:
        rem = create_remediation(server.base_url)
        code, body = post_json_error(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute", operator="sre")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve", operator="sre")
        code2, body2 = post_json_error(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute", operator="sre")
    assert code == 409
    assert "approved" in body["error"]
    assert code2 == 409
    assert "dry run" in body2["error"]


def test_unauthorized_execution_is_rejected():
    with RunningServer(FakeExecutor()) as server:
        rem = create_remediation(server.base_url)
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve")
        code, body = post_json_error(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute", operator=None)
    assert code == 401
    assert "X-SkyOps-Operator" in body["error"]


def test_duplicate_execution_is_idempotent():
    executor = FakeExecutor()
    with RunningServer(executor) as server:
        rem = create_remediation(server.base_url)
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute")
        status, duplicate = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute")
    assert status == 200
    assert duplicate["execution_status"] == "SUCCEEDED"
    assert executor.execute_calls == 1


def test_failed_execution_records_failure_and_does_not_verify_success():
    executor = FakeExecutor(execute_ok=False)
    with RunningServer(executor) as server:
        rem = create_remediation(server.base_url)
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve")
        _, executed = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute")
    assert executed["execution_status"] == "FAILED"
    assert executed["verification_status"] == "FAILED"
    assert any(event["action"] == "execution_failed" for event in executed["audit_record"])


def test_failed_verification_does_not_claim_recovery():
    executor = FakeExecutor(execute_ok=True, verify_ok=False)
    with RunningServer(executor) as server:
        rem = create_remediation(server.base_url)
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve")
        _, executed = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute")
    assert executed["execution_status"] == "SUCCEEDED"
    assert executed["verification_status"] == "FAILED"
    assert executed["verification_result"]["message"] == "deployment did not recover"


def test_rollback_after_success_records_audit():
    executor = FakeExecutor(rollback_ok=True)
    with RunningServer(executor) as server:
        rem = create_remediation(server.base_url, remediation_payload("rollback_deployment", {"revision": "3"}))
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/dry-run")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/approve")
        post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/execute")
        _, rolled_back = post_json(server.base_url, f"/api/remediations/{rem['remediation_id']}/rollback")
    assert rolled_back["execution_status"] == "ROLLED_BACK"
    assert executor.rollback_calls == 1
    assert any(event["action"] == "rollback" for event in rolled_back["audit_record"])


def test_unsafe_or_out_of_bounds_remediation_is_rejected():
    with RunningServer(FakeExecutor()) as server:
        code, body = post_json_error(server.base_url, "/api/remediations", remediation_payload("delete_resource"))
        code2, body2 = post_json_error(server.base_url, "/api/remediations", remediation_payload("scale_deployment", {"replicas": 100, "min_replicas": 1, "max_replicas": 5}))
    assert code == 422
    assert "unsupported" in body["error"]
    assert code2 == 422
    assert "outside configured bounds" in body2["error"]


def test_get_remediations_lists_created_items():
    with RunningServer(FakeExecutor()) as server:
        rem = create_remediation(server.base_url)
        listed = json.loads(request.urlopen(f"{server.base_url}/api/remediations", timeout=5).read())["remediations"]
        fetched = json.loads(request.urlopen(f"{server.base_url}/api/remediations/{rem['remediation_id']}", timeout=5).read())
    assert any(item["remediation_id"] == rem["remediation_id"] for item in listed)
    assert fetched["remediation_id"] == rem["remediation_id"]


def test_operator_ui_describes_safe_remediation_flow():
    with RunningServer(FakeExecutor()) as server:
        html = request.urlopen(f"{server.base_url}/", timeout=5).read().decode()
    assert "Problem" in html
    assert "Diagnosis" in html
    assert "Recommended fix" in html
    assert "Requires approval" in html
    assert "Dry run" in html
    assert "Execution is idempotent" in html
    assert "does not automatically mean the incident recovered" in html
