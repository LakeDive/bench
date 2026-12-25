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
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb as package
import pytest
import requests

from ldbench import benchmarks, engines, runconfig, runner, stack
from ldbench.engines import _process, _worker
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
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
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
    monkeypatch.setattr(engine, "_install", lambda *a: pytest.fail("installed"))
    with pytest.raises(ValueError, match="returns wrong rows"):
        engine.ENGINE.resolve(version)


def test_latest_becomes_an_exact_version_once(monkeypatch):
    versions = iter(["2.0.1", "2.0.2"])
    monkeypatch.setattr(_process, "latest_release", lambda package: next(versions))
    monkeypatch.setattr(engine, "_install", lambda v, recorded: {"package": f"duckdb=={v}"})
    e = engine.DuckDBEngine()
    assert [e.resolve("latest").version for _ in range(2)] == ["2.0.1", "2.0.1"]
    assert e.resolve("latest").source == {"package": "duckdb==2.0.1"}


class Response:
    def __init__(self, content=b"", data=None):
        self.content, self.data = content, data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def pypi(monkeypatch):
    """PyPI with one package `thing` 1.2, and what was asked for."""
    tag = str(next(_process.sys_tags()))
    content = b"a wheel"
    names = ["thing-1.2-cp27-none-win32.whl", f"thing-1.2-{tag}.whl", "thing-1.2-py2-none-any.whl"]
    seen = SimpleNamespace(urls=[], cmd=[], content=content, name=names[1])
    files = [{"packagetype": "bdist_wheel", "filename": n, "url": f"https://files.pythonhosted.org/{n}",
              "digests": {"sha256": hashlib.sha256(content).hexdigest()}} for n in names]
    files.append({"packagetype": "sdist", "filename": "thing-1.2.tar.gz"})

    def get(url, timeout):
        seen.urls.append(url)
        return Response(seen.content, {"urls": files})

    def run(cmd, **kw):
        seen.cmd = cmd
        assert Path(cmd[-1]).read_bytes() == content
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_process.requests, "get", get)
    monkeypatch.setattr(_process.subprocess, "run", run)
    return seen


def test_a_wheel_comes_from_pypi_and_its_hash_is_recorded(pypi, tmp_path):
    assert _process.install_wheels(tmp_path / "site", {"thing": "1.2"}) == {
        pypi.name: hashlib.sha256(pypi.content).hexdigest()}
    assert pypi.urls == ["https://pypi.org/pypi/thing/1.2/json", f"https://files.pythonhosted.org/{pypi.name}"]
    assert {"--no-config", "--no-index", "--no-deps"} <= set(pypi.cmd) and pypi.cmd[-1].endswith(pypi.name)


@pytest.mark.parametrize("breaks, tries", [(2, 3), (3, 3)])
def test_a_download_that_breaks_is_tried_again(monkeypatch, breaks, tries):
    seen, waits = [], []

    def get(url, timeout):
        seen.append(url)
        if len(seen) <= breaks:
            raise requests.exceptions.ChunkedEncodingError("IncompleteRead")
        return Response(b"all of it")

    monkeypatch.setattr(_process.requests, "get", get)
    monkeypatch.setattr(_process.time, "sleep", waits.append)
    if breaks < 3:
        assert _process.fetch("https://example.org/x", timeout=1).content == b"all of it"
    else:
        with pytest.raises(requests.exceptions.ChunkedEncodingError):
            _process.fetch("https://example.org/x", timeout=1)
    assert len(seen) == tries and waits == [2, 10]


def test_an_answer_that_is_an_error_is_not_asked_for_again(monkeypatch):
    r, seen = requests.Response(), []
    r.status_code = 404
    monkeypatch.setattr(_process.requests, "get", lambda url, timeout: seen.append(url) or r)
    with pytest.raises(requests.HTTPError):
        _process.fetch("https://example.org/x", timeout=1)
    assert len(seen) == 1


