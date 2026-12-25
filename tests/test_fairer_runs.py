"""Tests for issue #127: plans after timed runs, opposite round order, unequal-limit warnings,
setting sources, and package commit resolution without git / inside another repo."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from ldbench import benchmarks, engines, gate, load, report, runconfig, runner
from ldbench.engines.base import ResolvedTarget, StatementResult
from ldbench.report import loadreport
from ldbench.util import read_json, write_json


# ---------------------------------------------------------------- helpers (fake engine & benchmark)
def _fake_bench(queries: list[str] | None = None) -> SimpleNamespace:
    qids = queries or ["q01", "q06"]

    def _query(qid: str, sf: str, engine: str = "trino"):
        sql = f"SELECT 1 AS {qid}"
        return benchmarks.Query(id=qid, benchmark="tpch", scale_factor=sf, sql=sql, canonical_sql=sql,
                                statements=(sql,), override=None, translated=None, user=None, requires=None)

    return SimpleNamespace(
        name="tpch",
        title="TPC-H (derived)",
        disclaimer="test disclaimer",
        dataset_name="tpch",
        queries=qids,
        subsets={},
        overrides={},
        user_queries={},
        engine_overrides=lambda _eng: {},
        query=_query,
        descriptions=lambda: {q: f"desc {q}" for q in qids},
        layouts={"unpartitioned": SimpleNamespace(name="unpartitioned")},
        default_layout="unpartitioned",
        layout=lambda _n=None: SimpleNamespace(name="unpartitioned"),
        queries_for=lambda _f=None: list(qids),
        scale_factors=lambda: ["1"],
    )


class _RecordingEngine:
    """Fake engine that logs every open_session / execute / explain call and start order."""

    name = "fake"
    sql_dialect = "trino"
    capabilities = frozenset({"explain", "concurrent_sessions"})
    single_node = False

    def __init__(self, log_events: list[tuple], start_order: list[str], wall_ms: float = 10.0):
        self.events = log_events
        self.start_order = start_order
        self.wall_ms = wall_ms

    def resolve(self, spec: str) -> ResolvedTarget:
        return ResolvedTarget(engine="fake", spec=spec, version=spec, version_number=None,
                              image=None, source={"spec": spec})

    def start(self, target, overrides, resources, catalogs=(), label="", cluster=None, access_control=None):
        self.start_order.append(label)
        events = self.events
        wall_ms = self.wall_ms

        class _Session:
            def execute(self, sql: str, fetch: bool = True) -> StatementResult:
                events.append(("execute", label, sql))
                return StatementResult(wall_ms=wall_ms, rows=[(1,)] if fetch else None,
                                       columns=["c"] if fetch else [], row_count=1,
                                       query_id=f"qid-{len(events)}", engine_stats={"total_cpu_ms": 5.0})

            def explain(self, sql: str) -> str:
                events.append(("explain", label, sql))
                return f"PLAN for {sql}"

            def cancel(self) -> None:
                pass

            def close(self) -> None:
                pass

        class _Running:
            def __init__(self) -> None:
                self.effective_config = {
                    "cluster": {"type": (cluster or {}).get("type", "docker"),
                                "workers": (cluster or {}).get("workers", 0),
                                "nodes": 1 + int((cluster or {}).get("workers", 0))},
                    "resources": dict(resources or {}),
                    "restarts": [],
                }

            def session(self, schema, props, user=None, **_kw):
                events.append(("open_session", label, user))
                return _Session()

            def stop(self) -> None:
                pass

        return _Running()


def _patch_fake_run(monkeypatch, engine: _RecordingEngine, bench: SimpleNamespace):
    monkeypatch.setattr(engines, "get", lambda _name: engine)
    monkeypatch.setattr(runconfig, "get_engine", lambda _name: engine)
    monkeypatch.setattr(runner, "get_engine", lambda _name: engine)
    monkeypatch.setattr(load, "need", lambda *_a, **_kw: None)
    monkeypatch.setattr(benchmarks, "load", lambda _name: bench)
    monkeypatch.setattr(benchmarks, "result_metadata", lambda b, sf, lays, qs: {
        "name": b.name, "title": b.title, "scale_factor": sf, "layout": lays[0],
        "layouts": lays, "queries": qs, "disclaimer": b.disclaimer,
    })
    monkeypatch.setattr(runner, "prepare", lambda cfg: (
        bench,
        {t.name: engine.resolve(t.source) for t in cfg.targets},
        {lay: {"id": f"ds-{lay}", "schema": "s", "layout": {"name": lay, "description": lay, "tables": {}},
               "tables": {}, "generator": {}, "loader": {}} for lay in cfg.layouts},
    ))
    monkeypatch.setattr(runner, "tables_changed", lambda *_a, **_kw: {})
    monkeypatch.setattr(runner.validate, "validate", lambda *_a, **_kw: {"status": "no-reference"})
    monkeypatch.setattr(runner.cpumeter, "from_engine", lambda _r: (None, {"measured": False, "targets": []}))


# ---------------------------------------------------------------- 1. Plans after last timed execution
def test_nothing_is_sent_before_first_execution_by_default(monkeypatch, tmp_path):
    events: list[tuple] = []
    starts: list[str] = []
    eng = _RecordingEngine(events, starts)
    bench = _fake_bench(["q01"])
    _patch_fake_run(monkeypatch, eng, bench)

    cfg = runconfig.from_dict({
        "name": "plans-after",
        "benchmark": "tpch",
        "queries": ["q01"],
        "warmup": 1,
        "repetitions": 2,
        "rounds": 1,
        "targets": [{"name": "a", "source": "1.0", "engine": "fake"}],
    })
    assert cfg.plans_timing == "after"
    out = runner.run_benchmark(cfg, tmp_path)
    res = read_json(out)

    # Exact call sequence: open_session, then warmup + 2 measured executions, and ONLY THEN explain
    assert [e[0] for e in events] == ["open_session", "execute", "execute", "execute", "explain"]
    assert res["settings"]["plans_timing"] == "after"
    assert res["queries"][0]["plan"]["text"] == "PLAN for SELECT 1 AS q01"

    a = report.analyze(res)
    md = report.markdown(res, a)
    html = report.html_report(res, a)
    assert "Query plans were captured after the last timed execution." in md
    assert "Its plan was read just before" not in md
    assert "Query plans were captured after the last timed execution." in html


def test_plans_timing_before_runs_explain_first(monkeypatch, tmp_path):
    events: list[tuple] = []
    starts: list[str] = []
    eng = _RecordingEngine(events, starts)
    bench = _fake_bench(["q01"])
    _patch_fake_run(monkeypatch, eng, bench)

    cfg = runconfig.from_dict({
        "name": "plans-before",
        "benchmark": "tpch",
        "queries": ["q01"],
        "warmup": 1,
        "repetitions": 1,
        "rounds": 1,
        "plans_timing": "before",
        "targets": [{"name": "a", "source": "1.0", "engine": "fake"}],
    })
    out = runner.run_benchmark(cfg, tmp_path)
    res = read_json(out)

    assert [e[0] for e in events] == ["open_session", "explain", "execute", "execute"]
    assert res["settings"]["plans_timing"] == "before"
    a = report.analyze(res)
    md = report.markdown(res, a)
    assert "Query plans were captured before the first execution." in md


def test_invalid_plans_timing_rejected():
    with pytest.raises(ValueError, match="plans_timing"):
        runconfig.from_dict({"targets": [{"name": "a", "source": "484"}], "plans_timing": "during"})


# ---------------------------------------------------------------- 2. Opposite round order (normal + load)
def test_opposite_round_order_normal_run_and_report(monkeypatch, tmp_path):
    events: list[tuple] = []
    starts: list[str] = []
    eng = _RecordingEngine(events, starts, wall_ms=25.0)
    bench = _fake_bench(["q01", "q06"])
    _patch_fake_run(monkeypatch, eng, bench)

    cfg = runconfig.from_dict({
        "name": "reverse-normal",
        "benchmark": "tpch",
        "queries": ["q01", "q06"],
        "warmup": 0,
        "repetitions": 1,
        "rounds": 2,
        "reverse_rounds": True,
        "targets": [
            {"name": "alpha", "source": "1.0", "engine": "fake"},
            {"name": "beta", "source": "2.0", "engine": "fake"},
        ],
    })
    out = runner.run_benchmark(cfg, tmp_path)
    res = read_json(out)

    assert starts == ["alpha/default", "beta/default", "beta/default", "alpha/default"]
    assert res["settings"]["reverse_rounds"] is True
    assert res["rounds"] == [
        {"round": 0, "order": ["alpha/default", "beta/default"]},
        {"round": 1, "order": ["beta/default", "alpha/default"]},
    ]

    a = report.analyze(res)
    assert len(a["rounds"]) == 2
    md = report.markdown(res, a)
    html = report.html_report(res, a)
    assert "Per-round results" in md
    assert "Round 1" in md and "Round 2" in md
    assert "`alpha/default` → `beta/default`" in md
    assert "`beta/default` → `alpha/default`" in md
    assert "Per round" in html


def test_opposite_round_order_load_test_and_report(monkeypatch, tmp_path):
    events: list[tuple] = []
    starts: list[str] = []
    eng = _RecordingEngine(events, starts, wall_ms=5.0)
    bench = _fake_bench(["q01"])
    _patch_fake_run(monkeypatch, eng, bench)

    cfg_dict = {
        "name": "reverse-load",
        "benchmark": "tpch",
        "queries": ["q01"],
        "rounds": 2,
        "reverse_rounds": True,
        "telemetry": False,
        "load": {"users": [1], "duration": "0.2s", "ramp": "0s", "warmup": 0, "seed": 1},
        "targets": [
            {"name": "alpha", "source": "1.0", "engine": "fake"},
            {"name": "beta", "source": "2.0", "engine": "fake"},
        ],
    }
    out = load.run_load(cfg_dict, tmp_path)
    res = read_json(out)

    assert starts == ["alpha/default", "beta/default", "beta/default", "alpha/default"]
    assert res["settings"]["reverse_rounds"] is True
    assert res["rounds"] == [
        {"round": 0, "order": ["alpha/default", "beta/default"]},
        {"round": 1, "order": ["beta/default", "alpha/default"]},
    ]
    assert [lv["name"] for lv in res["load_results"]["alpha/default"]["levels"]] == ["r0-u1", "r1-u1"]

    md = loadreport.markdown([res])
    html = loadreport.html_report([res])
    assert "2 round(s) (opposite order)" in md
    assert "Round 1: `alpha/default` → `beta/default`" in md
    assert "Round 2: `beta/default` → `alpha/default`" in md
    assert "### Round 1, 1 users (`r0-u1`)" in md
    assert "### Round 2, 1 users (`r1-u1`)" in md
    assert "Round 1, 1 users" in html and "Round 2, 1 users" in html


# ---------------------------------------------------------------- 3. Unequal limits warning
def _minimal_result(configs: list[dict], queries: list[dict] | None = None) -> dict:
    return {
        "schema_version": 1,
        "run_id": "20261225T120000Z-abcdef",
        "name": "compare",
        "started_at": "2026-12-25T12:00:00Z",
        "duration_seconds": 10.0,
        "harness": {"version": "0.3.0", "commit": "abc1234", "dirty": False},
        "machine": {"display": "test-machine", "fingerprint": "fp1"},
        "benchmark": {"name": "tpch", "title": "TPC-H (derived)", "scale_factor": "1", "layout": "unpartitioned"},
        "settings": {"warmup": 1, "repetitions": 1, "rounds": 1, "timeout": "10m",
                     "resources": {"memory": "4g"}, "cluster": {"type": "docker", "workers": 0}, "queries": ["q01"]},
        "run_config": {"name": "compare", "capture_plans": True},
        "configurations": configs,
        "queries": queries or [
            {"config_id": c["id"], "query": "q01", "status": "ok", "error": None, "sql": "SELECT 1",
             "override": None, "validation": {"status": "no-reference"},
             "result": {"rows": 1, "fingerprint": "fp"}, "plan": None,
             "summary": {"wall_ms": {"median": 100.0, "min": 100.0, "max": 100.0}},
             "executions": [{"round": 0, "rep": 0, "warmup": False, "ok": True, "wall_ms": 100.0, "stats": {}}]}
            for c in configs
        ],
    }


def test_warning_shown_when_one_engine_has_no_memory_limit():
    res = _minimal_result([
        {
            "id": "trino/default", "target": "trino", "variant": "default", "layout": "unpartitioned",
            "engine": "trino", "target_spec": "484", "version": "484",
            "effective_config": {"resources": {"memory": "4g", "cpus": 2},
                                 "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
            "cpu_meter": {"measured": True, "targets": [
                {"name": "trino", "role": "coordinator", "pod": False,
                 "cpu_max": "200000 100000", "memory_max": "4294967296"},
            ]},
        },
        {
            "id": "duckdb/default", "target": "duckdb", "variant": "default", "layout": "unpartitioned",
            "engine": "duckdb", "target_spec": "2.0.1", "version": "2.0.1",
            "effective_config": {"resources": {"cpus": 2},
                                 "cluster": {"type": "process", "workers": 0, "nodes": 1}},
            "cpu_meter": {"measured": True, "targets": [
                {"name": "duckdb", "role": "engine", "pod": False,
                 "cpu_max": "200000 100000", "memory_max": "max"},
            ]},
        },
    ])
    a = report.analyze(res)
    md = report.markdown(res, a)
    html = report.html_report(res, a)

    assert len(a["fairness_warnings"]) == 1
    assert a["fairness_warnings"][0]["dimension"] == "memory"
    assert "Warning: unequal limits or conditions" in md
    assert "4 GiB" in md and "no memory limit" in md
    # Warning must appear ABOVE the main comparison table
    assert md.index("Warning: unequal limits or conditions") < md.index("| configuration | target |")
    assert "unequal limits or conditions" in html


def test_warning_for_unequal_cpu_servers_and_load_settings():
    res = _minimal_result([
        {
            "id": "small/default", "target": "small", "variant": "default", "layout": "unpartitioned",
            "engine": "trino", "target_spec": "484", "version": "484",
            "effective_config": {"resources": {"memory": "4g", "cpus": 2},
                                 "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
        },
        {
            "id": "big/default", "target": "big", "variant": "default", "layout": "sorted",
            "engine": "trino", "target_spec": "484", "version": "484",
            "effective_config": {"resources": {"memory": "8g", "cpus": 4},
                                 "cluster": {"type": "docker", "workers": 2, "nodes": 3}},
        },
    ])
    a = report.analyze(res)
    dims = {w["dimension"] for w in a["fairness_warnings"]}
    assert {"memory", "CPU", "servers", "table data"} <= dims

    # Equal limits produce no warning
    equal_res = _minimal_result([
        {
            "id": "a/default", "target": "a", "variant": "default", "layout": "unpartitioned",
            "engine": "trino", "target_spec": "483", "version": "483",
            "effective_config": {"resources": {"memory": "4g", "cpus": 2},
                                 "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
        },
        {
            "id": "b/default", "target": "b", "variant": "default", "layout": "unpartitioned",
            "engine": "trino", "target_spec": "484", "version": "484",
            "effective_config": {"resources": {"memory": "4g", "cpus": 2},
                                 "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
        },
    ])
    assert report.analyze(equal_res)["fairness_warnings"] == []


# ---------------------------------------------------------------- 4. Setting sources
def test_setting_sources_in_config_and_report():
    cfg = runconfig.from_dict({
        "name": "sources-test",
        "targets": [
            {
                "name": "a", "source": "484",
                "config": {
                    "query.max-memory": "2GB",
                    "task.concurrency": {"value": 4, "source": {"url": "https://example.org/trino", "date": "2026-12-01"}},
                },
                "session": {"join_distribution_type": "BROADCAST"},
                "setting_sources": {
                    "config.query.max-memory": {"link": "https://example.org/mem", "date": "2026-11-15"},
                },
            },
        ],
    })
    ov = cfg.targets[0].overrides
    assert ov.config == {"query.max-memory": "2GB", "task.concurrency": 4}
    assert ov.setting_sources["config.query.max-memory"] == {"url": "https://example.org/mem", "date": "2026-11-15"}
    assert ov.setting_sources["config.task.concurrency"] == {"url": "https://example.org/trino", "date": "2026-12-01"}

    res = _minimal_result([{
        "id": "a/default", "target": "a", "variant": "default", "layout": "unpartitioned",
        "engine": "trino", "target_spec": "484", "version": "484",
        "overrides": ov.as_dict(),
        "setting_sources": ov.setting_sources,
        "effective_config": {"resources": {"memory": "4g"}, "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
    }])
    a = report.analyze(res)
    md = report.markdown(res, a)
    html = report.html_report(res, a)

    assert "Engine settings and sources:" in md
    assert "https://example.org/mem" in md and "2026-11-15" in md
    assert "https://example.org/trino" in md and "2026-12-01" in md
    assert "source not given" in md   # session.join_distribution_type has no source
    assert "source not given" in html


# ---------------------------------------------------------------- 5. Harness commit without git / inside another repo
def test_harness_info_installed_without_git_and_inside_other_repo(tmp_path):
    # 1. Real checkout returns actual 40-char git commit
    real = runner._harness_info()
    assert real["commit"] and real["commit"] != "unknown" and len(real["commit"]) == 40

    # 2. Installed copy without .git and without _build_info.py -> "unknown"
    installed_no_info = tmp_path / "site-packages" / "ldbench"
    installed_no_info.mkdir(parents=True)
    info = runner._harness_info(installed_no_info)
    assert info["commit"] == "unknown" and info["dirty"] is False

    # 3. Installed copy without .git WITH _build_info.py -> built-in commit
    installed_with_info = tmp_path / "site-packages-2" / "ldbench"
    installed_with_info.mkdir(parents=True)
    (installed_with_info / "_build_info.py").write_text('COMMIT = "deadbeef1234567890"\nDIRTY = False\n')
    info = runner._harness_info(installed_with_info)
    assert info["commit"] == "deadbeef1234567890" and info["dirty"] is False

    # 4. Copy placed inside a DIFFERENT git repository -> NEVER picks up the surrounding repo's commit!
    other_repo = tmp_path / "other-repo"
    other_repo.mkdir()
    subprocess.run(["git", "-C", str(other_repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(other_repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(other_repo), "config", "user.name", "Test"], check=True)
    (other_repo / "README.md").write_text("other repo\n")
    (other_repo / "pyproject.toml").write_text('[project]\nname = "some-other-project"\n')
    subprocess.run(["git", "-C", str(other_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(other_repo), "commit", "-q", "-m", "init"], check=True)
    other_commit = subprocess.run(["git", "-C", str(other_repo), "rev-parse", "HEAD"],
                                  capture_output=True, text=True, check=True).stdout.strip()

    # 4a. Nested inside venv of another repo, without _build_info.py -> "unknown"
    nested = other_repo / ".venv" / "lib" / "python3.13" / "site-packages" / "ldbench"
    nested.mkdir(parents=True)
    nested_info = runner._harness_info(nested)
    assert nested_info["commit"] != other_commit
    assert nested_info["commit"] == "unknown"

    # 4b. Nested inside another repo WITH _build_info.py -> uses built-in commit, not other_commit
    (nested / "_build_info.py").write_text('COMMIT = "cafebabe00001111"\nDIRTY = False\n')
    nested_info2 = runner._harness_info(nested)
    assert nested_info2["commit"] == "cafebabe00001111"

    # 4c. Even at other-repo/src/ldbench (same relative path as a checkout, different pyproject name) -> NOT other_commit
    fake_src = other_repo / "src" / "ldbench"
    fake_src.mkdir(parents=True)
    assert runner._harness_info(fake_src)["commit"] == "unknown"


def test_hatch_build_hook_writes_commit_without_dirtying_tree(tmp_path):
    root = Path(__file__).resolve().parent.parent
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(tmp_path)], cwd=str(root),
                   check=True, capture_output=True, text=True)
    wheels = list(tmp_path.glob("lakedive_bench-*.whl"))
    assert len(wheels) == 1
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    with zipfile.ZipFile(wheels[0]) as zf:
        text = zf.read("ldbench/_build_info.py").decode("utf-8")
    assert f"COMMIT = {head!r}" in text
    assert not (root / "src" / "ldbench" / "_build_info.py").exists()


# ---------------------------------------------------------------- 6. Backwards compatibility with old results
def test_old_result_opens_cleanly(tmp_path):
    """An old result.json lacking plans_timing, reverse_rounds, rounds, setting_sources, cpu_max/memory_max."""
    old = {
        "schema_version": 1,
        "run_id": "20260101T000000Z-111111",
        "name": "old-run",
        "started_at": "2026-01-01T00:00:00Z",
        "duration_seconds": 5.0,
        "harness": {"version": "0.2.0", "commit": None, "dirty": False},
        "machine": {"display": "old-box", "fingerprint": "fp-old"},
        "benchmark": {"name": "tpch", "title": "TPC-H (derived)", "scale_factor": "1", "layout": "unpartitioned"},
        "settings": {"warmup": 1, "repetitions": 3, "rounds": 1, "timeout": "10m",
                     "resources": {"memory": "4g"}, "cluster": {"type": "docker", "workers": 0}, "queries": ["q01"]},
        "run_config": {"name": "old-run", "benchmark": "tpch", "scale_factor": "1", "targets": ["483", "484"]},
        "configurations": [
            {"id": "483/default", "target": "483", "variant": "default", "layout": "unpartitioned",
             "target_spec": "483", "version": "483", "effective_config": {}},
            {"id": "484/default", "target": "484", "variant": "default", "layout": "unpartitioned",
             "target_spec": "484", "version": "484", "effective_config": {}},
        ],
        "queries": [
            {"config_id": cid, "query": "q01", "status": "ok", "error": None, "sql": "SELECT 1",
             "override": None, "validation": {"status": "match"},
             "result": {"rows": 1, "fingerprint": "fp"}, "plan": {"text": "PLAN"},
             "summary": {"wall_ms": {"median": ms, "min": ms, "max": ms}},
             "executions": [{"round": 0, "rep": i, "warmup": False, "ok": True, "wall_ms": ms, "stats": {}}
                            for i in range(3)]}
            for cid, ms in (("483/default", 100.0), ("484/default", 99.0))
        ],
    }
    p = tmp_path / "result.json"
    write_json(p, old)
    loaded = report.load_results([p])
    a = report.analyze(loaded)
    md = report.markdown(loaded, a)
    html = report.html_report(loaded, a)
    assert "Query plans were captured before the first execution." in md
    assert "Warning: unequal limits" not in md
    assert "old-run" in html
    g = gate.evaluate(loaded)
    assert g["verdict"] in ("pass", "inconclusive")


# ---------------------------------------------------------------- 7. Security & correctness regression tests
def test_gate_rejects_malicious_per_target_resources():
    bad = {
        "benchmark": "tpch", "scale_factor": "1",
        "targets": [{"name": "a", "source": "484", "resources": {"memory": "4g\n-XX:OnOutOfMemoryError=id"}}],
    }
    with pytest.raises(gate.GateError, match="resources cannot be used"):
        gate._checked_config(bad)

    good = {
        "benchmark": "tpch", "scale_factor": "1",
        "targets": [{"name": "a", "source": "484", "resources": {"memory": "4g", "cpus": 2}}],
    }
    assert gate._checked_config(good)["targets"][0]["resources"] == {"memory": "4g", "cpus": 2}


def test_setting_sources_rejects_non_http_url_and_escapes_in_reports():
    for bad_url in ("javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "file:///etc/passwd", "https://"):
        with pytest.raises(ValueError, match="http:// or https://"):
            runconfig.from_dict({
                "targets": [{
                    "name": "a", "source": "484",
                    "config": {"task.concurrency": 2},
                    "setting_sources": {"config.task.concurrency": {"url": bad_url, "date": "2026-12-25"}},
                }],
            })

    # Defense-in-depth: even if a crafted result.json contains a javascript: URL, reports never emit a link
    crafted = _minimal_result([{
        "id": "a/default", "target": "a", "variant": "default", "layout": "unpartitioned",
        "engine": "trino", "target_spec": "484", "version": "484",
        "overrides": {"config": {"task.concurrency": 2}},
        "setting_sources": {
            "config.task.concurrency": {"url": "javascript:alert(1)", "date": "2026-12-25", "note": "a|b"},
        },
        "effective_config": {"resources": {"memory": "4g"}, "cluster": {"type": "docker", "workers": 0, "nodes": 1}},
    }])
    a = report.analyze(crafted)
    md = report.markdown(crafted, a)
    html = report.html_report(crafted, a)
    assert "[javascript:alert(1)](" not in md
    assert "a\\|b" in md
    assert 'href="javascript:' not in html


def test_secret_named_setting_source_does_not_crash_reports(monkeypatch, tmp_path):
    events: list[tuple] = []
    starts: list[str] = []
    eng = _RecordingEngine(events, starts)
    bench = _fake_bench(["q01"])
    _patch_fake_run(monkeypatch, eng, bench)

    cfg = runconfig.from_dict({
        "name": "secret-source",
        "benchmark": "tpch",
        "queries": ["q01"],
        "warmup": 0,
        "repetitions": 1,
        "rounds": 1,
        "targets": [{
            "name": "a", "source": "1.0", "engine": "fake",
            "config": {"s3.aws-secret-key": "dummy"},
            "setting_sources": {
                "config.s3.aws-secret-key": {"url": "https://example.org/s3-docs", "date": "2026-12-25"},
            },
        }],
    })
    out = runner.run_benchmark(cfg, tmp_path)
    res = read_json(out)
    assert isinstance(res["configurations"][0]["setting_sources"]["config.s3.aws-secret-key"], dict)
    a = report.analyze(res)
    md = report.markdown(res, a)
    assert "https://example.org/s3-docs" in md

    # Legacy/corrupted non-dict source entry degrades cleanly to "source not given"
    assert report._format_source("***") == ("source not given", "source not given")


def test_gate_accepts_duckdb_with_setting_sources_and_inline_source():
    cfg_dict = {
        "benchmark": "tpch", "scale_factor": "1",
        "targets": [
            {
                "name": "d1", "source": "2.0.1", "engine": "duckdb",
                "config": {"threads": 2},
                "setting_sources": {"config.threads": {"url": "https://duckdb.org/docs/", "date": "2026-12-25"}},
            },
            {
                "name": "d2", "source": "2.0.1", "engine": "duckdb",
                "config": {"threads": {"value": 2, "source": {"url": "https://duckdb.org/docs/", "date": "2026-12-25"}}},
            },
        ],
    }
    checked = gate._checked_config(cfg_dict)
    assert len(checked["targets"]) == 2


def test_variant_override_drops_stale_target_setting_source():
    cfg = runconfig.from_dict({
        "targets": [{
            "name": "a", "source": "484",
            "config": {"task.concurrency": 4, "query.max-memory": "2GB"},
            "setting_sources": {
                "config.task.concurrency": {"url": "https://example.org/old", "date": "2026-01-01"},
                "config.query.max-memory": {"url": "https://example.org/mem", "date": "2026-01-01"},
            },
        }],
        "variants": [{"name": "v", "config": {"task.concurrency": 8}}],
    })
    merged = runconfig.merged_overrides(cfg.targets[0], cfg.variants[0])
    assert merged.config["task.concurrency"] == 8
    assert "config.task.concurrency" not in merged.setting_sources
    assert merged.setting_sources["config.query.max-memory"]["url"] == "https://example.org/mem"

