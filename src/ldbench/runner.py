"""Execute a run: every target x variant against one dataset, with warmup, repetitions and
rounds, collecting timings, engine metrics, plans and validation into one results file."""

from __future__ import annotations

import re
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import (
    __version__,
    benchmarks,
    command_cluster,
    cpumeter,
    dataset,
    machine,
    progress,
    runconfig,
    stack,
    timeuse,
    validate,
)
from .engines import get as get_engine
from .engines.base import Engine, ResolvedTarget, RunningEngine
from .masking import mask_text, mask_tree
from .plans import plan_record
from .runconfig import RunConfig, TargetSpec, Variant, access_family, access_settings, merged_overrides
from .stack import mask_secrets
from .stats import summarize
from .telemetry import HarnessSampler, seconds
from .util import PACKAGE_DIR, is_offline, log, run, sha256_text, stable_hash, write_json

RESULTS_SCHEMA_VERSION = 1
RESULT_ROWS_KEPT = 1000
CANCEL_AGAIN_S = 0.5
ENGINE_ROWS_COMPARED = 200_000   # rows of one query kept in memory to compare engines cell by cell


def _telemetry_setting(value) -> dict | None:
    """`telemetry:` of a run config: true, false, or {interval: 5s}."""
    if not value:
        return None
    return {"interval": "5s"} if value is True else dict(value)


def _read_build_info(pkg_dir: Path) -> tuple[str | None, bool]:
    """Read built-in commit metadata written by hatch_build.py when the package was built."""
    info_file = pkg_dir / "_build_info.py"
    if not info_file.is_file():
        return None, False
    ns: dict[str, Any] = {}
    try:
        exec(compile(info_file.read_text(encoding="utf-8"), str(info_file), "exec"), {"__builtins__": {}}, ns)  # noqa: S102
    except Exception:  # noqa: BLE001
        return None, False
    commit = ns.get("COMMIT")
    return (str(commit).strip() if isinstance(commit, str) and commit.strip() else None), bool(ns.get("DIRTY"))


def _is_ldbench_checkout(pkg_dir: Path) -> Path | None:
    """Return the ldbench git checkout root iff `pkg_dir` is `<root>/src/ldbench` and `<root>` is the git toplevel
    of `lakedive-bench` (never a surrounding repository)."""
    try:
        resolved = pkg_dir.resolve()
        if resolved.name != "ldbench" or resolved.parent.name != "src":
            return None
        expected_root = resolved.parents[1]
        pyproject = expected_root / "pyproject.toml"
        if not pyproject.is_file() or 'name = "lakedive-bench"' not in pyproject.read_text(encoding="utf-8"):
            return None
        top = run(["git", "-C", str(resolved), "rev-parse", "--show-toplevel"], capture=True, check=False)
        if top.returncode != 0:
            return None
        if Path((top.stdout or "").strip()).resolve() != expected_root:
            return None
        return expected_root
    except (OSError, IndexError):
        return None


def _harness_info(package_dir: Path | None = None) -> dict:
    pkg_dir = (package_dir or PACKAGE_DIR).resolve()
    root = _is_ldbench_checkout(pkg_dir)
    if root is not None:
        out = run(["git", "-C", str(root), "rev-parse", "HEAD"], capture=True, check=False)
        dirty = run(["git", "-C", str(root), "status", "--porcelain"], capture=True, check=False)
        commit = (out.stdout or "").strip() if out.returncode == 0 else ""
        if commit:
            return {"version": __version__, "commit": commit, "dirty": bool((dirty.stdout or "").strip())}
    commit, dirty = _read_build_info(pkg_dir)
    return {"version": __version__, "commit": commit or "unknown", "dirty": dirty if commit else False}


def _sum_stats(parts: list[dict]) -> dict:
    out: dict[str, Any] = {}
    for p in parts:
        for k, v in p.items():
            if isinstance(v, (int, float)):
                out[k] = out.get(k, 0) + v
            elif k == "inputs":
                out.setdefault("inputs", []).extend(v)
    return out


@dataclass
class QueryRecord:
    config_id: str
    query: str
    sql: str
    override: dict | None
    translated: dict | None = None   # how the SQL was made for another dialect (benchmarks.translate)
    executions: list[dict] = field(default_factory=list)
    status: str = "ok"
    error: str | None = None
    validation: dict | None = None
    result: dict | None = None
    plan: dict | None = None
    keep_rows: bool = False          # the run has several engines: keep `rows` for compare_engines()
    rows: list[list] | None = None   # rows of the first execution (validate.exact_cell)

    def as_dict(self) -> dict:
        measured = [e for e in self.executions if not e["warmup"] and e.get("ok")]
        summary = {"wall_ms": summarize([e["wall_ms"] for e in measured])}
        # every numeric engine statistic gets a summary, so any metric can be compared
        keys = sorted({k for e in measured for k, v in e["stats"].items() if isinstance(v, (int, float))})
        for m in keys:
            s = summarize([e["stats"][m] for e in measured if isinstance(e["stats"].get(m), (int, float))])
            if s:
                summary[m] = s
        return {
            "config_id": self.config_id, "query": self.query, "status": self.status, "error": self.error,
            "sql_sha256": sha256_text(self.sql)[:16], "sql": self.sql, "override": self.override,
            **({"translated": self.translated} if self.translated else {}),
            "validation": self.validation, "result": self.result, "plan": self.plan,
            "summary": summary, "executions": self.executions,
        }


