"""Kubernetes cluster type (ldbench.kube): Helm values with ldbench's files, the credential, the chart, images."""

import os
import stat
from pathlib import Path

import pytest

from ldbench import images, kube, util


def test_quantities_and_image_refs():
    assert kube.k8s_quantity("10g") == "10Gi"
    assert kube.k8s_quantity("512m") == "512Mi"
    assert kube.k8s_quantity("64Gi") == "64Gi"
    assert kube.image_ref("trinodb/trino:484") == {"repository": "trinodb/trino", "tag": "484"}
    assert kube.image_ref("registry.internal:5000/trino") == {"repository": "registry.internal:5000/trino",
                                                              "tag": "latest"}
    assert kube.image_ref("reg.io/t@sha256:ab") == {"repository": "reg.io/t", "digest": "sha256:ab"}
    assert kube.label_value("t0-484/default") == "t0-484_default"


def test_values_use_ldbench_files_and_hide_secrets():
    v = kube.trino_values(
        image="registry.internal/mirror/trinodb/trino:484", workers=2, resources={"memory": "5g", "cpus": 4},
        coordinator_etc={"config.properties": "coordinator=true\n", "node.properties": "node.environment=x\n"},
        worker_etc={"config.properties": "coordinator=false\n"},
        catalogs={"iceberg.properties": "connector.name=iceberg\ns3.aws-secret-key=s3cret\n"},
        label="t0-484/default", pull_secrets=["regcred"], security={},
        extra={"coordinator": {"nodeSelector": {"pool": "bench"}}})
    assert v["image"] == {"repository": "registry.internal/mirror/trinodb/trino", "tag": "484"}
    assert v["imagePullSecrets"] == [{"name": "regcred"}]
    assert v["securityContext"] == {}
    assert v["server"]["config"]["path"] == "/etc/trino-chart"   # the chart's own files are not read
    assert v["coordinator"]["resources"]["limits"] == {"memory": "5Gi", "cpu": "4"}
    assert v["coordinator"]["nodeSelector"] == {"pool": "bench"}   # helm_values merged, the rest kept
    assert v["coordinator"]["configMounts"][0]["path"] == "/etc/trino"
    coordinator, worker, catalogs = v["extraManifests"]
    assert coordinator["data"]["config.properties"] == "coordinator=true\n"
    assert worker["data"]["config.properties"] == "coordinator=false\n"
    assert catalogs["kind"] == "Secret"
    shown = kube.masked_values(v)
    assert "s3cret" not in str(shown) and "s3.aws-secret-key=***" in str(shown)
    assert "s3cret" in str(v)   # masking does not change what is deployed


def test_templates_are_refused():
    with pytest.raises(ValueError):
        kube.configmap("x", {"a": "{{ .Values }}"})


