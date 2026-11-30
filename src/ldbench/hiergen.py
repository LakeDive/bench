"""Hierarchy tables of the `hierarchy` benchmark.

The benchmark reuses TPC-DS fact and dimension tables from tpcgen-cli and adds three deep trees
(employees, product categories, geography) plus the bridge tables that attach them to TPC-DS
customers, items and addresses. The bridge keys are read from the generated TPC-DS Parquet files,
so the hierarchies always match the scale factor.

Each tree has a fixed number of levels (at least 30) so recursive queries need that many
recursion steps. Level sizes grow towards the leaves, every node picks a parent on the level
above it with Dirichlet-skewed probabilities (some parents have many children, many have none),
and node ids are shuffled so a parent id says nothing about the level. Everything comes from
numpy's seeded generator, so a scale factor always produces the same data.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

# Columns of the generated tables, (name, Trino type). Single source of truth for the Parquet
# schemas and for benchmarks/hierarchy/schema.yaml.
TABLES: dict[str, list[tuple[str, str]]] = {
    "employee": [
        ("e_emp_id", "integer"), ("e_manager_id", "integer"), ("e_level", "integer"), ("e_name", "varchar"),
        ("e_title", "varchar"), ("e_hire_date", "date"), ("e_salary", "decimal(12,2)"),
        ("e_commission", "decimal(12,2)"), ("e_status", "varchar"),
    ],
    "category": [
        ("cat_id", "integer"), ("cat_parent_id", "integer"), ("cat_level", "integer"), ("cat_name", "varchar"),
        ("cat_kind", "varchar"), ("cat_margin", "decimal(5,2)"),
    ],
    "geo_unit": [
        ("geo_id", "integer"), ("geo_parent_id", "integer"), ("geo_level", "integer"), ("geo_name", "varchar"),
        ("geo_kind", "varchar"), ("geo_tax_rate", "decimal(6,4)"),
    ],
    "customer_owner": [
        ("co_customer_sk", "integer"), ("co_emp_id", "integer"), ("co_role", "varchar"),
        ("co_assigned_date", "date"),
    ],
    "item_category": [("ic_item_sk", "integer"), ("ic_cat_id", "integer")],
    "address_geo": [("ag_address_sk", "integer"), ("ag_geo_id", "integer")],
}

EMPLOYEE_TITLES = ["Chief", "Vice President", "Director", "Senior Manager", "Manager", "Team Lead", "Specialist",
                   "Associate"]
CATEGORY_KINDS = ["division", "department", "family", "line", "group", "class", "subclass", "variant"]
GEO_KINDS = ["planet", "continent", "country", "state", "county", "city", "district", "block"]
EMPLOYEE_STATUS = np.array(["active", "active", "active", "active", "on_leave", "contractor"])
EPOCH = np.datetime64("1970-01-01")


def arrow_type(trino_type: str) -> pa.DataType:
    if trino_type == "integer":
        return pa.int32()
    if trino_type == "varchar":
        return pa.string()
    if trino_type == "date":
        return pa.date32()
    m = re.fullmatch(r"decimal\((\d+),(\d+)\)", trino_type)
    if m:
        return pa.decimal128(int(m[1]), int(m[2]))
    raise ValueError(trino_type)


def _table(name: str, columns: dict) -> pa.Table:
    fields = [pa.field(c, arrow_type(t)) for c, t in TABLES[name]]
    return pa.table({f.name: pa.array(columns[f.name], type=f.type) if not isinstance(columns[f.name], pa.Array)
                     else columns[f.name] for f in fields}, schema=pa.schema(fields))


def _decimal(values: np.ndarray, precision: int, scale: int, null: np.ndarray | None = None) -> pa.Array:
    return pa.array(np.round(values, scale), mask=null).cast(pa.decimal128(precision, scale))


def _dates(rng: np.random.Generator, n: int, start: str, end: str) -> pa.Array:
    lo, hi = (np.datetime64(start) - EPOCH).astype(int), (np.datetime64(end) - EPOCH).astype(int)
    return pa.array(rng.integers(lo, hi, size=n).astype(np.int32), type=pa.date32())


def level_sizes(n: int, levels: int) -> np.ndarray:
    """Nodes per level: one root, then a share growing linearly with the level, at least 2 per level."""
    if n < 4 * levels:
        raise ValueError(f"{n} nodes are too few for {levels} levels")
    weights = np.arange(1, levels + 1, dtype=float)
    weights[0] = 0.0
    sizes = np.maximum(2, np.floor(weights / weights.sum() * (n - 1)).astype(np.int64))
    sizes[0] = 1
    sizes[-1] += n - sizes.sum()
    return sizes


def tree(rng: np.random.Generator, n: int, levels: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A tree of `n` nodes on exactly `levels` levels: (node id, parent id or -1, level), sorted by node id.
    Ids are 1..n in random order."""
    sizes = level_sizes(n, levels)
    starts = np.concatenate([[0], np.cumsum(sizes)])
    level = np.repeat(np.arange(1, levels + 1, dtype=np.int32), sizes)
    parent_pos = np.full(n, -1, dtype=np.int64)
    for i in range(1, levels):
        prev = int(sizes[i - 1])
        skew = rng.dirichlet(np.full(prev, 0.5))
        parent_pos[starts[i]:starts[i + 1]] = starts[i - 1] + rng.choice(prev, size=int(sizes[i]), p=skew)
    ids = (rng.permutation(n) + 1).astype(np.int32)
    parent = np.where(parent_pos >= 0, ids[np.maximum(parent_pos, 0)], -1).astype(np.int32)
    order = np.argsort(ids)
    return ids[order], parent[order], level[order]


