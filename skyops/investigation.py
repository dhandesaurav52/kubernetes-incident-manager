from __future__ import annotations

from typing import Any

from .models import (
    AffectedResource,
    Confidence,
    EvidenceItem,
    Incident,
    IncidentState,
    Severity,
    incident_id_from_fingerprint,
    stable_fingerprint,
    utc_now,
)

SECRET_KEYWORDS = ("secret", "token", "password", "credential", "apikey", "api_key")


def _metadata(obj: dict[str, Any]) -> dict[str, Any]:
    return obj.get("metadata") or {}


def _pod_key(pod: dict[str, Any]) -> tuple[str, str, str | None]:
    metadata = _metadata(pod)
    return metadata.get("namespace", "default"), metadata.get("name", "unknown"), metadata.get("uid")


def _container_statuses(pod: dict[str, Any]) -> list[dict[str, Any]]:
    status = pod.get("status") or {}
    return list(status.get("containerStatuses") or []) + list(status.get("initContainerStatuses") or [])


def _events_for_pod(pod: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    namespace, name, uid = _pod_key(pod)
    result = []
    for event in events:
        regarding = event.get("regarding") or event.get("involvedObject") or {}
        if regarding.get("kind") != "Pod":
            continue
        if regarding.get("namespace", namespace) != namespace:
            continue
        if regarding.get("name") == name or (uid and regarding.get("uid") == uid):
            result.append(event)
    return result


def _event_reason(event: dict[str, Any]) -> str:
    return str(event.get("reason") or "")


def _event_message(event: dict[str, Any]) -> str:
    return str(event.get("message") or event.get("note") or "")


def _safe_env_refs(pod: dict[str, Any]) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = []
    for container in pod.get("spec", {}).get("containers", []) or []:
        for env_from in container.get("envFrom", []) or []:
            if "configMapRef" in env_from:
                refs.append({"kind": "ConfigMap", "name": env_from["configMapRef"].get("name", "")})
            if "secretRef" in env_from:
                refs.append({"kind": "Secret", "name": env_from["secretRef"].get("name", "")})
        for env in container.get("env", []) or []:
            value_from = env.get("valueFrom") or {}
            if "configMapKeyRef" in value_from:
                refs.append({"kind": "ConfigMap", "name": value_from["configMapKeyRef"].get("name", ""), "key": value_from["configMapKeyRef"].get("key", "")})
            if "secretKeyRef" in value_from:
                refs.append({"kind": "Secret", "name": value_from["secretKeyRef"].get("name", ""), "key": value_from["secretKeyRef"].get("key", "")})
    return [ref for ref in refs if ref.get("name")]


def _safe_log_excerpt(logs: dict[str, str], pod: dict[str, Any], container_name: str) -> str | None:
    namespace, pod_name, _ = _pod_key(pod)
    raw = logs.get(f"{namespace}/{pod_name}/{container_name}")
    if not raw:
        return None
    safe_lines = []
    for line in raw.splitlines()[-20:]:
        lower = line.lower()
        if any(keyword in lower for keyword in SECRET_KEYWORDS):
            safe_lines.append("[redacted potentially sensitive log line]")
        else:
            safe_lines.append(line[:500])
    return "\n".join(safe_lines)


class InvestigationEngine:
    """Deterministic, rule-based Kubernetes incident investigation engine."""

    def investigate(self, snapshot: dict[str, Any]) -> list[Incident]:
        pods = snapshot.get("pods") or []
        events = snapshot.get("events") or []
        deployments = snapshot.get("deployments") or []
        nodes = snapshot.get("nodes") or []
        logs = snapshot.get("logs") or {}

        incidents: dict[str, Incident] = {}
        for pod in pods:
            for incident in self._pod_incidents(pod, events, deployments, logs):
                incidents.setdefault(incident.fingerprint, incident)
        for deployment in deployments:
            incident = self._deployment_incident(deployment)
            if incident:
                incidents.setdefault(incident.fingerprint, incident)
        for node in nodes:
            for incident in self._node_incidents(node):
                incidents.setdefault(incident.fingerprint, incident)
        return list(incidents.values())

    def _pod_incidents(self, pod: dict[str, Any], events: list[dict[str, Any]], deployments: list[dict[str, Any]], logs: dict[str, str]) -> list[Incident]:
        namespace, pod_name, uid = _pod_key(pod)
        pod_events = _events_for_pod(pod, events)
        incidents = []
        for status in _container_statuses(pod):
            container = status.get("name", "unknown")
            waiting = (status.get("state") or {}).get("waiting") or {}
            terminated = (status.get("state") or {}).get("terminated") or {}
            last_terminated = (status.get("lastState") or {}).get("terminated") or {}
            restart_count = int(status.get("restartCount") or 0)
            reason = waiting.get("reason") or terminated.get("reason") or last_terminated.get("reason") or ""
            message = waiting.get("message") or terminated.get("message") or last_terminated.get("message") or ""

            if reason in {"ImagePullBackOff", "ErrImagePull"}:
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, container, "ImagePullFailure", Severity.HIGH,
                    f"Pod container is waiting with {reason}.",
                    "Container image cannot be pulled.",
                    Confidence.HIGH,
                    "Verify the image name/tag, registry availability, and image pull credentials.",
                    reason, message,
                ))
            elif reason == "CrashLoopBackOff" or restart_count >= 3:
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, container, "CrashLoopBackOff", Severity.HIGH,
                    "Pod container is repeatedly restarting.",
                    "Container process is crashing after start.",
                    Confidence.HIGH if reason == "CrashLoopBackOff" else Confidence.MEDIUM,
                    "Inspect recent container logs, startup command, configuration, and dependency availability.",
                    reason or "RepeatedRestarts", message,
                ))
            elif reason == "OOMKilled":
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, container, "OOMKilled", Severity.HIGH,
                    "Pod container was terminated by the kernel because it exceeded memory limits.",
                    "Container memory limit is too low or workload memory usage spiked.",
                    Confidence.HIGH,
                    "Review memory requests/limits and application memory usage before restarting or resizing.",
                    reason, message,
                ))
            elif terminated and terminated.get("exitCode", 0) != 0:
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, container, "FailedContainer", Severity.MEDIUM,
                    f"Container exited with code {terminated.get('exitCode')}.",
                    "Container process exited unsuccessfully.",
                    Confidence.MEDIUM,
                    "Inspect termination reason, logs, command arguments, and recent configuration changes.",
                    reason or "FailedContainer", message,
                ))

        for condition in pod.get("status", {}).get("conditions") or []:
            if condition.get("type") == "PodScheduled" and condition.get("status") == "False":
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, "", "SchedulingFailure", Severity.HIGH,
                    "Pod is pending because scheduling failed.",
                    condition.get("message") or "Scheduler could not place the pod.",
                    Confidence.HIGH,
                    "Check node capacity, taints/tolerations, node selectors, affinity, and persistent volume constraints.",
                    condition.get("reason") or "Unschedulable", condition.get("message") or "",
                ))
            if condition.get("type") == "Ready" and condition.get("status") == "False":
                reason = condition.get("reason") or "ReadinessFailure"
                if reason not in {"ContainersNotReady", "PodCompleted"}:
                    incidents.append(self._build_pod_incident(
                        pod, pod_events, deployments, logs, "", "ReadinessFailure", Severity.MEDIUM,
                        "Pod is not Ready.",
                        condition.get("message") or "Readiness condition is false.",
                        Confidence.MEDIUM,
                        "Inspect readiness probe configuration, service dependencies, and container logs.",
                        reason, condition.get("message") or "",
                    ))

        for event in pod_events:
            reason = _event_reason(event)
            message = _event_message(event)
            if reason in {"Unhealthy", "Failed", "FailedMount"} and ("secret" in message.lower() or "configmap" in message.lower()):
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, "", "ConfigurationReferenceFailure", Severity.HIGH,
                    "Pod references missing or invalid configuration.",
                    "A ConfigMap or Secret reference appears unavailable or invalid.",
                    Confidence.HIGH,
                    "Verify referenced ConfigMap/Secret names, keys, namespace, and rollout order. Do not expose Secret values.",
                    reason, message,
                ))
            elif reason == "Unhealthy" and "readiness probe failed" in message.lower():
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, "", "ReadinessFailure", Severity.MEDIUM,
                    "Readiness probe is failing.",
                    "Application is not satisfying its readiness check.",
                    Confidence.HIGH,
                    "Check readiness endpoint behavior, dependency health, and recent application logs.",
                    reason, message,
                ))
            elif reason == "Unhealthy" and "liveness probe failed" in message.lower():
                incidents.append(self._build_pod_incident(
                    pod, pod_events, deployments, logs, "", "LivenessFailure", Severity.HIGH,
                    "Liveness probe is failing.",
                    "Application is failing its liveness check and may be restarted by kubelet.",
                    Confidence.HIGH,
                    "Check liveness probe thresholds and why the application stops responding.",
                    reason, message,
                ))
        return incidents

    def _build_pod_incident(self, pod, pod_events, deployments, logs, container, incident_class, severity, current_state, root_cause, confidence, action, reason, message):
        namespace, pod_name, uid = _pod_key(pod)
        owners = _metadata(pod).get("ownerReferences") or []
        affected = [AffectedResource("Pod", namespace, pod_name, uid)]
        for owner in owners:
            affected.append(AffectedResource(owner.get("kind", "Owner"), namespace, owner.get("name", "unknown"), owner.get("uid")))
        for deployment in deployments:
            dep_meta = _metadata(deployment)
            if dep_meta.get("namespace") == namespace:
                affected.append(AffectedResource("Deployment", namespace, dep_meta.get("name", "unknown"), dep_meta.get("uid")))
        evidence = [EvidenceItem("pod.metadata", "Resource metadata collected.", {"namespace": namespace, "name": pod_name, "uid": uid, "phase": pod.get("status", {}).get("phase")})]
        if container:
            image = next((c.get("image") for c in pod.get("spec", {}).get("containers", []) if c.get("name") == container), None)
            evidence.append(EvidenceItem("container.state", current_state, {"container": container, "reason": reason, "message": message, "image": image}))
            excerpt = _safe_log_excerpt(logs, pod, container)
            if excerpt:
                evidence.append(EvidenceItem("container.logs", "Recent log excerpt collected with sensitive-looking lines redacted.", {"container": container, "excerpt": excerpt}))
        for event in pod_events[-10:]:
            evidence.append(EvidenceItem("pod.event", _event_message(event), {"reason": _event_reason(event), "type": event.get("type"), "count": event.get("count") or event.get("series", {}).get("count")}))
        refs = _safe_env_refs(pod)
        if refs:
            evidence.append(EvidenceItem("configuration.references", "ConfigMap/Secret references collected by metadata only.", {"references": refs}))
        fingerprint = stable_fingerprint([namespace, pod_name, container, incident_class, reason])
        now = utc_now()
        return Incident(incident_id_from_fingerprint(fingerprint), fingerprint, incident_class, severity, IncidentState.DIAGNOSED, current_state, root_cause, evidence, confidence, affected, action, now, now)

    def _deployment_incident(self, deployment: dict[str, Any]) -> Incident | None:
        status = deployment.get("status") or {}
        spec = deployment.get("spec") or {}
        desired = int(spec.get("replicas") or 0)
        available = int(status.get("availableReplicas") or 0)
        unavailable = int(status.get("unavailableReplicas") or max(desired - available, 0))
        if desired <= 0 or unavailable <= 0:
            return None
        metadata = _metadata(deployment)
        namespace = metadata.get("namespace", "default")
        name = metadata.get("name", "unknown")
        evidence = [EvidenceItem("deployment.status", "Deployment has unavailable replicas.", {"desiredReplicas": desired, "availableReplicas": available, "unavailableReplicas": unavailable, "conditions": status.get("conditions") or []})]
        fingerprint = stable_fingerprint([namespace, name, "DeploymentUnavailable"])
        now = utc_now()
        return Incident(incident_id_from_fingerprint(fingerprint), fingerprint, "DeploymentUnavailable", Severity.HIGH, IncidentState.DIAGNOSED, "Deployment has unavailable replicas.", "One or more desired replicas are unavailable.", evidence, Confidence.MEDIUM, [AffectedResource("Deployment", namespace, name, metadata.get("uid"))], "Inspect backing ReplicaSets and Pods for scheduling, image, probe, or crash failures.", now, now)

    def _node_incidents(self, node: dict[str, Any]) -> list[Incident]:
        metadata = _metadata(node)
        name = metadata.get("name", "unknown")
        incidents = []
        for condition in node.get("status", {}).get("conditions") or []:
            if condition.get("status") == "True" and condition.get("type") in {"MemoryPressure", "DiskPressure", "PIDPressure"}:
                fingerprint = stable_fingerprint([name, condition.get("type")])
                now = utc_now()
                incidents.append(Incident(incident_id_from_fingerprint(fingerprint), fingerprint, "NodePressure", Severity.HIGH, IncidentState.DIAGNOSED, f"Node reports {condition.get('type')}.", condition.get("message") or f"Node condition {condition.get('type')} is active.", [EvidenceItem("node.condition", "Node pressure condition is active.", condition)], Confidence.HIGH, [AffectedResource("Node", None, name, metadata.get("uid"))], "Reduce node pressure, evict noncritical workloads, or add capacity before restarting affected workloads.", now, now))
        return incidents