def test_a_wheel_with_another_hash_is_not_installed(pypi, tmp_path):
    pypi.content = b"something else"
    with pytest.raises(ValueError, match="is not the file that PyPI announces"):
        _process.install_wheels(tmp_path / "site", {"thing": "1.2"})
    assert not pypi.cmd


def test_a_wheel_that_was_not_measured_is_not_installed(pypi, tmp_path):
    for recorded, message in (({pypi.name: "0" * 64}, "is not the file that was measured"),
                              ({"other.whl": "0" * 64}, "does not have the hash of thing"),
                              ({}, "does not have the hash of thing")):
        with pytest.raises(ValueError, match=message):
            _process.install_wheels(tmp_path / "site", {"thing": "1.2"}, recorded)
        assert not pypi.cmd
    recorded = {pypi.name: hashlib.sha256(pypi.content).hexdigest()}
    assert _process.install_wheels(tmp_path / "site", {"thing": "1.2"}, recorded) == recorded and pypi.cmd


def test_a_package_without_a_wheel_for_this_python_is_refused(pypi, tmp_path, monkeypatch):
    monkeypatch.setattr(_process, "sys_tags", lambda: iter([]))
    with pytest.raises(ValueError, match="PyPI has no wheel of thing 1.2"):
        _process.install_wheels(tmp_path / "site", {"thing": "1.2"})


@pytest.fixture
def install(monkeypatch, tmp_path):
    """The downloads replaced: what `_install` asks for and what it records."""
    log = {"wheels": [], "urls": [], "version": "2.0.1"}

    def wheels(site, packages, recorded):
        log["wheels"].append(packages)
        log["recorded"] = recorded
        return {f"{name}.whl": "hash" for name in packages}

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(_process, "install_wheels", wheels)
    monkeypatch.setattr(_process.requests, "get",
                        lambda url, **kw: log["urls"].append(url) or Response(gzip.compress(b"extension")))
    monkeypatch.setattr(engine, "_ask_once", lambda build, extensions: {
        "version": log["version"], "commit": "abc", "platform": "linux_amd64",
        "extensions": {Path(x).name.split(".")[0]: "c0ffee" for x in extensions}})
    return log


def test_an_install_records_what_it_holds_and_is_not_repeated(install):
    build = engine._install("2.0.1")
    assert install["wheels"] == [{"duckdb": "2.0.1", "pyarrow": engine.PYARROW}]
    assert build["wheels"] == {"duckdb.whl": "hash", "pyarrow.whl": "hash"}
    assert install["urls"][0] == "https://extensions.duckdb.org/v2.0.1/linux_amd64/httpfs.duckdb_extension.gz"
    assert build["extensions"]["iceberg"] == {"url": install["urls"][2], "commit": "c0ffee",
                                              "sha256": hashlib.sha256(b"extension").hexdigest()}
    assert build["kind"] == "pypi" and build["package"] == "duckdb==2.0.1" and build["commit"] == "abc"
    assert engine._install("2.0.1") == build and len(install["urls"]) == 3


def test_an_extension_that_was_not_measured_is_not_loaded(install, monkeypatch, tmp_path):
    build = engine._install("2.0.1")
    recorded = _process.build_hashes(build)
    assert set(recorded) == {"duckdb.whl", "pyarrow.whl", *engine.EXTENSIONS}
    assert engine.ENGINE.resolve("2.0.1", recorded).source == build
    loaded = []
    ask = engine._ask_once
    monkeypatch.setattr(engine, "_ask_once",
                        lambda build, extensions: loaded.extend(extensions) or ask(build, extensions))
    changed = {**recorded, "httpfs": "0" * 64}
    with pytest.raises(ValueError, match="duckdb 2.0.1.* on this machine is not the build that was measured"):
        engine._install("2.0.1", changed)
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "new"))
    with pytest.raises(ValueError, match="httpfs is not the file that was measured"):
        engine._install("2.0.1", changed)
    assert not loaded and not list((tmp_path / "new" / "duckdb").iterdir())
    assert engine._install("2.0.1", recorded) == build and install["recorded"] == recorded
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "newer"))
    with pytest.raises(ValueError, match="^duckdb 2.0.1.* on this machine is not the build"):
        engine._install("2.0.1", {**recorded, "one more.whl": "0" * 64})   # right after the download


