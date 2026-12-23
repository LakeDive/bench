"""Kubernetes cluster type (ldbench.kube): Helm values with ldbench's files, the credential, the chart, images."""

import base64
import hashlib
import io
import json
import os
import re
import signal
import ssl
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest
import requests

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


def _files(manifest):
    return {k: base64.b64decode(v) for k, v in manifest["data"].items()}


def test_values_use_ldbench_files_and_hide_secrets():
    v = kube.trino_values(
        image="registry.internal/mirror/trinodb/trino:484", workers=2, resources={"memory": "5g", "cpus": 4},
        coordinator_etc=(coordinator_etc := {"config.properties": "coordinator=true\n"}),
        worker_etc={"config.properties": "coordinator=false\n"},
        # the image's own files: a password under a name that says nothing, and a file that is no text
        etc={"config.properties": b"of the image", "event-listener.properties": b"x.url=jdbc:x?user=a&pin=s3cret",
             "tls.jks": b"\xfe\xed\x00s3cret{{ x }}"},
        catalogs=(catalogs := {"iceberg.properties": "connector.name=iceberg\ns3.aws-secret-key=s3cret\n"}),
        label="t0-484/default", pull_secrets=["regcred"], security={},
        extra={"coordinator": {"nodeSelector": {"pool": "bench"}}, "env": [{"name": "DB_PASSWORD", "value": "s3cret"}]})
    assert v["image"] == {"repository": "registry.internal/mirror/trinodb/trino", "tag": "484"}
    assert v["imagePullSecrets"] == [{"name": "regcred"}]
    assert v["securityContext"] == {}
    assert v["server"]["config"]["path"] == "/etc/trino-chart"   # the chart's own files are not read
    assert v["coordinator"]["resources"]["limits"] == {"memory": "5Gi", "cpu": "4"}
    assert v["coordinator"]["nodeSelector"] == {"pool": "bench"}   # helm_values merged, the rest kept
    assert [m["path"] for m in v["coordinator"]["secretMounts"]] == ["/etc/trino", "/etc/trino/catalog"]
    assert {m["kind"] for m in v["extraManifests"]} == {"Secret"}
    coordinator, worker, catalog = map(_files, v["extraManifests"])
    assert coordinator["config.properties"] == b"coordinator=true\n"   # over the image's
    assert worker["config.properties"] == b"coordinator=false\n"
    assert coordinator["tls.jks"] == worker["tls.jks"] == b"\xfe\xed\x00s3cret{{ x }}"
    assert b"s3cret" in catalog["iceberg.properties"]
    shown = kube.recorded_values(v, {"ldbench-trino-coordinator-etc": coordinator_etc, "ldbench-trino-catalog": catalogs})
    assert "s3cret" not in str(shown) and base64.b64encode(b"s3cret").decode()[:6] not in str(shown)
    etc, _, catalog = (m["stringData"] for m in shown["extraManifests"])
    assert etc == {"config.properties": "coordinator=true\n", "event-listener.properties": "***", "tls.jks": "***"}
    assert catalog == {"iceberg.properties": "connector.name=iceberg\ns3.aws-secret-key=***\n"}
    assert "data" in v["extraManifests"][0]   # recording does not change what is deployed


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
    assert images.credentials("registry-1.docker.io") is None
    for key in ("https://index.docker.io/v1/", "docker.io"):   # what `docker login` writes, and the short form
        monkeypatch.setenv("DOCKER_AUTH_CONFIG", json.dumps({"auths": {key: {"auth": "dTpwOnc="}}}))
        assert images.credentials("registry-1.docker.io") == ("u", "p:w")
        assert images.credentials("registry.internal:5000") is None
    assert images.credentials("other.io") is None
    assert images.split_ref("registry.internal:5000/mirror/trinodb/trino:484") == (
        "registry.internal:5000", "mirror/trinodb/trino", "484")


