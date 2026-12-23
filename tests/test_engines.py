"""The engine interface, with a fake engine (tests/plugins/acme-engine) that is built and installed like any
package from outside this repository."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from ldbench import benchmarks, engines, queryprofile, report, runconfig, runner, stack, validate
from ldbench import request as rq
from ldbench.cli import main
from ldbench.engines import conformance
from ldbench.engines.base import ResolvedTarget, StatementResult
from ldbench.engines.trino import TrinoEngine

PLUGIN = Path(__file__).parent / "plugins" / "acme-engine"


@pytest.fixture(scope="session")
def site_packages(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("plugin") / "site"
    subprocess.run(["uv", "pip", "install", "--quiet", "--no-deps", "--target", str(out), str(PLUGIN)], check=True)
    return out


@pytest.fixture
def acme(site_packages, monkeypatch):
    monkeypatch.syspath_prepend(str(site_packages))
    yield engines.get("acme")
    for name in [n for n in sys.modules if n.startswith("acme_engine")]:
        del sys.modules[name]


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
    assert engines.available() == ["trino"]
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
def test_every_query_translates_or_says_that_it_needs_an_override(acme, name):
    bench, refused = benchmarks.load(name), []
    for qid in bench.queries:
        try:
            assert bench.query(qid, bench.scale_factors()[0], "acme").statements
        except benchmarks.TranslationError as e:
            assert "write an override" in str(e)
            refused.append(qid)
    assert refused == (["i05", "i06"] if name == "logistics" else [])   # SHOW TABLES, SHOW COLUMNS


def test_what_a_dialect_cannot_express_is_refused_and_not_dropped():
    with pytest.raises(benchmarks.TranslationError):
        benchmarks.translate("SELECT c FROM (SELECT 1) AS t (c)", "sqlite")
    with pytest.raises(benchmarks.TranslationError, match="Unknown dialect"):
        benchmarks.translate("SELECT 1", "no-such-dialect")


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
    ({"load": {"users": [1]}}, "load tests run only with the engine trino, not with acme"),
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


def test_check_sql_refuses_another_engine(acme):
    out = CliRunner().invoke(main, ["check-sql", "--engine", "acme", "-t", "latest"])
    assert out.exit_code == 1 and "check-sql plans queries only with the engine trino" in out.output


def test_queries_lists_what_an_engine_runs(acme):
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
    monkeypatch.setattr(conformance, "CANCEL_WITHIN_S", 0.2)
    out = CliRunner().invoke(main, ["engines", "check", *args])
    return out, [ln for ln in out.output.splitlines() if ln.startswith("ERR")]


def test_the_check_passes_for_an_engine_that_keeps_its_promises(acme, monkeypatch):
    out, errors = _check(monkeypatch, "acme")
    assert out.exit_code == 0 and not errors, out.output
    assert "ok  query profile" in out.output and "ok  cancel" in out.output and "ok  stop" in out.output


@pytest.mark.parametrize(("spec", "failing", "message"), [
    ("no-such-version", "resolve", "no such version"),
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
])
def test_the_check_finds_a_broken_promise(acme, monkeypatch, spec, failing, message):
    out, errors = _check(monkeypatch, "acme", "-t", spec)
    assert out.exit_code == 1
    assert errors[0].startswith(f"ERR {failing}") and message in errors[0], out.output


@pytest.mark.parametrize(("capabilities", "message"), [
    ({"telepathy"}, "unknown capabilities"), ({"external"}, "no prepare_external"), ({"telemetry"}, "no sampler"),
    ({"explain"}, "no attribute 'explain'")])
def test_the_check_finds_a_capability_without_its_hook(acme, monkeypatch, capabilities, message):
    monkeypatch.setattr(type(acme), "capabilities", frozenset(capabilities))
    out, errors = _check(monkeypatch, "acme")
    assert out.exit_code == 1 and any(message in e for e in errors), out.output


# ---------------------------------------------------------------- a run with two engines
class _Trino:
    """Stands in for a started Trino cluster (RunningTrino)."""

    def __init__(self, target, log):
        self.target, self.log = target, log
        self.effective_config = {"config.properties": {"a": "1"}}

    def session(self, schema, session_properties, user=None):
        self.log["session"] = (schema, session_properties, user)
        return self

    def execute(self, sql, fetch=True):
        self.log.setdefault("sql", []).append(sql)
        return StatementResult([("a", 0.125)], ["name", "value"], "q", 2.0,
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
    assert acme["session"] == {} and theirs["plan"] is None
    assert acme["not_supported"] == ["cluster_profile", "telemetry", "explain"]
    assert acme["cluster_profile"]["discovered"] is None
    assert "not_supported" in res["profile"]["acme/default"] and "queries" in res["profile"]["base/default"]
    assert "total_cpu_ms" not in theirs["summary"]
    assert analysis["totals"]["acme/default"]["total_cpu_ms"] is None
    assert analysis["totals"]["base/default"]["total_cpu_ms"] == 10.0
    assert "the engine acme does not support cluster_profile, telemetry, explain" in summary
    # 0.125 and 0.12500001 are the same answer, although their fingerprints (2 decimals) differ
    assert ours["result"]["fingerprint"] != theirs["result"]["fingerprint"]
    agreement = theirs["result"]["agreement"]
    assert (agreement["status"], agreement["with"]) == ("match", "base/default")
    assert not any(r["results_differ"] for r in analysis["queries"]) and "Result sets differ" not in summary


def test_the_profile_pass_keeps_one_document_per_query(two_engines, acme, tmp_path, monkeypatch):
    started = []
    real = type(acme).start
    monkeypatch.setattr(type(acme), "start", lambda self, *a, **kw: started.append(real(self, *a, **kw)) or started[-1])
    # q01 is a view, two queries (the second one is slower) and the end of the view
    monkeypatch.setattr(benchmarks, "translate", lambda sql, dialect: sql if "l_quantity < 24" in sql else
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


def test_a_failed_cpu_profile_does_not_cost_the_query_profiles(two_engines, monkeypatch):
    def cpu_profile(self, queries, sessions, dest):
        raise RuntimeError("no profiler here")

    monkeypatch.setattr(_Trino, "cpu_profile", cpu_profile)
    res, *_ = two_engines(profile_mode=True)
    got = res["profile"]["base/default"]
    assert got["errors"] == ["the CPU profile failed: RuntimeError"] and set(got["query_profiles"]["queries"]) == {"q01", "q06"}


def test_the_core_limits_a_profiled_query_of_an_engine_without_a_timeout_setting(two_engines, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", lambda sql, dialect: "sleep" if "l_quantity < 24" in sql else sql)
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
    assert "- q06, acme/default vs base/default: no matching row for ['a', 0.4]" in summary


def test_a_query_that_cannot_be_translated_fails_alone(two_engines, monkeypatch):
    real = benchmarks.translate

    def translate(sql, dialect):
        if "l_quantity < 24" in sql:
            raise benchmarks.TranslationError("cannot translate to duckdb, write an override: x")
        return real(sql, dialect)

    monkeypatch.setattr(benchmarks, "translate", translate)
    res, *_ = two_engines(profile_mode=True, rounds=2)
    status = {(r["config_id"], r["query"]): (r["status"], r["error"]) for r in res["queries"]}
    assert status["acme/default", "q06"][0] == "error" and "write an override" in status["acme/default", "q06"][1]
    assert [s for s, _ in status.values()].count("ok") == 3


def test_a_setting_the_engine_does_not_have_is_a_start_error(two_engines):
    res, *_ = two_engines(cluster={"type": "docker", "workers": 2})
    assert "single node" in res["configurations"][1]["start_error"]


def test_the_core_cancels_a_query_of_an_engine_without_a_timeout_setting(two_engines, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", lambda sql, dialect: "sleep" if "l_quantity < 24" in sql else sql)
    res, *_ = two_engines(timeout="200ms")
    q = {(r["config_id"], r["query"]): r for r in res["queries"]}
    assert q["acme/default", "q06"]["error"] == "cancelled: the query ran longer than 0.2 s"
    assert q["acme/default", "q01"]["status"] == "ok"


# ---------------------------------------------------------------- comparing results
def _result(rows, keep=True) -> dict:
    rows = [[validate.norm_cell(c) for c in r] for r in rows]
    return {"rows": len(rows), "fingerprint": validate.fingerprint(rows), **({"data": rows} if keep else {})}


@pytest.mark.parametrize(("ours", "theirs", "status"), [
    ([("a", 0.125)], [("a", 0.12500001)], "match"),                              # another rounding, another hash
    ([("a", 1e12)], [("a", 1e12 + 1e5)], "match"),                               # relative tolerance
    ([("a", 100.0)], [("a", 100.02)], "mismatch"),
    ([("a", None)], [("a", 0)], "mismatch"),
    ([("a", None)], [("a", "-")], "mismatch"),
    ([("a", float("nan"))], [("a", float("nan"))], "match"),
    ([("a", 1.0)], [("b", 1.0)], "mismatch"),
    ([("a", 1.0)], [("a", 1.0), ("a", 1.0)], "mismatch"),
    ([("a",)], [("a", 1.0)], "mismatch"),
    ([("a  b",)], [("a b ",)], "match"),                                         # CHAR padding
    ([("1995-01-01", 0.125)], [("1995-01-01T00:00:00", 0.12500001)], "match"),
    # ties in another order, with numbers on both sides of a rounding boundary
    ([("a", 0.0499999), ("a", 0.05000001), ("b", 3.0)], [("b", 3.0), ("a", 0.0500001), ("a", 0.04999)], "match"),
    ([(0.05, 1.0), (0.0499999, 9.0)], [(0.0499999, 1.0), (0.05, 9.0)], "match"),
    ([(0.05, 1.0), (0.0499999, 9.0)], [(0.0499999, 1.0), (0.05, 8.0)], "mismatch"),
    ([("a", 1.0), ("a", 1.0)], [("a", 1.0), ("a", 5.0)], "mismatch"),
])
def test_results_of_two_engines_are_compared_cell_by_cell(ours, theirs, status):
    assert validate.compare_results(_result(ours), _result(theirs))["status"] == status
    assert validate.compare_results(_result(theirs), _result(ours))["status"] == status


def test_large_results_that_were_not_kept_are_not_called_equal():
    ours, theirs = _result([(0.125,)], keep=False), _result([(0.12500001,)])
    assert validate.compare_results(ours, theirs)["status"] == "not-compared"
    assert validate.compare_results(ours, _result([(0.125,)], keep=False))["status"] == "match"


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
