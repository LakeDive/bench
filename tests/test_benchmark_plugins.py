"""External benchmark plugins (`ldbench.benchmarks`), dataset reuse (`dataset: ssb`), security/privacy
boundaries (requests, public publishing, gate --confirm), and building reports & sites without the plugin
package installed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from ldbench import (
    benchmarks,
    dataset,
    gate,
    load,
    private_publish,
    publishing,
    report,
    runconfig,
    runner,
    site,
    sqlcheck,
    stack,
    tags,
)
from ldbench import request as rq
from ldbench.cli import main

BENCH_PLUGIN = Path(__file__).parent / "plugins" / "acme-benchmarks"


@pytest.fixture(scope="session")
def bench_site_packages(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("bench-plugin") / "site"
    subprocess.run(
        ["uv", "pip", "install", "--quiet", "--no-deps", "--target", str(out), str(BENCH_PLUGIN)],
        check=True,
    )
    return out


@pytest.fixture
def acme_dash(bench_site_packages, monkeypatch):
    monkeypatch.syspath_prepend(str(bench_site_packages))
    benchmarks.clear_cache()
    yield benchmarks.load("acme-dash")
    for name in [n for n in sys.modules if n.startswith("acme_benchmarks")]:
        del sys.modules[name]
    monkeypatch.undo()
    benchmarks.clear_cache()


# ---------------------------------------------------------------- discovery & resilience


def test_installed_benchmark_plugin_is_listed_and_broken_ones_do_not_hide_it(bench_site_packages):
    env = {**os.environ, "PYTHONPATH": str(bench_site_packages)}
    out = subprocess.run(
        [sys.executable, "-c", "from ldbench.cli import main; main()", "benchmarks", "list"],
        env=env, check=True, capture_output=True, text=True,
    ).stdout
    lines = out.splitlines()
    by_name = {ln.split()[0]: ln for ln in reversed(lines)}
    assert "built-in" in by_name["ssb"] and "13 queries" in by_name["ssb"]
    assert "acme-benchmarks 0.1.0" in by_name["acme-dash"]
    assert "2 queries" in by_name["acme-dash"] and "dataset ssb" in by_name["acme-dash"]
    assert "cannot be loaded" in by_name["acme-broken"]
    assert "calls itself 'acme-dash'" in by_name["acme-alias"]
    assert "not a valid benchmark name" in by_name["../acme-dash"]
    assert sum("ignored: the name of a built-in benchmark" in ln for ln in lines) == 1


def test_a_plugin_cannot_shadow_a_built_in_benchmark(acme_dash):
    ssb = benchmarks.load("ssb")
    assert ssb.builtin is True
    assert ssb.title == "Star Schema Benchmark (SSB, derived)"
    assert len(ssb.queries) == 13


def test_without_the_package_the_benchmark_does_not_exist():
    benchmarks.clear_cache()
    assert "acme-dash" not in benchmarks.available()
    assert benchmarks.available() == benchmarks.builtin()
    with pytest.raises(ValueError, match="unknown benchmark 'acme-dash'"):
        benchmarks.load("acme-dash")


@pytest.mark.parametrize("name", ["../acme-dash", "", "AcmeDash"])
def test_invalid_benchmark_names_are_refused(acme_dash, name):
    with pytest.raises(ValueError, match="unknown benchmark"):
        benchmarks.load(name)


def test_same_name_from_two_packages_is_refused(acme_dash, monkeypatch):
    ep = benchmarks._plugins("acme-dash")[0]
    monkeypatch.setattr(benchmarks, "entry_points", lambda **kw: [ep, ep])
    benchmarks.clear_cache()
    with pytest.raises(ValueError, match="several packages"):
        benchmarks.load("acme-dash")


def test_cyclic_and_unknown_dataset_references_are_refused(tmp_path, monkeypatch):
    cyc_a = tmp_path / "cyc-a"
    cyc_b = tmp_path / "cyc-b"
    bad_ds = tmp_path / "bad-ds"
    for d in (cyc_a, cyc_b, bad_ds):
        d.mkdir()
    (cyc_a / "benchmark.yaml").write_text("name: cyc-a\ntitle: A\ndataset: cyc-b\nqueries: [q1]\n")
    (cyc_b / "benchmark.yaml").write_text("name: cyc-b\ntitle: B\ndataset: cyc-a\nqueries: [q1]\n")
    (bad_ds / "benchmark.yaml").write_text("name: bad-ds\ntitle: Bad\ndataset: nonexistent\nqueries: [q1]\n")

    class FakeEP:
        def __init__(self, name, path):
            self.name = name
            self.value = f"fake:{name}"
            self.group = benchmarks.GROUP
            self.dist = None
            self._path = path

        def load(self):
            return self._path

    eps = [FakeEP("cyc-a", cyc_a), FakeEP("cyc-b", cyc_b), FakeEP("bad-ds", bad_ds)]
    monkeypatch.setattr(benchmarks, "_plugins", lambda name=None: [e for e in eps if not name or e.name == name])
    benchmarks.clear_cache()

    with pytest.raises(ValueError, match="cyclic dataset reference"):
        benchmarks.load("cyc-a")
    with pytest.raises(ValueError, match="cannot be loaded"):
        benchmarks.load("bad-ds")
    # Broken plugins must not break available() or built-ins
    assert set(benchmarks.builtin()) <= set(benchmarks.available())
    assert "cyc-a" not in benchmarks.available()
    assert "bad-ds" not in benchmarks.available()


# ---------------------------------------------------------------- dataset reuse & SQL


def test_dataset_reuse_inherits_ssb_tables_layouts_schema_and_scales(acme_dash):
    ssb = benchmarks.load("ssb")
    assert acme_dash.builtin is False
    assert acme_dash.dataset == "ssb"
    assert acme_dash.dataset_name == "ssb"
    assert acme_dash.tables == ssb.tables
    assert acme_dash.scale_factors() == ssb.scale_factors()
    assert acme_dash.default_layout == ssb.default_layout
    assert acme_dash.layouts == ssb.layouts
    assert acme_dash.schema_path() == ssb.dir / "schema.yaml"
    assert benchmarks.column_types("acme-dash") == benchmarks.column_types("ssb")
    assert acme_dash.queries == ("d01", "d02")
    assert acme_dash.descriptions() == {
        "d01": "Revenue and order count by customer region and year (1994-1996).",
        "d02": "Top 10 part brands by net profit in 1995.",
    }


def test_plugin_queries_translate_to_duckdb_and_datafusion_and_cli_lists_them(acme_dash):
    for eng in ("trino", "duckdb", "datafusion"):
        for qid in acme_dash.queries:
            q = acme_dash.query(qid, "1", eng)
            assert q.statements
            assert "lineorder" in q.sql.lower()
    assert "join" in tags.query_tags("acme-dash", "d01")
    res = CliRunner().invoke(main, ["queries", "-b", "acme-dash"])
    assert res.exit_code == 0, res.output
    assert "d01" in res.output and "d02" in res.output
    res_lay = CliRunner().invoke(main, ["layouts", "-b", "acme-dash"])
    assert res_lay.exit_code == 0, res_lay.output
    assert "Acme SSB Dashboards" in res_lay.output


def test_plugin_override_path_does_not_leak_host_path(acme_dash, tmp_path, monkeypatch):
    # Copy plugin dir to tmp_path and add a duckdb override to verify relative path formatting
    ov = tmp_path / "acme-dash" / "overrides" / "duckdb"
    ov.mkdir(parents=True)
    (ov / "d01.sql").write_text("-- reason: test override\nSELECT 1\n")
    (tmp_path / "acme-dash" / "queries" / "any").mkdir(parents=True)
    (tmp_path / "acme-dash" / "queries" / "any" / "d01.sql").write_text("SELECT 1\n")
    (tmp_path / "acme-dash" / "benchmark.yaml").write_text((acme_dash.dir / "benchmark.yaml").read_text())
    monkeypatch.setattr(benchmarks, "_plugin_dir", lambda name: (tmp_path / "acme-dash", "test 0.1"))
    benchmarks.clear_cache()
    q = benchmarks.load("acme-dash").query("d01", "1", "duckdb")
    assert q.override is not None
    assert q.override["file"] == "acme-dash/overrides/duckdb/d01.sql"
    assert str(tmp_path) not in q.override["file"]


# ---------------------------------------------------------------- security & privacy boundaries


def test_requests_refuse_plugin_benchmarks(acme_dash):
    assert "acme-dash" in benchmarks.available()
    assert "acme-dash" not in benchmarks.builtin()

    req = rq.validate(rq.Request(targets=["484"], benchmark="acme-dash"))
    assert any("unknown benchmark `acme-dash`" in e for e in req.errors)

    body = "### Baseline\n484\n### Benchmark\nacme-dash\n### Scale factor\n1\n### Cluster profile\ngh-standard\n"
    parsed = rq.parse_issue(body)
    assert any("unknown benchmark `acme-dash`" in e for e in parsed.errors)

    # request by-tag must never pick up plugin benchmarks
    res = CliRunner().invoke(main, ["request", "by-tag", "-t", "484", "--tags", "join"])
    assert res.exit_code == 0, res.output
    assert "acme-dash" not in res.output


def test_gate_confirm_refuses_plugin_benchmarks(acme_dash):
    assert gate._REPEATED["benchmark"]("ssb") is True
    assert gate._REPEATED["benchmark"]("acme-dash") is False


def test_public_publish_refuses_plugin_benchmark_while_private_accepts_it(acme_dash, tmp_path):
    run_dir = tmp_path / "20261225T120000Z-abc123"
    run_dir.mkdir()
    result = {
        "schema_version": 2,
        "run_id": run_dir.name,
        "name": "acme-dash test",
        "started_at": "2026-12-25T12:00:00Z",
        "duration_seconds": 1.0,
        "machine": {"display": "test", "fingerprint": "fp1"},
        "benchmark": benchmarks.result_metadata(acme_dash, "1", ["unpartitioned"], ["d01", "d02"]),
        "settings": {"warmup": 0, "repetitions": 1, "rounds": 1},
        "run_config": {"benchmark": "acme-dash", "kind": "manual"},
        "configurations": [{"id": "acme/default", "target": "acme", "target_spec": "1.0",
                            "variant": "default", "layout": "unpartitioned", "engine": "acme", "version": "1.0"}],
        "queries": [],
    }
    (run_dir / "result.json").write_text(json.dumps(result))

    public_repo = tmp_path / "public-results"
    public_repo.mkdir()
    for unlisted in (False, True):
        with pytest.raises(ValueError, match="not built in"):
            publishing.publish_run(run_dir, public_repo, unlisted=unlisted)
    assert not (public_repo / "runs").exists()
    assert not (public_repo / "unlisted").exists()

    # CLI `ldbench publish` must also refuse
    cli_res = CliRunner().invoke(main, ["publish", str(run_dir), "--results-repo", str(public_repo)])
    assert cli_res.exit_code != 0
    assert "not built in" in cli_res.output

    # Private publishing accepts it
    private_repo = tmp_path / "private-results"
    private_repo.mkdir()
    private_publish.add_run(run_dir, private_repo)
    assert (private_repo / "runs" / run_dir.name / "result.json.gz").is_file()


# ---------------------------------------------------------------- end-to-end: run, load, sqlcheck, report, site


def _setup_ssb_manifest(tmp_path, monkeypatch):
    """Fake an already-built SSB SF1 manifest so we prove acme-dash reuses it without rebuilding."""
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(stack, "ensure_up", lambda: None)
    ssb = benchmarks.load("ssb")
    ds = dataset.DatasetId("ssb", "1", "unpartitioned")
    manifest = {
        "id": ds.schema,
        "benchmark": "ssb",
        "scale_factor": "1",
        "layout": ssb.layout("unpartitioned").as_dict(),
        "catalog": "iceberg",
        "schema": ds.schema,
        "generator": ssb.generator,
        "loader": {"spec": "484", "version": "484"},
        "writer": "",
        "built_at": "2026-12-25T00:00:00Z",
        "tables": {t: {"rows": 10, "data_files": 1, "data_bytes": 100, "snapshot_id": 1} for t in ssb.tables},
    }
    p = dataset.manifest_path(ds)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest))
    return ds


def test_end_to_end_run_load_sqlcheck_report_and_site_without_plugin(
    acme, bench_site_packages, tmp_path, monkeypatch,
):
    # 1. Install acme-benchmarks plugin
    monkeypatch.syspath_prepend(str(bench_site_packages))
    benchmarks.clear_cache()
    ds = _setup_ssb_manifest(tmp_path, monkeypatch)

    # 2. check-sql uses ssb's schema.yaml and ssb_empty schema
    created: list[str] = []

    class FakeTrinoSession:
        def execute(self, sql):
            created.append(sql)
            return type("R", (), {"rows": []})()

        def close(self):
            pass

    class FakeTrinoRunning:
        def session(self, schema, props, user=None):
            return FakeTrinoSession()

        def stop(self):
            pass

    class FakeTrino:
        name = "trino"
        sql_dialect = "trino"
        capabilities = frozenset({"explain"})

        def resolve(self, spec):
            return type("T", (), {"spec": spec, "version": "484", "source": {}})()

        def start(self, *a, **kw):
            return FakeTrinoRunning()

    monkeypatch.setattr(sqlcheck, "get_engine", lambda n: FakeTrino() if n == "trino" else acme)
    checked = sqlcheck.check("acme-dash", "1.0", engine_name="acme")
    assert [r["query"] for r in checked] == ["d01", "d02"]
    assert all(r["status"] == "ok" for r in checked)
    assert any("CREATE SCHEMA IF NOT EXISTS iceberg.ssb_empty" in s for s in created)
    assert any("iceberg.ssb_empty.lineorder" in s for s in created)

    # 3. runner.run_benchmark reuses the ssb_sf1_unpartitioned manifest
    cfg = runconfig.from_dict({
        "name": "acme-dash comparison",
        "benchmark": "acme-dash",
        "scale_factor": "1",
        "warmup": 0,
        "repetitions": 1,
        "rounds": 1,
        "targets": [{"name": "acme-1", "engine": "acme", "source": "1.0"}],
    })
    run_out = runner.run_benchmark(cfg, tmp_path / "runs")
    run_data = json.loads(run_out.read_text())
    assert run_data["dataset"]["schema"] == ds.schema
    assert run_data["benchmark"]["name"] == "acme-dash"
    assert run_data["benchmark"]["title"] == "Acme SSB Dashboards"
    assert run_data["benchmark"]["dataset"] == "ssb"
    assert run_data["benchmark"]["plugin"] is True
    assert "d01" in run_data["benchmark"]["descriptions"]
    assert "d02" in run_data["benchmark"]["descriptions"]
    assert run_data["benchmark"]["disclaimer"]
    assert {q["query"] for q in run_data["queries"]} == {"d01", "d02"}
    assert all(q["status"] == "ok" for q in run_data["queries"])

    # 4. load.run_load also works with the plugin benchmark
    load_out = load.run_load({
        "name": "acme-dash load",
        "benchmark": "acme-dash",
        "scale_factor": "1",
        "rounds": 1,
        "targets": [{"name": "acme-1", "engine": "acme", "source": "1.0"}],
        "load": {"users": [1], "duration": "1s", "ramp": "0s", "warmup": 0},
    }, tmp_path / "load-runs")
    load_data = json.loads(load_out.read_text())
    assert load_data["benchmark"]["name"] == "acme-dash"
    assert load_data["benchmark"]["title"] == "Acme SSB Dashboards"

    # 5. Publish both runs to a private results folder
    results_dir = tmp_path / "private-results"
    results_dir.mkdir()
    private_publish.check_shown([run_out.parent, load_out.parent], tmp_path / "trial")
    private_publish.add_run(run_out.parent, results_dir)
    private_publish.add_run(load_out.parent, results_dir)

    # 6. UNINSTALL the benchmark plugin (remove from sys.path & clear caches)
    sys.path = [p for p in sys.path if p != str(bench_site_packages)]
    for name in [n for n in sys.modules if n.startswith("acme_benchmarks")]:
        del sys.modules[name]
    benchmarks.clear_cache()
    assert "acme-dash" not in benchmarks.available()

    # 7. Report renders titles, disclaimer, and query descriptions WITHOUT the plugin installed
    a = report.analyze(run_data)
    md = report.markdown(run_data, a)
    assert "Acme SSB Dashboards" in md
    assert "Private example dashboard queries on the SSB tables" in md
    pl = report.payload(run_data, a)
    by_q = {q["q"]: q for q in pl["queries"]}
    assert by_q["d01"]["about"] == "Revenue and order count by customer region and year (1994-1996)."
    assert by_q["d02"]["about"] == "Top 10 part brands by net profit in 1995."
    html = report.html_report(run_data, a)
    assert "Acme SSB Dashboards" in html

    # 8. Site builds WITHOUT the plugin installed and carries titles, descriptions, tags, disclaimer, and SQL
    site_out = tmp_path / "site"
    site.build_data(results_dir, site_out, links=False)
    meta = json.loads((site_out / "data" / "meta.json").read_text())
    assert "acme-dash" in meta["benchmarks"]
    bm = meta["benchmarks"]["acme-dash"]
    assert bm["title"] == "Acme SSB Dashboards"
    assert "Private example dashboard queries" in bm["disclaimer"]
    assert bm["queries"]["d01"]["about"] == "Revenue and order count by customer region and year (1994-1996)."
    assert bm["queries"]["d02"]["about"] == "Top 10 part brands by net profit in 1995."
    assert "join" in bm["queries"]["d01"]["tags"]
    sql_json = json.loads((site_out / "data" / "benchmarks" / "acme-dash" / "sql.json").read_text())
    assert set(sql_json) == {"d01", "d02"}
    runs_json = json.loads((site_out / "data" / "runs.json").read_text())
    assert len(runs_json) == 2
    assert all(r["benchmark"] == "Acme SSB Dashboards" for r in runs_json)


def test_public_site_build_does_not_leak_installed_plugin_with_no_runs(acme_dash, tmp_path):
    empty_results = tmp_path / "empty-results"
    empty_results.mkdir()
    site_out = tmp_path / "public-site"
    site.build_data(empty_results, site_out)
    meta = json.loads((site_out / "data" / "meta.json").read_text())
    assert "acme-dash" not in meta["benchmarks"]
    assert set(benchmarks.builtin()) <= set(meta["benchmarks"])
    assert not (site_out / "data" / "benchmarks" / "acme-dash").exists()


# ---------------------------------------------------------------- review regressions (P1-1..P2-2)


def _fake_ep(name: str, path: Path):
    class FakeEP:
        def __init__(self):
            self.name = name
            self.value = f"fake:{name}"
            self.group = benchmarks.GROUP
            self.dist = None

        def load(self):
            return path

    return FakeEP()


def test_malformed_plugin_yaml_and_empty_descriptions_do_not_crash(tmp_path, monkeypatch):
    bad_layouts = tmp_path / "bad-layouts"
    bad_tags = tmp_path / "bad-tags"
    empty_desc = tmp_path / "empty-desc"
    for d in (bad_layouts, bad_tags, empty_desc):
        d.mkdir()
    (bad_layouts / "benchmark.yaml").write_text(
        "name: bad-layouts\ntitle: Bad\ntables: [t]\nscale_factors: [1]\ndefault_layout: u\n"
        "layouts: [unpartitioned]\nqueries: [q1]\n"
    )
    (bad_tags / "benchmark.yaml").write_text(
        "name: bad-tags\ntitle: Bad\ndataset: ssb\nqueries: [q1]\ntags: [a, b]\n"
    )
    (empty_desc / "benchmark.yaml").write_text(
        "name: empty-desc\ntitle: Empty Desc\ndataset: ssb\nqueries: [q1]\n"
    )
    (empty_desc / "queries" / "any").mkdir(parents=True)
    (empty_desc / "queries" / "any" / "q1.sql").write_text("SELECT 1\n")
    (empty_desc / "descriptions.yaml").write_text("# comment only\n")

    eps = [_fake_ep("bad-layouts", bad_layouts), _fake_ep("bad-tags", bad_tags), _fake_ep("empty-desc", empty_desc)]
    monkeypatch.setattr(benchmarks, "_plugins", lambda name=None: [e for e in eps if not name or e.name == name])
    benchmarks.clear_cache()

    with pytest.raises(ValueError, match="must be a mapping"):
        benchmarks.load("bad-layouts")
    with pytest.raises(ValueError, match="must map query ids"):
        benchmarks.load("bad-tags")

    avail = benchmarks.available()
    assert "empty-desc" in avail
    assert "bad-layouts" not in avail and "bad-tags" not in avail

    by_name = {row["name"]: row for row in benchmarks.listing()}
    assert by_name["bad-layouts"]["error"] and by_name["bad-tags"]["error"]
    assert by_name["empty-desc"]["error"] is None

    b = benchmarks.load("empty-desc")
    assert b.descriptions() == {}
    meta = benchmarks.result_metadata(b, "1", ["unpartitioned"], ["q1"])
    assert meta["title"] == "Empty Desc" and "descriptions" not in meta


def test_plugin_path_traversal_is_rejected(tmp_path, monkeypatch):
    bad_q = tmp_path / "bad-q"
    bad_ac = tmp_path / "bad-ac"
    bad_stg = tmp_path / "bad-stg"
    sym_q = tmp_path / "sym-q"
    for d in (bad_q, bad_ac, bad_stg, sym_q):
        d.mkdir()
    (bad_q / "benchmark.yaml").write_text("name: bad-q\ntitle: Q\ndataset: ssb\nqueries: ['../../../secret']\n")
    (bad_ac / "benchmark.yaml").write_text(
        "name: bad-ac\ntitle: AC\ndataset: ssb\nqueries: [q1]\n"
        "access_control:\n  opa:\n    policy: '../../secret.rego'\n"
    )
    (bad_stg / "benchmark.yaml").write_text(
        "name: bad-stg\ntitle: S\ntables: [t]\nscale_factors: [1]\ndefault_layout: u\n"
        "layouts: {u: {validated: true}}\nqueries: [q1]\nstaging: {ddl: '/etc/passwd', select: 's.sql'}\n"
    )
    outside = tmp_path / "outside.sql"
    outside.write_text("SELECT 1\n")
    (sym_q / "benchmark.yaml").write_text("name: sym-q\ntitle: Sym\ndataset: ssb\nqueries: [q1]\n")
    (sym_q / "queries" / "any").mkdir(parents=True)
    (sym_q / "queries" / "any" / "q1.sql").symlink_to(outside)

    eps = [_fake_ep("bad-q", bad_q), _fake_ep("bad-ac", bad_ac), _fake_ep("bad-stg", bad_stg), _fake_ep("sym-q", sym_q)]
    monkeypatch.setattr(benchmarks, "_plugins", lambda name=None: [e for e in eps if not name or e.name == name])
    benchmarks.clear_cache()

    with pytest.raises(ValueError, match="invalid query id"):
        benchmarks.load("bad-q")
    with pytest.raises(ValueError, match="escapes the benchmark directory"):
        benchmarks.load("bad-ac")
    with pytest.raises(ValueError, match="must be relative"):
        benchmarks.load("bad-stg")
    with pytest.raises(ValueError, match="escapes the benchmark directory"):
        benchmarks.load("sym-q").query("q1", "1")


def test_dataset_reuse_rejects_custom_layouts_generator_and_staging(tmp_path, monkeypatch):
    custom_lay = tmp_path / "custom-lay"
    custom_gen = tmp_path / "custom-gen"
    custom_stg = tmp_path / "custom-stg"
    pick_lay = tmp_path / "pick-lay"
    subset_lay = tmp_path / "subset-lay"
    for d in (custom_lay, custom_gen, custom_stg, pick_lay, subset_lay):
        d.mkdir()
    (custom_lay / "benchmark.yaml").write_text(
        "name: custom-lay\ntitle: L\ndataset: ssb\nqueries: [q1]\n"
        "layouts:\n  unpartitioned: {validated: false, basis: custom, tables: {}}\n"
    )
    (custom_gen / "benchmark.yaml").write_text(
        "name: custom-gen\ntitle: G\ndataset: ssb\nqueries: [q1]\ngenerator: {tool: download}\n"
    )
    (custom_stg / "benchmark.yaml").write_text(
        "name: custom-stg\ntitle: S\ndataset: ssb\nqueries: [q1]\nstaging: {ddl: a.sql, select: b.sql}\n"
    )
    (pick_lay / "benchmark.yaml").write_text(
        "name: pick-lay\ntitle: Pick\ndataset: ssb\ndefault_layout: date-partitioned\nqueries: [q1]\n"
    )
    (subset_lay / "benchmark.yaml").write_text(
        "name: subset-lay\ntitle: Subset\ndataset: ssb\nlayouts: [date-partitioned]\nqueries: [q1]\n"
    )

    eps = [
        _fake_ep("custom-lay", custom_lay), _fake_ep("custom-gen", custom_gen),
        _fake_ep("custom-stg", custom_stg), _fake_ep("pick-lay", pick_lay),
        _fake_ep("subset-lay", subset_lay),
    ]
    monkeypatch.setattr(benchmarks, "_plugins", lambda name=None: [e for e in eps if not name or e.name == name])
    benchmarks.clear_cache()

    with pytest.raises(ValueError, match="cannot define custom 'layouts'"):
        benchmarks.load("custom-lay")
    with pytest.raises(ValueError, match="cannot define 'generator'"):
        benchmarks.load("custom-gen")
    with pytest.raises(ValueError, match="cannot define 'staging'"):
        benchmarks.load("custom-stg")

    b_pick = benchmarks.load("pick-lay")
    assert b_pick.default_layout == "date-partitioned"
    assert b_pick.layouts == benchmarks.load("ssb").layouts

    b_sub = benchmarks.load("subset-lay")
    assert list(b_sub.layouts) == ["date-partitioned"]
    assert b_sub.default_layout == "date-partitioned"


def test_override_validation_errors_do_not_leak_host_path(acme_dash, tmp_path, monkeypatch):
    root = tmp_path / "acme-dash"
    ov = root / "overrides" / "duckdb"
    ov.mkdir(parents=True)
    (root / "queries" / "any").mkdir(parents=True)
    (root / "queries" / "any" / "d01.sql").write_text("SELECT 1\n")
    (root / "benchmark.yaml").write_text((acme_dash.dir / "benchmark.yaml").read_text())
    monkeypatch.setattr(benchmarks, "_plugin_dir", lambda name: (root, "test 0.1"))
    benchmarks.clear_cache()

    (ov / "d01.sql").write_text("SELECT 1\n")
    with pytest.raises(ValueError, match=r"override acme-dash/overrides/duckdb/d01\.sql must state") as exc1:
        benchmarks.load("acme-dash").query("d01", "1", "duckdb")
    assert str(tmp_path) not in str(exc1.value)

    (ov / "d01.sql").write_text("-- not supported: nope\nSELECT 1\n")
    with pytest.raises(ValueError, match=r"override acme-dash/overrides/duckdb/d01\.sql says `not supported`") as exc2:
        benchmarks.load("acme-dash").query("d01", "1", "duckdb")
    assert str(tmp_path) not in str(exc2.value)


@pytest.mark.parametrize("payload", [
    {"run_id": "r1"},
    {"run_id": "r1", "benchmark": {}},
    {"run_id": "r1", "benchmark": {"name": ""}},
    {"run_id": "r1", "benchmark": {"name": "tpch", "plugin": True}},
])
def test_public_publish_fails_closed_on_missing_or_plugin_marked_benchmark(tmp_path, payload):
    run_dir = tmp_path / "run1"
    run_dir.mkdir()
    (run_dir / "result.json").write_text(json.dumps(payload))
    repo = tmp_path / "public-repo"
    repo.mkdir()
    with pytest.raises(ValueError, match="not built in"):
        publishing.publish_run(run_dir, repo, unlisted=False)
    assert not (repo / "runs").exists()

