"""Shared data stack: S3-compatible object storage (SeaweedFS) + Iceberg REST catalog.

All engines under test read the same tables through the same catalog and storage. The
stack state (object data + catalog database) lives under $LDBENCH_HOME/state so a
dataset is written once and can be exported/imported as a tarball (for example as a CI
artifact shared by many benchmark jobs).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tarfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
import yaml

from .util import OfflineError, home, is_offline, log, mirrored, run, runtime, wait_until

NETWORK = "ldbench"
PROJECT = "ldbench"

SEAWEEDFS_IMAGE = os.environ.get("LDBENCH_SEAWEEDFS_IMAGE") or mirrored("chrislusf/seaweedfs:4.55")
REST_CATALOG_IMAGE = os.environ.get("LDBENCH_REST_CATALOG_IMAGE") or mirrored("apache/iceberg-rest-fixture:1.10.1")


@dataclass(frozen=True)
class StackInfo:
    """How engines (inside the docker network) and the harness (on the host) reach the stack.

    An empty S3 endpoint is AWS S3 in `region`. Empty keys mean the AWS credential chain of whoever connects: the
    harness on this machine, engines on theirs."""

    s3_endpoint_internal: str = "http://storage:8333"
    s3_endpoint_host: str = "http://127.0.0.1:18333"
    catalog_uri_internal: str = "http://catalog:8181"
    catalog_uri_host: str = "http://127.0.0.1:18181"
    access_key: str = "ldbench"                                       # the harness
    secret_key: str = field(default="ldbench-secret", repr=False)
    region: str = "us-east-1"
    warehouse_bucket: str = "warehouse"
    raw_bucket: str = "raw"
    session_token: str = field(default="", repr=False)                # the harness only, never an engine's
    engine_access_key: str | None = None                              # engines; None: the harness's keys
    engine_secret_key: str | None = field(default=None, repr=False)
    path_style: bool = True
    shared: bool = False   # someone else's storage and catalog: never dropped or rebuilt by itself, not SeaweedFS

    @property
    def warehouse(self) -> str:
        return f"s3://{self.warehouse_bucket}/"


def _keys(prefix: str) -> tuple[str, str]:
    """A key pair from the environment, or two empty strings."""
    names = f"{prefix}ACCESS_KEY", f"{prefix}SECRET_KEY"
    keys = tuple((os.environ.get(n) or "").strip() for n in names)
    if bool(keys[0]) != bool(keys[1]):
        raise ValueError(f"set both {names[0]} and {names[1]}, or neither (the AWS credential chain)")
    return keys


def _temporary(access_key: str) -> bool:
    """AWS key ids of temporary (STS) credentials start with ASIA; they only work with their session token."""
    return access_key.startswith("ASIA")


def _external_from_env() -> StackInfo:
    e = {k: v.strip() for k, v in os.environ.items() if v.strip()}
    if "LDBENCH_CATALOG_URI" not in e:
        raise ValueError("LDBENCH_STACK=external needs LDBENCH_CATALOG_URI")
    s3 = e.get("LDBENCH_S3_ENDPOINT", "")
    region = e.get("LDBENCH_S3_REGION") or e.get("AWS_REGION") or e.get("AWS_DEFAULT_REGION")
    if not region:
        if not s3:
            raise ValueError("AWS S3 (no LDBENCH_S3_ENDPOINT) needs its region: LDBENCH_S3_REGION or AWS_REGION")
        region = "us-east-1"
    path_style = e.get("LDBENCH_S3_PATH_STYLE", "true" if s3 else "false").lower()
    if path_style not in ("true", "false"):
        raise ValueError("LDBENCH_S3_PATH_STYLE must be true or false")

    access, secret = _keys("LDBENCH_S3_")
    token = e.get("LDBENCH_S3_SESSION_TOKEN", "")
    if token and not access:
        raise ValueError("LDBENCH_S3_SESSION_TOKEN needs LDBENCH_S3_ACCESS_KEY and LDBENCH_S3_SECRET_KEY")
    if _temporary(access) and not token:
        raise ValueError("LDBENCH_S3_ACCESS_KEY is a temporary key: it needs LDBENCH_S3_SESSION_TOKEN")
    # Trino has no setting for a session token in any version, and an engine's configuration outlives a
    # short-lived key. So engines get a key pair only when it is a long-lived one, else their own chain.
    engine = _keys("LDBENCH_S3_ENGINE_")
    if _temporary(engine[0]):
        raise ValueError("LDBENCH_S3_ENGINE_ACCESS_KEY is a temporary key, which Trino cannot use; leave it unset "
                         "to let engines use the AWS credential chain of their own machines")
    mode = e.get("LDBENCH_S3_ENGINE_CREDENTIALS", "")
    if mode not in ("", "chain"):
        raise ValueError("LDBENCH_S3_ENGINE_CREDENTIALS can only be `chain`")
    if mode and engine[0]:
        raise ValueError("LDBENCH_S3_ENGINE_CREDENTIALS=chain and LDBENCH_S3_ENGINE_ACCESS_KEY exclude each other")
    if not engine[0] and not mode and not token:
        engine = access, secret

    catalog = e["LDBENCH_CATALOG_URI"]
    return StackInfo(s3_endpoint_internal=e.get("LDBENCH_S3_ENDPOINT_INTERNAL") or s3, s3_endpoint_host=s3,
                     catalog_uri_internal=e.get("LDBENCH_CATALOG_URI_INTERNAL") or catalog,
                     catalog_uri_host=catalog, access_key=access, secret_key=secret, region=region,
                     warehouse_bucket=e.get("LDBENCH_WAREHOUSE_BUCKET", "warehouse"),
                     raw_bucket=e.get("LDBENCH_RAW_BUCKET", "raw"), session_token=token,
                     engine_access_key=engine[0], engine_secret_key=engine[1], path_style=path_style == "true",
                     shared=True)


def _from_env() -> StackInfo:
    """LDBENCH_STACK=external uses existing object storage and an existing Iceberg REST
    catalog (for clusters on real infrastructure) instead of the local docker stack:

        LDBENCH_CATALOG_URI  LDBENCH_WAREHOUSE_BUCKET  LDBENCH_RAW_BUCKET  LDBENCH_S3_REGION
        LDBENCH_S3_ENDPOINT          leave it out for AWS S3 (over TLS)
        LDBENCH_S3_PATH_STYLE        true | false; default: true with an endpoint, false for AWS S3
        LDBENCH_S3_ACCESS_KEY  LDBENCH_S3_SECRET_KEY  LDBENCH_S3_SESSION_TOKEN
                                     the harness; without them the AWS credential chain (environment, profile,
                                     web identity, instance role)
        LDBENCH_S3_ENGINE_ACCESS_KEY  LDBENCH_S3_ENGINE_SECRET_KEY
                                     a long-lived pair for engines, written into their catalog files. Without it
                                     engines get the harness's pair, unless that is a temporary one or none:
                                     then they use the AWS credential chain of the machine they run on
        LDBENCH_S3_ENGINE_CREDENTIALS=chain   that chain, also when the harness has a long-lived pair

    Engines and the harness use the same endpoints unless LDBENCH_S3_ENDPOINT_INTERNAL /
    LDBENCH_CATALOG_URI_INTERNAL give the ones engines see (e.g. a stack inside a Kubernetes
    namespace: service names for the pods, port-forwards for the harness).
    """
    if os.environ.get("LDBENCH_STACK") == "external":
        return _external_from_env()
    if runtime() == "process":
        # no docker network: engines and the harness both use the loopback ports
        return StackInfo(s3_endpoint_internal="http://127.0.0.1:18333",
                         catalog_uri_internal="http://127.0.0.1:18181")
    return StackInfo()


STACK = _from_env()


def secret_keys() -> list[str]:
    """The storage keys nobody may see, of the harness and of the engines."""
    return [k for k in (STACK.secret_key, STACK.engine_secret_key, STACK.session_token) if k]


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


def describe() -> dict:
    """The stack as datasets and results record it. A shared stack shows what kind of storage it is, never its
    endpoints or bucket names; its catalog is only known to speak the Iceberg REST protocol."""
    if not STACK.shared:
        return {"storage_image": SEAWEEDFS_IMAGE, "catalog_image": REST_CATALOG_IMAGE}
    host = urlsplit(STACK.s3_endpoint_host).hostname or ""
    if not host or re.search(r"\.amazonaws\.com(\.cn)?$", host):
        return {"storage": "AWS S3", "region": STACK.region, "catalog": "external Iceberg REST catalog"}
    return {"storage": "S3-compatible (external)", "catalog": "external Iceberg REST catalog"}


# (text that every match contains, in lower case; what to find; its replacement)
_Rule = tuple[str, re.Pattern, str]


@cache
def _key_rule(key: str) -> _Rule | None:
    """The key as it is, URL-encoded, and as a part of JSON, where `"`, `\\` and also `/` or `=` can be escaped, more than
    once when that JSON is a text in JSON again. Shorter keys are not masked: they would hit ordinary words and
    numbers."""
    if len(key) < 8:
        return None

    def forms(part: str) -> str:
        if part.isascii() and part.isalnum():
            return part
        if part[0] == "\\":
            plain = rf"\\{{{len(part)},}}"
        else:
            plain = rf"\\*{re.escape(part)}" + (r"|\+" if part == " " else "")
        url = "".join(f"%(?:25)*{byte:02x}" for byte in part.encode())
        escaped = "".join(rf"\\+u{ord(c):04x}" for c in part)
        return f"(?:{plain}|(?i:{url}|{escaped}))"

    parts = re.findall(r"[A-Za-z0-9]+|\\+|.", key, re.DOTALL)
    same_in_all = max((p for p in parts if p.isascii() and p.isalnum()), key=len, default="")
    return same_in_all.lower(), re.compile("".join(map(forms, parts))), "***"


def _key_rules() -> list[_Rule]:
    """What only a shared stack must not show, besides its secret keys."""
    out = [r for r in map(_key_rule, filter(None, (STACK.access_key, STACK.engine_access_key))) if r]
    # keys ldbench does not know, of a role: in presigned URLs and in error messages
    out.append(("x-amz-", re.compile(r"(?i)(\bx-amz-(?:security-token|credential|signature)[\"']?(?:=|%3D|: ?)[\"']?)"
                                     r"[^\s&\"',;<>]+"), r"\1***"))
    return out + [(k.lower(), re.compile(rf"\b{k}[A-Z0-9]{{12,}}\b"), "***") for k in ("AKIA", "ASIA")]


# `/` and `:` as they are, escaped in JSON, and URL-encoded
_SLASH, _COLON = (rf"(?:\\*{c}|%(?:25)?{code}|\\+u00{code})" for c, code in (("/", "2F"), (":", "3A")))
_AFTER_ENCODED = "|".join(rf"(?<={x}{code})" for x in ("%", "%25", r"\\u00") for code in ("2F", "3A"))
# folders at the top of many systems: `/data/x` is no path in the storage only because a bucket is called `data`
_FOLDERS = {"app", "apps", "bin", "boot", "data", "dev", "etc", "home", "lib", "media", "mnt", "opt", "private", "proc", "raw",
            "root", "run", "srv", "sys", "tmp", "trino", "usr", "users", "var", "volumes", "warehouse", "work", "workspace"}
# where a host (also after a bucket) or any name starts; the code of a `/` or `:` before it ends with a letter
_HOST_START, _START = (rf"(?:(?<![{not_after}])|{_AFTER_ENCODED})" for not_after in (r"\w-", r"\w.-"))


def _address(text: str) -> tuple[str, str]:
    """What every form of an address contains, and a pattern of all its forms."""
    return (max(re.split("[/:]", text), key=len).lower(),
            "".join({"/": _SLASH, ":": _COLON}.get(c) or re.escape(c) for c in text))


# what stands in a result where a shared stack was named
PLACEHOLDER = re.compile(r"<(?:(?:storage|catalog) endpoint|(?:warehouse|raw) bucket|AWS resource)>")


def _place_rules() -> list[_Rule]:
    out = []
    for label, urls in (("storage", (STACK.s3_endpoint_host, STACK.s3_endpoint_internal)),
                        ("catalog", (STACK.catalog_uri_host, STACK.catalog_uri_internal))):
        to = f"<{label} endpoint>"
        for url in filter(None, dict.fromkeys(urls)):
            u = urlsplit(url if "://" in url else f"//{url}")
            host, whole = u.hostname or "", url.rstrip("/")
            part, form = _address(whole)
            if "." not in host and host == u.netloc.lower():
                # one word without a port, e.g. `http://iceberg`: only in a URL or with the default port, because alone
                # it is an ordinary word or the name of a catalog
                end = r"(?![\w-]|\.\w)"
                if "/" in whole:
                    out.append((part, re.compile(rf"(?i){form}{end}"), to))
                out += [(host, re.compile(rf"(?i)https?{_COLON}{_SLASH}{_SLASH}{re.escape(host)}{end}"), to),
                        (host, re.compile(rf"(?i){_START}{re.escape(host)}{_COLON}(?:80|443)(?!\d)"), to)]
                continue
            out.append((part, re.compile(rf"(?i){form}"), to))
            part, form = _address(u.netloc)
            out.append((part, re.compile(rf"(?i){_START}{form}(?![\w-])"), to))
            if "." in host and not re.fullmatch(r"127\.[\d.]+", host):
                out.append((host, re.compile(rf"(?i){_HOST_START}{re.escape(host)}(?![\w-])"), to))
    for label, bucket in (("warehouse", STACK.warehouse_bucket), ("raw", STACK.raw_bucket)):
        # only where a bucket stands: its name may be an ordinary word of a query or a table name (not one with a dash)
        b, to = re.escape(bucket) + r"(?![\w-]|\.\w)", f"<{label} bucket>"
        before = (rf"s3[an]?{_COLON}{_SLASH}{_SLASH}", r":s3:::", rf"<storage endpoint>{_SLASH}",
                  rf"\bs3[.-][\w.-]*amazonaws\.com(?:\.cn)?(?:{_COLON}\d+)?{_SLASH}",
                  r"\bbucket(?:[ _]?name)?(?:[\\\"': =]|%3A)+",
                  r"<bucket(?:name)?>", rf"<resource>{_SLASH}", rf"\b(?:GET|HEAD|PUT|POST|DELETE) {_SLASH}")
        rules = [rf"(?i)({'|'.join(before)}){b}"]
        if bucket.lower() not in _FOLDERS:
            rules.append(rf"(?i)((?<![\w./:@%*\\-]){_SLASH}){re.escape(bucket)}(?=\?|{_SLASH}|[\"'\])]*\s*$)")
        if "-" in bucket:
            rules.append(rf"(?i)({_START}){b}")
        rules.append(rf"(?i)({_START}){re.escape(bucket)}(?=\.(?:s3[.-]|<storage))")
        out += [(bucket.lower(), re.compile(rule), rf"\1{to}") for rule in rules]
    # what is left with an account number: a role, a user, a KMS key, an access point
    out.append(("arn:aws", re.compile(r"\barn:aws[\w-]*:[\w-]+:[\w-]*:\d{12}:[^\s\"',)]+"), "<AWS resource>"))
    return out


def mask_secrets(value: Any) -> Any:
    """`value` (a text, or JSON-like data) without the keys of the storage, which an engine may repeat in an error, a
    plan or its settings. Of a shared stack also without where it is: its endpoints, bucket names, and the AWS
    identities that error messages name. The local stack's addresses are the same everywhere and stay. Mask before
    cutting a text, or a part of the key stays."""
    keys = [r for r in map(_key_rule, secret_keys()) if r]
    return _without(value, keys + _key_rules(), _place_rules()) if STACK.shared else _without(value, keys, [])


def _without(value: Any, keys: list[_Rule], places: list[_Rule]) -> Any:
    """`value` with the rules applied to every text in it. The name of a field is not a place, unless it is a URL: a
    host or a bucket may be called like a field. A result has millions of texts, most of them many times and without
    any match, so each is looked at once, first for the text that a match would contain."""
    @cache
    def text(x: str, everything: bool) -> str:
        low = x.lower()
        for needle, rx, to in (*keys, *places) if everything else keys:
            if needle in low:
                x = rx.sub(to, x)
        return x

    def clean(x: Any) -> Any:
        if isinstance(x, str):
            return text(x, True)
        if isinstance(x, dict):
            return {text(k, "://" in k) if isinstance(k, str) else k: clean(v) for k, v in x.items()}
        return [clean(v) for v in x] if isinstance(x, (list, tuple)) else x

    return clean(value)

@dataclass(frozen=True)
class S3ProxyOverride:
    """Active S3 proxy settings while `s3_through()` is entered (storageproxy.py)."""

    endpoint: str
    host_endpoint: str | None = None
    access_key: str | None = None
    secret_key: str | None = None
    path_style: bool | None = None
    tls: bool | None = None


_s3_proxy: S3ProxyOverride | None = None


def engine_s3_endpoint() -> str:
    """Where engines reach S3: the storage, or the storage proxy while one runs (storageproxy.py)."""
    return _s3_proxy.endpoint if _s3_proxy else STACK.s3_endpoint_internal


def engine_s3_config(host: bool = False) -> dict[str, Any]:
    """Effective S3 connection settings for engines: `endpoint`, `access_key`, `secret_key`, `path_style`, `tls`.

    `host`: True when the engine runs on the harness host rather than inside the docker network / remote cluster.
    When `s3_through()` is active, returns the proxy's endpoint and any re-signing overrides (dummy keys, path-style,
    plain HTTP); outside `s3_through()`, returns the stack's own settings with nothing left behind.
    """
    own_keys = STACK.engine_access_key is None
    access = STACK.access_key if own_keys else STACK.engine_access_key
    secret = STACK.secret_key if own_keys else STACK.engine_secret_key
    if _s3_proxy is None:
        endpoint = STACK.s3_endpoint_host if host else STACK.s3_endpoint_internal
        return {
            "endpoint": endpoint,
            "access_key": access,
            "secret_key": secret,
            "path_style": STACK.path_style,
            "tls": not endpoint.startswith("http://"),
        }
    endpoint = (_s3_proxy.host_endpoint or _s3_proxy.endpoint) if host else _s3_proxy.endpoint
    return {
        "endpoint": endpoint,
        "access_key": access if _s3_proxy.access_key is None else _s3_proxy.access_key,
        "secret_key": secret if _s3_proxy.secret_key is None else _s3_proxy.secret_key,
        "path_style": STACK.path_style if _s3_proxy.path_style is None else _s3_proxy.path_style,
        "tls": (not endpoint.startswith("http://")) if _s3_proxy.tls is None else _s3_proxy.tls,
    }


@contextmanager
def s3_through(
    endpoint: str,
    *,
    host_endpoint: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    path_style: bool | None = None,
    tls: bool | None = None,
):
    """Engines started inside the block use `endpoint` for S3. The catalog and the harness keep using the storage."""
    global _s3_proxy
    prev = _s3_proxy
    _s3_proxy = S3ProxyOverride(endpoint, host_endpoint, access_key, secret_key, path_style, tls)
    try:
        yield
    finally:
        _s3_proxy = prev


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

    args: dict[str, Any] = {"region": STACK.region, "allow_bucket_creation": create_buckets or not EXTERNAL}
    if STACK.s3_endpoint_host:
        scheme, _, host = STACK.s3_endpoint_host.rpartition("://")
        args.update(endpoint_override=host, scheme=scheme or "https", force_virtual_addressing=not STACK.path_style)
    if STACK.access_key:
        args.update(access_key=STACK.access_key, secret_key=STACK.secret_key,
                    session_token=STACK.session_token or None)
    else:
        # the chain's web identity step needs the region of STS and is skipped without it
        os.environ.setdefault("AWS_REGION", STACK.region)
    return fs.S3FileSystem(**args)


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
    from pyarrow import fs

    if EXTERNAL:
        log.info("external stack: nothing to start; checking it and creating missing buckets")
    elif runtime() == "process":
        _up_process()
    else:
        if is_offline():
            for img in (SEAWEEDFS_IMAGE, REST_CATALOG_IMAGE):
                if run(["docker", "image", "inspect", img], check=False, capture=True).returncode != 0:
                    raise OfflineError(f"Docker image {img} is not available locally; run `ldbench prepare` first")
        write_compose()
        _compose("up", "-d", "--wait", *(["--pull", "never"] if is_offline() else ["--quiet-pull"]))
    wait_until(lambda: requests.get(f"{STACK.catalog_uri_host}/v1/config", timeout=5).ok, 120,
               what="Iceberg REST catalog")

    def s3_ready() -> bool:
        s3 = s3_filesystem(create_buckets=True)
        for bucket in (STACK.warehouse_bucket, STACK.raw_bucket):
            # existing buckets need no right to create one
            if not STACK.shared or s3.get_file_info(bucket).type == fs.FileType.NotFound:
                s3.create_dir(bucket)
        return True

    wait_until(s3_ready, 120, interval=2, what="S3 storage")
    log.info("stack up: storage %s, catalog %s", STACK.s3_endpoint_host or f"AWS S3 {STACK.region}",
             STACK.catalog_uri_host)


def down() -> None:
    if EXTERNAL:
        return
    from . import storageproxy

    storageproxy.stop()   # before the storage and, with Docker, the network it is in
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
