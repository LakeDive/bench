"""The DuckDB engine: what a target and a run config may ask for, and the process that runs DuckDB, tested with a real
DuckDB (the package of the `dev` extra) but without a catalog. The Iceberg tables need the shared stack; see
`ldbench engines check duckdb`."""

import datetime as dt
import gzip
import hashlib
import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb as package
import pytest

from ldbench import benchmarks, engines, runconfig, runner, stack
from ldbench.engines import duckdb as engine
from ldbench.engines.duckdb import worker

VERSION = package.__version__
LONG = "SELECT sum(hash(i)) FROM range(3000000000) t(i)"   # half a minute or more


@pytest.fixture
def start(monkeypatch, tmp_path):
    """start(config=..., ...) runs the installed DuckDB through Engine.start(), without extensions and catalog."""
    build = tmp_path / "build"
    build.mkdir()
    (build / "site").symlink_to(Path(package.__file__).parents[1])
    monkeypatch.setattr(engine, "home", lambda: tmp_path)
    monkeypatch.setattr(engine, "_build_dir", lambda version: build)
    monkeypatch.setattr(engine, "_extension_files", lambda build: [])
    real, started = engine.RunningDuckDB, []

    def running(target, workdir, request, *args):
        started.append(real(target, workdir, {**request, "catalog": None}, *args))
        return started[-1]

    monkeypatch.setattr(engine, "RunningDuckDB", running)
    target = engine.ResolvedTarget("duckdb", VERSION, None, VERSION, None)

    def start(config=None, memory="1g", cpus=1, **kwargs):
        return engine.ENGINE.start(target, {"config": config or {}}, {"memory": memory, "cpus": cpus}, **kwargs)

    yield start
    for r in started:
        r.stop()


# ---------------------------------------------------------------- targets
def test_duckdb_is_a_built_in_engine():
    assert engines.get("duckdb") is engine.ENGINE


@pytest.mark.parametrize("spec", ["", "2.0", "v2.0.1", "2.0.1.dev3", "2.0.1rc1", "main", "../2.0.1", "2.0.1 --pre",
                                  "https://example.com/duckdb.whl", "duckdb @ file:///tmp/x", "2.0.1\n"])
def test_only_exact_releases_are_targets(spec):
    with pytest.raises(ValueError, match="exact release"):
        engine._checked_version(spec)


@pytest.mark.parametrize("version", ["1.4.5", "1.5.3"])
def test_versions_with_wrong_results_are_refused(version, monkeypatch):
    monkeypatch.setattr(engine, "_install", lambda v: pytest.fail("installed"))
    with pytest.raises(ValueError, match="returns wrong rows"):
        engine.ENGINE.resolve(version)


def test_latest_becomes_an_exact_version_once(monkeypatch):
    versions = iter(["2.0.1", "2.0.2"])
    monkeypatch.setattr(engine, "_latest", lambda: next(versions))
    monkeypatch.setattr(engine, "_install", lambda v: {"package": f"duckdb=={v}"})
    e = engine.DuckDBEngine()
    assert [e.resolve("latest").version for _ in range(2)] == ["2.0.1", "2.0.1"]
    assert e.resolve("latest").source == {"package": "duckdb==2.0.1"}


