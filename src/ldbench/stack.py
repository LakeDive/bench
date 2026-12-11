"""Shared data stack: S3-compatible object storage (SeaweedFS) + Iceberg REST catalog.

All engines under test read the same tables through the same catalog and storage. The
stack state (object data + catalog database) lives under $LDBENCH_HOME/state so a
dataset is written once and can be exported/imported as a tarball (for example as a CI
artifact shared by many benchmark jobs).
"""

from __future__ import annotations

import json
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path

import requests
import yaml

from .util import home, log, mirrored, run, runtime, wait_until

NETWORK = "ldbench"
PROJECT = "ldbench"

SEAWEEDFS_IMAGE = os.environ.get("LDBENCH_SEAWEEDFS_IMAGE") or mirrored("chrislusf/seaweedfs:4.55")
REST_CATALOG_IMAGE = os.environ.get("LDBENCH_REST_CATALOG_IMAGE") or mirrored("apache/iceberg-rest-fixture:1.10.1")


@dataclass(frozen=True)
class StackInfo:
    """How engines (inside the docker network) and the harness (on the host) reach the stack."""

    s3_endpoint_internal: str = "http://storage:8333"
    s3_endpoint_host: str = "http://127.0.0.1:18333"
    catalog_uri_internal: str = "http://catalog:8181"
    catalog_uri_host: str = "http://127.0.0.1:18181"
    access_key: str = "ldbench"
    secret_key: str = "ldbench-secret"
    region: str = "us-east-1"
    warehouse_bucket: str = "warehouse"
    raw_bucket: str = "raw"

    @property
    def warehouse(self) -> str:
        return f"s3://{self.warehouse_bucket}/"


def _from_env() -> StackInfo:
    """LDBENCH_STACK=external uses existing object storage and an existing Iceberg REST
    catalog (for clusters on real infrastructure) instead of the local docker stack:

        LDBENCH_S3_ENDPOINT  LDBENCH_S3_ACCESS_KEY  LDBENCH_S3_SECRET_KEY  LDBENCH_S3_REGION
        LDBENCH_CATALOG_URI  LDBENCH_WAREHOUSE_BUCKET  LDBENCH_RAW_BUCKET

    Engines and the harness use the same endpoints unless LDBENCH_S3_ENDPOINT_INTERNAL /
    LDBENCH_CATALOG_URI_INTERNAL give the ones engines see (e.g. a stack inside a Kubernetes
    namespace: service names for the pods, port-forwards for the harness).
    """
    if os.environ.get("LDBENCH_STACK") != "external":
        if runtime() == "process":
            # no docker network: engines and the harness both use the loopback ports
            return StackInfo(s3_endpoint_internal="http://127.0.0.1:18333",
                             catalog_uri_internal="http://127.0.0.1:18181")
        return StackInfo()
    e = os.environ
    s3 = e["LDBENCH_S3_ENDPOINT"]
    catalog = e["LDBENCH_CATALOG_URI"]
    return StackInfo(s3_endpoint_internal=e.get("LDBENCH_S3_ENDPOINT_INTERNAL") or s3, s3_endpoint_host=s3,
                     catalog_uri_internal=e.get("LDBENCH_CATALOG_URI_INTERNAL") or catalog,
                     catalog_uri_host=catalog, access_key=e["LDBENCH_S3_ACCESS_KEY"],
                     secret_key=e["LDBENCH_S3_SECRET_KEY"], region=e.get("LDBENCH_S3_REGION", "us-east-1"),
                     warehouse_bucket=e.get("LDBENCH_WAREHOUSE_BUCKET", "warehouse"),
                     raw_bucket=e.get("LDBENCH_RAW_BUCKET", "raw"))


STACK = _from_env()
EXTERNAL = os.environ.get("LDBENCH_STACK") == "external"
# a stack chosen at run time (configure) keeps the dataset manifests only next to its data: $LDBENCH_HOME/state
# belongs to the local stack and must not claim datasets of another one (or the reverse)
MANIFESTS_IN_STACK = False


