"""An optional S3 proxy between the engines and the local storage: independent request counts and simulated latency.

Off by default: without `storage_requests` or `storage_delay` in the run config nothing of this runs and the engines talk
to the storage directly.

* ``storage_requests: true`` counts. After the timed measurements every configuration gets one more, untimed pass on a
  fresh cluster behind the proxy, one query at a time, so every request belongs to a known query. The result is
  ``storage_requests`` in result.json, per query in the shape of the common query profile's ``storage`` section.
* ``storage_delay: <name>`` runs the measurements themselves behind the proxy, which delays responses as a reviewed
  delay profile says (profiles/storage/). Such a run is marked as simulated and has its own machine fingerprint, so
  its timings are never put next to timings without the delay.

The proxy is HAProxy: it forwards signed requests unchanged and streams bodies, and its limit is far above the local
storage's (docs/how-to.md has the measurements). It writes one JSON line per request, without the query and
without headers that can hold credentials.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import tempfile
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import benchmarks, command_cluster, images, procs, profiles, s3proxy, stack
from .util import OfflineError, StopWaiting, home, is_offline, log, mirrored, run, runtime, wait_until

TAG = "haproxy:3.2.29-alpine"
# a private registry has the tag only: `ldbench images mirror` pushes the image of one platform, which has another digest
IMAGE = os.environ.get("LDBENCH_STORAGE_PROXY_IMAGE") or (
    mirrored(TAG) if mirrored(TAG) != TAG else
    f"{TAG}@sha256:b0277d2d1dd31051fc74fe5f81b3ed1c9df10046b43a5ec3cf7eb3ce1e7a7d62")
NAME = "ldbench-storage-proxy"
PROCESS_PORT = 18334
TEMPLATES = Path(__file__).with_name("templates")
PURPOSES = ("table_metadata", "manifest", "footer", "index", "data", "delete_file", "write", "other")
THROTTLED = (429, 503)
BANDWIDTH_PERIOD_MS = 25   # HAProxy applies the limit per period; shorter ones were up to 20% too slow, measured

_LOG_FORMAT = (
    "%{+json}o "
    "%(start)[request_date(us)] %(end)[date(0,us)] %(method)HM %(path)[var(txn.path)] "
    "%(content_range)[capture.res.hdr(0)] %(length)[capture.res.hdr(1)] %(status)ST %(term)ts "
    "%(sent)B %(head)[var(txn.head)] %(received)U %(received_head)[var(txn.received_head)] "
    "%(received_length)[capture.req.hdr(0)]"
)
_DELAY_LINES = """\
  http-request set-var(txn.range) req.hdr(range)
  http-request set-var(txn.request) method,concat(" ",txn.path),concat(" ",txn.range)
  http-request set-var(txn.body) str(1) if { req.body_size gt 0 } || { req.hdr(transfer-encoding) -m found }
  http-response lua.first_byte_delay
  filter bwlim-out download default-limit @LIMIT@ default-period @PERIOD@ms
  filter bwlim-in upload default-limit @LIMIT@ default-period @PERIOD@ms
  http-request set-bandwidth-limit upload
  http-response set-bandwidth-limit download"""


class Proxy:
    """A running proxy; `requests()` works only when it counts."""

    def __init__(self, endpoint: str, log_file: Path, control: Path):
        self.endpoint = endpoint
        self.log_file = log_file
        self.control = control
        self._offset = 0
        self._lines = 0

    def _command(self, command: str) -> str:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(self.control))
            s.sendall(command.encode() + b"\n")
            out = b""
            while chunk := s.recv(65536):
                out += chunk
        return out.decode()

    def _state(self) -> tuple[int, int]:
        """(requests received so far, requests in progress), from HAProxy's own counters."""
        head, *rows = self._command("show stat").lstrip("# ").splitlines()
        names = head.split(",")
        by = {(r[0], r[1]): r for r in (row.split(",") for row in rows) if len(r) > 1}
        return (int(by[("engines", "FRONTEND")][names.index("req_tot")]),
                int(by[("storage", "BACKEND")][names.index("scur")]))

    def requests(self, timeout: float = 30) -> list[dict]:
        """The requests logged since the last call. Waits until none is in progress and HAProxy has logged as many as
        it received, so a lost log line is an error and never a lower count. Only this call fails for it: the next one
        starts from there."""
        deadline = time.monotonic() + timeout
        out: list[dict] = []
        while True:
            received, running = self._state()
            with open(self.log_file, "rb") as f:
                f.seek(self._offset)
                data = f.read()
            data = data[:data.rfind(b"\n") + 1]
            self._offset += len(data)
            out += [json.loads(line) for line in data.splitlines() if line.startswith(b"{")]
            if running == 0 and self._lines + len(out) == received:
                self._lines += len(out)
                return out
            if time.monotonic() > deadline:
                logged = self._lines + len(out)
                # requests in progress still get their line; with none, the missing lines never come
                self._lines = logged if running else received
                raise RuntimeError(f"storage proxy: {received} requests received, {logged} logged, "
                                   f"{running} in progress after {timeout:.0f} s")
            time.sleep(0.02)


