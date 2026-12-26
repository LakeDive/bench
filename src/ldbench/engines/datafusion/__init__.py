"""Apache DataFusion, the Python package, in a process of its own (engines/_process.py, worker.py).

It has no Iceberg reader of its own, so it reads the Parquet files of a table's current snapshot as what they
are. prepare_tables() makes sure that this is the same table: the files below its `data/` directory are
exactly those of the snapshot, and nothing of it needs Iceberg to be read right (deleted rows, a changed
schema).

Compared with other engines: planning reads no Iceberg metadata, and files are only skipped by the statistics
in their Parquet footers. What it uses beyond its memory pool counts for `resources.memory`, whose limit ends
the process."""

from __future__ import annotations

import base64
import re
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from sqlglot import exp
from sqlglot.dialects.postgres import Postgres

from ... import stack
from ...util import home, log
from .. import _process
from .._process import Process, ProcessSession, RunningProcess
from ..base import ResolvedTarget
from . import queryprofile

MIN_VERSION = (56, 0, 0)
# With hashes in build.json. The build has no other package: they are all that DataFusion imports.
PACKAGES = {"pyarrow": "27.0.0", "cloudpickle": "3.1.3",
            **({"typing-extensions": "4.16.0"} if sys.version_info < (3, 13) else {})}
LAYOUT = 1                 # of a build's directory; one more when an older build must not be used any longer
MEMORY_SHARE = 0.8         # of the memory for the pool; the rest is for what DataFusion does not count
TABLE_THREADS = 16
SUFFIX = ".parquet"
RETRIES_S = (1, 3)   # pauses before the check after a run is tried again
NOTE = ("reads the Parquet files of the Iceberg snapshot directly; "
        "does not use Iceberg metadata to skip files")
# Without them DataFusion misses the files in the directories of partitions and reads 0.05 as a DOUBLE.
DEFAULTS = {"datafusion.execution.listing_table_ignore_subdirectory": "false",
            "datafusion.sql_parser.parse_float_as_decimal": "true"}
# The settings a run config may change, with the values they take.
SETTINGS: dict[str, Any] = {
    "datafusion.execution.batch_size": int,
    "datafusion.execution.collect_statistics": bool,
    "datafusion.execution.parquet.bloom_filter_on_read": bool,
    "datafusion.execution.parquet.enable_page_index": bool,
    "datafusion.execution.parquet.metadata_size_hint": int,
    "datafusion.execution.parquet.pruning": bool,
    "datafusion.execution.parquet.pushdown_filters": bool,
    "datafusion.execution.parquet.reorder_filters": bool,
    "datafusion.execution.parquet.schema_force_view_types": bool,
    "datafusion.execution.target_partitions": int,
    "datafusion.optimizer.enable_dynamic_filter_pushdown": bool,
    "datafusion.optimizer.hash_join_single_partition_threshold": int,
    "datafusion.optimizer.hash_join_single_partition_threshold_rows": int,
    "datafusion.optimizer.prefer_hash_join": bool,
    "datafusion.optimizer.repartition_joins": bool,
}
WORKER = Path(__file__).with_name("worker.py")


