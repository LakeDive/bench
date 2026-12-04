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
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import trino

from . import benchmarks, dataset, report, runner
from .util import log, run, write_json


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
                   schema: str | None = None, verify: bool | str = True):
    u = urlparse(host)
    auth = trino.auth.BasicAuthentication(user, password) if password else None
    kw: dict[str, Any] = {
        "host": u.hostname,
        "port": u.port or (443 if u.scheme == "https" else 80),
        "http_scheme": u.scheme or "http",
        "user": user,
        "auth": auth,
        "verify": verify,
        "request_timeout": 3600,
    }
    if catalog:
        kw["catalog"] = catalog
    if schema:
        kw["schema"] = schema
    return trino.dbapi.connect(**kw)


def discover_cluster(host: str, catalog: str, user: str, password: str | None = None,
                     verify: bool | str = True) -> dict[str, Any]:
    """Auto-discover remote Trino cluster version, nodes, connector, JMX hardware, and busy status."""
    base = host.rstrip("/")
    auth = (user, password) if password else None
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

    conn = _trino_connect(base, user, password, verify=verify)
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
                            staging_catalog: str | None = None) -> None:
    """Load benchmark tables into <catalog>.<schema>.

    Priority for 100% hosted-identical data fidelity:
    1. `--no-load`: reuse already-loaded `<catalog>.<schema>`.
    2. `--staging-uri s3://...` + `--staging-catalog <hive_raw_cat>`: generates the exact same
       Parquet files as hosted (`tpcgen-cli` / `hiergen` / `loggen` / `clickbench`), uploads to
       `staging_uri`, and CTAS into `<catalog>.<schema>` with layout properties + optional ANALYZE.
    3. Fallback for TPC-H / TPC-DS when no staging URI is given: in-Trino CTAS from built-in
       `tpch` / `tpcds` catalogs (zero external storage required).
    """
    conn = _trino_connect(host, user, password, catalog=catalog, verify=verify)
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


def push_to_remote_repo(run_dir: Path, repo_url: str, branch: str = "results") -> None:
    """Commit runs/<run_id>/result.json to a remote GitHub or GitLab repository's results branch."""
    with tempfile.TemporaryDirectory(prefix="lakedive-publish-") as tmp:
        dest = Path(tmp) / "repo"
        clone = run(["git", "clone", "--depth", "1", "--branch", branch, repo_url, str(dest)],
                    capture=True, check=False)
        if clone.returncode != 0:
            run(["git", "init", "-q", str(dest)])
            run(["git", "-C", str(dest), "checkout", "-q", "--orphan", branch])
            run(["git", "-C", str(dest), "remote", "add", "origin", repo_url])
        target_dir = dest / "runs" / run_dir.name
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("result.json", "summary.md"):
            if (run_dir / fname).exists():
                shutil.copy(run_dir / fname, target_dir / fname)
        run(["git", "-C", str(dest), "config", "user.name", "lakedive-bot"])
        run(["git", "-C", str(dest), "config", "user.email", "maintainers@lakedive.org"])
        run(["git", "-C", str(dest), "add", "runs"])
        run(["git", "-C", str(dest), "commit", "-m", f"Add external run {run_dir.name}"])
        for attempt in range(1, 6):
            if run(["git", "-C", str(dest), "push", "origin", f"HEAD:{branch}"], capture=True, check=False).returncode == 0:
                log.info("published %s to %s (%s)", run_dir.name, repo_url, branch)
                return
            run(["git", "-C", str(dest), "pull", "--rebase", "origin", branch], capture=True, check=False)
            time.sleep(attempt * 3)
        raise RuntimeError(f"failed to push {run_dir.name} to {repo_url} ({branch})")


def external_cluster(host: str, catalog: str, user: str, password: str | None, verify: bool | str) -> dict:
    """Cluster section of an external cluster (engines/trino `external`); the password stays in memory and is
    never written to results."""
    return {"type": "external", "url": host.rstrip("/"), "catalog": catalog, "user": user,
            "password": password, "verify": verify}


