"""The engine interface, with a fake engine (tests/plugins/acme-engine) that is built and installed like any
package from outside this repository."""

import dataclasses
import datetime as dt
import gzip
import json
import os
import re
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from ldbench import (
    benchmarks,
    command_cluster,
    engines,
    kube,
    load,
    profiling,
    queryprofile,
    report,
    runconfig,
    runner,
    site,
    sqlcheck,
    stack,
    storageproxy,
    timeuse,
    validate,
)
from ldbench import request as rq
from ldbench.cli import main
from ldbench.engines import conformance
from ldbench.engines.base import ResolvedTarget, StatementResult
from ldbench.engines.trino import TrinoEngine


# ---------------------------------------------------------------- discovery
def test_installed_plugin_is_listed_and_problems_do_not_hide_it(site_packages):
    env = {**os.environ, "PYTHONPATH": str(site_packages)}
    out = subprocess.run([sys.executable, "-c", "from ldbench.cli import main; main()", "engines", "list"], env=env,
                         check=True, capture_output=True, text=True).stdout
    line = {ln.split()[0]: ln for ln in reversed(out.splitlines())}
    assert "built-in" in line["trino"] and "SQL dialect trino" in line["trino"]
    assert "acme-engine 1.2.3" in line["acme"] and "SQL dialect duckdb" in line["acme"]
    assert "cannot be loaded" in line["acme-broken"]
    assert "calls itself 'acme'" in line["acme-alias"]
    assert "not a valid engine name" in line["../acme"]
    assert sum("ignored: the name of a built-in engine" in ln for ln in out.splitlines()) == 1


def test_a_plugin_cannot_replace_a_built_in_engine(acme):
    assert isinstance(engines.get("trino"), TrinoEngine)


def test_without_the_package_the_engine_does_not_exist():
    assert engines.available() == ["datafusion", "duckdb", "trino"]
    with pytest.raises(ValueError, match="unknown engine 'acme'"):
        engines.get("acme")


@pytest.mark.parametrize("name", ["../acme", "", "Acme"])
def test_names_that_are_no_engine_names_are_refused(acme, name):
    with pytest.raises(ValueError, match="unknown engine"):
        engines.get(name)


def test_the_same_name_from_two_packages_is_refused(acme, monkeypatch):
    ep = engines._plugins("acme")[0]
    monkeypatch.setattr(engines, "entry_points", lambda **kw: [ep, ep])
    with pytest.raises(ValueError, match="several packages"):
        engines.get("acme")


# ---------------------------------------------------------------- requests
def test_a_request_never_reaches_a_plugin(acme):
    with pytest.raises(TypeError):
        rq.Request(targets=["484"], engine="acme")
    for target in ("acme:1.2.3", "acme", "engine:acme"):
        assert rq.validate(rq.Request(targets=[target])).errors
    req = rq.validate(rq.Request(targets=["484"]))
    cfg = rq.to_run_config(req)
    assert "engine" not in cfg and not any("engine" in t for t in cfg["targets"])   # published run configs as before
    assert {t.engine for t in runconfig.from_dict(cfg).targets} == {"trino"}


def test_the_engines_of_requests_are_reviewed_built_ins(acme):
    assert set(rq.ENGINES) <= set(engines._ENGINES)
    for cfg in ({"targets": [{"source": "1", "engine": "acme"}]}, {"engine": "acme", "targets": [{"source": "1"}]}):
        with pytest.raises(rq.RequestError, match="not acme"):
            rq._reviewed_engines(cfg)


def test_every_request_is_checked_against_the_reviewed_engines(monkeypatch):
    req = rq.validate(rq.Request(targets=["484"]))
    monkeypatch.setattr(rq, "ENGINES", ())
    with pytest.raises(rq.RequestError, match="not trino"):
        rq.to_run_config(req)


# ---------------------------------------------------------------- SQL
def _file(bench, sub: str, qid: str, sf: str) -> Path | None:
    files = [bench.dir / sub / d / f"{qid}.sql" for d in (f"sf{sf}", "any", ".")]
    return next((f for f in files if f.exists()), None)


@pytest.mark.parametrize("name", benchmarks.available())
def test_trino_runs_the_files_byte_for_byte(name):
    bench = benchmarks.load(name)
    for sf in bench.scale_factors():
        for qid in bench.queries:
            q = bench.query(qid, sf, "trino")
            base = (bench.user_queries.get(qid) or {}).get("sql", qid)
            override = _file(bench, "overrides/trino", base, sf)
            assert q.sql == (override or _file(bench, "queries", base, sf)).read_text()
            assert (q.override is not None) == (override is not None) and q.translated is None


def test_other_dialects_get_translated_sql_and_the_canonical_text_stays(acme):
    q = benchmarks.load("tpch").query("q01", "1", "acme")
    assert q.translated["from"] == "trino" and q.translated["to"] == "duckdb"
    assert "INTERVAL '90' DAY" in q.sql and q.sql != q.canonical_sql
    assert q.canonical_sql == benchmarks.load("tpch").query("q01", "1", "trino").canonical_sql
    assert len(q.statements) == 1


@pytest.mark.parametrize("name", benchmarks.available())
def test_every_query_translates_or_says_that_it_needs_an_override(name):
    bench, refused = benchmarks.load(name), []
    for qid in bench.queries:
        try:
            assert benchmarks.translate(bench.query(qid, bench.scale_factors()[0]).canonical_sql, "duckdb", name)
        except benchmarks.TranslationError as e:
            assert "write an override" in str(e)
            refused.append(qid)
    # SHOW TABLES, SHOW COLUMNS; regexp_replace(..., '$1'); integer division (Trino has an override for these too)
    assert refused == {"logistics": ["i05", "i06"], "clickbench": ["q28"],
                       "tpcds": ["q21", "q34", "q73", "q78", "q83"]}.get(name, [])


def test_the_types_for_a_translation_come_from_the_benchmark(acme):
    assert benchmarks.load("tpch").query("q08", "1", "acme").translated   # divides sums of DECIMAL


def test_what_a_dialect_cannot_express_is_refused_and_not_dropped():
    with pytest.raises(benchmarks.TranslationError):
        benchmarks.translate("SELECT c FROM (SELECT 1) AS t (c)", "sqlite")
    with pytest.raises(benchmarks.TranslationError, match="Unknown dialect"):
        benchmarks.translate("SELECT 1", "no-such-dialect")


@pytest.mark.parametrize(("sql", "message"), [
    ("SELECT regexp_replace(a, 'x(.)', '$1') FROM t", "may refer to a group"),
    ("SELECT regexp_replace(a, 'x(.)', b) FROM t", "may refer to a group"),
    ("SELECT no_such_function(a) FROM t", "does not know the function no_such_function"),
    ("SELECT date_diff('month', a, b) FROM t", "complete units"),
    ("SELECT date_diff('day', a, b) FROM t", "complete units"),
    ("SELECT regexp_extract(a, 'x(.)', 1) FROM t", "without a match is NULL"),
    ("SELECT split_part(a, ',', 2) FROM t", "split_part"),
    ("SELECT greatest(a, b) FROM t", "greatest and least"), ("SELECT least(a, b) FROM t", "greatest and least"),
    ("SELECT substr(a, 0, 2) FROM t", "substr that may start at 0"),
    ("SELECT substr(a, b) FROM t", "substr that may start at 0"),
    ("SELECT substr(a, -2) FROM t", "substr that may start at 0"),
    ("SELECT d_date - DATE '2000-01-01' FROM date_dim", "is an interval in Trino"),
    ("SELECT CAST(CAST(s_tax_precentage AS DOUBLE) AS INTEGER) FROM store", "makes a DOUBLE an integer"),
    ("SELECT TRY_CAST(s_tax_precentage * 2e0 AS BIGINT) FROM store", "makes a DOUBLE an integer"),
    ("SELECT a / b FROM t", "may divide integers"),                # the types are not known
    ("SELECT s_store_sk / no_such_column FROM store", "may divide integers"),
    ("SELECT CAST(a AS varchar(5)) FROM t", "shortens"), ("SELECT CAST(a AS char) FROM t", "shortens"),
    ("SELECT CAST(1e0 AS varchar)", "another text"), ("SELECT CAST(a AS varchar) FROM t", "another text"),
    ("SELECT CAST(d_date + INTERVAL '1' DAY AS varchar) FROM date_dim", "text of a TIMESTAMP"),
    ("SELECT CAST(date_add('day', 1, d_date) AS varchar) FROM date_dim", "text of a TIMESTAMP"),
    ("SELECT array_position(a, 1) FROM t", "array_position"),
    ("SELECT sum(CAST(a AS real)) FROM t", "of a REAL"),
    ("SELECT corr(a, b) FROM t", "corr"), ("SELECT repeat(a, 2) FROM t", "an array in Trino"),
    ("SELECT a FROM t ORDER BY a FETCH FIRST 2 ROWS WITH TIES", "lose the ties"),
])
def test_what_would_silently_change_a_query_is_refused(sql, message):
    with pytest.raises(benchmarks.TranslationError, match=message):
        benchmarks.translate(sql, "duckdb", "tpcds")


def test_what_only_some_engines_do_is_refused_only_for_these():
    for sql in ("SELECT greatest(a, b) FROM t", "SELECT least(a, b) FROM t"):
        for dialect in ("duckdb", "postgres", "spark"):
            with pytest.raises(benchmarks.TranslationError, match="greatest and least"):
                benchmarks.translate(sql, dialect)
        assert "(a, b)" in benchmarks.translate(sql, "snowflake")
    assert "VARCHAR(5)" in benchmarks.translate("SELECT CAST(a AS varchar(5)) FROM t", "postgres")
    for dialect in ("postgres", "mysql", "redshift"):   # they have no function for day_of_week
        assert "EXTRACT(DOW FROM d)" in benchmarks.translate("SELECT EXTRACT(DOW FROM d) FROM t", dialect)


@pytest.mark.parametrize("sql", [
    "SELECT substr(s_store_name, 1, 2) FROM store", "SELECT d_date - INTERVAL '1' DAY FROM date_dim",
    "SELECT CAST(d_date AS varchar) FROM date_dim WHERE d_date < DATE '2000-01-01' + INTERVAL '1' DAY",
    "SELECT CAST(CAST(d_date + INTERVAL '1' DAY AS date) AS varchar) FROM date_dim",
    "SELECT CAST(s_store_sk AS BIGINT), CAST(s_store_id AS INTEGER) FROM store",
    "SELECT CAST(s_tax_precentage AS DOUBLE), CAST(s_tax_precentage AS INTEGER), s_store_sk - 1 FROM store"])
def test_what_means_the_same_is_translated(sql):
    assert benchmarks.translate(sql, "duckdb", "tpcds")


@pytest.mark.parametrize(("division", "refused"), [
    ("s_store_sk / 2", True),
    ("count(*) / 2", True),
    ("s_store_sk / 2 / 3.0", True),                  # the inner one
    ("s_tax_precentage / 2", False),                 # DECIMAL
    ("CAST(s_store_sk AS DOUBLE) / 2", False),
])
def test_a_division_of_integers_needs_an_override(division, refused):
    sql = f"SELECT {division} FROM store"
    assert " / " in benchmarks.translate(sql, "postgres", "tpcds")   # `/` truncates there too
    if refused:
        with pytest.raises(benchmarks.TranslationError, match=" divides integers"):
            benchmarks.translate(sql, "duckdb", "tpcds")
    else:
        assert " / 2" in benchmarks.translate(sql, "duckdb", "tpcds")


def test_overrides_come_from_the_plugin_then_the_engine_then_the_dialect(acme, monkeypatch):
    tpch = benchmarks.load("tpch")
    q = tpch.query("q15", "1", "acme")
    assert q.sql.startswith("-- reason: Acme has no views.") and q.translated is None
    assert q.override == {"engine": "acme", "file": "acme:tpch/q15.sql", "reason": "Acme has no views."}
    monkeypatch.setattr(type(acme), "sql_dialect", "trino")
    assert tpch.query("q15", "1", "acme").override["engine"] == "acme"
    monkeypatch.delattr(type(acme), "overrides_dir")
    trino = tpch.query("q15", "1", "trino")
    assert tpch.query("q15", "1", "acme").sql == trino.sql
    assert trino.override["file"] == "tpch/overrides/trino/q15.sql"
    assert tpch.query("q01", "1", "acme").sql == trino.canonical_sql.replace(trino.canonical_sql,
                                                                               tpch.query("q01", "1", "trino").sql)


