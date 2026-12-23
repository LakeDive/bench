"""The storage proxy: what a request was for, its counts, delay profiles, and (with LDBENCH_TEST_STORAGE_PROXY=1, which
downloads the images) HAProxy in front of a real SeaweedFS."""

import base64
import datetime as dt
import functools
import hashlib
import hmac
import http.server
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import zlib
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests
from pyarrow import fs

from ldbench import benchmarks, images, machine, procs, profiles, report, runconfig, runner, site, stack
from ldbench import storageproxy as sp
from ldbench.engines import get as get_engine
from ldbench.engines.trino import config as trino_config

T = "/warehouse/ns/orders-1a"


def req(method="GET", path=T + "/data/a.parquet", span=None, **kw):
    return {"start": 1_000_000, "end": 1_010_000, "method": method, "path": path,
            "content_range": f"bytes {span[0]}-{span[1]}/{span[2]}" if span else "", "length": "",
            "status": 206 if span else 200, "term": "--", "sent": 0, "head": 0, "received": 0, "received_head": 0,
            "received_length": "", **kw}


# ---------------------------------------------------------------- purpose
@pytest.mark.parametrize("method,path,op,purpose", [
    ("GET", T + "/metadata/00001-x.metadata.json", "GET", "table_metadata"),
    ("GET", T + "/metadata/00001-x.metadata.json.gz", "GET", "table_metadata"),
    ("GET", T + "/metadata/version-hint.text", "GET", "table_metadata"),
    ("GET", T + "/metadata/snap-1-x.avro", "GET", "manifest"),
    ("HEAD", T + "/metadata/x-m0.avro", "HEAD", "manifest"),
    ("GET", T + "/metadata/x.stats", "GET", "other"),            # table statistics
    ("GET", T + "/data/x.puffin", "GET", "delete_file"),         # deletion vectors
    ("GET", T + "/data/00000-0-x-00001-deletes.parquet", "GET", "delete_file"),
    ("GET", T + "/data/x.avro", "GET", "data"),                  # an Avro data file, not a manifest
    ("GET", "/warehouse/metadata/data/x.avro", "GET", "data"),   # a schema called metadata
    ("GET", T + "/data/a%20b/x.csv", "GET", "other"),
    ("GET", "/warehouse", "LIST", "other"),
    ("GET", "/warehouse/", "LIST", "other"),
    ("PUT", T + "/metadata/00001-x.metadata.json", "PUT", "write"),
    ("POST", T + "/data/a.parquet", "POST", "write"),
    ("DELETE", T + "/data/a.parquet", "DELETE", "write"),
])
def test_purpose_from_the_path(method, path, op, purpose):
    layouts = sp.ParquetLayouts(fs.LocalFileSystem())
    r = req(method, path)
    assert (sp.operation(r), sp.purpose(r, layouts)) == (op, purpose)


@pytest.fixture
def parquet(tmp_path):
    path = tmp_path / "ns" / "data" / "a.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.table({"a": range(50_000), "b": [str(i) for i in range(50_000)]}), path, row_group_size=20_000,
                   write_page_index=True)
    return str(path)


def test_purpose_from_the_byte_range(parquet):
    layouts = sp.ParquetLayouts(fs.LocalFileSystem())
    size = os.path.getsize(parquet)
    layout = sp.ParquetLayouts(fs.LocalFileSystem())._read(parquet)
    footer, data_end = layout["footer"], max(end for _, end in layout["chunks"])
    assert 4 < data_end < footer < size - 8

    def purpose(first, last):
        # the first path segment is the bucket, as in a request
        return sp.purpose(req(path=parquet, span=(first, last, size)), sp.ParquetLayouts(_Root()))

    assert purpose(size - 8, size - 1) == "footer"
    assert purpose(footer - 100, size - 1) == "footer"          # the fixed-size read at the end
    assert purpose(footer, size - 9) == "footer"                # the second read, when the first was too short
    assert purpose(data_end, footer - 1) == "index"
    assert purpose(data_end - 1, footer - 1) == "data"
    assert purpose(4, 1000) == "data"
    assert purpose(0, 3) == "other"                             # the magic bytes
    assert purpose(0, size - 1) == "data"                       # the whole file in one read
    assert sp.purpose(req(path=parquet), layouts) == "data"


class _Root(fs.SubTreeFileSystem):
    """The local file system with request-like paths (no leading slash)."""

    def __init__(self):
        super().__init__("/", fs.LocalFileSystem())


def test_without_a_readable_footer_only_the_end_of_the_file_is_told_apart():
    layouts = sp.ParquetLayouts(_Root())
    assert sp.purpose(req(path="/gone/data/x.parquet", span=(900, 999, 1000)), layouts) == "footer"
    assert sp.purpose(req(path="/gone/data/x.parquet", span=(800, 899, 1000)), layouts) == "data"   # not guessed: index
    assert layouts.unreadable == 1   # read once


