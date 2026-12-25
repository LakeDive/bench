"""Profile mode: one more pass per configuration after the timed measurements, so timings are
unaffected, recording where the time and memory go.

Per configuration a fresh cluster runs every query again under the engine's profiler (its `cpu_profile` hook; for
Trino engines/trino/profiler.py). After that, every query runs once more with the engine's `query_profile` hook, which
returns where the time of this execution went (queryprofile.py). An engine without a capability is recorded as not
supported.

Output: results/<run>/profiles/<configuration>/{cpu,alloc}.collapsed (merged over nodes),
flame graphs (one per node) and queries/<query>.json.gz (query profiles), a `profile` section in result.json and
results/<run>/profile.md.
A failure of any part is recorded and never fails the run.
"""

from __future__ import annotations

import re
import traceback
from pathlib import Path
from typing import Any

from . import benchmarks, command_cluster, queryprofile
from .engines import get as get_engine
from .report.loadreport import engine_label
from .runconfig import RunConfig, access_family
from .stack import mask_secrets
from .util import log

TOP_FRAMES = 30
_JAVA_FRAME = re.compile(r"_\[[ji01]\]$")   # async-profiler annotations (-a): compiled, inlined, interpreted, C1
_ANNOTATION = re.compile(r"_\[[a-z0-9]+\]$")


def _not_supported(engine: str) -> str | None:
    """What a configuration of the engine cannot have in this pass, None when it has a CPU profile."""
    capabilities = get_engine(engine).capabilities
    if "cpu_profile" in capabilities:
        return None
    return f"{engine_label(engine)} has no CPU profile" + (
        "" if "query_profile" in capabilities else " and no query profiles")


def _dirname(config_id: str) -> str:
    return "/".join(re.sub(r"[^A-Za-z0-9._-]+", "_", p) for p in config_id.split("/"))


def _profile_configuration(cfg: RunConfig, bench, t, v, manifest, target, label: str, dest: Path) -> dict:
    from .runner import open_configuration, proxy_settings

    access = cfg.access_of(v)
    queries = []
    for qid in cfg.queries:
        try:
            q = bench.query(qid, cfg.scale_factor, t.engine)
        except benchmarks.TranslationError:
            continue   # the measured runs report it
        if not q.requires or q.requires == access_family(access):
            queries.append(q)
    res_lim = t.resources if t.resources is not None else cfg.resources
    with open_configuration(label, t, v, target, bench, t.cluster or cfg.cluster, res_lim, cfg.timeout,
                            manifest["schema"], access, monitoring=True, label=label,
                            storage_proxy=proxy_settings(cfg)) as conf:
        if conf.supports("cpu_profile"):
            try:
                out = conf.running.cpu_profile(queries, conf.session, dest)
            except Exception as e:  # noqa: BLE001 - the query profiles do not need it
                log.error("CPU profile of %s failed:\n%s", label, mask_secrets(traceback.format_exc()))
                out = {"errors": [f"the CPU profile failed: {type(e).__name__}"]}
        else:
            out = {"errors": [], "not_supported": _not_supported(t.engine)}
        if conf.supports("query_profile"):
            out["query_profiles"] = _query_profiles(conf, queries, cfg.warmup, dest / "queries")
        return out


def _query_profiles(conf, queries: list[benchmarks.Query], warmup: int, dest: Path) -> dict:
    """Profile one execution of every query, after the same number of warmups as the measured runs. The documents are
    files, because a page needs one of them at a time; result.json only says where they are."""
    out: dict[str, dict] = {}
    for q in queries:
        try:
            file = dest / (_dirname(q.id).replace("/", "_") + ".json.gz")
            size = queryprofile.write(file, _query_profile(conf, q, warmup))
            out[q.id] = {"file": f"queries/{file.name}", "bytes": size}
        except queryprofile.InvalidProfile as e:
            out[q.id] = {"error": mask_secrets(str(e))}
            log.warning("query profile of %s on %s: %s", q.id, conf.id, out[q.id]["error"])
        except Exception as e:  # noqa: BLE001 - a query without a profile is not a failed run
            # published: an engine's own message can contain values of the data or storage locations
            reason = getattr(e, "error_name", None)
            out[q.id] = {"error": type(e).__name__ + (f": {reason}" if isinstance(reason, str) else "")}
            log.warning("no query profile of %s on %s: %s", q.id, conf.id, out[q.id]["error"])
    return {"format": queryprofile.FORMAT, "queries": out}


