"""The DataFusion engine, tested with a real DataFusion (the package of the `dev` extra) on Parquet files of
this machine. The catalog and the storage need the shared stack; see `ldbench engines check datafusion`. What
it shares with DuckDB (the process, its limits, the downloads) is tested in test_duckdb.py."""

import base64
import datetime as dt
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import datafusion as package
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pyarrow import fs
from test_duckdb import external_stack, other_answers, together

from ldbench import benchmarks, engines, queryprofile, runconfig, runner, stack
from ldbench.engines import _process, _worker
from ldbench.engines import datafusion as engine
from ldbench.engines.datafusion import worker

VERSION = package.__version__
DIGITS = "WITH d (x) AS (VALUES (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)) SELECT "
JOIN = " FROM " + " CROSS JOIN ".join(f"d AS d{i}" for i in range(12)) + " WHERE d0.x + d1.x + d11.x = 100"
BUSY = DIGITS + "count(*)" + JOIN  # goes on after a cancel
LONG = "SELECT count(*) FROM range(1000000000000) WHERE value % 7 = 9"  # stops


@pytest.fixture
def tables(tmp_path):
    """The schema `s`: `t` with two files in the directories of partitions, and `empty`."""
    for part in (0, 1):
        d = tmp_path / "s" / "t-0a1b" / "data" / f"part={part}"
        d.mkdir(parents=True)
        n = range(part * 1000, part * 1000 + 1000)
        pq.write_table(
            pa.table({"part": [part] * 1000, "id": n, "name": [f"n{i}" for i in n]}), d / "a.parquet"
        )
    schema = pa.schema([("id", pa.int64()), ("price", pa.decimal128(7, 2)), ("name", pa.string())])
    return {
        "s": {
            "t": {"files": f"{tmp_path}/s/t-0a1b/data/"},
            "empty": {"schema": base64.b64encode(schema.serialize()).decode()},
        }
    }


@pytest.fixture
def start(monkeypatch, tmp_path, tables):
    """start(config=..., ...) runs the installed DataFusion through Engine.start(), with these tables."""
    build = tmp_path / "build"
    build.mkdir()
    (build / "site").symlink_to(Path(package.__file__).parents[1])
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(engine, "_build_dir", lambda version: build)
    e, started = engine.DataFusionEngine(), []
    e._tables = tables

    def start(config=None, memory="1g", cpus=1, **kwargs):
        target = engine.ResolvedTarget("datafusion", VERSION, None, VERSION, None)
        started.append(e.start(target, {"config": config or {}}, {"memory": memory, "cpus": cpus}, **kwargs))
        return started[-1]

    start.engine = e
    yield start
    for r in started:
        r.stop()


# ---------------------------------------------------------------- targets and run configs
def test_datafusion_is_a_built_in_engine():
    assert engines.get("datafusion") is engine.ENGINE


@pytest.mark.parametrize(
    "spec", ["", "56.0", "v56.0.0", "56.0.0rc1", "main", "../56.0.0", "55.9.9", "9.0.0", "56.0.0\n"]
)
def test_only_releases_from_the_first_tested_one_on_are_targets(spec, monkeypatch):
    monkeypatch.setattr(engine, "_install", lambda *a: pytest.fail("installed"))
    with pytest.raises(ValueError, match="from 56.0.0 on"):
        engine._checked_version(spec)
    assert engine._checked_version("56.0.0") and engine._checked_version("57.1.0")


def test_a_build_has_all_that_datafusion_imports_in_exact_versions(monkeypatch, tmp_path):
    asked = []

    def wheels(site, packages, recorded):
        asked.append(packages)
        site.symlink_to(Path(package.__file__).parents[1])
        return {name: "hash" for name in packages}

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(_process, "install_wheels", wheels)
    build = engine._install(VERSION)
    assert (
        set(asked[0]) - {"typing-extensions"}
        == {"datafusion", "pyarrow", "cloudpickle"}
        == (set(build["wheels"]) - {"typing-extensions"})
    )
    assert ("typing-extensions" in asked[0]) == (
        sys.version_info < (3, 13)
    )  # what the package's metadata says
    assert engine._install(VERSION) == build and len(asked) == 1
    # the build that a result was measured with, and another one: compared before anything runs
    assert engine._install(VERSION, build["wheels"]) == build
    other = {**build["wheels"], "datafusion": "other"}
    with monkeypatch.context() as m:
        m.setattr(engine, "Process", lambda *a: pytest.fail("ran"))
        with pytest.raises(ValueError, match="is not the build that was measured"):
            engine.ENGINE.resolve(VERSION, other)
        m.setenv("LDBENCH_HOME", str(tmp_path / "new"))
        m.setattr(_process, "install_wheels", lambda site, packages, recorded: _process.check_hash(
            "datafusion", "hash", recorded))   # as the real one does before it installs
        with pytest.raises(ValueError, match="datafusion is not the file that was measured"):
            engine.ENGINE.resolve(VERSION, other)
    with pytest.raises(RuntimeError, match=f"contains DataFusion {VERSION}"):
        engine._install("999.0.0")
    assert [d.name for d in (tmp_path / "datafusion").iterdir()] == [engine._build_dir(VERSION).name]