# Errors that only mean "the cluster is still settling" (seen right after startup on some
# versions); the statement is retried and the attempt is not measured.
TRANSIENT_ERRORS = ("NO_NODES_AVAILABLE",)
TRANSIENT_ATTEMPTS, TRANSIENT_PAUSE = 6, 5


def is_transient(e: Exception) -> bool:
    return any(t in str(e) for t in TRANSIENT_ERRORS)


def _execute_statement(session, stmt: str, clock: timeuse.Clock, part: str):
    for attempt in range(TRANSIENT_ATTEMPTS):
        try:
            with clock.part(part):
                r = session.execute(stmt)
                clock.switch("statistics", r.wall_ms / 1000)   # what the client did after the last row
                return r
        except Exception as e:
            if attempt == TRANSIENT_ATTEMPTS - 1 or not is_transient(e):
                raise
            log.info("transient error (%s), retrying", mask_secrets(str(e))[:120])
            time.sleep(TRANSIENT_PAUSE)


RETURNS_ROWS = re.compile(r"^\s*(with|select|\()", re.IGNORECASE)   # and can be explained and profiled
HAS_ANSWER = re.compile(r"^\s*(with|select|show|\()", re.IGNORECASE)   # rows that are part of the result


def _execute_query(session, q: benchmarks.Query, clock: timeuse.Clock,
                   part: str) -> tuple[float, dict, list[list[tuple]], list[str]]:
    wall, stats, result_sets, ids = 0.0, [], [], []
    for stmt in q.statements:
        r = _execute_statement(session, stmt, clock, part)
        wall += r.wall_ms
        stats.append(r.engine_stats)
        if r.query_id:
            ids.append(r.query_id)
        if r.columns and HAS_ANSWER.match(stmt):
            result_sets.append(r.rows or [])
    return wall, _sum_stats(stats), result_sets, ids


def _capture_plan(engine: Engine, session, q: benchmarks.Query) -> dict | None:
    texts = []
    for stmt in q.statements:
        if RETURNS_ROWS.match(stmt):
            texts.append(session.explain(stmt) or "")
        else:
            session.execute(stmt, fetch=False)  # e.g. CREATE VIEW in TPC-H Q15
    if not texts:
        return None
    return plan_record(engine, "\n\n".join(texts))


def _dataset_summary(manifest: dict) -> dict:
    out = dict(manifest)  # includes SHOW CREATE TABLE per table, so the applied layout is visible
    if stack.STACK.shared and "stack" in out:   # older manifests name the local stack's images whatever they ran on
        out["stack"] = stack.describe()
    return out


# ---------------------------------------------------------------- one configuration (shared by every run kind)
class _TimeLimit:
    """A session of an engine without a setting for the query timeout: the core cancels its statements. cancel()
    may fail or come before the engine knows the statement, so it is repeated until execute() is back. A statement
    that took longer than the limit is a timeout, also when it returned rows: a TimeoutError with `time_limit_s`."""

    def __init__(self, session, limit_s: float):
        self._session, self._limit_s = session, limit_s

    def __getattr__(self, name: str):
        return getattr(self._session, name)

    def execute(self, sql: str, fetch: bool = True):
        return self._limited(self._session.execute, sql, fetch)

    def query_profile(self, sql: str) -> dict:
        return self._limited(self._session.query_profile, sql)

    def _limited(self, run, *args):
        lock, done, started = threading.Lock(), threading.Event(), time.monotonic()

        def watch() -> None:
            wait_s, attempt = self._limit_s, 0
            while not done.wait(wait_s):
                with lock:   # never reaches the statement after this one
                    if done.is_set():
                        return
                    try:
                        self._session.cancel()
                    except Exception as e:  # noqa: BLE001 - tried again
                        log.warning("cancel of a query over the time limit failed: %s", mask_secrets(str(e))[:300])
                attempt += 1
                wait_s = min(CANCEL_AGAIN_S * attempt, 10)
                if attempt % 10 == 0:
                    log.warning("a query still runs after %d calls of cancel()", attempt)

        threading.Thread(target=watch, daemon=True).start()
        result = error = None
        try:
            result = run(*args)
        except Exception as e:  # noqa: BLE001 - raised below
            error = e
        finally:
            took = time.monotonic() - started
            with lock:
                done.set()
        if took > self._limit_s:
            reached = TimeoutError(f"cancelled: the query ran longer than {self._limit_s:g} s")
            reached.time_limit_s = self._limit_s
            raise reached from error
        if error:
            raise error
        return result