def test_an_internal_ca_is_added_to_the_usual_ones(monkeypatch, tmp_path):
    def trusted():
        return {ca["serialNumber"] for ca in ssl.create_default_context(cafile=images._verify()).get_ca_certs()}

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("LDBENCH_CA_BUNDLE", raising=False)
    assert images._verify() is True
    end = "-----END CERTIFICATE-----"
    public = Path(requests.certs.where()).read_text()
    first, second = (c + end for c in public.split(end)[:2])
    (tmp_path / "usual.pem").write_text(first)
    (tmp_path / "internal.pem").write_text(second)
    monkeypatch.setenv("LDBENCH_CA_BUNDLE", str(tmp_path / "internal.pem"))
    assert len(trusted()) > 50   # the public CAs still count
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "usual.pem"))
    assert len(trusted()) == 2
    used = []

    def send(self, request, verify=None, **kw):
        used.append(verify)
        r = requests.Response()
        r.status_code, r._content = 200, b'{"tags": []}'
        return r

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    images.list_tags("registry.internal/x")
    assert used == [images._verify()]   # requests itself would take REQUESTS_CA_BUNDLE alone


@pytest.mark.parametrize(("size", "volumes"), [("50Gi", 200), ("500Gi", 550), ("2Ti", 2098)])
def test_the_whole_storage_volume_can_be_filled(monkeypatch, size, volumes):
    objects = _kube(monkeypatch).stack_manifests(("a", "s"), size, None)
    [pod] = [o["spec"]["template"]["spec"] for o in objects
             if o["kind"] == "Deployment" and o["metadata"]["name"] == "storage"]
    assert f"-volume.max={volumes}" in pod["containers"][0]["args"]
    [disk] = [o for o in objects if o["metadata"]["name"] == "ldbench-storage"]
    assert disk["spec"]["resources"]["requests"]["storage"] == size