@pytest.mark.parametrize(
    "config, message",
    [
        ({"datafusion.runtime.temp_directory": "/tmp"}, "cannot be changed"),
        ({"datafusion.sql_parser.parse_float_as_decimal": False}, "cannot be changed"),
        ({"batch_size": 1}, "cannot be changed"),
        ({"datafusion.execution.batch_size": "1; x"}, "takes a number"),
        ({"datafusion.execution.parquet.pruning": 1}, "takes true or false"),
    ],
)
def test_settings_outside_the_list_are_refused(config, message, start):
    with pytest.raises(ValueError, match=message):
        start(config)


def test_the_settings_reach_datafusion_and_all_of_them_exist(start, monkeypatch):
    monkeypatch.setattr(_process, "spill_limit", lambda memory: 3 * memory)   # not the free disk of this moment
    r = start({"datafusion.execution.batch_size": 77, "datafusion.optimizer.prefer_hash_join": False}, cpus=1)
    settings = r.effective_config["settings"]
    assert (
        settings["datafusion.execution.batch_size"] == "77"
        and settings["datafusion.execution.target_partitions"] == "1"
    )
    assert settings["datafusion.optimizer.prefer_hash_join"] == "false" and None not in settings.values()
    assert settings["fair_spill_pool"] == str(int(2**30 * 0.8)) and settings["TOKIO_WORKER_THREADS"] == "2"
    assert settings["max_temp_directory_size"] == f"{3 * 2**20}K"
    shown = r.session("s", {}).execute(
        "SELECT value FROM information_schema.df_settings WHERE name LIKE '%temp_dir%size'"
    )
    assert shown.rows == [("3G",)]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"cluster": {"type": "docker", "workers": 2}}, "DataFusion runs on this machine as a single node"),
        ({"access_control": {"mode": "opa"}}, "access control"),
        ({"cpus": 1.5}, "whole CPUs"),
    ],
)
def test_what_it_cannot_do_is_refused(kwargs, message, start):
    with pytest.raises(ValueError, match=message):
        start(**kwargs)


def test_on_an_external_stack_it_gets_the_keys_of_the_engines_and_no_wrong_address(monkeypatch):
    storage = engine.DataFusionEngine._storage
    monkeypatch.setattr(stack, "STACK", external_stack(warehouse_bucket="lake"))
    assert storage() == {
        "uri": "https://catalog.example.com",
        "s3_endpoint": "https://s3.example.com",
        "bucket": "lake",
        "access_key": "own-key",
        "secret_key": "own-secret",
        "region": "eu-west-1",
        "path_style": True,
    }
    monkeypatch.setattr(stack, "STACK", external_stack(path_style=False))
    config = {"targets": [{"source": "56.0.0", "engine": "datafusion"}]}
    with pytest.raises(ValueError, match="LDBENCH_S3_PATH_STYLE=true"):  # before anything starts
        runconfig.from_dict(config)
    monkeypatch.setattr(stack, "STACK", external_stack(path_style=False, s3_endpoint_host=""))  # AWS S3
    assert runconfig.from_dict(config)


def test_without_pyiceberg_the_message_says_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyiceberg.catalog", None)
    with pytest.raises(ValueError, match="uv sync --extra datafusion"):
        runconfig.from_dict({"targets": [{"source": "56.0.0", "engine": "datafusion"}]})


# ---------------------------------------------------------------- SQL
def translated(sql: str) -> str:
    return " ".join(benchmarks.translate(sql, "datafusion").split())


def test_a_cast_that_would_cut_off_a_decimal_is_refused(start):
    for cast in ("CAST(1.5 AS integer)", "CAST(x AS bigint)"):
        with pytest.raises(benchmarks.TranslationError, match="which rounds half up in Trino"):
            translated(f"SELECT {cast} FROM t")
    assert "CAST(NULL AS INT)" in translated("SELECT CAST(NULL AS integer)")
    assert "CAST('5' AS INT)" in translated("SELECT CAST('5' AS integer)")
    decimal = "SELECT CAST(l_tax AS integer), CAST(l_linenumber AS bigint) FROM lineitem"
    assert benchmarks.translate(decimal, "duckdb", "tpch")
    with pytest.raises(benchmarks.TranslationError, match="l_tax.* may make a DECIMAL an integer"):
        benchmarks.translate(decimal, "datafusion", "tpch")
    r = (
        start()
        .session(None, {})
        .execute("SELECT CAST(2.5 AS INT), CAST(round(2.5) AS INT), CAST(round(-2.5) AS INT)")
    )
    assert r.rows == [(2, 3, -3)]  # why