def test_a_build_of_an_older_ldbench_is_not_used(install, tmp_path):
    old = tmp_path / "duckdb" / f"2.0.1-{sys.implementation.cache_tag}"
    old.mkdir(parents=True)
    (old / "build.json").write_text('{"package": "without pyarrow"}')
    assert "wheels" in engine._install("2.0.1") and install["wheels"]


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
    ({"cluster": {"type": "command", "deploy": "x", "workers": 1}}, "single node"),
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
    assert found == {"tpcds": ["q21", "q34", "q47", "q57", "q73", "q78", "q83"], "clickbench": ["q28"],
                     "logistics": ["i05"]}


def test_no_query_has_a_statement_that_a_session_refuses():
    kinds = set()
    for name in benchmarks.available():
        bench = benchmarks.load(name)
        for sf in bench.scale_factors():
            for qid in bench.queries:
                try:
                    q = bench.query(qid, sf, "duckdb")
                except benchmarks.TranslationError:
                    continue
                assert not any(worker.REFUSED_FUNCTIONS.search(text) for text in q.statements), (name, qid)
                kinds |= {s.type.name for text in q.statements for s in package.extract_statements(text)}
    assert "SELECT" in kinds and not kinds & {*worker.REFUSED, "EXPLAIN"}


def test_queries_it_would_answer_wrongly_are_refused():
    logistics = benchmarks.load("logistics")
    for qid in ("i01", "i02", "i03", "i04"):
        with pytest.raises(benchmarks.TranslationError, match="not supported by duckdb: .*schema"):
            logistics.query(qid, "1", "duckdb")
        assert logistics.query(qid, "1", "trino").override is None
    with pytest.raises(benchmarks.TranslationError, match="not supported by duckdb: DESCRIBE has"):
        logistics.query("i06", "1", "duckdb")


def test_q78_rounds_the_ratio_as_the_answers_do():
    sql = benchmarks.load("tpcds").query("q78", "1", "duckdb").sql
    ratio = next(line for line in sql.splitlines() if line.endswith(" ratio,")).removesuffix(" ratio,")
    con = package.connect()
    for sold, other, answer in ((23, 40, "0.58"), (1, 3, "0.33"), (2, 1, "2.00"), (1, 200, "0.01")):
        (value,), = con.execute(f"SELECT {ratio} FROM (SELECT {sold} ss_qty, {other} ws_qty, NULL cs_qty)").fetchall()
        assert f"{value:.2f}" == answer and abs(float(value) - float(answer)) < 1e-9


def test_the_reasons_of_the_overrides_are_true():
    con = package.connect()
    con.execute("CREATE TABLE b (x INTEGER, y DOUBLE); CREATE TABLE a (z VARCHAR)")
    assert con.execute(benchmarks.load("logistics").query("i05", "1", "duckdb").statements[0]).fetchall() == [
        ("a",), ("b",)]
    assert [row[1] for row in con.execute("DESCRIBE b").fetchall()] == ["INTEGER", "DOUBLE"]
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


@pytest.mark.parametrize("rows", [0, 1, worker.FIRST_ROWS - 1, worker.FIRST_ROWS, worker.FIRST_ROWS + 1, 2048, 2049, 4096,
                                  worker.BATCH_ROWS, 25000, 300000])
def test_without_fetch_all_rows_are_still_read(start, rows):
    r = start().session(None, {}).execute(f"SELECT i, 'x' || i AS s FROM range({rows}) t(i)", fetch=False)
    assert r.rows is None and r.row_count == rows and r.columns == ["i", "s"]
    if rows < worker.FIRST_ROWS or VERSION.startswith("1."):
        assert r.engine_stats["planning_ms"] > 0


