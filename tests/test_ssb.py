"""The star schema derived from TPC-H tables (ssbgen.py), and when raw data is generated again."""

import dataclasses
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ldbench import benchmarks, dataset, site, ssbgen

BENCH = benchmarks.load("ssb")
SF = "0.01"   # 300 customers, 20 suppliers, 2,000 parts
# FF of lineorder in table 3.1 of the paper
PAPER = {"q11": 1/7 * .5 * 3/11, "q12": 1/84 * .2 * 3/11, "q13": 1/364 * .1 * 3/11,
         "q21": 1/125, "q22": 1/625, "q23": 1/5000,
         "q31": 6/175, "q32": 6/4375, "q33": 6/109375, "q34": 1/1312500,
         "q41": 2/125, "q42": 4/875, "q43": 2/21875}


def tpch(out: Path, orders: int = 3000) -> None:
    """Small tables like those of tpcgen-cli, as out/<table>.parquet."""
    rng = np.random.default_rng(7)
    money = pa.decimal128(15, 2)

    def cents(values):
        return pa.array([Decimal(int(v)) / 100 for v in values], money)

    def write(name, **columns):
        pq.write_table(pa.table(columns), out / f"{name}.parquet", row_group_size=700)

    write("region", r_regionkey=[0, 1], r_name=["AFRICA", "EUROPE"])
    write("nation", n_nationkey=[1, 0], n_name=["UNITED KINGDOM", "KENYA"], n_regionkey=[1, 0])
    for name, p, n in (("customer", "c", 1500), ("supplier", "s", 100)):
        write(name, **{f"{p}_{name[:4]}key": np.arange(1, n + 1), f"{p}_name": [f"{name} {i}" for i in range(n)],
                       f"{p}_address": ["x" * (i % 40 + 1) for i in range(n)], f"{p}_nationkey": np.arange(n) % 2,
                       f"{p}_phone": ["11-1"] * n}, **({"c_mktsegment": ["BUILDING"] * n} if p == "c" else {}))
    write("part", p_partkey=np.arange(1, 2001), p_name=["red green blue pink tan"] * 2000,
          p_brand=[f"Brand#{i % 5 + 1}{i // 5 % 5 + 1}" for i in range(2000)], p_type=["TIN"] * 2000,
          p_size=pa.array([1] * 2000, pa.int32()), p_container=["BOX"] * 2000)
    keys = np.arange(orders) // 8 * 32 + np.arange(orders) % 8 + 1   # sparse, like TPC-H's
    days = rng.integers(0, 2406, orders)
    write("orders", o_orderkey=keys, o_custkey=rng.integers(1, 1501, orders),
          o_orderdate=[date(1992, 1, 1) + timedelta(int(d)) for d in days],
          o_orderpriority=pa.array(["1-URGENT", "5-LOW"] * (orders // 2), pa.string_view()),
          o_shippriority=pa.array([0] * orders, pa.int32()), o_totalprice=cents(rng.integers(1, 10**7, orders)))
    lines = rng.integers(1, 8, orders)
    n, quantity = lines.sum(), rng.integers(1, 51, lines.sum())
    write("lineitem", l_orderkey=np.repeat(keys, lines),
          l_linenumber=pa.array(np.concatenate([np.arange(1, k + 1) for k in lines]), pa.int32()),
          l_partkey=rng.integers(1, 2001, n), l_suppkey=rng.integers(1, 101, n), l_quantity=cents(quantity * 100),
          l_extendedprice=cents(quantity * rng.integers(90_000, 200_000, n)), l_discount=cents(rng.integers(0, 11, n)),
          l_tax=cents(rng.integers(0, 9, n)), l_shipmode=["AIR"] * n,
          l_commitdate=[date(1992, 1, 1) + timedelta(int(d) + 60) for d in np.repeat(days, lines)])


@pytest.fixture
def tpcgen(monkeypatch):
    """dataset.generate() with small tables instead of tpcgen-cli; returns the list of its calls."""
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        tpch(Path(cmd[cmd.index("-o") + 1]))

    monkeypatch.setattr(dataset, "ensure_tool",
                        lambda tool, version, from_dir=None: Path("/fake/site/bin") / tool)
    monkeypatch.setattr(dataset, "run", run)
    return calls


def _sql(out: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for d in out.iterdir():
        if d.is_dir():
            con.execute(f"CREATE VIEW {d.name} AS FROM '{d}/*.parquet'")
    return con


@pytest.fixture(scope="module")
def sf1(tmp_path_factory):
    """The real tables at scale factor 1."""
    return _sql(dataset.generate(BENCH, "1", tmp_path_factory.mktemp("sf1")))


def test_lineorder_is_the_join_of_lineitem_and_orders(tpcgen, tmp_path, monkeypatch):
    monkeypatch.setattr(ssbgen, "BATCH", 500)   # orders and row groups end in other places than batches
    out = dataset.generate(BENCH, SF, tmp_path / "raw")
    assert sorted(d.name for d in out.iterdir() if d.is_dir()) == sorted(BENCH.tables)
    raw = tmp_path / "tpch"
    raw.mkdir()
    tpch(raw)
    con = _sql(out)
    expected = con.execute(f"""
        SELECT l_orderkey, l_linenumber, (o_custkey - 1) % 300 + 1, l_partkey, (l_suppkey - 1) % 20 + 1,
            strftime(o_orderdate, '%Y%m%d')::int, o_orderpriority, o_shippriority::varchar, l_quantity::int,
            (l_extendedprice * 100)::int, (o_totalprice * 100)::int, (l_discount * 100)::int,
            floor(l_extendedprice * (100 - l_discount * 100))::int,
            (l_extendedprice * 100)::int // l_quantity::int * 6 // 10, (l_tax * 100)::int, strftime(l_commitdate, '%Y%m%d')::int, l_shipmode
        FROM '{raw}/lineitem.parquet' JOIN '{raw}/orders.parquet' ON l_orderkey = o_orderkey ORDER BY 1, 2""").fetchall()
    assert len(expected) > 10_000 and con.execute("FROM lineorder").fetchall() == expected


def test_dimensions(tpcgen, tmp_path):
    con = _sql(dataset.generate(BENCH, SF, tmp_path / "raw"))
    for table, n in {"customer": 300, "supplier": 20, "part": 2000, "date": 2557}.items():
        key = {"customer": "c_custkey", "supplier": "s_suppkey", "part": "p_partkey", "date": "d_datekey"}[table]
        assert con.execute(f"SELECT count(*), count(DISTINCT {key}) FROM {table}").fetchone() == (n, n)
        assert [(c, t) for c, t, *_ in con.execute(f"DESCRIBE {table}").fetchall()] == [
            (c, t.upper()) for c, t in ssbgen.TABLES[table]]
    cities = {c for c, in con.execute("SELECT DISTINCT c_city FROM customer").fetchall()}
    assert cities == {f"{n}{i}" for n in ("UNITED KI", "KENYA    ") for i in range(10)}
    assert con.execute("SELECT DISTINCT c_nation, c_region FROM customer ORDER BY 1").fetchall() == [
        ("KENYA", "AFRICA"), ("UNITED KINGDOM", "EUROPE")]
    assert con.execute("SELECT max(length(c_address)) FROM customer").fetchone() == (25,)
    assert con.execute("""SELECT count(DISTINCT p_mfgr), count(DISTINCT p_category), max(p_color), max(p_name),
        bool_and(regexp_full_match(p_brand1, p_category || '([1-9]|[123][0-9]|40)') AND p_category[:6] = p_mfgr)
        FROM part""").fetchone() == (5, 25, "red", "green blue", True)
    assert con.execute("FROM date WHERE d_datekey = 19940212").fetchall() == [
        (19940212, "February 12, 1994", "Saturday", "February", 1994, 199402, "Feb1994", 7, 12, 43, 2, 7, "Winter",
         True, False, False, False)]
    assert con.execute("FROM date WHERE d_datekey IN (19931231, 19940213, 19940704) ORDER BY 1").fetchall() == [
        (19931231, "December 31, 1993", "Friday", "December", 1993, 199312, "Dec1993", 6, 31, 365, 12, 53, "Christmas",
         False, True, False, True),
        (19940213, "February 13, 1994", "Sunday", "February", 1994, 199402, "Feb1994", 1, 13, 44, 2, 7, "Winter",
         False, False, False, False),
        (19940704, "July 4, 1994", "Monday", "July", 1994, 199407, "Jul1994", 2, 4, 185, 7, 27, "Summer",
         False, False, True, True)]
    # 7 years: 84 months, 3 holidays a year, 365 whole weeks and Wednesday and Thursday
    assert con.execute("""SELECT count(*) FILTER (d_lastdayinmonthfl), count(*) FILTER (d_holidayfl),
        count(*) FILTER (d_weekdayfl), count(*) FILTER (d_lastdayinweekfl), max(d_weeknuminyear)
        FROM date""").fetchone() == (84, 21, 365 * 5 + 2, 365, 53)
    assert con.execute("SELECT DISTINCT d_datekey % 10000 FROM date WHERE d_holidayfl ORDER BY 1").fetchall() == [
        (101,), (704,), (1225,)]


def test_table_sizes_of_the_paper():
    assert ssbgen.sizes(1) == {"customer": 30_000, "supplier": 2_000, "part": 200_000}
    assert ssbgen.sizes(10) == {"customer": 300_000, "supplier": 20_000, "part": 800_000}
    assert ssbgen.sizes(100) == {"customer": 3_000_000, "supplier": 200_000, "part": 1_400_000}


@pytest.mark.parametrize("table, key", [("lineitem", "l_orderkey"), ("orders", "o_orderkey")])
def test_tables_in_another_order_are_refused(table, key, tmp_path):
    tpch(tmp_path)
    for f in list(tmp_path.glob("*.parquet")):
        (tmp_path / f.stem).mkdir()
        f.rename(tmp_path / f.stem / f.name)
    f = tmp_path / table / f"{table}.parquet"
    t = pq.read_table(f)
    pq.write_table(pa.concat_tables([t.slice(100), t.slice(0, 100)]), f)
    with pytest.raises(RuntimeError, match=f"{table} is not ordered by {key}"):
        ssbgen.generate(tmp_path, SF, {"seed": 1})


def test_two_builds_are_the_same_and_another_generator_generates_again(tpcgen, tmp_path):
    def content(out):
        return {t: (out / t / f"{t}.parquet").read_bytes() for t in BENCH.tables}

    a, b = (dataset.generate(BENCH, SF, tmp_path / x) for x in "ab")
    first = content(a)
    assert first == content(b) and len(tpcgen) == 2
    dataset.generate(BENCH, SF, a)
    assert len(tpcgen) == 2   # reused

    star = {**BENCH.generator["star"], "seed": 1}
    changed = dataclasses.replace(BENCH, generator={**BENCH.generator, "star": star})
    dataset.generate(changed, SF, a)
    differ = {t for t, data in content(a).items() if data != first[t]}
    assert len(tpcgen) == 3 and differ == {"customer", "supplier", "part"}   # what is random
    (a / "generator.json").unlink()   # an interrupted build
    dataset.generate(changed, SF, a)
    assert len(tpcgen) == 4

    ds, layout = dataset.DatasetId("ssb", "1", "unpartitioned"), BENCH.layout("unpartitioned")
    manifest = {"generator": BENCH.generator, "layout": layout.as_dict()}
    assert dataset._differs(manifest, ds, BENCH, layout) is None
    assert "generator definition" in dataset._differs(manifest, ds, changed, layout)


def test_storage_files_of_another_generator_are_not_reused(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(dataset.stack, "STACK", dataclasses.replace(dataset.stack.STACK, shared=False))

    def prefix(bench):
        monkeypatch.setattr(benchmarks, "load", lambda name: bench)
        with dataset._raw_prefix("ssb", "1", False) as p:
            return p

    changed = {**BENCH.generator, "star": {**BENCH.generator["star"], "version": 2}}
    first = prefix(BENCH)
    assert re.fullmatch(r"raw/ssb/sf1/[0-9a-f]{12}", first) and prefix(BENCH) == first
    assert prefix(dataclasses.replace(BENCH, generator=changed)) != first


def test_old_raw_data_is_deleted_but_not_its_directory(tpcgen, tmp_path, caplog):
    real, link = tmp_path / "disk", tmp_path / "sf1"
    (real / "lineitem").mkdir(parents=True, mode=0o700)
    real.chmod(0o700)
    (real / "lineitem" / "half.parquet").write_text("x")
    link.symlink_to(real)
    dataset.generate(BENCH, SF, link)
    assert "deleting the raw data in" in caplog.text and link.is_symlink()
    assert real.stat().st_mode & 0o777 == 0o700 and not (real / "lineitem").exists() and (real / "part").is_dir()


def test_raw_data_left_by_an_interrupted_deletion_is_not_reused(tpcgen, tmp_path, monkeypatch):
    raw = dataset.generate(BENCH, SF, tmp_path / "raw")
    rmtree, deleted = shutil.rmtree, []

    def interrupted(path):
        if len(deleted) == 2:
            raise KeyboardInterrupt
        rmtree(path)
        deleted.append(path)

    # the marker last, as a directory may list it
    listed = sorted(raw.iterdir(), key=lambda p: p.name == "generator.json")
    with monkeypatch.context() as m:
        m.setattr(dataset.shutil, "rmtree", interrupted)
        m.setattr(type(raw), "iterdir", lambda self: iter(listed))
        with pytest.raises(KeyboardInterrupt):
            dataset._clear(raw)
    assert any(raw.iterdir()) and len(tpcgen) == 1
    dataset.generate(BENCH, SF, raw)
    assert len(tpcgen) == 2 and all((raw / t).is_dir() for t in BENCH.tables)


CANCELLED = """
import logging
from concurrent.futures import ThreadPoolExecutor
from ldbench import cli, dataset
logging.basicConfig(level="INFO")
dataset._build = lambda *a, **kw: print("STARTED", flush=True)
with ThreadPoolExecutor() as pool, cli._cancellable(pool):
    pool.submit(dataset.build_many, "ssb", "1", ["unpartitioned"]).result()
"""


def test_a_cancelled_run_does_not_wait_for_another_build(tmp_path):
    log = tmp_path / "log"
    with dataset._raw_data_lock(tmp_path / "data" / "ssb" / "sf1.build"), open(log, "w") as f:
        run = subprocess.Popen([sys.executable, "-c", CANCELLED], stdout=f, stderr=f,
                               env={**os.environ, "LDBENCH_HOME": str(tmp_path)})
        try:
            deadline = time.monotonic() + 30
            while "waiting for another build" not in log.read_text() and time.monotonic() < deadline:
                time.sleep(0.05)
            run.send_signal(signal.SIGINT)
            assert run.wait(10) != 0   # while the other build goes on
        finally:
            run.kill()
            run.wait()
    assert "waiting for another build" in log.read_text() and "STARTED" not in log.read_text()


@pytest.mark.parametrize("using", ["the local files", "a stack of one user"])
def test_two_builds_do_not_use_the_same_raw_data_at_once(using, monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(dataset.stack, "STACK", dataclasses.replace(dataset.stack.STACK, shared=False))
    order, started = [], threading.Event()

    def lock():
        return dataset._raw_data_lock(tmp_path / "sf1") if using == "the local files" else (
            dataset._raw_prefix("ssb", "1", False))

    def other():
        started.set()
        with lock():
            order.append("second")

    t = threading.Thread(target=other)
    with lock():
        t.start()
        started.wait()
        t.join(0.3)
        order.append("first")
    t.join(5)
    assert order == ["first", "second"]


@pytest.mark.skipif(not os.environ.get("LDBENCH_TEST_SSB"), reason="generates TPC-H SF1; set LDBENCH_TEST_SSB=1")
def test_queries_read_the_share_of_lineorder_that_the_paper_says(sf1):
    total = sf1.execute("SELECT count(*) FROM lineorder").fetchone()[0]
    assert total == 6_001_215
    for q, factor in PAPER.items():
        body = re.search(r"^from .*?(?=^group by|;)", BENCH.query(q, "1").canonical_sql,
                         re.DOTALL | re.MULTILINE)[0]
        rows = sf1.execute(f"SELECT count(*) {body}").fetchone()[0]
        said, paper = (int(n.replace(",", "")) for n in re.search(r"([\d,]+) rows of .*: ([\d,]+)\)",
                                                                  BENCH.descriptions()[q]).groups())
        assert rows == said and math.isclose(paper, factor * 6e6, rel_tol=0.1), q
        # orders end in August 1998, so 1998 is short; Q3.4 has too few rows to say more than "a handful"
        assert 0.75 < rows / total / factor < 1.25 or q == "q34" and 0 < rows < 20, (q, rows / total / factor)


def test_the_site_links_the_paper_and_says_that_the_data_is_derived():
    ssb = site._build_meta()["benchmarks"]["ssb"]
    assert ssb["spec"] == "https://www.cs.umb.edu/~poneil/StarSchemaB.PDF"
    assert "derived" in ssb["title"] and "derived" in ssb["intro"] and "not comparable" in ssb["disclaimer"]
    assert all(q["about"] for q in ssb["queries"].values()) and len(ssb["queries"]) == 13


UK = ("UNITED KI1", "UNITED KI5")
# The queries again, from the paper's text and without SQL: which rows of the date, customer, supplier and part tables
# and which discounts and quantities they read, and the columns of the groups.
FLIGHTS = {
    "q11": {"d": lambda d: d["d_year"] == 1993, "discount": (1, 3), "quantity": (1, 24)},
    "q12": {"d": lambda d: d["d_yearmonthnum"] == 199401, "discount": (4, 6), "quantity": (26, 35)},
    "q13": {"d": lambda d: (d["d_year"], d["d_weeknuminyear"]) == (1994, 6), "discount": (5, 7), "quantity": (36, 40)},
    "q21": {"p": lambda p: p["p_category"] == "MFGR#12", "s": lambda s: s["s_region"] == "AMERICA"},
    "q22": {"p": lambda p: p["p_brand1"] in {f"MFGR#22{i}" for i in range(21, 29)},
            "s": lambda s: s["s_region"] == "ASIA"},
    "q23": {"p": lambda p: p["p_brand1"] == "MFGR#2339", "s": lambda s: s["s_region"] == "EUROPE"},
    "q31": {"c": lambda c: c["c_region"] == "ASIA", "s": lambda s: s["s_region"] == "ASIA",
            "d": lambda d: d["d_year"] < 1998, "by": ("c_nation", "s_nation")},
    "q32": {"c": lambda c: c["c_nation"] == "UNITED STATES", "s": lambda s: s["s_nation"] == "UNITED STATES",
            "d": lambda d: d["d_year"] < 1998, "by": ("c_city", "s_city")},
    "q33": {"c": lambda c: c["c_city"] in UK, "s": lambda s: s["s_city"] in UK, "d": lambda d: d["d_year"] < 1998,
            "by": ("c_city", "s_city")},
    "q34": {"c": lambda c: c["c_city"] in UK, "s": lambda s: s["s_city"] in UK,
            "d": lambda d: d["d_yearmonth"] == "Dec1997", "by": ("c_city", "s_city")},
    "q41": {"c": lambda c: c["c_region"] == "AMERICA", "s": lambda s: s["s_region"] == "AMERICA",
            "p": lambda p: p["p_mfgr"] in ("MFGR#1", "MFGR#2"), "by": ("d_year", "c_nation")},
    "q42": {"c": lambda c: c["c_region"] == "AMERICA", "s": lambda s: s["s_region"] == "AMERICA",
            "p": lambda p: p["p_mfgr"] in ("MFGR#1", "MFGR#2"), "d": lambda d: d["d_year"] > 1996,
            "by": ("d_year", "s_nation", "p_category")},
    "q43": {"c": lambda c: c["c_region"] == "AMERICA", "s": lambda s: s["s_nation"] == "UNITED STATES",
            "p": lambda p: p["p_category"] == "MFGR#14", "d": lambda d: d["d_year"] > 1996,
            "by": ("d_year", "s_city", "p_brand1")},
}


def _answer(q, lines, dimensions, discount=(0, 10), quantity=(1, 50), by=(), **keep):
    """Rows of a query in their order, computed without SQL."""
    chosen = (lines["lo_discount"] >= discount[0]) & (lines["lo_discount"] <= discount[1])
    chosen &= (lines["lo_quantity"] >= quantity[0]) & (lines["lo_quantity"] <= quantity[1])
    for d, wanted in keep.items():
        key, rows = dimensions[d]
        chosen &= np.isin(lines[key], [k for k, row in rows.items() if wanted(row)])
    part = {c: values[chosen].tolist() for c, values in lines.items()}
    groups = {}
    for i in range(len(part["lo_revenue"])):
        row = {c: v for key, rows in dimensions.values() for c, v in rows[part[key][i]].items()}
        value = {"1": part["lo_extendedprice"][i] * part["lo_discount"][i],
                 "4": part["lo_revenue"][i] - part["lo_supplycost"][i]}.get(q[1], part["lo_revenue"][i])
        key = tuple(row[c] for c in {"1": (), "2": ("d_year", "p_brand1"), "3": (*by, "d_year"), "4": by}[q[1]])
        groups[key] = groups.get(key, 0) + value
    if q[1] == "2":     # sum first
        return [(v, *k) for k, v in sorted(groups.items())]
    if q[1] == "3":     # year, then the highest revenue
        return [(*k, v) for k, v in sorted(groups.items(), key=lambda g: (g[0][2], -g[1], g[0]))]
    return [(*k, v) for k, v in sorted(groups.items())]


@pytest.mark.skipif(not os.environ.get("LDBENCH_TEST_SSB"), reason="generates TPC-H SF1; set LDBENCH_TEST_SSB=1")
def test_answers_are_those_of_a_calculation_without_sql(sf1):
    lines = sf1.execute("""SELECT lo_orderdate, lo_custkey, lo_suppkey, lo_partkey, lo_discount, lo_quantity,
        lo_extendedprice, lo_revenue, lo_supplycost FROM lineorder""").fetchnumpy()
    dimensions = {}
    for table, columns in {"date": "d_datekey, d_year, d_yearmonthnum, d_yearmonth, d_weeknuminyear",
                           "customer": "c_custkey, c_city, c_nation, c_region",
                           "supplier": "s_suppkey, s_city, s_nation, s_region",
                           "part": "p_partkey, p_mfgr, p_category, p_brand1"}.items():
        rows = [dict(zip(columns.split(", "), r, strict=True))
                for r in sf1.execute(f"SELECT {columns} FROM {table}").fetchall()]
        key = "lo_orderdate" if table == "date" else "lo_" + columns.split(",")[0][2:]
        dimensions[table[0]] = (key, {next(iter(r.values())): r for r in rows})
    assert list(FLIGHTS) == list(BENCH.queries)
    for q, spec in FLIGHTS.items():
        expected = _answer(q, lines, dimensions, **spec)
        assert expected and sf1.execute(BENCH.query(q, "1").statements[0]).fetchall() == expected, q