def test_the_columns_of_a_cte_get_their_names_in_its_selects():
    assert translated("WITH t(a, b) AS (SELECT x, x AS y FROM u UNION ALL SELECT 1, 2) SELECT * FROM t") == (
        "WITH t(a, b) AS ( SELECT x AS a, x AS b FROM u UNION ALL SELECT 1 AS a, 2 AS b ) SELECT * FROM t;"
    )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT x, y FROM u ORDER BY b LIMIT 1",
        "SELECT x, count(*) FROM u GROUP BY x",
        "SELECT DISTINCT x, y FROM u",
        "SELECT * FROM u",
    ],
)
def test_but_not_where_a_clause_could_mean_the_new_name(sql):
    assert " AS b" not in translated(f"WITH t(a, b) AS ({sql}) SELECT 1 FROM t").partition(") SELECT")[0]


def test_not_in_a_sorted_union_either(start):
    sql = "SELECT x, y FROM (VALUES (1, 9), (2, 8)) u(x, y) UNION ALL SELECT 5, 1 ORDER BY y LIMIT 1"
    sql = translated(f"WITH t(y, x) AS ({sql}) SELECT y, x FROM t").rstrip(";")
    assert start().session(None, {}).execute(sql).rows == [(5, 1)]


def test_answers_are_those_of_trino(start):
    assert other_answers(start().session(None, {}), "datafusion") == []


def test_a_constant_with_an_exponent_is_a_double(start):
    sql = translated("SELECT 1e0, 1E6 * 2, 1.0, 2e0 / 3").rstrip(";")
    row = start().session(None, {}).execute(sql).rows[0]
    assert row == (1.0, 2e6, Decimal("1.0"), 2 / 3)
    assert [type(v) for v in row] == [float, float, Decimal, float]


def test_a_table_called_top_is_no_keyword(start):
    sql = benchmarks.translate("SELECT top.x FROM (VALUES (5)) AS top(x)", "datafusion").rstrip().rstrip(";")
    assert start().session(None, {}).execute(sql).rows == [(5,)]


ARROW = {
    "integer": pa.int32(),
    "bigint": pa.int64(),
    "double": pa.float64(),
    "real": pa.float32(),
    "date": pa.date32(),
    "varchar": pa.string(),
    "boolean": pa.bool_(),
    "smallint": pa.int16(),
}


def arrow(kind: str) -> pa.DataType:
    if kind.startswith("decimal"):
        return pa.decimal128(*map(int, kind[8:-1].split(",")))
    return pa.timestamp("us") if kind.startswith("timestamp") else ARROW[kind.partition("(")[0]]


@pytest.mark.parametrize("name", benchmarks.available())
def test_every_query_can_be_planned_or_says_why_not(start, tables, name):
    bench = benchmarks.load(name)
    known = benchmarks.column_types(name)
    schema = {
        t: {
            "schema": base64.b64encode(
                pa.schema([(c, arrow(k)) for c, k in cols.items()]).serialize()
            ).decode()
        }
        for t, cols in known.items()
    }
    if name == "logistics":
        schema |= {f"meta_{i:04}": schema["shipments"] for i in range(1, 1001)}
    tables["s"] = schema
    s = start(memory="2g").session("s", {})
    refused, overrides = [], []
    for qid in bench.queries:
        try:
            q = bench.query(qid, bench.scale_factors()[0], "datafusion")
        except benchmarks.TranslationError as e:
            assert "not supported by datafusion: " in str(e)
            refused.append(qid)
            continue
        overrides += [qid] if q.override else []
        for statement in q.statements:
            assert s.explain(statement)
    expected = {
        "tpch": ["q15"],
        "tpcds": ["q21", "q34", "q47", "q54", "q57", "q73", "q78", "q83"],
        "clickbench": ["q28"],
        "hierarchy": ["q03", "q17"],
    }
    assert overrides == expected.get(name, [])
    assert refused == (["i01", "i02", "i03", "i04", "i05", "i06"] if name == "logistics" else [])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM '/etc/hostname'",
        "SELECT * FROM read_parquet('/tmp/x')",
        "COPY (SELECT 1) TO '/tmp/ldbench-x.csv'",
        "CREATE EXTERNAL TABLE x STORED AS CSV LOCATION '/etc/hostname'",
        "CREATE TABLE x AS SELECT 1",
        "CREATE VIEW x AS SELECT 1",
        "SET datafusion.execution.batch_size = 1",
        "RESET datafusion.execution.batch_size",
        "INSERT INTO empty VALUES (1, 1, 'x')",
        "DROP TABLE t",
        "SELECT 1; SELECT 2",
        "EXPLAIN ANALYZE COPY (SELECT 1) TO '/tmp/ldbench-x.csv'",
        "PREPARE p AS SELECT 1",
        "BEGIN",
    ],
)
def test_a_session_runs_only_queries(start, sql):
    s = start().session("s", {})
    with pytest.raises(RuntimeError):
        s.execute(sql)
    assert s.execute("SELECT count(*) FROM t").rows == [(2000,)] and not Path("/tmp/ldbench-x.csv").exists()