class Configuration:
    """A started cluster for one target x variant x layout: its settings, the record that goes into
    result.json `configurations`, sessions per user and, when asked for, the telemetry sampler."""

    def __init__(self, config_id: str, engine: Engine, running: RunningEngine, schema: str | None, props: dict,
                 access_mode: str | None, record: dict, limit_s: float | None = None):
        """`limit_s`: cancel statements after this time (None: `props` hold the engine's own limit)."""
        self.id = config_id
        self.engine = engine
        self.running = running
        self.limit_s = limit_s
        self.schema = schema
        self.props = props
        self.access_mode = access_mode
        self.record = record
        self.cpu_meter: cpumeter.CpuMeter | None = None
        self.storage_proxy = None   # storageproxy.Proxy while one runs
        self.clock = timeuse.Clock()   # the run's, when it records its time_use
        self.telemetry: list[dict] = []
        self.telemetry_info: dict = {}
        self.sampler = None
        self._sessions: dict = {}   # those of session()
        self._extra: list = []
        self._lock = threading.Lock()

    def supports(self, capability: str) -> bool:
        """Whether the engine has the capability a run asks for; one it lacks is recorded, not failed or zero."""
        if capability in self.engine.capabilities:
            return True
        missing = self.record.setdefault("not_supported", [])
        if capability not in missing:
            missing.append(capability)
        return False

    def session(self, user: str | None = None):
        """The cached session of `user` (one per user: with access control the user selects row filters and
        column masks). For one thread; concurrent drivers use open_session()."""
        if user not in self._sessions:
            self._sessions[user] = self.open_session(user)
        return self._sessions[user]

    def open_session(self, user: str | None = None, **trino):
        """A session of its own that the caller closes, e.g. one per virtual user. `trino` are the arguments that
        only RunningTrino.session has (identity, impersonate, query_info), for a replay."""
        s = self.running.session(self.schema, self.props, user, **trino)
        return _TimeLimit(s, self.limit_s) if self.limit_s else s

    def new_session(self, user: str | None = None, **trino):
        """open_session() that is closed with the configuration."""
        s = self.open_session(user, **trino)
        with self._lock:
            self._extra.append(s)
        return s

    def restarts(self) -> list[str]:
        """Why the engine ended and was started again, so far (RunningEngine.effective_config)."""
        return list((self.running.effective_config or {}).get("restarts") or [])

    def opa_request_count(self) -> int | None:
        return self.running.opa_request_count() if hasattr(self.running, "opa_request_count") else None

    def close(self) -> None:
        for s in [*self._sessions.values(), *self._extra]:
            try:
                s.close()
            except Exception as e:  # noqa: BLE001
                log.debug("session close: %s", e)