@pytest.mark.parametrize("table", [
    pa.table({"file_path": ["a"], "pos": [1]}),
    pa.table({"id": [1]}).replace_schema_metadata({"delete-type": "equality"}),
])
def test_delete_files_are_known_by_their_content(tmp_path, table):
    path = str(tmp_path / "x.parquet")
    pq.write_table(table, path)
    size = os.path.getsize(path)
    layouts = sp.ParquetLayouts(_Root())
    assert sp.purpose(req(path=path, span=(size - 8, size - 1, size)), layouts) == "delete_file"
    pq.write_table(pa.table({"id": [1], "pos": [2]}), path)
    assert sp.purpose(req(path=path), sp.ParquetLayouts(_Root())) == "data"


# ---------------------------------------------------------------- counts
def test_payload_bytes():
    assert sp.payload_bytes(req(sent=1200, head=170, length="1000")) == 1000
    assert sp.payload_bytes(req(sent=700, head=170, length="1000", term="CD")) == 530   # the client went away
    assert sp.payload_bytes(req("HEAD", sent=150, head=150, length="1000")) == 0
    assert sp.payload_bytes(req("PUT", received=1300, received_head=290, received_length="1000", sent=200)) == 1000
    assert sp.payload_bytes(req("DELETE", received=300, received_head=290, sent=200)) == 0


def test_section_has_the_shape_of_the_query_profile():
    rs = [
        req(path=T + "/metadata/m.avro", length="10", end=1_000_000 + 1000 * ms) for ms in (10, 20, 30)]
    rs += [req("PUT", received_length="7", received=8, status=503), req("PUT", status=503, term="SC", received_length="0")]
    out = sp.section(rs, sp.ParquetLayouts(_Root()))
    assert out == {"source": "proxy", "requests": [
        {"op": "GET", "purpose": "manifest", "count": 3, "bytes": 30, "ms": {"p50": 20.0, "p95": 29.0},
         "retries": None, "throttled": 0},
        # one 503 came from the storage; the other is the proxy's own answer to a refused connection
        {"op": "PUT", "purpose": "write", "count": 2, "bytes": 7, "ms": {"p50": 10.0, "p95": 10.0},
         "retries": None, "throttled": 1}]}
    assert {r["purpose"] for r in out["requests"]} <= set(sp.PURPOSES)


def test_a_lost_log_line_is_an_error_not_a_lower_count(tmp_path):
    log_file = tmp_path / "log"
    log_file.write_text("[NOTICE] haproxy started\n" + json.dumps(req()) + "\n")
    proxy = sp.Proxy("http://x", log_file, tmp_path / "s")
    proxy._state = lambda: (1, 0)
    assert len(proxy.requests()) == 1
    assert proxy.requests() == []
    proxy._state = lambda: (2, 0)
    with pytest.raises(RuntimeError, match="2 requests received, 1 logged"):
        proxy.requests(timeout=0.1)
    assert proxy.requests(timeout=0.1) == []   # the line is lost for good; later queries are still counted
    with open(log_file, "a") as f:
        f.write(json.dumps(req("HEAD")) + "\n")
    proxy._state = lambda: (3, 0)
    assert [r["method"] for r in proxy.requests(timeout=0.1)] == ["HEAD"]


def test_a_request_that_ends_after_the_timeout_is_not_missed(tmp_path):
    log_file = tmp_path / "log"
    log_file.write_text(json.dumps(req()) + "\n")
    proxy = sp.Proxy("http://x", log_file, tmp_path / "s")
    proxy._state = lambda: (2, 1)
    with pytest.raises(RuntimeError, match="1 in progress"):
        proxy.requests(timeout=0.1)
    with open(log_file, "a") as f:
        f.write(json.dumps(req("HEAD")) + "\n")
    proxy._state = lambda: (2, 0)
    assert [r["method"] for r in proxy.requests(timeout=0.1)] == ["HEAD"]


class _Counting:
    """A session and a proxy log: executing a statement logs as many reads as `reads` says next. An exception in `reads`
    logs one read and then fails; None logs a request that HAProxy received but whose line is lost."""

    def __init__(self, tmp_path, reads):
        self.log, self.reads, self.received = tmp_path / "log", {k: iter(v) for k, v in reads.items()}, 0
        self.log.write_text("")
        self.storage_proxy = sp.Proxy("http://x", self.log, tmp_path / "s")
        self.storage_proxy._state = lambda: (self.received, 0)
        self.storage_proxy.requests = functools.partial(self.storage_proxy.requests, timeout=0.05)

    def session(self, user):
        return self

    def execute(self, stmt):
        n = next(self.reads[stmt])
        count = n if isinstance(n, int) else 1
        self.received += count
        if n is not None:
            with open(self.log, "a") as f:
                f.write((json.dumps(req(path=T + "/metadata/m.avro", length="1")) + "\n") * count)
        if isinstance(n, Exception):
            raise n