def test_an_error_after_the_first_rows_fails_the_statement(start):
    s = start().session(None, {})
    with pytest.raises(RuntimeError, match="too late"):
        s.execute("SELECT CASE WHEN i = 3000000 THEN error('too late') ELSE i::VARCHAR END FROM range(5000000) t(i)",
                  fetch=False)
    assert s.execute("SELECT 1").rows == [(1,)]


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

    s = object.__new__(worker.Session)
    s.con, s.metrics = Con(), worker.METRICS_1
    assert s._stats() == {"analysis_ms": 2, "planning_ms": 4, "scan_bytes_read_storage": 77}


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
    with pytest.raises(_process.ProcessEnded, match="signal 11") as e:
        s.execute(LONG)
    assert e.value.error_kind is None   # it ran alone, so it was the cause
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
        with pytest.raises(RuntimeError, match="cancelled") as e:
            s.execute(LONG)
        assert time.time() - t0 < 5 and e.value.error_kind == "cancelled"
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
    monkeypatch.setattr(_process, "CANCEL_GRACE_S", 0.3)
    s = start().session(None, {})
    s.execute("SELECT 1")
    s.running.process.proc.send_signal(signal.SIGSTOP)
    threading.Timer(0.2, s.cancel).start()
    with pytest.raises(_process.ProcessEnded, match="after it was cancelled") as e:
        s.execute("SELECT 1")
    assert e.value.error_kind == "cancelled"
    assert s.execute("SELECT 1").rows == [(1,)]


@pytest.mark.parametrize("op", ["start", "open"])
def test_a_cancel_before_the_statement_runs_stops_it_and_not_the_next_one(start, monkeypatch, op):
    s = start().session(None, {})
    s.execute("CREATE VIEW v AS SELECT 1")
    s.running.process.kill("a test")
    real, asked = _process.ProcessSession.send, []

    def send(self, process, what, *args, **message):
        out = real(self, process, what, *args, **message)
        asked.append(what)
        if what == op and asked.count(op) == 1:
            s.cancel()
        return out

    monkeypatch.setattr(_process.ProcessSession, "send", send)
    time.sleep(0.2)   # the process ended while nothing ran
    with pytest.raises(RuntimeError, match="cancelled") as e:
        s.execute("SELECT 1")
    assert e.value.error_kind == "cancelled"
    assert s.execute("SELECT 1").rows == [(1,)]
    once = ["start", "open", "execute"]
    # the cancel may come after the session is open; then it does not need to be opened again
    assert asked in ([once] if op == "start" else [once, ["start", "open", "open", "execute"]])
    assert len(s.running.effective_config["restarts"]) == 1


# ---------------------------------------------------------------- several sessions
def together(fn, sessions) -> list:
    """fn(number, session) in a thread for each; what it returns or raises."""
    def call(i):
        try:
            return fn(i, sessions[i])
        except Exception as e:  # noqa: BLE001 - looked at by the test
            return e

    with ThreadPoolExecutor(len(sessions)) as pool:
        return list(pool.map(call, range(len(sessions))))


def test_every_session_gets_its_own_answers(start):
    r = start()
    sessions = [r.session(None, {}) for _ in range(8)]

    def work(i, s):
        s.execute(f"CREATE VIEW mine AS SELECT {i} AS x")   # the same name in all of them
        for n in range(30):
            assert s.execute(f"SELECT x, {n} FROM mine").rows == [(i, n)]
            assert s.execute(f"SELECT x FROM mine, range({n})", fetch=False).row_count == n
            with pytest.raises(RuntimeError, match=f"nothing_{i}_{n}"):
                s.execute(f"SELECT * FROM nothing_{i}_{n}")
        return "done"

    assert together(work, sessions) == ["done"] * 8
    assert not r.effective_config["restarts"]


def test_statements_run_at_the_same_time_and_a_cancel_stops_one(start):
    r = start(cpus=min(2, len(os.sched_getaffinity(0))))
    long, other, short = (r.session(None, {}) for _ in range(3))
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.submit(long.execute, LONG), pool.submit(other.execute, LONG)
        time.sleep(0.5)
        for _ in range(5):
            assert short.execute("SELECT 1").rows == [(1,)]
        assert not first.done() and not second.done()
        long.cancel()
        with pytest.raises(RuntimeError, match="cancelled"):
            first.result(10)
        assert not second.done() and short.execute("SELECT 1").rows == [(1,)]
        other.cancel()
        with pytest.raises(RuntimeError, match="cancelled"):
            second.result(10)
    assert not r.effective_config["restarts"]