@contextmanager
def open_configuration(config_id: str, t: TargetSpec, v: Variant, target: ResolvedTarget,
                       bench: benchmarks.Benchmark, cluster: dict, resources: dict, timeout: str,
                       schema: str | None, access_mode: str | None, layout: str | None = None,
                       monitoring: bool = False, label: str | None = None,
                       telemetry: dict | None = None, extra_session: dict | None = None,
                       cluster_profile: dict | None = None, storage_proxy: dict | None = None,
                       setting_sources: dict | None = None):
    """Start a fresh cluster with the configuration's settings (benchmark < target < variant), yield it, stop it.
    `telemetry` ({interval: 5s}) samples the cluster in the background while the block runs; with `harness: true` an
    engine without telemetry still gets samples of the harness itself. It and `monitoring` (the profile pass) add the
    catalogs the engine needs for it (Trino: jmx) on clusters ldbench starts.
    `cluster_profile` ({annotations, base}) records what the cluster shows about itself plus what the user provided.
    `storage_proxy` ({delay, round, count}) puts the storage proxy between the engine and the storage."""
    if storage_proxy:
        from . import storageproxy

        with (storageproxy.running(storage_proxy.get("delay"), storage_proxy.get("round", 0),
                                   storage_proxy.get("count", False), cluster=cluster,
                                   host_engine=target.image is None) as proxy,
              open_configuration(config_id, t, v, target, bench, cluster, resources, timeout, schema, access_mode,
                                 layout, monitoring, label, telemetry, extra_session, cluster_profile,
                                 setting_sources=setting_sources) as conf):
            conf.storage_proxy = proxy
            yield conf
        return
    ov = merged_overrides(t, v, bench.engine_overrides(t.engine))
    merged_sources = {**(setting_sources or {}), **ov.setting_sources}
    engine = get_engine(t.engine)
    catalogs = ("iceberg", *(getattr(engine, "monitoring_catalogs", ()) if telemetry or monitoring else ()))
    not_applied: dict = {}
    if (cluster or {}).get("type") == "external":
        # an existing cluster keeps its own config, catalogs, JVM and resource groups: only session properties
        # apply; what the benchmark or variant would have set is recorded instead of failing the run
        not_applied = {k: v for k, v in ov.as_dict().items() if k != "session"}
        ov = runconfig.Overrides(session=ov.session, setting_sources=ov.setting_sources)
    limit = engine.timeout_settings(timeout) if hasattr(engine, "timeout_settings") else None
    limit_s = None if limit else seconds(timeout)
    conf = sampler = None
    running = engine.start(target, ov.as_dict(), resources, catalogs=catalogs, label=label or config_id,
                           cluster=cluster, access_control=access_settings(bench, access_mode, t.engine))
    try:
        props = {**(limit or {}), **ov.session, **(extra_session or {})}
        effective_config = running.effective_config
        version, version_number = target.version, target.version_number
        if version == "external":
            version = ((effective_config or {}).get("cluster") or {}).get("version") or "unknown"
        if version_number is None and engine.name == "trino":   # other engines number their versions differently
            version_number = _version_number(version)
        record = {
            "id": config_id, "target": t.name, "variant": v.name, "layout": layout, "engine": t.engine,
            "target_spec": t.source, "version": version, "version_number": version_number,
            "image": target.image, "source": target.source,
            "variant_description": v.description, "overrides": mask_tree(ov.as_dict()),
            **({"setting_sources": {k: mask_tree(v) for k, v in merged_sources.items()}} if merged_sources else {}),
            "session": props, "access_control": access_mode,
            "effective_config": effective_config,
        }
        if not_applied:
            record["overrides_not_applied"] = mask_tree(not_applied)
        if bench.overrides and not bench.engine_overrides(t.engine):
            record["benchmark_settings_not_applied"] = bench.overrides
        conf = Configuration(config_id, engine, running, schema, props, access_mode, record, limit_s=limit_s)
        meter, meter_meta = cpumeter.from_engine(running)
        conf.cpu_meter = meter
        record["cpu_meter"] = meter_meta
        if cluster_profile is not None:
            from . import clusterprofile

            record["cluster_profile"] = clusterprofile.build(running if conf.supports("cluster_profile") else None,
                                                             cluster_profile.get("annotations"),
                                                             cluster_profile.get("base"))
        if telemetry:
            interval = telemetry.get("interval", "5s")
            if conf.supports("telemetry"):
                sampler = running.sampler(interval)
            elif telemetry.get("harness"):
                sampler = HarnessSampler(interval)
        if sampler:
            sampler.start()
            conf.sampler = sampler
        yield conf
    finally:
        if sampler:
            sampler.stop()
            conf.telemetry, conf.telemetry_info = sampler.samples, sampler.info()
        if conf:
            conf.close()
        running.stop()


def _version_number(version: str | None) -> int | None:
    m = re.match(r"^(\d{3,4})", str(version or ""))
    return int(m.group(1)) if m else None


def _capture_query_plan(conf: Configuration, session, q: benchmarks.Query, rec: QueryRecord) -> None:
    try:
        with conf.clock.part("plans"):
            rec.plan = _capture_plan(conf.engine, session, q)
    except Exception as e:  # noqa: BLE001
        rec.plan = {"error": mask_secrets(str(e))[:1000]}