def _count(monkeypatch, tmp_path, reads, warmup):
    seen = []

    @contextmanager
    def opened(config_id, *args, **kw):
        seen.append((config_id, kw["storage_proxy"]))
        if config_id == "bad/default":
            raise RuntimeError("no start")
        yield _Counting(tmp_path, reads)

    monkeypatch.setattr(runner, "open_configuration", opened)
    monkeypatch.setattr(runner, "TRANSIENT_PAUSE", 0)
    cfg = _run_config(storage_requests=True, warmup=warmup, targets=[
        {"name": "t", "source": "484"}, {"name": "bad", "source": "483"}])
    cfg.queries = list(reads)
    bench = SimpleNamespace(query=lambda qid, sf, engine: SimpleNamespace(requires=None, user=None, statements=[qid]))
    layout = cfg.layouts[0]
    out = sp.run_count_pass(cfg, bench, {"t": None, "bad": None}, {layout: {"schema": "s"}})
    assert seen == [("t/default", {"delay": None, "count": True}), ("bad/default", {"delay": None, "count": True})]
    assert out["configurations"]["bad/default"] == {"error": "no start"}   # and the other configuration is counted
    assert out["proxy"] == sp.IMAGE
    conf = out["configurations"]["t/default"]
    return {q: r if "error" in r else {k: sum(x["count"] for x in v["requests"]) for k, v in r.items()}
            for q, r in conf["queries"].items()}


def test_the_counting_pass(monkeypatch, tmp_path):
    settling = RuntimeError("NO_NODES_AVAILABLE: no nodes")
    counts = _count(monkeypatch, tmp_path, {
        "cold": [9, 5, 2],
        "settling": [settling, 7, 4, 3],     # the failed attempt is not counted, and what follows is not a cold start
        "settling-later": [8, 4, settling, 3],
        "fails": [6, RuntimeError("syntax")],
        "lost": [6, None],
        "after": [4, 0, 0]}, warmup=2)
    assert counts["cold"] == {"first_execution": 9, "storage": 2}
    assert counts["settling"] == {"storage": 3}
    assert counts["settling-later"] == {"first_execution": 8, "storage": 3}
    assert counts["fails"] == {"error": "syntax"}
    assert re.search(r"(\d+) requests received, \d+ logged", counts["lost"]["error"])
    assert counts["after"] == {"first_execution": 4, "storage": 0}   # the failures before did not end the pass


def test_a_repeated_statement_does_not_log_a_key_of_the_storage(monkeypatch, tmp_path, caplog):
    key = "ab/cd+ef-1234"
    monkeypatch.setattr(stack, "STACK", replace(stack.STACK, secret_key=key))
    with caplog.at_level("INFO"):
        _count(monkeypatch, tmp_path, {"q": [RuntimeError(f"NO_NODES_AVAILABLE {'x' * 95}{key}"), 1]}, warmup=0)
    assert "transient error (NO_NODES" in caplog.text and "ab/" not in caplog.text


def test_a_query_with_several_statements_is_counted_per_statement(monkeypatch, tmp_path):
    monkeypatch.setattr(sp, "section", lambda requests, layouts: len(requests))
    cfg = _run_config(storage_requests=True, warmup=1)
    cfg.queries = ["q"]
    monkeypatch.setattr(runner, "open_configuration", lambda *a, **kw: nullcontext(_Counting(
        tmp_path, {"q": [9, 8, 7, 4, 2, 1]})))
    bench = SimpleNamespace(query=lambda *a: SimpleNamespace(requires=None, user=None, statements=["q"] * 3))
    [t] = cfg.targets
    out = sp.run_count_pass(cfg, bench, {t.name: None}, {cfg.layouts[0]: {"schema": "s"}})
    [conf] = out["configurations"].values()
    assert conf["queries"]["q"] == {"first_execution": 24, "storage": 7, "statements": [4, 2, 1]}


def test_without_warmup_there_is_one_execution(monkeypatch, tmp_path):
    assert _count(monkeypatch, tmp_path, {"q": [9]}, warmup=0) == {"q": {"storage": 9}}


def test_in_docker_the_proxy_has_no_port_on_the_host(monkeypatch, tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout="true\n", stderr="")

    monkeypatch.setattr(sp, "run", run)
    monkeypatch.setattr(sp, "runtime", lambda: "docker")
    monkeypatch.setattr(sp, "home", lambda: tmp_path)
    monkeypatch.setattr(sp.Proxy, "_state", lambda self: (0, 0))
    with sp.running("s3-standard", 2, count=True) as proxy:
        assert trino_config.placeholders()["s3_endpoint"] == proxy.endpoint == f"http://{sp.NAME}:8333"
        assert proxy.log_file == tmp_path / "storage-proxy" / "requests.log"
        [start] = [c for c in calls if c[:2] == ["docker", "run"]]
        control = proxy.control.parent
        config = (tmp_path / "storage-proxy" / "haproxy.cfg").read_text()
    assert start == ["docker", "run", "-d", "--name", sp.NAME, "--hostname", sp.NAME, "--network", stack.NETWORK,
                     "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{tmp_path}/storage-proxy:/proxy",
                     "-v", f"{control}:/control", "--entrypoint", "sh", sp.IMAGE, "-c",
                     "exec haproxy -f /proxy/haproxy.cfg >> /proxy/requests.log"]
    assert re.search(r"@sha256:[0-9a-f]{64}$", sp.IMAGE)
    assert f"server storage {stack.STACK.s3_endpoint_internal.removeprefix('http://')}\n" in config
    assert 'stats socket "/control/control.sock"' in config and "bind :8333\n" in config
    assert 'lua-load "/proxy/delay.lua" 3 ' in config and (tmp_path / "storage-proxy" / "delay.lua").exists()
    assert calls[-1] == ["docker", "rm", "-f", sp.NAME] and not control.exists()


