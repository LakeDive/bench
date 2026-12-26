"""Build benchmark datasets once into the shared Iceberg catalog.

Pipeline: tpcgen-cli (byte-identical to dbgen/dsdgen) -> raw Parquet uploaded to the raw
bucket -> a pinned "loader" Trino reads it through a Hive staging catalog and writes the
Iceberg tables with CREATE TABLE AS SELECT using the table properties of the chosen
validated layout -> optional ANALYZE -> row counts checked -> manifest written.

Every engine and version under test then reads exactly the same Iceberg snapshot.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import shutil
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
import pyarrow.parquet as pq
import requests
from pyarrow import fs as pafs

from . import benchmarks, hiergen, ssbgen, stack
from .engines import _process
from .engines import get as get_engine
from .util import OfflineError, home, is_offline, log, read_json, run, write_json

DEFAULT_LOADER = "484"
LOADER_CONFIG = {"query.max-memory-per-node": "5GB", "query.max-memory": "5GB"}
# Trino's image gives the JVM 80% of container memory and reserves 30% of heap as headroom,
# leaving 56% for the general pool. query.max-memory-per-node=5GB needs 5 / 0.56 ~= 8.93 GiB.
MIN_LOADER_MEMORY = "9g"
MIN_LOADER_MEMORY_BYTES = 9 * 1024**3
_MEMORY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:([kmgt])(?:ib|i|b)?|b)?\s*$", re.IGNORECASE)


def _memory_bytes(size: object) -> int:
    m = _MEMORY_RE.fullmatch(str(size))
    value = int(float(m[1]) * 1024 ** "bkmgt".index((m[2] or "b").lower())) if m else 0
    if not value:
        raise ValueError(f"loader memory must be a size such as 10g, not {size!r}")
    return value


def check_loader_memory(resources: dict | None, cluster: dict | None = None) -> None:
    """Refuse a loader memory limit too small for LOADER_CONFIG before starting the loader."""
    mem = (resources or {}).get("memory")
    if mem is None and cluster and cluster.get("loader"):
        mem = cluster["loader"].get("memory")
    if mem is None:
        return   # default is 10g
    if _memory_bytes(mem) < MIN_LOADER_MEMORY_BYTES:
        raise ValueError(
            f"loader memory {mem} is too small for the dataset loader "
            f"(query.max-memory-per-node={LOADER_CONFIG['query.max-memory-per-node']} needs at least "
            f"{MIN_LOADER_MEMORY}, default 10g)"
        )

cancelled = threading.Event()   # the run was cancelled (cli._cancellable): builds that wait for another one end


class Cancelled(RuntimeError):
    pass


@dataclass(frozen=True)
class DatasetId:
    benchmark: str
    scale_factor: str
    layout: str
    writer: str = ""     # empty: written by the pinned default loader; else a tag of the engine build that wrote it

    @property
    def schema(self) -> str:
        sf = self.scale_factor.replace(".", "_")
        suffix = f"_w{self.writer}" if self.writer else ""
        return f"{self.benchmark}_sf{sf}_{self.layout}{suffix}".replace("-", "_")

    @property
    def key(self) -> str:
        return f"{self.benchmark}/sf{self.scale_factor}/{self.layout}" + (f"@{self.writer}" if self.writer else "")


def writer_tag(target) -> str:
    """Identifies the build that wrote a dataset: the commit of source builds, otherwise the version."""
    commit = (target.source or {}).get("commit") or ""
    if re.fullmatch(r"[0-9a-f]{12,40}", commit):
        return commit[:12]
    return re.sub(r"[^0-9a-z]+", "_", str(target.version).lower()).strip("_") or "unknown"


def dataset_id(benchmark: str, sf: str, key: str, resolved: dict) -> DatasetId:
    """DatasetId of a run's dataset key ("<layout>" or "<layout>@<target name>"), `resolved` maps target names to
    resolved targets."""
    layout, _, loader = key.partition("@")
    return DatasetId(benchmark, sf, layout, writer_tag(resolved[loader]) if loader else "")


def manifest_path(ds: DatasetId) -> Path:
    return stack.state_dir() / "datasets" / f"{ds.schema}.json"


def _stack_manifest(ds: DatasetId) -> str:
    """Where a stack ldbench did not start keeps the manifest, next to the data: the next run may be on another
    machine (a fresh CI runner) whose local state knows nothing of the datasets already built there."""
    return f"{stack.STACK.raw_bucket}/ldbench-datasets/{ds.schema}.json"


def get_manifest(ds: DatasetId) -> dict | None:
    """The manifest of a built dataset, None if it is not built. One that cannot be read is an error, not "not built":
    building starts with dropping the tables. The local stack keeps manifests in
    $LDBENCH_HOME/state; a stack chosen by the cluster profile (Kubernetes namespace) only next to its data; an
    external stack from the environment in both. There the one next to the data counts; a local one (built before
    ldbench kept both, or by another stack of this workspace) only when the catalog has exactly its tables."""
    p = manifest_path(ds)
    if not stack.MANIFESTS_IN_STACK and not stack.STACK.shared and p.exists():
        return read_json(p)
    if stack.EXTERNAL:
        try:
            s3 = stack.s3_filesystem()
            if s3.get_file_info(_stack_manifest(ds)).type == pafs.FileType.File:
                with s3.open_input_stream(_stack_manifest(ds)) as f:
                    return json.loads(f.read())
        except (OSError, ValueError) as e:
            raise RuntimeError(f"cannot read s3://{_stack_manifest(ds)}, so it is unknown whether dataset {ds.key} is "
                               "built; nothing was changed. If it keeps failing, check the endpoint and the key (it "
                               "needs to list the bucket: without that, S3 answers a missing file with 'access "
                               f"denied'), or rebuild it with `ldbench dataset build --force`: {e}") from e
        if stack.STACK.shared and p.exists():
            manifest = read_json(p)
            why = _changed_tables(ds, manifest)
            if not why:
                return manifest
            log.info("ignoring the local manifest of %s, it is not about this stack: %s", ds.key, why)
    return None


def _differs(manifest: dict, ds: DatasetId, bench: benchmarks.Benchmark, layout: benchmarks.Layout) -> str | None:
    """What of a built dataset is not what this version of ldbench would build."""
    if manifest.get("layout") != layout.as_dict() or manifest.get("generator") != bench.generator:
        return "it was built with a different layout or generator definition"
    if stack.STACK.shared and (manifest.get("id") != ds.schema or not manifest.get("tables")):
        return "its manifest describes another dataset or no tables"
    return None


def _changed_tables(ds: DatasetId, manifest: dict) -> str | None:
    """The first table that is not at the snapshot the manifest names, asked from the external catalog itself."""
    stack.ensure_up()
    base = stack.STACK.catalog_uri_host.rstrip("/")
    r = requests.get(f"{base}/v1/config", timeout=30)
    r.raise_for_status()
    prefix = {**(r.json().get("defaults") or {}), **(r.json().get("overrides") or {})}.get("prefix")
    root = f"{base}/v1/" + (f"{quote(prefix, safe='/')}/" if prefix else "")
    for table, built in manifest["tables"].items():
        r = requests.get(f"{root}namespaces/{quote(ds.schema)}/tables/{quote(table)}", timeout=60)
        if not r.ok and r.status_code != 404:
            raise RuntimeError(f"cannot check table {ds.schema}.{table} in the external catalog: HTTP {r.status_code}")
        found = (r.json().get("metadata") or {}).get("current-snapshot-id") if r.ok else None
        if str(found) != str(built.get("snapshot_id")):
            return (f"table {ds.schema}.{table} was built as snapshot {built.get('snapshot_id')}, the catalog has "
                    + ("no such table" if r.status_code == 404 else f"snapshot {found}"))
    return None


def check_shared(ds: DatasetId, manifest: dict, bench: benchmarks.Benchmark) -> None:
    """On an external stack others can change tables: stop unless the dataset is what this ldbench builds and its
    tables are still the ones the manifest describes. Does nothing for stacks ldbench owns."""
    if not stack.STACK.shared:
        return
    why = _differs(manifest, ds, bench, bench.layout(ds.layout)) or _changed_tables(ds, manifest)
    if why:
        raise RuntimeError(f"dataset {ds.key} on the external stack does not match: {why}. Nothing was changed; if "
                           "the tables are yours, replace them with `ldbench dataset build --force`")


def list_manifests() -> list[dict]:
    d = stack.state_dir() / "datasets"
    return [read_json(p) for p in sorted(d.glob("*.json"))] if d.exists() else []


def _strip_comments(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--")).strip().rstrip(";")


def _trino_type(t: pa.DataType) -> str:
    if pa.types.is_int32(t):
        return "integer"
    if pa.types.is_int64(t):
        return "bigint"
    if pa.types.is_decimal(t):
        return f"decimal({t.precision},{t.scale})"
    if pa.types.is_string(t) or pa.types.is_large_string(t) or str(t) == "string_view":
        return "varchar"
    if pa.types.is_date32(t):
        return "date"
    if pa.types.is_float64(t):
        return "double"
    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_timestamp(t) and t.unit == "ms" and t.tz is None:
        return "timestamp(3)"
    raise ValueError(f"unsupported generated column type {t}")


@contextmanager
def _raw_data_lock(local: Path):
    """One build at a time uses the raw data in `local`; the others wait."""
    try:
        import fcntl
    except ImportError:   # Windows
        yield
        return
    local.parent.mkdir(parents=True, exist_ok=True)
    with open(local.with_name(f"{local.name}.lock"), "w") as f:
        waited = False
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not waited:
                    log.info("waiting for another build that uses the raw data in %s", local)
                waited = True
                if cancelled.wait(0.5):
                    break
        if waited and cancelled.is_set():
            raise Cancelled(f"cancelled while waiting for another build that uses the raw data in {local}")
        yield


def _clear(directory: Path) -> None:
    """Delete what is in a directory, not the directory: it may be a link or have permissions of its own."""
    (directory / "generator.json").unlink(missing_ok=True)   # first: what an interruption leaves is not complete
    for child in directory.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def generate(bench: benchmarks.Benchmark, sf: str, out: Path) -> Path:
    """Generated (TPC) or downloaded (ClickBench) raw Parquet files, one directory per table."""
    g = bench.generator
    done = out / "generator.json"   # written last: an interrupted or older generator's data is not reused
    if done.exists() and read_json(done) == g:
        log.info("reusing raw data in %s", out)
        return out
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        log.warning("deleting the raw data in %s: it is incomplete or of another generator definition", out)
        _clear(out)
    _generate(bench, sf, out, g)
    write_json(done, g)
    return out


def tool_dir(tool: str, version: str) -> Path:
    """Installed directory of a PyPI generator tool (e.g. tpcgen-cli) under $LDBENCH_HOME/tools."""
    return home() / "tools" / tool / f"{version}-{sys.implementation.cache_tag}-1"


def ensure_tool(tool: str, version: str, from_dir: Path | None = None) -> Path:
    """Install (or verify an existing install of) a PyPI generator tool and return its executable path."""
    target = tool_dir(tool, version)

    def fill(tmp: Path) -> dict:
        if from_dir is not None:
            wheels = _process.install_wheels(tmp / "site", {tool: version}, from_dir=from_dir)
        else:
            wheels = _process.install_wheels(tmp / "site", {tool: version})
        return {"kind": "pypi", "package": f"{tool}=={version}", "python": sys.implementation.cache_tag,
                "wheels": wheels}

    _process.install_build(target, fill, allow_offline_build=from_dir is not None)
    exe = target / "site" / "bin" / tool
    if not exe.is_file():
        raise ValueError(f"missing tool executable {exe}")
    return exe


def _generate(bench: benchmarks.Benchmark, sf: str, out: Path, g: dict) -> None:
    if g["tool"] == "download":
        tdir = out / g["table"]
        tdir.mkdir(exist_ok=True)
        n = int(float(sf))
        log.info("downloading %d %s file(s)", n, bench.name)
        for i in range(n):
            url = g["url"].format(i=i)
            if is_offline():
                raise OfflineError(f"offline mode forbids downloading {url}")
            target = tdir / url.rsplit("/", 1)[-1]
            with requests.get(url, stream=True, timeout=600) as r:
                r.raise_for_status()
                tmp = target.with_suffix(".part")
                with open(tmp, "wb") as f:
                    f.writelines(r.iter_content(1 << 20))
                tmp.rename(target)
        return
    if g["tool"] == "ldbench":
        # generated by a module of this package (deterministic for a scale factor), e.g. loggen.py
        log.info("generating %s SF%s with ldbench.%s", bench.name, sf, g["module"])
        importlib.import_module(f"ldbench.{g['module']}").generate(out, sf, g)
        return
    tool, version = g["tool"], g["version"]
    # A benchmark can reuse the tables of another one (`base`, `base_tables`) and add tables of its own
    # that are generated from the base keys (`hierarchies`, see hiergen.py), or turn them into others (`star`,
    # see ssbgen.py).
    base = g.get("base", bench.name)
    base_tables = g.get("base_tables") or list(bench.tables)
    log.info("generating %s SF%s with %s %s", base, sf, tool, version)
    exe = ensure_tool(tool, version)
    run([str(exe), base, "parquet", "-s", sf, "-o", str(out), "--tables", ",".join(base_tables)],
        env={"PYTHONPATH": str(exe.parents[1])})
    for table in base_tables:  # one directory per table, like the downloaded datasets
        (out / table).mkdir(exist_ok=True)
        (out / f"{table}.parquet").rename(out / table / f"{table}.parquet")
    if g.get("hierarchies"):
        log.info("generating the hierarchy tables of %s SF%s", bench.name, sf)
        hiergen.generate(out, g["hierarchies"])
    if g.get("star"):
        log.info("deriving the star schema of %s SF%s", bench.name, sf)
        ssbgen.generate(out, sf, g["star"])


def _empty_columns(bench: benchmarks.Benchmark, n: int) -> list[tuple[str, str]]:
    from .loggen import empty_table_columns

    return empty_table_columns(n)


def _table_props(tl: benchmarks.TableLayout) -> list[str]:
    def arr(cols):
        return "ARRAY[" + ", ".join(f"'{c}'" for c in cols) + "]"
    props = ["format = 'PARQUET'", "format_version = 2"]
    if tl.partitioning:
        props.append(f"partitioning = {arr(tl.partitioning)}")
    if tl.sorted_by:
        props.append(f"sorted_by = {arr(tl.sorted_by)}")
    if tl.bloom_filter_columns:
        props.append(f"parquet_bloom_filter_columns = {arr(tl.bloom_filter_columns)}")
    return props


@contextmanager
def _raw_prefix(benchmark: str, sf: str, keep: bool):
    """Where the raw files go in the storage. The loader reads and ldbench deletes them by directory, so on a shared
    stack every build has one of its own, gone at the end: another build may load the same benchmark at the same time."""
    ds_name = benchmarks.load(benchmark).dataset_name
    prefix = f"{stack.STACK.raw_bucket}/{ds_name}/sf{benchmarks.format_sf(sf)}"
    if not stack.STACK.shared:
        # An interrupted build's files are reused, but only by the same generator definition; _build() deletes them
        definition = json.dumps(benchmarks.load(ds_name).generator, sort_keys=True, default=str)
        with _raw_data_lock(home() / "data" / ds_name / f"sf{benchmarks.format_sf(sf)}.build"):   # one load at a time
            yield f"{prefix}/{hashlib.sha256(definition.encode()).hexdigest()[:12]}"
        return
    prefix += f"-{uuid.uuid4().hex[:12]}"
    try:
        yield prefix
    finally:
        try:
            s3 = stack.s3_filesystem()
            if not keep and s3.get_file_info(prefix).type == pafs.FileType.Directory:
                s3.delete_dir(prefix)
        except OSError as e:   # not worth losing a loaded dataset for
            log.warning("could not delete the raw files in s3://%s, please do: %s", prefix, e)


def _check_no_tables(q, ds: DatasetId, bench: benchmarks.Benchmark) -> None:
    """Tables without a manifest belong to someone else, or to a build that did not finish."""
    if not any(r[0] == ds.schema for r in q("SHOW SCHEMAS FROM iceberg").rows):
        return
    found = sorted({r[0] for r in q(f"SHOW TABLES FROM iceberg.{ds.schema}").rows} & set(bench.tables))
    if found:
        raise RuntimeError(f"iceberg.{ds.schema} already has tables ({', '.join(found[:5])}) but no manifest says "
                           "ldbench built them; nothing was changed. If they are yours, replace them with `ldbench "
                           "dataset build --force`")


def _dataset(benchmark: str, sf: str, layout: str | None, loader: str = DEFAULT_LOADER, tag_writer: bool = False):
    """(dataset benchmark, layout, loader if it is part of the id, id) of a dataset."""
    bench = benchmarks.load(benchmark)
    ds_bench = benchmarks.load(bench.dataset_name)
    sf = benchmarks.format_sf(sf)
    if sf not in bench.scale_factors():
        raise ValueError(f"{benchmark} has canonical queries for scale factors {bench.scale_factors()}, not {sf}")
    lay = bench.layout(layout)
    target = get_engine("trino").resolve(loader) if tag_writer else None
    return ds_bench, lay, target, DatasetId(ds_bench.name, sf, lay.name, writer_tag(target) if target else "")


def _rebuilding(ds: DatasetId) -> Path:
    """There while a dataset with a manifest is built again."""
    return manifest_path(ds).with_suffix(".rebuilding")


def _all_built(benchmark: str, sf: str, builds: list[tuple[str | None, dict]]) -> list[dict] | None:
    """The manifests of (layout, options of _build) if there is nothing to build, so nothing to wait for. Else None:
    _build() looks again when it is its turn. On a shared stack it always is."""
    out = []
    for layout, kw in builds:
        if stack.STACK.shared or kw.get("force"):
            return None
        bench, lay, _, ds = _dataset(benchmark, sf, layout, **{k: kw[k] for k in ("loader", "tag_writer") if k in kw})
        manifest = get_manifest(ds)
        if not manifest or _differs(manifest, ds, bench, lay) or _rebuilding(ds).exists():
            return None
        out.append(manifest)
    log.info("already built: %s", ", ".join(m["id"] for m in out))
    return out


def build_many(benchmark: str, sf: str, layouts: list[str | None], loaders: dict[str, str] | None = None,
               **kw) -> list[dict]:
    """Build several datasets of one benchmark and scale factor from the same raw data. `layouts` are layout
    names or "<layout>@<target name>" keys; `loaders` maps the keys written by a target to its source."""
    check_loader_memory(kw.get("resources"), kw.get("cluster"))
    keep = kw.pop("keep_raw", False)
    loaders = loaders or {}
    builds = [(key.partition("@")[0] if key else key,
               {**kw, **({"loader": loaders[key], "tag_writer": True} if key in loaders else {})}) for key in layouts]
    if (built := _all_built(benchmark, sf, builds)) is not None:
        return built
    with _raw_prefix(benchmark, sf, keep) as raw_prefix:
        return [_build(raw_prefix, benchmark, sf, layout, keep_raw=keep or i < len(builds) - 1, **options)
                for i, (layout, options) in enumerate(builds)]


def build(benchmark: str, sf: str, layout: str | None = None, *, keep_raw: bool = False, **kw) -> dict:
    """Build one dataset, unless it is there. Options: see _build."""
    check_loader_memory(kw.get("resources"), kw.get("cluster"))
    if built := _all_built(benchmark, sf, [(layout, kw)]):
        return built[0]
    with _raw_prefix(benchmark, sf, keep_raw) as raw_prefix:
        return _build(raw_prefix, benchmark, sf, layout, keep_raw=keep_raw, **kw)


def _build(raw_prefix: str, benchmark: str, sf: str, layout: str | None = None, loader: str = DEFAULT_LOADER,
           force: bool = False, keep_raw: bool = False, resources: dict | None = None,
           tag_writer: bool = False, cluster: dict | None = None) -> dict:
    """`tag_writer`: the dataset is a separate copy identified by the loader build (DatasetId.writer), for
    comparing what different engine builds write; otherwise it is the shared dataset of the pinned loader.
    `cluster`: where the loader runs (default: docker on this host). `command` and `kubernetes` clusters load their
    own data, for stacks this host's docker cannot reach (e.g. storage inside a Kubernetes namespace); a
    `loader: {workers, memory}` section sizes that loader cluster."""
    check_loader_memory(resources, cluster)
    if cluster and cluster.get("loader"):
        ld = cluster["loader"]
        cluster = {**cluster, "workers": ld.get("workers", cluster.get("workers", 0))}
        if ld.get("memory") and not resources:
            resources = {"memory": str(ld["memory"]), **({"cpus": ld["cpus"]} if ld.get("cpus") else {})}
    bench, lay, target, ds = _dataset(benchmark, sf, layout, loader, tag_writer)
    sf = ds.scale_factor
    engine = get_engine("trino")
    existing = None if force else get_manifest(ds)   # asked to rebuild: also when the manifest is damaged
    if existing:
        check_shared(ds, existing, bench)
        if not _differs(existing, ds, bench, lay):
            log.info("dataset %s already built", ds.key)
            return existing
        log.info("dataset %s was built with a different layout or generator definition; rebuilding", ds.key)
        force = True

    stack.ensure_up()
    local = home() / "data" / bench.name / f"sf{sf}"
    s3 = stack.s3_filesystem()
    schemas: dict[str, pa.Schema] = {}
    generated: dict[str, int] = {}
    with _raw_data_lock(local):
        generate(bench, sf, local)
        for table in bench.tables:
            files = sorted((local / table).glob("*.parquet"))
            if not files:
                raise RuntimeError(f"no raw data for {table} in {local / table}")
            schemas[table] = pq.read_schema(files[0])
            generated[table] = sum(pq.read_metadata(f).num_rows for f in files)
            for src in files:
                dst = f"{raw_prefix}/{table}/{src.name}"
                if s3.get_file_info(dst).type != pafs.FileType.File:
                    pafs.copy_files(str(src), dst, destination_filesystem=s3)
    log.info("raw data uploaded to s3://%s", raw_prefix)
    staging_ddl = staging_select = None
    if bench.staging:
        staging_ddl = bench.resolve_file(bench.staging["ddl"], "staging.ddl").read_text()
        staging_select = bench.resolve_file(bench.staging["select"], "staging.select").read_text()

    target = target or engine.resolve(loader)
    # Partitioned and sorted writes keep many writers open; give the loader query enough memory.
    running = engine.start(target, {"config": LOADER_CONFIG}, resources or {"memory": "10g"},
                           catalogs=("iceberg", "staging"), label="loader", cluster=cluster)
    started = time.time()
    try:
        sess = running.session("default", {})
        q = sess.execute
        if stack.STACK.shared and not force:
            _check_no_tables(q, ds, bench)
        # of this build alone on a shared stack: the staging catalog keeps its schemas in the raw bucket
        build_id = raw_prefix.partition(f"/sf{sf}-")[2]
        staging = f"staging.{ds.schema}" + (f"_{build_id}" if build_id else "")
        q(f"CREATE SCHEMA IF NOT EXISTS {staging} WITH (location = 's3://{raw_prefix}/')")
        if force:
            _rebuilding(ds).parent.mkdir(parents=True, exist_ok=True)
            _rebuilding(ds).touch()
            for table in bench.tables:
                q(f"DROP TABLE IF EXISTS iceberg.{ds.schema}.{table}")
        q(f"CREATE SCHEMA IF NOT EXISTS iceberg.{ds.schema}")
        tables = {}
        for table in bench.tables:
            q(f"DROP TABLE IF EXISTS {staging}.{table}")
            location = f"s3://{raw_prefix}/{table}/"
            if staging_ddl:
                q(_strip_comments(staging_ddl).format(table=f"{staging}.{table}", location=location))
                select = _strip_comments(staging_select).format(source=f"{staging}.{table}")
            else:
                cols = ", ".join(f"{f.name} {_trino_type(f.type)}" for f in schemas[table])
                q(f"CREATE TABLE {staging}.{table} ({cols}) WITH (format = 'PARQUET', "
                  f"external_location = '{location}')")
                select = f"SELECT * FROM {staging}.{table}"
            tl = lay.table(table)
            props = _table_props(tl)
            t0 = time.time()
            log.info("loading %s.%s (%s)", ds.schema, table, ", ".join(props[2:]) or "no layout properties")
            if tl.row_group_rows:
                q(f"SET SESSION iceberg.parquet_writer_row_group_max_row_count = {int(tl.row_group_rows)}")
            q(f"CREATE TABLE iceberg.{ds.schema}.{table} WITH ({', '.join(props)}) AS {select}")
            if tl.row_group_rows:
                q("RESET SESSION iceberg.parquet_writer_row_group_max_row_count")
            if lay.analyze or tl.analyze:
                q(f"ANALYZE iceberg.{ds.schema}.{table}")
            load_s = time.time() - t0
            actual = q(f"SELECT count(*) FROM iceberg.{ds.schema}.{table}").rows[0][0]
            if actual != generated[table]:   # not a count of the staging table: that reads the same files again
                raise RuntimeError(f"{table}: loaded {actual} rows, the generated files have {generated[table]}")
            files = q(f'SELECT count(*), sum(file_size_in_bytes) FROM iceberg.{ds.schema}."{table}$files"').rows[0]
            snap = q(f'SELECT snapshot_id FROM iceberg.{ds.schema}."{table}$snapshots" '
                     "ORDER BY committed_at DESC LIMIT 1").rows[0][0]
            ddl = q(f"SHOW CREATE TABLE iceberg.{ds.schema}.{table}").rows[0][0]
            tables[table] = {"rows": actual, "data_files": files[0], "data_bytes": files[1],
                             "snapshot_id": snap, "load_seconds": round(load_s, 2), "ddl": ddl}
            q(f"DROP TABLE {staging}.{table}")
        q(f"DROP SCHEMA IF EXISTS {staging}")
        empty = bench.generator.get("empty_tables")
        if empty:
            # many empty tables (metadata and access checks scale with the number of tables, not their rows)
            t0 = time.time()
            cols = ", ".join(f"{c} {t}" for c, t in _empty_columns(bench, int(empty["columns"])))
            for i in range(1, int(empty["count"]) + 1):
                name = f"{empty['prefix']}{i:04d}"
                if force:
                    q(f"DROP TABLE IF EXISTS iceberg.{ds.schema}.{name}")
                q(f"CREATE TABLE IF NOT EXISTS iceberg.{ds.schema}.{name} ({cols}) WITH (format = 'PARQUET', "
                  "format_version = 2)")
            log.info("created %s empty tables %s0001..%s%04d in %.1f s", empty["count"], empty["prefix"],
                     empty["prefix"], int(empty["count"]), time.time() - t0)
        sess.close()
    finally:
        running.stop()

    if not keep_raw:
        if not stack.STACK.shared:
            # the local stack has one user: also what interrupted builds of other generator definitions left
            s3.delete_dir(raw_prefix if stack.EXTERNAL else raw_prefix.rpartition("/")[0])
        try:
            with _raw_data_lock(local):
                _clear(local)
        except (OSError, Cancelled) as e:   # not worth losing a loaded dataset for
            log.warning("could not delete the raw files in %s, please do: %s", local, e)

    manifest = {
        "id": ds.schema,
        "benchmark": bench.name,
        "scale_factor": sf,
        "layout": lay.as_dict(),
        "catalog": "iceberg",
        "schema": ds.schema,
        "generator": bench.generator,
        "loader": {"spec": target.spec, "version": target.version, "image": target.image,
                   "source": target.source},
        "writer": ds.writer,
        "stack": stack.describe(),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "build_seconds": round(time.time() - started, 1),
        "tables": tables,
        **({"empty_tables": bench.generator["empty_tables"]} if bench.generator.get("empty_tables") else {}),
    }
    if not stack.MANIFESTS_IN_STACK:
        write_json(manifest_path(ds), manifest)
    if stack.EXTERNAL:
        with s3.open_output_stream(_stack_manifest(ds)) as f:
            f.write(json.dumps(manifest, indent=2, default=str).encode())
    _rebuilding(ds).unlink(missing_ok=True)
    log.info("dataset %s ready: %d tables, %.1f MB", ds.key, len(tables),
             sum(t["data_bytes"] or 0 for t in tables.values()) / 1e6)
    return manifest