# ---------------------------------------------------------------- answers
def test_values_keep_their_types(start):
    r = (
        start()
        .session(None, {})
        .execute(
            "SELECT CAST(9007199254740993 AS BIGINT) AS a, 1.10 AS b, 1.5e0 AS c, 'x' AS d, "
            "DATE '2020-02-29' AS e, "
            "TIMESTAMP '2020-02-29 01:02:03.5' AS f, true AS g, NULL AS h, [1.5, NULL] AS i, "
            "{x: 1, y: DATE '2020-01-01'} AS j, MAP {'k': [1]} AS k, INTERVAL '26' HOUR AS l, "
            "INTERVAL '14' MONTH AS m, X'6162' AS n, arrow_cast('x', 'Utf8') AS o, [{z: [1]}] AS p, "
            "arrow_cast(TIMESTAMP '2020-01-01 00:00:00', 'Timestamp(Microsecond, Some(\"+01:00\"))') AS q, "
            "TIME '01:02:03' AS r"
        )
    )
    assert r.columns == list("abcdefghijklmnopqr") and r.row_count == 1
    row = r.rows[0]
    assert row[:9] == (
        9007199254740993,
        Decimal("1.10"),
        1.5,
        "x",
        dt.date(2020, 2, 29),
        dt.datetime(2020, 2, 29, 1, 2, 3, 500000),
        True,
        None,
        [Decimal("1.5"), None],
    )
    assert row[9:16] == (
        (1, dt.date(2020, 1, 1)),
        {"k": [1]},
        dt.timedelta(hours=26),
        "1-2",
        b"ab",
        "x",
        [([1],)],
    )
    assert type(row[0]) is int and str(row[1]) == "1.10" and row[16].tzinfo and row[17] == dt.time(1, 2, 3)


def test_columns_with_one_name_stay_two(start):
    r = (
        start()
        .session("s", {})
        .execute("SELECT a.id, b.id FROM t a JOIN t b ON a.id = b.id + 1 WHERE a.id = 5")
    )
    assert r.rows == [(5, 4)] and r.columns == ["id", "id"]


def test_the_files_of_all_partitions_and_empty_tables_are_read(start):
    s = start().session("s", {})
    assert s.execute("SELECT part, count(*), min(id) FROM t GROUP BY part ORDER BY part").rows == [
        (0, 1000, 0),
        (1, 1000, 1000),
    ]
    r = s.execute("SELECT * FROM empty")
    assert r.rows == [] and r.columns == ["id", "price", "name"]
    assert s.execute("SELECT count(*), sum(price) FROM iceberg.s.empty").rows == [(0, None)]
    r = s.execute("SELECT * FROM t", fetch=False)
    assert r.rows is None and r.row_count == 2000


def test_a_schema_that_was_not_prepared_is_an_error(start):
    with pytest.raises(RuntimeError, match="the tables of the schema other were not prepared"):
        start().session("other", {}).execute("SELECT 1")


def test_statistics_are_what_the_operators_report(start, tables):
    s = start().session("s", {})
    stats = s.execute("SELECT part, sum(id) FROM t GROUP BY part").engine_stats
    size = sum(f.stat().st_size for f in Path(tables["s"]["t"]["files"]).rglob("*.parquet"))
    assert 0 < stats["physical_input_bytes"] < size and stats["spilled_bytes"] == 0
    assert stats["planning_ms"] > 0 and stats["analysis_ms"] > 0 and stats["process_cpu_ms"] > 0
    assert set(s.execute("SELECT 1").engine_stats) == {
        "analysis_ms",
        "planning_ms",
        "process_cpu_ms",
    }  # nothing read
    with_other = s.running.session("s", {})
    with_other.execute("SELECT 1")
    assert "process_cpu_ms" not in s.execute("SELECT 1").engine_stats
    one_group = "SELECT count(*) FROM t WHERE id < 10"  # the footers say that the other file has none
    assert (
        s.execute(one_group).engine_stats["physical_input_bytes"]
        < s.execute("SELECT count(*) FROM t WHERE id >= 0").engine_stats["physical_input_bytes"]
    )