@pytest.mark.parametrize("runtime", ["process", "docker"])
def test_stack_down_stops_a_proxy_that_was_left_behind(monkeypatch, tmp_path, runtime):
    stopped = []
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    for module in (sp, stack):
        monkeypatch.setattr(module, "runtime", lambda: runtime)
    monkeypatch.setattr(procs, "stop", lambda name, **kw: stopped.append(name))
    monkeypatch.setattr(sp, "run", lambda cmd, **kw: stopped.append(cmd[-1]))
    stack.down()
    assert stopped[0] == sp.NAME


# ---------------------------------------------------------------- configuration
def test_config_logs_only_when_counting_and_delays_only_with_a_profile():
    plain = sp.render("storage:8333", ":8333", "/c/s", count=True)
    assert "log-format" in plain and "nbthread 1\n" in plain and "lua" not in plain and "bandwidth" not in plain
    slow = sp.render("storage:8333", ":8333", "/c/s", count=False, delay=profiles.storage_delay("s3-standard"), seed=7)
    assert "log-format" not in slow and "nbthread" not in slow
    assert 'lua-load "storage-proxy-delay.lua" 7 0=12 5=15 25=25 50=32 75=41 95=55 100=88' in slow
    assert f"default-limit {50 * 1024 * 1024 * sp.BANDWIDTH_PERIOD_MS // 1000} " in slow
    for text in (plain, slow):
        assert not re.search(r"@[A-Z]+@", text)
        assert [ln.split()[2] for ln in text.splitlines() if ln.startswith("  server ")] == ["storage:8333"]


def test_engines_use_the_proxy_only_while_it_runs():
    direct = trino_config.placeholders()["s3_endpoint"]
    assert direct == stack.STACK.s3_endpoint_internal
    with pytest.raises(KeyError), stack.s3_through("http://proxy:1"):
        assert trino_config.placeholders()["s3_endpoint"] == "http://proxy:1"
        raise KeyError
    assert trino_config.placeholders()["s3_endpoint"] == direct


GOOD = {"name": "x", "source": "https://example.com", "first_byte_ms": {0: 1, 50: 2, 100: 3}, "bandwidth_mib_s": 1, "seed": 0}


@pytest.mark.parametrize("change,message", [
    ({"name": "y"}, "file name"), ({"source": ""}, "come from"), ({"first_byte_ms": {0: 1, 50: 2}}, "0 to 100"),
    ({"first_byte_ms": {0: 1, 50: 5, 100: 3}}, "never decrease"), ({"first_byte_ms": {0: "1; x", 100: 3}}, "percentiles"),
    ({"bandwidth_mib_s": 0}, "above 0"), ({"seed": "1"}, "seed"),
])
def test_delay_profiles_are_checked(tmp_path, change, message):
    path = tmp_path / "x.yaml"
    assert profiles._checked_delay(path, GOOD) == GOOD
    with pytest.raises(ValueError, match=message):
        profiles._checked_delay(path, {**GOOD, **change})


def _run_config(**kw):
    return runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"], **kw})


def test_run_config():
    cfg = _run_config()
    assert (cfg.storage_requests, cfg.storage_delay) == (False, None)
    cfg = _run_config(storage_requests=True, storage_delay="s3-standard")
    assert (cfg.storage_requests, cfg.storage_delay) == (True, "s3-standard")
    for bad in ({"storage_delay": "../x"}, {"storage_requests": True, "load": {"users": "1"}},
                {"storage_delay": "s3-standard", "load": {"users": "1"}},
                {"storage_delay": "s3-standard", "replay": {"x": 1}},
                {"storage_requests": True, "cluster": {"type": "external"}},
                {"storage_delay": "s3-standard", "targets": [{"source": "484", "cluster": {"type": "command"}}]}):
        with pytest.raises(ValueError, match="storage"):
            _run_config(**bad)


@pytest.mark.parametrize("setting", [{"storage_requests": True}, {"storage_delay": "s3-standard"}])
def test_an_engine_that_would_read_past_the_proxy_is_refused(monkeypatch, setting):
    """Its count would be zero and its delay none, for a reason nobody sees."""
    monkeypatch.setattr(get_engine("trino"), "capabilities", get_engine("trino").capabilities - {"storage_proxy"})
    assert _run_config().queries == ["q01"]
    with pytest.raises(ValueError, match="engine trino"):
        _run_config(**setting)


