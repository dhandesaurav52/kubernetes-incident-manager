from __future__ import annotations

import json
import tempfile
import threading
from pathlib import Path
from urllib import error, request

from skyops.agent import AgentPipeline, IncidentOutbox, load_snapshot
from skyops.investigation import InvestigationEngine
from skyops.models import IncidentState
from skyops.server import get_incident, init_db, make_server, upsert_incident, validate_incident

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def test_image_pull_incident_diagnosis_contains_kubernetes_evidence():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    incidents = InvestigationEngine().investigate(snapshot)
    image_incident = next(item for item in incidents if item.incident_class == "ImagePullFailure")

    payload = image_incident.to_dict()
    assert payload["state"] == "DIAGNOSED"
    assert payload["severity"] == "HIGH"
    assert payload["confidence"] == "HIGH"
    assert payload["probable_root_cause"] == "Container image cannot be pulled."
    assert payload["recommended_next_action"] == "Verify the image name/tag, registry availability, and image pull credentials."
    assert any(item["source"] == "pod.event" and "Failed to pull image" in item["message"] for item in payload["evidence"])
    assert any(item["source"] == "container.state" and item["attributes"]["image"] == "example/image:bad-tag" for item in payload["evidence"])
    assert any(resource["kind"] == "Deployment" and resource["name"] == "api" for resource in payload["affected_resources"])
    config_refs = next(item for item in payload["evidence"] if item["source"] == "configuration.references")
    assert {"kind": "Secret", "name": "registry-credentials"} in config_refs["attributes"]["references"]
    assert "super-secret" not in json.dumps(payload)


def test_crashloop_logs_are_redacted():
    snapshot = load_snapshot(FIXTURES / "crashloop_snapshot.json")
    incident = InvestigationEngine().investigate(snapshot)[0].to_dict()
    serialized = json.dumps(incident)
    assert incident["incident_class"] == "CrashLoopBackOff"
    assert "[redacted potentially sensitive log line]" in serialized
    assert "super-secret" not in serialized


def test_duplicate_event_is_deduplicated_by_fingerprint():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    snapshot["pods"].append(snapshot["pods"][0])
    incidents = InvestigationEngine().investigate(snapshot)
    image_pull_incidents = [item for item in incidents if item.incident_class == "ImagePullFailure"]
    assert len(image_pull_incidents) == 1


def test_malformed_payload_is_rejected():
    ok, message = validate_incident({"incident_id": "INC-0001"})
    assert not ok
    assert "missing required fields" in message


def test_server_persists_incident_and_merges_duplicate_occurrence_count():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    incident = next(item for item in InvestigationEngine().investigate(snapshot) if item.incident_class == "ImagePullFailure").to_dict()
    with tempfile.NamedTemporaryFile() as db:
        conn = init_db(db.name)
        first = upsert_incident(conn, incident)
        second = upsert_incident(conn, incident)
        stored = get_incident(conn, incident["fingerprint"])
    assert first["occurrence_count"] == 1
    assert second["occurrence_count"] == 2
    assert stored["incident_id"] == incident["incident_id"]


def test_state_transition_does_not_regress_and_resolution_is_stored():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    incident = next(item for item in InvestigationEngine().investigate(snapshot) if item.incident_class == "ImagePullFailure").to_dict()
    with tempfile.NamedTemporaryFile() as db:
        conn = init_db(db.name)
        upsert_incident(conn, incident)
        regressed = dict(incident, state=IncidentState.DETECTED.value)
        upsert_incident(conn, regressed)
        assert get_incident(conn, incident["fingerprint"])["state"] == IncidentState.DIAGNOSED.value
        resolved = dict(incident, state=IncidentState.RESOLVED.value, current_state="Pod image pull recovered.")
        upsert_incident(conn, resolved)
        assert get_incident(conn, incident["fingerprint"])["state"] == IncidentState.RESOLVED.value


def test_agent_outbox_retains_when_server_unavailable_then_flushes_after_recovery():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    with tempfile.TemporaryDirectory() as tmp:
        outbox_path = Path(tmp) / "outbox.jsonl"
        pipeline = AgentPipeline("http://127.0.0.1:9", outbox_path)
        result = pipeline.detect_and_sync(snapshot)
        assert result["sent"] == 0
        assert result["retained"] >= 1
        assert IncidentOutbox(outbox_path).load()

        db_path = Path(tmp) / "server.db"
        server = make_server("127.0.0.1", 0, db_path)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            recovered = AgentPipeline(f"http://{host}:{port}", outbox_path).flush_outbox()
            assert recovered["sent"] >= 1
            assert recovered["retained"] == 0
            body = request.urlopen(f"http://{host}:{port}/api/incidents", timeout=5).read()
            incidents = json.loads(body)["incidents"]
            assert any(item["incident_class"] == "ImagePullFailure" for item in incidents)
        finally:
            server.shutdown()
            server.server_close()


def test_http_server_rejects_malformed_payload():
    with tempfile.NamedTemporaryFile() as db:
        server = make_server("127.0.0.1", 0, db.name)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            req = request.Request(f"http://{host}:{port}/api/incidents", data=b'{"incident_id":"INC-1"}', headers={"Content-Type": "application/json"}, method="POST")
            try:
                request.urlopen(req, timeout=5)
            except error.HTTPError as exc:
                assert exc.code == 422
            else:
                raise AssertionError("malformed payload should fail")
        finally:
            server.shutdown()
            server.server_close()


def test_incident_ingest_requires_agent_token_when_configured():
    snapshot = load_snapshot(FIXTURES / "image_pull_snapshot.json")
    incident = next(item for item in InvestigationEngine().investigate(snapshot) if item.incident_class == "ImagePullFailure").to_dict()
    with tempfile.NamedTemporaryFile() as db:
        server = make_server("127.0.0.1", 0, db.name, agent_token="expected-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            req = request.Request(f"http://{host}:{port}/api/incidents", data=json.dumps(incident).encode(), headers={"Content-Type": "application/json"}, method="POST")
            try:
                request.urlopen(req, timeout=5)
            except error.HTTPError as exc:
                assert exc.code == 401
            else:
                raise AssertionError("missing token should fail")
            authed = request.Request(
                f"http://{host}:{port}/api/incidents",
                data=json.dumps(incident).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer expected-token"},
                method="POST",
            )
            assert request.urlopen(authed, timeout=5).status == 200
        finally:
            server.shutdown()
            server.server_close()


def test_status_and_readiness_report_dependencies():
    with tempfile.NamedTemporaryFile() as db:
        server = make_server("127.0.0.1", 0, db.name, agent_token="token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            health = json.loads(request.urlopen(f"http://{host}:{port}/healthz", timeout=5).read())
            ready = json.loads(request.urlopen(f"http://{host}:{port}/readyz", timeout=5).read())
            status = json.loads(request.urlopen(f"http://{host}:{port}/status", timeout=5).read())
        finally:
            server.shutdown()
            server.server_close()
    assert health["process"] == "healthy"
    assert ready["database"] == "ok"
    assert status["agent_authentication"] == "required"
