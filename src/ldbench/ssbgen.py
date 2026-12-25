"""Tables of the Star Schema Benchmark (`ssb`), derived from the TPC-H tables of tpcgen-cli.

SSB (O'Neil, O'Neil, Chen: Star Schema Benchmark, revision 3, 2009) is TPC-H turned into a star. This module applies
the paper's transformation to TPC-H data instead of running the authors' generator, whose sources come without a
licence. So the tables have the paper's columns and sizes, but not the rows of the published generator.

* lineorder is lineitem joined with orders. Both files are ordered by order key, which is checked, so the join streams
  and needs the same memory at every scale factor. Money is a whole number of cents.
* SSB has fewer customers, suppliers and (from scale factor 2) parts than TPC-H. The dimensions are the first rows of
  the TPC-H tables and the keys of lineorder are folded into that range (`fold`).
* What TPC-H does not have, the digit of a city and the number of a brand, is random with a seed per table.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

BATCH = 1 << 17   # rows
_PLACE = ["address", "city", "nation", "region", "phone"]
# Columns of the tables, (name, Trino type): the Parquet schemas and benchmarks/ssb/schema.yaml.
TABLES: dict[str, list[tuple[str, str]]] = {
    "lineorder": [
        ("lo_orderkey", "bigint"), ("lo_linenumber", "integer"), ("lo_custkey", "integer"),
        ("lo_partkey", "integer"), ("lo_suppkey", "integer"), ("lo_orderdate", "integer"),
        ("lo_orderpriority", "varchar"), ("lo_shippriority", "varchar"), ("lo_quantity", "integer"),
        ("lo_extendedprice", "integer"), ("lo_ordtotalprice", "integer"), ("lo_discount", "integer"),
        ("lo_revenue", "integer"), ("lo_supplycost", "integer"), ("lo_tax", "integer"),
        ("lo_commitdate", "integer"), ("lo_shipmode", "varchar"),
    ],
    "customer": [("c_custkey", "integer"), ("c_name", "varchar"), *((f"c_{c}", "varchar") for c in _PLACE),
                 ("c_mktsegment", "varchar")],
    "supplier": [("s_suppkey", "integer"), ("s_name", "varchar"), *((f"s_{c}", "varchar") for c in _PLACE)],
    "part": [
        ("p_partkey", "integer"), ("p_name", "varchar"), ("p_mfgr", "varchar"), ("p_category", "varchar"),
        ("p_brand1", "varchar"), ("p_color", "varchar"), ("p_type", "varchar"), ("p_size", "integer"),
        ("p_container", "varchar"),
    ],
    "date": [
        ("d_datekey", "integer"), ("d_date", "varchar"), ("d_dayofweek", "varchar"), ("d_month", "varchar"),
        ("d_year", "integer"), ("d_yearmonthnum", "integer"), ("d_yearmonth", "varchar"),
        ("d_daynuminweek", "integer"), ("d_daynuminmonth", "integer"), ("d_daynuminyear", "integer"),
        ("d_monthnuminyear", "integer"), ("d_weeknuminyear", "integer"), ("d_sellingseason", "varchar"),
        ("d_lastdayinweekfl", "boolean"), ("d_lastdayinmonthfl", "boolean"), ("d_holidayfl", "boolean"),
        ("d_weekdayfl", "boolean"),
    ],
}
ARROW_TYPES = {"integer": pa.int32(), "bigint": pa.int64(), "varchar": pa.string(), "boolean": pa.bool_()}
SEASONS = ["Winter"] * 3 + ["Spring"] * 2 + ["Summer"] * 3 + ["Fall"] * 2 + ["Christmas"] * 2   # by month
HOLIDAYS = {(1, 1), (7, 4), (12, 25)}


def sizes(sf: float) -> dict[str, int]:
    """Rows of the dimensions that depend on the scale factor (sections 2.3 to 2.5 of the paper)."""
    small = min(sf, 1)   # below 1 the logarithm says nothing; only tests go there
    return {"customer": round(30_000 * sf), "supplier": round(2_000 * sf),
            "part": round(200_000 * small) * math.floor(1 + math.log2(max(sf, 1)))}


def fold(keys: np.ndarray, n: int) -> np.ndarray:
    """TPC-H keys 1..m as keys 1..n. TPC-H gives no orders to customers whose key is a multiple of 3. That stays so,
    because n is a multiple of 3."""
    return (keys - 1) % n + 1


def _batches(out: Path, table: str, columns: list[str]) -> Iterator[pa.RecordBatch]:
    # with pre_buffer, pyarrow keeps every row group it has read until the file is closed
    with pq.ParquetFile(out / table / f"{table}.parquet", pre_buffer=False) as f:
        for b in f.iter_batches(batch_size=BATCH, columns=columns):
            # tpcgen-cli's texts are read as string_view, which pyarrow cannot take() from
            yield pa.record_batch({c: b[c].cast(pa.string()) if str(b[c].type) == "string_view" else b[c]
                                   for c in columns})


def _write(out: Path, table: str, batches: Iterator[dict]) -> None:
    """Write out/<table>/<table>.parquet, which may be the file that `batches` reads."""
    schema = pa.schema([pa.field(c, ARROW_TYPES[t]) for c, t in TABLES[table]])
    (out / table).mkdir(exist_ok=True)
    part = out / table / "new.part"
    with pq.ParquetWriter(part, schema) as w:
        for b in batches:
            w.write_batch(pa.record_batch([pa.array(b[f.name]).cast(f.type) for f in schema], schema=schema))
    part.rename(out / table / f"{table}.parquet")


def _dimension(out: Path, table: str, columns: list[str], n: int) -> Iterator[dict]:
    """The first n rows, whose keys are 1..n, in batches of numpy arrays."""
    done = 0
    for b in _batches(out, table, columns):
        b = b.slice(0, n - done)
        if not np.array_equal(b.column(0), np.arange(done + 1, done + len(b) + 1)):
            raise RuntimeError(f"the keys of {table} are not 1, 2, 3, ...")
        yield {c: b[c].to_numpy(zero_copy_only=False) for c in columns}
        done += len(b)
        if done == n:
            return
    raise RuntimeError(f"{table} has {done} rows, {n} are needed")


def _places(out: Path, table: str, n: int, rng: np.random.Generator) -> Iterator[dict]:
    """customer or supplier with the names of nation and region, and one of ten cities per nation."""
    region = {r["r_regionkey"]: r["r_name"] for b in _batches(out, "region", ["r_regionkey", "r_name"])
              for r in b.to_pylist()}
    nations = [r for b in _batches(out, "nation", ["n_nationkey", "n_name", "n_regionkey"]) for r in b.to_pylist()]
    nations.sort(key=lambda r: r["n_nationkey"])   # their keys are 0..24
    names = np.array([r["n_name"] for r in nations], dtype=object)
    regions = np.array([region[r["n_regionkey"]] for r in nations], dtype=object)
    prefix = np.array([f"{name[:9]:9}" for name in names], dtype=object)
    p = table[0]
    key = f"{p}_{table[:4]}key"
    same = [key, f"{p}_name", f"{p}_phone"] + (["c_mktsegment"] if p == "c" else [])
    for b in _dimension(out, table, [*same, f"{p}_address", f"{p}_nationkey"], n):
        nation = b[f"{p}_nationkey"]
        yield {**{c: b[c] for c in same}, f"{p}_address": [a[:25] for a in b[f"{p}_address"]],
               f"{p}_nation": names[nation], f"{p}_region": regions[nation],
               f"{p}_city": prefix[nation] + rng.integers(0, 10, len(nation)).astype(str).astype(object)}


def _parts(out: Path, n: int, rng: np.random.Generator) -> Iterator[dict]:
    """TPC-H's Brand#MN (manufacturer M, 1 to 5, and N, 1 to 5) is the category MFGR#MN; each has 40 brands."""
    same = ["p_partkey", "p_type", "p_size", "p_container"]
    for b in _dimension(out, "part", [*same, "p_name", "p_brand"], n):
        colors = [name.split(" ", 3)[:3] for name in b["p_name"]]
        category = np.array(["MFGR#" + brand[-2:] for brand in b["p_brand"]], dtype=object)
        yield {**{c: b[c] for c in same}, "p_color": [c[0] for c in colors],
               "p_name": [f"{c[1]} {c[2]}" for c in colors],
               "p_mfgr": [c[:-1] for c in category], "p_category": category,
               "p_brand1": category + rng.integers(1, 41, len(category)).astype(str).astype(object)}