# ---------------------------------------------------------------- run configs
def _cfg(**extra) -> dict:
    return {"benchmark": "tpch", "queries": "q01,q06", "warmup": 0, "repetitions": 3,
            "targets": [{"name": "base", "source": "484"}, {"name": "acme", "engine": "acme", "source": "latest"}],
            **extra}


@pytest.mark.parametrize(("extra", "message"), [
    ({"replay": {"from": "x"}}, "a replay runs only with the engine trino, not with acme"),
    ({"loaders": ["acme"]}, "datasets are written only with the engine trino, not with acme"),
    ({"access_control": "opa"}, "access control opa is supported for engines"),
    ({"targets": [{"source": "1", "engine": "nope"}]}, "unknown engine 'nope'"),
])
def test_what_another_engine_cannot_do_is_refused_before_anything_starts(acme, extra, message):
    with pytest.raises(ValueError, match=message):
        runconfig.from_dict(_cfg(**extra))
    if "targets" not in extra:   # the same with Trino alone is fine
        targets = [{"name": "acme", "source": "484"}]
        assert runconfig.from_dict(_cfg(**extra, targets=targets, **({"benchmark": "logistics", "queries": "all"}
                                        if "access_control" in extra else {})))


def test_access_control_needs_the_capability_too(acme, monkeypatch):
    access = {**runconfig.profiles.access_control("opa"), "engines": ["trino", "acme"]}
    monkeypatch.setattr(runconfig.profiles, "access_control", lambda name: access)
    with pytest.raises(ValueError, match=r"not \['acme'\]"):
        runconfig.from_dict(_cfg(access_control="opa"))


def test_the_trino_settings_of_a_benchmark_stay_with_trino():
    hierarchy = benchmarks.load("hierarchy")
    assert hierarchy.engine_overrides("trino") == hierarchy.overrides != {}
    assert hierarchy.engine_overrides("acme") == {}


def test_queries_lists_what_an_engine_runs(acme, monkeypatch):
    monkeypatch.setattr(type(acme), "sql_dialect", "postgres")   # no overrides for this dialect
    out = CliRunner().invoke(main, ["queries", "-b", "logistics", "-q", "i05,j05", "--engine", "acme"])
    assert out.exit_code == 0 and "write an override" in out.output and "j05 " in out.output


def test_an_existing_cluster_needs_an_engine_that_supports_it(acme):
    cluster = {"type": "external", "url": "http://example.com"}
    acme_only = _cfg(cluster=cluster, targets=[{"name": "a", "engine": "acme", "source": "external"}])
    with pytest.raises(ValueError, match="acme does not support an existing cluster"):
        runner.prepare(runconfig.from_dict(acme_only))
    both = _cfg(cluster=cluster, targets=[{"name": "a", "engine": "acme", "source": "external"},
                                          {"name": "b", "source": "external"}])
    with pytest.raises(ValueError, match="one version of one engine"):
        runner.prepare(runconfig.from_dict(both))


# ---------------------------------------------------------------- ldbench engines check
def _check(monkeypatch, *args):
    monkeypatch.setattr(stack, "ensure_up", lambda: None)
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 1)
    out = CliRunner().invoke(main, ["engines", "check", *args])
    return out, [ln for ln in out.output.splitlines() if ln.startswith("ERR")]


def test_the_check_passes_for_an_engine_that_keeps_its_promises(acme, monkeypatch):
    out, errors = _check(monkeypatch, "acme")
    assert out.exit_code == 0 and not errors, out.output
    assert "ok  query profile" in out.output and "ok  cancel" in out.output and "ok  stop" in out.output
    for check in ("concurrent sessions", "closing sessions", "time limit in every session",
                  "cancel one of several sessions"):
        assert f"ok  {check}" in out.output


def test_the_check_accepts_an_engine_that_restarts_to_stop_a_query(acme, monkeypatch):
    out, errors = _check(monkeypatch, "acme", "-t", "restarts-on-cancel")
    assert out.exit_code == 0 and not errors, out.output


@pytest.mark.parametrize("kind", ["timeout", None])
def test_the_check_wants_a_timeout_when_the_engine_has_a_time_limit_itself(acme, monkeypatch, kind):
    session = sys.modules["acme_engine"].Session
    real = session._execute

    def execute(self, sql, *args):
        if self.properties["limit"] == "0.2s" and "d12" in sql:
            time.sleep(0.2)
            e = RuntimeError("deadline")
            if kind:
                e.error_kind = kind
            raise e
        return real(self, sql, *args)

    monkeypatch.setattr(type(acme), "timeout_settings", lambda self, t: {"limit": t}, raising=False)
    monkeypatch.setattr(session, "_execute", execute)
    out, errors = _check(monkeypatch, "acme")
    assert len(errors) == (0 if kind else 1), out.output
    assert kind or errors[0].endswith("a query over the time limit failed without the error_kind timeout: deadline")


@pytest.mark.parametrize("named", [True, False])
def test_the_check_wants_the_engines_name_for_the_scripts(acme, monkeypatch, tmp_path, named):
    real = type(acme).start

    def start(self, target, overrides, resources, *, cluster, label, **kw):
        env = {"LDBENCH_LABEL": label, **command_cluster.sizes(cluster, resources)}
        command_cluster.start(cluster, {**env, "LDBENCH_ENGINE": self.name} if named else env, label)
        return real(self, target, overrides, resources, label=label, **kw)

    monkeypatch.setattr(type(acme), "capabilities", acme.capabilities | {"command"})
    monkeypatch.setattr(type(acme), "start", start)
    monkeypatch.setattr(command_cluster, "_deployments", [])
    (tmp_path / "c.yaml").write_text("cluster: {type: command, deploy: 'true', teardown: 'true'}\n")
    out, errors = _check(monkeypatch, "acme", "--cluster", str(tmp_path / "c.yaml"))
    assert len(errors) == (0 if named else 1), out.output
    assert named or 'Add "LDBENCH_ENGINE": self.name' in errors[0] and "engines/base.py" in errors[0]


def test_an_engine_may_start_its_servers_without_the_helper(acme, monkeypatch, tmp_path):
    monkeypatch.setattr(type(acme), "capabilities", acme.capabilities | {"command"})
    monkeypatch.setattr(command_cluster, "_deployments", [])
    (tmp_path / "c.yaml").write_text("cluster: {type: command, deploy: 'true', teardown: 'true'}\n")
    out, errors = _check(monkeypatch, "acme", "--cluster", str(tmp_path / "c.yaml"))
    assert not errors and "the scripts get" not in out.output, out.output


def test_an_engine_without_concurrent_sessions_is_not_checked_for_them(acme, monkeypatch):
    monkeypatch.setattr(type(acme), "capabilities", frozenset({"query_profile"}))
    out, errors = _check(monkeypatch, "acme", "-t", "broken-queue")
    assert out.exit_code == 0 and not errors and "sessions" not in out.output, out.output


@pytest.mark.parametrize(("spec", "failing", "message"), [
    ("no-such-version", "resolve", "no such version"),
    ("image:broken-threads", "resolve", "calls from two threads gave"),
    ("broken-types", "typed rows", "expected one row like"),
    ("broken-error", "a failed query raises", "does not exist returned"),
    ("broken-session", "a failed query raises", "not usable after a failed query"),
    ("broken-cancel", "cancel", "still runs"),
    ("broken-slow", "cancel", "returned [(0,)] before it was cancelled"),
    ("broken-stop", "stop", "still answers"),
    ("broken-secret", "effective config", "secret key"),
    ("broken-profile", "query profile", "wall_ms must be number"),
    ("broken-profile-rows", "query profile", "rows_out is 7"),
    ("broken-profile-secret", "query profile", "secret key"),
    ("broken-queue", "concurrent sessions", "a session did not answer"),
    ("broken-count", "concurrent sessions", "row_count is 0"),
    ("broken-close", "closing sessions", "not the same after its sessions were closed"),
    # an earlier check with several sessions may find these two first
    ("broken-restart", "", "failed without the error_kind engine_restarted"),
    ("broken-record", "", "effective_config['restarts'] has no entry for it"),
])
def test_the_check_finds_a_broken_promise(acme, monkeypatch, spec, failing, message):
    out, errors = _check(monkeypatch, "acme", "-t", spec)
    assert out.exit_code == 1
    assert any(e.startswith(f"ERR {failing}") and message in e for e in errors), out.output


@pytest.mark.parametrize(("capabilities", "message"), [
    ({"telepathy"}, "unknown capabilities"), ({"external"}, "no prepare_external"), ({"telemetry"}, "no sampler"),
    ({"explain"}, "no attribute 'explain'")])
def test_the_check_finds_a_capability_without_its_hook(acme, monkeypatch, capabilities, message):
    monkeypatch.delattr(sys.modules["acme_engine"].Session, "explain")
    monkeypatch.setattr(type(acme), "capabilities", frozenset(capabilities))
    out, errors = _check(monkeypatch, "acme")
    assert out.exit_code == 1 and any(message in e for e in errors), out.output


class _SubprocessStubbornEngine:
    """Test engine backed by a real subprocess that ignores cancel() and blocks subsequent statements."""

    name = "stubborn"
    sql_dialect = "duckdb"
    capabilities = frozenset({"explain", "concurrent_sessions"})

    def __init__(self, *, cancel_raises_client: bool = False, hang_explain: bool = False):
        self.cancel_raises_client = cancel_raises_client
        self.hang_explain = hang_explain
        self.procs: list[subprocess.Popen] = []

    def resolve(self, spec: str) -> ResolvedTarget:
        return ResolvedTarget(self.name, spec, None, "1.0", None)

    def start(self, target, overrides, resources, *, cluster=None, catalogs=("iceberg",), label="run",
              access_control=None):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.procs.append(proc)
        return _SubprocessStubbornRunning(proc, self.cancel_raises_client, self.hang_explain)


class _SubprocessStubbornRunning:
    def __init__(self, proc: subprocess.Popen, cancel_raises_client: bool, hang_explain: bool):
        self.proc = proc
        self.cancel_raises_client = cancel_raises_client
        self.hang_explain = hang_explain
        self.effective_config = {"client": "subprocess-test"}
        self._busy_lock = threading.Lock()
        self._stopped = threading.Event()

    def session(self, schema, properties, user=None):
        if self._stopped.is_set() or self.proc.poll() is not None:
            raise RuntimeError("engine stopped")
        return _SubprocessStubbornSession(self)

    def stop(self) -> None:
        self._stopped.set()
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


class _SubprocessStubbornSession:
    def __init__(self, running: _SubprocessStubbornRunning):
        self._running = running
        self._client_cancel = threading.Event()

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        if self._running._stopped.is_set() or self._running.proc.poll() is not None:
            raise RuntimeError("engine stopped")
        if "ldbench_no_such_table" in sql:
            raise RuntimeError("no such table")
        if "d12" in sql:
            self._client_cancel.clear()
            # Keep the engine wedged until the subprocess is killed by stop().
            self._running._busy_lock.acquire()
            try:
                if self._running.cancel_raises_client:
                    self._client_cancel.wait(30)
                    # Simulate a client error while the server keeps the lock held in the background.
                    def hold_lock() -> None:
                        self._running._stopped.wait(30)
                        self._running._busy_lock.release()

                    threading.Thread(target=hold_lock, daemon=True).start()
                    raise RuntimeError("client gave up on cancel")
                self._running._stopped.wait(30)
                return StatementResult([(0,)], ["c"], None, 1.0, {}, 1)
            finally:
                if not self._running.cancel_raises_client:
                    self._running._busy_lock.release()
        with self._running._busy_lock:
            if "an_int" in sql:
                cols = ["an_int", "a_decimal", "a_double", "a_string", "a_date", "a_bool", "a_null"]
                row = (7, Decimal("12.34"), 1.5, "x", dt.date(2020, 2, 29), True, None)
                return StatementResult([row] if fetch else None, cols, None, 1.0, {}, 1)
            rows = [(1,), (2,), (3,)]
            return StatementResult(rows if fetch else None, ["x"], None, 1.0, {}, 3)

    def explain(self, sql: str) -> str:
        if self._running.hang_explain:
            self._running._stopped.wait(30)
        with self._running._busy_lock:
            return "SCAN"

    def cancel(self) -> None:
        if self._running.cancel_raises_client:
            self._client_cancel.set()

    def close(self) -> None:
        with self._running._busy_lock:
            return


