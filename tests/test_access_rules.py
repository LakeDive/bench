"""The rules of the logistics benchmark in neutral form (rules.yaml), as OPA policy (trino.rego) and in the data."""

import os
import re
import shutil
import subprocess

import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
import yaml

from ldbench import benchmarks, engines, loggen, profiles, runconfig, runner, timeuse
from ldbench.engines.base import StatementResult

BENCH = benchmarks.load("logistics")
RULES = runconfig.access_settings(BENCH, "rules", "acme")["rules"]
REGO = BENCH.dir / "opa" / "trino.rego"


def sql_of(rule: dict, user: str) -> list[str]:
    """What the policy must answer for a row filter, in its two spellings."""
    if "column" in rule:
        return [f"{rule['column']} {rule['op']} '{rule['value']}'"]
    (column, key), = rule["keys"].items()
    schema = "iceberg.logistics_sf1"
    if rule.get("user_column"):
        return [(f"EXISTS (SELECT 1 FROM {schema}.{rule['lookup']} g WHERE g.{rule['user_column']} = '{user}' "
                f"AND g.{key} = {column})")]
    where = " AND ".join(f"m.{w['column']} {w['op']} " + (f"'{w['value']}'" if isinstance(w["value"], str)
                                                         else str(w["value"])) for w in rule["where"])
    return [f"EXISTS (SELECT 1 FROM {schema}.{rule['lookup']} m WHERE m.{key} = {column} AND {where})",
            f"{column} IN (SELECT m.{key} FROM {schema}.{rule['lookup']} m WHERE {where})"]


def test_rules_cover_the_users_and_tables_of_the_benchmark():
    assert RULES["tables"] == loggen.OPERATIONAL_TABLES
    assert set(RULES["users"]) == {q["user"] for q in BENCH.user_queries.values()}
    for user, r in RULES["users"].items():
        assert r and set(r) <= {"row_filter", "column_masks"}, user
        assert r.get("row_filter") is None or r["row_filter"] in RULES["row_filters"]
        assert r.get("column_masks") is None or r["column_masks"] in RULES["column_masks"]
    for rule in RULES["row_filters"].values():
        if "lookup" in rule:
            columns = {c for c, _ in loggen.TABLES[rule["lookup"]]}
            assert {*rule["keys"].values(), *(w["column"] for w in rule.get("where", []))} <= columns


def opa_eval(query: str, data: dict) -> list:
    opa = os.environ.get("LDBENCH_TEST_OPA") or shutil.which("opa")
    if not opa:
        pytest.skip("no opa binary (PATH or LDBENCH_TEST_OPA)")
    out = subprocess.run([opa, "eval", "--format", "json", "--stdin-input", "--data", str(REGO), query],
                         input=yaml.safe_dump(data), capture_output=True, text=True, check=True).stdout
    return yaml.safe_load(out)["result"][0]["expressions"][0]["value"]


@pytest.mark.parametrize("user", [*RULES["users"], "ldbench"])
def test_the_opa_policy_says_the_same(user):
    rules = RULES["users"].get(user, {})
    for table in (RULES["tables"][0], "gate_moves", "access_manifest", "access_grants", "wide_events", "meta_0001"):
        resource = {"catalogName": "iceberg", "schemaName": "logistics_sf1", "tableName": table}
        context = {"identity": {"user": user, "groups": []}}
        filters = opa_eval("data.trino.rowFilters", {"context": context, "action": {"resource": {"table": resource}}})
        name = rules.get("row_filter") if table in RULES["tables"] else None
        if name:
            assert len(filters) == 1 and filters[0]["expression"] in sql_of(RULES["row_filters"][name], user)
        else:
            assert filters == []
        columns = ["container_id", "amount", "invoice_id", "customer_ref"]
        masked = opa_eval("data.trino.batchColumnMasks", {"context": context, "action": {"filterResources": [
            {"column": {**resource, "columnName": c}} for c in columns]}})
        name = rules.get("column_masks") if table in RULES["tables"] else None
        assert {columns[m["index"]] for m in masked} == set(RULES["column_masks"][name] if name else ())