def test_the_package_comes_from_pypi_whatever_the_environment_says(monkeypatch, tmp_path):
    seen = {}

    def run(cmd, env, **kw):
        seen.update(cmd=cmd, env=env)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(engine.subprocess, "run", run)
    for name in ("UV_INDEX", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_FIND_LINKS"):
        monkeypatch.setenv(name, "https://example.com/simple")
    engine._pip_install(tmp_path, "duckdb==2.0.1")
    assert "example.com" not in json.dumps([seen["cmd"], dict(seen["env"])])
    for option in (["--default-index", "https://pypi.org/simple"], ["--only-binary", ":all:"]):
        assert seen["cmd"][seen["cmd"].index(option[0]) + 1] == option[1]
    assert {"--no-config", "--no-deps"} <= set(seen["cmd"])


@pytest.fixture
def install(monkeypatch, tmp_path):
    """The downloads replaced: what `_install` asks for and what it records."""
    log = {"pip": [], "urls": [], "version": "2.0.1"}

    class Response:
        content = gzip.compress(b"extension")

        def raise_for_status(self):
            pass

    monkeypatch.setattr(engine, "home", lambda: tmp_path)
    monkeypatch.setattr(engine, "_pip_install", lambda site, *packages: log["pip"].append(packages))
    monkeypatch.setattr(engine.requests, "get", lambda url, **kw: log["urls"].append(url) or Response())
    monkeypatch.setattr(engine, "_ask_once", lambda build, extensions: {
        "version": log["version"], "commit": "abc", "platform": "linux_amd64",
        "extensions": {Path(x).name.split(".")[0]: "c0ffee" for x in extensions}})
    return log


def test_an_install_records_what_it_holds_and_is_not_repeated(install):
    build = engine._install("2.0.1")
    assert install["pip"] == [("duckdb==2.0.1",)]
    assert install["urls"][0] == "https://extensions.duckdb.org/v2.0.1/linux_amd64/httpfs.duckdb_extension.gz"
    assert build["extensions"]["iceberg"] == {"url": install["urls"][2], "commit": "c0ffee",
                                              "sha256": hashlib.sha256(b"extension").hexdigest()}
    assert build["kind"] == "pypi" and build["package"] == "duckdb==2.0.1" and build["commit"] == "abc"
    assert engine._install("2.0.1") == build and len(install["urls"]) == 3


def test_a_failed_install_leaves_nothing_behind(install, tmp_path):
    install["version"] = "2.0.0"
    with pytest.raises(RuntimeError, match="contains DuckDB 2.0.0"):
        engine._install("2.0.1")
    assert list((tmp_path / "duckdb").iterdir()) == []


# ---------------------------------------------------------------- run configs
@pytest.mark.parametrize("config", [
    {"extension_directory": "/tmp"}, {"custom_extension_repository": "https://example.com"},
    {"allow_unsigned_extensions": True}, {"enable_external_access": True}, {"allowed_directories": "/"},
    {"temp_directory": "/tmp"}, {"log_query_path": "/tmp/x"}, {"http_proxy": "example.com"}, {"s3_endpoint": "x"},
    {"THREADS": 2}, {"threads; LOAD x": 1}])
def test_settings_outside_the_list_are_refused(config, start):
    with pytest.raises(ValueError, match="cannot be changed by a run config"):
        start(config)


@pytest.mark.parametrize("config", [
    {"threads": "2"}, {"threads": True}, {"threads": 1.5}, {"memory_limit": "1GB'; LOAD x; --"}, {"memory_limit": 5},
    {"disabled_optimizers": "a, b'"}, {"enable_external_file_cache": "false"}, {"preserve_insertion_order": 0}])
def test_values_of_another_kind_are_refused(config, start):
    with pytest.raises(ValueError, match="takes"):
        start(config)


def test_the_settings_of_the_list_reach_duckdb(start):
    config = {"threads": 2, "enable_external_file_cache": False, "disabled_optimizers": "filter_pushdown,top_n",
              "memory_limit": "300MiB"}
    settings = start(config).effective_config["settings"]
    assert settings["threads"] == "2" and settings["enable_external_file_cache"] == "false"
    assert set(settings["disabled_optimizers"].split(",")) == {"filter_pushdown", "top_n"}
    assert settings["memory_limit"] == "300.0 MiB"


def test_the_list_only_names_settings_that_duckdb_has(start):
    from_iceberg = {n for n in engine.SETTINGS if n.startswith("iceberg_")}   # the extension's, not loaded here
    assert set(engine.SETTINGS) - from_iceberg <= set(start().effective_config["settings"])


@pytest.mark.parametrize("kwargs, message", [
    ({"cluster": {"type": "docker", "workers": 2}}, "single node"),
    ({"cluster": {"type": "external", "url": "http://example.com"}}, "single node"),
    ({"cluster": {"type": "command", "start": "x"}}, "single node"),
    ({"access_control": {"mode": "opa"}}, "access control"), ({"catalogs": ("iceberg", "staging")}, "only the iceberg"),
    ({"cpus": 1.5}, "whole CPUs"), ({"cpus": 100000}, "whole CPUs"), ({"cpus": 0.5}, "whole CPUs"),
    ({"memory": "much"}, "resources.memory")])
def test_what_it_cannot_do_is_refused(kwargs, message, start):
    with pytest.raises(ValueError, match=message):
        start(**kwargs)


@pytest.mark.parametrize("kind", ["session", "catalog", "jvm", "resource_groups"])
def test_settings_of_other_kinds_are_refused(kind):
    with pytest.raises(ValueError, match=f"no {kind} settings"):
        engine.ENGINE.start(None, {kind: {"a": "b"}}, {})


def test_a_run_with_workers_is_refused_before_it_starts():
    d = {"targets": [{"source": "484"}, {"source": "2.0.1", "engine": "duckdb"}]}
    assert runconfig.from_dict(d).cluster["workers"] == 0
    with pytest.raises(ValueError, match="duckdb runs on a single node"):
        runconfig.from_dict({**d, "cluster": {"type": "docker", "workers": 3}})
    with pytest.raises(ValueError, match="duckdb runs on a single node"):
        runconfig.from_dict({"targets": [d["targets"][0], {**d["targets"][1], "cluster": {"workers": 1}}]})


# ---------------------------------------------------------------- SQL
def test_overrides_only_where_the_translation_changes_the_query():
    found = {}
    for name in benchmarks.available():
        bench = benchmarks.load(name)
        for qid in bench.queries:
            try:
                q = bench.query(qid, bench.scale_factors()[0], "duckdb")
            except benchmarks.TranslationError:
                continue
            if q.override:
                found.setdefault(name, []).append(qid)
                same = "\n".join(q.statements) == "\n".join(benchmarks._split_statements(q.canonical_sql))
                assert same == ("canonical text as it is" in q.override["reason"])
    assert found == {"tpcds": ["q21", "q34", "q47", "q57", "q73", "q78", "q83"], "clickbench": ["q28"]}


def test_queries_it_would_answer_wrongly_are_refused():
    logistics = benchmarks.load("logistics")
    for qid in ("i01", "i02", "i03", "i04"):
        with pytest.raises(benchmarks.TranslationError, match="not supported by duckdb: .*schema"):
            logistics.query(qid, "1", "duckdb")
        assert logistics.query(qid, "1", "trino").override is None


def test_q78_rounds_the_ratio_as_the_answers_do():
    sql = benchmarks.load("tpcds").query("q78", "1", "duckdb").sql
    ratio = next(line for line in sql.splitlines() if line.endswith(" ratio,")).removesuffix(" ratio,")
    con = package.connect()
    for sold, other, answer in ((23, 40, "0.58"), (1, 3, "0.33"), (2, 1, "2.00"), (1, 200, "0.01")):
        (value,), = con.execute(f"SELECT {ratio} FROM (SELECT {sold} ss_qty, {other} ws_qty, NULL cs_qty)").fetchall()
        assert f"{value:.2f}" == answer and abs(float(value) - float(answer)) < 1e-9


def test_the_reasons_of_the_overrides_are_true():
    con = package.connect()
    assert con.execute("SELECT 3 / 2, 3::BIGINT / 2::BIGINT").fetchall() == [(1.5, 1.5)]
    regex = benchmarks.load("clickbench").query("q28", "1", "duckdb").sql.split("REGEXP_REPLACE(Referer, ")[1]
    regex = regex.split(") AS k")[0]
    assert "'\\1'" in regex
    assert con.execute(f"SELECT REGEXP_REPLACE('https://www.example.com/a', {regex})").fetchall() == [("example.com",)]


# ---------------------------------------------------------------- the process
def test_values_keep_their_types_and_integers_stay_integers(start):
    r = start().session(None, {}).execute(
        "SELECT 9007199254740993::BIGINT AS a, sum(9007199254740993::BIGINT) AS b, 1.10::DECIMAL(9,2) AS c, 1.5e0 AS d, "
        "'x' AS e, DATE '2020-02-29' AS f, TIMESTAMP '2020-02-29 01:02:03.5' AS g, true AS h, NULL AS i")
    assert r.columns == list("abcdefghi") and r.row_count == 1
    assert r.rows == [(9007199254740993, 9007199254740993, Decimal("1.10"), 1.5, "x", dt.date(2020, 2, 29),
                       dt.datetime(2020, 2, 29, 1, 2, 3, 500000), True, None)]
    assert [type(c) for c in r.rows[0][:2]] == [int, int] and str(r.rows[0][2]) == "1.10"


def test_types_that_json_does_not_have(start):
    r = start().session(None, {}).execute(
        "SELECT [1.5::DECIMAL(3,1), NULL] AS a, {'x': 1, 'y': DATE '2020-01-01'} AS b, map {'k': [1]} AS c, "
        "map {DATE '2020-01-01': {'z': 1}} AS d, INTERVAL '26' HOUR AS e, TIME '01:02:03' AS f, 'ab'::BLOB AS g, "
        "TIMESTAMPTZ '2020-01-01 01:00:00+01' AS h, 'nan'::DOUBLE AS i, {'x': {'y': [1]}} AS j")
    row = r.rows[0]
    assert row[:7] == ([Decimal("1.5"), None], (1, dt.date(2020, 1, 1)), {"k": [1]}, {dt.date(2020, 1, 1): (1,)},
                       dt.timedelta(hours=26), dt.time(1, 2, 3), b"ab")
    assert row[7] == dt.datetime(2020, 1, 1, tzinfo=dt.UTC) and row[7].tzinfo
    assert row[8] != row[8] and row[9] == (([1],),)


def test_without_fetch_all_rows_are_still_read(start):
    r = start().session(None, {}).execute("SELECT i FROM range(25000) t(i)", fetch=False)
    assert r.rows is None and r.row_count == 25000


def test_statistics_are_what_duckdb_reports_and_nothing_else(start):
    s = start(memory="500m").session(None, {})
    stats = s.execute("SELECT 1").engine_stats
    assert stats["planning_ms"] > 0 and stats["analysis_ms"] > 0 and stats["process_cpu_ms"] > 0
    # not reported, or reported with another meaning than Trino's
    assert not {"total_cpu_ms", "queued_ms", "physical_input_bytes", "physical_input_positions",
                "peak_user_memory_reservation_bytes"} & set(stats)
    # 2.x also counts the catalog's answers and the spill files
    assert ("scan_bytes_read_storage" in stats) == VERSION.startswith("1.")
    if VERSION.startswith("2."):
        assert stats["spilled_bytes"] == 0
        stats = s.execute("SELECT sum(h) FROM (SELECT hash(i) h FROM range(50000000) t(i) ORDER BY h)").engine_stats
        assert stats["spilled_bytes"] > 0
    # a statement without a profile does not get the numbers of the one before
    assert set(s.execute("CREATE VIEW v AS SELECT 1").engine_stats) == {"process_cpu_ms"}


def test_statistics_of_duckdb_1():
    class Con:
        def get_profiling_information(self, format):
            return json.dumps({"planner": 0.002, "cumulative_optimizer_timing": 0.003, "physical_planner": 0.001,
                               "total_bytes_read": 77, "cpu_time": 9, "system_peak_buffer_memory": 5})

    w = worker.Worker()
    w.con, w.metrics = Con(), worker.METRICS_1
    assert w._stats() == {"analysis_ms": 2, "planning_ms": 4, "scan_bytes_read_storage": 77}


def test_the_process_has_the_cpus_and_the_threads_of_the_limit(start):
    if len(os.sched_getaffinity(0)) < 2:
        pytest.skip("one CPU")
    r = start(cpus=1, config={"threads": 4})   # more threads than CPUs do not get more CPU time
    pid = r.process.proc.pid
    result = r.session(None, {}).execute("SELECT sum(hash(i)) FROM range(100000000) t(i)")
    assert {len(os.sched_getaffinity(int(t))) for t in os.listdir(f"/proc/{pid}/task")} == {1}
    assert result.engine_stats["process_cpu_ms"] < 1.2 * result.wall_ms
    assert start(cpus=2).effective_config["settings"]["threads"] == "2"


def test_too_much_memory_ends_the_query_and_not_the_run(start):
    r = start(memory="400m", config={"memory_limit": "20GB"})   # DuckDB would take more than the limit
    s = r.session(None, {})
    s.execute("CREATE TABLE memory.main.t AS SELECT 1")
    with pytest.raises(RuntimeError, match="the limit is 400 MiB"):
        s.execute("SELECT count(*) FROM (SELECT DISTINCT hash(i), i FROM range(100000000) t(i))")
    assert s.execute("SELECT 1").rows == [(1,)]
    assert len(r.effective_config["restarts"]) == 1 and "400 MiB" in r.effective_config["restarts"][0]


def test_duckdb_keeps_below_the_limit_by_itself(start):
    r = start(memory="400m")
    assert r.effective_config["settings"]["memory_limit"] == "320.0 MiB"
    assert r.session(None, {}).execute(
        "SELECT count(*) FROM (SELECT hash(i) h FROM range(40000000) t(i) ORDER BY h)").rows == [(40000000,)]
    assert r.effective_config["restarts"] == []


def test_a_crash_fails_one_query(start):
    r = start()
    s = r.session(None, {})
    s.execute("SELECT 1")
    threading.Timer(0.3, lambda: r.process.proc.send_signal(signal.SIGSEGV)).start()
    with pytest.raises(engine.ProcessEnded, match="signal 11"):
        s.execute(LONG)
    assert s.execute("SELECT 1").rows == [(1,)]
    assert r.effective_config["restarts"] == ["the DuckDB process ended: signal 11"]


def test_cancel_stops_the_running_statement_only(start):
    s = start().session(None, {})
    s.cancel()   # nothing runs
    assert s.execute("SELECT 1").rows == [(1,)]
    process = s.running.process
    for _ in range(3):
        timers = [threading.Timer(0.2 + i / 50, s.cancel) for i in range(5)]
        for t in timers:
            t.start()
        t0 = time.time()
        with pytest.raises(RuntimeError, match="cancelled"):
            s.execute(LONG)
        assert time.time() - t0 < 5
        for t in timers:
            t.join()
        assert s.execute("SELECT 2").rows == [(2,)]
    assert s.running.process is process and not s.running.effective_config["restarts"]


def test_the_time_limit_of_a_run_stops_the_query(start):
    s = runner._TimeLimit(start().session(None, {}), 0.3)
    with pytest.raises(TimeoutError, match="longer than 0.3 s"):
        s.execute(LONG)
    assert s.execute("SELECT 1").rows == [(1,)]


def test_a_statement_that_ignores_the_cancel_ends_with_its_process(start, monkeypatch):
    monkeypatch.setattr(engine, "CANCEL_GRACE_S", 0.3)
    s = start().session(None, {})
    s.execute("SELECT 1")
    s.running.process.proc.send_signal(signal.SIGSTOP)
    threading.Timer(0.2, s.cancel).start()
    with pytest.raises(engine.ProcessEnded, match="after it was cancelled"):
        s.execute("SELECT 1")
    assert s.execute("SELECT 1").rows == [(1,)]


def test_a_cancel_while_the_session_opens_does_not_break_the_next_statement(start, monkeypatch):
    s = start().session(None, {})
    ask = s.running.process.ask

    def cancelled(op, **message):
        ask(op, **message)   # the process has locked its settings when the answer is "cancelled"
        raise RuntimeError("cancelled")

    monkeypatch.setattr(s.running.process, "ask", cancelled)
    with pytest.raises(RuntimeError, match="cancelled"):
        s.execute("SELECT 1")
    assert s.execute("SELECT 1").rows == [(1,)]


def test_one_session_at_a_time_and_none_after_stop(start):
    r = start()
    s = r.session(None, {})
    with pytest.raises(ValueError, match="one session at a time"):
        r.session(None, {})
    s.execute("CREATE VIEW v AS SELECT 1")
    s.close()
    with pytest.raises(RuntimeError, match="closed"):
        s.execute("SELECT 1")
    other = r.session(None, {})
    first = r.process.proc.pid
    with pytest.raises(RuntimeError, match="v does not exist"):   # nothing is left of the first session
        other.execute("SELECT * FROM v")
    pid = r.process.proc.pid
    assert pid != first and not r.effective_config["restarts"]
    r.stop()
    with pytest.raises(RuntimeError, match="closed"):
        other.execute("SELECT 1")
    with pytest.raises(RuntimeError, match="stopped"):
        r.session(None, {})
    assert not Path(f"/proc/{pid}").exists()


@pytest.mark.parametrize("sql", ["SELECT * FROM read_text('/etc/hostname')", "COPY (SELECT 1) TO '/tmp/ldbench-x.csv'",
                                 "ATTACH '/tmp/ldbench-x.db'", "SET enable_external_access = true", "INSTALL spatial",
                                 "SET http_proxy = 'example.com'", "SET SESSION http_proxy = 'example.com'",
                                 "RESET http_proxy", "PRAGMA threads = 8", "SET lock_configuration = false",
                                 "LOAD '/tmp/ldbench-x.duckdb_extension'"])
def test_sql_reaches_no_local_file_and_no_extension(sql, start):
    with pytest.raises(RuntimeError, match="disabled (by|through) configuration|has been locked"):
        start().session(None, {}).execute(sql)


def test_the_catalog_is_read_only_and_certificates_are_checked():
    class Db:
        def __init__(self):
            self.statements = []

        def execute(self, sql):
            self.statements.append(sql)

    catalog = {"uri": "https://example.com/catalog", "access_key": "a", "secret_key": "b", "region": "x"}
    w = worker.Worker()
    w.db = Db()
    w._attach(**catalog, s3_endpoint="", path_style=False)   # AWS S3
    assert w.db.statements[1] == ("CREATE SECRET ldbench (TYPE s3, KEY_ID 'a', SECRET 'b', REGION 'x', "
                                  "URL_STYLE 'vhost', USE_SSL true)")
    for scheme in ("http", "https"):
        w = worker.Worker()
        w.db = Db()
        w._attach(**catalog, s3_endpoint=f"{scheme}://example.com", path_style=True)
        assert "ENDPOINT 'example.com', URL_STYLE 'path'" in w.db.statements[1]
        verify, secret, attach = w.db.statements
        assert attach.startswith("ATTACH ''") and attach.endswith("READ_ONLY)")
        assert secret.startswith("CREATE SECRET") and f"USE_SSL {str(scheme == 'https').lower()}" in secret
        assert verify == "SET enable_server_cert_verification = true"


def external_stack(**changes):
    return stack.StackInfo(**{"s3_endpoint_internal": "http://in-the-cluster:8333", "s3_endpoint_host": "https://s3.example.com",
                              "catalog_uri_host": "https://catalog.example.com", "access_key": "harness-key",
                              "secret_key": "harness-secret", "session_token": "harness-token", "engine_access_key": "own-key",
                              "engine_secret_key": "own-secret", "region": "eu-west-1", "shared": True, **changes})


def test_on_an_external_stack_duckdb_gets_the_keys_of_the_engines(start, monkeypatch):
    """Also when the stack is chosen after ldbench was imported, like the one of a Kubernetes namespace."""
    requests = []
    monkeypatch.setattr(engine, "RunningDuckDB", lambda target, workdir, request, *args: requests.append(request))
    monkeypatch.setattr(stack, "STACK", external_stack())
    start()
    assert requests[0]["catalog"] == {
        "uri": "https://catalog.example.com", "s3_endpoint": "https://s3.example.com", "access_key": "own-key",
        "secret_key": "own-secret", "region": "eu-west-1", "path_style": True}
    assert "https://catalog.example.com/" in requests[0]["allowed"] and "harness-" not in json.dumps(requests)
    monkeypatch.setattr(stack, "STACK", external_stack(engine_access_key="", engine_secret_key=""))
    with pytest.raises(ValueError, match="LDBENCH_S3_ENGINE_ACCESS_KEY"):
        start()
    monkeypatch.setattr(stack, "STACK", external_stack(engine_access_key=None, engine_secret_key=None))
    start()
    assert requests[1]["catalog"]["access_key"] == "harness-key"


@pytest.mark.parametrize("changes, message", [
    ({"storage_requests": True}, "engine duckdb: it would read past"),
    ({"storage_delay": "s3-standard"}, "engine duckdb: it would read past"),
    ({"cluster": {"type": "kubernetes", "namespace": "bench"}}, "duckdb does not support a kubernetes"),
    ({"cluster": {"type": "command", "deploy": "x"}}, "duckdb does not support a command")])
def test_what_only_trino_supports_is_refused_before_anything_starts(changes, message):
    with pytest.raises(ValueError, match=message):
        runconfig.from_dict({"targets": [{"source": "484"}, {"source": "2.0.1", "engine": "duckdb"}], **changes})


def test_a_storage_without_keys_for_engines_is_refused_before_anything_starts(monkeypatch):
    both = {"targets": [{"source": "484"}, {"source": "2.0.1", "engine": "duckdb"}]}
    monkeypatch.setattr(stack, "STACK", external_stack(engine_access_key="", engine_secret_key=""))
    with pytest.raises(ValueError, match="LDBENCH_S3_ENGINE_ACCESS_KEY"):
        runconfig.from_dict(both)
    assert runconfig.from_dict({"targets": [{"source": "484"}]})     # Trino has the credential chain
    in_kubernetes = {"source": "484", "cluster": {"type": "kubernetes", "namespace": "bench"}}
    assert runconfig.from_dict({"targets": [in_kubernetes, both["targets"][1]]})   # the run chooses that stack later
    monkeypatch.setattr(stack, "STACK", external_stack())
    assert runconfig.from_dict(both)


KILLED = """
import sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ldbench.engines import duckdb as engine
engine.home = lambda: Path(sys.argv[2])
engine._build_dir = lambda version: Path(sys.argv[2]) / "build"
workdir = Path(sys.argv[2]) / "killed"
workdir.mkdir()
target = engine.ResolvedTarget("duckdb", "x", None, "x", None)
r = engine.RunningDuckDB(target, workdir, {}, {}, None)
(r.spill / "duckdb_temp_storage-0.tmp").write_text("x")
print(r.spill, r.process.proc.pid, flush=True)
time.sleep(60)
"""


def test_spill_files_of_a_killed_run_are_removed_and_those_of_a_running_one_are_not(start, tmp_path):
    running = start()
    killed = subprocess.Popen([sys.executable, "-c", KILLED, str(Path(engine.__file__).parents[3]), str(tmp_path)],
                              stdout=subprocess.PIPE, text=True)
    path, pid = killed.stdout.readline().split()
    third = start()   # both others run
    assert Path(path).exists() and running.spill.exists()
    duckdb = os.pidfd_open(int(pid))
    killed.kill()
    killed.wait()
    # ends with its last thread; the state Z in /proc comes earlier, when other threads may still hold the lock
    assert select.select([duckdb], [], [], 30)[0]
    os.close(duckdb)
    assert Path(path, "duckdb_temp_storage-0.tmp").exists()
    fourth = start()
    assert not Path(path).exists() and all(r.spill.exists() for r in (running, third, fourth))
    for r in (running, third, fourth):
        r.stop()
    assert not list((tmp_path / "duckdb").glob("spill-*"))


def test_the_spill_limit_is_set_recorded_and_can_be_changed(start, monkeypatch):
    r = start(memory="300m")
    assert r.effective_config["settings"]["max_temp_directory_size"] == "2.9 GiB"
    free = SimpleNamespace(free=1024**3)
    with monkeypatch.context() as m:
        m.setattr(engine.shutil, "disk_usage", lambda path: free)
        assert start(memory="300m").effective_config["settings"]["max_temp_directory_size"] == "921.5 MiB"
    settings = start(config={"max_temp_directory_size": "10MB"}, memory="300m")
    assert settings.effective_config["settings"]["max_temp_directory_size"] == "9.5 MiB"
    with pytest.raises(RuntimeError, match="max_temp_directory_size"):
        settings.session(None, {}).execute("SELECT count(*) FROM (SELECT hash(i) h FROM range(50000000) t(i) ORDER BY h)")


def test_the_process_ends_with_the_harness(start):
    r = start()
    r.process._send({"op": "open", "id": 1, "schema": None})
    r.process._send({"op": "execute", "id": 2, "sql": LONG, "fetch": True})
    time.sleep(0.2)
    r.process.proc.stdin.close()   # what the end of the harness does
    assert r.process.proc.wait(10) == 0


def test_the_process_gets_no_secret_it_does_not_need(start, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-pass-on")
    r = start()
    proc = Path(f"/proc/{r.process.proc.pid}")
    assert b"do-not-pass-on" not in (proc / "environ").read_bytes()
    assert stack.STACK.secret_key.encode() not in (proc / "cmdline").read_bytes()
    assert stack.STACK.secret_key not in json.dumps(r.effective_config)


def test_errors_never_show_the_storage_secret():
    class Db:
        def execute(self, sql):
            if "top-secret" in sql:
                raise ValueError(f"syntax error: {sql}")

    w = worker.Worker()
    w.db = Db()
    catalog = {"uri": "http://example.com", "s3_endpoint": "http://example.com", "access_key": "a",
               "secret_key": "top-secret", "region": "x", "path_style": True}
    w.start = lambda m: w._attach(**catalog)
    answer = w.answer({"op": "start", "id": 1})
    assert not answer["ok"] and "top-secret" not in answer["error"] and "credentials" in answer["error"]
    w.explain = lambda m: w.db.execute("SELECT 'top-secret'")
    assert "***" in w.answer({"op": "explain", "id": 2})["error"]