@pytest.mark.parametrize(("cancel_raises_client", "expected_msg"), [
    (False, "still runs"),
    (True, "did not finish within"),
])
def test_check_fails_and_stops_subprocess_engine_that_ignores_cancel(monkeypatch, cancel_raises_client, expected_msg):
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 0.5)
    engine = _SubprocessStubbornEngine(cancel_raises_client=cancel_raises_client)
    reports: list[tuple[str, str | None]] = []
    started = time.monotonic()
    try:
        ok = conformance.check(engine, "latest", report=lambda what, err: reports.append((what, err)),
                               statement_timeout_s=0.6)
    finally:
        for p in engine.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
    elapsed = time.monotonic() - started
    assert not ok
    assert elapsed < 5.0, f"conformance.check took {elapsed:.1f}s: {reports}"
    by_name = dict(reports)
    assert by_name["cancel"] is not None and expected_msg in by_name["cancel"], reports
    assert by_name["stop"] is None, reports
    assert "explain" not in by_name and "concurrent sessions" not in by_name
    assert len(engine.procs) == 1 and engine.procs[0].poll() is not None


def test_check_times_out_a_hanging_statement_and_stops_engine(monkeypatch):
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 0.5)
    engine = _SubprocessStubbornEngine(hang_explain=True)
    # Allow cancel() to succeed by using a minimal subclass that stops SLOW on cancel.
    orig_start = engine.start

    def start(*args, **kwargs):
        running = orig_start(*args, **kwargs)
        orig_session = running.session

        def session(*a, **kw):
            s = orig_session(*a, **kw)
            orig_exec = s.execute

            def execute(sql, fetch=True):
                if "d12" in sql:
                    s._client_cancel.clear()
                    if s._client_cancel.wait(30):
                        raise RuntimeError("cancelled")
                return orig_exec(sql, fetch=fetch)

            s.execute = execute
            s.cancel = s._client_cancel.set
            return s

        running.session = session
        return running

    engine.start = start
    reports: list[tuple[str, str | None]] = []
    started = time.monotonic()
    try:
        ok = conformance.check(engine, "latest", report=lambda what, err: reports.append((what, err)),
                               statement_timeout_s=0.5)
    finally:
        for p in engine.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
    assert not ok
    assert time.monotonic() - started < 5.0
    by_name = dict(reports)
    assert by_name["explain"] is not None and "did not finish within" in by_name["explain"], reports
    assert by_name["stop"] is None, reports
    assert len(engine.procs) == 1 and engine.procs[0].poll() is not None


@pytest.mark.parametrize("bad", ["0", "-1", "nan", "inf", "-inf"])
def test_engines_check_rejects_non_positive_timeout(acme, monkeypatch, bad):
    out, _ = _check(monkeypatch, "acme", "--timeout", bad)
    assert out.exit_code != 0 and "--timeout must be a finite positive number" in out.output
    with pytest.raises(ValueError, match="must be a finite positive number"):
        conformance.check(acme, "latest", statement_timeout_s=float(bad))


def test_check_marks_engine_stuck_when_cancel_raises_while_query_runs(monkeypatch):
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 0.5)
    engine = _SubprocessStubbornEngine()
    orig_start = engine.start

    def start(*args, **kwargs):
        running = orig_start(*args, **kwargs)
        orig_session = running.session

        def session(*a, **kw):
            s = orig_session(*a, **kw)
            calls = [0]

            def failing_cancel() -> None:
                calls[0] += 1
                if calls[0] > 1:
                    raise RuntimeError("cancel RPC failed")

            s.cancel = failing_cancel
            return s

        running.session = session
        return running

    engine.start = start
    reports: list[tuple[str, str | None]] = []
    started = time.monotonic()
    try:
        ok = conformance.check(engine, "latest", report=lambda what, err: reports.append((what, err)),
                               statement_timeout_s=0.5)
    finally:
        for p in engine.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
    assert not ok
    assert time.monotonic() - started < 5.0
    by_name = dict(reports)
    assert by_name["cancel"] is not None and "cancel() failed: cancel RPC failed" in by_name["cancel"], reports
    assert by_name["stop"] is None, reports
    assert "explain" not in by_name
    assert len(engine.procs) == 1 and engine.procs[0].poll() is not None


def test_time_limit_check_honors_statement_timeout_s(monkeypatch):
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 60)
    seen: list[float] = []
    real_together = conformance._together

    def spy_together(fn, sessions, within_s):
        seen.append(within_s)
        return real_together(fn, sessions, within_s)

    monkeypatch.setattr(conformance, "_together", spy_together)
    engine = _SubprocessStubbornEngine()
    orig_start = engine.start

    def start(*args, **kwargs):
        running = orig_start(*args, **kwargs)
        orig_session = running.session

        def session(*a, **kw):
            s = orig_session(*a, **kw)
            orig_exec = s.execute

            def execute(sql, fetch=True):
                if "d12" in sql:
                    s._client_cancel.clear()
                    if s._client_cancel.wait(30):
                        raise RuntimeError("cancelled")
                return orig_exec(sql, fetch=fetch)

            s.execute = execute
            s.cancel = s._client_cancel.set
            return s

        running.session = session
        return running

    engine.start = start
    try:
        ok = conformance.check(engine, "latest", statement_timeout_s=1.5)
    finally:
        for p in engine.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
    assert ok
    assert any(abs(w - 1.7) < 1e-6 for w in seen), seen


def test_best_effort_cancel_swallows_cancel_errors():
    class _FailingCancelSession:
        def cancel(self) -> None:
            raise RuntimeError("boom")

    bounded = conformance._BoundedSession(_FailingCancelSession(), 0.5)
    bounded._best_effort_cancel()


# ---------------------------------------------------------------- a run with two engines
class _Trino:
    """Stands in for a started Trino cluster (RunningTrino)."""

    rows = (("a", 0.125),)

    def __init__(self, target, log):
        self.target, self.log = target, log
        self.effective_config = {"config.properties": {"a": "1"}}

    def session(self, schema, session_properties, user=None):
        self.log["session"] = (schema, session_properties, user)
        return self

    def execute(self, sql, fetch=True):
        self.log.setdefault("sql", []).append(sql)
        return StatementResult(list(self.rows), ["name", "value"], "q", 2.0,
                               {"total_cpu_ms": 5.0, "physical_input_bytes": 10.0})

    def query_profile(self, sql):
        self.log.setdefault("profiled", []).append(sql)
        raise RuntimeError("s3://bucket/secret is not readable")

    def explain(self, sql):
        return "Trino version: 484\n- InnerJoin[x] distribution = REPLICATED sum_12"

    def sampler(self, interval):
        return self

    def start(self):
        self.samples = [{"ts": 1.0}]

    def info(self):
        return {"samples": 1}

    def cluster_profile(self, annotations):
        return {"version": "484"}

    def cpu_profile(self, queries, sessions, dest):
        return {"errors": [], "queries": {q.id: {"wall_ms": 1.0} for q in queries}, "files": []}

    def close(self):
        pass

    stop = close


@pytest.fixture
def two_engines(acme, monkeypatch, tmp_path):
    """run(**run config) -> (result, analysis, summary) of Trino and Acme next to each other."""
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(stack, "ensure_up", lambda: None)
    manifests = tmp_path / "home" / "state" / "datasets"
    manifests.mkdir(parents=True)
    layout = benchmarks.load("tpch").default_layout
    schema = f"tpch_sf1_{layout}".replace("-", "_")
    (manifests / f"{schema}.json").write_text(json.dumps(
        {"id": schema, "schema": schema, "layout": {"name": layout}, "tables": {}, "generator": {},
         "loader": {"version": "484"}}))
    seen: dict = {}

    def start(self, target, overrides, resources, **kw):
        seen["start"] = (overrides, resources, kw)
        return _Trino(target, seen)

    monkeypatch.setattr(TrinoEngine, "resolve", lambda self, spec: ResolvedTarget("trino", spec, "img", "484", 484))
    monkeypatch.setattr(TrinoEngine, "start", start)
    monkeypatch.setattr(validate, "validate", lambda *a: {"status": "no-reference"})

    def run(**extra):
        path = runner.run_benchmark(runconfig.from_dict(_cfg(**extra)), tmp_path / "out")
        out = report.write_report([path], path.parent / "report.html", path.parent / "summary.md")
        return json.loads(path.read_text()), out, (path.parent / "summary.md").read_text(), seen

    return run


def _refuse(part: str, real):
    """benchmarks.translate that cannot translate the query with `part`."""
    def translate(sql, dialect, benchmark):
        if part in sql:
            raise benchmarks.TranslationError("cannot translate to duckdb, write an override: x")
        return real(sql, dialect, benchmark)

    return translate


def test_a_plugin_runs_next_to_trino(two_engines):
    res, analysis, summary, seen = two_engines(telemetry=True, profile_mode=True)
    trino, acme = res["configurations"]
    assert (trino["engine"], acme["engine"], acme["image"], acme["version"]) == ("trino", "acme", None, "1.2.3")
    q = {(r["config_id"], r["query"]): r for r in res["queries"]}
    ours, theirs = q["base/default", "q06"], q["acme/default", "q06"]
    # Trino: what it got before
    assert list(seen["session"][1].items()) == [("query_max_execution_time", "10m")]
    assert seen["start"][2]["catalogs"] == ("iceberg", "jmx")
    assert "not_supported" not in trino and "translated" not in ours and set(ours["plan"]) == {"hash", "text", "joins"}
    assert ours["plan"]["joins"] == {"InnerJoin REPLICATED": 1}
    assert trino["cluster_profile"]["discovered"] == {"version": "484"} and list(res["telemetry"]) == ["base/default"]
    # the plugin: translated SQL, no Trino settings, and "not supported" instead of zeros or failures
    assert theirs["status"] == "ok" and theirs["translated"]["to"] == "duckdb" and theirs["sql"] != ours["sql"]
    assert acme["session"] == {} and theirs["plan"]["text"] == "SCAN"
    assert acme["not_supported"] == ["cluster_profile", "telemetry"]
    assert acme["cluster_profile"]["discovered"] is None
    assert res["profile"]["acme/default"]["not_supported"] == "acme has no CPU profile"
    assert "queries" in res["profile"]["base/default"]
    assert "total_cpu_ms" not in theirs["summary"]
    assert analysis["totals"]["acme/default"]["total_cpu_ms"] is None
    assert analysis["totals"]["base/default"]["total_cpu_ms"] == 10.0
    assert "the engine acme does not support cluster_profile, telemetry" in summary
    # 0.125 and 0.12500001 are the same answer, although their fingerprints (2 decimals) differ
    assert ours["result"]["fingerprint"] != theirs["result"]["fingerprint"]
    agreement = theirs["result"]["agreement"]
    assert (agreement["status"], agreement["with"]) == ("match", "base/default")
    assert not any(r["results_differ"] for r in analysis["queries"]) and "Result sets differ" not in summary


