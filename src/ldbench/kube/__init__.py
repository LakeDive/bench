"""Trino on Kubernetes: cluster type `kubernetes`, with nothing but a namespace-scoped service account.

A cluster section (in a cluster profile, reviewed like every other one):

    cluster:
      type: kubernetes
      workers: 4
      namespace: ldbench                 # created by the cluster admin (deploy/kubernetes/access/grant.sh)
      kubeconfig_env: LDBENCH_KUBECONFIG # variable holding the kubeconfig (its text or a file path); unset: the
                                         # usual kubectl lookup, or the pod's own service account in the cluster
      access: port-forward               # how ldbench reaches the pods: port-forward (from anywhere) or service
                                         # (ldbench runs in the cluster and resolves <svc>.<namespace>.svc)
      stack: {mode: namespace, storage: 50Gi, storage_class: null}
                                         # namespace: SeaweedFS + Iceberg REST catalog in the namespace;
                                         # external: LDBENCH_STACK=external and LDBENCH_S3_* (your own S3)
      image_pull_secrets: [regcred]      # private registries (the secrets exist in the namespace)
      pod_security_context: default      # default: uid/gid/fsGroup 1000; none: let the platform choose
                                         # (OpenShift restricted SCC); or a securityContext mapping
      chart: null                        # default the vendored trino chart (charts/); or a path,
                                         # {ref: oci://registry/charts/trino, version: 1.45.0} or {repo: https://..., version: ...}
      helm_values: {}                    # merged into the chart values (nodeSelector, tolerations, ...)
      loader: {workers: 0, memory: 10g}  # the cluster that writes datasets, when smaller than the measured one
      startup_timeout: 900
      lock_timeout: 14400                # how long a run waits for another one using the namespace

Every configuration gets a fresh Helm release with ldbench's rendered files (config.properties, worker config,
jvm.config, catalogs, access control, resource groups) as the pods' /etc/trino, as docker clusters mount them.
Targets with their own cluster section can differ in workers, helm_values and loader; the rest belongs to the namespace.
Images come from wherever the target says (official, LDBENCH_IMAGE_REGISTRY mirror, `image:` targets, the image
cache); the chart is vendored, so nothing needs the internet. Not supported here: profile mode (it attaches to
containers with docker).
"""

from __future__ import annotations

import atexit
import base64
import contextlib
import copy
import json
import logging
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..masking import MASK, mask_text, mask_tree
from ..util import StopWaiting, home, log, read_json, run, runtime, wait_until, write_json

CHART = Path(__file__).resolve().parent / "charts" / "trino-1.45.0.tgz"
FULLNAME = "ldbench-trino"   # the coordinator service; ldbench's rendered discovery.uri is http://ldbench-trino:8080
OPA = "ldbench-opa"
RECORDS = "kube-runs"          # in LDBENCH_HOME: the runs that use a namespace now
TMP_PREFIX = "ldbench-kube-"
STOP_WAIT = 60   # seconds a run has to end after SIGTERM
LABELS = {"app.kubernetes.io/part-of": "ldbench"}
DEFAULT_SECURITY = {"runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000}


# --------------------------------------------------------------------------- small helpers
def k8s_quantity(docker: str) -> str:
    """Docker memory sizes (10g, 512m, 4G) as Kubernetes quantities (10Gi, 512Mi); others unchanged."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kmgt])b?", str(docker).strip().lower())
    return f"{m.group(1)}{m.group(2).upper()}i" if m else str(docker).strip()


def label_value(text: str) -> str:
    """A label value: at most 63 of [A-Za-z0-9._-], starting and ending alphanumeric."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", text)[:63].strip("._-") or "run"


def image_ref(image: str) -> dict:
    """The chart's `image` values for a reference (registry ports and digests included)."""
    if "@" in image:
        repo, digest = image.split("@", 1)
        return {"repository": repo, "digest": digest}
    repo, _, tag = image.rpartition(":")
    if not repo or "/" in tag:   # no tag (a registry port is not one)
        return {"repository": image, "tag": "latest"}
    return {"repository": repo, "tag": tag}


def merge(base: dict, extra: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


_UNITS = {"": 1, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "Ki": 2**10, "Mi": 2**20, "Gi": 2**30,
          "Ti": 2**40, "P": 1e15, "Pi": 2**50}


def quantity(q: str) -> float:
    """A Kubernetes quantity as a number (CPUs or bytes): 500m -> 0.5, 5Gi -> 5368709120."""
    m = re.fullmatch(r"([0-9.]+)([a-zA-Z]*)", str(q).strip())
    if not m or m.group(2) not in _UNITS:
        raise ValueError(f"cannot read the quantity {q!r}")
    return float(m.group(1)) * _UNITS[m.group(2)]


def _no_template(data: dict[str, str]) -> dict[str, str]:
    for key, text in data.items():
        if "{{" in text:   # extraManifests go through Helm's tpl
            raise ValueError(f"{key} contains '{{{{', which Helm would treat as a template")
    return data


def configmap(name: str, data: dict[str, str]) -> dict:
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name, "labels": LABELS},
            "data": _no_template(data)}


def files_secret(name: str, files: dict[str, str | bytes]) -> dict:
    """Configuration files as a Secret, of any content: they can hold passwords, and base64 is no Helm template."""
    data = {k: base64.b64encode(v.encode() if isinstance(v, str) else v).decode() for k, v in files.items()}
    return {"apiVersion": "v1", "kind": "Secret", "type": "Opaque", "metadata": {"name": name, "labels": LABELS},
            "data": data}


def secret(name: str, data: dict[str, str]) -> dict:
    return {"apiVersion": "v1", "kind": "Secret", "type": "Opaque", "metadata": {"name": name, "labels": LABELS},
            "stringData": _no_template(data)}


