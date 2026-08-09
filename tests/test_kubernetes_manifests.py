from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_DIR = ROOT / "deploy" / "kubernetes" / "agent"


def read(name):
    return (MANIFEST_DIR / name).read_text()


def test_kustomization_includes_expected_resources():
    text = read("kustomization.yaml")
    for resource in [
        "namespace.yaml",
        "serviceaccount.yaml",
        "rbac.yaml",
        "deployment.yaml",
    ]:
        assert f"  - {resource}" in text


def test_agent_uses_dedicated_service_account_and_no_cluster_admin():
    deployment = read("deployment.yaml")
    rbac = read("rbac.yaml")
    assert "serviceAccountName: skyops-agent" in deployment
    assert "kind: ClusterRole" in rbac
    assert "kind: ClusterRoleBinding" in rbac
    assert "name: skyops-agent" in rbac
    assert "cluster-admin" not in rbac
    assert "*" not in rbac
    for verb in ["get", "list", "watch"]:
        assert verb in rbac


def test_agent_does_not_have_secret_read_permissions():
    rbac = read("rbac.yaml").lower()
    assert "secrets" not in rbac


def test_deployment_uses_configmap_secret_and_health_probes():
    deployment = read("deployment.yaml")
    assert "name: skyops-agent-config" in deployment
    assert "name: skyops-agent-auth" in deployment
    assert "image: ghcr.io/skyops/skyops-agent:0.1.0" in deployment
    assert "imagePullPolicy: IfNotPresent" in deployment
    assert "path: /readyz" in deployment
    assert "path: /healthz" in deployment
    assert "allowPrivilegeEscalation: false" in deployment
    assert "readOnlyRootFilesystem: true" in deployment
    assert "runAsNonRoot: true" in deployment


def test_no_environment_specific_addresses_are_committed():
    forbidden = ["localhost", "127.0.0.1", "killer", "node-ip", "containerd"]
    for path in MANIFEST_DIR.glob("*.yaml"):
        text = path.read_text().lower()
        for value in forbidden:
            assert value not in text, f"{value} found in {path}"
