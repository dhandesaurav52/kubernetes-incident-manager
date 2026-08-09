from __future__ import annotations

import argparse
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

UI_PATH = Path(__file__).resolve().parents[1] / "web" / "index.html"

from .models import IncidentState, utc_now
from .remediation import (
    ApprovalStatus,
    ExecutionStatus,
    NoopSafeExecutor,
    RemediationExecutor,
    VerificationStatus,
    audit_event,
    build_dry_run_plan,
    remediation_id_for,
    validate_target,
)

REQUIRED_FIELDS = {
    "incident_id", "fingerprint", "incident_class", "severity", "state", "current_state",
    "probable_root_cause", "evidence", "confidence", "affected_resources", "recommended_next_action",
    "first_detected_at", "last_observed_at", "occurrence_count",
}

STATE_ORDER = [state.value for state in IncidentState]


def init_db(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS incidents (
            fingerprint TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL,
            incident_class TEXT NOT NULL,
            severity TEXT NOT NULL,
            state TEXT NOT NULL,
            current_state TEXT NOT NULL,
            probable_root_cause TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            confidence TEXT NOT NULL,
            affected_resources_json TEXT NOT NULL,
            recommended_next_action TEXT NOT NULL,
            first_detected_at TEXT NOT NULL,
            last_observed_at TEXT NOT NULL,
            occurrence_count INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS remediations (
            remediation_id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL,
            proposed_action TEXT NOT NULL,
            target_resource_json TEXT NOT NULL,
            reason TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            expected_outcome TEXT NOT NULL,
            created_at TEXT NOT NULL,
            operator TEXT,
            approval_status TEXT NOT NULL,
            execution_status TEXT NOT NULL,
            verification_status TEXT NOT NULL,
            audit_record_json TEXT NOT NULL,
            parameters_json TEXT NOT NULL,
            dry_run_plan_json TEXT,
            execution_result_json TEXT,
            verification_result_json TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def validate_incident(payload: dict[str, Any]) -> tuple[bool, str]:
    missing = sorted(REQUIRED_FIELDS - payload.keys())
    if missing:
        return False, f"missing required fields: {', '.join(missing)}"
    if payload["state"] not in STATE_ORDER:
        return False, "invalid state"
    if not isinstance(payload["evidence"], list) or not payload["evidence"]:
        return False, "evidence must be a non-empty list"
    if not isinstance(payload["affected_resources"], list) or not payload["affected_resources"]:
        return False, "affected_resources must be a non-empty list"
    if int(payload.get("occurrence_count") or 0) < 1:
        return False, "occurrence_count must be positive"
    return True, "ok"


def state_rank(state: str) -> int:
    return STATE_ORDER.index(state) if state in STATE_ORDER else -1


def upsert_incident(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    existing = conn.execute("SELECT * FROM incidents WHERE fingerprint = ?", (payload["fingerprint"],)).fetchone()
    if existing:
        occurrence_count = int(existing["occurrence_count"]) + int(payload.get("occurrence_count") or 1)
        next_state = payload["state"] if state_rank(payload["state"]) >= state_rank(existing["state"]) else existing["state"]
        conn.execute(
            """
            UPDATE incidents
            SET incident_class=?, severity=?, state=?, current_state=?, probable_root_cause=?, evidence_json=?,
                confidence=?, affected_resources_json=?, recommended_next_action=?, last_observed_at=?,
                occurrence_count=?, updated_at=?
            WHERE fingerprint=?
            """,
            (
                payload["incident_class"], payload["severity"], next_state, payload["current_state"],
                payload["probable_root_cause"], json.dumps(payload["evidence"], sort_keys=True), payload["confidence"],
                json.dumps(payload["affected_resources"], sort_keys=True), payload["recommended_next_action"],
                payload["last_observed_at"], occurrence_count, now, payload["fingerprint"],
            ),
        )
    else:
        occurrence_count = int(payload.get("occurrence_count") or 1)
        conn.execute(
            """
            INSERT INTO incidents (fingerprint, incident_id, incident_class, severity, state, current_state,
                probable_root_cause, evidence_json, confidence, affected_resources_json, recommended_next_action,
                first_detected_at, last_observed_at, occurrence_count, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["fingerprint"], payload["incident_id"], payload["incident_class"], payload["severity"],
                payload["state"], payload["current_state"], payload["probable_root_cause"],
                json.dumps(payload["evidence"], sort_keys=True), payload["confidence"],
                json.dumps(payload["affected_resources"], sort_keys=True), payload["recommended_next_action"],
                payload["first_detected_at"], payload["last_observed_at"], occurrence_count, now, now,
            ),
        )
    conn.commit()
    return get_incident(conn, payload["fingerprint"])


def row_to_incident(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "incident_id": row["incident_id"],
        "fingerprint": row["fingerprint"],
        "incident_class": row["incident_class"],
        "severity": row["severity"],
        "state": row["state"],
        "current_state": row["current_state"],
        "probable_root_cause": row["probable_root_cause"],
        "evidence": json.loads(row["evidence_json"]),
        "confidence": row["confidence"],
        "affected_resources": json.loads(row["affected_resources_json"]),
        "recommended_next_action": row["recommended_next_action"],
        "first_detected_at": row["first_detected_at"],
        "last_observed_at": row["last_observed_at"],
        "occurrence_count": row["occurrence_count"],
    }


def get_incident(conn: sqlite3.Connection, fingerprint: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM incidents WHERE fingerprint = ?", (fingerprint,)).fetchone()
    if not row:
        raise KeyError(fingerprint)
    return row_to_incident(row)


def list_incidents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM incidents ORDER BY updated_at DESC").fetchall()
    return [row_to_incident(row) for row in rows]


def _json_or_none(value: str | None) -> Any:
    return json.loads(value) if value else None


def remediation_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "remediation_id": row["remediation_id"],
        "incident_id": row["incident_id"],
        "proposed_action": row["proposed_action"],
        "target_resource": json.loads(row["target_resource_json"]),
        "reason": row["reason"],
        "evidence": json.loads(row["evidence_json"]),
        "risk_level": row["risk_level"],
        "expected_outcome": row["expected_outcome"],
        "created_at": row["created_at"],
        "operator": row["operator"],
        "approval_status": row["approval_status"],
        "execution_status": row["execution_status"],
        "verification_status": row["verification_status"],
        "audit_record": json.loads(row["audit_record_json"]),
        "parameters": json.loads(row["parameters_json"]),
        "dry_run_plan": _json_or_none(row["dry_run_plan_json"]),
        "execution_result": _json_or_none(row["execution_result_json"]),
        "verification_result": _json_or_none(row["verification_result_json"]),
    }


def get_remediation(conn: sqlite3.Connection, remediation_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM remediations WHERE remediation_id = ?", (remediation_id,)).fetchone()
    if not row:
        raise KeyError(remediation_id)
    return remediation_row_to_dict(row)


def list_remediations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM remediations ORDER BY updated_at DESC").fetchall()
    return [remediation_row_to_dict(row) for row in rows]


def create_remediation(conn: sqlite3.Connection, payload: dict[str, Any], operator: str | None) -> tuple[int, dict[str, Any]]:
    required = {"incident_id", "proposed_action", "target_resource", "reason", "evidence", "risk_level", "expected_outcome"}
    missing = sorted(required - payload.keys())
    if missing:
        return 422, {"error": f"missing required fields: {', '.join(missing)}"}
    parameters = payload.get("parameters") or {}
    ok, message = validate_target(payload["proposed_action"], payload["target_resource"], parameters)
    if not ok:
        return 422, {"error": message}
    remediation_id = payload.get("remediation_id") or remediation_id_for(payload["incident_id"], payload["proposed_action"], payload["target_resource"])
    existing = conn.execute("SELECT * FROM remediations WHERE remediation_id = ?", (remediation_id,)).fetchone()
    if existing:
        return 200, remediation_row_to_dict(existing)
    now = utc_now()
    audit = [audit_event("created", operator, "Remediation proposed and awaiting approval.", {"risk_level": payload["risk_level"]})]
    conn.execute(
        """
        INSERT INTO remediations (remediation_id, incident_id, proposed_action, target_resource_json, reason,
            evidence_json, risk_level, expected_outcome, created_at, operator, approval_status, execution_status,
            verification_status, audit_record_json, parameters_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            remediation_id, payload["incident_id"], payload["proposed_action"], json.dumps(payload["target_resource"], sort_keys=True),
            payload["reason"], json.dumps(payload["evidence"], sort_keys=True), payload["risk_level"], payload["expected_outcome"],
            now, operator, ApprovalStatus.PENDING.value, ExecutionStatus.NOT_STARTED.value, VerificationStatus.NOT_STARTED.value,
            json.dumps(audit, sort_keys=True), json.dumps(parameters, sort_keys=True), now,
        ),
    )
    conn.commit()
    return 201, get_remediation(conn, remediation_id)


def update_remediation(conn: sqlite3.Connection, remediation: dict[str, Any]) -> dict[str, Any]:
    conn.execute(
        """
        UPDATE remediations
        SET approval_status=?, execution_status=?, verification_status=?, audit_record_json=?, dry_run_plan_json=?,
            execution_result_json=?, verification_result_json=?, operator=?, updated_at=?
        WHERE remediation_id=?
        """,
        (
            remediation["approval_status"], remediation["execution_status"], remediation["verification_status"],
            json.dumps(remediation["audit_record"], sort_keys=True),
            json.dumps(remediation["dry_run_plan"], sort_keys=True) if remediation.get("dry_run_plan") else None,
            json.dumps(remediation["execution_result"], sort_keys=True) if remediation.get("execution_result") else None,
            json.dumps(remediation["verification_result"], sort_keys=True) if remediation.get("verification_result") else None,
            remediation.get("operator"), utc_now(), remediation["remediation_id"],
        ),
    )
    conn.commit()
    return get_remediation(conn, remediation["remediation_id"])


def require_operator(headers) -> tuple[bool, str | None, dict[str, str] | None]:
    operator = headers.get("X-SkyOps-Operator")
    if not operator:
        return False, None, {"error": "X-SkyOps-Operator header is required"}
    return True, operator, None


class SkyOpsHandler(BaseHTTPRequestHandler):
    conn: sqlite3.Connection
    executor: RemediationExecutor
    agent_token: str | None

    def log_message(self, format: str, *args: Any) -> None:
        # Avoid logging Authorization headers or request bodies; keep default access logs quiet for tests/embeds.
        return

    def _authorized_agent(self) -> bool:
        if not self.agent_token:
            return True
        return self.headers.get("Authorization") == f"Bearer {self.agent_token}"

    def _json(self, status: int, body: dict[str, Any] | list[dict[str, Any]]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/healthz":
            self._json(200, {"status": "ok", "process": "healthy"})
            return
        if path == "/readyz":
            try:
                self.conn.execute("SELECT 1").fetchone()
            except sqlite3.Error as exc:
                self._json(503, {"status": "not_ready", "database": "unavailable", "error": str(exc)})
                return
            self._json(200, {"status": "ready", "database": "ok"})
            return
        if path == "/status":
            try:
                self.conn.execute("SELECT 1").fetchone()
                database = "ok"
            except sqlite3.Error:
                database = "unavailable"
            self._json(200, {"process": "healthy", "database": database, "agent_authentication": "required" if self.agent_token else "disabled"})
            return
        if path == "/":
            data = UI_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/incidents":
            self._json(200, {"incidents": list_incidents(self.conn)})
            return
        if path in {"/api/remediations", "/remediations"}:
            self._json(200, {"remediations": list_remediations(self.conn)})
            return
        if path.startswith("/api/remediations/") or path.startswith("/remediations/"):
            remediation_id = path.rstrip("/").split("/")[-1]
            try:
                self._json(200, get_remediation(self.conn, remediation_id))
            except KeyError:
                self._json(404, {"error": "remediation not found"})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return
        if path == "/api/incidents":
            if not self._authorized_agent():
                self._json(401, {"error": "invalid agent token"})
                return
            ok, message = validate_incident(payload)
            if not ok:
                self._json(422, {"error": message})
                return
            incident = upsert_incident(self.conn, payload)
            self._json(200, incident)
            return
        if path in {"/api/remediations", "/remediations"}:
            ok, operator, err = require_operator(self.headers)
            if not ok:
                self._json(401, err)
                return
            status, body = create_remediation(self.conn, payload, operator)
            self._json(status, body)
            return
        if path.startswith("/api/remediations/") or path.startswith("/remediations/"):
            self._handle_remediation_action(path)
            return
        self._json(404, {"error": "not found"})

    def _handle_remediation_action(self, path: str) -> None:
        parts = path.rstrip("/").split("/")
        if len(parts) < 4:
            self._json(404, {"error": "not found"})
            return
        action = parts[-1]
        remediation_id = parts[-2]
        ok, operator, err = require_operator(self.headers)
        if not ok:
            self._json(401, err)
            return
        try:
            remediation = get_remediation(self.conn, remediation_id)
        except KeyError:
            self._json(404, {"error": "remediation not found"})
            return
        remediation["operator"] = operator
        if action == "dry-run":
            if remediation.get("dry_run_plan"):
                self._json(200, remediation)
                return
            remediation["dry_run_plan"] = build_dry_run_plan(remediation)
            remediation["execution_status"] = ExecutionStatus.DRY_RUN_COMPLETE.value
            remediation["audit_record"].append(audit_event("dry_run", operator, "Dry run completed.", remediation["dry_run_plan"]))
            self._json(200, update_remediation(self.conn, remediation))
            return
        if action == "approve":
            if remediation["approval_status"] == ApprovalStatus.REJECTED.value:
                self._json(409, {"error": "rejected remediation cannot be approved"})
                return
            remediation["approval_status"] = ApprovalStatus.APPROVED.value
            remediation["audit_record"].append(audit_event("approved", operator, "Remediation approved for execution."))
            self._json(200, update_remediation(self.conn, remediation))
            return
        if action == "reject":
            if remediation["execution_status"] in {ExecutionStatus.SUCCEEDED.value, ExecutionStatus.EXECUTING.value}:
                self._json(409, {"error": "executed remediation cannot be rejected"})
                return
            remediation["approval_status"] = ApprovalStatus.REJECTED.value
            remediation["audit_record"].append(audit_event("rejected", operator, "Remediation rejected."))
            self._json(200, update_remediation(self.conn, remediation))
            return
        if action == "execute":
            if remediation["approval_status"] != ApprovalStatus.APPROVED.value:
                self._json(409, {"error": "remediation must be approved before execution"})
                return
            if not remediation.get("dry_run_plan"):
                self._json(409, {"error": "dry run must complete before execution"})
                return
            if remediation["execution_status"] == ExecutionStatus.SUCCEEDED.value:
                self._json(200, remediation)
                return
            result = self.executor.execute(remediation)
            remediation["execution_result"] = result
            if result.get("ok"):
                verification = self.executor.verify(remediation)
                remediation["verification_result"] = verification
                remediation["execution_status"] = ExecutionStatus.SUCCEEDED.value
                remediation["verification_status"] = VerificationStatus.SUCCEEDED.value if verification.get("ok") else VerificationStatus.FAILED.value
                remediation["audit_record"].append(audit_event("executed", operator, "Remediation executed.", result))
                remediation["audit_record"].append(audit_event("verified", operator, "Recovery verification completed.", verification))
            else:
                remediation["execution_status"] = ExecutionStatus.FAILED.value
                remediation["verification_status"] = VerificationStatus.FAILED.value
                remediation["audit_record"].append(audit_event("execution_failed", operator, "Remediation execution failed.", result))
            self._json(200, update_remediation(self.conn, remediation))
            return
        if action == "rollback":
            if remediation["execution_status"] != ExecutionStatus.SUCCEEDED.value:
                self._json(409, {"error": "only successfully executed remediations can be rolled back"})
                return
            result = self.executor.rollback(remediation)
            remediation["execution_result"] = result
            remediation["execution_status"] = ExecutionStatus.ROLLED_BACK.value if result.get("ok") else ExecutionStatus.FAILED.value
            remediation["audit_record"].append(audit_event("rollback", operator, "Rollback requested.", result))
            self._json(200, update_remediation(self.conn, remediation))
            return
        self._json(404, {"error": "not found"})


def make_server(host: str, port: int, db_path: str | Path, executor: RemediationExecutor | None = None, agent_token: str | None = None) -> ThreadingHTTPServer:
    conn = init_db(db_path)
    class Handler(SkyOpsHandler):
        pass
    Handler.conn = conn
    Handler.executor = executor or NoopSafeExecutor()
    Handler.agent_token = agent_token
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the SkyOps incident API server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=8080, type=int)
    parser.add_argument("--db", default="skyops.db")
    parser.add_argument("--agent-token", default=os.environ.get("SKYOPS_AGENT_TOKEN"))
    parser.add_argument("--allow-unauthenticated-agent", action="store_true", help="development only: allow incident ingestion without a bearer token")
    args = parser.parse_args()
    if not args.agent_token and not args.allow_unauthenticated_agent:
        raise SystemExit("SKYOPS_AGENT_TOKEN is required unless --allow-unauthenticated-agent is set for local development")
    server = make_server(args.host, args.port, args.db, agent_token=args.agent_token)
    print(f"SkyOps server listening on {args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