def _now() -> float:
    """Seconds that also count while this machine sleeps (time.monotonic() stands still then on Linux)."""
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def image_etc(image: str) -> dict[str, bytes]:
    """The files of the image's /etc/trino (node.properties, log.properties, cache-manager-*.properties, ...): the
    mount of ldbench's rendered files would hide them, so the pods get a copy next to those. They can be anything
    (a keystore, an event listener with a password), so they are deployed as a Secret and never recorded."""
    if runtime() == "process":
        from .. import images

        root = images.pull(image).path("/etc/trino")
        return {p.name: p.read_bytes() for p in sorted(root.iterdir()) if p.is_file()}
    tmp = Path(tempfile.mkdtemp(prefix="ldbench-etc-"))
    cid = run(["docker", "create", image], capture=True).stdout.strip()
    try:
        run(["docker", "cp", "-q", f"{cid}:/etc/trino", str(tmp / "etc")], capture=True)
        return {p.name: p.read_bytes() for p in sorted((tmp / "etc").iterdir()) if p.is_file()}
    finally:
        run(["docker", "rm", cid], capture=True, check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def trino_values(*, image: str, workers: int, resources: dict, coordinator_etc: dict[str, str],
                 worker_etc: dict[str, str], etc: dict[str, bytes], catalogs: dict[str, str], label: str, pull_secrets: list[str],
                 security: dict | None, extra: dict | None) -> dict:
    """Values of the official chart that make the pods run ldbench's files: the chart's own /etc/trino (its
    config.properties with query.max-memory=4GB, its -Xmx8G jvm.config) moves to /etc/trino-chart, which nothing
    reads, and Secrets with ldbench's files over those of the image (`etc`) are mounted on /etc/trino and its
    catalog directory."""
    res: dict = {}
    if resources.get("memory"):
        res["memory"] = k8s_quantity(resources["memory"])
    if resources.get("cpus"):
        res["cpu"] = str(resources["cpus"])
    pod_res = {"requests": res, "limits": res} if res else {}

    def role(name: str) -> dict:
        return {"resources": pod_res,
                "secretMounts": [{"name": "ldbench-etc", "secretName": f"{FULLNAME}-{name}-etc", "path": "/etc/trino"},
                                 {"name": "ldbench-catalog", "secretName": f"{FULLNAME}-catalog",
                                  "path": "/etc/trino/catalog"}],
                "jvm": {"maxHeapSize": ""}}   # the chart's jvm.config is not used

    values: dict[str, Any] = {
        "fullnameOverride": FULLNAME,
        "image": image_ref(image),
        "imagePullSecrets": [{"name": n} for n in pull_secrets],
        "server": {"workers": workers, "config": {"path": "/etc/trino-chart"}},
        "catalogs": {},
        "coordinator": role("coordinator"),
        "worker": role("worker"),
        "extraManifests": [files_secret(f"{FULLNAME}-coordinator-etc", {**etc, **coordinator_etc}),
                           files_secret(f"{FULLNAME}-worker-etc", {**etc, **worker_etc}),
                           files_secret(f"{FULLNAME}-catalog", catalogs)],
        "commonLabels": {**LABELS, "ldbench/label": label_value(label)},
    }
    if security is not None:
        values["securityContext"] = security
    return merge(values, extra)


def recorded_values(values: dict, rendered: dict[str, dict[str, str]]) -> dict:
    """The Helm values for result.json, without secrets: `rendered` (Secret name -> file -> text) are the files
    ldbench wrote, shown with secret settings masked; of any other file only the name is kept."""
    out = mask_tree(values)
    for m in out.get("extraManifests") or []:
        if isinstance(m, dict) and m.get("kind") == "Secret":
            texts = rendered.get((m.get("metadata") or {}).get("name") or "", {})
            m["stringData"] = {k: mask_text(texts[k]) if k in texts else MASK
                               for k in {**(m.pop("data", None) or {}), **(m.get("stringData") or {})}}
    return out


# --------------------------------------------------------------------------- the namespace
class Kube:
    """kubectl / helm in one namespace with the cluster section's credential, plus the port-forwards of a run."""

    def __init__(self, cluster: dict):
        self.cluster = cluster
        self.namespace = str(cluster.get("namespace") or "ldbench")
        if not re.fullmatch(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?", self.namespace):
            raise ValueError(f"invalid namespace {self.namespace!r}")
        self.release = str(cluster.get("release") or "ldbench")
        self.access = str(cluster.get("access") or "port-forward")
        if self.access not in ("port-forward", "service"):
            raise ValueError("cluster.access must be port-forward or service")
        self.pull_secrets = [str(s) for s in cluster.get("image_pull_secrets") or []]
        sec = cluster.get("pod_security_context", "default")
        self.security: dict | None = (DEFAULT_SECURITY if sec in (None, "default") else
                                      {} if sec == "none" else dict(sec))
        self.timeout = int(cluster.get("startup_timeout", 900))
        self.env: dict[str, str] = {}
        for tool in ("kubectl", "helm"):
            if not shutil.which(tool):
                raise RuntimeError(f"cluster type kubernetes needs {tool} on the PATH")
        self.owner = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._record: Path | None = None   # what `ldbench request cleanup` needs if this run is killed
        self._left: set[str] = set()   # what is, or may be, in the namespace and has to go: "Trino", "OPA"
        self._tmp: Path | None = None   # files with secrets: the kubeconfig, Helm values
        self._kubeconfig()
        self._forwards: dict[str, _Forward] = {}
        self.stack_ready = False
        self.lock_timeout = float(cluster.get("lock_timeout", 4 * 3600))
        self._lock_owner: str | None = None
        self._confirmed = 0.0   # _now() of the last heartbeat that was written
        self._lost: str | None = None   # why this run no longer owns the namespace
        self.ending = False   # interrupt() was called: nothing new is deployed
        self._children: dict[subprocess.Popen, bool] = {}   # running kubectl and helm -> does it deploy
        self._heartbeat = threading.Event()   # set: no more heartbeats

    def _kubeconfig(self) -> None:
        var = self.cluster.get("kubeconfig_env") or "LDBENCH_KUBECONFIG"
        value = os.environ.get(var)
        if value is None:
            return   # kubectl's own lookup ($KUBECONFIG, ~/.kube/config, or the pod's service account)
        if not value.strip():   # a CI secret that is missing: never fall back to a credential nobody named
            raise ValueError(f"{var} is set but empty: give it the kubeconfig of the namespace's service account, or "
                             "unset it to use kubectl's own lookup")
        if "\n" in value.strip() or "apiVersion" in value or value.lstrip().startswith("{"):
            self.env["KUBECONFIG"] = str(self._secret_file("kubeconfig", value))
            return
        try:
            found = Path(value.strip()).expanduser().is_file()   # a file variable (GitLab) or a path
        except (OSError, RuntimeError, ValueError):   # its message would hold the value, which may be a token
            found = False
        if not found:
            raise ValueError(f"{var} is neither a kubeconfig nor the path of one (its value is not shown here)")
        self.env["KUBECONFIG"] = str(Path(value.strip()).expanduser())

    def _tmp_dir(self) -> Path:
        if not self._tmp:
            self._tmp = Path(tempfile.mkdtemp(prefix=TMP_PREFIX))
            self._remember()   # before anything is written to it
        return self._tmp

    def _secret_file(self, name: str, text: str) -> Path:
        """A file only this user can read, removed when the run ends."""
        path = self._tmp_dir() / name
        path.unlink(missing_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
        return path

    def _env(self) -> dict[str, str]:
        return {**os.environ, **self.env}

    def kubectl(self, *args: str, input: str | None = None, check: bool = True,
                timeout: float | None = 600) -> subprocess.CompletedProcess:
        if args[0] in ("apply", "delete"):
            self._check_owner()
        r = self._run(["kubectl", "--namespace", self.namespace, *args], input, timeout,
                      deploys=args[0] in ("apply", "rollout"))
        if check and r.returncode != 0:
            raise RuntimeError(f"kubectl {' '.join(args[:3])} failed: {(r.stderr or r.stdout).strip()[-2000:]}")
        return r

    def helm(self, *args: str, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
        self._check_owner()
        if args[0] == "install":
            self._left.add("Trino")
        r = self._run(["helm", *args, "--namespace", self.namespace], None, timeout, deploys=args[0] == "install")
        if check and r.returncode != 0:
            raise RuntimeError(f"helm {args[0]} failed: {(r.stderr or r.stdout).strip()[-3000:]}")
        return r

    def _run(self, cmd: list[str], input: str | None, timeout: float | None,
             deploys: bool) -> subprocess.CompletedProcess:
        """subprocess.run, but interrupt() can end it from another thread, and output that is not UTF-8 (a pod's
        log) is no error."""
        log.debug("$ %s", " ".join(cmd))
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              errors="replace", env=self._env()) as p:
            self._children[p] = deploys
            try:
                if self._lost or (deploys and self.ending):   # since the checks of the caller
                    p.kill()
                out, err = p.communicate(input, timeout=timeout)
            except BaseException:
                p.kill()
                raise
            finally:
                self._children.pop(p, None)
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)

    def interrupt(self) -> None:
        """End what other threads do in the namespace, so the run can end: no new deployment, the running ones and
        the connections are cut. After the lock was lost this ends every command."""
        self.ending = True
        for p, deploys in list(self._children.items()):
            if deploys or self._lost:
                p.kill()
        for name in list(self._forwards):
            self.stop_forward(name)

    def apply(self, manifests: list[dict]) -> None:
        self.kubectl("apply", "-f", "-", input=json.dumps({"apiVersion": "v1", "kind": "List", "items": manifests}))

    def url(self, name: str, service: str, port: int) -> str:
        """How ldbench reaches a service of the namespace: a port-forward on 127.0.0.1, or the service name."""
        self._check_owner()
        if self.ending:
            raise StopWaiting("the run is ending")
        if self.access == "service":
            return f"http://{service}.{self.namespace}.svc:{port}"
        self.stop_forward(name)
        fw = _Forward(self, name, f"svc/{service}", port)
        self._forwards[name] = fw
        if self.ending:   # since the check above: interrupt() may have missed this forward
            self.stop_forward(name)
            raise StopWaiting("the run is ending")
        return fw.start()

    def stop_forward(self, name: str) -> None:
        fw = self._forwards.pop(name, None)
        if fw:
            fw.stop()

    # ----------------------------------------------------------------- one run at a time per namespace
    LOCK = "ldbench-lock"
    STALE = 600     # seconds without a change after which a waiting run counts a lock as left by a killed run
    BEAT = 60       # seconds between heartbeats
    GRACE = 60      # seconds a run that lost the namespace has to end
    GIVE_UP = 420   # a run that could not write a heartbeat for this long stops, before others see a stale lock

    def acquire(self) -> None:
        """Wait until no other run uses the namespace, then hold it (a ConfigMap with a heartbeat): runs share one
        release name, and every run removes what an earlier one left behind. Every change of an existing lock names
        the version it was read at, so the API server lets only one of several waiting runs take it. A lock is stale
        when this run saw no change of it for STALE seconds of its own clock: the clocks of two machines can differ."""
        owner = self.owner
        self._tmp_dir()
        deadline = _now() + self.lock_timeout
        seen, since = "", 0.0   # the lock's version and when this run first saw it
        while True:
            started = _now()
            r = self.kubectl("create", "configmap", self.LOCK, f"--from-literal=owner={owner}",
                             f"--from-literal=heartbeat={int(time.time())}", check=False)
            if r.returncode == 0:
                break
            lock, err = self._read_lock()
            if lock:
                data = lock.get("data") or {}
                holder = data.get("owner")
                if holder == owner:   # the answer to an earlier request got lost, the request did not
                    break
                if (version := lock["metadata"]["resourceVersion"]) != seen:
                    if not seen and holder:
                        log.info("namespace %s is used by another run (%s); waiting", self.namespace, holder)
                    seen, since = version, _now()
                if not holder or _now() - since > self.STALE:   # a finished run leaves the lock without an owner
                    if holder:
                        log.warning("namespace %s: taking over the lock of %s (no heartbeat for %.0f s)",
                                    self.namespace, holder, _now() - since)
                    err = self._write_lock(lock, owner, int(time.time()))
                    if err is None:
                        break
                    if "Conflict" in err or "NotFound" in err:
                        continue   # another waiting run was faster: look again
                    raise RuntimeError(f"cannot lock namespace {self.namespace}: {err}")
            elif "NotFound" not in err or "AlreadyExists" not in (r.stderr or ""):
                # it cannot be created: no permission, no such namespace, no connection
                raise RuntimeError(f"cannot lock namespace {self.namespace}: "
                                   f"{(r.stderr or '').strip() if 'NotFound' in err else err}")
            if _now() > deadline:
                raise RuntimeError(f"namespace {self.namespace} stayed in use for {self.lock_timeout:.0f} s")
            time.sleep(20)
        self._confirmed = started
        self._lock_owner = owner
        threading.Thread(target=self._beat, name="ldbench-lock", daemon=True).start()

    def _read_lock(self) -> tuple[dict | None, str]:
        """The lock's ConfigMap, or None and kubectl's error."""
        r = self.kubectl("get", "configmap", self.LOCK, "-o", "json", check=False, timeout=30)
        return (json.loads(r.stdout), "") if r.returncode == 0 else (None, (r.stderr or "").strip())

    def _write_lock(self, lock: dict, owner: str, heartbeat: int) -> str | None:
        """Change the lock only if it is still as read (its resourceVersion); returns kubectl's error, None when it
        is written."""
        new = {"apiVersion": "v1", "kind": "ConfigMap",
               "metadata": {"name": self.LOCK, "namespace": self.namespace,
                            "resourceVersion": lock["metadata"]["resourceVersion"]},
               "data": {"owner": owner, "heartbeat": str(heartbeat)}}
        r = self.kubectl("replace", "-f", "-", input=json.dumps(new), check=False, timeout=30)
        return None if r.returncode == 0 else (r.stderr or r.stdout or "").strip() or "kubectl replace failed"

    def _beat(self) -> None:
        wait = self.BEAT
        while not self._heartbeat.wait(wait):
            started = _now()
            why = None
            try:
                why = self._renew()
            except Exception as e:  # noqa: BLE001 - e.g. a timeout; tried again until GIVE_UP
                why = str(e)
            if self._heartbeat.is_set():   # the run ended meanwhile and gave the lock back
                return
            if self._lost:
                self._stop_run()
                return
            if why is None:
                self._confirmed, wait = started, self.BEAT
                continue
            log.debug("namespace %s: no heartbeat (%s)", self.namespace, why)
            wait = min(5, self.BEAT)
            if _now() - self._confirmed > self.GIVE_UP:
                self._lost = f"no heartbeat could be written for {self.GIVE_UP} s ({why[-300:]})"
                self._stop_run()
                return

    def _renew(self) -> str | None:
        """Write a heartbeat if the lock is still this run's. None: written; else why not (_lost is set when another
        run has the lock)."""
        lock, err = self._read_lock()
        if lock is None and "NotFound" not in err:
            return err or "kubectl get failed"
        holder = ((lock or {}).get("data") or {}).get("owner")
        if lock is None or holder != self._lock_owner:
            self._lost = f"another run took it over ({holder})" if holder else "its lock was removed"
            return self._lost
        return self._write_lock(lock, holder, int(time.time()))

    def _check_owner(self) -> None:
        """Refuse to touch the namespace once it may belong to another run."""
        if self._lost:
            raise RuntimeError(f"this run no longer owns namespace {self.namespace}: {self._lost}")
        if self._lock_owner and _now() - self._confirmed > self.STALE:   # e.g. this machine was suspended
            raise RuntimeError(f"this run may no longer own namespace {self.namespace}: its last heartbeat is more "
                               f"than {self.STALE} s old")

    def _stop_run(self) -> None:
        """The namespace may be another run's now: cut the connections, so no statement of this run reaches the other
        one's Trino, end what is being deployed, and end the run as a cancelled job ends. _check_owner keeps its
        cleanup away from the namespace."""
        log.error("namespace %s: stopping this run, %s. What it deployed is left to the next run in the namespace",
                  self.namespace, self._lost)
        self.interrupt()
        sig = signal.SIGTERM if callable(signal.getsignal(signal.SIGTERM)) else signal.SIGINT
        signal.pthread_kill(threading.main_thread().ident, sig)
        if not self._heartbeat.wait(self.GRACE):   # set by close(): a worker thread (a dataset build) still runs
            log.error("namespace %s: this run did not end within %s s; exiting", self.namespace, self.GRACE)
            self.interrupt()
            self._forget()
            logging.shutdown()
            os._exit(1)

    def release_lock(self) -> None:
        if not self._lock_owner:
            return
        self._heartbeat.set()
        try:
            for _ in range(0 if self._lost else 2):   # the second time when a last heartbeat was being written
                lock, _err = self._read_lock()
                if not lock or (lock.get("data") or {}).get("owner") != self._lock_owner:
                    break
                if self._write_lock(lock, "", 0) is None:   # free, for the next run to take
                    break
        except subprocess.TimeoutExpired as e:
            log.warning("namespace %s: could not give the lock back (%s)", self.namespace, e)
        self._lock_owner = None

    def _remember(self) -> None:
        """Note this run on this machine, so `ldbench request cleanup` can remove what it leaves when it is killed."""
        self._record = home() / RECORDS / f"{self.owner}.json"
        write_json(self._record, {
            "owner": self.owner, "host": socket.gethostname(), "pid": os.getpid(),
            "started": _process_start(os.getpid()), "job": ci_job(), "tmp": str(self._tmp),
            "cluster": {"type": "kubernetes", "namespace": self.namespace, "release": self.release,
                        "kubeconfig_env": self.cluster.get("kubeconfig_env")}})

    def _forget(self) -> None:
        """Remove what this run keeps on this machine: the files with secrets and the note of _remember."""
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None
        if self._record:
            self._record.unlink(missing_ok=True)
            self._record = None

    def adopt(self, owner: str) -> bool:
        """Take the lock over from a run of this machine that was killed; False when the lock is not its any more."""
        me = self.owner
        self._tmp_dir()   # and with it the note of this process, which holds the lock from now on
        for _ in range(3):
            started = _now()
            lock, err = self._read_lock()
            if lock is None and "NotFound" not in err:
                raise RuntimeError(f"cannot read the lock of namespace {self.namespace}: {err}")
            if ((lock or {}).get("data") or {}).get("owner") != owner:
                return False
            err = self._write_lock(lock, me, int(time.time()))
            if err is None:
                self._lock_owner, self._confirmed = me, started
                self._left = {"Trino", "OPA"}
                return True
        raise RuntimeError(f"cannot take over the lock of namespace {self.namespace}: {err}")

    def close(self) -> None:
        for name in list(self._forwards):
            self.stop_forward(name)
        if self._left and self._lock_owner and not self._lost:
            # e.g. a second Ctrl-C ended the removal. The lock keeps the next run from starting next to what is left
            log.warning("namespace %s: %s could not be removed, so its lock stays. `ldbench request cleanup` removes "
                        "both, or the next run after %d minutes", self.namespace, " and ".join(sorted(self._left)),
                        self.STALE // 60)
            self._heartbeat.set()
            self._lock_owner = self._record = None   # _forget keeps the note
        self.release_lock()
        self._forget()

    # ----------------------------------------------------------------- stack
    def stack_manifests(self, keys: tuple[str, str], storage_size: str, storage_class: str | None) -> list[dict]:
        from .. import stack

        access, secret_key = keys
        s3_json = json.dumps({"identities": [{"name": "ldbench",
                                              "credentials": [{"accessKey": access, "secretKey": secret_key}],
                                              "actions": ["Admin", "Read", "Write", "List", "Tagging"]}]})
        pull = [{"name": n} for n in self.pull_secrets]
        sec = self.security or {}

        def pvc(name: str, size: str) -> dict:
            spec: dict = {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": size}}}
            if storage_class:
                spec["storageClassName"] = storage_class
            return {"apiVersion": "v1", "kind": "PersistentVolumeClaim",
                    "metadata": {"name": name, "labels": LABELS}, "spec": spec}

        def deployment(name: str, container: dict, volumes: list[dict]) -> dict:
            labels = {**LABELS, "app.kubernetes.io/name": name}
            return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "labels": labels},
                    "spec": {"replicas": 1, "strategy": {"type": "Recreate"},
                             "selector": {"matchLabels": {"app.kubernetes.io/name": name}},
                             "template": {"metadata": {"labels": labels},
                                          "spec": {"securityContext": sec, "imagePullSecrets": pull,
                                                   "automountServiceAccountToken": False,
                                                   "containers": [container], "volumes": volumes}}}}

        def service(name: str, port: int) -> dict:
            return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "labels": LABELS},
                    "spec": {"selector": {"app.kubernetes.io/name": name},
                             "ports": [{"name": "http", "port": port, "targetPort": port}]}}

        # SeaweedFS stops at -volume.max volumes of 1 GiB: enough for the whole disk, plus volumes that are not full yet
        volumes = max(200, math.ceil(quantity(storage_size) / 2**30) + 50)
        storage = {"name": "seaweedfs", "image": stack.SEAWEEDFS_IMAGE,
                   "args": ["server", "-dir=/data", "-ip=$(POD_IP)", "-ip.bind=0.0.0.0", "-s3", "-s3.port=8333",
                            "-s3.config=/etc/seaweedfs/s3.json", f"-volume.max={volumes}",
                            "-master.volumeSizeLimitMB=1024"],
                   "env": [{"name": "POD_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}}],
                   "ports": [{"containerPort": 8333}], "readinessProbe": {"tcpSocket": {"port": 8333}},
                   "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}, "limits": {"cpu": "2", "memory": "2Gi"}},
                   "volumeMounts": [{"name": "data", "mountPath": "/data"},
                                    {"name": "config", "mountPath": "/etc/seaweedfs", "readOnly": True}]}
        catalog = {"name": "rest", "image": stack.REST_CATALOG_IMAGE,
                   "env": [{"name": "CATALOG_URI", "value": "jdbc:sqlite:/state/catalog.db"},
                           {"name": "CATALOG_WAREHOUSE", "value": "s3://warehouse/"},
                           {"name": "CATALOG_IO__IMPL", "value": "org.apache.iceberg.aws.s3.S3FileIO"},
                           {"name": "CATALOG_S3_ENDPOINT", "value": "http://storage:8333"},
                           {"name": "CATALOG_S3_PATH__STYLE__ACCESS", "value": "true"},
                           {"name": "AWS_REGION", "value": "us-east-1"}],
                   "envFrom": [{"secretRef": {"name": "ldbench-stack-keys"}}],
                   "ports": [{"containerPort": 8181}],
                   "readinessProbe": {"httpGet": {"path": "/v1/config", "port": 8181}},
                   "resources": {"requests": {"cpu": "250m", "memory": "512Mi"}, "limits": {"cpu": "1", "memory": "1Gi"}},
                   "volumeMounts": [{"name": "state", "mountPath": "/state"}]}
        return [
            secret("ldbench-stack", {"s3.json": s3_json}),
            secret("ldbench-stack-keys", {"AWS_ACCESS_KEY_ID": access, "AWS_SECRET_ACCESS_KEY": secret_key}),
            pvc("ldbench-storage", storage_size), pvc("ldbench-catalog", "1Gi"),
            deployment("storage", storage, [
                {"name": "data", "persistentVolumeClaim": {"claimName": "ldbench-storage"}},
                {"name": "config", "secret": {"secretName": "ldbench-stack", "items": [{"key": "s3.json",
                                                                                        "path": "s3.json"}]}}]),
            service("storage", 8333),
            deployment("catalog", catalog, [{"name": "state", "persistentVolumeClaim": {"claimName": "ldbench-catalog"}}]),
            service("catalog", 8181),
        ]

    def _stack_keys(self) -> tuple[str, str]:
        """The keys of an existing stack (its data stays readable), else new random ones. Only "not found" means there
        is none: new keys over existing ones would lock everyone out of the data."""
        r = self.kubectl("get", "secret", "ldbench-stack-keys", "-o", "json", check=False)
        if r.returncode == 0:
            data = json.loads(r.stdout).get("data") or {}
            return (base64.b64decode(data["AWS_ACCESS_KEY_ID"]).decode(),
                    base64.b64decode(data["AWS_SECRET_ACCESS_KEY"]).decode())
        if "NotFound" not in (r.stderr or ""):
            raise RuntimeError(f"cannot read the storage keys of namespace {self.namespace}: "
                               f"{(r.stderr or '').strip()[-500:]}")
        return "ldbench", secrets.token_urlsafe(24)

    def ensure_stack(self) -> None:
        """Point ldbench at the run's stack: deploy it into the namespace (mode namespace) or use the external one."""
        from .. import stack

        spec = self.cluster.get("stack") or {}
        mode = spec.get("mode", "namespace") if isinstance(spec, dict) else str(spec)
        if mode == "external":
            self.remove_leftovers()
            if not stack.EXTERNAL:
                raise ValueError("cluster.stack.mode external needs LDBENCH_STACK=external and LDBENCH_S3_* / "
                                 "LDBENCH_CATALOG_URI (see stack.py)")
            self.stack_ready = True
            return
        if mode != "namespace":
            raise ValueError("cluster.stack.mode must be namespace or external")
        self.remove_leftovers()
        keys = self._stack_keys()
        self.apply(self.stack_manifests(keys, str(spec.get("storage") or "50Gi"), spec.get("storage_class")))
        for name in ("storage", "catalog"):
            self.kubectl("rollout", "status", f"deployment/{name}", f"--timeout={self.timeout}s",
                         timeout=self.timeout + 30)
        s3 = self.url("storage", "storage", 8333)
        catalog = self.url("catalog", "catalog", 8181)
        stack.configure(stack.StackInfo(s3_endpoint_internal="http://storage:8333", s3_endpoint_host=s3,
                                        catalog_uri_internal="http://catalog:8181", catalog_uri_host=catalog,
                                        access_key=keys[0], secret_key=keys[1]))
        stack.up()   # waits for both and creates the buckets
        self.stack_ready = True

    # ----------------------------------------------------------------- Trino
    def _chart_args(self) -> list[str]:
        """The vendored chart, a path, {repo: https://..., version} or {ref: oci://..., version}."""
        chart = self.cluster.get("chart")
        if not chart:
            return [str(CHART)]
        if isinstance(chart, dict):
            version = ["--version", str(chart["version"])] if chart.get("version") else []
            if chart.get("ref"):
                return [str(chart["ref"]), *version]
            return ["trino", "--repo", str(chart["repo"]), *version]
        return [str(Path(str(chart)).expanduser())]

    def check_quota(self, pods: int, limits: dict, wait: float = 120) -> None:
        """Fail early when the namespace's ResourceQuota cannot admit the release's pods (Helm would otherwise wait
        out its whole timeout for pods the quota keeps refusing). Pods of the previous release still terminating
        count against the quota, so this waits up to `wait` seconds for room first."""
        deadline = time.monotonic() + wait
        while True:
            try:
                self._fits_quota(pods, limits)
                return
            except RuntimeError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(5)

    def _limitrange_defaults(self) -> dict:
        """The default container limits a LimitRange gives pods that set none."""
        r = self.kubectl("get", "limitrange", "-o", "json", check=False)
        out: dict = {}
        for lr in json.loads(r.stdout).get("items") or [] if r.returncode == 0 else []:
            for lim in (lr.get("spec") or {}).get("limits") or []:
                if lim.get("type") == "Container":
                    out.update(lim.get("default") or {})
        return out

    def _fits_quota(self, pods: int, limits: dict) -> None:
        r = self.kubectl("get", "resourcequota", "-o", "json", check=False)
        if r.returncode != 0:
            return
        limits = {**self._limitrange_defaults(), **limits}
        for q in json.loads(r.stdout).get("items") or []:
            hard, used = (q.get("status") or {}).get("hard") or {}, (q.get("status") or {}).get("used") or {}
            for key, per_pod in (("limits.cpu", limits.get("cpu")), ("limits.memory", limits.get("memory")),
                                 ("requests.cpu", limits.get("cpu")), ("requests.memory", limits.get("memory")),
                                 ("pods", 1)):
                if key not in hard or per_pod is None:
                    continue
                need = pods * quantity(str(per_pod))
                left = quantity(hard[key]) - quantity(used.get(key, "0"))
                if need > left:
                    raise RuntimeError(
                        f"namespace {self.namespace}: quota {q['metadata']['name']} has {key} {hard[key]} of which "
                        f"{used.get(key, '0')} is used; {pods} Trino pods need {pods} x {per_pod}. Lower the "
                        "profile's resources or workers, or ask the cluster admin for a larger quota")

    def remove_leftovers(self) -> None:
        """What a killed run left in the namespace (its release, its OPA): it would take quota and slots."""
        self.uninstall()
        self._delete_opa()

    def _delete_opa(self) -> bool:
        self._left.add("OPA")
        r = self.kubectl("delete", f"deployment/{OPA}", f"service/{OPA}", f"configmap/{OPA}-policy", "--ignore-not-found",
                         "--wait=true", check=False)
        if r.returncode != 0:
            log.warning("namespace %s: OPA could not be removed: %s", self.namespace, (r.stderr or "").strip()[-1000:])
            return False
        self._left.discard("OPA")
        return True

    def uninstall(self, timeout: str = "5m") -> bool:
        """Remove the release if there is one; False (and a warning) when that failed."""
        self._left.add("Trino")
        r = self.helm("uninstall", self.release, "--wait", "--timeout", timeout, check=False)
        text = (r.stderr or r.stdout or "").strip()
        if r.returncode == 0 or "not found" in text:
            self._left.discard("Trino")
            return True
        log.warning("namespace %s: release %s could not be removed: %s", self.namespace, self.release, text[-1000:])
        return False

    def deploy_trino(self, values: dict) -> str:
        """A fresh release with these values; returns the coordinator URL once Helm sees the pods ready."""
        self.stop_forward("trino")
        self.uninstall()   # a release left by a run that was killed
        workers = int((values.get("server") or {}).get("workers") or 0)
        self.check_quota(workers + 1, ((values.get("coordinator") or {}).get("resources") or {}).get("limits") or {})
        f = self._secret_file("values.json", json.dumps(values))   # holds the S3 keys
        try:
            log.info("helm install %s (%s) into namespace %s", self.release, self._chart_args()[0], self.namespace)
            self.helm("install", self.release, *self._chart_args(), "-f", str(f), "--wait",
                      "--timeout", f"{self.timeout}s", timeout=self.timeout + 120)
        except BaseException:   # also a cancelled job (SIGTERM -> SystemExit) in the middle of --wait
            self.save_logs(None)
            raise
        finally:
            f.unlink(missing_ok=True)
        return self.url("trino", FULLNAME, 8080)

    def placement(self) -> dict[str, str]:
        """Node of every Trino pod (recorded per configuration: different placements are visible in the results)."""
        r = self.kubectl("get", "pods", "-l", f"app.kubernetes.io/instance={self.release}", "-o", "json", check=False)
        if r.returncode != 0:
            return {}
        return {p["metadata"]["name"]: (p.get("spec") or {}).get("nodeName", "")
                for p in json.loads(r.stdout).get("items") or []}

    def save_logs(self, workdir: Path | None) -> None:
        r = self.kubectl("get", "pods", "-l", f"app.kubernetes.io/instance={self.release}", "-o", "name", check=False)
        for pod in (r.stdout or "").split():
            out = self.kubectl("logs", pod, "--all-containers", "--tail", "20000", check=False)
            text = out.stdout or out.stderr or ""
            if workdir:
                (workdir / f"{pod.split('/', 1)[-1]}.log").write_text(text, encoding="utf-8")
            else:
                log.error("%s last log lines:\n%s", pod, "\n".join(text.splitlines()[-40:]))

    def teardown_trino(self, workdir: Path) -> None:
        self._check_owner()
        try:
            self.save_logs(workdir)
        except Exception as e:  # noqa: BLE001 - e.g. a full disk; the release must go anyway
            log.warning("could not save the logs of the pods: %s", e)
        finally:
            self.stop_forward("trino")
            self.uninstall()

    # ----------------------------------------------------------------- OPA
    def deploy_opa(self, image: str, policy: str) -> tuple[str, str]:
        """OPA with the policy next to Trino; returns its URL for Trino and its metrics URL for ldbench."""
        labels = {**LABELS, "app.kubernetes.io/name": OPA}
        self._left.add("OPA")
        self.apply([
            configmap(f"{OPA}-policy", {"policy.rego": policy}),
            {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": OPA, "labels": labels},
             "spec": {"replicas": 1, "selector": {"matchLabels": {"app.kubernetes.io/name": OPA}},
                      "template": {"metadata": {"labels": labels,
                                                "annotations": {"ldbench/started": str(time.time())}},
                                   "spec": {"securityContext": self.security or {},
                                            "imagePullSecrets": [{"name": n} for n in self.pull_secrets],
                                            "automountServiceAccountToken": False,
                                            "containers": [{
                                                "name": "opa", "image": image,
                                                "args": ["run", "--server", "--addr=0.0.0.0:8181", "--log-level=error",
                                                         "/policy/policy.rego"],
                                                "ports": [{"containerPort": 8181}],
                                                "readinessProbe": {"httpGet": {"path": "/health", "port": 8181}},
                                                "resources": {"requests": {"cpu": "500m", "memory": "256Mi"},
                                                              "limits": {"cpu": "2", "memory": "1Gi"}},
                                                "volumeMounts": [{"name": "policy", "mountPath": "/policy"}]}],
                                            "volumes": [{"name": "policy",
                                                         "configMap": {"name": f"{OPA}-policy"}}]}}}},
            {"apiVersion": "v1", "kind": "Service", "metadata": {"name": OPA, "labels": LABELS},
             "spec": {"selector": {"app.kubernetes.io/name": OPA},
                      "ports": [{"name": "http", "port": 8181, "targetPort": 8181}]}},
        ])
        self.kubectl("rollout", "status", f"deployment/{OPA}", "--timeout=300s", timeout=330)
        return f"http://{OPA}:8181", self.url("opa", OPA, 8181) + "/metrics"

    def remove_opa(self, workdir: Path) -> None:
        self._check_owner()
        try:
            r = self.kubectl("logs", f"deployment/{OPA}", "--tail", "20000", check=False)
            if r.returncode == 0:
                (workdir / f"{OPA}.log").write_text(r.stdout, encoding="utf-8")
        except Exception as e:  # noqa: BLE001 - as in teardown_trino
            log.warning("could not save the log of OPA: %s", e)
        finally:
            self.stop_forward("opa")
            self._delete_opa()


class _Forward:
    """kubectl port-forward to a service on a free loopback port, started again when it drops (a pod restart, the
    kubelet's idle timeout) until stopped."""

    def __init__(self, kube: Kube, name: str, resource: str, port: int):
        self.kube, self.name, self.resource, self.port = kube, name, resource, port
        self.local = _free_port()
        self.proc: subprocess.Popen | None = None
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._loop, name=f"forward-{name}", daemon=True)
        self.last_error = ""
        self._lock = threading.Lock()   # stop() and starting the next kubectl never interleave

    def _loop(self) -> None:
        while True:
            with self._lock:
                if self.stopped.is_set():
                    return
                self.proc = subprocess.Popen(
                    ["kubectl", "--namespace", self.kube.namespace, "port-forward", "--address", "127.0.0.1",
                     self.resource, f"{self.local}:{self.port}"],
                    env=self.kube._env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            _, err = self.proc.communicate()
            self.last_error = (err or "").strip()[-500:]
            if not self.stopped.is_set():
                log.debug("port-forward %s ended (%s); starting it again", self.name, self.last_error)
                time.sleep(1)

    def start(self) -> str:
        self.thread.start()

        def listening() -> bool:
            with socket.socket() as s:
                s.settimeout(1)
                return s.connect_ex(("127.0.0.1", self.local)) == 0

        try:
            wait_until(listening, 60, interval=0.5, what=f"port-forward {self.name} ({self.resource})")
        except TimeoutError as e:
            self.stop()
            raise RuntimeError(f"{e}: {self.last_error}") from e
        return f"http://127.0.0.1:{self.local}"

    def stop(self) -> None:
        with self._lock:
            self.stopped.set()
            proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


# --------------------------------------------------------------------------- one per run
_sessions: dict[str, Kube] = {}
_lock = threading.Lock()


# settings of a namespace, with their defaults: the targets of a run share one release, stack and connection
_SHARED = {"release": "ldbench", "access": "port-forward", "stack": {}, "image_pull_secrets": [],
           "pod_security_context": "default", "chart": None, "startup_timeout": 900, "lock_timeout": 14400}


def _refuse_mixed(a: dict, b: dict) -> None:
    """Refuse what one run cannot do with two cluster sections, instead of ignoring one of them."""
    def place(c: dict) -> tuple:
        return c.get("namespace") or "ldbench", c.get("kubeconfig_env") or "LDBENCH_KUBECONFIG"

    def stack_of(c: dict) -> dict:
        spec = c.get("stack") or {}
        spec = {"mode": spec} if isinstance(spec, str) else spec
        return {"mode": "namespace", "storage": "50Gi", **{k: v for k, v in spec.items() if v is not None}}

    if place(a) != place(b):
        if {stack_of(a)["mode"], stack_of(b)["mode"]} != {"external"}:
            raise ValueError("the kubernetes clusters of a run are in different namespaces, but each namespace has its "
                             "own storage and catalog: use one namespace, or `stack: {mode: external}` in all of them")
        return
    differ = [k for k, default in _SHARED.items()
              if (stack_of(a) != stack_of(b) if k == "stack" else (a.get(k) or default) != (b.get(k) or default))]
    if differ:
        raise ValueError(f"the kubernetes clusters of a run in namespace {place(a)[0]} differ in {', '.join(differ)}, "
                         "which they share: only workers, helm_values and loader can differ")


def get(cluster: dict) -> Kube:
    """The run's Kube for this cluster section (one per namespace and credential), closed when ldbench exits."""
    key = json.dumps([cluster.get("namespace") or "ldbench", cluster.get("kubeconfig_env") or "LDBENCH_KUBECONFIG"])
    with _lock:
        for k in _sessions.values():
            _refuse_mixed(k.cluster, cluster)
        if key not in _sessions:
            if not _sessions:
                atexit.register(close_all)
                _exit_on_sigterm()
            _sessions[key] = Kube(cluster)
        return _sessions[key]


def _exit_on_sigterm() -> None:
    """A cancelled CI job sends SIGTERM: unwind like Ctrl-C, so the release is uninstalled and the port-forwards
    stop (Python's default for SIGTERM skips both)."""
    if threading.current_thread() is not threading.main_thread():
        return
    if signal.getsignal(signal.SIGTERM) in (signal.SIG_DFL, None):
        def stop(signum, frame):
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGTERM, stop)


def prepare(cluster: dict) -> Kube:
    """Before anything of a run touches the stack: the namespace is this run's and its stack (or the external
    one) is ready."""
    k = get(cluster)
    if not k.stack_ready:
        if not k._lock_owner:
            k.acquire()
        k.ensure_stack()
    return k


def interrupt_all() -> None:
    """The run was cancelled while other threads deploy or query (a dataset build): cut them off, so that they end and
    the process can. The release goes at once, which also ends a query that runs without a port-forward."""
    for k in list(_sessions.values()):
        k.interrupt()
        try:
            if k._lock_owner:
                k.uninstall()
        except RuntimeError as e:   # the lock was lost
            log.warning("%s", e)


def ci_job() -> str:
    """The CI job this process belongs to; empty outside CI. The jobs of a matrix differ only in their runner."""
    env = os.environ.get
    if not env("CI_JOB_ID") and not env("GITHUB_RUN_ID"):
        return ""
    return env("CI_JOB_ID") or "/".join(env(k, "") for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB",
                                                             "RUNNER_NAME"))