def test_the_time_limit_counts_in_every_session(start):
    r = start()
    sessions = [runner._TimeLimit(r.session(None, {}), 0.5) for _ in range(4)]
    failed = together(lambda i, s: s.execute(LONG if i else "SELECT 1"), sessions)
    assert failed[0].rows == [(1,)]
    assert all(isinstance(e, TimeoutError) and e.time_limit_s == 0.5 for e in failed[1:]), failed
    assert [x.rows for x in together(lambda i, s: s.execute(f"SELECT {i}"), sessions)] == [[(i,)] for i in range(4)]
    assert not r.effective_config["restarts"]


def test_the_memory_limit_under_load_ends_all_statements_and_starts_one_process(start, monkeypatch):
    r = start(memory="500m", config={"memory_limit": "20GB"})
    sessions = [r.session(None, {}) for _ in range(6)]
    together(lambda i, s: s.execute("SELECT 1"), sessions)
    first, starts, real = r.process.proc.pid, [], _process.Process.__init__

    def process(self, *args):
        starts.append(threading.get_ident())
        real(self, *args)

    monkeypatch.setattr(_process.Process, "__init__", process)
    seen = []

    def work(i, s):
        try:
            s.execute("SELECT count(*) FROM (SELECT DISTINCT hash(i), i FROM range(100000000) t(i))" if i == 0 else LONG)
        except _process.ProcessEnded as e:
            seen.append((e.error_kind, len(r.effective_config["restarts"]), str(e)))
        return s.execute(f"SELECT {i}").rows, r.process.proc.pid

    after = together(work, sessions)
    assert [rows for rows, _ in after] == [[(i,)] for i in range(6)]
    # the restart is recorded before the statements fail, and all of them say why
    assert len(seen) == 6 and {(kind, n) for kind, n, _ in seen} == {("engine_restarted", 1)}
    assert all("the limit is 500 MiB" in text for _, _, text in seen)
    assert len(starts) == 1 and {pid for _, pid in after} == {r.process.proc.pid} != {first}
    assert len(r.effective_config["restarts"]) == 1


def test_a_query_without_memory_left_by_the_others_is_rejected(start):
    r = start(memory="1g", config={"memory_limit": "100MB", "max_temp_directory_size": "0KB"})
    s, other = r.session(None, {}), r.session(None, {})
    large = "SELECT count(*) FROM (SELECT DISTINCT hash(i), i FROM range(30000000) t(i))"

    def kind():
        with pytest.raises(RuntimeError, match="OutOfMemory") as e:
            s.execute(large)
        return e.value.error_kind

    assert kind() is None   # alone: it needs more than there is
    other.execute("SELECT 1")
    assert kind() == "rejected"
    other.close()
    assert kind() is None and s.execute("SELECT 1").rows == [(1,)] and not r.effective_config["restarts"]


def test_the_process_stays_when_all_sessions_are_closed(start):
    r = start()
    pids = set()
    for users in (1, 4, 2):   # a warmup and the levels of a load test
        sessions = [r.session(None, {}) for _ in range(users)]
        together(lambda i, s: s.execute("SELECT 1"), sessions)
        pids.add(r.process.proc.pid)
        for s in sessions:
            s.close()
            s.close()   # also twice
    assert len(pids) == 1 and not r.effective_config["restarts"]


@pytest.mark.parametrize("sql", ["CREATE VIEW v AS SELECT 1", "-- a view\n/* of */ create or replace view \"v\" (x) as SELECT 1",
                                 "CREATE TEMP VIEW v AS SELECT 1"])
