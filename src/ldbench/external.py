"""Connect to an existing remote/on-prem Trino cluster, auto-discover its topology,
load benchmark data into any writable catalog (no S3 required for TPC-H/TPC-DS),
run benchmarks across one or more session/variant configurations, and optionally
publish JSON results to a remote GitHub or GitLab repository.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import trino

from . import benchmarks, dataset, login, runner
from .engines.trino import connect_auth
from .util import log


def resolve_verify(insecure: bool = False) -> bool | str:
    """Resolve TLS verification: False if --insecure, else custom CA bundle env var if set, else True."""
    if insecure:
        return False
    for var in ("LDBENCH_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        val = (os.environ.get(var) or "").strip()
        if val:
            return val
    return True


def _trino_connect(host: str, user: str, password: str | None = None, catalog: str | None = None,
                   schema: str | None = None, verify: bool | str = True, token: login.TokenAuth | None = None):
    u = urlparse(host)
    kw: dict[str, Any] = {
        "host": u.hostname,
        "port": u.port or (443 if u.scheme == "https" else 80),
        "http_scheme": u.scheme or "http",
        "user": user,
        **connect_auth(user, password, token),
        "verify": verify,
        "request_timeout": 3600,
    }
    if catalog:
        kw["catalog"] = catalog
    if schema:
        kw["schema"] = schema
    return trino.dbapi.connect(**kw)


def discover_cluster(host: str, catalog: str, user: str, password: str | None = None,
                     verify: bool | str = True, token: login.TokenAuth | None = None) -> dict[str, Any]:
    """Auto-discover remote Trino cluster version, nodes, connector, JMX hardware, and busy status."""
    base = host.rstrip("/")
    auth = token or ((user, password) if password else None)
    headers = {"X-Trino-User": user}

    info: dict[str, Any] = {}
    cluster_api: dict[str, Any] = {}
    try:
        r = requests.get(f"{base}/v1/info", auth=auth, headers=headers, verify=verify, timeout=15)
        if r.ok:
            info = r.json()
    except requests.RequestException:
        pass
    try:
        r = requests.get(f"{base}/v1/cluster", auth=auth, headers=headers, verify=verify, timeout=15)
        if r.ok:
            cluster_api = r.json()
    except requests.RequestException:
        pass

    conn = _trino_connect(base, user, password, verify=verify, token=token)
    cur = conn.cursor()

    # Nodes & workers
    cur.execute("SELECT node_id, http_uri, node_version, coordinator, state FROM system.runtime.nodes")
    node_rows = cur.fetchall()
    active_nodes = [n for n in node_rows if str(n[4]).lower() == "active"]
    workers = [n for n in active_nodes if not n[3]]
    versions = sorted({str(n[2]) for n in active_nodes if n[2]})
    version = (info.get("nodeVersion") or {}).get("version") or (versions[0] if versions else "unknown")

    # Catalogs & connector type
    catalogs: dict[str, str] = {}
    try:
        cur.execute("SELECT catalog_name, connector_name FROM system.metadata.catalogs")
        for cname, conn_name in cur.fetchall():
            catalogs[str(cname)] = str(conn_name)
    except Exception:  # noqa: BLE001
        cur.execute("SHOW CATALOGS")
        for (cname,) in cur.fetchall():
            catalogs[str(cname)] = "unknown"

    if catalog not in catalogs:
        raise ValueError(f"catalog {catalog!r} not found on {base}; available: {', '.join(sorted(catalogs))}")
    connector = catalogs[catalog]

    # Optional JMX hardware discovery (cores & JVM heap)
    total_cores: int | None = None
    total_heap_bytes: int | None = None
    if "jmx" in catalogs:
        try:
            cur.execute('SELECT sum(availableprocessors) FROM jmx.current."java.lang:type=operatingsystem"')
            row = cur.fetchone()
            if row and row[0]:
                total_cores = int(row[0])
        except Exception as e:  # noqa: BLE001
            log.debug("JMX processor discovery skipped: %s", e)
        try:
            cur.execute('SELECT sum(heapmemoryusage.max) FROM jmx.current."java.lang:type=memory"')
            row = cur.fetchone()
            if row and row[0]:
                total_heap_bytes = int(row[0])
        except Exception as e:  # noqa: BLE001
            log.debug("JMX memory discovery skipped: %s", e)

    conn.close()

    env_name = info.get("environment") or urlparse(base).hostname or "external"
    running_queries = cluster_api.get("runningQueries")
    busy = bool(isinstance(running_queries, int) and running_queries > 1)
    cores_str = f", {total_cores} vCPU" if total_cores else ""
    heap_str = f", {round(total_heap_bytes / (1024**3))} GB heap" if total_heap_bytes else ""
    display = f"External Trino {env_name} ({len(workers)}w/{len(active_nodes)}n{cores_str}{heap_str}, {connector})"
    fp_src = f"external|{env_name}|{len(workers)}|{total_cores}|{connector}"
    fingerprint = hashlib.sha256(fp_src.encode()).hexdigest()[:12]

    return {
        "host": base,
        "environment": env_name,
        "version": version,
        "node_versions": versions,
        "nodes": len(active_nodes),
        "workers": len(workers),
        "total_cores": total_cores,
        "total_heap_bytes": total_heap_bytes,
        "catalog": catalog,
        "connector": connector,
        "has_tpch_catalog": "tpch" in catalogs,
        "has_tpcds_catalog": "tpcds" in catalogs,
        "running_queries_at_start": running_queries,
        "cluster_busy": busy,
        "machine": {
            "display": display,
            "fingerprint": fingerprint,
            "profile": f"external-{env_name}",
            "discovered_cluster": {
                "environment": env_name,
                "nodes": len(active_nodes),
                "workers": len(workers),
                "total_cores": total_cores,
                "total_heap_bytes": total_heap_bytes,
                "catalog": catalog,
                "connector": connector,
                "cluster_busy": busy,
            },
        },
    }


def _layout_with_clause(layout_obj: benchmarks.Layout, table: str, connector: str) -> str:
    """Translate layout table properties into a connector-appropriate WITH (...) clause."""
    props: list[str] = []
    part = layout_obj.partitioning.get(table) or []
    sort = layout_obj.sorted_by.get(table) or []
    c = connector.lower()
    if part:
        cols = ", ".join(f"'{col}'" for col in part)
        if "iceberg" in c:
            props.append(f"partitioning = ARRAY[{cols}]")
        elif "hive" in c or "delta" in c:
            props.append(f"partitioned_by = ARRAY[{cols}]")
    if sort and "iceberg" in c:
        cols = ", ".join(f"'{col}'" for col in sort)
        props.append(f"sorted_by = ARRAY[{cols}]")
    return f" WITH ({', '.join(props)})" if props else ""


def _upload_parquet_to_s3(raw_dir: Path, staging_uri: str) -> None:
    """Upload generated Parquet files from raw_dir/<table>/*.parquet to s3://bucket/prefix/<table>/."""
    import pyarrow.fs as pafs

    u = urlparse(staging_uri)
    bucket = u.netloc
    prefix = u.path.strip("/")
    fs = pafs.S3FileSystem(
        endpoint_override=os.environ.get("LDBENCH_S3_ENDPOINT") or None,
        access_key=os.environ.get("AWS_ACCESS_KEY_ID") or None,
        secret_key=os.environ.get("AWS_SECRET_ACCESS_KEY") or None,
        region=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    )
    for pq_file in sorted(raw_dir.rglob("*.parquet")):
        rel = pq_file.relative_to(raw_dir).as_posix()
        dest = f"{bucket}/{prefix}/{rel}" if prefix else f"{bucket}/{rel}"
        with pq_file.open("rb") as src, fs.open_output_stream(dest) as dst:
            shutil.copyfileobj(src, dst)


def ensure_external_dataset(host: str, catalog: str, schema: str, bench: benchmarks.Benchmark, sf: str,
                            layout_name: str, discovery: dict[str, Any], user: str,
                            password: str | None = None, verify: bool | str = True,
                            no_load: bool = False, staging_uri: str | None = None,
                            staging_catalog: str | None = None, token: login.TokenAuth | None = None) -> None:
    """Load benchmark tables into <catalog>.<schema>.

    Priority for 100% hosted-identical data fidelity:
    1. `--no-load`: reuse already-loaded `<catalog>.<schema>`.
    2. `--staging-uri s3://...` + `--staging-catalog <hive_raw_cat>`: generates the exact same
       Parquet files as hosted (`tpcgen-cli` / `hiergen` / `loggen` / `clickbench`), uploads to
       `staging_uri`, and CTAS into `<catalog>.<schema>` with layout properties + optional ANALYZE.
    3. Fallback for TPC-H / TPC-DS when no staging URI is given: in-Trino CTAS from built-in
       `tpch` / `tpcds` catalogs (zero external storage required).
    """
    conn = _trino_connect(host, user, password, catalog=catalog, verify=verify, token=token)
    cur = conn.cursor()
    cur.execute(f"SHOW SCHEMAS FROM {catalog}")
    existing_schemas = {str(r[0]).lower() for r in cur.fetchall()}

    if no_load:
        if schema.lower() not in existing_schemas:
            raise ValueError(f"--no-load specified, but schema {catalog}.{schema} does not exist")
        log.info("reusing existing schema %s.%s (--no-load)", catalog, schema)
        conn.close()
        return

    layout_obj = bench.layouts[layout_name]
    cur.execute(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}")
    cur.execute(f"SHOW TABLES FROM {catalog}.{schema}")
    existing_tables = {str(r[0]).lower() for r in cur.fetchall()}
    missing = [t for t in bench.tables if t.lower() not in existing_tables]
    if not missing:
        log.info("all %d tables already exist in %s.%s", len(bench.tables), catalog, schema)
        conn.close()
        return

    if staging_uri and staging_catalog:
        raw_dir = Path(tempfile.mkdtemp(prefix=f"lakedive-raw-{bench.name}-sf{sf}-"))
        try:
            dataset.generate(bench, sf, raw_dir)
            stage_prefix = f"{staging_uri.rstrip('/')}/{bench.name}_sf{sf}"
            log.info("uploading generated Parquet to %s", stage_prefix)
            _upload_parquet_to_s3(raw_dir, stage_prefix)
            stage_schema = f"lakedive_raw_{bench.name}_sf{sf}".replace("-", "_").replace(".", "_")
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {staging_catalog}.{stage_schema}")
            import pyarrow.parquet as pq

            for table in missing:
                first_pq = next((raw_dir / table).rglob("*.parquet"), None)
                if not first_pq:
                    raise ValueError(f"no generated Parquet found for {table} in {raw_dir}")
                pq_schema = pq.read_schema(first_pq)
                cols = ", ".join(f'"{f.name}" {dataset._trino_type(f.type)}' for f in pq_schema)
                cur.execute(f"DROP TABLE IF EXISTS {staging_catalog}.{stage_schema}.{table}")
                cur.execute(
                    f"CREATE TABLE {staging_catalog}.{stage_schema}.{table} ({cols}) "
                    f"WITH (external_location = '{stage_prefix}/{table}/', format = 'PARQUET')"
                )
                with_clause = _layout_with_clause(layout_obj, table, discovery["connector"])
                cur.execute(
                    f"CREATE TABLE {catalog}.{schema}.{table}{with_clause} AS "
                    f"SELECT * FROM {staging_catalog}.{stage_schema}.{table}"
                )
                cur.fetchall()
                if layout_obj.analyze:
                    cur.execute(f"ANALYZE {catalog}.{schema}.{table}")
                    cur.fetchall()
        finally:
            shutil.rmtree(raw_dir, ignore_errors=True)
        conn.close()
        return

    src_catalog = bench.name if bench.name in ("tpch", "tpcds") else None
    if not src_catalog or not discovery.get(f"has_{src_catalog}_catalog"):
        raise ValueError(
            f"To load {bench.name} identically to hosted bench.lakedive.org, pass --staging-uri s3://... "
            f"and --staging-catalog <hive-catalog>, or pre-load {catalog}.{schema} and pass --no-load."
        )

    src_schema = f"sf{sf}"
    for table in missing:
        with_clause = _layout_with_clause(layout_obj, table, discovery["connector"])
        sql = (f"CREATE TABLE {catalog}.{schema}.{table}{with_clause} AS "
               f"SELECT * FROM {src_catalog}.{src_schema}.{table}")
        log.info("loading %s.%s.%s from %s.%s.%s", catalog, schema, table, src_catalog, src_schema, table)
        cur.execute(sql)
        cur.fetchall()
        if layout_obj.analyze:
            cur.execute(f"ANALYZE {catalog}.{schema}.{table}")
            cur.fetchall()
    conn.close()


def run_external(
    host: str,
    catalog: str,
    benchmark_name: str,
    sf: str = "1",
    layout: str | None = None,
    schema: str | None = None,
    user: str = "ldbench",
    password_env: str | None = "TRINO_PASSWORD",
    insecure: bool = False,
    queries_spec: str = "all",
    match: str | None = None,
    warmup: int = 1,
    repetitions: int = 3,
    rounds: int = 1,
    variants: list[dict[str, Any]] | None = None,
    no_load: bool = False,
    staging_uri: str | None = None,
    staging_catalog: str | None = None,
    name: str | None = None,
    description: str | None = None,
    output: Path = Path("results"),
    token_env: str | None = None,
    token_file: str | None = None,
) -> Path:
    """`ldbench external`: a benchmark run on an existing cluster, as a run config with `cluster.type: external`
    through the same runner as every other run (runner.prepare loads the tables if they are missing)."""
    cluster = {"type": "external", "url": host.rstrip("/"), "catalog": catalog, "user": user,
               "password_env": password_env, "insecure": insecure, "no_load": no_load,
               **({"token_env": token_env} if token_env else {}), **({"token_file": token_file} if token_file else {}),
               **({"schema": schema} if schema else {}),
               **({"staging_uri": staging_uri, "staging_catalog": staging_catalog} if staging_uri else {})}
    d: dict[str, Any] = {"name": name, "kind": "external", "description": description, "benchmark": benchmark_name,
                         "scale_factor": sf, "layout": layout, "queries": queries_spec, "match": match,
                         "warmup": warmup, "repetitions": repetitions, "rounds": rounds, "cluster": cluster,
                         "targets": [{"name": "cluster", "source": "external"}]}
    if variants:
        d["variants"] = variants
    from . import runconfig

    return runner.run_benchmark(runconfig.from_dict({k: v for k, v in d.items() if v is not None}), output)