def test_the_plan_names_no_files_and_counts_joins(start, tmp_path):
    s = start(cpus=1).session("s", {})
    plan = s.explain("SELECT a.name FROM t a JOIN t b ON a.id = b.id LEFT JOIN empty c ON c.id < a.id")
    assert (
        "DataSourceExec: file_groups=1, projection=" in plan
        and ".parquet" not in plan
        and str(tmp_path) not in plan
    )
    assert plan == s.explain(
        "SELECT a.name FROM t a JOIN t b ON a.id = b.id LEFT JOIN empty c ON c.id < a.id"
    )
    joins = engine.ENGINE.plan_joins(plan)
    assert sum(joins.values()) == 2 and any(j.startswith("InnerHashJoin[") for j in joins), joins
    assert any("NestedLoopJoin" in j and "[" not in j for j in joins), joins


def test_the_query_profile_follows_the_format(start, tmp_path):
    s = start(cpus=1).session("s", {})
    part = s.query_profile(
        "SELECT a.name, count(*) FROM t a JOIN t b ON a.id = b.id WHERE a.name <> 'secret-value' "
        "GROUP BY a.name ORDER BY a.name LIMIT 3"
    )
    doc = queryprofile.finish(part, "datafusion")
    text = json.dumps(doc)
    assert "secret-value" not in text and str(tmp_path) not in text and ".parquet" not in text
    by_kind = {}
    for o in doc["operators"]:
        by_kind.setdefault(o["kind"], []).append(o)
    assert {"scan", "join", "aggregation", "top_n"} <= set(by_kind) and "other" not in by_kind
    assert [o["scan"]["table"] for o in by_kind["scan"]] == ["t", "t"]
    assert doc["io"]["input_bytes"] == sum(o["scan"]["io"]["input_bytes"] for o in by_kind["scan"]) > 0
    (join,) = by_kind["join"]
    assert join["join"]["type"] == "inner" and join["keys"] == ["id"] and join["rows_in"] == 4000
    assert by_kind["top_n"][0]["keys"] == ["name"] and by_kind["aggregation"][0]["keys"] == ["name"]
    assert doc["rows_out"] == 3 and doc["phases_ms"]["running"] > 0 and doc["time"]["scheduled_ms"] > 0
    assert {"operators[].time.cpu_ms", "operators[].time.blocked_ms", "engine_ms"} <= set(doc["not_reported"])


# ---------------------------------------------------------------- the process
def test_a_cancelled_statement_that_stops_leaves_the_process_alone(start):
    s = start().session(None, {})
    s.cancel()  # nothing runs
    assert s.execute("SELECT 1").rows == [(1,)]
    process = s.running.process
    for _ in range(2):
        timers = [threading.Timer(0.3 + i / 50, s.cancel) for i in range(5)]
        for t in timers:
            t.start()
        with pytest.raises(RuntimeError, match="cancelled") as e:
            s.execute(LONG)
        assert e.value.error_kind == "cancelled"
        for t in timers:
            t.join()
        assert s.execute("SELECT 2").rows == [(2,)]
    assert s.running.process is process and not s.running.effective_config["restarts"]


def test_one_that_goes_on_ends_with_the_process(start):
    r = start()
    s = r.session(None, {})
    pid = r.process.proc.pid
    threading.Timer(0.5, s.cancel).start()
    began = time.monotonic()
    with pytest.raises(_process.ProcessEnded, match="a cancelled statement went on") as e:
        s.execute(BUSY)
    assert e.value.error_kind == "cancelled" and time.monotonic() - began < 10
    assert s.execute("SELECT 1").rows == [(1,)] and r.process.proc.pid != pid
    assert r.effective_config["restarts"] == ["the DataFusion process ended: a cancelled statement went on"]


def test_a_cancel_ends_the_statements_of_the_others_when_nobody_can_tell_what_runs(start):
    r = start()
    first, second = r.session(None, {}), r.session(None, {})
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(first.execute, LONG), pool.submit(second.execute, LONG)
        time.sleep(0.5)
        first.cancel()
        assert a.exception(10).error_kind == "cancelled" and b.exception(10).error_kind == "engine_restarted"
    assert len(r.effective_config["restarts"]) == 1
    assert [x.rows for x in together(lambda i, s: s.execute(f"SELECT {i}"), [first, second])] == [
        [(0,)],
        [(1,)],
    ]