def render(storage: str, bind: str, control: str, count: bool, delay: dict | None = None, seed: int = 0,
           lua: str = "storage-proxy-delay.lua") -> str:
    """The HAProxy configuration for a storage address: with a request log (`count`) and with the delay profile's
    distribution and bandwidth (`delay`)."""
    # one thread for counting: with several, HAProxy drops a log line when two threads write at the same time
    global_lines = "  nbthread 1" if count else ""
    request_lines = ""
    log_lines = f'  log stdout len 16384 format raw local0 info\n  log-format "{_LOG_FORMAT}"' if count else ""
    if delay:
        points = " ".join(f"{p:g}={ms:g}" for p, ms in sorted(delay["first_byte_ms"].items()))
        global_lines += f'\n  lua-load "{lua}" {seed} {points}'
        limit = round(delay["bandwidth_mib_s"] * 1024 * 1024 * BANDWIDTH_PERIOD_MS / 1000)
        request_lines = _DELAY_LINES.replace("@LIMIT@", str(limit)).replace("@PERIOD@", str(BANDWIDTH_PERIOD_MS))
    text = (TEMPLATES / "storage-proxy.cfg").read_text()
    for key, value in (("SOCKET", control), ("BIND", bind), ("STORAGE", storage), ("GLOBAL", global_lines),
                       ("REQUEST", request_lines), ("LOG", log_lines)):
        text = text.replace(f"@{key}@", value)
    return text


def _process_command(config: Path) -> list[str]:
    """HAProxy of the image as a process: started through the image's own C library loader, because the image (Alpine)
    does not use this machine's."""
    root = images.pull(IMAGE).rootfs
    loaders = sorted((root / "lib").glob("ld-musl-*.so.1"))
    if not loaders:
        raise RuntimeError(f"{IMAGE} is not an Alpine image; the process runtime needs one for the storage proxy")
    libs = ":".join(str(root / d) for d in ("lib", "usr/lib", "usr/local/lib"))
    return [str(loaders[0]), "--library-path", libs, str(root / "usr/local/sbin/haproxy"), "-f", str(config)]