def test_check_sql_lets_trino_create_the_tables_and_the_engine_plan(two_engines, acme, monkeypatch, tmp_path):
    prepared, started = [], []
    monkeypatch.setattr(type(acme), "prepare_tables", lambda self, schemas: prepared.append(schemas),
                        raising=False)
    real = type(acme).start
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: started.append((a, real(self, *a, **kw)))
                        or started[-1][1])
    monkeypatch.setattr(benchmarks, "translate", _refuse("l_shipdate > date", benchmarks.translate))   # q03
    overrides = tmp_path / "tpch"
    overrides.mkdir()
    (overrides / "q06.sql").write_text("-- not supported: no sums\n")
    monkeypatch.setattr(type(acme), "overrides_dir", tmp_path)
    created: dict = {}
    monkeypatch.setattr(TrinoEngine, "start", lambda self, target, *a, **kw: _Trino(target, created))
    got = {r["query"]: r for r in sqlcheck.check("tpch", "latest", "acme",
                                                 queries=["q01", "q03", "q06", "q15"])}
    assert {q: r["status"] for q, r in got.items()} == {
        "q01": "ok", "q03": "error", "q06": "not supported", "q15": "ok"}
    assert "write an override" in got["q03"]["error"] and "no sums" in got["q06"]["error"]
    # Trino has all the tables before the engine looks at them, and plans nothing
    assert created["sql"][0] == "CREATE SCHEMA IF NOT EXISTS iceberg.tpch_empty"
    assert len(created["sql"]) == 9 and all(x.startswith("CREATE ") for x in created["sql"])
    [((_, settings, _), running)] = started
    assert prepared == [["tpch_empty"]] and settings == {} and running.stopped and not running.sessions
    assert sum(x.startswith("EXPLAIN ") for x in running.statements) == 2
    out = CliRunner().invoke(main, ["check-sql", "--engine", "acme", "-t", "latest"])
    assert out.exit_code == 1 and "\nok  q01" in "\n" + out.output and "\n-   q06 " in out.output, out.output
    assert "\nERR q03" in out.output


def test_check_sql_with_trino_plans_in_the_cluster_that_creates_the_tables(two_engines):
    out = CliRunner().invoke(main, ["check-sql", "-b", "hierarchy", "-t", "484"])
    *_, seen = two_engines(queries="q01")   # the log of both
    assert out.exit_code == 0, out.output
    planned = [x for x in seen["sql"] if x.startswith("EXPLAIN (TYPE VALIDATE) ")]
    assert len(planned) == len(out.output.splitlines()) == len(benchmarks.load("hierarchy").queries)


def test_check_sql_refuses_access_control_an_engine_does_not_have(two_engines, acme):
    out = CliRunner().invoke(main, ["check-sql", "--engine", "acme", "-t", "latest",
                                    "--access-control", "opa"])
    assert out.exit_code == 1 and "access control opa is supported for engines" in out.output


# every command that runs an engine or reads a result; the others know requests, images, the stack or Trino
EVERY_COMMAND = {"engines list", "engines check", "targets resolve", "queries", "check-sql", "prepare", "run",
                 "compare", "load", "gate", "report", "runs annotate", "runs export", "publish", "data build",
                 "site build"}
OF_TRINO = {"colab prepare", "dataset build", "discover", "external", "images list", "images mirror", "jmh",
            "jmh-request from-inputs", "jmh-request from-issue", "jmh-request from-json", "jmh-request run",
            "replay plan", "replay run", "request by-tag", "request from-inputs", "request from-issue",
            "request from-json", "request prepare", "request run", "request sweep", "sweep",
            "targets releases"}   # AGENTS.md says why
WITHOUT_ENGINES = {"benchmarks list", "chart", "compose", "dataset list", "gitlab-issue poll", "init-onprem", "layouts",
                   "private-cloud", "private-request", "private-site", "profiles check", "profiles list",
                   "progress comment", "progress end", "progress fetch", "progress register",
                   "publish-github", "publish-private-site", "request cleanup", "serve", "setup", "stack down", "stack export",
                   "stack import", "stack up", "tags"}


def _all_commands(group, *path) -> list[str]:
    return [name for key, c in group.commands.items() for name in (
        _all_commands(c, *path, key) if hasattr(c, "commands") else [" ".join((*path, key))])]


@pytest.mark.parametrize("with_trino", [False, True])
def test_a_plugin_goes_through_every_command_and_report(two_engines, acme, monkeypatch, tmp_path, with_trino):
    # a new command belongs in one of the three lists
    assert sorted(_all_commands(main)) == sorted([*EVERY_COMMAND, *OF_TRINO, *WITHOUT_ENGINES])

    def ldbench(*args, code=0):
        out = CliRunner().invoke(main, [str(a) for a in args])
        assert out.exit_code == code, f"{args}: {out.output} {out.exception!r}"
        commands.add(" ".join(args[:2]) if hasattr(main.commands[args[0]], "commands") else args[0])
        return out.output

    def the_run(folder):
        [path] = (tmp_path / folder).glob("*/result.json")
        return path.parent

    commands: set[str] = set()
    monkeypatch.chdir(tmp_path)
    # the target says that it is an official release; the number is only for Trino
    release = ResolvedTarget("acme", "latest", None, "1.2.3", 123, {"kind": "release"})
    monkeypatch.setattr(type(acme), "resolve", lambda self, spec: dataclasses.replace(release, spec=spec))
    assert "supports concurrent_sessions, explain, query_profile" in ldbench("engines", "list")
    monkeypatch.setattr(conformance, "CANCEL_AFTER_S", 0.2)
    ldbench("engines", "check", "acme")
    assert '"version": "1.2.3"' in ldbench("targets", "resolve", "latest", "--engine", "acme")
    ldbench("queries", "-q", "quick", "--engine", "acme")
    ldbench("check-sql", "-t", "latest", "--engine", "acme")

    # a run and its reports
    other = {"source": "484"} if with_trino else {"source": "latest", "engine": "acme"}
    config = _cfg(profile_mode=True, telemetry=True, repetitions=3, queries="q01,q06,q15", targets=[
        {"name": "base", **other}, {"name": "acme", "source": "latest", "engine": "acme"}])
    (tmp_path / "run.yaml").write_text(json.dumps(config))
    assert "acme" in ldbench("prepare", "run.yaml", "--list", "--no-tools")
    ldbench("run", "run.yaml", "-o", "run")
    run = the_run("run")
    queries = json.loads((run / "result.json").read_text())["queries"]
    assert {q["status"] for q in queries} == {"ok"}
    assert {q["plan"].get("engine") for q in queries if q["config_id"] == "acme/default"} == {"acme"}
    ldbench("compare", "latest", "1", "--engine", "acme", "-q", "q01", "-o", "compare")
    ldbench("report", run, the_run("compare"), "--html", "merged.html", "--markdown", "merged.md")
    ldbench("runs", "annotate", run, "--label", "x")

    # the gate: a plugin's result is judged, but it cannot choose what runs here
    assert "gate: pass" in ldbench("gate", run)
    slow = json.loads((run / "result.json").read_text())
    for q in slow["queries"]:
        if q["config_id"] == "acme/default":
            q["executions"] = [{**r, "wall_ms": r["wall_ms"] + 5000} for r in q["executions"]]
    del slow["run_config"]["telemetry"]   # not in a re-run
    (tmp_path / "slow.json").write_text(json.dumps(slow))
    ldbench("gate", "slow.json", code=1)
    assert "can be re-run, not 'acme'" in ldbench("gate", "slow.json", "--confirm", code=2)

    # a load test and its reports
    if not with_trino:
        ldbench("load", "latest", "--engine", "acme", "-q", "q01,q06", "--users", "1,2",
                "--duration", "300ms", "--ramp", "0s", "-o", "load")
    else:   # different engines need a run config
        (tmp_path / "load.yaml").write_text(json.dumps({
            **{k: v for k, v in config.items() if k not in ("profile_mode", "warmup", "repetitions")},
            "kind": "load", "load": {"users": "1,2", "duration": "300ms", "ramp": "0s"}}))
        ldbench("run", "load.yaml", "-o", "load")
    load_run = the_run("load")
    ldbench("report", load_run, load_run, "--html", "loads.html")
    ldbench("runs", "export", load_run, "--out", "export")
    ldbench("gate", load_run, code=2)

    for x in (run, load_run):
        ldbench("publish", x, "--results-repo", "results")
    for command in ("site", "data"):
        ldbench(command, "build", "--results", "results", "--out", command)
        assert {r["run_id"] for r in json.loads((tmp_path / command / "data" / "runs.json").read_text())} == {
            run.name, load_run.name}
        # the release history has the plugin's release, under its own name
        [series] = json.loads((tmp_path / command / "data" / "releases.json").read_text())
        [query] = json.loads((tmp_path / command / "data" / "query-history" / "tpch.json").read_text())["q01"]
        for s in (series, query):
            assert (s["engine"], [p["version"] for p in s["points"]]) == ("acme", ["1.2.3"])
        rows = json.loads((tmp_path / command / "data" / "queries.json").read_text())
        assert rows and {q["engine"] for q in rows} == {"acme"}   # for the link from Explore to the history
    assert commands == EVERY_COMMAND - ({"load"} if with_trino else set())
    if not with_trino:   # nothing says that Trino ran; it wrote the dataset
        for page in ("merged.md", run / "summary.md", run / "profile.md", load_run / "summary.md",
                     "merged.html", run / "report.html", load_run / "report.html", "loads.html"):
            text = (tmp_path / page).read_text()
            assert "acme" in text and "Trino" not in text.replace("written by Trino 484", ""), page


def test_an_engine_without_explain_has_no_plans(two_engines, acme, monkeypatch):
    monkeypatch.setattr(type(acme), "capabilities", frozenset({"query_profile"}))
    res, *_ = two_engines(targets=[{"name": "acme", "engine": "acme", "source": "latest"}])
    assert {q["plan"] for q in res["queries"]} == {None}
    assert res["configurations"][0]["not_supported"] == ["explain"]
    out = CliRunner().invoke(main, ["check-sql", "--engine", "acme", "-t", "latest"])
    assert out.exit_code == 1 and "that have the capability explain, not with latest (acme)" in out.output


def test_an_engine_can_look_at_the_tables_before_the_start_and_after_the_run(two_engines, acme, tmp_path, monkeypatch):
    seen, changed = [], None
    monkeypatch.setattr(type(acme), "prepare_tables", lambda self, schemas: seen.append(("before", schemas)),
                        raising=False)
    monkeypatch.setattr(type(acme), "tables_changed", lambda self, schemas: seen.append(("after", schemas)) or changed,
                        raising=False)
    real = type(acme).start

    def start(self, *args, **kwargs):
        running = real(self, *args, **kwargs)
        running.effective_config["notes"] = ["skips <b>nothing</b>"]
        return running

    monkeypatch.setattr(type(acme), "start", start)
    res, _, summary, _ = two_engines()
    assert [(when, len(schemas)) for when, schemas in seen] == [("before", 1), ("after", 1)] and seen[0][1] == seen[1][1]
    assert {q["status"] for q in res["queries"]} == {"ok"}
    assert "> **acme/default**: the engine skips <b>nothing</b>" in summary
    html = next((tmp_path / "out").glob("*/report.html")).read_text()
    assert "<b>acme/default</b>: the engine skips &lt;b&gt;nothing&lt;/b&gt;" in html

    changed = "t changed during the run"
    res, analysis, summary, _ = two_engines()
    assert {(q["config_id"], q["status"], q["error"]) for q in res["queries"]} == {
        ("base/default", "ok", None), ("acme/default", "error", changed)}
    assert analysis["totals"]["acme/default"]["error"] == 2 and changed in summary

    def fail(self, schemas):
        raise ConnectionError(f"no catalog, key {stack.STACK.secret_key}")

    monkeypatch.setattr(type(acme), "tables_changed", fail)
    res, *_ = two_engines()   # nobody knows: the results are kept, and do not count
    assert {q["error"] for q in res["queries"]} == {
        None, "cannot check that the tables are still the same: no catalog, key ***"}
    monkeypatch.setattr(type(acme), "prepare_tables", lambda self, schemas: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        two_engines()


def test_the_profile_pass_keeps_one_document_per_query(two_engines, acme, tmp_path, monkeypatch):
    started = []
    real = type(acme).start
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: started.append(real(self, *a, **kw)) or started[-1])
    # q01 is a view, two queries (the second one is slower) and the end of the view
    monkeypatch.setattr(benchmarks, "translate", lambda sql, *a: sql if "l_quantity < 24" in sql else
                        "CREATE VIEW v AS SELECT 1;\nSELECT 1;\nWITH slow AS (SELECT 1) SELECT 2;\nDROP VIEW v;")
    module = sys.modules["acme_engine"]
    profile = module.Session.query_profile
    monkeypatch.setattr(module.Session, "query_profile", lambda self, sql: {
        **profile(self, sql), "wall_ms": 9.0 if "slow" in sql else 1.0, "query_id": sql.split()[0]})
    res, _, summary, seen = two_engines(profile_mode=True, warmup=1)
    index = res["profile"]["acme/default"]["query_profiles"]
    assert index["format"] == queryprofile.FORMAT and set(index["queries"]) == {"q01", "q06"}
    folder = next((tmp_path / "out").glob("*/result.json")).parent / res["profile"]["acme/default"]["dir"]
    docs = {q: queryprofile.read(folder / e["file"]) for q, e in index["queries"].items()}
    assert docs["q01"]["engine"] == {"name": "acme", "version": "1.2.3"} and docs["q01"]["query_id"] == "WITH"
    assert docs["q01"]["statement"] == {"index": 3, "count": 4} and docs["q06"]["statement"] == {"index": 1, "count": 1}
    assert index["queries"]["q01"]["bytes"] == (folder / "queries" / "q01.json.gz").stat().st_size
    # after the timed runs, on a cluster of its own, with the warmups of the timed runs
    assert len(started) == 2
    assert [s.split()[0].upper() for s in started[1].statements] == ["CREATE", "SELECT", "WITH", "DROP"] * 2 + ["SELECT"] * 2
    # an engine's message can hold anything, so only its kind is published
    theirs = res["profile"]["base/default"]
    assert theirs["query_profiles"]["queries"]["q06"] == {"error": "RuntimeError"} and theirs["errors"] == []
    assert "s3://bucket" not in json.dumps(res) + summary and len(seen["profiled"]) == 2 and "queries" in theirs