def test_the_time_limit_stops_all_that_run_too_long_with_at_most_one_restart(start):
    r = start()
    sessions = [runner._TimeLimit(r.session(None, {}), 0.5) for _ in range(3)]
    assert all(isinstance(e, TimeoutError) for e in together(lambda i, s: s.execute(LONG), sessions))
    assert sessions[0].execute("SELECT 1").rows == [(1,)] and len(r.effective_config["restarts"]) <= 1


def test_sessions_share_the_tables_and_get_their_own_answers(start):
    r = start()
    sessions = [r.session("s", {}) for _ in range(8)]

    def work(i, s):
        for n in range(20):
            assert s.execute(f"SELECT id, {i} FROM t WHERE id = {n}").rows == [(n, i)]
            with pytest.raises(RuntimeError, match=f"nothing_{i}_{n}"):
                s.execute(f"SELECT * FROM nothing_{i}_{n}")
        return "done"

    assert together(work, sessions) == ["done"] * 8
    pid = r.process.proc.pid
    for s in sessions:
        s.close()
    assert r.session("s", {}).execute("SELECT 1").rows == [(1,)] and r.process.proc.pid == pid


def test_a_statement_that_never_gives_its_thread_back_does_not_block_the_others(start):
    r = start(cpus=1)
    busy, short = r.session(None, {}), r.session(None, {})
    with ThreadPoolExecutor(1) as pool:
        long = pool.submit(busy.execute, BUSY)
        time.sleep(0.5)
        began = time.monotonic()
        assert short.execute("SELECT count(*) FROM range(1000)").rows == [(1000,)]
        assert time.monotonic() - began < 10 and not long.done()
        r.stop()
        assert long.exception(10)


def test_what_does_not_fit_into_the_pool_is_spilled_and_the_limit_of_the_process_is_above_it(
    start, monkeypatch
):
    monkeypatch.setattr(engine, "MEMORY_SHARE", 0.3)
    r = start(memory="1g")
    s = r.session(None, {})
    result = s.execute(
        "SELECT count(*) FROM (SELECT value * 7 % 20000003 AS k, sum(value) FROM range(20000000) GROUP BY k)"
    )
    assert result.rows == [(20000000,)] and result.engine_stats["spilled_bytes"] > 0
    assert not list(r.spill.rglob("*.*")) and not r.effective_config["restarts"]


def test_a_query_without_memory_left_by_the_others_is_rejected(start, monkeypatch):
    monkeypatch.setattr(engine, "MEMORY_SHARE", 0.3)
    r = start(memory="1g")
    s = r.session(None, {})
    sort = (
        "SELECT max(r) FROM (SELECT row_number() OVER (ORDER BY value % 1000, value) AS r FROM range(20000000))"
    )

    def kind():
        with pytest.raises(RuntimeError, match="Resources exhausted") as e:
            s.execute(sort)
        return e.value.error_kind

    assert kind() is None   # alone it is the query's own fault
    r.session(None, {}).execute("SELECT 1")
    assert kind() == "rejected" and not r.effective_config["restarts"]


def test_the_storage_secret_is_nowhere_to_be_seen(start, monkeypatch):
    r = start()
    s = r.session("s", {})
    s.execute("SELECT 1")
    secret = stack.STACK.secret_key
    proc = Path(f"/proc/{r.process.proc.pid}")
    assert secret.encode() not in (proc / "cmdline").read_bytes() + (proc / "environ").read_bytes()
    assert secret not in json.dumps(r.effective_config) + (r.workdir / "datafusion.log").read_text()
    assert not s.execute(
        "SELECT count(*) FROM information_schema.df_settings WHERE value LIKE '%secret%'"
    ).rows[0][0]

    w = worker.Worker(None)
    w.context = lambda schema: SimpleNamespace(sql=lambda text: 1 / 0)
    requests = _worker.Requests(w, None, _worker.Sessions(), None)
    requests.answer({"op": "start", "id": 1, "temp_directory": "", "storage": {"secret_key": "top-secret"}})
    w.open = lambda m: (_ for _ in ()).throw(ValueError("the key top-secret"))
    assert requests.answer({"op": "open", "id": 2})["error"] == "ValueError: the key ***"


# ---------------------------------------------------------------- tables
COLUMNS = {"id": (1, pa.int64()), "name": (2, pa.string()), "tags": (3, pa.list_(pa.int32()))}