class DataFusion(Postgres):
    """SQLGlot has no dialect of DataFusion; its SQL is close to that of PostgreSQL."""

    ROUNDS_TO_INTEGER = False   # benchmarks._refuse_by_type: CAST(2.5 AS INTEGER) cuts off

    class Generator(Postgres.Generator):
        RESERVED_KEYWORDS = frozenset({"top"})   # SELECT top.x is read as SELECT TOP n
        TRANSFORMS = Postgres.Generator.TRANSFORMS | {
            exp.DayOfWeekIso: lambda self, e: f"EXTRACT(ISODOW FROM {self.sql(e, 'this')})",
            exp.RegexpLike: lambda self, e: self.matches(e),
            exp.TimeToStr: lambda self, e: self.time_to_text(e),
            exp.UnixToTime: lambda self, e: self.refuse("from_unixtime, which has a time zone in Trino"),
        }

        def refuse(self, why: str) -> str:
            self.unsupported(why)
            return ""

        def literal_sql(self, expression: exp.Literal) -> str:
            """1e0 is a DOUBLE in Trino. DataFusion would read a DECIMAL, as it should for 1.0."""
            if not expression.is_string and "e" in expression.name.lower():
                return f"CAST('{expression.name}' AS DOUBLE)"
            return super().literal_sql(expression)

        def like_sql(self, expression: exp.Like) -> str:
            r"""Without ESCAPE a \ is like any other character in Trino. In DataFusion it escapes the next."""
            pattern = expression.expression
            if not isinstance(expression.parent, exp.Escape):
                if not isinstance(pattern, exp.Literal):
                    return self.refuse("LIKE with a pattern that is no constant and may have a backslash")
                expression = expression.copy()
                expression.set("expression", exp.Literal.string(pattern.name.replace("\\", "\\\\")))
            return super().like_sql(expression)

        def matches(self, expression: exp.RegexpLike) -> str:
            if "\\\\" in expression.expression.name:   # DataFusion makes a LIKE of it, but does not escape it
                return self.refuse("a regular expression that looks for a backslash")
            return self.binary(expression, "~")

        def cast_sql(self, expression: exp.Cast, safe_prefix: str | None = None) -> str:
            if expression.is_type(exp.DataType.Type.TIMESTAMPTZ):
                return self.refuse("a time zone: DataFusion makes it a TIMESTAMP in UTC")
            return super().cast_sql(expression, safe_prefix)

        def time_to_text(self, expression: exp.TimeToStr) -> str:
            """to_char() takes the codes of strftime, as SQLGlot has them. Only those that were compared with
            Trino; no letters outside of a code."""
            text = expression.args["format"]
            if not isinstance(text, exp.Literal) or not re.fullmatch(r"(%[YmdHMS]|[^%A-Za-z])*", text.name):
                return self.refuse("a date format with more than year, month, day, hour, minute and second")
            return self.func("TO_CHAR", expression.this, text)

        def cte_sql(self, expression: exp.CTE) -> str:
            """DataFusion wants different names for the columns of a SELECT, also when the CTE names them. So
            `t(a, b) AS (SELECT x, x ...)` gets these names in its SELECTs too. Not where a clause could mean
            the new name instead of a column of the table; that includes a UNION that is sorted."""
            names = expression.args["alias"].columns
            for select in _branches(expression.this):
                columns = select.expressions
                clauses = any(select.args.get(k) for k in ("group", "having", "order", "distinct", "qualify"))
                if len(names) == len(columns) and not clauses and not any(c.is_star for c in columns):
                    named = [exp.alias_(c.unalias(), name.copy()) for c, name in zip(columns, names)]
                    select.set("expressions", named)
            return super().cte_sql(expression)


def _branches(query: exp.Expression) -> list[exp.Select]:
    """The SELECTs whose rows a query returns: several with UNION and the like, none when that is sorted."""
    if isinstance(query, exp.SetOperation) and query.args.get("order"):
        return []
    if isinstance(query, exp.SetOperation):
        return [*_branches(query.left), *_branches(query.right)]
    return [query] if isinstance(query, exp.Select) else []


# ---------------------------------------------------------------- targets
def _checked_version(spec: str) -> str:
    if not _process.RELEASE.fullmatch(spec) or tuple(map(int, spec.split("."))) < MIN_VERSION:
        raise ValueError(f"DataFusion targets are a release of the Python package from "
                         f"{'.'.join(map(str, MIN_VERSION))} on, or `latest`, not {spec!r}")
    return spec


def _build_dir(version: str) -> Path:
    return home() / "datafusion" / f"{version}-{sys.implementation.cache_tag}-{LAYOUT}"


def packages_for(version: str) -> dict[str, str]:
    """Exact Python packages required to run DataFusion `version`."""
    return {"datafusion": version, **PACKAGES}