def _start(storage: str | None, count: bool, delay: dict | None, seed: int, control_dir: Path,
           host_engine: bool = False) -> tuple[Proxy, str | None]:
    process = runtime() == "process"
    workdir = home() / "storage-proxy"
    workdir.mkdir(parents=True, exist_ok=True)
    shutil.copy(TEMPLATES / "storage-proxy-delay.lua", workdir / "delay.lua")
    config = workdir / "haproxy.cfg"
    storage = storage or stack.STACK.s3_endpoint_internal.partition("://")[2]
    control = control_dir / "control.sock"
    host_endpoint: str | None = None
    if process:
        config.write_text(render(storage, f"127.0.0.1:{PROCESS_PORT}", str(control), count, delay, seed,
                                 str(workdir / "delay.lua")))
        procs.start(NAME, _process_command(config), cwd=workdir)
        proxy = Proxy(f"http://127.0.0.1:{PROCESS_PORT}", procs.log_path(NAME), control)
    else:
        # in the engines' docker network only; no port on the host unless a host-process engine needs loopback
        config.write_text(render(storage, ":8333", "/control/control.sock", count, delay, seed, "/proxy/delay.lua"))
        log_file = workdir / "requests.log"
        log_file.write_text("")
        run(["docker", "rm", "-f", NAME], capture=True, check=False)
        if is_offline() and run(["docker", "image", "inspect", IMAGE], check=False, capture=True).returncode != 0:
            raise OfflineError(f"Docker image {IMAGE} is not available locally; run `ldbench prepare` first")
        pull_flag = ["--pull=never"] if is_offline() else []
        port_args = ["-p", "127.0.0.1::8333"] if host_engine else []
        run(["docker", "run", "-d", *pull_flag, "--name", NAME, "--hostname", NAME, "--network", stack.NETWORK,
             *port_args, "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{workdir}:/proxy",
             "-v", f"{control_dir}:/control", "--entrypoint", "sh", IMAGE, "-c",
             "exec haproxy -f /proxy/haproxy.cfg >> /proxy/requests.log"], capture=True)
        proxy = Proxy(f"http://{NAME}:8333", log_file, control)
        if host_engine:
            mapped = run(["docker", "port", NAME, "8333/tcp"], capture=True, check=False).stdout or ""
            m = re.search(r"127\.0\.0\.1:(\d+)", mapped)
            if not m:
                stop()
                raise RuntimeError("storage proxy did not publish its loopback port for host engines")
            host_endpoint = f"http://127.0.0.1:{m.group(1)}"

    def ready() -> bool:
        if process and not procs.running(NAME):
            raise StopWaiting("the storage proxy exited:\n" + procs.tail(NAME))
        if not process and run(["docker", "inspect", "-f", "{{.State.Running}}", NAME], capture=True,
                               check=False).stdout.strip() != "true":
            raise StopWaiting("the storage proxy exited:\n" + (run(["docker", "logs", NAME], capture=True,
                                                                  check=False).stderr or ""))
        return proxy._state() is not None

    try:
        wait_until(ready, 60, interval=0.2, what="storage proxy")
    except Exception:
        stop()
        raise
    log.info("storage proxy %s -> %s%s", host_endpoint or proxy.endpoint, storage,
             f", simulated delay {delay['name']} (seed {seed})" if delay else "")
    return proxy, host_endpoint


def _docker_bridge_gateway() -> str:
    """Private bridge gateway IP of the `ldbench` docker network, reachable from containers on that network."""
    if run(["docker", "network", "inspect", stack.NETWORK], capture=True, check=False).returncode != 0:
        run(["docker", "network", "create", stack.NETWORK], capture=True)
    out = run(["docker", "network", "inspect", stack.NETWORK, "-f", "{{(index .IPAM.Config 0).Gateway}}"],
              capture=True).stdout.strip()
    if not out:
        raise RuntimeError(f"cannot determine gateway IP of docker network {stack.NETWORK}; "
                           "set LDBENCH_STORAGE_PROXY_BIND to a private IP reachable by engines")
    return out


def _start_resigning(cluster: dict | None, host_engine: bool) -> s3proxy.ResigningProxy:
    """Start the pure-stdlib re-signing S3 counting proxy for external S3 / command clusters."""
    s = stack.STACK
    ctype = (cluster or {}).get("type", "docker")
    bind = os.environ.get("LDBENCH_STORAGE_PROXY_BIND", "").strip()
    if not bind:
        if ctype == "command":
            raise ValueError("counting S3 requests on a command cluster needs LDBENCH_STORAGE_PROXY_BIND "
                             "(the private IP[:port] of this host that the remote engine can reach)")
        bind = "127.0.0.1:0" if (host_engine or runtime() == "process") else f"{_docker_bridge_gateway()}:0"
    advertise = os.environ.get("LDBENCH_STORAGE_PROXY_ENDPOINT", "").strip() or None
    allow_wildcard = os.environ.get("LDBENCH_STORAGE_PROXY_ALLOW_WILDCARD", "").strip().lower() in ("1", "true", "yes")
    bucket, _, base_prefix = s.warehouse_bucket.partition("/")
    prefix = os.environ.get("LDBENCH_STORAGE_PROXY_PREFIX", base_prefix)
    creds = (s3proxy.CredentialProvider.static(s.access_key, s.secret_key, s.session_token)
             if s.access_key else s3proxy.CredentialProvider(s3proxy.default_credential_loader))
    proxy = s3proxy.ResigningProxy(
        bucket=bucket,
        region=s.region,
        upstream_endpoint=s.s3_endpoint_host,
        upstream_path_style=s.path_style,
        prefix=prefix,
        bind=bind,
        advertise_endpoint=advertise,
        allow_wildcard=allow_wildcard,
        credentials=creds,
    )
    log.info("re-signing storage proxy %s -> %s (bucket %s%s)", proxy.endpoint,
             s.s3_endpoint_host or f"AWS S3 {s.region}", bucket, f", prefix {prefix}" if prefix else "")
    return proxy