def _query_profile(conf, q: benchmarks.Query, warmup: int) -> dict:
    """The profile of the query's statement that returns rows, of the slowest one when there are several."""
    from .runner import RETURNS_ROWS

    session = conf.session(q.user)
    for _ in range(warmup):
        for statement in q.statements:
            session.execute(statement, fetch=False)
    wanted = [i for i, s in enumerate(q.statements) if RETURNS_ROWS.match(s)] or range(len(q.statements))
    parts = []
    for i, statement in enumerate(q.statements):
        if i in wanted:
            part = mask_secrets(session.query_profile(statement))
            parts.append(queryprofile.finish(part, conf.engine.name, i + 1, len(q.statements)))
        else:
            session.execute(statement, fetch=False)
    return max(parts, key=lambda doc: doc["wall_ms"])


def run_profile_pass(cfg: RunConfig, bench: benchmarks.Benchmark, resolved: dict, manifests: dict,
                     run_dir: Path) -> dict:
    """Profile every configuration; returns {config_id: profile}."""
    out: dict[str, dict] = {}
    multi_layout = len(cfg.layouts) > 1
    for (t, v), lay in ((tv, lay) for tv in cfg.configurations() for lay in cfg.layouts):
        config_id = f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "")
        if not {"cpu_profile", "query_profile"} & get_engine(t.engine).capabilities:
            out[config_id] = {"errors": [], "not_supported": _not_supported(t.engine)}
            continue
        dest = run_dir / "profiles" / _dirname(config_id)
        log.info("profile pass: %s", config_id)
        command_cluster.tear_down_unused(t.cluster or cfg.cluster, cfg.resources, measuring=False)
        try:
            out[config_id] = _profile_configuration(cfg, bench, t, v, manifests[lay], resolved[t.name],
                                                    f"profile-{config_id}", dest)
            out[config_id]["dir"] = str(dest.relative_to(run_dir))
        except Exception:  # noqa: BLE001 - profiling never fails the run
            error = mask_secrets(traceback.format_exc())
            log.error("profile pass of %s failed:\n%s", config_id, error)
            out[config_id] = {"errors": [error[-1500:]]}
    return out


# ---------------------------------------------------------------- collapsed stacks
_HIDDEN_CLASS = re.compile(r"\.0x[0-9a-f]+")   # lambda forms / generated classes differ per JVM
_VM_THREADS = (("JIT compiler threads", re.compile(r"CompileBroker|Compiler")),
               ("GC threads", re.compile(r"G1|GC|WorkerThread::run|ConcurrentGCThread")))


def _frame_name(frame: str) -> str:
    return _HIDDEN_CLASS.sub("", _ANNOTATION.sub("", frame).replace("/", "."))


def java_self(collapsed: Path, mode: str = "cpu") -> dict[str, Any]:
    """Self value per Java frame: each stack is charged to its innermost Java frame, so native
    leaves (copy stubs, allocation slow paths) count for the Java method that called them. In
    allocation profiles the leaf is the allocated type: it is counted per type and the stack is
    charged to the Java method that allocated. Stacks without a Java frame are grouped by kind
    of VM thread."""
    frames: dict[str, int] = {}
    types: dict[str, int] = {}
    vm: dict[str, int] = {}
    total = 0
    if collapsed.exists():
        with collapsed.open() as f:
            for line in f:
                stack, _, value = line.rstrip("\n").rpartition(" ")
                if not value.isdigit():
                    continue
                n = int(value)
                total += n
                parts = stack.split(";")
                if mode == "alloc" and parts:
                    t = _frame_name(parts.pop())
                    types[t] = types.get(t, 0) + n
                for frame in reversed(parts):
                    if _JAVA_FRAME.search(frame):
                        name = _frame_name(frame)
                        frames[name] = frames.get(name, 0) + n
                        break
                else:
                    kind = next((k for k, rx in _VM_THREADS if rx.search(stack)), "other VM / native")
                    vm[kind] = vm.get(kind, 0) + n
    return {"frames": frames, "types": types, "vm": vm, "total": total}