def _process_start(pid: int) -> str:
    """When a process started, to tell it from a later one with the same number; empty when it does not run."""
    if sys.platform == "linux":
        try:
            stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            return ""
        return "" if stat[0] == "Z" else stat[19]
    r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], check=False, capture_output=True, text=True)
    return r.stdout.strip()


def _descendants(pid: int) -> list[int]:
    """The processes a process started (kubectl, helm), and theirs."""
    if sys.platform == "linux":
        parents = []
        for stat in Path("/proc").glob("[0-9]*/stat"):
            with contextlib.suppress(OSError):   # it ended meanwhile
                parents.append((int(stat.parent.name), int(stat.read_text().rsplit(")", 1)[1].split()[1])))
    else:
        r = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], check=False, capture_output=True, text=True)
        parents = [(int(a), int(b)) for a, b in (line.split() for line in r.stdout.splitlines())]
    found = [pid]
    for parent in found:   # grows meanwhile
        found += [p for p, up in parents if up == parent]
    return found[1:]


def _stop(pid: int, started: str) -> None:
    """End a run as a cancelled job does: SIGTERM, so it removes its Trino itself, then SIGKILL, also for what it
    started. `started` tells it from a later process with the same number."""
    def alive() -> bool:
        return _process_start(pid) == started

    def send(p: int, sig: signal.Signals) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(p, sig)

    if alive():
        send(pid, signal.SIGTERM)
    deadline = _now() + STOP_WAIT
    while alive() and _now() < deadline:
        time.sleep(0.2)
    if alive():
        log.warning("process %d did not end within %d s; killing it", pid, STOP_WAIT)
        children = _descendants(pid)
        for p in (pid, *children):
            send(p, signal.SIGKILL)
        while alive():
            time.sleep(0.2)