def test_what_the_counting_pass_records_of_a_failure(monkeypatch, tmp_path):
    """A query the engine has no SQL for is left out; the storage's key is masked before the error is cut."""
    key = "Q7" * 30
    monkeypatch.setattr(stack, "STACK", replace(stack.STACK, secret_key=key))

    def sql(qid, sf, engine):
        if qid == "untranslated":
            raise benchmarks.TranslationError("write an override")
        return SimpleNamespace(requires=None, user=None, statements=[qid])

    @contextmanager
    def opened(config_id, *args, **kw):
        if config_id == "bad/default":
            raise RuntimeError("x" * 1470 + key)
        yield _Counting(tmp_path, {"fails": [RuntimeError("x" * 470 + key)]})

    monkeypatch.setattr(runner, "open_configuration", opened)
    cfg = _run_config(storage_requests=True, targets=[{"name": "t", "source": "484"}, {"name": "bad", "source": "483"}])
    cfg.queries = ["untranslated", "fails"]
    out = sp.run_count_pass(cfg, SimpleNamespace(query=sql), {"t": None, "bad": None},
                            {cfg.layouts[0]: {"schema": "s"}})["configurations"]
    assert out["t/default"]["queries"] == {"fails": {"error": "x" * 470 + "***"}}
    assert out["bad/default"] == {"error": "x" * 1470 + "***"}


def test_a_private_registry_also_has_the_proxy():
    """`images mirror` copies it by tag (docker cannot tag or push a digest), and a run then pulls it from there."""
    def ldbench(*args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("LDBENCH_")}
        return subprocess.run([sys.executable, "-m", "ldbench.cli", *args], env={**base, **env}, capture_output=True,
                              text=True, check=True).stdout

    prefix = "registry.example.com/mirror"
    commands = ldbench("images", "mirror", "--to", prefix, "--trino", "484", "--dry-run").splitlines()
    pushed = [x.split()[-1] for x in commands if x.startswith("docker push")]
    listed = [x.split(" -> ")[1] for x in ldbench("images", "list", "--trino", "484", LDBENCH_IMAGE_REGISTRY=prefix).splitlines()]
    assert set(listed) == set(pushed) and f"{prefix}/{sp.TAG}" in pushed and "@" not in "".join(pushed)
    assert re.search(r"-> haproxy:\S+@sha256:[0-9a-f]{64}", ldbench("images", "list"))   # else by digest


def test_the_summary_shows_the_requests_and_the_simulation():
    row = {"op": "GET", "purpose": "data", "count": 3, "bytes": 2_000_000}
    result = {"storage_requests": {"simulated_delay": None, "configurations": {
        "a/default": {"queries": {"q01": {"first_execution": {"requests": [row]}, "storage": {"requests": []}},
                                  "q02": {"error": "x|y\nz"}}}, "b/default": {"error": "no start"}}}}
    text = "\n".join(sp.markdown(result))
    assert "| q01 | a/default | first | 3 (GET data 3) | 2.00 MB |" in text
    assert "| q01 | a/default | after warmup | 0 | 0.00 MB |" in text
    assert "failed: x\\|y z" in text and "failed: no start" in text
    assert sp.markdown({}) == []


def _result(run_id, delay=None):
    """A small result.json, simulated or not."""
    storage = sp.described(delay) if delay else None
    execution = {"ok": True, "wall_ms": 10.0, "stats": {}}
    row = {"op": "GET", "purpose": "data", "count": 3, "bytes": 2_000_000}
    return {
        "run_id": run_id, "name": run_id, "started_at": "2026-01-01T00:00:00Z", "run_config": {},
        "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": "1", "layout": "unpartitioned"},
        "settings": {"repetitions": 1, "warmup": 0, "rounds": 1, **({"storage": storage} if delay else {})},
        "machine": machine.describe(topology={"cluster": {"type": "docker"}}, storage=storage),
        "configurations": [{"id": c, "target": c, "variant": "default", "target_spec": c} for c in ("a", "b")],
        "queries": [{"config_id": c, "query": "q01", "status": "ok", "executions": [execution],
                     "summary": {"wall_ms": {"median": 10.0, "min": 10.0, "max": 10.0}}} for c in ("a", "b")],
        "storage_requests": {"simulated_delay": delay, "configurations": {
            "a": {"queries": {"q01": {"storage": {"requests": [row]}}}}}}}


@pytest.mark.parametrize("order", [(None, "s3-standard"), ("s3-standard", None)])
def test_a_merged_report_marks_the_simulated_configurations(tmp_path, order):
    paths = []
    for name, delay in zip(("one-1", "two-2"), order):
        paths.append(tmp_path / f"{name}.json")
        paths[-1].write_text(json.dumps(_result(name, delay)))
    merged = report.load_results(paths)
    a = report.analyze(merged)
    text = report.markdown(merged, a)
    slow = "one" if order[0] else "two"
    normal = "two" if order[0] else "one"
    [notice] = sp.simulated_notices(merged)
    assert f"in {slow}:a, {slow}:b:" in notice and notice in text and normal not in notice
    assert report.payload(merged, a)["meta"]["simulated"] == [notice]
    machines = next(ln for ln in text.splitlines() if "Machine:" in ln)
    assert machines.count(" · docker") == 2
    assert machines.count("SIMULATED") == 1
    assert f"| q01 | {slow}:a (simulated delay s3-standard) | after warmup | 3 " in text   # both runs' counts are there
    assert f"| q01 | {normal}:a | after warmup | 3 " in text