def parquet(columns=None) -> bytes:
    """A file with these columns: name -> field ID and type. The one of a list's elements is 9."""

    def field(name, i, kind):
        if pa.types.is_list(kind):
            kind = pa.list_(field("element", i and 9, kind.value_type))
        return pa.field(name, kind, metadata={"PARQUET:field_id": str(i)} if i else None)

    schema = pa.schema([field(name, *c) for name, c in (columns or COLUMNS).items()])
    out = pa.BufferOutputStream()
    pq.write_table(schema.empty_table(), out)
    return out.getvalue().to_pybytes()


SIZE = len(parquet())


def table(
    files=("a.parquet", "part=1/b.parquet"),
    deletes=(),
    total="2",
    file_format="PARQUET",
    location="s3://lake/s/t-1",
    directory="s3://lake/s/t-1/data/",
    metadata="v1",
    name="t",
):
    """What the engine reads of a PyIceberg table."""
    from pyiceberg.schema import Schema
    from pyiceberg.types import IntegerType, ListType, LongType, NestedField, StringType

    tasks = [
        SimpleNamespace(
            delete_files=deletes,
            file=SimpleNamespace(
                file_path=f"{directory}{f}",
                file_size_in_bytes=SIZE,
                file_format=SimpleNamespace(name=file_format),
            ),
        )
        for f in files
    ]
    schema = Schema(
        NestedField(1, "id", LongType(), required=True),
        NestedField(2, "name", StringType(), doc="a comment"),
        NestedField(3, "tags", ListType(9, IntegerType())),
    )
    return SimpleNamespace(
        name=lambda: ("s", name),
        location=lambda: location,
        metadata_location=metadata,
        scan=lambda: SimpleNamespace(plan_files=lambda: tasks),
        schema=lambda: schema,
        current_snapshot=lambda: total and SimpleNamespace(summary={"total-data-files": total}),
    )


@pytest.fixture
def data(monkeypatch, tmp_path):
    """The data directory of the table in a storage that is a directory here, with the files of table()."""
    storage = tmp_path / "storage"
    directory = storage / "lake" / "s" / "t-1" / "data"
    (directory / "part=1").mkdir(parents=True)
    for name in ("a.parquet", "part=1/b.parquet"):
        (directory / name).write_bytes(parquet())
    files = fs.SubTreeFileSystem(str(storage), fs.LocalFileSystem())
    monkeypatch.setattr(stack, "s3_filesystem", lambda: files)
    return directory


@pytest.fixture
def prepare(monkeypatch):
    """prepare(table, ...) is what prepare_tables() finds for the schema `s`, by the names of the tables."""

    def prepare(*tables):
        monkeypatch.setattr(engine, "_load", lambda schema: {t.name()[1]: t for t in tables})
        e = engine.DataFusionEngine()
        e.prepare_tables(["s"])
        return e._tables["s"]

    return prepare


@pytest.mark.parametrize("location", ["s3://lake/s/t-1", "s3://lake/s/t-1/"])
def test_a_table_is_the_directory_with_exactly_its_files(data, prepare, location):
    assert prepare(table(location=location)) == {"t": {"files": "s3://lake/s/t-1/data/"}}


@pytest.mark.parametrize("total", ["0", None])
def test_an_empty_table_is_its_schema_and_nothing_is_planned(data, prepare, total):
    t = table(total=total)
    t.scan = lambda: pytest.fail("planned")
    schema = pa.ipc.read_schema(pa.py_buffer(base64.b64decode(prepare(t)["t"]["schema"])))
    assert schema.names == ["id", "name", "tags"] and schema.types[0] == pa.int64()
    assert "schema" in prepare(table(total=total, location="s3://lake/s/no-files-yet"))["t"]


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"deletes": ["x"]}, "delete files"),
        ({"file_format": "ORC"}, "ORC files"),
        ({"directory": "s3://lake/elsewhere/"}, "outside of its data directory"),
        ({"files": ["a.parquet"]}, "other files than its current snapshot"),
        ({"files": ["a.parquet", "part=1/b.parquet", "c.parquet"]}, "other files"),
    ],
)
def test_a_table_that_is_more_than_its_files_is_refused(data, prepare, changes, message):
    with pytest.raises(ValueError, match=f"cannot read the table s.t as plain Parquet files: .*{message}"):
        prepare(table(**changes))


@pytest.mark.parametrize("name", ["b.PARQUET", "b.parq", "b", "b.parquet.zst"])
def test_a_file_that_datafusion_would_leave_out_is_refused(data, prepare, name):
    (data / "part=1" / "b.parquet").rename(data / name)
    with pytest.raises(ValueError, match="a file whose name does not end in .parquet"):
        prepare(table(files=["a.parquet", name]))