def configure(info: StackInfo) -> None:
    """Use a stack ldbench did not start, chosen at run time (e.g. the one a Kubernetes cluster profile deploys into
    its namespace) instead of the LDBENCH_STACK environment."""
    global STACK, EXTERNAL, MANIFESTS_IN_STACK
    if MANIFESTS_IN_STACK and info != STACK:
        raise ValueError("a run uses one stack: two kubernetes cluster sections with different stacks cannot be "
                         "combined")
    STACK, EXTERNAL, MANIFESTS_IN_STACK = info, True, True
    log.info("stack: storage %s (engines: %s), catalog %s (engines: %s)", info.s3_endpoint_host,
             info.s3_endpoint_internal, info.catalog_uri_host, info.catalog_uri_internal)


def stack_dir() -> Path:
    return home() / "stack"


def state_dir() -> Path:
    return home() / "state"


def _uid_gid() -> str:
    return f"{os.getuid()}:{os.getgid()}"


def write_compose() -> Path:
    sd = stack_dir()
    st = state_dir()
    (st / "storage").mkdir(parents=True, exist_ok=True)
    (st / "catalog").mkdir(parents=True, exist_ok=True)
    sd.mkdir(parents=True, exist_ok=True)
    s3_config = {
        "identities": [{
            "name": "ldbench",
            "credentials": [{"accessKey": STACK.access_key, "secretKey": STACK.secret_key}],
            "actions": ["Admin", "Read", "Write", "List", "Tagging"],
        }]
    }
    (sd / "s3.json").write_text(json.dumps(s3_config, indent=2))
    compose = {
        "name": PROJECT,
        "networks": {"default": {"name": NETWORK}},
        "services": {
            "storage": {
                "image": SEAWEEDFS_IMAGE,
                "user": _uid_gid(),
                "command": [
                    "server", "-dir=/data", "-ip=storage", "-ip.bind=0.0.0.0",
                    "-s3", "-s3.port=8333", "-s3.config=/etc/seaweedfs/s3.json",
                    "-volume.max=200", "-master.volumeSizeLimitMB=1024",
                ],
                "volumes": [f"{st / 'storage'}:/data", f"{sd / 's3.json'}:/etc/seaweedfs/s3.json:ro"],
                "ports": ["127.0.0.1:18333:8333"],
            },
            "catalog": {
                "image": REST_CATALOG_IMAGE,
                "user": _uid_gid(),
                "depends_on": ["storage"],
                "environment": {
                    "CATALOG_URI": "jdbc:sqlite:/state/catalog.db",
                    "CATALOG_WAREHOUSE": STACK.warehouse,
                    "CATALOG_IO__IMPL": "org.apache.iceberg.aws.s3.S3FileIO",
                    "CATALOG_S3_ENDPOINT": STACK.s3_endpoint_internal,
                    "CATALOG_S3_PATH__STYLE__ACCESS": "true",
                    "AWS_ACCESS_KEY_ID": STACK.access_key,
                    "AWS_SECRET_ACCESS_KEY": STACK.secret_key,
                    "AWS_REGION": STACK.region,
                },
                "volumes": [f"{st / 'catalog'}:/state"],
                "ports": ["127.0.0.1:18181:8181"],
            },
        },
    }
    path = sd / "docker-compose.yml"
    path.write_text(yaml.safe_dump(compose, sort_keys=False))
    return path


def _compose(*args: str, capture: bool = False):
    return run(["docker", "compose", "-f", str(stack_dir() / "docker-compose.yml"), *args], capture=capture)


def s3_filesystem(create_buckets: bool = False):
    """`create_buckets`: also on an external stack (only `ldbench stack up` asks for it)."""
    from pyarrow import fs

    scheme, _, host = STACK.s3_endpoint_host.partition("://")
    return fs.S3FileSystem(
        access_key=STACK.access_key, secret_key=STACK.secret_key, region=STACK.region,
        endpoint_override=host, scheme=scheme, allow_bucket_creation=create_buckets or not EXTERNAL,
    )


def _s3_config() -> Path:
    sd = stack_dir()
    sd.mkdir(parents=True, exist_ok=True)
    (sd / "s3.json").write_text(json.dumps({"identities": [{
        "name": "ldbench",
        "credentials": [{"accessKey": STACK.access_key, "secretKey": STACK.secret_key}],
        "actions": ["Admin", "Read", "Write", "List", "Tagging"],
    }]}, indent=2))
    return sd / "s3.json"