def _install(version: str, recorded: dict[str, str] | None = None, from_dir: Path | None = None) -> dict:
    def fill(tmp: Path) -> dict:
        pkgs = packages_for(version)
        if from_dir is not None:
            wheels = _process.install_wheels(tmp / "site", pkgs, recorded, from_dir=from_dir)
        else:
            wheels = _process.install_wheels(tmp / "site", pkgs, recorded)
        with tempfile.TemporaryDirectory(dir=tmp) as d:
            p = Process("DataFusion", WORKER, tmp / "site", Path(d))
            try:
                found = p.ask("start", temp_directory=d)["version"]
            finally:
                p.stop()
        if found != version:
            raise RuntimeError(f"the package datafusion {version} contains DataFusion {found}")
        return {"kind": "pypi", "package": f"datafusion=={version}", "python": sys.implementation.cache_tag,
                "wheels": wheels}

    return _process.install_build(_build_dir(version), fill, recorded, allow_offline_build=from_dir is not None)


# ---------------------------------------------------------------- tables
def _pyiceberg():
    try:
        from pyiceberg.catalog import rest
    except ImportError as e:
        raise ValueError("DataFusion needs PyIceberg to find the files of a table: "
                         "uv sync --extra datafusion") from e
    return rest


def _catalog():
    s = stack.STACK
    keys = {"s3.access-key-id": s.access_key, "s3.secret-access-key": s.secret_key,
            "s3.session-token": s.session_token, "s3.endpoint": s.s3_endpoint_host}
    return _pyiceberg().RestCatalog("ldbench", uri=s.catalog_uri_host, **{
        "s3.region": s.region, "s3.force-virtual-addressing": str(not s.path_style).lower(),
        **{k: v for k, v in keys.items() if v}})


def _load(schema: str) -> dict[str, Any]:
    """Table name -> PyIceberg's table."""
    catalog = _catalog()
    with ThreadPoolExecutor(TABLE_THREADS) as pool:
        return {t.name()[-1]: t for t in pool.map(catalog.load_table, catalog.list_tables(schema))}


def _data_directory(table) -> str:
    return table.location().rstrip("/") + "/data/"


def _resolve(table, listed: dict[str, tuple[int, int]]) -> dict:
    """What worker.register() gets: the directory with the files, or the schema of an empty table."""
    snapshot = table.current_snapshot()
    if not snapshot or snapshot.summary and snapshot.summary["total-data-files"] == "0":
        from pyiceberg.io.pyarrow import schema_to_pyarrow

        schema = schema_to_pyarrow(table.schema(), include_field_ids=False)
        return {"schema": base64.b64encode(schema.serialize()).decode()}
    if why := _unreadable(table, {path: size for path, (size, _) in listed.items()}):
        raise _refused(table, why)
    return {"files": _data_directory(table)}


def _refused(table, why: str) -> ValueError:
    name = ".".join(table.name())
    return ValueError(f"DataFusion cannot read the table {name} as plain Parquet files: {why}")


def _unreadable(table, listed: dict[str, int]) -> str | None:
    files = {}
    for task in table.scan().plan_files():
        file = task.file
        files[file.file_path] = file.file_size_in_bytes
        if task.delete_files:
            return "it has delete files"
        if file.file_format.name != "PARQUET":
            return f"it has {file.file_format.name} files"
        if not file.file_path.startswith(_data_directory(table)):
            return "it has files outside of its data directory"
        if not file.file_path.endswith(SUFFIX):   # DataFusion leaves them out without an error
            return f"it has a file whose name does not end in {SUFFIX}"
    if files != listed:
        return "its data directory has other files than its current snapshot"
    return None


def _listing(directory: str) -> dict[str, tuple[int, int]]:
    """The files in the directory: path -> size and time of the last change."""
    from pyarrow import fs

    selector = fs.FileSelector(directory.partition("://")[2], recursive=True, allow_not_found=True)
    found = stack.s3_filesystem().get_file_info(selector)
    return {f"s3://{f.path}": (f.size, f.mtime_ns) for f in found if f.type == fs.FileType.File}