ID, NAME, TAGS = COLUMNS["id"], COLUMNS["name"], COLUMNS["tags"]


@pytest.mark.parametrize(
    "columns, message",
    [
        ({"id": ID, "old": NAME, "tags": TAGS}, "other columns"),
        ({"id": ID, "name": (7, pa.string()), "tags": TAGS}, "other columns"),
        ({"id": (1, pa.int32()), "name": NAME, "tags": TAGS}, "other columns"),
        ({"id": ID, "name": NAME, "tags": (3, pa.list_(pa.int64()))}, "other columns"),
        ({"name": NAME, "id": ID, "tags": TAGS}, "other columns"),
        ({"id": ID, "name": NAME}, "other columns"),
        ({**COLUMNS, "more": (4, pa.string())}, "other columns"),
        ({name: (None, kind) for name, (_, kind) in COLUMNS.items()}, "no field IDs"),
    ],
    ids=["name", "id", "type", "element", "order", "missing", "more", "no ids"],
)
def test_a_file_with_other_columns_than_the_table_is_refused(data, prepare, monkeypatch, columns, message):
    """However the metadata of the table looks: it may not know the old schema any more."""
    (data / "part=1" / "b.parquet").write_bytes(parquet(columns))
    t = table()
    listing = engine._listing
    monkeypatch.setattr(
        engine, "_listing", lambda d: {f: (SIZE, changed) for f, (_, changed) in listing(d).items()}
    )
    with pytest.raises(ValueError, match=f"cannot read the table s.t as plain Parquet files: .*{message}"):
        prepare(t)


@pytest.mark.parametrize(
    "content, message",
    [
        (b"x" * SIZE, "cannot read the footer of"),
        (parquet({**COLUMNS, "at": (4, pa.timestamp("ns"))}), "cannot compare the columns in .*timestamp"),
    ],
    ids=["damaged", "type"],
)
def test_the_error_for_a_file_names_it_and_its_table(data, monkeypatch, content, message):
    (data / "part=1" / "b.parquet").write_bytes(content)
    with pytest.raises(ValueError, match=f"the table s.t as .*{message}") as e:
        engine._check_columns(table(), "s3://lake/s/t-1/data/part=1/b.parquet")
    assert "s3://lake/s/t-1/data/part=1/b.parquet" in str(e.value)


def test_a_file_that_was_replaced_is_refused(data, prepare):
    (data / "a.parquet").write_bytes(b"x")
    with pytest.raises(ValueError, match="other files than its current snapshot"):
        prepare(table())


@pytest.fixture
def prepared(start, data, monkeypatch):
    """The engine after prepare_tables(), and the tables that the catalog has: tests change them."""
    now = {"t": table(), "empty": table(total="0", name="empty", location="s3://lake/s/empty")}
    monkeypatch.setattr(engine, "_load", lambda schema: dict(now))
    monkeypatch.setattr(engine, "RETRIES_S", (0, 0))
    start.engine.prepare_tables(["s"])
    return start.engine, now


def test_the_tables_are_resolved_before_the_start_and_checked_after_the_run(start, prepared):
    e, now = prepared
    assert e._tables["s"]["t"] == {"files": "s3://lake/s/t-1/data/"} and "schema" in e._tables["s"]["empty"]
    config = start().effective_config
    assert config["table_resolution_ms"] > 0 and config["client"] == "in-process" and config["restarts"] == []
    assert config["notes"] == [engine.NOTE] and "does not use Iceberg metadata to skip files" in engine.NOTE
    assert e.tables_changed(["s"]) is None
    now["t"] = table(metadata="v2")
    assert e.tables_changed(["s"]).startswith("s.t changed during the run")
    now.clear()
    assert e.tables_changed(["s"]).startswith("s.empty changed")


@pytest.mark.parametrize("name", ["stray.parquet", "a.parquet", "../../empty/data/first.parquet"])
def test_a_file_that_came_during_the_run_is_noticed_too(data, prepared, name):
    e, _ = prepared
    time.sleep(0.02)  # so that the file that is replaced has another time
    (data / name).parent.mkdir(parents=True, exist_ok=True)
    (data / name).write_bytes(parquet())
    assert "changed during the run" in e.tables_changed(["s"])


def test_a_request_that_fails_after_the_run_is_tried_again(prepared, monkeypatch):
    e, now = prepared
    left = [OSError("reset"), OSError("reset")]

    def load(schema):
        if left:
            raise left.pop()
        return now

    monkeypatch.setattr(engine, "_load", load)
    assert e.tables_changed(["s"]) is None and not left
    left += [OSError("reset")] * 3
    with pytest.raises(OSError, match="reset"):
        e.tables_changed(["s"])