def measure_query(conf: Configuration, bench: benchmarks.Benchmark, q: benchmarks.Query, rec: QueryRecord,
                  rnd: int, warmup: int, repetitions: int, capture_plans: bool, sf: str,
                  plans_timing: str = "after") -> None:
    """Warmup and measured executions of one query on one configuration, with plan capture (once, after the last
    timed execution by default so EXPLAIN never warms metadata before the first run) and answer validation (first
    execution). Errors end the query's executions in this configuration."""
    session = conf.session(q.user)
    if capture_plans and plans_timing == "before" and rec.plan is None and conf.supports("explain"):
        _capture_query_plan(conf, session, q, rec)
    for i in range(warmup + repetitions):
        warm = i < warmup
        opa_before = conf.opa_request_count()
        cpu_before = conf.cpu_meter.sample() if conf.cpu_meter else None
        engine_cpu: dict[str, Any] | None = None
        try:
            wall, stats, result_sets, ids = _execute_query(session, q, conf.clock,
                                                           "warmup" if warm else "measured")
            opa_after = conf.opa_request_count() if opa_before is not None else None
            if opa_after is not None:  # policy queries this query sent to OPA
                stats["opa_requests"] = opa_after - opa_before
                if (memory := conf.running.opa_memory_bytes() if hasattr(conf.running, "opa_memory_bytes") else None):
                    stats["opa_memory_bytes"] = memory
            if cpu_before is not None and conf.cpu_meter is not None:
                cpu_after = conf.cpu_meter.sample()
                diff = conf.cpu_meter.diff(cpu_before, cpu_after)
                if diff["ok"]:
                    stats["engine_cpu_ms"] = diff["engine_cpu_ms"]
                    engine_cpu = {"ms": diff["engine_cpu_ms"], "by_role": diff["by_role"],
                                  "targets": diff["targets"]}
                else:
                    engine_cpu = {"invalid": True, "reason": diff["reason"]}
                    log.warning("%s %s engine CPU invalid: %s", conf.id, q.id, diff["reason"])
        except Exception as e:  # noqa: BLE001
            rec.status, rec.error = "error", mask_secrets(str(e))[:2000]
            rec.executions.append({"round": rnd, "rep": i, "warmup": warm, "ok": False})
            log.warning("%s %s failed: %s", conf.id, q.id, rec.error[:300])
            return
        exec_rec: dict[str, Any] = {"round": rnd, "rep": i, "warmup": warm, "ok": True,
                                    "wall_ms": round(wall, 3), "query_ids": ids, "stats": stats}
        if engine_cpu is not None:
            exec_rec["engine_cpu"] = engine_cpu
        rec.executions.append(exec_rec)
        if rec.validation is None:
            with conf.clock.part("results"):
                _check_result(bench, q, rec, sf, result_sets)
    if capture_plans and plans_timing == "after" and rec.plan is None and conf.supports("explain"):
        _capture_query_plan(conf, session, q, rec)


def _check_result(bench: benchmarks.Benchmark, q: benchmarks.Query, rec: QueryRecord, sf: str,
                  result_sets: list[list[tuple]]) -> None:
    rows = [r for rs in result_sets for r in rs]
    rec.result = {"rows": len(rows), "fingerprint": validate.fingerprint(rows),
                  "sample": [[validate.norm_cell(c) for c in r] for r in rows[:3]]}
    if len(rows) <= RESULT_ROWS_KEPT:  # full result for diagnosing mismatches
        rec.result["data"] = [[validate.exact_cell(c) for c in r] for r in rows]
    rec.validation = validate.validate(bench, q.id, sf, result_sets)
    if rec.validation["status"] == "mismatch":
        rec.status = "wrong_result"
    if rec.keep_rows:
        rec.result["exact"] = validate.exact_hash(rows)
        rec.rows = [[validate.exact_cell(c) for c in r] for r in rows[:ENGINE_ROWS_COMPARED]]


def _keep_restarts(record: dict, earlier: dict | None) -> None:
    """Every round starts the engine again and replaces the configuration's record: keep the restarts of the rounds
    before. The engine goes on adding to the same list."""
    before = ((earlier or {}).get("effective_config") or {}).get("restarts")
    if before:
        record["effective_config"].setdefault("restarts", [])[:0] = before


def compare_engines(engine: str, rec: QueryRecord, reference: dict[str, tuple[str, QueryRecord]]) -> None:
    """Compare the first correct result of a query with that of the first other engine that answered it (kept in
    `reference`), cell by cell. Results of one engine are compared by fingerprint only."""
    rows, rec.rows = rec.rows, None
    if rows is None or rec.status != "ok":
        return
    ref_engine, ref = reference.setdefault(rec.query, (engine, rec))
    if ref is rec:
        rec.rows = rows
    elif ref_engine != engine:
        verdict = validate.compare_results({**rec.result, "data": rows}, {**ref.result, "data": ref.rows}, rec.sql)
        rec.result["agreement"] = {"with": ref.config_id, **verdict}


def prepare(cfg: RunConfig) -> tuple[benchmarks.Benchmark, dict[str, ResolvedTarget], dict[str, dict]]:
    """Benchmark, resolved targets and dataset manifests of a run. On clusters ldbench starts the datasets must be
    built (shared Iceberg catalog; starts the storage stack). On an existing cluster (`cluster.type: external`)
    the tables live in `cluster.catalog`.`cluster.schema` there and are loaded once if missing."""
    bench = benchmarks.load(cfg.benchmark)
    if (cfg.cluster or {}).get("type") == "external":
        return bench, *_external_datasets(cfg, bench)
    if is_offline():
        from . import prepare as prepare_mod

        prepare_mod.preflight_offline(cfg)
    resolved: dict[str, ResolvedTarget] = {}
    for t in cfg.targets:
        log.info("resolving target %s = %s", t.name, t.source)
        resolved[t.name] = get_engine(t.engine).resolve(t.source)
    ds_bench = benchmarks.load(bench.dataset_name)
    manifests = {}
    for lay in cfg.layouts:
        ds = dataset.dataset_id(ds_bench.name, cfg.scale_factor, lay, resolved)
        manifests[lay] = dataset.get_manifest(ds)
        if not manifests[lay]:
            raise RuntimeError(f"dataset {ds.key} is not built; run `ldbench dataset build --benchmark "
                               f"{ds_bench.name} --sf {cfg.scale_factor} --layout {ds.layout}` first")
        dataset.check_shared(ds, manifests[lay], ds_bench)
    stack.ensure_up()
    for engine in {t.engine for t in cfg.targets}:
        if hook := getattr(get_engine(engine), "prepare_tables", None):
            hook([m["schema"] for m in manifests.values()])
    return bench, resolved, manifests