@pytest.mark.parametrize(("capabilities", "text"), [
    ({"query_profile"}, "acme has no CPU profile"), (set(), "acme has no CPU profile and no query profiles")])
def test_the_profile_without_a_cpu_profile(two_engines, acme, tmp_path, monkeypatch, capabilities, text):
    monkeypatch.setattr(type(acme), "capabilities", frozenset(capabilities))
    res, *_ = two_engines(profile_mode=True, targets=[{"name": "acme", "engine": "acme", "source": "latest"}])
    assert res["profile"]["acme/default"]["not_supported"] == text
    page = next((tmp_path / "out").glob("*/profile.md")).read_text()
    assert f"| n/a | n/a | `{res['profile']['acme/default'].get('dir', '')}` | {text} |" in page
    assert not re.search("Java|JMX|JVM|Trino", page)
    assert ("in the directory `queries`" in page) == ("query_profile" in capabilities)
    two_engines(profile_mode=True)   # next to Trino, which has one
    page = max((tmp_path / "out").glob("*/profile.md"), key=lambda p: p.stat().st_mtime_ns).read_text()
    assert "## Hottest Java frames: CPU" in page and text in page


def test_the_measurements_are_written_before_anything_is_profiled(two_engines, tmp_path, monkeypatch):
    seen = []

    def run_profile_pass(*args):   # an engine can hang here for ever
        seen.append(json.loads(next((tmp_path / "out").glob("*/result.json")).read_text()))
        return {"acme/default": {"errors": [stack.STACK.secret_key]}}

    monkeypatch.setattr(profiling, "run_profile_pass", run_profile_pass)
    res, *_ = two_engines(profile_mode=True)
    assert "profile" not in seen[0] and seen[0]["profile_pending"] is True and "profile_pending" not in res
    assert res["queries"] and seen[0]["queries"] == res["queries"]
    assert res["profile"] == {"acme/default": {"errors": ["***"]}}
    seen.clear()
    res, *_ = two_engines()
    assert not seen and "profile_pending" not in res


def test_the_measurements_are_written_before_the_requests_are_counted(two_engines, tmp_path, monkeypatch):
    seen = []

    def look(result):   # an engine can hang here for ever
        newest = max((tmp_path / "out").glob("*/result.json"), key=lambda p: p.stat().st_mtime_ns)
        seen.append(json.loads(newest.read_text()))
        return result

    counted = {"configurations": {"base/default": {"error": stack.STACK.secret_key}}}
    monkeypatch.setattr(storageproxy, "run_count_pass", lambda *args: look(counted))
    monkeypatch.setattr(profiling, "run_profile_pass", lambda *args: look({}))
    res, *_ = two_engines(storage_requests=True, profile_mode=True, targets=[{"name": "base", "source": "484"}])
    before_counting, before_profiling = seen
    assert before_counting["queries"] == res["queries"] and "storage_requests" not in before_counting
    assert before_counting["profile_pending"] is before_profiling["profile_pending"] is True
    assert before_counting["storage_requests_pending"] is True and "storage_requests_pending" not in {**before_profiling, **res}
    assert "stopped before they were counted" in report.markdown(before_counting, report.analyze(before_counting))
    masked = {"configurations": {"base/default": {"error": "***"}}}
    assert before_profiling["storage_requests"] == res["storage_requests"] == masked
    assert "profile_pending" not in res and res["profile"] == {}
    seen.clear()
    res, *_ = two_engines(storage_requests=True, targets=[{"name": "base", "source": "484"}])
    assert seen[0]["storage_requests_pending"] is True and "profile_pending" not in seen[0]
    assert "storage_requests_pending" not in res


def test_a_failed_cpu_profile_does_not_cost_the_query_profiles(two_engines, monkeypatch):
    def cpu_profile(self, queries, sessions, dest):
        raise RuntimeError("no profiler here")

    monkeypatch.setattr(_Trino, "cpu_profile", cpu_profile)
    res, *_ = two_engines(profile_mode=True)
    got = res["profile"]["base/default"]
    assert got["errors"] == ["the CPU profile failed: RuntimeError"] and set(got["query_profiles"]["queries"]) == {"q01", "q06"}


def test_the_core_limits_a_profiled_query_of_an_engine_without_a_timeout_setting(two_engines, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", lambda sql, *a: "sleep" if "l_quantity < 24" in sql else sql)
    res, *_ = two_engines(timeout="200ms", profile_mode=True)
    got = res["profile"]["acme/default"]["query_profiles"]["queries"]
    assert got["q06"] == {"error": "TimeoutError"} and "file" in got["q01"]


def test_a_different_answer_of_another_engine_is_reported(two_engines, acme, monkeypatch):
    def answer(self, sql):
        return [("a", 0.4 if "l_quantity < 24" in sql else 0.125)], ["name", "value"]

    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", answer)
    _, analysis, summary, _ = two_engines()
    assert {r["query"]: r["results_differ"] for r in analysis["queries"]} == {"q01": False, "q06": True}
    assert "**Result sets differ between configurations:** q06" in summary
    assert "- q06, acme/default vs base/default: no matching row of the other engine for ['a', 0.4]" in summary


def test_reports_and_site_show_the_sql_every_engine_ran(two_engines, monkeypatch, tmp_path):
    monkeypatch.setattr(benchmarks, "translate", _refuse("l_shipdate > date", benchmarks.translate))
    res, _, summary, _ = two_engines(queries="q01,q03,q06,q15")
    assert "**acme/default** ran 2 queries translated from the trino SQL to duckdb by sqlglot" in summary
    assert ": q01, q06\n" in summary   # q03 failed, q15 has an override
    page = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>',
                                next((tmp_path / "out").glob("*/report.html")).read_text(), re.DOTALL).group(1))
    ran = {(q["query"], q["config_id"]): q["sql"] for q in res["queries"]}
    assert "integers, text" in page["engine_rules"]
    for q in page["queries"]:
        ours, theirs = q["cells"]["base/default"], q["cells"]["acme/default"]
        assert q["sql"] == ran[q["q"], "base/default"] and "sql" not in ours and "translated" not in ours
        assert theirs["sql"] == ran[q["q"], "acme/default"] != q["sql"]
        assert ("translated" in theirs) == (q["q"] in ("q01", "q06"))
    compact = {(e["query"], e["config_id"]): e for e in site._compact_result(res)["queries"]}
    assert {k: e["sql"] for k, e in compact.items()} == ran
    assert compact["q01", "acme/default"]["translated"]["to"] == "duckdb"


def test_the_site_stores_the_sql_of_one_engine_once(two_engines):
    targets = [{"name": "a", "source": "483"}, {"name": "b", "source": "484"}]
    res, _, summary, _ = two_engines(targets=targets)
    assert ["sql" in e for e in site._compact_result(res)["queries"]] == [True, True, False, False]
    assert "different engines" not in summary


def test_the_summary_shows_the_limit_note_of_a_long_row_and_counts_what_it_leaves_out(two_engines, acme, monkeypatch):
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", lambda self, sql: ([("b" * 900, 0.1)], ["n", "v"]))
    _, _, summary, _ = two_engines(queries="q03")
    assert "the query has a LIMIT" in next(ln for ln in summary.splitlines() if ln.startswith("- q03,"))
    monkeypatch.setattr(validate, "compare_results", lambda *a: {"status": "not-compared", "detail": "why"})
    res, _, summary, _ = two_engines(queries="all")
    line = next(ln for ln in summary.splitlines() if "not compared:**" in ln)
    assert line.count("(acme/default vs base/default: why)") == report.MAX_LISTED and line.endswith("; and 7 more")
    found = site._compact_result(res, report.analyze(res))["engine_results"]
    assert list(found) == ["not_compared"] and len(found["not_compared"]) == 22


def test_the_site_says_where_engines_disagree(two_engines, acme, monkeypatch):
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", lambda self, sql: ([("b", 0.125)], ["n", "v"]))
    res, analysis, *_ = two_engines(queries="q06")
    found = site._compact_result(res, analysis)["engine_results"]
    assert list(found) == ["difference"] and "no matching row" in found["difference"]["q06"][0]
    res, analysis, *_ = two_engines(targets=[{"name": "a", "source": "483"}, {"name": "b", "source": "484"}])
    assert "engine_results" not in site._compact_result(res, analysis)


def test_a_difference_in_a_query_with_a_limit_says_so(two_engines, acme, monkeypatch):
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", lambda self, sql: ([("b", 0.125)], ["n", "v"]))
    _, _, summary, _ = two_engines(queries="q03,q06")
    q03, q06 = (next(ln for ln in summary.splitlines() if ln.startswith(f"- {q},")) for q in ("q03", "q06"))
    assert "the query has a LIMIT" in q03 and "LIMIT" not in q06


def test_restarts_of_every_round_are_kept_and_shown(two_engines, acme, monkeypatch, tmp_path):
    started = []

    def start(self, target, overrides, resources, **kw):
        started.append(sys.modules["acme_engine"].Running(target, overrides))
        started[-1].effective_config["restarts"] = []
        return started[-1]

    def answer(self, sql):
        if len(started) != 2 and "l_quantity < 24" in sql:   # in rounds 1 and 3 of 3
            self.effective_config["restarts"].append(f"crash <{len(started)}>")
        return [("a", 0.125)], ["name", "value"]

    monkeypatch.setattr(type(acme), "start", start)
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", answer)
    res, _, summary, _ = two_engines(rounds=3, warmup=0, repetitions=1)
    trino, ours = res["configurations"]
    assert ours["effective_config"]["restarts"] == ["crash <1>", "crash <3>"]
    assert "restarts" not in trino["effective_config"]
    note = "the engine ended 2 times during the run and started again with cold caches: "
    assert f"> **acme/default**: {note}crash <1>; crash <3>" in summary and summary.count("the engine ended") == 1
    page = next((tmp_path / "out").glob("*/report.html")).read_text()
    assert f'<div class="banner"><b>acme/default</b>: {note}crash &lt;1&gt;; crash &lt;3&gt;</div>' in page


def test_an_override_can_say_that_the_engine_cannot_answer_the_query(two_engines, acme, monkeypatch, tmp_path):
    monkeypatch.setattr(type(acme), "overrides_dir", tmp_path)
    (tmp_path / "tpch").mkdir()
    file = tmp_path / "tpch" / "q06.sql"
    file.write_text("-- Acme and q06\n-- not supported: Acme rounds money\n")
    res, *_ = two_engines(profile_mode=True, rounds=2)
    q = {(r["config_id"], r["query"]): r for r in res["queries"]}
    assert q["acme/default", "q06"]["error"] == "not supported by acme: Acme rounds money"
    assert q["acme/default", "q06"]["executions"] == [] and q["acme/default", "q01"]["status"] == "ok"
    file.write_text("-- not supported: Acme rounds money\nSELECT 1\n")
    with pytest.raises(ValueError, match="must not have SQL"):
        benchmarks.load("tpch").query("q06", "1", "acme")