def _dates() -> dict:
    days = np.arange("1992-01-01", "1999-01-01", dtype="datetime64[D]").tolist()
    return {
        "d_datekey": [d.year * 10_000 + d.month * 100 + d.day for d in days],
        "d_date": [f"{d:%B} {d.day}, {d.year}" for d in days], "d_dayofweek": [f"{d:%A}" for d in days],
        "d_month": [f"{d:%B}" for d in days], "d_year": [d.year for d in days],
        "d_yearmonthnum": [d.year * 100 + d.month for d in days], "d_yearmonth": [f"{d:%b%Y}" for d in days],
        "d_daynuminweek": [d.isoweekday() % 7 + 1 for d in days],   # Sunday is 1
        "d_daynuminmonth": [d.day for d in days], "d_daynuminyear": [d.timetuple().tm_yday for d in days],
        "d_monthnuminyear": [d.month for d in days],
        "d_weeknuminyear": [(d.timetuple().tm_yday - 1) // 7 + 1 for d in days],   # week 1 starts on January 1
        "d_sellingseason": [SEASONS[d.month - 1] for d in days],
        "d_lastdayinweekfl": [d.isoweekday() == 6 for d in days],
        "d_lastdayinmonthfl": [(d + (days[1] - days[0])).day == 1 for d in days],
        "d_holidayfl": [(d.month, d.day) in HOLIDAYS for d in days],
        "d_weekdayfl": [d.isoweekday() < 6 for d in days],
    }


def _hundredths(column: pa.Array) -> np.ndarray:
    """DECIMAL(15,2) as whole hundredths: cents, or percent for a rate."""
    return pc.multiply(column, pa.scalar(100)).cast(pa.int64()).to_numpy()


def _datekey(column: pa.Array) -> np.ndarray:
    return (pc.year(column).to_numpy() * 10_000 + pc.month(column).to_numpy() * 100 + pc.day(column).to_numpy())


def _lineorder(out: Path, n: dict[str, int]) -> Iterator[dict]:
    """A merge join: for every batch of lineitem, read orders up to its last order key and forget the ones before."""
    orders = _batches(out, "orders", ["o_orderkey", "o_custkey", "o_orderdate", "o_orderpriority",
                                      "o_shippriority", "o_totalprice"])
    held = pa.table(next(orders))
    last = 0
    for line in _batches(out, "lineitem", ["l_orderkey", "l_linenumber", "l_partkey", "l_suppkey", "l_quantity",
                                           "l_extendedprice", "l_discount", "l_tax", "l_commitdate", "l_shipmode"]):
        key = line["l_orderkey"].to_numpy()
        if key[0] < last or (np.diff(key) < 0).any():
            raise RuntimeError("lineitem is not ordered by l_orderkey")
        last = key[-1]
        keep = [held]
        while keep[-1]["o_orderkey"][-1].as_py() < last and (more := next(orders, None)) is not None:
            keep.append(pa.table(more))
        held = pa.concat_tables(keep)
        okey = held["o_orderkey"].to_numpy()
        if (np.diff(okey) <= 0).any():
            raise RuntimeError("orders is not ordered by o_orderkey")
        at = np.searchsorted(okey, key)
        if at[-1] == len(okey) or (okey[at] != key).any():
            raise RuntimeError("lineitem has a row without its order")
        order = held.take(pa.array(at)).combine_chunks().to_batches()[0]
        held = held.slice(at[-1])
        quantity, price = _hundredths(line["l_quantity"]) // 100, _hundredths(line["l_extendedprice"])
        discount = _hundredths(line["l_discount"])
        yield {
            "lo_orderkey": key, "lo_linenumber": line["l_linenumber"],
            "lo_custkey": fold(order["o_custkey"].to_numpy(), n["customer"]),
            "lo_partkey": fold(line["l_partkey"].to_numpy(), n["part"]),
            "lo_suppkey": fold(line["l_suppkey"].to_numpy(), n["supplier"]),
            "lo_orderdate": _datekey(order["o_orderdate"]),
            "lo_orderpriority": order["o_orderpriority"],
            "lo_shippriority": order["o_shippriority"],
            "lo_quantity": quantity, "lo_extendedprice": price,
            "lo_ordtotalprice": _hundredths(order["o_totalprice"]), "lo_discount": discount,
            "lo_revenue": price * (100 - discount) // 100,
            # The paper only says "for PART"; the authors' generator takes 60% of the price of one piece.
            "lo_supplycost": price // quantity * 6 // 10,
            "lo_tax": _hundredths(line["l_tax"]), "lo_commitdate": _datekey(line["l_commitdate"]),
            "lo_shipmode": line["l_shipmode"],
        }


def generate(out: Path, sf: str, spec: dict) -> None:
    """Replace the TPC-H tables in `out/<table>/<table>.parquet` by those of SSB."""
    n = sizes(float(sf))
    seed = int(spec["seed"])
    _write(out, "lineorder", _lineorder(out, n))
    _write(out, "customer", _places(out, "customer", n["customer"], np.random.default_rng([seed, 1])))
    _write(out, "supplier", _places(out, "supplier", n["supplier"], np.random.default_rng([seed, 2])))
    _write(out, "part", _parts(out, n["part"], np.random.default_rng([seed, 3])))
    _write(out, "date", iter([_dates()]))
    for table in ("lineitem", "orders", "nation", "region"):
        shutil.rmtree(out / table)