def cleanup(stop: bool = False) -> bool:
    """Remove what runs of this machine that were killed left in their namespaces: the release and OPA, if the lock
    is still theirs, then the lock, and their temporary files. The storage stays, as after every run. Runs that are
    alive are left alone; `stop` ends those of the same CI job first. Returns False when something is left."""
    done = True
    for f in sorted((home() / RECORDS).glob("*.json")):
        try:
            done = _cleanup_run(f, stop) and done
        except Exception as e:  # noqa: BLE001 - a damaged note, a missing kubeconfig: go on with the other runs
            log.error("%s: %s", f, e or type(e).__name__)
            done = False
    return done


def _cleanup_run(f: Path, stop: bool) -> bool:
    note = read_json(f)
    if note["host"] != socket.gethostname():   # LDBENCH_HOME on a shared disk: another machine's run
        return True
    if note["started"] and _process_start(note["pid"]) == note["started"]:
        if not stop or note["job"] != ci_job():
            log.info("run %s is still running", note["owner"])
            return True
        log.info("stopping run %s", note["owner"])
        _stop(note["pid"], note["started"])
        if not f.exists():   # it removed everything itself
            return True
    tmp = Path(note["tmp"])
    if tmp.name.startswith(TMP_PREFIX) and tmp.parent == Path(tempfile.gettempdir()):
        shutil.rmtree(tmp, ignore_errors=True)
    k = Kube(note["cluster"])
    try:
        if k.adopt(note["owner"]):   # what cannot be removed now is in the note of `k`
            log.info("namespace %s: removing what run %s left", k.namespace, note["owner"])
            f.unlink(missing_ok=True)
            k.uninstall("2m")   # a cancelled GitHub job has 5 minutes for its last steps
            k._delete_opa()
            return not k._left
    finally:
        k.close()
    f.unlink(missing_ok=True)
    return True


def close_all() -> None:
    with _lock:
        for k in _sessions.values():
            k.close()
        _sessions.clear()