def stop() -> None:
    """Stop the proxy, also one that an interrupted run left behind."""
    if runtime() == "process":
        procs.stop(NAME)
    else:
        run(["docker", "rm", "-f", NAME], capture=True, check=False)


def _use_resigning(cluster: dict | None, delay: str | None) -> bool:
    return not delay and (stack.EXTERNAL or (cluster or {}).get("type") == "command")


@contextmanager
def running(delay: str | None = None, round_: int = 0, count: bool = False, storage: str | None = None,
            cluster: dict | None = None, host_engine: bool = False):
    """Run the proxy; engines started inside the block use it as their S3 endpoint (stack.engine_s3_endpoint()).
    `count` logs every request for Proxy.requests(). It starts fresh every time, so every configuration of a round gets
    the same delays for the same requests; rounds differ (seed + round).

    On external stacks or command clusters (without `delay`), runs the pure-stdlib re-signing proxy instead of HAProxy
    and configures engines with plain HTTP, path-style, and dummy keys for the counting pass only."""
    if _use_resigning(cluster, delay):
        proxy = _start_resigning(cluster, host_engine)
        try:
            with stack.s3_through(proxy.endpoint, access_key=s3proxy.DUMMY_ACCESS_KEY,
                                  secret_key=s3proxy.DUMMY_SECRET_KEY, path_style=True, tls=False):
                yield proxy
        finally:
            proxy.close()
        return
    prof = profiles.storage_delay(delay) if delay else None
    control_dir = Path(tempfile.mkdtemp(prefix="ldbench-proxy-"))   # short: a socket path has at most 107 characters
    try:
        proxy, host_endpoint = _start(storage, count, prof, (prof["seed"] + round_) if prof else 0, control_dir,
                                      host_engine=host_engine)
        try:
            with stack.s3_through(proxy.endpoint, host_endpoint=host_endpoint):
                yield proxy
        finally:
            stop()
    finally:
        shutil.rmtree(control_dir, ignore_errors=True)


def described(delay: str) -> dict:
    """What a result records about a simulated delay: all its numbers, so changing the profile changes the machine
    fingerprint too."""
    p = profiles.storage_delay(delay)
    return {"simulated": True, "delay": p["name"], "first_byte_ms": {f"{k:g}": v for k, v in p["first_byte_ms"].items()},
            "bandwidth_mib_s": p["bandwidth_mib_s"], "seed": p["seed"], "source": p["source"]}


# ---------------------------------------------------------------- what a request was for
class ParquetLayouts:
    """Where the footer, the column data and the indexes of the Parquet files are, read from the files themselves
    (directly from the storage, after the pass), so that a byte range can be told apart instead of guessed."""

    def __init__(self, filesystem=None):
        self._fs = filesystem
        self._cache: dict[str, dict | None] = {}
        self.unreadable = 0

    def get(self, path: str) -> dict | None:
        if path not in self._cache:
            try:
                self._cache[path] = self._read(path)
            except Exception as e:  # noqa: BLE001 - e.g. deleted since; classified without it
                log.debug("no Parquet layout of %s: %s", path, e)
                self._cache[path] = None
                self.unreadable += 1
        return self._cache[path]

    def _read(self, path: str) -> dict:
        import pyarrow.parquet as pq

        if self._fs is None:
            self._fs = stack.s3_filesystem()
        with self._fs.open_input_file(path) as f:
            size = f.size()
            f.seek(size - 8)
            tail = f.read(8)
            if tail[4:] != b"PAR1":
                raise ValueError("not a plain Parquet file")
            meta = pq.ParquetFile(f).metadata
        chunks = []
        for g in range(meta.num_row_groups):
            group = meta.row_group(g)
            for c in range(group.num_columns):
                col = group.column(c)
                start = min(x for x in (col.dictionary_page_offset, col.data_page_offset) if x)
                chunks.append((start, start + col.total_compressed_size))
        kv = meta.metadata or {}
        names = set(meta.schema.names)
        # Iceberg writers name the kind in the footer; a position delete file is also known by its two columns
        delete = b"delete-type" in kv or (names <= {"file_path", "pos", "row"} and {"file_path", "pos"} <= names)
        return {"footer": size - 8 - int.from_bytes(tail[:4], "little"), "chunks": chunks, "delete": delete}