def test_a_session_takes_its_views_with_it(start, sql):
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    s.execute(sql)
    assert s.execute("SELECT * FROM v").rows == [(1,)]
    with pytest.raises(RuntimeError, match="v does not exist"):
        other.execute("SELECT * FROM v")
    pid = r.process.proc.pid
    s.close()
    other.close()
    with pytest.raises(RuntimeError, match="v does not exist"):
        r.session(None, {}).execute("SELECT * FROM v")
    assert r.process.proc.pid == pid


@pytest.mark.parametrize("sql", ["CREATE VIEW memory.main.v AS SELECT 1", "CREATE TABLE memory.main.v AS SELECT 1",
                                 "CREATE MACRO memory.main.v() AS TABLE SELECT 1", "BEGIN; CREATE VIEW v AS SELECT 1"])
def test_what_a_session_may_leave_behind_ends_with_the_process(start, sql):
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    s.execute(sql)
    other.execute("SELECT 1")
    pid = r.process.proc.pid
    s.close()
    other.execute("SELECT 1")
    assert r.process.proc.pid == pid   # not while another session is open
    other.close()
    with pytest.raises(RuntimeError, match="does not exist"):
        r.session(None, {}).execute("SELECT * FROM memory.main.v")
    assert r.process.proc.pid != pid and not r.effective_config["restarts"]


def test_a_session_with_another_schema_gets_a_new_process(start):
    r = start()
    real, opened = _process.Process.send, []

    def send(self, op, session=None, **message):   # there is no catalog with these schemas here
        opened.append(message.pop("schema", None))
        return real(self, op, session, **message)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(_process.Process, "send", send)
        pids = []
        for schema in ("a", "a", "b"):
            s = r.session(schema, {})
            s.execute("SELECT 1")
            pids.append(r.process.proc.pid)
            s.close()
    assert pids[0] == pids[1] != pids[2] and [x for x in opened if x] == ["a", "a", "b"]


def test_numbers_of_the_whole_process_only_while_one_session_is_open(start):
    r = start(memory="2g", cpus=min(2, len(os.sched_getaffinity(0))))
    s, other = r.session(None, {}), r.session(None, {})
    small, whole = "SELECT sum(i) FROM range(1000) t(i)", {"process_cpu_ms", "peak_buffer_memory_bytes"}
    before = set(s.execute(small).engine_stats)
    assert "process_cpu_ms" in before and ("peak_buffer_memory_bytes" in before) == VERSION.startswith("2.")
    sort = "SELECT sum(h) FROM (SELECT hash(i) h FROM range(300000000) t(i) ORDER BY h)"
    with ThreadPoolExecutor(1) as pool:
        large = pool.submit(other.execute, sort)
        time.sleep(1)
        stats = s.execute(small).engine_stats
        assert not large.done()
        assert not whole & set(stats) and stats["planning_ms"] > 0 and not stats.get("spilled_bytes")
        other.cancel()
        assert large.exception(20)
    other.close()
    assert set(s.execute(small).engine_stats) == before


def test_the_sessions_that_opened_during_a_statement_are_seen():
    sessions = _worker.Sessions()
    assert sessions.alone() is None
    sessions.add(1)
    before = sessions.alone()
    assert before == sessions.alone() is not None
    sessions.add(1)
    assert sessions.alone() is None
    sessions.add(-1)
    assert sessions.alone() not in (None, before)


def test_a_process_that_ended_while_nothing_ran_is_replaced(start):
    r = start()
    s = r.session(None, {})
    s.execute("SELECT 1")
    r.process.proc.kill()
    r.process.proc.wait()
    time.sleep(0.2)
    assert s.execute("SELECT 1").rows == [(1,)] and r.effective_config["restarts"] == ["the DuckDB process ended: signal 9"]


def test_a_session_that_does_not_close_ends_with_the_process(start, monkeypatch):
    monkeypatch.setattr(_process, "CANCEL_GRACE_S", 0.3)
    r = start()
    s = r.session(None, {})
    s.execute("SELECT 1")
    r.process.proc.send_signal(signal.SIGSTOP)
    s.close()
    assert r.session(None, {}).execute("SELECT 1").rows == [(1,)]
    assert "did not close" in r.effective_config["restarts"][0]