def tables_changed(configurations: dict[str, dict], manifests: dict[str, dict]) -> dict[str, str]:
    """After the last measurement: {id of a configuration: why it may have read other tables than prepare() saw}."""
    out = {}
    for engine in {c["engine"] for c in configurations.values() if "engine" in c}:
        if hook := getattr(get_engine(engine), "tables_changed", None):
            try:
                why = hook([m["schema"] for m in manifests.values()])
            except Exception as e:  # noqa: BLE001 - the results are kept, with what is not known about them
                why = mask_text(mask_secrets(f"cannot check that the tables are still the same: {e}"))[:1000]
            if why:
                log.error("%s: %s", engine, why)
                out.update({i: why for i, c in configurations.items() if c.get("engine") == engine})
    return out


def external_schema(cluster: dict, bench: str, sf: str, layout: str) -> str:
    return cluster.get("schema") or f"lakedive_{bench}_sf{sf}_{layout}".replace("-", "_").replace(".", "_")


def _external_datasets(cfg: RunConfig, bench: benchmarks.Benchmark) -> tuple[dict, dict]:
    cl = cfg.cluster
    bad = [t.name for t in cfg.targets if t.source != "external"]
    if bad or len({t.engine for t in cfg.targets}) > 1:
        raise ValueError("an existing (external) cluster runs one version of one engine: targets must be `external`, "
                         f"not {bad or sorted({t.engine for t in cfg.targets})}")
    engine = get_engine(cfg.targets[0].engine)
    if "external" not in engine.capabilities:
        raise ValueError(f"the engine {engine.name} does not support an existing cluster (cluster.type: external)")
    ds_bench = benchmarks.load(bench.dataset_name)
    schemas = {lay: external_schema(cl, ds_bench.name, cfg.scale_factor, lay) for lay in cfg.layouts}
    engine.prepare_external(cl, ds_bench, cfg.scale_factor, schemas)
    catalog = cl.get("catalog") or "iceberg"
    manifests = {lay: {"id": f"{catalog}.{schema}", "schema": schema, "catalog": catalog, "external": True,
                       "layout": {"name": lay, "description": f"tables of {catalog}.{schema} on the cluster"},
                       "tables": {}, "generator": {}, "loader": {}} for lay, schema in schemas.items()}
    return {t.name: engine.resolve("external") for t in cfg.targets}, manifests


def describe_machine(cfg: RunConfig, record: dict | None = None) -> dict:
    """The machine of a run; for an external cluster what the cluster reported (`record`: a configuration)."""
    if (cfg.cluster or {}).get("type") == "external" and record:
        cl = (record.get("effective_config") or {}).get("cluster") or {}
        env = cl.get("environment") or "external"
        # no coordinator URL: the display is published with the run, and an internal address is nobody's business
        display = (f"External {str(record.get('engine') or 'trino').capitalize()} {record.get('version')} {env} "
                   f"({cl.get('workers', '?')}w/{cl.get('nodes', '?')}n)")
        return {"display": display, "fingerprint": stable_hash(["external", env, cl.get("url"), cl.get("nodes")], 12),
                "profile": cfg.raw.get("profile") or f"external-{env}", "external": True}
    return machine.describe(storage=storage_settings(cfg), topology={
        "profile": cfg.raw.get("profile"),
        "cluster": mask_tree({k: v for k, v in cfg.cluster.items()
                              if k not in (*command_cluster.SETTINGS, "url", "opa_url", "password")}),
        "resources": cfg.resources, **({"stack": stack.describe()} if stack.STACK.shared else {})})


def storage_settings(cfg: RunConfig) -> dict | None:
    """The simulated storage delay of a run as its result records it; None without one."""
    if not cfg.storage_delay:
        return None
    from .storageproxy import described

    return described(cfg.storage_delay)


def proxy_settings(cfg: RunConfig, rnd: int = 0) -> dict | None:
    """open_configuration's `storage_proxy` for a measured run: only a simulated delay needs the proxy there."""
    return {"delay": cfg.storage_delay, "round": rnd} if cfg.storage_delay else None