def run_external(
    host: str,
    catalog: str,
    benchmark_name: str,
    sf: str = "1",
    layout: str | None = None,
    schema: str | None = None,
    user: str = "ldbench",
    password: str | None = None,
    verify: bool | str = True,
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
    profile_name: str | None = None,
    output: Path = Path("results"),
    results_repo: str | None = None,
    publish: bool = False,
    timeout: str = "10m",
    telemetry: dict | None = None,
    annotations: dict | None = None,
) -> Path:
    """Discover an existing Trino cluster, load data if needed, run benchmark variants (session properties only)
    with the same measurement code as managed runs (runner.measure_query: one query at a time, variants
    alternating across rounds), and save/publish."""
    from .engines import get as get_engine
    from .runconfig import Overrides, TargetSpec, Variant, select_queries

    bench = benchmarks.load(benchmark_name)
    layout_name = layout or bench.default_layout
    if layout_name not in bench.layouts:
        raise ValueError(f"unknown layout {layout_name!r} for {benchmark_name}")
    sf = benchmarks.format_sf(sf)

    discovery = discover_cluster(host, catalog, user, password, verify=verify)
    if profile_name:
        discovery["machine"]["profile"] = profile_name
    log.info("discovered: %s (Trino %s)", discovery["machine"]["display"], discovery["version"])
    if discovery["cluster_busy"]:
        log.warning("cluster reports %s running queries; wall timings may be noisy", discovery["running_queries_at_start"])

    target_schema = schema or f"lakedive_{benchmark_name}_sf{sf}_{layout_name}".replace("-", "_").replace(".", "_")
    ensure_external_dataset(host, catalog, target_schema, bench, sf, layout_name, discovery, user,
                            password=password, verify=verify, no_load=no_load,
                            staging_uri=staging_uri, staging_catalog=staging_catalog)

    qids = select_queries(bench, sf, queries_spec, match)
    variant_list = [Variant(str(v.get("name", "default")), Overrides.from_dict(v), v.get("description", ""))
                    for v in (variants or [{"name": "default"}])]
    cluster = external_cluster(host, catalog, user, password, verify)
    version = discovery["version"]
    target_spec = TargetSpec(name=f"trino-{version}", source="external", engine="trino", overrides=Overrides(),
                             cluster=cluster)
    resolved = get_engine("trino").resolve("external")
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    t_start = time.monotonic()
    run_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{hashlib.sha256(os.urandom(8)).hexdigest()[:6]}"
    run_dir = output / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    configs_out: dict[str, dict] = {}
    records: dict[tuple[str, str], runner.QueryRecord] = {}
    telemetry_out: dict[str, list] = {}
    for rnd in range(max(1, rounds)):
        for v in variant_list:
            cid = target_spec.name if len(variant_list) == 1 else f"{target_spec.name}__{v.name}"
            with runner.open_configuration(cid, target_spec, v, resolved, bench, cluster, {}, timeout,
                                           target_schema, None, layout=layout_name, telemetry=telemetry) as conf:
                record = configs_out.setdefault(cid, conf.record)
                record.update({"target_spec": f"external:{discovery['environment']}",
                               "source": {"kind": "external", "host": discovery["host"], "catalog": catalog}})
                record["effective_config"] = {**(record.get("effective_config") or {}),
                                              "session": conf.props,
                                              "cluster": discovery["machine"]["discovered_cluster"]}
                for qid in qids:
                    q = bench.query(qid, sf, "trino")
                    if q.requires:
                        continue  # access control of an external cluster is its own
                    rec = records.setdefault((cid, qid), runner.QueryRecord(cid, qid, q.sql, q.override))
                    if rec.status == "error":
                        continue
                    runner.measure_query(conf, bench, q, rec, rnd, warmup, repetitions, rnd == 0, sf)
            if conf.telemetry:
                telemetry_out.setdefault(cid, []).append({"round": rnd, "info": conf.telemetry_info,
                                                          "samples": conf.telemetry})

    result_obj = {
        "schema_version": runner.RESULTS_SCHEMA_VERSION,
        "run_id": run_id,
        "name": name or f"External {discovery['environment']} ({catalog}) · {bench.title} SF{sf}",
        "started_at": started_at,
        "duration_seconds": round(time.monotonic() - t_start, 2),
        "harness": runner._harness_info(),
        "machine": discovery["machine"],
        "benchmark": {"name": bench.name, "title": bench.title, "scale_factor": sf, "layout": layout_name,
                      "layouts": [layout_name], "catalog": catalog, "schema": target_schema},
        "settings": {"warmup": warmup, "repetitions": repetitions, "rounds": max(1, rounds), "timeout": timeout,
                     "queries": qids, "match": match, "cluster": {"type": "external"}},
        "run_config": {
            "kind": "external",
            "description": description,
            "profile": discovery["machine"]["profile"],
            "warmup": warmup,
            "repetitions": repetitions,
        },
        "configurations": list(configs_out.values()),
        "queries": [r.as_dict() for r in records.values()],
    }
    if telemetry_out:
        result_obj["telemetry"] = telemetry_out
    if annotations:
        result_obj["annotations"] = annotations
    result_path = run_dir / "result.json"
    write_json(result_path, result_obj)
    report.write_report([result_path], run_dir / "report.html", run_dir / "summary.md")

    if publish and results_repo:
        push_to_remote_repo(run_dir, results_repo)
    return result_path