# ---------------------------------------------------------------- profile.md
def _fmt_bytes(b: float | None) -> str:
    if not b:
        return "0"
    for unit, size in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if abs(b) >= size:
            return f"{b / size:.1f} {unit}"
    return f"{b:.0f} B"


def _fmt_value(v: float, mode: str) -> str:
    return f"{v / 1e9:.2f} s" if mode == "cpu" else _fmt_bytes(v)


def _short(error: str) -> str:
    lines = error.strip().splitlines() or [""]
    return (lines[-1] if lines[0].startswith("Traceback") else lines[0])[:150]


def _md(s: Any) -> str:
    return str(s).replace("|", "\\|")


def _s3_calls(counters: dict) -> str:
    def total(name):
        return int(sum(v for k, v in counters.items() if k.startswith(f"s3_{name}") and k.endswith("_calls")))
    parts = [f"{total(n)} {label}" for n, label in (("getobject", "GET"), ("headobject", "HEAD"),
                                                       ("listobjectsv2", "LIST"))]
    return ", ".join(parts) if any(k.startswith("s3_") for k in counters) else "n/a"


def write_markdown(results: dict, run_dir: Path) -> Path:
    profile = results.get("profile") or {}
    configs = list(profile)
    cpu_profiles = any(not p.get("not_supported") for p in profile.values())
    lines = [f"# Profile: {results.get('name')}", "",
             ("One extra pass per configuration after the timed runs (warmup pass, CPU-profiled pass, "
             "allocation-profiled pass). Numbers are single executions of the CPU-profiled pass, not "
             "measurements. CPU and allocations are summed over all nodes; GC, allocation and S3 "
             "deltas come from JMX and include the small jmx queries between queries.") if cpu_profiles else
             ("One extra pass per configuration after the timed runs. No engine of this run has a CPU "
              "profile." + (" Query profiles are in the directory `queries` of each configuration that has "
                            "them." if any(p.get("query_profiles") for p in profile.values()) else "")), ""]
    lines += ["| configuration | CPU event | CPU pass | files | problems |", "|---|---|---:|---|---|"]
    for c in configs:
        p = profile[c]
        problems = [*filter(None, [p.get("not_supported")]), *map(_short, p.get("errors", []))]
        lines.append(f"| {_md(c)} | {p.get('cpu_event', 'n/a')} | "
                     f"{'n/a' if p.get('not_supported') else str(p.get('cpu_pass_seconds', '?')) + ' s'} | "
                     f"`{p.get('dir', '')}` | {_md('; '.join(problems))} |")
    lines.append("")

    queries = list(dict.fromkeys(q for c in configs for q in (profile[c].get("queries") or {})))
    if queries:
        lines += ["## Queries", "",
                  ("Top operators by CPU (share of the query's operator CPU). Allocation is the JVM total "
                  "(TotalThreadAllocatedBytes delta), JIT the compiler time (TotalCompilationTime delta)."), ""]
    for q in queries:
        lines += [f"### {q}", "",
                  "| configuration | wall | CPU | GC (count / ms) | JIT | allocated | S3 calls | top operators |",
                  "|---|---:|---:|---:|---:|---:|---|---|"]
        for c in configs:
            tables = profile[c].get("jmx_tables") or []
            counted = {"gc": any("garbagecollector" in t for t in tables),
                       "alloc": any(t.endswith("type=threading") for t in tables),
                       "jit": any(t.endswith("type=compilation") for t in tables)}
            r = (profile[c].get("queries") or {}).get(q)
            if not r:
                continue
            k = r.get("counters") or {}
            ops = ", ".join(f"{o['operator'].removesuffix('Operator')} {o['cpu_share'] * 100:.0f}%"
                            for o in r.get("operators", [])[:4])
            gc = f"{int(k.get('gc_count', 0))} / {k.get('gc_time_ms', 0):.0f}" if counted["gc"] else "n/a"
            jit = f"{k.get('jit_time_ms', 0):.0f} ms" if counted["jit"] else "n/a"
            cpu = f"{r['total_cpu_ms']:.0f} ms" if r.get("total_cpu_ms") is not None else "n/a"
            lines.append(f"| {_md(c)} | {r['wall_ms']:.0f} ms | {cpu} | {gc} | {jit} | "
                         f"{_fmt_bytes(k.get('allocated_bytes')) if counted['alloc'] else 'n/a'} | {_s3_calls(k)} | "
                         f"{_md(ops)}{' **error**' if r.get('error') else ''} |")
        lines.append("")

    prof: dict[tuple[str, str], dict[str, Any]] = {}
    for c in configs:
        d = profile[c].get("dir")
        for mode in ("cpu", "alloc"):
            prof[(c, mode)] = java_self(run_dir / d / f"{mode}.collapsed", mode) if d else java_self(Path("-"))
    for mode, title, n in (("cpu", "CPU", TOP_FRAMES), ("alloc", "allocation", 15)) if cpu_profiles else ():
        lines += [f"## Hottest Java frames: {title} (self, whole profiled pass)", "",
                  "Each sample is charged to its innermost Java frame. "
                  + ("Values are CPU seconds of all threads, including JIT compiler and GC threads (which "
                     "Trino's query CPU time does not count)." if mode == "cpu"
                     else "Values are allocated bytes (estimated from samples), charged to the allocating "
                          "Java method; allocated types are listed separately."), ""]
        for c in configs:
            p = prof[(c, mode)]
            total = p["total"]
            if not total:
                continue
            vm = ", ".join(f"{k} {_fmt_value(v, mode)} ({v / total * 100:.0f}%)"
                           for k, v in sorted(p["vm"].items(), key=lambda kv: -kv[1]))
            lines += [f"**{_md(c)}**: total {_fmt_value(total, mode)}" + (f"; without Java frame: {vm}" if vm else ""),
                      "", "| # | frame | self | share |", "|---:|---|---:|---:|"]
            for i, (name, val) in enumerate(sorted(p["frames"].items(), key=lambda kv: -kv[1])[:n], 1):
                lines.append(f"| {i} | `{_md(name)}` | {_fmt_value(val, mode)} | {val / total * 100:.1f}% |")
            lines.append("")
            if p["types"]:
                lines.append("Allocated types: " + ", ".join(
                    f"`{_md(k)}` {_fmt_bytes(v)} ({v / total * 100:.0f}%)"
                    for k, v in sorted(p["types"].items(), key=lambda kv: -kv[1])[:10]))
                lines.append("")
        base = configs[0] if configs else None
        for c in configs[1:]:
            b, x = prof[(base, mode)], prof[(c, mode)]
            if not b["total"] or not x["total"]:
                continue
            bf, cf = b["frames"], x["frames"]
            names = set(sorted(bf, key=lambda k: -bf[k])[:100]) | set(sorted(cf, key=lambda k: -cf[k])[:100])
            diff = sorted(names, key=lambda k: -abs(cf.get(k, 0) - bf.get(k, 0)))[:20]
            lines += [(f"**{_md(c)} vs {_md(base)}** ({title}): total {_fmt_value(b['total'], mode)} → "
                       f"{_fmt_value(x['total'], mode)}; largest changes"), "",
                      "| frame | baseline | change | delta |", "|---|---:|---:|---:|"]
            for name in diff:
                bv, xv = bf.get(name, 0), cf.get(name, 0)
                lines.append(f"| `{_md(name)}` | {_fmt_value(bv, mode)} | {_fmt_value(xv, mode)} | "
                             f"{'+' if xv >= bv else '-'}{_fmt_value(abs(xv - bv), mode)} |")
            lines.append("")
    out = run_dir / "profile.md"
    out.write_text("\n".join(lines) + "\n")
    return out