def _planned_queries(cfg: RunConfig, bench: benchmarks.Benchmark, t: TargetSpec, v: Variant) -> list[str]:
    """The queries a configuration measures (those that need access control it lacks are left out)."""
    family = access_family(cfg.access_of(v))
    return [qid for qid in cfg.queries if (bench.user_queries.get(qid) or {}).get("requires") in (None, family)]


def run_benchmark(cfg: RunConfig, output_dir: Path, began: float | None = None) -> Path:
    """`began`: when the preparation of the run started (time.monotonic()), if that was before this call."""
    times = timeuse.TimeUse(began)
    started = time.time()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)) + "-" + stable_hash(cfg.raw, 6)
    bench, resolved, manifests = prepare(cfg)

    configurations: dict[str, dict] = {}
    records: dict[tuple[str, str], QueryRecord] = {}
    several_engines = len({t.engine for t in cfg.targets}) > 1
    answers: dict[str, tuple[str, QueryRecord]] = {}   # query -> the result other engines are compared with
    telemetry: dict[str, list] = {}
    telemetry_cfg = _telemetry_setting(cfg.raw.get("telemetry"))

    multi_layout = len(cfg.layouts) > 1
    plan = [(tv, lay) for tv in cfg.configurations() for lay in cfg.layouts]
    planned = {i: _planned_queries(cfg, bench, t, v) for i, ((t, v), _lay) in enumerate(plan)}
    prog = progress.get()
    prog.plan(sum(len(q) for q in planned.values()) * cfg.rounds, cfg.rounds, len(plan))
    prog.phase("measuring")
    round_orders: list[dict[str, Any]] = []
    for rnd in range(cfg.rounds):
        order = (list(reversed(list(enumerate(plan))))
                 if (cfg.reverse_rounds and rnd % 2 == 1) else list(enumerate(plan)))
        round_orders.append({
            "round": rnd,
            "order": [f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "") for _, ((t, v), lay) in order],
        })
        for step, (i, ((t, v), lay)) in enumerate(order):
            manifest = manifests[lay]
            config_id = f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "")
            target = resolved[t.name]
            mode = cfg.access_of(v)
            res = t.resources if t.resources is not None else cfg.resources
            log.info("round %d/%d: %s (%s %s)", rnd + 1, cfg.rounds, config_id, t.engine, target.version)
            prog.at(round=rnd + 1, configuration=config_id, index=step + 1)
            left = len(planned[i])   # units of this configuration not counted yet (a failed start skips them)
            clock = times.next(config_id, rnd, t.cluster or cfg.cluster, res)
            try:
                opened = open_configuration(config_id, t, v, target, bench, t.cluster or cfg.cluster, res,
                                            cfg.timeout, manifest["schema"], mode, layout=lay,
                                            telemetry=telemetry_cfg,
                                            cluster_profile={"annotations": cfg.raw.get("annotations")}
                                            if telemetry_cfg else None,
                                            storage_proxy=proxy_settings(cfg, rnd),
                                            setting_sources=cfg.setting_sources)
                conf = opened.__enter__()
            except Exception as e:  # noqa: BLE001
                times.done()
                error = mask_text(mask_secrets(str(e)))
                log.error("could not start %s: %s", config_id, error)
                configurations.setdefault(config_id, {"id": config_id, "target": t.name, "variant": v.name,
                                                      "layout": lay, "start_error": error[:2000]})
                prog.advance(left)
                continue
            clock.switch("other")
            conf.clock = clock
            _keep_restarts(conf.record, configurations.get(config_id))
            configurations[config_id] = conf.record
            try:
                for qid in cfg.queries:
                    needs = (bench.user_queries.get(qid) or {}).get("requires")
                    if needs and needs != access_family(mode):
                        continue  # needs access control this configuration does not have
                    try:
                        q = bench.query(qid, cfg.scale_factor, t.engine)
                    except benchmarks.TranslationError as e:
                        records.setdefault((config_id, qid), QueryRecord(config_id, qid, "", None, status="error",
                                                                         error=str(e)))
                        left -= 1
                        prog.advance(1)
                        continue
                    rec = records.setdefault((config_id, qid), QueryRecord(config_id, qid, q.sql, q.override,
                                                                           q.translated,
                                                                           keep_rows=several_engines))
                    if rec.status == "error":
                        left -= 1
                        prog.advance(1)
                        continue
                    prog.at(round=rnd + 1, configuration=config_id, index=step + 1, query=qid)
                    measure_query(conf, bench, q, rec, rnd, cfg.warmup, cfg.repetitions, cfg.capture_plans,
                                  cfg.scale_factor, plans_timing=cfg.plans_timing)
                    with clock.part("results"):
                        compare_engines(t.engine, rec, answers)
                    left -= 1
                    prog.advance(1)
                    log.info("  %s %s %s", qid, rec.status,
                             f"{rec.executions[-1].get('wall_ms', 0):.0f} ms" if rec.executions else "")
            except Exception:  # noqa: BLE001
                log.error("run of %s aborted:\n%s", config_id, mask_secrets(traceback.format_exc()))
            finally:
                clock.switch("stop")
                opened.__exit__(None, None, None)
                times.done()
                prog.advance(max(left, 0))   # an aborted configuration's remaining queries
            if conf.telemetry:
                telemetry.setdefault(config_id, []).append({"round": rnd, "info": conf.telemetry_info,
                                                            "samples": conf.telemetry})
    for config_id, why in tables_changed(configurations, manifests).items():
        for (cid, _), rec in records.items():
            if cid == config_id:
                rec.status, rec.error = "error", rec.error or why

    results = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "run_id": run_id,
        "name": cfg.name,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "duration_seconds": round(time.time() - started, 1),
        "harness": _harness_info(),
        "machine": describe_machine(cfg, next((c for c in configurations.values() if "start_error" not in c), None)),
        "benchmark": benchmarks.result_metadata(bench, cfg.scale_factor, cfg.layouts, cfg.queries),
        "dataset": _dataset_summary(manifests[cfg.layouts[0]]),
        "datasets": {lay: _dataset_summary(m) for lay, m in manifests.items()},
        "settings": {"warmup": cfg.warmup, "repetitions": cfg.repetitions, "rounds": cfg.rounds,
                     "reverse_rounds": cfg.reverse_rounds,
                     "plans_timing": cfg.plans_timing if cfg.capture_plans else "none",
                     "timeout": cfg.timeout, "resources": cfg.resources, "cluster": mask_tree(cfg.cluster),
                     "queries": cfg.queries, "match": cfg.raw.get("match")},
        "rounds": round_orders,
        "run_config": mask_tree(cfg.raw),
        # commits of each target on top of the baseline, resolved when the request was validated
        "manifest": cfg.raw.get("manifest"),
        "configurations": list(configurations.values()),
        "queries": [r.as_dict() for r in records.values()],
    }
    if cfg.storage_delay:
        from . import storageproxy

        results["settings"]["storage"] = {**storage_settings(cfg), "proxy": storageproxy.IMAGE}
    if telemetry:
        results["telemetry"] = telemetry
    if cfg.raw.get("annotations"):
        results["annotations"] = mask_tree(cfg.raw["annotations"])
    # What follows is untimed and on fresh clusters, so the timings above are unaffected. They are written already,
    # because an engine can hang while it is looked at.
    out = output_dir / run_id / "result.json"
    if cfg.storage_requests:   # never timed through a proxy that only counts
        from .storageproxy import run_count_pass

        pending = {"storage_requests_pending": True, **({"profile_pending": True} if cfg.profile_mode else {})}
        write_json(out, mask_secrets({**results, **pending,   # not in the last write
                                      "time_use": times.record()}))
        prog.phase("profiling", "storage requests")
        with times.extra_pass():
            results["storage_requests"] = run_count_pass(cfg, bench, resolved, manifests)
    if cfg.profile_mode:
        from .profiling import run_profile_pass

        write_json(out, mask_secrets({**results, "profile_pending": True,   # not in the last write
                                      "time_use": times.record()}))
        prog.phase("profiling")
        with times.extra_pass():
            results["profile"] = run_profile_pass(cfg, bench, resolved, manifests, out.parent)
    results["duration_seconds"] = round(time.time() - started, 1)
    out, results = write_result(output_dir, results, times)
    if cfg.profile_mode:
        from .profiling import write_markdown

        try:
            log.info("profile summary written to %s", write_markdown(results, out.parent))
        except Exception:  # noqa: BLE001 - profiling never fails the run
            log.error("profile summary failed:\n%s", traceback.format_exc())
    return out


def write_result(output_dir: Path, results: dict, times: timeuse.TimeUse) -> tuple[Path, dict]:
    """The end of every kind of run (benchmark, load, replay): tear down what is left, record it, and write the
    result without the storage's keys and, of a shared one, its addresses. Returns its path and what was written."""
    out = output_dir / results["run_id"] / "result.json"
    results = {**results, "time_use": times.record()}
    write_json(out, mask_secrets(results))   # first, in case this process is killed during a long teardown
    with times.teardown():
        deployments = command_cluster.finish()
    if deployments:
        results.update(deployments=deployments, time_use=times.record())
    results = mask_secrets(results)
    write_json(out, results)
    if used := timeuse.text(results):
        log.info("%s", used)
    log.info("results written to %s", out)
    return out, results
