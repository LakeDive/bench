"""Data of the `logistics` benchmark (maritime logistics, for access control tests).

* 30 operational tables. Every one has `container_id` (VARCHAR) and `status`, plus columns of its own (ports,
  amounts, invoice ids, timestamps). 27 tables have at most one row per container and cover between 55 and 100
  percent of the containers, so joining them on container_id does not multiply rows. Three event tables have
  several rows per container.
* `access_manifest`: the security attributes per container (region, cargo class, clearance level, carrier group)
  that the operational tables do not have. Its key is `manifest_container_id`, a name no operational table uses, so
  in a row filter sub-query an unqualified `container_id` can only mean the filtered table's column.
* `access_grants`: the same attributes resolved to users, as (user, container) rows: which containers the users
  bench_grants, bench_grants_narrow and bench_grants_wide may see. Each sees exactly the rows of the bench_exists user
  with the same selectivity, so the two ways to write a row filter can be compared.
* `wide_events`: one table with 1,000 columns, for the cost of column-level access checks and masks.

The many empty tables of the benchmark are not generated here: dataset.build creates them with CREATE TABLE
(generator.empty_tables). Everything comes from numpy's seeded generator, so a scale factor always produces the
same data.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

CONTAINERS_PER_SF = 200_000
STATUS = (["ACTIVE", "CLOSED", "HOLD", "CANCELLED"], [0.6, 0.3, 0.07, 0.03])
PORTS = [f"P{i:03d}" for i in range(60)]
CARRIERS = [f"CARRIER{i:02d}" for i in range(20)]
CURRENCIES = (["USD", "EUR", "CNY", "GBP", "JPY"], [0.5, 0.25, 0.12, 0.08, 0.05])
METHODS = ["WIRE", "CARD", "LETTER_OF_CREDIT", "CASH"]
REGIONS = (["EMEA", "NA", "APAC", "LATAM", "MEA"], [0.3, 0.25, 0.25, 0.12, 0.08])
CARGO = (["GENERAL", "REEFER", "BULK", "HAZMAT"], [0.7, 0.15, 0.1, 0.05])
WIDE_COLUMNS = 1000

# column kinds: port, carrier, ts (timestamp), ref (string id), amount (double), currency, method, int, code
OPERATIONAL: list[tuple[str, float, int, list[tuple[str, str]]]] = [
    # (table, share of containers covered, rows per covered container, [(column, kind)])
    ("shipments", 1.00, 1, [("origin_port", "port"), ("destination_port", "port"), ("carrier", "carrier"),
                            ("event_ts", "ts")]),
    ("bookings", 0.98, 1, [("booking_ref", "ref"), ("customer_ref", "ref"), ("booked_ts", "ts")]),
    ("billing", 0.95, 1, [("invoice_id", "ref"), ("amount", "amount"), ("currency", "currency"),
                          ("customer_ref", "ref")]),
    ("payments", 0.90, 1, [("invoice_id", "ref"), ("amount", "amount"), ("method", "method"), ("paid_ts", "ts")]),
    ("customs", 0.92, 1, [("declaration_id", "ref"), ("country", "code"), ("duty_amount", "amount"),
                          ("cleared_ts", "ts")]),
    ("inspections", 0.60, 1, [("inspector", "ref"), ("result", "code"), ("inspected_ts", "ts")]),
    ("incidents", 0.55, 1, [("incident_type", "code"), ("severity", "int"), ("reported_ts", "ts")]),
    ("insurance_claims", 0.55, 1, [("claim_id", "ref"), ("amount", "amount"), ("filed_ts", "ts")]),
    ("warehouse_logs", 0.85, 1, [("warehouse", "port"), ("bay", "int"), ("logged_ts", "ts")]),
    ("yard_positions", 0.90, 1, [("yard", "port"), ("row_no", "int"), ("tier", "int")]),
    ("crane_moves", 0.95, 1, [("crane", "code"), ("port", "port"), ("moved_ts", "ts")]),
    ("port_calls", 0.97, 1, [("port", "port"), ("vessel", "ref"), ("arrival_ts", "ts")]),
    ("vessel_assignments", 0.97, 1, [("vessel", "ref"), ("voyage", "ref"), ("slot", "int")]),
    ("rail_transfers", 0.60, 1, [("terminal", "port"), ("wagon", "ref"), ("departed_ts", "ts")]),
    ("truck_dispatches", 0.80, 1, [("depot", "port"), ("driver_ref", "ref"), ("dispatched_ts", "ts")]),
    ("seal_checks", 0.88, 1, [("seal_no", "ref"), ("result", "code"), ("checked_ts", "ts")]),
    ("documents", 0.99, 1, [("document_type", "code"), ("document_ref", "ref"), ("issued_ts", "ts")]),
    ("hazmat_declarations", 0.55, 1, [("un_number", "int"), ("hazard_class", "code"), ("declared_ts", "ts")]),
    ("damage_reports", 0.55, 1, [("damage_code", "code"), ("amount", "amount"), ("reported_ts", "ts")]),
    ("demurrage", 0.70, 1, [("days", "int"), ("amount", "amount"), ("currency", "currency")]),
    ("detention", 0.65, 1, [("days", "int"), ("amount", "amount"), ("currency", "currency")]),
    ("empty_returns", 0.75, 1, [("depot", "port"), ("returned_ts", "ts")]),
    ("maintenance", 0.60, 1, [("work_order", "ref"), ("amount", "amount"), ("done_ts", "ts")]),
    ("delivery_orders", 0.93, 1, [("order_ref", "ref"), ("customer_ref", "ref"), ("released_ts", "ts")]),
    ("carrier_handoffs", 0.85, 1, [("from_carrier", "carrier"), ("to_carrier", "carrier"), ("handoff_ts", "ts")]),
    ("fuel_surcharges", 0.90, 1, [("amount", "amount"), ("currency", "currency"), ("rate", "amount")]),
    ("customer_feedback", 0.55, 1, [("customer_ref", "ref"), ("score", "int"), ("given_ts", "ts")]),
    ("tracking_events", 1.00, 5, [("port", "port"), ("event_type", "code"), ("event_ts", "ts")]),
    ("temperature_readings", 0.40, 4, [("celsius", "amount"), ("sensor", "ref"), ("read_ts", "ts")]),
    ("gate_moves", 0.95, 2, [("gate", "code"), ("direction", "code"), ("moved_ts", "ts")]),
]
OPERATIONAL_TABLES = [t[0] for t in OPERATIONAL]

TRINO_TYPES = {"port": "varchar", "carrier": "varchar", "ts": "timestamp(6)", "ref": "varchar", "amount": "double",
               "currency": "varchar", "method": "varchar", "int": "integer", "code": "varchar"}
# timestamps are written with millisecond precision (what the Hive staging catalog reads); Iceberg stores them as
# timestamp(6)
ARROW_TYPES = {"varchar": pa.string(), "timestamp(6)": pa.timestamp("ms"), "double": pa.float64(),
               "integer": pa.int32()}


def _wide_columns() -> list[tuple[str, str]]:
    kinds = ["double", "varchar", "integer", "double"]
    return [(f"c_{i:04d}", kinds[i % 4]) for i in range(1, WIDE_COLUMNS - 1)]


# Columns of the generated tables, (name, Trino type): the Parquet schemas and benchmarks/logistics/schema.yaml.
TABLES: dict[str, list[tuple[str, str]]] = {
    **{name: [("container_id", "varchar"), ("status", "varchar")] + [(c, TRINO_TYPES[k]) for c, k in cols]
       for name, _, _, cols in OPERATIONAL},
    "access_manifest": [("manifest_container_id", "varchar"), ("region", "varchar"), ("cargo_class", "varchar"),
                        ("clearance_level", "integer"), ("carrier_group", "varchar")],
    "access_grants": [("grantee", "varchar"), ("granted_container_id", "varchar")],
    "wide_events": [("container_id", "varchar"), ("status", "varchar")] + _wide_columns(),
}


def empty_table_columns(n: int) -> list[tuple[str, str]]:
    """Columns of the empty tables (generator.empty_tables): a container id and n-1 typed attributes."""
    kinds = ["varchar", "double", "integer", "timestamp(6)"]
    return [("container_id", "varchar")] + [(f"attr_{i:02d}", kinds[i % 4]) for i in range(1, n)]


def _container_ids(idx: np.ndarray) -> np.ndarray:
    return np.char.add("CNT", np.char.zfill(idx.astype(str), 7))


def _choice(rng: np.random.Generator, values, n: int) -> np.ndarray:
    if isinstance(values, tuple):
        return rng.choice(np.array(values[0]), n, p=values[1])
    return rng.choice(np.array(values), n)


def _column(rng: np.random.Generator, kind: str, n: int, name: str) -> pa.Array:
    if kind == "port":
        return pa.array(_choice(rng, PORTS, n))
    if kind == "carrier":
        return pa.array(_choice(rng, CARRIERS, n))
    if kind == "currency":
        return pa.array(_choice(rng, CURRENCIES, n))
    if kind == "method":
        return pa.array(_choice(rng, METHODS, n))
    if kind == "code":
        return pa.array(np.char.add(name[:3].upper(), rng.integers(0, 40, n).astype(str)))
    if kind == "ref":
        return pa.array(np.char.add(name[:2].upper(), np.char.zfill(rng.integers(0, 10**9, n).astype(str), 9)))
    if kind == "amount":
        return pa.array(np.round(rng.lognormal(6, 1.2, n), 2), mask=rng.random(n) < 0.02)
    if kind == "int":
        return pa.array(rng.integers(0, 100, n).astype(np.int32))
    if kind == "ts":
        start = np.datetime64("2020-01-01T00:00:00", "ms").astype(np.int64)
        span = 5 * 365 * 86_400 * 10**3
        return pa.array(start + rng.integers(0, span, n), type=pa.timestamp("ms"))
    raise ValueError(kind)


def _write(out: Path, name: str, columns: dict[str, pa.Array]) -> None:
    schema = pa.schema([pa.field(c, ARROW_TYPES[t]) for c, t in TABLES[name]])
    (out / name).mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({f.name: columns[f.name].cast(f.type) for f in schema}, schema=schema),
                   out / name / f"{name}.parquet")


def generate(out: Path, sf: str, spec: dict) -> None:
    """Write every generated table as `out/<table>/<table>.parquet`."""
    rng = np.random.default_rng(int(spec.get("seed", 1)))
    containers = int(float(sf) * CONTAINERS_PER_SF)
    for name, share, per_container, cols in OPERATIONAL:
        if per_container == 1:
            idx = np.sort(rng.choice(containers, int(containers * share), replace=False))
        else:
            idx = np.sort(rng.integers(0, containers, int(containers * share * per_container)))
        n = len(idx)
        data = {"container_id": pa.array(_container_ids(idx)), "status": pa.array(_choice(rng, STATUS, n))}
        for c, kind in cols:
            # an invoice id belongs to a container, so billing and payments join on it
            data[c] = pa.array(np.char.add("INV", np.char.zfill(idx.astype(str), 8))) if c == "invoice_id" \
                else _column(rng, kind, n, c)
        _write(out, name, data)

    idx = np.sort(rng.choice(containers, int(containers * 0.97), replace=False))  # 3% have no attributes
    n = len(idx)
    ids = _container_ids(idx)
    region, cargo = _choice(rng, REGIONS, n), _choice(rng, CARGO, n)
    level = rng.integers(1, 6, n).astype(np.int32)
    # the conditions of opa/trino.rego and rules.yaml, one user per selectivity
    grants = {"bench_grants": (region == "EMEA") & (level <= 3),
              "bench_grants_narrow": (region == "EMEA") & (cargo == "HAZMAT") & (level == 1),
              "bench_grants_wide": level <= 4,
              "bench_mask_grants": (region == "EMEA") & (level <= 3)}
    _write(out, "access_grants", {
        "grantee": pa.array(np.repeat(list(grants), [int(g.sum()) for g in grants.values()])),
        "granted_container_id": pa.array(np.concatenate([ids[g] for g in grants.values()])),
    })
    _write(out, "access_manifest", {
        "manifest_container_id": pa.array(ids),
        "region": pa.array(region),
        "cargo_class": pa.array(cargo),
        "clearance_level": pa.array(level),
        "carrier_group": pa.array(np.char.add("G", rng.integers(1, 11, n).astype(str))),
    })

    n = containers // 10
    idx = np.sort(rng.choice(containers, n, replace=False))
    words = np.array([f"value_{i:02d}" for i in range(32)])
    data = {"container_id": pa.array(_container_ids(idx)), "status": pa.array(_choice(rng, STATUS, n))}
    for c, t in _wide_columns():
        if t == "double":
            data[c] = pa.array(np.round(rng.random(n) * 1000, 3))
        elif t == "integer":
            data[c] = pa.array(rng.integers(0, 1000, n).astype(np.int32))
        else:
            data[c] = pa.DictionaryArray.from_arrays(rng.integers(0, len(words), n).astype(np.int32),
                                                     pa.array(words)).dictionary_decode()
    _write(out, "wide_events", data)