def _bucket(level: np.ndarray, levels: int, names: list[str]) -> np.ndarray:
    return np.array(names, dtype=object)[(level - 1) * len(names) // levels]


def _keys(out: Path, table: str, column: str) -> np.ndarray:
    return pq.read_table(out / table / f"{table}.parquet", columns=[column]).column(column).to_numpy()


def _write(out: Path, name: str, table: pa.Table) -> None:
    (out / name).mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out / name / f"{name}.parquet")


def generate(out: Path, spec: dict) -> None:
    """Write the hierarchy tables as `out/<table>/<table>.parquet`. `out` must already hold the TPC-DS
    customer, item and customer_address tables. `spec`: seed, employee/category/geo {levels, rows_per_key, min_rows}."""
    rng = np.random.default_rng(int(spec.get("seed", 1)))
    customers = _keys(out, "customer", "c_customer_sk")
    items = _keys(out, "item", "i_item_sk")
    addresses = _keys(out, "customer_address", "ca_address_sk")

    def size(key: str, base: np.ndarray) -> tuple[int, int]:
        s = spec[key]
        return max(int(s["min_rows"]), len(base) // int(s["rows_per_key"])), int(s["levels"])

    # employees: salary falls and commission appears towards the leaves
    n, levels = size("employee", customers)
    emp_id, mgr, lvl = tree(rng, n, levels)
    salary = 400_000 / (1 + 0.15 * lvl) + rng.normal(0, 4_000, n)
    no_commission = rng.random(n) < 0.3
    commission = np.abs(rng.normal(0.05, 0.03, n)) * salary
    _write(out, "employee", _table("employee", {
        "e_emp_id": emp_id,
        "e_manager_id": pa.array(mgr, type=pa.int32(), mask=mgr < 0),
        "e_level": lvl,
        "e_name": [f"Employee {i:07d}" for i in emp_id],
        "e_title": _bucket(lvl, levels, EMPLOYEE_TITLES),
        "e_hire_date": _dates(rng, n, "1985-01-01", "2003-12-31"),
        "e_salary": _decimal(np.maximum(salary, 20_000), 12, 2),
        "e_commission": _decimal(commission, 12, 2, null=no_commission),
        "e_status": rng.choice(EMPLOYEE_STATUS, n),
    }))
    emp_ids = emp_id

    n, levels = size("category", items)
    cat_id, parent, lvl = tree(rng, n, levels)
    _write(out, "category", _table("category", {
        "cat_id": cat_id,
        "cat_parent_id": pa.array(parent, type=pa.int32(), mask=parent < 0),
        "cat_level": lvl,
        "cat_name": [f"Category {i:06d}" for i in cat_id],
        "cat_kind": _bucket(lvl, levels, CATEGORY_KINDS),
        "cat_margin": _decimal(rng.uniform(2, 60, n), 5, 2, null=rng.random(n) < 0.1),
    }))
    cat_ids = cat_id

    n, levels = size("geo", addresses)
    geo_id, parent, lvl = tree(rng, n, levels)
    _write(out, "geo_unit", _table("geo_unit", {
        "geo_id": geo_id,
        "geo_parent_id": pa.array(parent, type=pa.int32(), mask=parent < 0),
        "geo_level": lvl,
        "geo_name": [f"Geo {i:06d}" for i in geo_id],
        "geo_kind": _bucket(lvl, levels, GEO_KINDS),
        "geo_tax_rate": _decimal(rng.uniform(0, 0.12, n), 6, 4, null=rng.random(n) < 0.2),
    }))
    geo_ids = geo_id

    # bridge tables: most customers have a primary owner, some a second one; a few items and addresses are unassigned
    primary = customers[rng.random(len(customers)) < 0.92]
    secondary = customers[rng.random(len(customers)) < 0.10]
    owners = np.concatenate([primary, secondary])
    _write(out, "customer_owner", _table("customer_owner", {
        "co_customer_sk": owners,
        "co_emp_id": rng.choice(emp_ids, len(owners)),
        "co_role": ["primary"] * len(primary) + ["secondary"] * len(secondary),
        "co_assigned_date": _dates(rng, len(owners), "1995-01-01", "2003-12-31"),
    }))
    kept = items[rng.random(len(items)) < 0.97]
    _write(out, "item_category", _table("item_category", {
        "ic_item_sk": kept, "ic_cat_id": rng.choice(cat_ids, len(kept))}))
    kept = addresses[rng.random(len(addresses)) < 0.95]
    _write(out, "address_geo", _table("address_geo", {
        "ag_address_sk": kept, "ag_geo_id": rng.choice(geo_ids, len(kept))}))