def test_a_query_that_cannot_be_translated_fails_alone(two_engines, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", _refuse("l_quantity < 24", benchmarks.translate))
    res, *_ = two_engines(profile_mode=True, rounds=2)
    status = {(r["config_id"], r["query"]): (r["status"], r["error"]) for r in res["queries"]}
    assert status["acme/default", "q06"][0] == "error" and "write an override" in status["acme/default", "q06"][1]
    assert [s for s, _ in status.values()].count("ok") == 3


def test_a_setting_the_engine_does_not_have_is_a_start_error(two_engines):
    res, *_ = two_engines(cluster={"type": "docker", "workers": 2})
    assert "single node" in res["configurations"][1]["start_error"]


def test_the_core_cancels_a_query_of_an_engine_without_a_timeout_setting(two_engines, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", lambda sql, *_: "sleep" if "l_quantity < 24" in sql else sql)
    res, *_ = two_engines(timeout="200ms")
    q = {(r["config_id"], r["query"]): r for r in res["queries"]}
    assert q["acme/default", "q06"]["error"] == "cancelled: the query ran longer than 0.2 s"
    assert q["acme/default", "q01"]["status"] == "ok"


def test_a_bad_timeout_starts_nothing(two_engines, acme, monkeypatch):
    started = []
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: started.append(1))
    res, *_ = two_engines(timeout="soon")
    assert "soon" in res["configurations"][1]["start_error"] and not started


def test_days_are_a_timeout_too(two_engines):   # Trino's durations have them
    res, *_ = two_engines(timeout="1d")
    assert [c.get("start_error") for c in res["configurations"]] == [None, None]


def test_an_engine_whose_settings_cannot_be_read_is_stopped(two_engines, acme, monkeypatch):
    module, stopped = sys.modules["acme_engine"], []

    class Unreadable(module.Running):
        effective_config = property(lambda self: 1 / 0, lambda self, value: None)

        def stop(self):
            stopped.append(1)

    monkeypatch.setattr(module, "Running", Unreadable)
    res, *_ = two_engines()
    assert "division by zero" in res["configurations"][1]["start_error"] and stopped == [1]


def test_only_trino_gets_a_version_number_from_the_version(two_engines, acme, monkeypatch):
    monkeypatch.setattr(type(acme), "resolve", lambda self, spec: ResolvedTarget("acme", spec, None, "2026.1", None))
    monkeypatch.setattr(TrinoEngine, "resolve", lambda self, spec: ResolvedTarget("trino", spec, "img", "484-x", None))
    res, *_ = two_engines()
    assert [(c["version"], c["version_number"]) for c in res["configurations"]] == [("484-x", 484), ("2026.1", None)]


def test_benchmark_settings_another_engine_does_not_get_are_recorded(two_engines, monkeypatch):
    overrides = {"session": {"task_concurrency": "4"}}
    real = benchmarks.load
    monkeypatch.setattr(benchmarks, "load", lambda name: dataclasses.replace(real(name), overrides=overrides))
    res, _, summary, _ = two_engines()
    trino, acme = res["configurations"]
    assert trino["session"]["task_concurrency"] == "4" and "benchmark_settings_not_applied" not in trino
    assert acme["session"] == {} and acme["benchmark_settings_not_applied"] == overrides
    assert "**acme/default** runs without the benchmark's Trino settings: `{\"session\"" in summary


def test_the_storage_key_is_masked_wherever_an_engine_repeats_it(two_engines, acme, monkeypatch, tmp_path, caplog):
    key, module = stack.STACK.secret_key, sys.modules["acme_engine"]

    def answer(self, sql):
        self.effective_config["settings"]["s3.key"] = key
        if "l_quantity < 24" in sql:   # the key crosses the length an error is cut to
            raise RuntimeError("x" * (2000 - 5) + key)
        return [("a", 0.125)], ["name", "value"]

    monkeypatch.setattr(module.Running, "answer", answer)
    monkeypatch.setattr(_Trino, "explain", lambda self, sql: f"Trino version: 484\nkey {key}")
    monkeypatch.setattr(_Trino, "cpu_profile", lambda self, *a: _raise(key))
    profile = module.Session.query_profile
    monkeypatch.setattr(module.Session, "query_profile", lambda self, sql: {**profile(self, sql), "query_id": key})
    res, *_ = two_engines(profile_mode=True)
    assert res["configurations"][1]["effective_config"]["settings"]["s3.key"] == "***"
    q06 = next(q for q in res["queries"] if (q["config_id"], q["query"]) == ("acme/default", "q06"))
    assert q06["error"].endswith("x***")
    file = next((tmp_path / "out").rglob("q01.json.gz"))
    assert queryprofile.read(file)["query_id"] == "***"
    for f in (tmp_path / "out").rglob("*.*"):
        assert key not in (gzip.decompress(f.read_bytes()).decode() if f.suffix == ".gz" else f.read_text()), f
    assert key not in caplog.text


@pytest.mark.parametrize(("key", "text", "masked"), [
    ("ab/cd+ef gh", "k=ab/cd+ef gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab%2Fcd%2Bef%20gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab%2fcd%2bef%20gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab/cd%2Bef%20gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab%2Fcd%2Bef+gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab%252Fcd%252Bef%2520gh&", "k=***&"),
    ("ab/cd+ef gh", r"k=ab\/cd\u002Bef gh&", "k=***&"),
    ("ab/cd+ef gh", "k=ab/cd-ef gh&", "k=ab/cd-ef gh&"),
    ("ab/cd+ef gh", "k=AB/CD+EF GH&", "k=AB/CD+EF GH&"),
    ("short", "a short text", "a short text"),
    ("", "a text", "a text"),
])
def test_which_forms_of_the_storage_key_are_masked(monkeypatch, key, text, masked):
    monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, secret_key=key))
    assert stack.mask_secrets({"a": [text]}) == {"a": [masked]}


@pytest.mark.parametrize("key", ['ab"cd\\ef/gh+1234', '"\\\\"/x1234=', "sch\u00fcssel=/12", "/+=-_.~$&!"])
def test_the_storage_key_is_masked_inside_json(monkeypatch, key):
    """An engine's error or plan can be JSON, also with JSON in it."""
    monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, secret_key=key))
    text, masked = json.dumps({"k": key, "n": 1}), json.dumps({"k": "***", "n": 1})
    assert stack.mask_secrets(text.replace("/", "\\/")) == masked
    for _ in range(3):
        assert stack.mask_secrets(text) == masked
        text, masked = json.dumps(text), json.dumps(masked)


def test_a_repeated_statement_does_not_log_the_storage_key(monkeypatch, caplog):
    key = "ab/cd+ef-1234"
    monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, secret_key=key))
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    errors = [RuntimeError(f"NO_NODES_AVAILABLE {'x' * 95}{key}")]

    class Session:
        def execute(self, sql):
            if errors:
                raise errors.pop()
            return StatementResult([(1,)], ["x"], None, 1.0, {})
    clock = timeuse.Clock()
    with caplog.at_level("INFO"):
        assert runner._execute_statement(Session(), "SELECT 1", clock, "measured").rows == [(1,)]
    assert "transient error (NO_NODES" in caplog.text and "ab/" not in caplog.text


def test_a_start_error_does_not_show_the_storage_key(two_engines, acme, monkeypatch, caplog):
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: _raise(stack.STACK.secret_key))
    res, *_ = two_engines()
    assert res["configurations"][1]["start_error"] == "login with *** failed"
    assert stack.STACK.secret_key not in caplog.text


def _raise(key: str):
    raise RuntimeError(f"login with {key} failed")


def test_a_profile_shows_a_missing_number_as_missing(tmp_path):
    queries = {"q01": {"wall_ms": 1.0}, "q02": {"wall_ms": 1.0, "total_cpu_ms": 0.0}}
    text = profiling.write_markdown({"profile": {"acme/default": {"errors": [], "queries": queries}}}, tmp_path).read_text()
    rows = [ln for ln in text.splitlines() if ln.startswith("| acme/default | 1 ms")]
    assert [r.split(" | ")[2] for r in rows] == ["n/a", "0 ms"]


def _history(tmp_path, *runs):
    """[(engine, [(version, time)])]: the release history of runs with one configuration and one query each, given as
    (configuration, time) or (configuration, time, what differs in the run). The history of the benchmark and that of the
    query must agree."""
    def run(i, conf, wall, *, fingerprint="f", scale_factor="1", **more):
        return Path("x"), {
            "run_id": f"r{i}", "started_at": f"2026-01-{i + 1:02}", "machine": {"display": "m", "fingerprint": fingerprint},
            "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": scale_factor, "layout": "none"},
            "configurations": [{"id": "c", "target": "t", "variant": "default", "source": {"kind": "pypi"}, **conf}],
            "queries": [{"config_id": "c", "query": "q01", "status": "ok", "summary": {"wall_ms": {"median": wall}}}],
            **more}

    runs = [run(i, conf, wall, **(more[0] if more else {})) for i, (conf, wall, *more) in enumerate(runs)]
    series = [(s["engine"], [(p["version"], p["total_ms"]) for p in s["points"]]) for s in site._series(runs)]
    site._write_query_histories(runs, tmp_path)
    file = tmp_path / "data" / "query-history" / "tpch.json"
    queries = json.loads(file.read_text())["q01"] if file.exists() else []
    assert series == [(s["engine"], [(p["version"], p["wall_ms"]) for p in s["points"]]) for s in queries]
    return series


TRINO_484 = {"version": "484", "version_number": 484, "source": {"kind": "release"}}
DUCKDB = {"engine": "duckdb", "version": "2.0.1"}


def test_the_release_history_has_a_series_per_engine(tmp_path):
    assert _history(
        tmp_path,
        ({**TRINO_484, "engine": "trino"}, 10.0),
        (TRINO_484, 11.0),   # results from before other engines existed have no engine; the newest result counts
        ({**TRINO_484, "version": "99", "version_number": 99}, 12.0),
        ({**DUCKDB, "version": "1.10.0"}, 1.0),
        ({**DUCKDB, "version": "1.9.2"}, 2.0),
        ({"engine": "acme", "version": "484", "version_number": 483, "source": {"kind": "release"}}, 4.0),
    ) == [("acme", [("484", 4.0)]), ("duckdb", [("1.9.2", 2.0), ("1.10.0", 1.0)]), ("trino", [(99, 12.0), (484, 11.0)])]


@pytest.mark.parametrize("conf, run", [
    ({}, {"fingerprint": "other machine"}), ({}, {"scale_factor": "10"}), ({"layout": "z-other"}, {})])
def test_the_release_history_never_joins_what_is_not_comparable(tmp_path, conf, run):
    assert _history(tmp_path, (DUCKDB, 1.0), ({**DUCKDB, "version": "1.5.4", **conf}, 2.0, run)) == [
        ("duckdb", [("2.0.1", 1.0)]), ("duckdb", [("1.5.4", 2.0)])]


@pytest.mark.parametrize("conf", [
    {"engine": "acme", "version": "1.2.3", "source": {"kind": "package"}},
    {"engine": "acme", "version": "1.2.3", "source": None},
    {"engine": "acme", "version": "1.2.3-dirty"},   # no order
    {"engine": "acme", "version": None, "version_number": 1},
    {**DUCKDB, "variant": "one-thread"},
    {**DUCKDB, "start_error": "no memory"},
    {**TRINO_484, "source": {"kind": "git"}},
    {**TRINO_484, "source": {"kind": "image"}},
    {**TRINO_484, "source": {"kind": "external"}},
    {**TRINO_484, "access_control": "opa"},
])
def test_only_official_releases_are_in_the_release_history(tmp_path, conf):
    assert _history(tmp_path, (conf, 1.0)) == []


@pytest.mark.parametrize("settings", [
    {"config": {"threads": 1}}, {"session": {"x": "1"}}, {"catalog": {"iceberg": {"x": None}}}, {"jvm": ["-Xmx1g"]},
    {"resource_groups": {"rootGroups": []}}, {"cluster": {"type": "docker", "workers": 2}}])