@pytest.mark.parametrize("order", [("counted", "stopped", "never"), ("stopped", "never", "counted")])
def test_a_merged_report_names_the_runs_without_counts(tmp_path, order):
    def merged(names):
        for name in names:
            r = _result(f"{name}-1")
            if name != "counted":
                del r["storage_requests"]
            if name == "stopped":
                r["storage_requests_pending"] = True
            (tmp_path / f"{name}.json").write_text(json.dumps(r))
        result = report.load_results([tmp_path / f"{n}.json" for n in names])
        return report.markdown(result, report.analyze(result))
    text = merged(order)
    [note] = [ln for ln in text.splitlines() if "were not counted" in ln]
    assert "stopped-1 (stopped before)" in note and "never-1" in note and "counted-1" not in note.replace("not counted", "")
    assert "| q01 | counted:a | after warmup | 3 " in text and "the run was stopped" not in text
    assert "were not counted in: stopped-1 (stopped before), never-1." in merged(("stopped", "never"))
    assert "orage requests" not in merged(("never", "never"))


def test_a_single_report_and_the_site(tmp_path):
    slow, normal = _result("one-1", "s3-standard"), _result("two-2")
    [notice] = sp.simulated_notices(slow)
    assert notice.startswith("Simulated storage: ") and sp.simulated_notices(normal) == []
    assert "imulated" not in report.markdown(normal, report.analyze(normal))
    # lists of single queries across runs have no place for the notice
    assert len(site._query_rows(normal, report.analyze(normal))) == 1
    assert site._query_rows(slow, report.analyze(slow)) == []


def test_a_simulated_run_is_another_machine():
    topology = {"cluster": {"type": "docker"}, "resources": {"memory": "10g"}}
    plain = machine.describe(topology=dict(topology))
    slow = machine.describe(topology=dict(topology), storage=sp.described("s3-standard"))
    faster = machine.describe(topology=dict(topology), storage={**sp.described("s3-standard"), "bandwidth_mib_s": 100})
    assert "SIMULATED" not in plain["display"] and "storage" not in plain["topology"]
    assert slow["display"].endswith("SIMULATED storage delay s3-standard")
    assert (plain["profile"], slow["profile"]) == (None, "SIMULATED storage delay s3-standard")
    assert len({plain["fingerprint"], slow["fingerprint"], faster["fingerprint"]}) == 3


# ---------------------------------------------------------------- HAProxy in front of a real S3 server
live = pytest.mark.skipif(os.environ.get("LDBENCH_TEST_STORAGE_PROXY") != "1",
                          reason="downloads HAProxy and SeaweedFS: set LDBENCH_TEST_STORAGE_PROXY=1")
STORAGE = "127.0.0.1:18433"
METRICS = "http://127.0.0.1:18490/metrics"


@pytest.fixture(scope="module")
def storage(tmp_path_factory):
    """SeaweedFS on its own ports, with the request counters of its metrics endpoint."""
    home = tmp_path_factory.mktemp("home")
    mp = pytest.MonkeyPatch()
    mp.setenv("LDBENCH_HOME", os.environ.get("LDBENCH_HOME") or str(home))
    mp.setenv("LDBENCH_RUNTIME", "process")
    data = tmp_path_factory.mktemp("storage")
    weed = images.pull(stack.SEAWEEDFS_IMAGE)
    procs.start("test-storage", [
        str(weed.path("/usr/bin/weed")), "server", f"-dir={data}", "-ip=127.0.0.1", "-ip.bind=127.0.0.1",
        "-master.port=19433", "-volume.port=18480", "-filer.port=18988", "-s3", f"-s3.port={STORAGE.split(':')[1]}",
        "-s3.port.iceberg=0", "-s3.port.lance=0", f"-s3.config={stack._s3_config()}", "-metricsPort=18490",
        "-volume.max=20", "-master.volumeSizeLimitMB=256"], env={"GODEBUG": "fips140=on"}, cwd=data)
    try:
        for _ in range(60):
            try:
                _s3(STORAGE).create_dir("test")
                with _s3(STORAGE).open_output_stream("test/ready") as f:
                    f.write(b"x")
                break
            except OSError:
                time.sleep(1)
        yield STORAGE
    finally:
        procs.stop("test-storage")
        mp.undo()


def _s3(host):
    return fs.S3FileSystem(access_key=stack.STACK.access_key, secret_key=stack.STACK.secret_key, scheme="http",
                           endpoint_override=host, region="us-east-1", allow_bucket_creation=True)