def _check_columns(table, path: str) -> None:
    """DataFusion finds columns by their names in the file, Iceberg by the IDs there. They mean the same when
    the file has exactly the columns of the table: IDs, names, types and order. The history of the schema
    cannot tell, because old schemas can be removed from the metadata."""
    import pyarrow.parquet as pq
    from pyiceberg.io.pyarrow import pyarrow_to_schema

    try:
        columns = pq.read_schema(path.partition("://")[2], filesystem=stack.s3_filesystem())
    except Exception as e:
        raise _refused(table, f"cannot read the footer of {path}: {e}") from e
    try:
        found = _columns(pyarrow_to_schema(columns).as_struct())
    except ValueError:
        raise _refused(table, f"the columns in {path} have no field IDs") from None
    except Exception as e:   # a type that PyIceberg does not know, such as a TIMESTAMP with nanoseconds
        raise _refused(table, f"cannot compare the columns in {path}: {e}") from e
    if found != _columns(table.schema().as_struct()):
        raise _refused(table, f"{path} has other columns than the table: another name, type or order")


def _columns(of) -> Any:
    """A type of Iceberg without what is no matter here: whether a column may be NULL, and its comment."""
    from pyiceberg.types import ListType, MapType, StructType

    if isinstance(of, StructType):
        return [(f.field_id, f.name, _columns(f.field_type)) for f in of.fields]
    if isinstance(of, ListType):
        return of.element_id, _columns(of.element_type)
    if isinstance(of, MapType):
        return of.key_id, _columns(of.key_type), of.value_id, _columns(of.value_type)
    return str(of)


# ---------------------------------------------------------------- the engine
class Session(ProcessSession):
    def explain(self, sql: str) -> str:
        return _without_files(super().explain(sql))

    def query_profile(self, sql: str) -> dict:
        tables = self.running.request["tables"].get(self.schema) or {}
        names = {t["files"].partition("://")[2].partition("/")[2]: name
                 for name, t in tables.items() if "files" in t}
        return queryprofile.query_profile(self.profile(sql), names, self.running.target.version)


class RunningDataFusion(RunningProcess):
    session_class = Session


def _without_files(plan: str) -> str:
    """The plan without the addresses and sizes of the files, only with the number of groups that are read at
    once."""
    files = r"file_groups=\{(\d+) groups?: \[.*?\]\}(?=, |$)"
    return re.sub(files, r"file_groups=\1", plan, flags=re.MULTILINE)


def plan_joins(text: str) -> dict[str, int]:
    """Join operators by kind and distribution: `InnerHashJoin[Partitioned]`."""
    joins = Counter()
    for name, args in re.findall(r"^\s*(\w+Join)Exec(?:: (.*))?$", text, re.MULTILINE):
        kind, mode = (re.search(rf"\b{key}=(\w+)", args) for key in ("join_type", "mode"))
        joins[(kind[1] if kind else "") + name + (f"[{mode[1]}]" if mode else "")] += 1
    return dict(joins)