def _up_process() -> None:
    """The same images as the compose stack, unpacked and run as processes on loopback ports."""
    from . import images, procs

    st = state_dir()
    (st / "storage").mkdir(parents=True, exist_ok=True)
    (st / "catalog").mkdir(parents=True, exist_ok=True)
    weed = images.pull(SEAWEEDFS_IMAGE)
    procs.start("storage", [
        str(weed.path("/usr/bin/weed")), "server", f"-dir={st / 'storage'}", "-ip=127.0.0.1", "-ip.bind=127.0.0.1",
        "-master.port=19333", "-volume.port=18380", "-filer.port=18888",
        "-s3", "-s3.port=18333", "-s3.port.iceberg=0", f"-s3.config={_s3_config()}",   # own catalog: off
        "-volume.max=200", "-master.volumeSizeLimitMB=1024",
    ], env={"GODEBUG": "fips140=on"}, cwd=st / "storage")   # GODEBUG as set by the image's entrypoint
    cat = images.pull(REST_CATALOG_IMAGE)
    java_home = cat.path(cat.env.get("JAVA_HOME", "/usr/lib/jvm/zulu17"))
    workdir = cat.path(cat.config.get("WorkingDir") or "/usr/lib/iceberg-rest")
    procs.start("catalog", [str(java_home / "bin" / "java"), "-jar", str(workdir / "iceberg-rest-adapter.jar")], env={
        **cat.env, "JAVA_HOME": str(java_home), "CATALOG_REST_PORT": "18181",   # property rest.port
        "CATALOG_URI": f"jdbc:sqlite:{st / 'catalog' / 'catalog.db'}",
        "CATALOG_WAREHOUSE": STACK.warehouse,
        "CATALOG_IO__IMPL": "org.apache.iceberg.aws.s3.S3FileIO",
        "CATALOG_S3_ENDPOINT": STACK.s3_endpoint_internal,
        "CATALOG_S3_PATH__STYLE__ACCESS": "true",
        "AWS_ACCESS_KEY_ID": STACK.access_key,
        "AWS_SECRET_ACCESS_KEY": STACK.secret_key,
        "AWS_REGION": STACK.region,
    }, cwd=workdir)


def up() -> None:
    if EXTERNAL:
        log.info("external stack: nothing to start; checking it and creating missing buckets")
    elif runtime() == "process":
        _up_process()
    else:
        write_compose()
        _compose("up", "-d", "--wait", "--quiet-pull")
    wait_until(lambda: requests.get(f"{STACK.catalog_uri_host}/v1/config", timeout=5).ok, 120,
               what="Iceberg REST catalog")

    def s3_ready() -> bool:
        s3 = s3_filesystem(create_buckets=True)
        for bucket in (STACK.warehouse_bucket, STACK.raw_bucket):
            s3.create_dir(bucket)
        return True

    wait_until(s3_ready, 120, interval=2, what="S3 storage")
    log.info("stack up: storage %s, catalog %s", STACK.s3_endpoint_host, STACK.catalog_uri_host)


def down() -> None:
    if EXTERNAL:
        return
    if runtime() == "process":
        from . import procs

        for name in ("catalog", "storage"):
            procs.stop(name)
        return
    if (stack_dir() / "docker-compose.yml").exists():
        _compose("down", "--remove-orphans")


def is_up() -> bool:
    try:
        return requests.get(f"{STACK.catalog_uri_host}/v1/config", timeout=2).ok
    except requests.RequestException:
        return False


def ensure_up() -> None:
    if EXTERNAL:
        if not is_up():
            raise RuntimeError(f"external Iceberg REST catalog {STACK.catalog_uri_host} is not reachable")
        return
    if not is_up():
        up()


def export_state(target: Path) -> Path:
    """Stop the stack and write its state (all datasets) to a tar file."""
    down()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(target, "w") as tar:
        tar.add(state_dir(), arcname="state")
    log.info("exported stack state to %s (%.1f MB)", target, target.stat().st_size / 1e6)
    return target


def import_state(source: Path) -> None:
    down()
    if state_dir().exists():
        shutil.rmtree(state_dir())
    with tarfile.open(source, "r:*") as tar:
        tar.extractall(home(), filter="data")
    log.info("imported stack state from %s", source)