def signed(method, url, headers=None, body=b""):
    """AWS Signature Version 4 of a request, over the Host header the client uses."""
    u = urlsplit(url)
    now = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    h = {k.lower(): v for k, v in (headers or {}).items()}
    h |= {"host": u.netloc, "x-amz-date": now}
    h.setdefault("x-amz-content-sha256", hashlib.sha256(body).hexdigest())
    names = ";".join(sorted(h))
    canonical = "\n".join([method, u.path, "&".join(sorted(p if "=" in p else p + "=" for p in u.query.split("&") if p)),
                           *(f"{k}:{h[k]}" for k in sorted(h)), "", names, h["x-amz-content-sha256"]])
    scope = f"{now[:8]}/us-east-1/s3/aws4_request"
    key = b"AWS4" + stack.STACK.secret_key.encode()
    for part in scope.split("/"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    to_sign = f"AWS4-HMAC-SHA256\n{now}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    h["authorization"] = (f"AWS4-HMAC-SHA256 Credential={stack.STACK.access_key}/{scope}, SignedHeaders={names}, "
                          f"Signature={hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()}")
    return h


def call(proxy, method, path, headers=None, body=b""):
    url = proxy.endpoint + path
    return requests.request(method, url, headers=signed(method, url, headers, body), data=body or None, timeout=30)


def raw(proxy, method, path, headers, chunks, first_line=None):
    """A request written byte by byte: returns the interim and the final status line."""
    host, port = urlsplit(proxy.endpoint).netloc.split(":")
    seen = []
    with socket.create_connection((host, int(port)), timeout=30) as s, s.makefile("rb") as f:
        head = f"{first_line or f'{method} {path} HTTP/1.1'}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        s.sendall(head.encode() + b"\r\n")
        if headers.get("expect"):
            seen.append(f.readline().split()[1])
            assert f.readline() == b"\r\n"
        for c in chunks:
            s.sendall(c)
        seen.append(f.readline().split()[1])
    return [int(x) for x in seen]


@live
def test_signed_requests_pass_unchanged(storage):
    blob = os.urandom(300_000)
    key = "/test/" + quote("a b+c=ü.bin", safe="")
    with sp.running(storage=storage, count=True) as proxy:
        r = call(proxy, "PUT", key, body=blob)
        assert r.status_code == 200
        etag = r.headers["ETag"]
        head = call(proxy, "HEAD", key)
        assert (head.status_code, head.headers["Content-Length"], head.content) == (200, "300000", b"")
        part = call(proxy, "GET", key, {"range": "bytes=100-199"})
        assert (part.status_code, part.content, part.headers["Content-Range"]) == (206, blob[100:200], "bytes 100-199/300000")
        assert call(proxy, "GET", key, {"range": "bytes=-5"}).content == blob[-5:]
        assert call(proxy, "GET", key, {"range": "bytes=400000-"}).status_code == 416
        assert call(proxy, "GET", key, {"if-none-match": etag}).status_code == 304
        assert call(proxy, "GET", key, {"if-match": '"other"'}).status_code == 412
        assert call(proxy, "PUT", key, {"if-none-match": "*"}, b"x").status_code == 412
        assert call(proxy, "GET", key).content == blob
        assert call(proxy, "GET", "/test/none").status_code == 404
        url = proxy.endpoint + key
        forged = {**signed("GET", url), "host": "storage.example.com"}
        assert requests.get(url, headers=forged, timeout=30).status_code == 403   # the Host header arrives as sent
        # Expect: 100-continue: the storage says go on before the body is sent
        h = signed("PUT", proxy.endpoint + "/test/expect", {"content-length": "3", "expect": "100-continue"}, b"abc")
        assert raw(proxy, "PUT", "/test/expect", h, [b"abc"]) == [100, 200]
        # aws-chunked with a trailing checksum, in an HTTP chunked body
        crc = base64.b64encode(zlib.crc32(b"hello").to_bytes(4, "big")).decode()
        body = f"5\r\nhello\r\n0\r\nx-amz-checksum-crc32:{crc}\r\n\r\n".encode()
        h = signed("PUT", proxy.endpoint + "/test/chunked", {
            "content-encoding": "aws-chunked", "x-amz-decoded-content-length": "5", "x-amz-trailer": "x-amz-checksum-crc32",
            "x-amz-content-sha256": "STREAMING-UNSIGNED-PAYLOAD-TRAILER"}) | {"transfer-encoding": "chunked"}
        assert raw(proxy, "PUT", "/test/chunked", h, [b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body)]) == [200]
        assert call(proxy, "GET", "/test/chunked").content == b"hello"
        # a request that names another server still goes to the storage and nowhere else
        assert raw(proxy, "GET", "", {"host": "example.com"}, [], "GET http://example.com/test/none HTTP/1.1")[0] == 403
        log_text = proxy.log_file.read_text()
        assert "Signature" not in log_text and stack.STACK.access_key + "/" not in log_text


def _server_counts():
    out = {}
    for line in requests.get(METRICS, timeout=10).text.splitlines():
        if line.startswith(("SeaweedFS_s3_request_total{", "SeaweedFS_s3_bucket_traffic_sent_bytes_total{")):
            name, _, value = line.rpartition(" ")
            out[name] = float(value)
    return out