def _byte_range(r: dict) -> tuple[int, int, int | None] | None:
    """(first, last, object size) of what a GET asked for; None: the whole object or not known."""
    try:
        if r.get("content_range"):   # what the storage answered: "bytes 0-99/1234"
            span, _, total = r["content_range"].removeprefix("bytes ").partition("/")
            first, _, last = span.partition("-")
            return int(first), int(last), int(total) if total != "*" else None
    except ValueError:
        pass
    return None


def operation(r: dict) -> str:
    """HTTP method, with LIST for a GET on a bucket."""
    bucket_only = "/" not in unquote(r["path"]).strip("/")
    return "LIST" if r["method"] == "GET" and bucket_only else r["method"]


def purpose(r: dict, layouts: ParquetLayouts) -> str:
    """What a request was for, from its path and byte range. What cannot be told apart is `data` (reads of files that
    hold data) or `other`:

    - a read of a whole Parquet file is `data`, though it includes the footer;
    - a read that includes the end of the file is `footer`, though engines read a fixed size there that can include
      indexes and, in small files, data;
    - `index` is known for Parquet only (column, offset and bloom filter indexes);
    - HEAD on a data file is `data`, also when the engine wants the size to find the footer;
    - an equality delete file is `data` unless its writer marked it (Iceberg's own writers do);
    - ORC files are not looked into: their delete files are `data` unless the name says it."""
    op = operation(r)
    if op in ("PUT", "POST", "DELETE"):
        return "write"
    path = unquote(r["path"]).strip("/")
    if op == "LIST" or "/" not in path:
        return "other"
    folder, _, name = path.rpartition("/")
    in_metadata = folder.rpartition("/")[2] == "metadata"
    if name.endswith((".metadata.json", ".metadata.json.gz")) or (in_metadata and name == "version-hint.text"):
        return "table_metadata"
    if in_metadata:
        return "manifest" if name.endswith(".avro") else "other"   # .stats: table statistics
    if name.endswith(".puffin") or "-deletes." in name:            # deletion vectors; Iceberg's delete file names
        return "delete_file"
    if not name.endswith((".parquet", ".orc", ".avro")):
        return "other"
    layout = layouts.get(path) if name.endswith(".parquet") else None
    if layout and layout["delete"]:
        return "delete_file"
    span = _byte_range(r)
    if op == "HEAD" or span is None or name.endswith(".avro"):
        return "data"
    first, last, size = span
    if size is not None and last >= size - 1:
        return "data" if first == 0 else "footer"
    if not layout:
        return "data"
    if first >= layout["footer"]:
        return "footer"
    if any(first < end and last >= start for start, end in layout["chunks"]):
        return "data"
    return "index" if layout["chunks"] and first >= min(s for s, _ in layout["chunks"]) else "other"


def payload_bytes(r: dict) -> int:
    """Body bytes that went over the wire: from the engine for writes, to the engine for reads. Exact
    for a complete message with a Content-Length (all object reads). Otherwise (a chunked listing, an aborted read) it
    is HAProxy's count of the message without its header block, a few dozen bytes too high because of the status line."""
    way, head, length = (("received", "received_head", "received_length") if r["method"] != "GET" else
                         ("sent", "head", "length"))
    counted = max(0, r[way] - int(r.get(head) or 0))
    if not r.get(length):
        return counted if way == "sent" or r["method"] == "PUT" else 0   # HEAD, DELETE and a bare POST have none
    return int(r[length]) if r["term"] == "--" else min(int(r[length]), counted)


def section(requests: list[dict], layouts: ParquetLayouts) -> dict:
    """The `storage` section of a query profile. `ms` is from receiving a request to the last byte of its response, as
    the engine took it. `retries` is null: a proxy sees that a request comes again, not why."""
    import numpy as np

    groups: dict[tuple[str, str], list[dict]] = {}
    for r in requests:
        groups.setdefault((operation(r), purpose(r, layouts)), []).append(r)
    out = []
    for (op, why), rs in sorted(groups.items(), key=lambda kv: (PURPOSES.index(kv[0][1]), kv[0][0])):
        p50, p95 = np.percentile([(r["end"] - r["start"]) / 1000 for r in rs], [50, 95])
        out.append({"op": op, "purpose": why, "count": len(rs), "bytes": sum(payload_bytes(r) for r in rs),
                    "ms": {"p50": round(float(p50), 2), "p95": round(float(p95), 2)}, "retries": None,
                    # answered by the storage; the proxy's own 503 (storage not reachable) ends with another flag
                    "throttled": sum(1 for r in rs if r["status"] in THROTTLED and r["term"] == "--")})
    return {"source": "proxy", "requests": out}