def test_every_user_name_is_in_the_policy():   # also without an opa binary
    assert set(RULES["users"]) <= set(re.findall(r'"(bench_\w+)"', REGO.read_text()))


def test_the_three_ways_to_write_a_rule_allow_the_same_rows(tmp_path):
    loggen.generate(tmp_path, "0.05", {"seed": 1})
    manifest = pq.read_table(tmp_path / "access_manifest").to_pylist()
    grants = pq.read_table(tmp_path / "access_grants")
    ops = {"=": lambda a, b: a == b, "<=": lambda a, b: a <= b}
    for user, twin in {"bench_grants": "bench_exists", "bench_grants_narrow": "bench_exists_narrow",
                       "bench_grants_wide": "bench_exists_wide", "bench_mask_grants": "bench_mask_exists"}.items():
        where = RULES["row_filters"][RULES["users"][twin]["row_filter"]]["where"]
        want = [r["manifest_container_id"] for r in manifest
                if all(ops[w["op"]](r[w["column"]], w["value"]) for w in where)]
        got = grants.filter(pc.equal(grants["grantee"], user))["granted_container_id"].to_pylist()
        assert got and got == want, user
    assert set(grants["grantee"].unique().to_pylist()) == {
        u for u, r in RULES["users"].items() if r.get("row_filter") == "grants"}


# ---------------------------------------------------------------- the profile `rules`
class Fake:
    name, capabilities = "acme", frozenset({"access_control"})


@pytest.fixture
def fake(monkeypatch):
    real = engines.get
    monkeypatch.setattr(runconfig, "get_engine", lambda n: Fake if n == "acme" else real(n))


def test_rules_give_trino_its_policy_and_other_engines_the_neutral_form(fake):
    trino, acme = (runconfig.access_settings(BENCH, "rules", e) for e in ("trino", "acme"))
    assert trino["name"] == "opa-batched" and trino["policy"].endswith("trino.rego")
    assert trino["trino"] == profiles.access_control("opa-batched")["trino"]
    assert acme["name"] == "rules" and acme["rules"]["users"]["bench_simple"] == {"row_filter": "active"}
    assert runconfig.access_settings(benchmarks.load("tpch"), "rules", "acme")["rules"] is None
    assert runconfig.access_settings(BENCH, None, "acme") is None


def test_one_run_compares_engines_with_and_without_rules(fake):
    cfg = runconfig.from_dict({
        "benchmark": "logistics", "queries": "portable",
        "targets": [{"name": "t", "source": "484"}, {"name": "a", "source": "x", "engine": "acme"}],
        "variants": [{"name": "open", "access_control": "none"}, {"name": "rules", "access_control": "rules"}]})
    assert {"i02", "j05", "j05_grants", "m05_mask_grants"} <= set(cfg.queries)
    assert not [q for q in cfg.queries if "exists" in q or q.endswith("_in")]


@pytest.mark.parametrize(("mode", "engines_", "why"), [
    ("opa-batched", ["trino", "acme"], r"engines \['trino'\], not \['acme'\]"),
    ("rules", ["trino", "duckdb"], r"capability access_control, not \['duckdb'\]")])
def test_engines_that_cannot_enforce_rules_are_refused(fake, mode, engines_, why):
    with pytest.raises(ValueError, match=why):
        runconfig.check_access_control([None, mode], engines_)


def test_requests_do_not_offer_it():
    assert not [n for n, p in profiles.clusters().items() if "rules" in (p.get("access_control") or [])]


def test_what_show_lists_is_part_of_the_result():
    """An engine whose access control lists too much or too little must not pass unnoticed."""
    class Session:
        def execute(self, sql, **kw):
            return StatementResult([("shipments",)], ["Table"], None, 1.0, {}, 1)

    clock = timeuse.TimeUse().next("c", 0, None, {})
    assert runner._execute_query(Session(), BENCH.query("i05", "1"), clock, "queries")[2] == [[("shipments",)]]