@live
def test_counts_match_the_storage_servers_own(storage):
    before = _server_counts()
    with sp.running(storage=storage, count=True) as proxy:
        s3 = _s3(urlsplit(proxy.endpoint).netloc)
        table = pa.table({"a": range(2_000_000), "b": [i * 7919 % 1_000_003 for i in range(2_000_000)]})
        pq.write_table(table, "test/ns/data/big.parquet", filesystem=s3, row_group_size=100_000)   # multipart upload
        s3.get_file_info(fs.FileSelector("test/ns", recursive=True))
        assert pq.read_table("test/ns/data/big.parquet", filesystem=s3, pre_buffer=False).num_rows == 2_000_000
        size = s3.get_file_info("test/ns/data/big.parquet").size
        errors = []

        def read(i):
            with s3.open_input_file("test/ns/data/big.parquet") as f:
                if len(f.read_at(4096, (i * 7919) % (size - 4096))) != 4096:
                    errors.append(i)

        threads = [threading.Thread(target=lambda n=n: [read(n * 100 + i) for i in range(20)]) for n in range(50)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert not errors
        rs = proxy.requests()
        layouts = sp.ParquetLayouts(_s3(storage))
        counted = sp.section(rs, layouts)["requests"]
    after = _server_counts()
    delta = {k: after[k] - before.get(k, 0) for k in after}
    server_requests = sum(v for k, v in delta.items() if "request_total" in k)
    server_bytes = sum(v for k, v in delta.items() if "sent_bytes" in k)
    # the layouts were read directly after the pass: HEAD + 2 or 3 reads that the proxy must not have seen
    assert sum(r["count"] for r in counted) == len(rs) >= 1000
    assert len(rs) < server_requests <= len(rs) + 6
    object_reads = [r for r in rs if sp.operation(r) == "GET"]
    assert sum(map(sp.payload_bytes, object_reads)) <= server_bytes
    by = {(r["op"], r["purpose"]) for r in counted}
    assert {("GET", "data"), ("GET", "footer"), ("PUT", "write"), ("POST", "write"), ("LIST", "other")} <= by


@live
def test_a_client_that_goes_away_is_counted_with_what_it_got(storage):
    _s3(storage).create_dir("test")
    with _s3(storage).open_output_stream("test/large") as f:
        f.write(bytes(60_000_000))
    with sp.running(storage=storage, count=True) as proxy:
        url = proxy.endpoint + "/test/large"
        r = requests.get(url, headers=signed("GET", url), stream=True, timeout=30)
        next(r.iter_content(65536))
        r.close()
        [gone] = proxy.requests()
        assert 65536 <= sp.payload_bytes(gone) < 60_000_000
        assert call(proxy, "HEAD", "/test/large").status_code == 200


@live
def test_delays_follow_the_profile_and_the_seed(storage):
    s3 = _s3(storage)
    with s3.open_output_stream("test/slow") as f:
        f.write(bytes(16 << 20))

    def first_bytes(round_):
        with sp.running("s3-standard", round_, count=True, storage=storage) as proxy:
            session = requests.Session()
            url = proxy.endpoint + "/test/slow"
            for i in range(120):
                r = session.get(url, headers=signed("GET", url, {"range": f"bytes={i}-{i}"}), timeout=30)
                assert r.status_code == 206
            assert len(call(proxy, "GET", "/test/slow").content) == 16 << 20
            rs = proxy.requests()
        ms = [(r["end"] - r["start"]) / 1000 for r in rs]
        return ms[:-1], ms[-1]   # one byte each, so the time to the first byte; the large transfer

    one, transfer = first_bytes(0)
    again, _ = first_bytes(0)
    other, _ = first_bytes(1)
    # medians: a busy machine makes single requests late
    assert statistics.median(abs(a - b) for a, b in zip(one, again)) < 3      # same seed, same delays
    assert statistics.median(abs(a - b) for a, b in zip(one, other)) > 5
    assert 11 <= min(one) and 25 <= sorted(one)[60] <= 42                     # the profile's minimum and its median, 32
    assert 320 <= transfer <= 620                                             # 16 MiB at 50 MiB/s, plus the first byte


class _Discard(http.server.BaseHTTPRequestHandler):
    """A storage that takes uploads as fast as they come: SeaweedFS itself can be slower than the limit."""

    def do_PUT(self):
        left = int(self.headers["Content-Length"])
        while left:
            left -= len(self.rfile.read(min(left, 1 << 20)))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@live
def test_uploads_have_the_bandwidth_of_the_profile(storage):
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Discard) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        times = {}
        for delay in (None, "s3-standard"):
            with sp.running(delay, count=True, storage=f"127.0.0.1:{server.server_port}") as proxy:
                assert requests.put(proxy.endpoint + "/b/k", data=bytes(16 << 20), timeout=30).status_code == 200
                [r] = proxy.requests()
                assert sp.payload_bytes(r) == 16 << 20
                times[delay] = (r["end"] - r["start"]) / 1000
        server.shutdown()
    assert times[None] < 320 <= times["s3-standard"] <= 620