def test_targets_of_a_run_share_the_settings_of_a_namespace(monkeypatch):
    monkeypatch.setattr(kube.shutil, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(kube, "_sessions", {})
    one = {"type": "kubernetes", "namespace": "bench", "workers": 1}
    k = kube.get(one)
    assert kube.get({**one, "workers": 4, "helm_values": {"a": 1}, "loader": {"workers": 0}, "access": "port-forward",
                     "stack": {"mode": "namespace", "storage_class": None}, "chart": None}) is k
    for other in ({"chart": "/charts/trino"}, {"release": "b"}, {"stack": {"storage": "1Ti"}}, {"access": "service"},
                  {"pod_security_context": "none"}, {"image_pull_secrets": ["regcred"]}, {"startup_timeout": 60}):
        with pytest.raises(ValueError, match=f"differ in {next(iter(other))}"):
            kube.get({**one, **other})
    with pytest.raises(ValueError, match="different namespaces"):
        kube.get({**one, "namespace": "other"})   # its Trino could not reach the tables in `bench`
    kube._sessions.clear()
    shared = {**one, "stack": {"mode": "external"}}
    assert kube.get(shared) is not kube.get({**shared, "namespace": "other"})


def test_a_run_with_mixed_kubernetes_clusters_deploys_nothing(monkeypatch, tmp_path):
    from ldbench import cli

    monkeypatch.setattr(kube.shutil, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(kube, "_sessions", {})
    prepared = []
    monkeypatch.setattr(kube, "prepare", prepared.append)
    one = {"type": "kubernetes", "namespace": "bench"}
    with pytest.raises(cli.click.ClickException, match="differ in chart"):
        cli._execute({"benchmark": "tpch", "scale_factor": 1, "cluster": one,
                      "targets": ["484", {"source": "483", "cluster": {**one, "chart": "/other"}}]}, tmp_path, False)
    assert not prepared


def test_a_run_whose_targets_all_name_a_kubernetes_cluster_needs_no_other(monkeypatch, tmp_path):
    from ldbench import cli

    monkeypatch.setattr(kube.shutil, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(kube, "_sessions", {})
    prepared, built = [], []
    monkeypatch.setattr(kube, "prepare", prepared.append)
    monkeypatch.setattr(cli, "get_engine", lambda name: type("E", (), {"resolve": staticmethod(lambda s: s)}))
    monkeypatch.setattr(cli.dataset, "build_many", lambda *a, **kw: built.append(kw))

    class Measuring(Exception):
        pass

    def measure(cfg, output, began):
        raise Measuring

    monkeypatch.setattr("ldbench.runner.run_benchmark", measure)
    one, two = ({"type": "kubernetes", "namespace": "bench", "workers": n} for n in (1, 2))
    run = {"benchmark": "tpch", "scale_factor": 1, "targets": [{"source": "484", "cluster": one},
                                                               {"source": "483", "cluster": two}]}
    with pytest.raises(Measuring):
        cli._execute(run, tmp_path, True)
    assert one in prepared and two in prepared and built == [{"cluster": one}]   # the loader runs there too
    run["targets"].append({"source": "482"})   # this one is on docker
    with pytest.raises(cli.click.ClickException, match="share one stack"):
        cli._execute(run, tmp_path, True)


def test_quota_is_checked_before_installing(monkeypatch):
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
    """The API server's side of one ConfigMap, for the namespace lock: every write gives it a new resourceVersion, and
    a replace that names another version than the current one is a conflict. `before_write` runs once, between what a
    run read and what it writes next."""

    def __init__(self):
        self.cm: dict | None = None
        self.version = 0
        self.before_write = None
        self.down = False
        self.changes: list[tuple] = []   # apply, delete and helm calls

    def _write(self, data):
        self.version += 1
        self.cm = {"metadata": {"name": "ldbench-lock", "resourceVersion": str(self.version)}, "data": data}

    @property
    def owner(self):
        return self.cm["data"]["owner"]

    def __call__(self, *args, input=None, check=True, **kw):
        def answer(code=0, out="", err=""):
            if check and code:
                raise RuntimeError(err)
            return subprocess.CompletedProcess(args, code, out, err)

        if self.down:
            return answer(1, err="Unable to connect to the server")
        verb = args[0]
        if verb == "get":
            if self.cm is None:
                return answer(1, err="Error from server (NotFound): configmaps not found")
            return answer(out=json.dumps(self.cm))
        if verb in ("delete", "replace", "patch") and self.before_write:
            hook, self.before_write = self.before_write, None
            hook()
        if verb == "create":
            if self.cm is not None:
                return answer(1, err="Error from server (AlreadyExists): configmaps already exists")
            self._write(dict(a.split("=", 1)[1].split("=", 1) for a in args if a.startswith("--from-literal=")))
        elif verb == "replace":
            new = json.loads(input)
            if self.cm is None:
                return answer(1, err="Error from server (NotFound): configmaps not found")
            if new["metadata"]["resourceVersion"] != self.cm["metadata"]["resourceVersion"]:
                return answer(1, err="Error from server (Conflict): the object has been modified")
            self._write(new["data"])
        elif verb == "patch":
            self._write({**self.cm["data"], **json.loads(args[-1])["data"]})
        elif verb == "delete" and args[1:3] == ("configmap", "ldbench-lock"):
            self.cm = None
        return answer()


class _Clock:
    """kube._now, which waiting moves on; `alive` is the run that holds the lock and writes heartbeats meanwhile."""

    def __init__(self):
        self.offset, self.alive = 0.0, None

    def __call__(self):
        return time.monotonic() + self.offset

    def sleep(self, seconds):
        self.offset += seconds
        if self.alive:
            assert self.alive._renew() is None
            self.alive._confirmed = self()


@pytest.fixture
def two_runs(monkeypatch, tmp_path):
    """Two runs that want the same namespace, on a fake API server; the second gives up after half an hour."""
    monkeypatch.delenv("LDBENCH_KUBECONFIG", raising=False)
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    clock = _Clock()
    monkeypatch.setattr(kube, "_now", clock)
    monkeypatch.setattr(kube.time, "sleep", clock.sleep)
    fake = _FakeKubectl()
    fake.clock = clock
    runs = [_kube(monkeypatch), _kube(monkeypatch, lock_timeout=1800)]
    for k in runs:
        monkeypatch.setattr(k, "kubectl", fake)
    yield fake, *runs
    for k in runs:
        k._forget()
    for k in runs:
        k._heartbeat.set()


def test_namespace_lock(two_runs):
    fake, a, b = two_runs
    a.acquire()
    fake.clock.alive = a
    with pytest.raises(RuntimeError, match="in use"):
        b.acquire()   # a live run holds it
    fake.clock.alive, started = None, fake.clock()   # it is killed
    b.acquire()
    assert fake.owner == b._lock_owner and 600 < fake.clock() - started < 700
    a.release_lock()   # not a's lock any more: left alone
    assert fake.owner == b._lock_owner
    b.release_lock()
    started = fake.clock()
    a.acquire()   # free at once
    assert fake.owner == a._lock_owner and fake.clock() - started < 10


def test_the_clock_of_another_machine_does_not_matter(two_runs):
    fake, a, b = two_runs
    a.acquire()
    fake._write({**fake.cm["data"], "heartbeat": str(int(time.time()) - 3600)})   # a machine an hour behind
    fake.clock.alive = a
    with pytest.raises(RuntimeError, match="in use"):
        b.acquire()
    assert fake.owner == a._lock_owner


def test_a_lock_that_cannot_be_created_is_an_error_at_once(two_runs, monkeypatch):
    fake, a, _ = two_runs

    def forbidden(*args, **kw):
        if args[0] == "create":
            return subprocess.CompletedProcess(args, 1, "", "Error from server (Forbidden): configmaps is forbidden")
        return fake(*args, **kw)

    monkeypatch.setattr(a, "kubectl", forbidden)
    started = fake.clock()
    with pytest.raises(RuntimeError, match="Forbidden"):
        a.acquire()
    assert fake.clock() - started < 10


def test_a_run_without_heartbeats_may_not_touch_the_namespace(two_runs):
    """E.g. a laptop that slept: the lock can be another run's before the next heartbeat finds out."""
    fake, a, _ = two_runs
    a.acquire()
    fake.clock.offset += kube.Kube.STALE + 1
    for touch in (a.uninstall, lambda: a.teardown_trino(None), lambda: a.url("trino", "ldbench-trino", 8080),
                  lambda: kube.Kube.kubectl(a, "delete", "deployment/x")):
        with pytest.raises(RuntimeError, match="may no longer own"):
            touch()


def test_time_asleep_counts(monkeypatch):
    monkeypatch.setattr(kube.time, "CLOCK_BOOTTIME", 7, raising=False)   # Linux; macOS has no such clock
    monkeypatch.setattr(kube.time, "clock_gettime", lambda clock: clock)
    assert kube._now() == 7
    monkeypatch.delattr(kube.time, "CLOCK_BOOTTIME")
    assert kube._now() == time.CLOCK_MONOTONIC


def test_one_of_two_waiting_runs_takes_a_stale_lock(two_runs, monkeypatch):
    fake, a, b = two_runs
    fake._write({"owner": "killed", "heartbeat": "1"})

    def faster():   # b waited long enough and is about to take the lock; a, which waited too, is faster
        fake.clock.alive = a
        fake._write({"owner": "", "heartbeat": "0"})   # as good as stale for a
        a.acquire()

    fake.before_write = faster
    with pytest.raises(RuntimeError, match="in use"):
        b.acquire()
    assert a._lock_owner and fake.owner == a._lock_owner and b._lock_owner is None


def _run_until_stopped(k, monkeypatch, happens):
    """`k` holds the lock and measures; `happens` to it. Returns how its main thread was stopped."""
    monkeypatch.setattr(k, "BEAT", 0.05, raising=False)
    before = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        kube._exit_on_sigterm()
        k.acquire()
        happens()
        with pytest.raises(SystemExit) as stopped:
            threading.Event().wait(10)   # the run, in its main thread
        return stopped.value
    finally:
        signal.signal(signal.SIGTERM, before)


def test_a_run_stops_when_another_one_took_its_lock(two_runs, monkeypatch):
    fake, a, _ = two_runs
    helm = []
    monkeypatch.setattr(kube.subprocess, "Popen", lambda cmd, **kw: helm.append(cmd))

    class Forward:
        stopped = False

        def stop(self):
            self.stopped = True

    a._forwards["trino"] = fw = Forward()

    def taken():
        fake._write({"owner": "other", "heartbeat": str(int(time.time()))})

    assert _run_until_stopped(a, monkeypatch, taken).code == 128 + signal.SIGTERM
    assert fw.stopped and not a._forwards   # no statement of this run reaches the other run's Trino
    for touch in (a.uninstall, lambda: a.teardown_trino(None), lambda: a.remove_opa(None),
                  lambda: a.url("trino", "ldbench-trino", 8080), lambda: kube.Kube.kubectl(a, "delete", "deployment/x"),
                  lambda: kube.Kube.kubectl(a, "apply", "-f", "-")):
        with pytest.raises(RuntimeError, match="no longer owns"):
            touch()
    assert not helm   # neither helm nor kubectl was started
    heartbeat = fake.cm["data"]
    a.close()
    assert fake.owner == "other" and fake.cm["data"] == heartbeat


@pytest.mark.parametrize("ends", [True, False])
def test_a_run_that_does_not_end_after_losing_its_lock_is_killed(two_runs, monkeypatch, ends):
    fake, a, _ = two_runs
    killed = threading.Event()
    monkeypatch.setattr(kube.os, "_exit", lambda code: killed.set())
    monkeypatch.setattr(kube.logging, "shutdown", lambda: None)
    monkeypatch.setattr(a, "GRACE", 0.5)
    _run_until_stopped(a, monkeypatch, lambda: fake._write({"owner": "other", "heartbeat": str(int(time.time()))}))
    if ends:   # otherwise e.g. a thread still builds a dataset, through the other run's Trino
        a.close()
    assert killed.wait(1) is not ends


def test_a_heartbeat_never_renews_the_lock_of_another_run(two_runs):
    fake, a, b = two_runs
    a.acquire()

    def taken():   # between a's look at the lock and its heartbeat
        fake._write({"owner": "", "heartbeat": "0"})
        b.acquire()

    fake.before_write = taken
    assert "Conflict" in a._renew()
    assert fake.owner == b._lock_owner and a._lost is None
    a._renew()
    assert "another run took it over" in a._lost


def test_a_run_stops_before_its_lock_looks_stale(two_runs, monkeypatch):
    fake, a, _ = two_runs
    monkeypatch.setattr(a, "GIVE_UP", 0.2)
    _run_until_stopped(a, monkeypatch, lambda: setattr(fake, "down", True))
    assert "no heartbeat could be written" in a._lost
    k = kube.Kube   # ended before others take the lock, with two kubectl calls that hang
    assert k.GIVE_UP + 2 * 30 + k.GRACE < k.STALE


def test_a_failed_heartbeat_is_tried_again(two_runs, monkeypatch):
    fake, a, _ = two_runs
    monkeypatch.setattr(a, "BEAT", 0.02)
    a.acquire()
    fake.down = True
    time_ = threading.Event()
    time_.wait(0.1)
    fake.down = False
    version = fake.version
    time_.wait(0.3)
    assert a._lost is None and fake.version > version
    a.release_lock()
    assert fake.owner == ""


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


@pytest.mark.parametrize("answer", [OSError("timed out"), b'{"id": 1'])
def test_a_manifest_that_cannot_be_read_never_starts_a_rebuild(monkeypatch, tmp_path, answer):
    from pyarrow import fs

    from ldbench import dataset, stack

    class S3:
        def get_file_info(self, path):
            if isinstance(answer, OSError):
                raise answer
            return fs.FileInfo(path, fs.FileType.File)

        def open_input_stream(self, path):
            return io.BytesIO(answer)

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(stack, "MANIFESTS_IN_STACK", True)
    monkeypatch.setattr(stack, "EXTERNAL", True)
    monkeypatch.setattr(stack, "s3_filesystem", lambda **kw: S3())

    class Building(Exception):
        pass

    def ensure_up():   # the first step of a build
        raise Building

    monkeypatch.setattr(stack, "ensure_up", ensure_up)
    with pytest.raises(RuntimeError, match="nothing was changed"):
        dataset.build("tpch", 1, "unpartitioned")
    with pytest.raises(Building):
        dataset.build("tpch", 1, "unpartitioned", force=True)   # asked for


@pytest.mark.parametrize("name", ["Dockerfile", "Dockerfile.runner"])
def test_images_get_the_tools_of_their_architecture(name):
    text = (Path(__file__).parent.parent / name).read_text()
    assert re.findall(r"^ARG TARGETARCH.*$", text, re.MULTILINE) == ["ARG TARGETARCH"]   # a default would hide BuildKit's value
    urls = re.findall(r"^ARG (?:KUBECTL|HELM)_URL=(.*)$", text, re.MULTILINE)
    assert len(urls) == 2 and all("${TARGETARCH:-amd64}" in u for u in urls)
    comment = " ".join(re.findall(r"^#(.*)$", text, re.MULTILINE))
    assert re.findall(r"(\S+) (?:KUBECTL|HELM)_URL=", comment) == ["--build-arg"] * 2


@pytest.mark.parametrize("name", ["Dockerfile", "Dockerfile.runner"])
def test_images_refuse_other_tools_than_the_pinned_ones(name, tmp_path):
    """The build step itself, with a download that answers with something else, and with the expected files."""
    text = (Path(__file__).parent.parent / name).read_text()
    args = dict(re.findall(r"^ARG (\w+)=(\S+)$", text, re.MULTILINE))
    sums = {k: v for k, v in args.items() if "SHA256" in k}
    assert len(set(sums.values())) == 4 and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in sums.values())
    [step] = [s for s in re.findall(r"^RUN ((?:.*\\\n)*.*)$", text, re.MULTILINE) if "KUBECTL_URL" in s]
    for d in ("bin", "tmp", "local", "linux-x"):
        (tmp_path / d).mkdir()
    step = re.sub(r"/usr/local/bin|/tmp\b", lambda m: str(tmp_path / ("tmp" if m[0] == "/tmp" else "local")), step)
    tool = tmp_path / "linux-x" / "helm"
    tool.write_text("#!/bin/sh\necho tool\n")
    tool.chmod(0o755)
    subprocess.run(["tar", "-czf", "helm.tgz", "linux-x"], check=True, cwd=tmp_path)
    (tmp_path / "bin" / "curl").write_text(   # curl -fsSL -o FILE URL
        f'#!/bin/sh\ncase "$4" in *helm*) cp {tmp_path}/helm.tgz "$3" ;; *) cp {tool} "$3" ;; esac\n')
    (tmp_path / "bin" / "curl").chmod(0o755)
    path = f"{tmp_path / 'bin'}:{tmp_path / 'local'}:/usr/bin:/bin"
    good = {"KUBECTL": hashlib.sha256(tool.read_bytes()).hexdigest(),
            "HELM": hashlib.sha256((tmp_path / "helm.tgz").read_bytes()).hexdigest()}

    def build(arch, **changed):
        for f in (tmp_path / "local").iterdir():
            f.unlink()
        env = {"PATH": path, "KUBECTL_URL": "https://example.com/kubectl", "HELM_URL": "https://example.com/helm.tgz",
               "TARGETARCH": arch, **sums, **changed}
        r = subprocess.run(["sh", "-c", step], check=False, env=env, capture_output=True, text=True)
        return r.returncode, sorted(f.name for f in (tmp_path / "local").iterdir())

    for arch in ("amd64", "arm64"):
        ok = {f"{tool}_SHA256_{arch.upper()}": s for tool, s in good.items()}
        assert build(arch, **ok) == (0, ["helm", "kubectl"])
        for one, value in ok.items():   # the other one is not what is pinned
            code, installed = build(arch, **{one: value})
            assert code != 0 and not installed
    assert build("s390x")[0] != 0