@pytest.mark.parametrize("config", [
    lambda s: {"targets": ["484", {"name": "t", "source": "2.0.1", **s}]},
    lambda s: {"targets": [{"source": "t", **s}]},   # the source is the name of a target without one
    lambda s: {"targets": ["t"], "variants": [{"name": "default", **s}]},
])
def test_a_release_with_other_settings_does_not_replace_the_release(tmp_path, settings, config):
    assert _history(tmp_path, (DUCKDB, 1.0), (DUCKDB, 2.0, {"run_config": config(settings)})) == [
        ("duckdb", [("2.0.1", 1.0)])]


@pytest.mark.parametrize("run_config", [
    None, {}, {"targets": ["t"]}, {"targets": [{"name": "t", "source": "2.0.1", "label": "x", "config": {}}]},
    {"targets": [{"name": "other", "source": "2.0.1", "config": {"threads": 1}}]},
    {"targets": [{"name": "t", "source": "2.0.1"}], "cluster": {"type": "docker"},
     "variants": [{"name": "default"}, {"name": "one-thread", "config": {"threads": 1}}]},
])
def test_a_release_without_settings_of_its_own_counts(tmp_path, run_config):
    # what the benchmark itself needs is no setting of the target
    conf = {**DUCKDB, "overrides": {"session": {"max_recursion_depth": 29}}}
    assert _history(tmp_path, (conf, 1.0, {"run_config": run_config})) == [("duckdb", [("2.0.1", 1.0)])]


def test_the_site_counts_the_releases_of_every_engine(tmp_path, monkeypatch):
    points = [{"version": "1.0.0"}, {"version": "2.0.0"}]
    monkeypatch.setattr(site, "_series", lambda runs: [
        {"engine": e, "points": points} for e in ("duckdb", "duckdb", "acme")])
    site.build_data(tmp_path, tmp_path / "out")
    assert json.loads((tmp_path / "out" / "data" / "index.json").read_text())["stats"]["releases"] == 4


class _Slow:
    """A session whose statement ends when cancel() worked, or by itself after `seconds`."""

    def __init__(self, cancel=lambda n: True, seconds=5.0):
        self.works, self.seconds, self.calls, self.event = cancel, seconds, 0, threading.Event()

    def execute(self, sql, fetch=True):
        if self.event.wait(self.seconds):
            raise RuntimeError("interrupted")
        return "rows"

    def cancel(self):
        self.calls += 1
        if self.works(self.calls):
            self.event.set()


def _refuse_twice(n: int) -> bool:
    if n < 3:
        raise ConnectionError("cancel request failed")
    return True


@pytest.mark.parametrize("cancel", [_refuse_twice, lambda n: n == 3])   # it fails; it comes too early
def test_cancel_is_repeated_until_the_query_is_back(monkeypatch, cancel):
    monkeypatch.setattr(runner, "CANCEL_AGAIN_S", 0.01)
    session = _Slow(cancel)
    with pytest.raises(TimeoutError, match="longer than 0.05 s"):
        runner._TimeLimit(session, 0.05).execute("x")
    assert session.calls == 3


def test_a_query_over_the_limit_is_a_timeout_even_with_rows(monkeypatch):
    monkeypatch.setattr(runner, "CANCEL_AGAIN_S", 0.01)
    with pytest.raises(TimeoutError):
        runner._TimeLimit(_Slow(lambda n: False, seconds=0.2), 0.05).execute("x")
    assert runner._TimeLimit(_Slow(seconds=0.01), 5).execute("x") == "rows"


def test_an_error_before_the_limit_stays_what_it_is():
    session = _Slow()
    session.event.set()
    with pytest.raises(RuntimeError, match="interrupted"):
        runner._TimeLimit(session, 5).execute("x")


def test_a_late_watcher_does_not_cancel_the_next_statement(monkeypatch):
    class Late(threading.Event):
        def wait(self, timeout=None):   # the limit passes at the moment the statement ends
            super().wait(5)
            return False

    session, threads = _Slow(seconds=0.01), []
    real = threading.Thread
    monkeypatch.setattr(runner.threading, "Event", Late)
    monkeypatch.setattr(runner.threading, "Thread", lambda **kw: threads.append(real(**kw)) or threads[-1])
    assert runner._TimeLimit(session, 5).execute("x") == "rows"
    threads[0].join(2)
    assert session.calls == 0 and not threads[0].is_alive()


# ---------------------------------------------------------------- comparing results
def _result(rows, keep=True, exact=False) -> dict:
    return {"rows": len(rows), "fingerprint": validate.fingerprint(rows),
            **({"exact": validate.exact_hash(rows)} if exact else {}),
            **({"data": json.loads(json.dumps([[validate.exact_cell(c) for c in r] for r in rows]))} if keep else {})}


INF, NAN, UTC = float("inf"), float("nan"), dt.UTC


@pytest.mark.parametrize(("ours", "theirs", "status"), [
    ([("a", 0.125)], [("a", 0.12500001)], "match"),                              # another rounding, another hash
    ([("a", 1e12)], [("a", 1e12 + 1e5)], "match"),                               # relative tolerance
    ([("a", 100.0)], [("a", 100.02)], "mismatch"),
    ([("a", 100.0)], [("a", 1000100.0)], "mismatch"),
    ([("a", 1.0)], [("b", 1.0)], "mismatch"),
    ([("a", 1.0)], [("a", 1.0), ("a", 1.0)], "mismatch"),
    ([("a",)], [("a", 1.0)], "mismatch"),
    # integers are exact, also those that a float cannot hold and the fingerprint rounds
    ([(1500001,)], [(1500000,)], "mismatch"),
    ([(5000001, 10.0)], [(5000004, 10.0)], "mismatch"),
    ([(435090932899640449, 5)], [(435090932899640000, 5)], "mismatch"),
    ([(9007199254740993,)], [(9007199254740992,)], "mismatch"),
    ([(9007199254740993,)], [(9007199254740993,)], "match"),
    ([(5,)], [(Decimal(5),)], "match"),
    ([(1500001,)], [(1500000.0,)], "mismatch"),
    ([(3,)], [(3.5,)], "mismatch"),                                              # integer division
    ([(9007199254740993,)], [(9007199254740992.0,)], "not-compared"),
    ([(True,)], [(1,)], "mismatch"),
    # NULL, NaN and infinities are only equal to themselves
    ([("a", None)], [("a", 0)], "mismatch"),
    ([("a", None)], [("a", "-")], "mismatch"),
    ([("a", None)], [("a", "NULL")], "mismatch"),
    ([("a", NAN)], [("a", NAN)], "match"),
    ([("a", NAN)], [("a", 1.0)], "mismatch"),
    ([("a", NAN)], [("a", None)], "mismatch"),
    ([(INF,)], [(INF,)], "match"),
    ([(INF,)], [(1.0,)], "mismatch"),
    ([(INF,)], [(-INF,)], "mismatch"),
    # text is compared as it is, except for CHAR padding
    ([("New York",)], [("NewYork",)], "mismatch"),
    ([("a  b",)], [("a b",)], "mismatch"),
    ([("ab  ",)], [("ab",)], "match"),
    ([("1",)], [(1,)], "mismatch"),
    # the other types of base.StatementResult
    ([(dt.date(1995, 1, 1), 0.125)], [(dt.datetime(1995, 1, 1), 0.12500001)], "match"),
    ([(dt.datetime(2020, 1, 1, 10, tzinfo=UTC),)],
     [(dt.datetime(2020, 1, 1, 12, tzinfo=dt.timezone(dt.timedelta(hours=2))),)], "match"),
    ([(dt.datetime(2020, 1, 1, 10, tzinfo=UTC),)], [(dt.datetime(2020, 1, 1, 10),)], "mismatch"),
    ([(dt.time(10, 0),)], [(dt.time(10, 0, 1),)], "mismatch"),
    ([(dt.timedelta(days=1),)], [(dt.timedelta(hours=24),)], "match"),
    ([(dt.timedelta(days=1),)], [(dt.timedelta(hours=23),)], "mismatch"),
    ([(b"\x01",)], [(bytearray(b"\x01"),)], "match"),
    ([([Decimal("1.5"), None],)], [([1.5000001, None],)], "match"),
    ([([1, 2],)], [([2, 1],)], "mismatch"),
    ([((1, "a"),)], [([1, "a"],)], "match"),                                     # a row
    ([({"a": 1, "b": 2.5},)], [({"b": 2.5000001, "a": 1},)], "match"),
    ([({"a": 1},)], [({"a": 2},)], "mismatch"),
    # another order, with numbers on both sides of a rounding boundary
    ([("a", 0.0499999), ("a", 0.05000001), ("b", 3.0)], [("b", 3.0), ("a", 0.0500001), ("a", 0.04999)], "match"),
    ([(0.05, 1.0), (0.0499999, 9.0)], [(0.0499999, 1.0), (0.05, 9.0)], "match"),
    ([(0.05, 1.0), (0.0499999, 9.0)], [(0.0499999, 1.0), (0.05, 8.0)], "mismatch"),
    ([("a", 1.0), ("a", 1.0)], [("a", 1.0), ("a", 5.0)], "mismatch"),
    ([("a", 1.0), ("a", 1.0)], [("a", 1.0), ("b", 1.0)], "mismatch"),
    # each row has a counterpart, but the first pairs taken leave two rows over
    ([(1.0, 5.0), (1.001, 5.015)], [(1.0, 5.008), (1.0005, 4.995)], "not-compared"),
])
def test_results_of_two_engines_are_compared_cell_by_cell(ours, theirs, status):
    assert validate.compare_results(_result(ours), _result(theirs))["status"] == status
    assert validate.compare_results(_result(theirs), _result(ours))["status"] == status


def test_the_tolerance_is_the_same_in_both_directions():
    small, large = 1e9, 1e9 * (1 + 1.0000005e-6)   # within 1e-6 of the larger one only
    assert abs(large - small) > validate.REL_TOL * small
    assert validate.compare_results(_result([(small,)]), _result([(large,)]))["status"] == "match"
    assert validate.compare_results(_result([(large,)]), _result([(small,)]))["status"] == "match"


def test_another_order_and_a_limit_are_mentioned():
    ours, theirs, other = _result([(1, "a"), (2, "b")]), _result([(2, "b"), (1, "a")]), _result([(1, "a"), (3, "c")])
    assert validate.compare_results(ours, ours) == {"status": "match"}
    assert "another order, which is not checked" in validate.compare_results(ours, theirs)["detail"]
    limited, plain = "SELECT * FROM t ORDER BY x\nLIMIT 2", "SELECT * FROM t -- limit 2"
    assert "has a LIMIT" in validate.compare_results(ours, other, limited)["detail"]
    assert "has a LIMIT" not in validate.compare_results(ours, other, plain)["detail"]


def test_pairing_similar_rows_gives_up_instead_of_taking_minutes(monkeypatch):
    rows = [(1.0, float(i)) for i in range(300)]
    ours, theirs = _result(rows), _result([(1.0 + 1e-3 * (i % 7), y) for i, (_, y) in enumerate(rows)])
    assert validate.compare_results(ours, theirs)["status"] == "match"
    theirs["data"].reverse()
    assert validate.compare_results(ours, theirs)["status"] == "match"
    monkeypatch.setattr(validate, "MAX_ROW_COMPARISONS", 1000)
    verdict = validate.compare_results(ours, theirs)
    assert verdict["status"] == "not-compared" and "too many rows" in verdict["detail"]


def test_results_of_older_versions_are_not_called_different_for_what_they_did_not_keep():
    new = _result([(" leading", True, 1)], exact=True)
    old = {**_result([]), "rows": 1, "data": [[validate.norm_cell(c) for c in (" leading", True, 1)]]}
    verdict = validate.compare_results(new, old)
    assert verdict["status"] == "not-compared" and "older ldbench versions" in verdict["detail"]
    assert validate.compare_results(new, {**old, "data": [["leading", "true", 2.0]]})["status"] == "mismatch"
    assert validate.compare_results(new, _result([("leading", True, 1)], exact=True))["status"] == "mismatch"


@pytest.mark.parametrize(("ours", "theirs", "status"), [
    ([(Decimal(8),)], [(8.0,)], "match"),
    ([(Decimal(8),)], [(8.0000001,)], "not-compared"),
    ([(8.0000001,)], [(8,)], "not-compared"),
    ([(8,)], [(8.5,)], "mismatch"),
    ([(8,)], [(INF,)], "mismatch"),
    ([(1500000,), (1500001,)], [(1500001.0,), (1500000.0,)], "match"),   # each has its exact partner
    ([(8, "a"), (9, "b")], [(8.0000001, "a"), (9.0, "c")], "mismatch"),   # the undecided row does not hide it
])
def test_an_integer_against_a_rounded_number(ours, theirs, status):
    assert validate.compare_results(_result(ours), _result(theirs))["status"] == status