class DataFusionEngine:
    name = "datafusion"
    sql_dialect = "datafusion"
    capabilities = frozenset({"explain", "query_profile", "concurrent_sessions", "command", "storage_proxy"})
    single_node = True
    release = _process.RELEASE

    def __init__(self) -> None:
        self._latest: str | None = None
        self._lock = threading.Lock()
        self._tables: dict[str, dict[str, dict]] = {}       # schema -> table -> _resolve()
        self._states: dict[str, dict[str, tuple]] = {}      # schema -> table -> _state()
        self._resolution_ms = 0.0

    def check_stack(self, cluster: dict | None = None) -> None:
        self._storage(cluster)
        _pyiceberg()

    @staticmethod
    def _storage(cluster: dict | None = None) -> dict[str, Any]:
        s = _process.storage("DataFusion", cluster)
        if s["s3_endpoint"] and not s["path_style"]:
            raise ValueError("DataFusion only reaches an S3 endpoint with addresses in path style "
                             "(LDBENCH_S3_PATH_STYLE=true)")
        return {**s, "bucket": stack.STACK.warehouse_bucket}

    def resolve(self, spec: str, recorded: dict[str, str] | None = None,
                from_dir: Path | None = None) -> ResolvedTarget:
        version = str(spec).strip()
        if version == "latest":
            with self._lock:
                version = self._latest = self._latest or _process.latest_release("datafusion")
        ver = _checked_version(version)
        build = _install(ver, recorded, from_dir=from_dir) if from_dir is not None else _install(ver, recorded)
        return ResolvedTarget(self.name, spec, None, version, None, build)

    def prepare_tables(self, schemas: list[str]) -> None:
        started = time.perf_counter()
        for schema in schemas:
            tables = _load(schema)
            with ThreadPoolExecutor(TABLE_THREADS) as pool:
                state = self._states[schema] = self._state(tables, pool)
                resolved = pool.map(_resolve, tables.values(), (listed for _, listed in state.values()))
                self._tables[schema] = dict(zip(tables, resolved))
                files = [(tables[name], path) for name, (_, listed) in state.items() for path in listed
                         if "files" in self._tables[schema][name]]
                list(pool.map(lambda file: _check_columns(*file), files))
        self._resolution_ms = (time.perf_counter() - started) * 1000

    @staticmethod
    def _state(tables: dict[str, Any], pool: ThreadPoolExecutor) -> dict[str, tuple[str, dict]]:
        """Table -> the address of its metadata, and the files in its data directory."""
        found = pool.map(lambda t: _listing(_data_directory(t)), tables.values())
        return {name: (t.metadata_location, files) for (name, t), files in zip(tables.items(), found)}

    def tables_changed(self, schemas: list[str]) -> str | None:
        for pause in (*RETRIES_S, None):
            try:
                return self._changed(schemas)
            except Exception as e:   # one lost request is no reason to lose the results of a run
                if pause is None:
                    raise
                log.warning("cannot check the tables, trying again in %s s: %s", pause, type(e).__name__)
                time.sleep(pause)

    def _changed(self, schemas: list[str]) -> str | None:
        for schema in schemas:
            with ThreadPoolExecutor(TABLE_THREADS) as pool:
                now = self._state(_load(schema), pool)
            before = self._states[schema]
            if changed := sorted(t for t in now.keys() | before.keys() if now.get(t) != before.get(t)):
                return (f"{schema}.{changed[0]} changed during the run, "
                        "and DataFusion may have read files of both states")
        return None

    def check_config(self, overrides: dict[str, Any]) -> dict[str, str]:
        """The settings of a target or variant as texts; ValueError when a run config must not have them."""
        _process.check_start("DataFusion", overrides)
        return _process.checked_settings("DataFusion", SETTINGS, overrides.get("config") or {})

    def start(self, target: ResolvedTarget, overrides: dict[str, Any], resources: dict[str, Any], *,
              cluster: dict[str, Any] | None = None, catalogs: tuple[str, ...] = ("iceberg",),
              label: str = "run", access_control: dict[str, Any] | None = None) -> RunningDataFusion:
        _process.check_start("DataFusion", overrides, cluster, catalogs, access_control)
        settings = self.check_config(overrides)
        memory, cpus = resources.get("memory"), resources.get("cpus")
        limit = _process.memory_bytes(memory) if memory else None
        storage = self._storage(cluster)
        workdir = home() / "engines" / re.sub(r"[^A-Za-z0-9._-]", "_", label)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "datafusion.log").unlink(missing_ok=True)
        build = _build_dir(target.version)
        with _process.place(self.name, "DataFusion", target, WORKER, build, workdir, cluster, resources,
                            label) as place:
            cpu_ids = place.cpu_ids(cpus, "DataFusion") if cpus else None
            if cpu_ids:
                settings = {"datafusion.execution.target_partitions": str(len(cpu_ids)), **settings}
            request = {
                "cpus": cpu_ids, "settings": {**DEFAULTS, **settings}, "report": [*DEFAULTS, *SETTINGS],
                "pool": int((limit or place.machine_memory()) * MEMORY_SHARE),
                "spill_limit": place.spill_limit(limit), "storage": storage, "tables": self._tables}
            log.info("starting DataFusion %s", target.version)
            running = RunningDataFusion(target, "DataFusion", WORKER, build / "site", workdir, request,
                                        {"memory": memory, "cpus": cpus}, limit, place)
        running.effective_config.update(notes=[NOTE], table_resolution_ms=round(self._resolution_ms, 1))
        return running

    plan_joins = staticmethod(plan_joins)


ENGINE = DataFusionEngine()
