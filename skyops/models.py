from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import hashlib
import json


class IncidentState(str, Enum):
    DETECTED = "DETECTED"
    INVESTIGATING = "INVESTIGATING"
    DIAGNOSED = "DIAGNOSED"
    REMEDIATION_RECOMMENDED = "REMEDIATION_RECOMMENDED"
    RESOLVED = "RESOLVED"
    FAILED = "FAILED"


class Severity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Confidence(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


@dataclass(frozen=True)
class EvidenceItem:
    source: str
    message: str
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "message": self.message, "attributes": self.attributes}


@dataclass(frozen=True)
class AffectedResource:
    kind: str
    namespace: str | None
    name: str
    uid: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "namespace": self.namespace, "name": self.name, "uid": self.uid}


@dataclass(frozen=True)
class Incident:
    incident_id: str
    fingerprint: str
    incident_class: str
    severity: Severity
    state: IncidentState
    current_state: str
    probable_root_cause: str
    evidence: list[EvidenceItem]
    confidence: Confidence
    affected_resources: list[AffectedResource]
    recommended_next_action: str
    first_detected_at: str
    last_observed_at: str
    occurrence_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "fingerprint": self.fingerprint,
            "incident_class": self.incident_class,
            "severity": self.severity.value,
            "state": self.state.value,
            "current_state": self.current_state,
            "probable_root_cause": self.probable_root_cause,
            "evidence": [item.to_dict() for item in self.evidence],
            "confidence": self.confidence.value,
            "affected_resources": [item.to_dict() for item in self.affected_resources],
            "recommended_next_action": self.recommended_next_action,
            "first_detected_at": self.first_detected_at,
            "last_observed_at": self.last_observed_at,
            "occurrence_count": self.occurrence_count,
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def stable_fingerprint(parts: list[str]) -> str:
    normalized = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def incident_id_from_fingerprint(fingerprint: str) -> str:
    return f"INC-{fingerprint[:8].upper()}"
