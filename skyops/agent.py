from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from urllib import request, error

from .investigation import InvestigationEngine


class IncidentOutbox:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def save(self, incidents: list[dict[str, Any]]) -> None:
        if not incidents:
            self.path.write_text("")
            return
        self.path.write_text("\n".join(json.dumps(item, sort_keys=True) for item in incidents) + "\n")

    def add_many(self, incidents: list[dict[str, Any]]) -> None:
        existing = {item["fingerprint"]: item for item in self.load()}
        for incident in incidents:
            existing.setdefault(incident["fingerprint"], incident)
        self.save(list(existing.values()))


class ServerClient:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def post_incident(self, incident: dict[str, Any]) -> None:
        data = json.dumps(incident).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = request.Request(f"{self.base_url}/api/incidents", data=data, headers=headers, method="POST")
        with request.urlopen(req, timeout=self.timeout) as response:
            if response.status >= 400:
                raise RuntimeError(f"server returned HTTP {response.status}")


class AgentPipeline:
    def __init__(self, server_url: str, outbox_path: str | Path, token: str | None = None):
        if not server_url:
            raise ValueError("SKYOPS_SERVER_URL is required")
        self.engine = InvestigationEngine()
        self.outbox = IncidentOutbox(outbox_path)
        self.client = ServerClient(server_url, token)

    def detect_and_sync(self, snapshot: dict[str, Any]) -> dict[str, int]:
        incidents = [incident.to_dict() for incident in self.engine.investigate(snapshot)]
        self.outbox.add_many(incidents)
        return self.flush_outbox()

    def flush_outbox(self) -> dict[str, int]:
        pending = self.outbox.load()
        retained = []
        sent = 0
        for incident in pending:
            try:
                self.client.post_incident(incident)
                sent += 1
            except (OSError, error.URLError, RuntimeError):
                retained.append(incident)
        self.outbox.save(retained)
        return {"sent": sent, "retained": len(retained)}


def load_snapshot(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one SkyOps agent detection/sync pass from a Kubernetes evidence snapshot")
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--server-url", default=os.environ.get("SKYOPS_SERVER_URL", ""))
    parser.add_argument("--token", default=os.environ.get("SKYOPS_AGENT_TOKEN"))
    parser.add_argument("--outbox", default=os.environ.get("SKYOPS_OUTBOX", "./skyops-outbox.jsonl"))
    args = parser.parse_args()
    result = AgentPipeline(args.server_url, args.outbox, args.token).detect_and_sync(load_snapshot(args.snapshot))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