def test_stop_ends_running_statements_and_every_session(start):
    r = start()
    running, idle = r.session(None, {}), r.session(None, {})
    idle.execute("SELECT 1")
    pid = r.process.proc.pid
    with ThreadPoolExecutor(1) as pool:
        long = pool.submit(running.execute, LONG)
        time.sleep(0.3)
        r.stop()
        assert "it was stopped" in str(long.exception(10))
    assert not Path(f"/proc/{pid}").exists() and not r.spill.exists()
    for s in (running, idle):
        with pytest.raises(RuntimeError, match="closed"):
            s.execute("SELECT 1")
        s.close()
    with pytest.raises(RuntimeError, match="stopped"):
        r.session(None, {})
    assert not r.effective_config["restarts"]


def test_a_closed_session_runs_nothing(start):
    s = start().session(None, {})
    s.close()
    with pytest.raises(RuntimeError, match="closed"):
        s.execute("SELECT 1")


@pytest.mark.parametrize("sql", ["SELECT * FROM read_text('/etc/hostname')", "COPY (SELECT 1) TO '/tmp/ldbench-x.csv'",
                                 "ATTACH '/tmp/ldbench-x.db'", "SET enable_external_access = true", "INSTALL spatial",
                                 "SET http_proxy = 'example.com'", "SET SESSION http_proxy = 'example.com'",
                                 "RESET http_proxy", "PRAGMA threads = 8", "SET lock_configuration = false",
                                 "LOAD '/tmp/ldbench-x.duckdb_extension'", "SET enable_profiling = 'json'",
                                 "/* a */ -- b\n set search_path = 'memory.main'", "SELECT 1; SET threads = 1", "USE memory",
                                 "DETACH memory", "SELECT * FROM enable_logging('QueryLog')", "CALL enable_logging()",
                                 'SELECT * FROM "disable_logging" ()', "CALL enable_profiling()",
                                 "SELECT * FROM enable_logging/* a */ -- b\n ('QueryLog')",
                                 "EXPLAIN ANALYZE SELECT * FROM truncate_duckdb_logs()"])
def test_sql_reaches_no_local_file_no_extension_and_no_setting(sql, start):
    with pytest.raises(RuntimeError, match="disabled (by|through) configuration|not allowed: (all|it changes what all) sessions "
                                           "share"):
        start().session(None, {}).execute(sql)


def test_many_comments_do_not_slow_the_check_of_a_statement():
    started = time.monotonic()
    assert not worker.OWN_VIEW.match("/* a */ " * 5000 + "CREATE TABLE t (x int)")
    assert worker.OWN_VIEW.match("/* a * b **/ -- c\n" * 5000 + "CREATE VIEW v AS SELECT 1")
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("sql", ["EXPLAIN ANALYZE CREATE TABLE memory.main.t AS SELECT 1",
                                 "explain /* a */ analyse -- b\n create table memory.main.t as select 1",
                                 "EXPLAIN (ANALYZE, FORMAT json) CREATE TABLE memory.main.t AS SELECT 1"])
def test_explain_analyze_runs_only_a_select(sql, start):
    s = start().session(None, {})
    with pytest.raises(RuntimeError, match="only allowed for a SELECT"):
        s.execute(sql)
    for ok in ("EXPLAIN (SELECT 1)", "EXPLAIN ANALYZE SELECT 1", "/* a */ explain (analyze, format json) with a as (select 1) from a"):
        assert s.execute(ok).row_count == 1
    assert s.explain("CREATE VIEW v AS SELECT 1")
    with pytest.raises(RuntimeError, match="does not exist"):
        s.execute("SELECT * FROM memory.main.t")