@pytest.mark.parametrize(("cell", "other"), [
    ([1, 2], None), (b"\x01", None),
    (dt.datetime(2020, 1, 1, 22, tzinfo=dt.timezone(dt.timedelta(hours=2))), dt.datetime(2020, 1, 1, 21, tzinfo=UTC)),
    (Decimal(8), 9), ("2020-99-99T00:00:00+00:00", "x")])
def test_what_older_results_did_not_keep_is_not_compared(cell, other):
    old = {**_result([]), "rows": 1, "data": [[validate.norm_cell(cell), 1.0]]}
    same = validate.compare_results(_result([(cell, 1)], exact=True), old)["status"]
    assert same == ("match" if isinstance(cell, (Decimal, str)) else "not-compared")
    assert validate.compare_results(_result([(cell, 2)], exact=True), old)["status"] == "mismatch"
    if other is not None:
        assert validate.compare_results(_result([(other, 1)], exact=True), old)["status"] == "mismatch"


def test_large_results_that_were_not_kept_are_not_called_equal():
    big, rounded = [(9007199254740993,)], [(9007199254740992,)]
    assert validate.fingerprint(big) == validate.fingerprint(rounded)   # published fingerprints stay as they are
    assert validate.compare_results(_result(big, False), _result(big))["status"] == "not-compared"
    assert validate.compare_results(_result(big, False, True), _result(rounded, False, True))["status"] == "not-compared"
    assert validate.compare_results(_result(big, False, True), _result(big, False, True))["status"] == "match"


@pytest.mark.parametrize(("last", "status"), [(1499, "match"), (1500, "mismatch")])
def test_a_run_compares_more_rows_than_the_result_file_keeps(two_engines, acme, monkeypatch, last, status):
    rows = [(i, 0.125) for i in range(1500)]
    monkeypatch.setattr(_Trino, "rows", rows)
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer",
                        lambda self, sql: ([*((i, 0.12500001) for i in range(1499)), (last, 0.125)], ["n", "v"]))
    res, _, summary, _ = two_engines()
    results = {r["config_id"]: r["result"] for r in res["queries"] if r["query"] == "q06"}
    assert len(rows) > runner.RESULT_ROWS_KEPT and "data" not in results["base/default"]
    assert results["acme/default"]["agreement"]["status"] == status
    assert "other numbers may differ by 0.01 or by 1e-06 of their value" in summary


def _record(run_id: str, engine: str, value: float, keep=True) -> dict:
    return {"name": run_id, "run_id": run_id, "machine": {"fingerprint": "m", "display": "m"}, "manifest": None,
            "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": "1", "layout": "l"},
            "settings": {"repetitions": 1, "warmup": 0, "rounds": 1},
            "configurations": [{"id": "t/default", "target": "t", "variant": "default", "engine": engine,
                                "target_spec": "x"}],
            "queries": [{"config_id": "t/default", "query": "q01", "status": "ok", "summary": {}, "executions": [],
                         "plan": {"text": engine, "hash": engine, **({} if engine == "trino" else {"engine": engine})},
                         "result": _result([("a", value)], keep)}]}


@pytest.mark.parametrize(("other", "value", "keep", "differ", "unknown"), [
    ("acme", 0.12500001, True, False, False), ("acme", 0.3, True, True, False),
    ("acme", 0.12500001, False, False, True), ("trino", 0.12500001, True, True, False)])
def test_results_of_separate_runs_are_compared_from_the_kept_rows(tmp_path, other, value, keep, differ, unknown):
    paths = []
    for i, rec in enumerate((_record("r0", "trino", 0.125), _record("r1", other, value, keep))):
        paths.append(tmp_path / f"{i}.json")
        paths[-1].write_text(json.dumps(rec))
    analysis = report.write_report(paths, out_md=tmp_path / "s.md")
    row = analysis["queries"][0]
    assert (row["results_differ"], "not_compared" in row) == (differ, unknown)
    assert ("not compared:** q01" in (tmp_path / "s.md").read_text()) == unknown
    assert not row["cells"]["r1:t/default"]["plan_changed"]   # plans of two engines are not one changed plan


def _planned(hashes: dict[str, list[str | None]], failed: str = "", **run_config) -> dict:
    """A result with the plan hashes of every configuration, one per query."""
    ok = {"status": "ok", "summary": {"wall_ms": {"median": 100}, "physical_input_bytes": {"median": 100}},
          "executions": [{"ok": True, "wall_ms": 100, "warmup": False}], "validation": {"status": "ok"}}
    failure = {"status": "failed", "executions": [], "summary": {}}
    queries = [{**(failure if cid == failed else ok), "config_id": cid, "query": f"q0{i}",
                "plan": {"text": h, "hash": h} if h else None}
               for cid, hs in hashes.items() for i, h in enumerate(hs)]
    configs = [{"id": cid, "target": cid, "variant": "default", "target_spec": "x"} for cid in hashes]
    return {**_record("r", "trino", 1), "started_at": "2026-12-01T00:00:00Z", "run_config": run_config,
            "queries": queries, "configurations": configs}


@pytest.mark.parametrize(("hashes", "failed", "per_query", "count"), [
    ({"a": ["1", "2"], "b": ["1", "3"]}, "", [False, True], 1),
    ({"a": ["1", None], "b": ["2", "3"]}, "", [True, None], 1),        # an old result: some plans are missing
    ({"a": [None, None], "b": [None, None]}, "", [None, None], None),
    ({"a": ["1", "2"], "b": [None, None]}, "", [None, None], None),
    ({"a": ["1", "2"], "b": [None, None]}, "b", [None, None], 0)])     # b did not run: nothing to compare
def test_plan_changes_are_unknown_without_plans(hashes, failed, per_query, count):
    r = _planned(hashes, failed)
    a = report.analyze(r)
    assert [row["cells"]["b"].get("plan_changed") for row in a["queries"]] == per_query
    assert a["totals"]["b"]["plan_changes"] == count
    summary = site._summary(r, a)
    assert summary["plan_changes"] == count
    if not failed:
        assert [row["plan_changed"] for row in site._query_rows(r, a)] == per_query


def test_the_summary_says_that_plans_were_left_out():
    without, old = (_planned({"a": [None], "b": [None]}, **c) for c in ({"capture_plans": False}, {}))
    line = "Query plans were not captured in this run"
    for r, said in ((without, 1), (old, 0)):
        r["queries"][1]["summary"] = {"physical_input_bytes": {"median": 300}}
        text = report.markdown(r, report.analyze(r))
        assert text.count(line) == said and "| not captured |" in text
    planned = _planned({"a": ["1"], "b": ["2"]})
    planned["queries"][1]["summary"] = {"physical_input_bytes": {"median": 300}}
    text = report.markdown(planned, report.analyze(planned))
    assert "| yes |" in text and "captured" not in text
    some = _planned({"a": ["1", None], "b": ["1", "2"]})   # reading one plan failed: that is not "unchanged"
    for q in some["queries"][2:]:
        q["summary"] = {"physical_input_bytes": {"median": 300}}
    rows = [line for line in report.markdown(some, report.analyze(some)).splitlines() if line.startswith("| q0")]
    assert {line.split(" |")[0]: "not captured" in line for line in rows if "300" in line} == {"| q01": True, "| q00": False}


@pytest.mark.parametrize("first", [0, 1])
def test_a_report_of_two_runs_names_the_one_without_plans(tmp_path, first):
    runs = [_planned({"a": ["1"]}), _planned({"a": [None]}, capture_plans=False)]
    paths = []
    for name, r in zip(("20261201-1", "20261202-2"), runs, strict=True):
        paths.append(tmp_path / f"{name}.json")
        paths[-1].write_text(json.dumps({**r, "run_id": name}))
    merged = report.load_results(paths[::-1] if first else paths)
    text = report.markdown(merged, report.analyze(merged))
    assert "Query plans were not captured in 20261202-2, so" in text and "Its plan was read just before" not in text


# ---------------------------------------------------------------- external stacks, Kubernetes and command clusters
SHARED = {"shared": True, "access_key": "AKIALONGLIVED", "secret_key": "harness-secret", "session_token": "harness-token",
          "engine_access_key": "AKIAENGINEKEY", "engine_secret_key": "engine-secret",
          "s3_endpoint_host": "https://minio.example.com:9000", "s3_endpoint_internal": "https://minio.example.com:9000"}


def _raise_text(text: str):
    raise RuntimeError(text)


@pytest.mark.parametrize("hidden", ["harness-secret", "harness-token", "engine-secret", "https://minio.example.com:9000"])
def test_an_error_is_masked_before_it_is_cut(two_engines, acme, monkeypatch, hidden):
    real = runner.prepare

    def prepare(cfg):   # the dataset is a local one
        out = real(cfg)
        monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, **SHARED))
        return out

    monkeypatch.setattr(runner, "prepare", prepare)
    monkeypatch.setattr(sys.modules["acme_engine"].Running, "answer", lambda self, sql: _raise_text("x" * 1994 + hidden))
    res, *_ = two_engines()
    q = next(q for q in res["queries"] if q["config_id"] == "acme/default")
    assert q["error"].strip("x") in ("***", "<stora"), q["error"][-20:]


def test_a_start_error_is_masked_by_name_and_by_the_keys_of_the_storage(two_engines, acme, monkeypatch, caplog):
    """The name rule (masking.py) and the keys (stack.mask_secrets) find different things."""
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: _raise_text(
        f"key {stack.STACK.secret_key}, url jdbc:x?password=hunter22"))
    res, *_ = two_engines()
    assert res["configurations"][1]["start_error"] == "key ***, url jdbc:x?password=***"
    assert "hunter22" not in caplog.text and stack.STACK.secret_key not in caplog.text


@pytest.mark.parametrize("kind", ["kubernetes", "command"])
def test_a_cluster_an_engine_cannot_be_deployed_on_is_refused_before_anything_starts(acme, kind):
    cluster = {"type": kind, "deploy": "x"}
    with pytest.raises(ValueError, match=f"acme does not support a {kind} cluster"):
        runconfig.from_dict(_cfg(cluster=cluster))
    cfg = _cfg()
    cfg["targets"][1]["cluster"] = cluster
    with pytest.raises(ValueError, match=f"acme does not support a {kind} cluster"):
        runconfig.from_dict(cfg)
    trino = [t for t in _cfg()["targets"] if t.get("engine") != "acme"]
    assert runconfig.from_dict({**_cfg(cluster=cluster), "targets": trino}).cluster == cluster


@pytest.mark.parametrize("kind", ["kubernetes", "command"])
def test_engines_check_on_a_cluster_with_its_own_way_to_start(monkeypatch, tmp_path, kind):
    """Kubernetes: the stack of the namespace, not one here. Command: a teardown that also a signal starts."""
    seen = []
    monkeypatch.setattr(stack, "ensure_up", lambda: seen.append("stack here"))
    monkeypatch.setattr(kube, "get", lambda cluster: None)
    monkeypatch.setattr(kube, "prepare", lambda cluster: seen.append("stack there"))
    monkeypatch.setattr(conformance, "check", lambda *a, **kw: seen.append(command_cluster._guarded) or True)
    (tmp_path / "c.yaml").write_text(json.dumps({"cluster": {"type": kind, "deploy": "x"}}))
    out = CliRunner().invoke(main, ["engines", "check", "trino", "--cluster", str(tmp_path / "c.yaml")])
    assert out.exit_code == 0, out.output
    assert seen == (["stack there", False] if kind == "kubernetes" else ["stack here", True])


def test_the_check_of_the_effective_config_without_a_key(monkeypatch):
    """With the AWS credential chain ldbench knows no key."""
    monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, secret_key=""))
    conformance._effective_config(type("R", (), {"effective_config": {"a": 1}}))


def test_a_failed_query_of_a_load_test_is_masked_before_its_error_is_cut():
    assert load._short_error(RuntimeError("x" * 295 + stack.STACK.secret_key))[0].endswith("x***")