# ---------------------------------------------------------------- the counting pass
def _counted(proxy: Proxy, session, q) -> tuple[list[list[dict]], bool]:
    """The requests of every statement in one execution of a query, and whether one had to be repeated. The requests of an
    attempt that failed because the cluster is still settling are thrown away, not added to those of the next one."""
    from .runner import TRANSIENT_ATTEMPTS, TRANSIENT_PAUSE, is_transient

    out, repeated = [], False
    for stmt in q.statements:
        for attempt in range(TRANSIENT_ATTEMPTS):
            try:
                session.execute(stmt)
                break
            except Exception as e:
                if attempt == TRANSIENT_ATTEMPTS - 1 or not is_transient(e):
                    raise
                log.info("transient error (%s), counting this statement again", stack.mask_secrets(str(e))[:120])
                time.sleep(TRANSIENT_PAUSE)
                proxy.requests()
                repeated = True
        out.append(proxy.requests())
    return out, repeated


def _count_configuration(cfg, bench, t, v, manifest: dict, target, config_id: str) -> dict:
    from .runconfig import access_family
    from .runner import open_configuration

    warmup = cfg.storage_request_warmup() if hasattr(cfg, "storage_request_warmup") else cfg.warmup
    res: dict[str, Any] = {"queries": {}, "unreadable_footers": 0}
    collected: dict[str, dict[str, list[list[dict]]]] = {}
    config_reads = 0
    res_lim = t.resources if t.resources is not None else cfg.resources
    with open_configuration(config_id, t, v, target, bench, t.cluster or cfg.cluster, res_lim, cfg.timeout,
                            manifest["schema"], cfg.access_of(v), label=f"storage-{config_id}",
                            storage_proxy={"delay": cfg.storage_delay, "count": True}) as conf:
        proxy = conf.storage_proxy
        for qid in cfg.queries:
            try:
                q = bench.query(qid, cfg.scale_factor, t.engine)
            except benchmarks.TranslationError:
                continue   # the measured runs report it
            if q.requires and q.requires != access_family(cfg.access_of(v)):
                continue
            try:
                session = conf.session(q.user)
                proxy.requests()   # what belongs to no query: the cluster's start, an execution that failed before
                counted = [_counted(proxy, session, q) for _ in range(warmup + 1)]
                q_reads = sum(len(stmt_reqs) for exec_reqs, _ in counted for stmt_reqs in exec_reqs)
                if q_reads == 0 and config_reads == 0:
                    raise RuntimeError("storage proxy counted 0 reads for this query; "
                                       "the engine may have bypassed the proxy")
                config_reads += q_reads
                # the last one has the same cache state as the measured executions
                collected[qid] = {"storage": counted[-1][0]}
                if warmup and not counted[0][1]:   # a repeated one is not the first: the caches are no longer cold
                    collected[qid]["first_execution"] = counted[0][0]
            except Exception as e:  # noqa: BLE001 - the other queries keep their counts
                res["queries"][qid] = {"error": stack.mask_secrets(str(e))[:500]}
    layouts = ParquetLayouts()
    for qid, kinds in collected.items():
        res["queries"][qid] = {kind: section([r for one in statements for r in one], layouts)
                               for kind, statements in kinds.items()}
        if len(kinds["storage"]) > 1:   # a query profile is of one statement, not of the query
            res["queries"][qid]["statements"] = [section(one, layouts) for one in kinds["storage"]]
    res["unreadable_footers"] = layouts.unreadable
    return res