def test_the_catalog_is_read_only_and_certificates_are_checked():
    class Db:
        def __init__(self):
            self.statements = []

        def execute(self, sql):
            self.statements.append(sql)

    catalog = {"uri": "https://example.com/catalog", "access_key": "a", "secret_key": "b", "region": "x"}
    w = worker.Worker(None)
    w.db = Db()
    w._attach(**catalog, s3_endpoint="", path_style=False)   # AWS S3
    assert w.db.statements[1] == ("CREATE SECRET ldbench (TYPE s3, KEY_ID 'a', SECRET 'b', REGION 'x', "
                                  "URL_STYLE 'vhost', USE_SSL true)")
    for scheme in ("http", "https"):
        w = worker.Worker(None)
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
    ({"cluster": {"type": "command", "deploy": "x", "workers": 2}}, "duckdb runs on a single node")])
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
                              stdout=subprocess.PIPE, text=True, env={**os.environ, "LDBENCH_HOME": str(tmp_path)})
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
        m.setattr(_process.shutil, "disk_usage", lambda path: free)
        assert start(memory="300m").effective_config["settings"]["max_temp_directory_size"] == "921.5 MiB"
    settings = start(config={"max_temp_directory_size": "10MB"}, memory="300m")
    assert settings.effective_config["settings"]["max_temp_directory_size"] == "9.5 MiB"
    with pytest.raises(RuntimeError, match="max_temp_directory_size"):
        settings.session(None, {}).execute("SELECT count(*) FROM (SELECT hash(i) h FROM range(50000000) t(i) ORDER BY h)")


def test_the_process_ends_with_the_harness(start):
    r = start()
    r.process.ask("open", 1, schema=None)
    r.process.send("execute", 1, sql=LONG, fetch=True)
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

    w = worker.Worker(None)
    w.db = Db()
    catalog = {"uri": "http://example.com", "s3_endpoint": "http://example.com", "access_key": "a",
               "secret_key": "top-secret", "region": "x", "path_style": True}
    w.start = lambda m: w._attach(**catalog)
    requests = _worker.Requests(w, None, _worker.Sessions(), None)
    answer = requests.answer({"op": "start", "id": 1})
    assert not answer["ok"] and "top-secret" not in answer["error"] and "credentials" in answer["error"]
    w.open = lambda m: w.db.execute("SELECT 'top-secret'")
    assert "***" in requests.answer({"op": "open", "id": 2})["error"]


# ---------------------------------------------------------------- the same answers as Trino
def same(theirs, ours) -> bool:
    """`theirs` as recorded: a DOUBLE is a number of JSON, a DECIMAL, a date and other types are text."""
    if theirs is None or isinstance(theirs, bool):
        return ours is theirs
    if isinstance(theirs, float):   # and not a DECIMAL, which would have other digits
        return isinstance(ours, float) and ours == pytest.approx(theirs, rel=1e-14)
    if isinstance(theirs, str) and isinstance(ours, Decimal | float):
        return Decimal(theirs) == Decimal(ours)
    if isinstance(ours, dt.datetime):   # DuckDB and DataFusion make some dates a midnight
        return str(ours) == theirs or str(ours) == f"{theirs} 00:00:00"
    return type(ours) is type(theirs) and ours == theirs or str(ours) == theirs


def other_answers(session, dialect: str) -> list[str]:
    """What the engine does not answer like Trino 484. Queries that the translation or the engine refuses are
    allowed when they are recorded so: an error is no wrong answer."""
    recorded = json.loads(Path(__file__).with_name("data").joinpath("trino_answers.json").read_text())
    found = []
    for q in recorded["queries"]:
        sql = q["sql"]
        for name, values in recorded["tables"].items():
            sql = sql.replace("{" + name + "}", values)
        try:
            rows = session.execute(benchmarks.translate(sql, dialect).strip().rstrip(";")).rows
        except Exception as e:  # noqa: BLE001 - whatever says that there is no answer
            if dialect not in q["refused"]:
                found.append(f"{q['sql']}: {e}")
            continue
        if dialect in q["refused"]:
            found.append(f"{q['sql']}: is not refused")
        elif len(rows) != len(q["answer"]) or not all(
                len(a) == len(b) and all(map(same, a, b)) for a, b in zip(q["answer"], rows, strict=True)):
            found.append(f"{q['sql']}: {rows}, in Trino {q['answer']}")
    return found


def test_answers_are_those_of_trino(start):
    assert other_answers(start().session(None, {}), "duckdb") == []