def _kube(monkeypatch, **cluster):
    monkeypatch.setattr(kube.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    return kube.Kube({"type": "kubernetes", **cluster})


def test_kubeconfig_from_text_or_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_KUBECONFIG", "apiVersion: v1\nkind: Config\n")
    k = _kube(monkeypatch)
    path = k.env["KUBECONFIG"]
    assert Path(path).read_text().startswith("apiVersion")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    k.close()
    assert not os.path.exists(path)
    f = tmp_path / "kc"
    f.write_text("apiVersion: v1\n")
    monkeypatch.setenv("LDBENCH_KUBECONFIG", str(f))   # a GitLab file variable
    assert _kube(monkeypatch).env["KUBECONFIG"] == str(f)
    monkeypatch.delenv("LDBENCH_KUBECONFIG")
    assert _kube(monkeypatch).env == {}   # kubectl's own lookup


def test_chart_and_settings(monkeypatch):
    monkeypatch.delenv("LDBENCH_KUBECONFIG", raising=False)
    assert _kube(monkeypatch)._chart_args() == [str(kube.CHART)]
    assert kube.CHART.exists()   # vendored: no chart repository needed
    assert _kube(monkeypatch, chart={"ref": "oci://reg/charts/trino", "version": "1.45.0"})._chart_args() == [
        "oci://reg/charts/trino", "--version", "1.45.0"]
    assert _kube(monkeypatch, pod_security_context="none").security == {}
    with pytest.raises(ValueError):
        _kube(monkeypatch, namespace="Bad_Name")
    with pytest.raises(ValueError):
        _kube(monkeypatch, access="ingress")


def test_mirror_and_registry_credentials(monkeypatch):
    monkeypatch.setenv("LDBENCH_IMAGE_REGISTRY", "registry.internal/mirror/")
    assert util.mirrored("trinodb/trino") == "registry.internal/mirror/trinodb/trino"
    monkeypatch.delenv("LDBENCH_IMAGE_REGISTRY")
    assert util.mirrored("trinodb/trino") == "trinodb/trino"
    monkeypatch.setenv("DOCKER_AUTH_CONFIG", '{"auths": {"registry.internal:5000": {"auth": "dTpwOnc="}}}')
    assert images.credentials("registry.internal:5000") == ("u", "p:w")
    assert images.credentials("other.io") is None
    assert images.split_ref("registry.internal:5000/mirror/trinodb/trino:484") == (
        "registry.internal:5000", "mirror/trinodb/trino", "484")


def test_quota_is_checked_before_installing(monkeypatch):
    import json
    import subprocess

    monkeypatch.delenv("LDBENCH_KUBECONFIG", raising=False)
    k = _kube(monkeypatch, namespace="bench")
    quota = {"items": [{"metadata": {"name": "ldbench"},
                        "status": {"hard": {"limits.cpu": "16", "limits.memory": "32Gi"},
                                   "used": {"limits.cpu": "5", "limits.memory": "4Gi"}}}]}
    monkeypatch.setattr(k, "kubectl", lambda *a, **kw: subprocess.CompletedProcess(a, 0, json.dumps(quota), ""))
    k.check_quota(2, {"cpu": "4", "memory": "5Gi"})   # 8 of 11 CPUs left
    with pytest.raises(RuntimeError, match="limits.cpu"):
        k.check_quota(3, {"cpu": "4", "memory": "5Gi"}, wait=0)
    assert kube.quantity("500m") == 0.5 and kube.quantity("1Gi") == 2**30


class _FakeKubectl:
    """kubectl create/get/delete of one ConfigMap, for the namespace lock."""

    def __init__(self):
        self.cm = None

    def __call__(self, *args, check=True, **kw):
        import json
        import subprocess

        verb = args[0]
        if verb == "create":
            if self.cm is not None:
                return subprocess.CompletedProcess(args, 1, "", "AlreadyExists")
            self.cm = dict(a.split("=", 1)[1].split("=", 1) for a in args if a.startswith("--from-literal="))
            return subprocess.CompletedProcess(args, 0, "", "")
        if verb == "get":
            if self.cm is None:
                return subprocess.CompletedProcess(args, 1, "", "NotFound")
            return subprocess.CompletedProcess(args, 0, json.dumps({"data": self.cm}), "")
        if verb == "delete":
            self.cm = None
        return subprocess.CompletedProcess(args, 0, "", "")


def test_namespace_lock(monkeypatch):
    import time

    monkeypatch.delenv("LDBENCH_KUBECONFIG", raising=False)
    fake = _FakeKubectl()
    a, b = _kube(monkeypatch), _kube(monkeypatch, lock_timeout=0)
    monkeypatch.setattr(a, "kubectl", fake)
    monkeypatch.setattr(b, "kubectl", fake)
    monkeypatch.setattr(kube.time, "sleep", lambda s: None)
    a.acquire()
    with pytest.raises(RuntimeError, match="in use"):
        b.acquire()   # a live run holds it
    fake.cm["heartbeat"] = str(int(time.time()) - 3600)   # its run was killed an hour ago
    b.acquire()
    assert fake.cm["owner"] == b._lock_owner
    a.release_lock()   # not a's lock any more: left alone
    assert fake.cm is not None
    b.release_lock()
    assert fake.cm is None


def test_profile_stack_keeps_manifests_out_of_local_state(monkeypatch, tmp_path):
    from ldbench import dataset, stack

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    ds = dataset.DatasetId("tpch", "1", "unpartitioned", "")
    dataset.write_json(dataset.manifest_path(ds), {"id": "local docker dataset"})
    assert dataset.get_manifest(ds) == {"id": "local docker dataset"}
    monkeypatch.setattr(stack, "MANIFESTS_IN_STACK", True)
    monkeypatch.setattr(stack, "EXTERNAL", True)

    class NoS3:
        def get_file_info(self, path):
            from pyarrow import fs
            return fs.FileInfo(path, fs.FileType.NotFound)

    monkeypatch.setattr(stack, "s3_filesystem", lambda **kw: NoS3())
    assert dataset.get_manifest(ds) is None   # the namespace's stack does not have it