def run_count_pass(cfg, bench, resolved: dict, manifests: dict) -> dict:
    """Storage requests of every query on every configuration, one query at a time: `storage` is an execution after the
    run's warmups, like the measured ones (an engine that caches files may need no request at all then), `statements` the
    same for each statement of a query with several, and `first_execution` the query's first one on the fresh cluster. A failure is recorded and never fails the run."""
    uses_resigning = any(_use_resigning(t.cluster or cfg.cluster, cfg.storage_delay) for t in cfg.targets)
    warmup = cfg.storage_request_warmup() if hasattr(cfg, "storage_request_warmup") else cfg.warmup
    out: dict[str, Any] = {"simulated_delay": cfg.storage_delay, "warmup": warmup,
                           "proxy": "ldbench-s3proxy" if uses_resigning else IMAGE,
                           "configurations": {}}
    multi_layout = len(cfg.layouts) > 1
    for (t, v), lay in ((tv, lay) for tv in cfg.configurations() for lay in cfg.layouts):
        config_id = f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "")
        log.info("counting storage requests: %s", config_id)
        command_cluster.tear_down_unused(t.cluster or cfg.cluster, cfg.resources, measuring=False)
        try:
            out["configurations"][config_id] = _count_configuration(cfg, bench, t, v, manifests[lay], resolved[t.name],
                                                                    config_id)
        except Exception as e:  # noqa: BLE001
            log.error("counting storage requests of %s failed:\n%s", config_id,
                      stack.mask_secrets(traceback.format_exc()))
            out["configurations"][config_id] = {"error": stack.mask_secrets(str(e))[:1500]}
    return out


def markdown(results: dict) -> list[str]:
    """The requests per query for summary.md."""
    if results.get("storage_requests_pending"):
        return ["**Storage requests:** the run was stopped before they were counted.", ""]
    pass_ = results.get("storage_requests") or {}
    rows = []
    for cid, conf in (pass_.get("configurations") or {}).items():
        delay = conf.get("simulated_delay") or pass_.get("simulated_delay")
        cid += f" (simulated delay {delay})" if delay else ""
        if conf.get("error"):
            rows.append(f"| all | {cid} | failed: {_line(conf['error'])} | | |")
        for qid, q in (conf.get("queries") or {}).items():
            if q.get("error"):
                rows.append(f"| {qid} | {cid} | failed: {_line(q['error'])} | | |")
                continue
            for kind, label in (("first_execution", "first"), ("storage", "after warmup")):
                if kind not in q:
                    continue
                reqs = q[kind]["requests"]
                split = ", ".join(f"{r['op']} {r['purpose']} {r['count']}" for r in reqs)
                rows.append(f"| {qid} | {cid} | {label} | {sum(r['count'] for r in reqs):,}{f' ({split})' if split else ''}"
                            f" | {sum(r['bytes'] for r in reqs) / 1e6:,.2f} MB |")
    # of a merged report: {run id: whether it was stopped before its requests were counted}
    missing = pass_.get("not_counted") or {}
    note = []
    if missing and (rows or any(missing.values())):
        runs = ", ".join(run + (" (stopped before)" if stopped else "") for run, stopped in missing.items())
        note = [f"**Storage requests** were not counted in: {runs}.", ""]
    if not rows:
        return note
    return [*note, "<details><summary>Storage requests per query</summary>", "",
            ("Counted by the storage proxy in a separate, untimed pass, one query at a time. After warmup an "
             "engine can answer from its own caches without a request."), "",
            "| query | configuration | execution | requests | bytes |", "|---|---|---|---|---|", *rows, "", "</details>", ""]


def _line(text: str) -> str:
    return " ".join(str(text).split())[:150].replace("|", "\\|")


def simulated_notices(results: dict) -> list[str]:
    """What a reader must know before looking at timings with a simulated storage delay: one notice per delay. In a merged
    report every configuration has the `storage` settings of its own run, and the notice names the configurations."""
    delayed: dict[str, tuple[dict, list[str]]] = {}
    whole = (results.get("settings") or {}).get("storage")
    for c in results.get("configurations") or []:
        s = whole or c.get("storage")
        if s:
            delayed.setdefault(json.dumps(s, sort_keys=True), (s, []))[1].append(c["id"])
    out = []
    for s, ids in delayed.values():
        which = "" if whole else f" in {', '.join(ids)}"
        out.append(f"Simulated storage{which}: a proxy delayed every S3 response like the profile {s['delay']} (first byte "
                   f"{s['first_byte_ms'].get('50', '?')} ms at the median, {s['bandwidth_mib_s']} MiB/s per request, from "
                   f"{s['source']}). Do not compare these timings with runs that have no simulated delay.")
    return out
