"""`ldbench gate`: did the change make a run slower or wrong? Turns one result.json into an exit code.

Every other target of the run is compared with the baseline target in the same variant and layout. A query fails a
check when its median grew by more than the limit, by at least the minimum absolute change, and the bootstrap
interval of the ratio (stats.ratio_ci) excludes "no change". Wrong results and new errors always fail. What could not
be compared is listed. Data that is missing makes the verdict "can't tell"; a query that fails on both sides, or only on
the baseline, does so only when most queries could not be judged.
"""

from __future__ import annotations

import copy
import json
import math
import re
import statistics
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from . import benchmarks, profiles, runconfig, stack, stats, validate
from .engines import get as get_engine
from .engines.base import build_hashes
from .masking import MASK, mask_text
from .report import _measured, fmt_bytes, fmt_ms
from .report.loadreport import is_load
from .util import read_json, result_file, runtime

PASS, REGRESSION, UNKNOWN = 0, 1, 2          # exit codes
VERDICTS = {PASS: "pass", REGRESSION: "regression", UNKNOWN: "can't tell"}


class GateError(ValueError):
    """The gate cannot judge this input (exit 2)."""


def clean(s: object) -> str:
    """Text of a result file for one line of a terminal or a CI log: no line breaks, no terminal escapes, no
    workflow commands (`##[error]` anywhere; `::error::` only counts at the start of a line, which must be ours)."""
    out = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in str(s))
    return re.sub(r"##+\[", "#[", " ".join(out.split()))


@dataclass(frozen=True)
class Check:
    key: str                # name in the options and the JSON output
    label: str
    stat: str               # key of an execution's `stats` in result.json, or wall_ms
    kind: str               # time | bytes | count
    max_increase: float     # 0.1: 10% more than the baseline
    min_change: float       # smaller absolute changes never fail

    def fmt(self, v: float | None) -> str:
        return {"time": fmt_ms, "bytes": fmt_bytes}.get(self.kind, lambda x: "–" if x is None else f"{x:,.0f}")(v)


# The defaults come from comparing builds with themselves in published runs (docs/how-to.md, "A regression gate"):
# on shared runners 10% fails every fourth unchanged run even with two rounds, 20% about one in fifteen.
CHECKS = (
    Check("wall", "wall time", "wall_ms", "time", 0.20, 100),
    Check("cpu", "CPU time", "total_cpu_ms", "time", 0.20, 100),
    Check("engine_cpu", "engine CPU time", "engine_cpu_ms", "time", 0.20, 100),
    # measured runs do not count storage requests (profile mode and --storage-requests do, in a pass of their own with
    # one execution per query): listed as not checked until an engine reports them in its statistics
    Check("requests", "storage requests", "storage_requests", "count", 0.10, 10),
    # what the table scans read, from storage or a file system cache; hardly varies between runs
    Check("bytes", "bytes read", "physical_input_bytes", "bytes", 0.05, 1e6),
)


# ---------------------------------------------------------------- options
_UNITS = {"time": {"ms": 1, "s": 1000}, "bytes": {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9}, "count": {"": 1}}


def _finite(v: float, text: str) -> float:
    if not math.isfinite(v):
        raise GateError(f"{text[:20]}… is too large")
    return v


def parse_percent(text: str) -> float:
    """"10%" -> 0.1. The sign is required: 0.1 could mean 10% or 0.1%."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", text.strip())
    if not m:
        raise GateError(f"{text!r} is not a percentage such as 10%")
    return _finite(float(m.group(1)) / 100, text)


def parse_amount(text: str, kind: str) -> float:
    """"50ms", "1.5s", "1MB" or a plain count, in the unit result.json uses."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]*)", text.strip().lower())
    if not m or m.group(2) not in _UNITS[kind]:
        example = {"time": "50ms or 1s", "bytes": "1MB", "count": "10"}[kind]
        raise GateError(f"{text!r} is not an amount such as {example}")
    return _finite(float(m.group(1)) * _UNITS[kind][m.group(2)], text)


def checks_with(limits: dict[str, str | None], minimums: dict[str, str | None]) -> tuple[Check, ...]:
    out = []
    for c in CHECKS:
        if limits.get(c.key) is not None:
            c = replace(c, max_increase=parse_percent(limits[c.key]))
        if minimums.get(c.key) is not None:
            c = replace(c, min_change=parse_amount(minimums[c.key], c.kind))
        out.append(c)
    return tuple(out)


# ---------------------------------------------------------------- comparing
def load_result(path: Path) -> dict:
    path = Path(path)
    if path.is_dir():
        found = result_file(path)
        if not found:
            raise GateError(f"{path} has no result.json: the run did not finish")
        path = found
    try:
        result = read_json(path)
    except (OSError, EOFError, ValueError) as e:
        raise GateError(f"cannot read {path}: {e}") from e
    if not isinstance(result, dict):
        raise GateError(f"{path} is not a benchmark result")
    if is_load(result):
        raise GateError("load and replay runs are not gated: they compare latencies under load, not repeated runs of "
                        "one query; use `ldbench report`")
    if not isinstance(result.get("configurations"), list) or not isinstance(result.get("queries"), list):
        raise GateError(f"{path} is not a benchmark result")
    return result


def _pairs(result: dict, baseline: str | None) -> tuple[str, list[tuple[dict | None, dict | None, str, str]]]:
    """(baseline name, [(baseline configuration, changed configuration, their ids)]). `baseline` is a target (every
    other target is compared in the same variant and layout; default: the run's first target) or one configuration
    id (every other configuration is compared with it, e.g. for variants of one target)."""
    configs = result["configurations"]
    if not configs:
        raise GateError("the run has no configurations")
    targets = list(dict.fromkeys(c["target"] for c in configs))
    ids = [c["id"] for c in configs]
    baseline = targets[0] if baseline is None else baseline   # an empty name is an error, not the default
    if baseline in targets:
        by = {(c["target"], c["variant"], c.get("layout")): c for c in configs}
        settings = list(dict.fromkeys((c["variant"], c.get("layout")) for c in configs))

        def name(target, setting):
            c = by.get((target, *setting))
            return c["id"] if c else "/".join([target, *(str(s) for s in setting if s)])

        pairs = [(by.get((baseline, *s)), by.get((t, *s)), name(baseline, s), name(t, s))
                 for s in settings for t in targets if t != baseline]
    elif baseline in ids:
        base = configs[ids.index(baseline)]
        pairs = [(base, c, base["id"], c["id"]) for c in configs if c is not base]
    else:
        raise GateError(f"the run has no target or configuration {baseline!r}; targets: {', '.join(targets)}; "
                        f"configurations: {', '.join(ids)}")
    if not pairs:
        raise GateError(f"nothing to compare with {baseline!r}: the run has no other target"
                        + (f" (to compare variants, give a configuration: {', '.join(ids)})" if len(ids) > 1 else ""))
    return baseline, pairs


def _requires(result: dict, query: str) -> str | None:
    """The access control family a query needs."""
    name = (result.get("benchmark") or {}).get("name")
    if name not in benchmarks.available():   # the name comes from the file and is used in a path
        return None
    return (benchmarks.load(name).user_queries.get(query) or {}).get("requires")


def _runs(result: dict, config: dict, query: str) -> bool:
    """Whether the configuration was meant to run the query: the runner leaves out queries that need access control
    the configuration does not have."""
    need = _requires(result, query)
    if not need:
        return True
    try:
        return runconfig.access_family(config.get("access_control")) == need
    except ValueError:
        return True


_EXACT = 2**53     # from here on a float no longer holds every integer


def _split_cell(v, column_has_fractions: bool) -> tuple[object, list]:
    """(what must be equal, the numbers that _agree compares) of one stored cell; lists and maps cell by cell."""
    if isinstance(v, dict):
        v = [[k, x] for k, x in v.items()]
    if isinstance(v, list):
        parts = [_split_cell(x, True) for x in v]
        return [p[0] for p in parts], [n for p in parts for n in p[1]]
    if not _number(v):
        return v, []
    if column_has_fractions or abs(v) >= _EXACT:
        return {}, [v]     # no cell looks like this
    return int(v), []


def _agree(v: float, w: float) -> bool:
    if isinstance(v, int) and isinstance(w, int):
        return v == w
    if min(abs(v), abs(w)) >= _EXACT:
        # an average already varies between runs of one build (by 2e-13 in ClickBench q03)
        return abs(float(v) - float(w)) <= 1e-9 * abs(v) if isinstance(v, float) and isinstance(w, float) \
            else float(v) == float(w)
    return abs(v - w) <= max(validate.ABS_TOL, validate.REL_TOL * abs(v))


def _same_rows(a: dict, b: dict) -> bool | None:
    """Whether two recorded results hold the same rows in any order; None: cannot be said from what was stored.
    Whole numbers must be equal, whether the result keeps them as integers (8) or as floats (8.0, older results). Only
    columns with fractions get the tolerance of the answer check. From 2^53 on a float may be a rounded integer: two
    floats may differ by 1e-9 of their value, and an integer that equals a float after rounding cannot be told."""
    rows, others = a.get("data") or [], b.get("data") or []
    if len(rows) != a["rows"] or len(others) != b["rows"]:   # the runner stores up to 1,000 rows
        # `exact` also tells integers from 2^53 on apart, which the fingerprint rounds
        keys = [k for k in ("exact", "fingerprint") if a.get(k) and b.get(k)]
        return True if keys and a[keys[0]] == b[keys[0]] else None
    # (width of the row, column): queries of two statements (TPC-DS q14, q23) have rows of two widths
    fractions = {(len(r), i) for r in (*rows, *others) for i, v in enumerate(r) if _number(v) and v != int(v)}
    groups: dict[str, tuple[list, list]] = {}   # rows with equal exact cells
    for side, all_rows in enumerate((rows, others)):
        for r in all_rows:
            cells = [_split_cell(v, (len(r), i) in fractions) for i, v in enumerate(r)]
            groups.setdefault(json.dumps([c[0] for c in cells]), ([], []))[side].append([n for c in cells for n in c[1]])

    def close(x: list, y: list) -> bool:
        return all(map(_agree, x, y))

    # an integer against a float of this size: equal at best after rounding
    certain = not any(len({type(n) for n in numbers if abs(n) >= _EXACT}) > 1
                      for ours, theirs in groups.values() for numbers in zip(*ours, *theirs))
    for ours, theirs in groups.values():
        if len(ours) != len(theirs):
            return False
        left, unpaired = sorted(theirs), 0
        for r in sorted(ours):
            k = next((i for i, o in enumerate(left) if close(r, o)), None)
            if k is None:
                unpaired += 1
            else:
                left.pop(k)
        if unpaired:   # rows that are close to each other, directly or through others, must be as many on both sides
            rest = [(1, r) for r in ours] + [(-1, r) for r in theirs]
            while rest:
                todo, balance = [rest.pop()], 0
                while todo:
                    side, r = todo.pop()
                    balance += side
                    todo += [x for x in rest if close(r, x[1])]
                    rest = [x for x in rest if not close(r, x[1])]
                if balance:
                    return False
            certain = False   # as many, but not all could be paired
    return True if certain else None


def _same_in_both_engines(base: dict, change: dict, base_id: str) -> bool | None:
    """The run's own comparison (it saw rows that are not stored), or the same rules on what was stored."""
    verdict = change.get("agreement") or {}
    if verdict.get("with") != base_id:
        verdict = validate.compare_results(change, base)
    return {"match": True, "mismatch": False}.get(verdict.get("status"))


_NOT_SQL = re.compile(r"--[^\n]*|/\*.*?\*/|'[^']*'|\"[^\"]*\"", re.DOTALL)
_CUTS_ROWS = re.compile(r"\blimit\s+(?!all\b)|\boffset\s+\S|\bfetch\s+(?:first|next)\b", re.IGNORECASE)


def _cuts_rows(q: dict) -> bool:
    """Whether a LIMIT may have cut the result, so that ties give other rows. A single LIMIT at the end of the query
    cut nothing when there are fewer rows."""
    sql = _NOT_SQL.sub(" ", q["sql"])
    final = re.search(r"\blimit\s+(\d+)[\s;]*$", sql, re.IGNORECASE)
    if final and len(_CUTS_ROWS.findall(sql)) == 1 and q["result"]["rows"] < int(final.group(1)):
        return False
    return bool(_CUTS_ROWS.search(sql))


def compare(check: Check, base: Sequence[float], change: Sequence[float]) -> dict:
    """One check of one query, both sides with at least stats.MIN_SAMPLES values: status ok, regression, noisy (over
    the limit, but the interval includes "no change") or small (over the limit, but by less than the minimum)."""
    b, c = statistics.median(base), statistics.median(change)
    out = {"status": "ok", "base": b, "value": c, "ratio": c / b if b else None}
    if c <= b or (b and c / b - 1 <= check.max_increase):
        return out
    if b == 0:   # no ratio: more than nothing is over any limit; the runs must not overlap
        certain = min(change) > max(base)
    else:
        r = stats.ratio_ci(base, change)
        certain = r["significant"]
        out.update(low=r["low"], high=r["high"])
    if c - b < check.min_change:
        return {**out, "status": "small" if certain else "ok"}
    return {**out, "status": "regression" if certain else "noisy"}


def _error(q: dict) -> str:
    return " ".join(str(q.get("error") or "no message").split())[:200]


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _planned(result: dict) -> int | None:
    """Measured runs of a query on one side, None when the result does not say it."""
    s = result.get("settings") or {}
    counts = [s.get("rounds"), s.get("repetitions")]
    return counts[0] * counts[1] if all(type(n) is int and n > 0 for n in counts) else None


def _compare_query(result: dict, base: dict, change: dict, bq: dict | None, cq: dict | None, query: str,
                   checks: Sequence[Check], reported: set[str]) -> list[dict]:
    """Findings of one query. status: regression, unknown (cannot tell), noisy, small, note, or ok."""
    def one(status: str, reason: str, **kw) -> list[dict]:
        return [{"status": status, "reason": reason, **kw}]

    odd = [q["status"] for q in (bq, cq) if q and q["status"] not in ("ok", "error", "wrong_result")]
    if odd:
        return one("unknown", f"unknown query status {str(odd[0])[:40]!r}")
    if cq and cq["status"] == "wrong_result":
        both = bool(bq) and bq["status"] == "wrong_result"
        return one("regression", "wrong result" + (" (the baseline's is wrong too)" if both else ""))
    if not bq or not cq:
        left_out = [side for side, c in (("the baseline", base), ("the change", change))
                    if not _runs(result, c, query)]
        if len(left_out) == 2:
            return []
        if left_out:
            return one("note", f"not compared: {left_out[0]} runs without the access control this query needs")
        missing = [s for s, q in (("the baseline", bq), ("the change", cq)) if not q]
        return one("unknown", f"not measured on {' and '.join(missing)}")
    if cq["status"] == "error":
        if bq["status"] == "error":
            return one("note", "not compared: fails on both sides")
        return one("regression", f"new error: {_error(cq)}")
    if bq["status"] != "ok":
        what = "fails" if bq["status"] == "error" else "returns a wrong result"
        return one("note", f"not compared: only the baseline {what}")

    out: list[dict] = []
    if (cq.get("validation") or {}).get("status") != "match" and \
            base.get("access_control") == change.get("access_control"):
        br, cr = bq.get("result") or {}, cq.get("result") or {}
        if br.get("rows") is None or cr.get("rows") is None:
            out += one("unknown", "no result recorded to compare")
        elif br["rows"] != cr["rows"]:
            return one("regression", f"wrong result: {cr['rows']} rows, the baseline returns {br['rows']}")
        else:
            same = _same_rows(br, cr) if (base.get("engine") or "trino") == (change.get("engine") or "trino") else \
                _same_in_both_engines(br, cr, base["id"])
            if same is False and not (bq.get("sql") and cq.get("sql")):
                out += one("unknown", "returns other values than the baseline, and the SQL was not recorded")
            elif same is False and not _cuts_rows(bq) and not _cuts_rows(cq):
                return one("regression", "wrong result: other values than the baseline, and no LIMIT explains it")
            elif not same:
                out += one("note", "returns other rows than the baseline (as many); " + (
                    "the rows were not stored or are too close to pair" if same is None else
                    "ties under a LIMIT can do that") + ", check the query")

    nb, nc = len(_measured(bq, "wall_ms")), len(_measured(cq, "wall_ms"))
    if min(nb, nc) < stats.MIN_SAMPLES:
        return out + one("unknown", f"{nb} and {nc} measured runs; an interval needs {stats.MIN_SAMPLES} on each side")
    planned = _planned(result)
    if planned and min(nb, nc) < planned:
        out += one("unknown", f"interrupted: {nb} and {nc} of {planned} measured runs")
    for c in checks:
        b, h = _measured(bq, c.stat), _measured(cq, c.stat)
        if not all(_number(v) and v >= 0 for v in (*b, *h)):   # e.g. NaN, which is under every limit
            out += one("unknown", f"{c.label} is not a usable number in some runs", check=c.key)
            continue
        if not b and not h:
            if c.key in reported:
                out += one("unknown", f"{c.label} not reported", check=c.key)
            continue
        if len(b) < nb or len(h) < nc:
            out += one("unknown", f"{c.label} reported for {len(b)} of {nb} and {len(h)} of {nc} runs", check=c.key)
        if min(len(b), len(h)) >= stats.MIN_SAMPLES:
            r = compare(c, b, h)
            why = {"regression": f"more {c.label}", "noisy": c.label, "small": c.label}
            out.append({"check": c.key, "reason": why.get(r["status"], ""), **r})
    return out


def _shared_checks(result: dict, base: dict, change: dict, checks: Sequence[Check],
                   reported: set[str]) -> tuple[list[Check], list[tuple[Check, str]]]:
    """The checks two targets can be compared with, and those that one of their engines does not report in the whole run
    (although another engine does), with the reason. An engine that reports a metric only for some of its targets or
    queries is a fault, which _compare_query finds."""
    def engine(c: dict) -> str:
        return str(c.get("engine") or "trino")

    def reports(name: str, stat: str) -> bool:
        ids = {c["id"] for c in result["configurations"] if engine(c) == name}
        return any(_measured(q, stat) for q in result["queries"] if q["config_id"] in ids)

    names = list(dict.fromkeys((engine(base), engine(change))))
    clients = {(c.get("effective_config") or {}).get("client") for c in (base, change)}
    shared, missing = [], []
    for c in checks:
        if c.stat == "wall_ms" and clients == {"in-process", "network"}:
            missing.append((c, (f"{c.label} not compared: only one of the two ran on a server of its own, where it includes "
                               "sending the rows")))
            continue
        # an engine without any successful run says nothing about what it reports
        silent = [n for n in names if reports(n, "wall_ms") and not reports(n, c.stat)] if c.key in reported else []
        if silent:
            missing.append((c, f"{c.label} not compared: {' and '.join(clean(n)[:40] for n in silent)} does not report it"))
        else:
            shared.append(c)
    return shared, missing


def _counted(result: dict) -> bool:
    """Whether the run counted the storage requests of any query in a pass of its own."""
    pass_ = result.get("storage_requests")
    configurations = pass_.get("configurations") if isinstance(pass_, dict) else None
    if not isinstance(configurations, dict):
        return False
    per_query = [c["queries"] for c in configurations.values() if isinstance(c, dict) and isinstance(c.get("queries"), dict)]
    return any(isinstance(q, dict) and q.get("storage") for queries in per_query for q in queries.values())


_COUNTED_ONCE = ("--storage-requests counted them in one execution per query, which cannot tell a change from chance; "
                 "the counts are in the report")


def evaluate(result: dict, baseline: str | None = None, checks: Sequence[Check] = CHECKS,
             required: Sequence[str] = ()) -> dict:
    """Compare the run's targets with the baseline. A metric nobody reported in the whole run is listed under
    `not_checked`; if it is in `required` (the caller set a limit for it), the gate cannot tell."""
    baseline, pairs = _pairs(result, baseline)
    by = {(q["config_id"], q["query"]): q for q in result["queries"]}
    queries = list(dict.fromkeys([*((result.get("settings") or {}).get("queries") or []),
                                  *(q["query"] for q in result["queries"])]))
    reported = {c.key for c in checks if any(_measured(q, c.stat) for q in result["queries"])}
    findings: list[dict] = []
    if not _planned(result):
        findings.append({"query": None, "baseline": baseline, "change": None, "check": None, "status": "unknown",
                         "reason": "the result does not say how many rounds and repetitions were planned"})
    compared = skipped = total = 0     # queries both sides were meant to run
    for base, change, base_id, change_id in pairs:
        def add(items: list[dict], query: str | None, ids=(base_id, change_id)) -> None:
            findings.extend({"query": query, "baseline": ids[0], "change": ids[1], "check": None, **i} for i in items)

        if not (base and change) or "start_error" in base or "start_error" in change:
            skipped += len(queries)
            total += len(queries)
        if not base or "start_error" in base:
            add([{"status": "unknown", "reason": "the baseline did not start"}], None)
            continue
        if not change:
            add([{"status": "unknown", "reason": "the change was not measured"}], None)
            continue
        if "start_error" in change:
            add([{"status": "regression", "reason": f"the engine did not start: {_error({'error': change['start_error']})}"}],
                None)
            continue
        shared, missing = _shared_checks(result, base, change, checks, reported)
        for c, why in missing:
            add([{"check": c.key, "status": "unknown" if c.key in required else "note", "reason": why}], None)
        for qid in queries:
            items = _compare_query(result, base, change, by.get((base["id"], qid)), by.get((change["id"], qid)), qid,
                                   shared, reported)
            measured = any(i.get("check") == "wall" and i["status"] != "unknown" for i in items)
            compared += measured
            if _runs(result, base, qid) and _runs(result, change, qid):
                total += 1
                skipped += not measured and not any(i["status"] == "regression" for i in items)
            add(items, qid)
    not_checked = [c for c in checks if c.key not in reported]
    counted = _counted(result)
    for c in not_checked:
        if c.key in required or c.key == "wall":
            findings.append({"query": None, "baseline": baseline, "change": None, "check": c.key, "status": "unknown",
                             "reason": f"{c.label}: a limit is set, but the measured runs do not report it"
                             + (f" ({_COUNTED_ONCE})" if counted and c.key == "requests" else "")
                             if c.key in required else "no query was measured"})
    if skipped > total / 2 or not total:
        findings.append({"query": None, "baseline": baseline, "change": None, "check": None, "status": "unknown",
                         "reason": f"only {total - skipped} of {total} planned queries could be judged"})
    bench, settings = result.get("benchmark") or {}, result.get("settings") or {}
    storage = settings.get("storage")
    out = {
        "schema_version": 1, "run_id": result.get("run_id"), "name": result.get("name"),
        "benchmark": bench.get("name"), "scale_factor": bench.get("scale_factor"),
        "rounds": settings.get("rounds"), "repetitions": settings.get("repetitions"), "baseline": baseline,
        "simulated_storage_delay": storage.get("delay") if isinstance(storage, dict) else None,
        "limits": {c.key: {"metric": c.stat, "max_increase": c.max_increase, "min_change": c.min_change}
                   for c in checks},
        "not_checked": [c.key for c in not_checked], "storage_requests_counted": counted, "queries_compared": compared,
        "queries_not_compared": skipped, "findings": findings,
    }
    return _judge(out)


def _judge(gate: dict) -> dict:
    status = {f["status"] for f in gate["findings"]}
    code = REGRESSION if "regression" in status else UNKNOWN if "unknown" in status else PASS
    return {"verdict": VERDICTS[code], "exit_code": code, **{k: v for k, v in gate.items()
                                                            if k not in ("verdict", "exit_code")}}


# ---------------------------------------------------------------- --confirm
def _to_confirm(gate: dict) -> list[dict]:
    """Measured regressions. Wrong results and errors are not chance, so a re-run does not clear them."""
    return [f for f in gate["findings"] if f["status"] == "regression" and f["check"]]


# A result file may come from someone else, so nothing in its run config is trusted: every setting is known, has the
# expected form, and cannot name a command, or a file or program of this machine. Other settings refuse the re-run.
_NOT_REPEATED = {"name", "kind", "description", "queries", "match", "preset", "profile_mode", "storage_requests",
                 "manifest", "request", "annotations", "setting_sources"}     # do not change what is measured
_OVERRIDES = {"catalog", "config", "session", "jvm", "resource_groups"}
_REPEATED = {
    # only a label, but part of the machine fingerprint: never looked up, and no path
    "profile": lambda v: v is None or (isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", v)),
    "engine": lambda v: _rerun_engine(v),
    "benchmark": lambda v: v in benchmarks.builtin(),
    "scale_factor": lambda v: re.fullmatch(r"\d{1,6}(\.\d{1,6})?", str(v)),
    "layout": lambda v: v is None or isinstance(v, str), "layouts": lambda v: _all_text(v),
    "loaders": lambda v: _all_text(v), "access_control": lambda v: v is None or isinstance(v, str),
    "warmup": lambda v: _count(v, 0), "repetitions": lambda v: _count(v, 1), "rounds": lambda v: _count(v, 1),
    "reverse_rounds": lambda v: isinstance(v, bool),
    "timeout": lambda v: re.fullmatch(r"\d{1,6}(\.\d{1,3})?(ms|s|m|h)", str(v)),
    "capture_plans": lambda v: isinstance(v, bool),
    "plans_timing": lambda v: v in ("after", "before"),
    "storage_delay": lambda v: v is None or (isinstance(v, str) and v in profiles.storage_delays()),
    # both end up in jvm.config or in the arguments of docker run
    "resources": lambda v: isinstance(v, dict) and set(v) <= {"memory", "cpus"}
    and (v.get("memory") is None or re.fullmatch(r"\d{1,6}([kmg]i?b?)?", str(v["memory"]).lower()))
    and (v.get("cpus") is None or re.fullmatch(r"\d{1,4}(\.\d{1,3})?", str(v["cpus"]))),
    "cluster": lambda v: _local_cluster(v),
    "targets": lambda v: isinstance(v, list) and all(isinstance(t, (str, int, dict)) for t in v),
    "variants": lambda v: v is None or (isinstance(v, list) and all(isinstance(x, dict) for x in v)),
}


def _all_text(v) -> bool:
    return isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))


def _count(v, least: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and least <= v <= 1000


def _local_cluster(v) -> bool:
    if v is None:
        return True
    if isinstance(v, dict) and v.get("type", "docker") not in ("docker", "process"):
        raise GateError(f"only clusters that ldbench starts on this machine can be re-run, not {v['type']!r}")
    return isinstance(v, dict) and set(v) <= {"type", "workers"} and _count(v.get("workers", 0), 0)


# whose builds _check_builds can compare. Never a plugin: the result would choose the code that runs
_RERUN_ENGINES = ("trino", "duckdb", "datafusion")


def _rerun_engine(v) -> bool:
    if v not in _RERUN_ENGINES:
        raise GateError(f"only the engines {', '.join(_RERUN_ENGINES)} can be re-run, not {str(v)[:40]!r}")
    return True


def _check_source(name: str, source: str, engine: str) -> None:
    """The target forms that shared runs accept. No part may start with "-": git and docker would read an option."""
    from .request import _TARGET_RX

    if engine != "trino":
        if not get_engine(engine).release.fullmatch(source):
            raise GateError(f"target {name}: {source[:80]!r} is not an exact release of {engine}")
        return
    if len(source) > 200 or not _TARGET_RX.fullmatch(source) or source == "external" or \
            re.search(r"(?:^|[:/@#])-", source):
        raise GateError(f"target {name}: {source[:80]!r} is not a release, an image, a GitHub ref or a pull request")


def _check_settings(d: dict, what: str, keys: set[str], process: bool, engines: set[str]) -> None:
    """One target or variant of `engines`. In the process runtime Trino runs on this machine without a
    container, where JVM options run commands and config and catalog properties name files and plugins: only
    the reviewed variants may set them. The other engines check their settings themselves."""
    unknown = sorted(k for k in set(d) - keys if not str(k).startswith("x-"))
    if unknown:
        raise GateError(f"{what} has settings a re-run does not know: {', '.join(unknown)}")
    if clean(d.get("name", "")) != str(d.get("name", "")):
        raise GateError(f"{what}: the name has control characters or a workflow command")
    try:
        mine = runconfig.Overrides.from_dict(d).as_dict()
    except ValueError as e:
        raise GateError(f"{what}: {e}") from e
    for engine in sorted(engines - {"trino"}):
        try:
            get_engine(engine).check_config(mine)
        except (AttributeError, ValueError) as e:
            raise GateError(f"{what}: {e}") from e
    if "trino" not in engines:
        return
    reviewed = [{k: v[k] for k in _OVERRIDES if v.get(k)} for f in profiles.variants().values() for v in f["variants"]]
    if mine in reviewed:
        return
    on_host = [k for k in ("jvm", "config", "catalog") if k in mine]
    if process and on_host:
        raise GateError(f"{what} sets {', '.join(on_host)}, which could run commands here: the process runtime starts "
                        "Trino without a container")
    if "{" in str([list(p.values()) for p in (mine.get("catalog") or {}).values()]):
        raise GateError(f"{what} sets a catalog property with a placeholder")


def _checked_config(recorded) -> dict:
    """A copy of the recorded run config with nothing in it that could run a command here (GateError otherwise)."""
    if not isinstance(recorded, dict) or not recorded.get("targets"):
        raise GateError("the result does not contain its run config")
    raw = {k: copy.deepcopy(v) for k, v in recorded.items()
           if k not in _NOT_REPEATED and not str(k).startswith("x-")}
    unknown = sorted(set(raw) - set(_REPEATED))
    if unknown:
        raise GateError(f"the run config has settings a re-run does not know: {', '.join(unknown)}")
    if MASK in json.dumps(raw, default=str):
        raise GateError("the recorded run config has secrets that were masked, so a re-run would use other settings")
    if hidden := stack.PLACEHOLDER.search(json.dumps(raw, default=str)):
        raise GateError(f"the recorded run config has {hidden[0]} where the result hides the storage or the catalog, so a "
                        "re-run would use other settings")
    for k, v in raw.items():
        if not _REPEATED[k](v):
            raise GateError(f"the recorded {k} cannot be used: {str(v)[:80]!r}")
    raw["targets"] = [t if isinstance(t, dict) else {"source": str(t)} for t in raw["targets"]]
    process = runtime() == "process" or "process" in [(c.get("cluster") or {}).get("type") for c in (raw, *raw["targets"])
                                                      if isinstance(c.get("cluster") or {}, dict)]
    engines = set()
    for t in raw["targets"]:
        name, engine = str(t.get("name") or t.get("source"))[:80], t.get("engine", raw.get("engine", "trino"))
        if not _rerun_engine(engine) or not _local_cluster(t.get("cluster")):
            raise GateError(f"target {name}: the recorded cluster cannot be used")
        if t.get("resources") is not None and not _REPEATED["resources"](t["resources"]):
            raise GateError(f"target {name}: the recorded resources cannot be used: {str(t['resources'])[:80]!r}")
        engines.add(engine)
        _check_source(name, str(t.get("source")), engine)
        _check_settings(t, f"target {name}", runconfig.TARGET_KEYS, process, {engine})
    for v in raw.get("variants") or []:
        _check_settings(v, f"variant {str(v.get('name'))[:80]}", runconfig.VARIANT_KEYS, process, engines)
    return raw


def _build(configuration: dict) -> tuple:
    source = configuration.get("source") or {}
    files = build_hashes(source)
    return configuration.get("image"), source.get("commit"), source.get("digest"), files


def _check_builds(result: dict, cfg: runconfig.RunConfig) -> None:
    """The targets still are the builds that were measured. A branch is looked up before anything is built."""
    from . import runner
    from .engines.trino import target as trino_target

    then = {c["target"]: c for c in result["configurations"] if "start_error" not in c}
    for t in cfg.targets:
        if t.name not in then:
            raise GateError(f"{t.name} did not start in the first run")
        if t.engine != "trino":
            if not _build(then[t.name])[-1]:
                raise GateError(f"the result does not say which files of {t.engine} {t.source} were measured "
                                f"(no hashes for {t.name}), so a re-run may measure another build")
            continue
        release = re.search(r"(?:^github:|//github\.com/)trinodb/trino(?:@|/tree/|/commit/)\d+$", t.source)   # resolves to the published image
        if t.source.startswith(("github:", "https:", "pr")) and not release and \
                trino_target.source_of(t.source)["commit"] != _build(then[t.name])[1]:
            raise GateError(f"{t.name} ({t.source}) is now another build than the one that was measured")
    for t in cfg.targets:
        engine, measured = runner.get_engine(t.engine), _build(then[t.name])
        now = engine.resolve(t.source) if t.engine == "trino" else engine.resolve(t.source, measured[-1])
        if _build({"image": now.image, "source": now.source}) != measured:
            raise GateError(f"{t.name} ({t.source}) is now another build than the one that was measured")


def confirm_config(result: dict, gate: dict) -> runconfig.RunConfig:
    """The run config of a re-run of the failing queries: the one recorded in result.json, with the same targets,
    variants, layouts, warmup, repetitions and rounds. Raises GateError when a re-run here would not measure the same
    thing, or could run something else than ldbench and the builds themselves."""
    raw = _checked_config(result.get("run_config"))
    raw["name"] = f"{clean(result.get('name'))} (confirm)"
    raw["queries"] = list(dict.fromkeys(f["query"] for f in _to_confirm(gate)))
    try:
        cfg = runconfig.from_dict(raw)
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        raise GateError(f"the recorded run config cannot be used: {e}") from e

    from . import runner

    if runner.describe_machine(cfg)["fingerprint"] != (result.get("machine") or {}).get("fingerprint"):
        raise GateError("the run was measured on another kind of machine")
    _check_builds(result, cfg)
    return cfg


def confirm(result: dict, gate: dict, checks: Sequence[Check], output: Path) -> dict:
    """Run the failing queries again and keep only the regressions that show up again. When that is not possible
    they become "cannot tell"."""
    failed = _to_confirm(gate)
    if not failed:
        return gate
    from . import report, runner

    info: dict = {"queries": list(dict.fromkeys(f["query"] for f in failed))}
    again: dict | None = None
    try:
        path = runner.run_benchmark(confirm_config(result, gate), output)
        info["result"] = str(path)
        report.write_report([path], path.parent / "report.html", path.parent / "summary.md")
        second = read_json(path)
        first = {c["target"]: _build(c) for c in result["configurations"] if "start_error" not in c}
        moved = sorted({c["target"] for c in second["configurations"]
                        if "start_error" not in c and _build(c) != first.get(c["target"])})
        if moved:   # e.g. a branch that moved after it was looked up
            raise GateError(f"the re-run measured another build of {', '.join(moved)}")
        again = evaluate(second, gate["baseline"], checks)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - no re-run, no verdict
        info["error"] = " ".join(mask_text(stack.mask_secrets(str(e))).split())[:500] or type(e).__name__
    findings = [f if f not in failed else _confirmed(f, again) for f in gate["findings"]]
    return _judge({**gate, "findings": findings + (_only_in_rerun(gate, again) if again else []), "confirm": info})


def _of_change(again: dict, first: dict) -> list[dict]:
    """Findings of the re-run about the same query and configuration, or about the whole run."""
    return [f for f in again["findings"] if f["change"] in (first["change"], None)
            and f["query"] in (first["query"], None)]


def _confirmed(first: dict, again: dict | None) -> dict:
    """What the re-run says about one measured regression. Only a clear "not over the limit" clears it."""
    if again is None:
        return {**first, "status": "unknown", "reason": f"{first['reason']}, not confirmed: no re-run"}
    same = _of_change(again, first)
    mine = next((f for f in same if f["check"] == first["check"] and f["query"] and f.get("value") is not None), None)
    second = {k: mine.get(k) for k in ("base", "value", "ratio", "low", "high")} if mine else None
    if mine and mine["status"] == "regression":
        return {**first, "reason": f"{first['reason']}, again in the re-run", "confirm": second}
    if mine and mine["status"] in ("ok", "small") and not any(f["status"] == "unknown" for f in same):
        return {**first, "status": "note", "reason": f"{first['reason']}, but not in the re-run", "confirm": second}
    why = "over the limit again, but within the noise" if mine and mine["status"] == "noisy" else "cannot tell"
    return {**first, "status": "unknown", "reason": f"{first['reason']}; the re-run: {why}", "confirm": second}


def _only_in_rerun(gate: dict, again: dict) -> list[dict]:
    """The other findings of the re-run. A wrong result or a new error fails here too. A check that is over the limit
    only now fails nothing, but it does not clear a configuration whose query was slower before."""
    failed = _to_confirm(gate)
    known = [(f["query"], f["change"], f["check"], f["status"], f["reason"]) for f in gate["findings"]]
    out = []
    for f in again["findings"]:
        if f["status"] == "ok" or (f["query"], f["change"], f["check"], f["status"], f["reason"]) in known or \
                (f["check"] and any((f["query"], f["change"], f["check"]) == (x["query"], x["change"], x["check"])
                                    for x in failed)):
            continue   # nothing new, or part of the verdict on that regression
        status = f["status"]
        if status in ("regression", "unknown") and (f["check"] or status == "unknown"):
            status = "unknown" if any(f in _of_change(again, x) for x in failed) else "note"
        out.append({**f, "status": status, "reason": f"only in the re-run: {f['reason']}"})
    return out


# ---------------------------------------------------------------- output
_TITLES = (("regression", "Regressions"), ("unknown", "Can't tell"), ("noisy", "Over the limit, but within the noise"),
           ("small", "Over the limit, but by less than the minimum change"), ("note", "Notes"))
MAX_LISTED = 30


def _change(f: dict, check: Check | None) -> str:
    if not check or f.get("value") is None or f.get("base") is None:
        return ""
    s = f"{check.fmt(f['base'])} → {check.fmt(f['value'])}"
    if f.get("ratio") is not None:
        s += f", {(f['ratio'] - 1) * 100:+.1f}%"
    if f.get("low") is not None:
        s += f" [{(f['low'] - 1) * 100:+.0f}%, {(f['high'] - 1) * 100:+.0f}%]"
    if f.get("confirm"):
        s += "; re-run " + _change(f["confirm"], check)
    return s


def _headline(gate: dict) -> str:
    n = {s: len({(f["query"], f["change"]) for f in gate["findings"] if f["status"] == s})
         for s in ("regression", "unknown")}
    s = {PASS: "pass", REGRESSION: f"regression ({n['regression']})", UNKNOWN: f"can't tell ({n['unknown']})"}
    skipped = gate["queries_not_compared"]
    return s[gate["exit_code"]] + (f", {skipped} not compared" if skipped else "")


def _limits(gate: dict, checks: Sequence[Check]) -> str:
    return ", ".join(f"{c.label} +{c.max_increase * 100:g}% and {c.fmt(c.min_change)}" for c in checks
                     if c.key not in gate["not_checked"])


def _facts(gate: dict, checks: Sequence[Check], quote) -> list[str]:
    """What was compared and what was not; `quote` marks text that comes from the result file."""
    out = [(f"{gate['queries_compared']} query comparisons with {quote(gate['baseline'])}. "
            f"Limits: {_limits(gate, checks)}.")]
    if gate.get("simulated_storage_delay"):
        out.append(f"The times are not those of a real object store: a proxy simulated the storage delay "
                   f"{quote(gate['simulated_storage_delay'])}.")
    missing = [c for c in checks if c.key in gate["not_checked"]]
    if gate.get("storage_requests_counted") and any(c.key == "requests" for c in missing):
        out.append(f"Not checked: storage requests. {_COUNTED_ONCE}.")
        missing = [c for c in missing if c.key != "requests"]
    if missing:
        out.append(f"Not checked, because the measured runs do not report it: {', '.join(c.label for c in missing)}.")
    if gate.get("rounds") == 1:
        out.append("One round: the baseline ran before the change, so slow drift of the machine counts as a change. "
                   "Use --rounds 2 or more.")
    if gate.get("confirm"):
        c = gate["confirm"]
        out.append(f"Re-run of {quote(', '.join(c['queries']))}: "
                   + (f"not possible, {quote(c['error'])}" if c.get("error") else f"see {quote('confirm/' + Path(c['result']).parent.name)} in the run directory"))
    return out


def _sections(gate: dict, checks: Sequence[Check]):
    """(title, [(queries, change, reason, numbers)]) with the findings that only differ in the query on one line."""
    by_key = {c.key: c for c in checks}
    for status, title in _TITLES:
        rows: dict[tuple, list[str]] = {}
        findings = gate["findings"]
        if status in ("noisy", "small"):   # the largest increases first, the list may be cut
            findings = sorted(findings, key=lambda f: -(f.get("ratio") or math.inf))
        for f in findings:
            if f["status"] == status:
                key = (f["change"] or "", f["reason"], _change(f, by_key.get(f["check"])))
                rows.setdefault(key, []).append(f["query"] or "all queries")
        if rows:
            yield title, [(", ".join(dict.fromkeys(q)), *k) for k, q in rows.items()]


def text(gate: dict, checks: Sequence[Check] = CHECKS) -> str:
    """For a terminal or a CI log."""
    lines = [f"gate: {_headline(gate)}", *_facts(gate, checks, clean)]
    for title, rows in _sections(gate, checks):
        lines += ["", f"{title}:"]
        lines += [f"- {clean(f'{q}  {change}' if change else q)}: {clean(reason)}{f' ({numbers})' if numbers else ''}"
                  for q, change, reason, numbers in rows[:MAX_LISTED]]
        if len(rows) > MAX_LISTED:
            lines.append(f"  … {len(rows) - MAX_LISTED} more (see --json)")
    return "\n".join(lines) + "\n"


def _code(s: str) -> str:
    """Text from a result file as inline code, so it cannot add markup, links or mentions to a comment."""
    s = clean(s).replace("`", "'")
    return f"`{s}`" if s else ""


def markdown(gate: dict, checks: Sequence[Check] = CHECKS) -> str:
    """A pull request comment."""
    def cell(s: str) -> str:
        return _code(s).replace("|", "\\|")

    lines = [f"### ldbench gate: {_headline(gate)}", "",
             _code(f"{gate['name']} · {gate['benchmark']} SF{gate['scale_factor']} · run {gate['run_id']}"), ""]
    lines += [f"- {fact}" for fact in _facts(gate, checks, _code)]
    for title, rows in _sections(gate, checks):
        lines += ["", f"**{title}**", "", "| query | configuration | what | change [95% interval] |", "|---|---|---|---|"]
        lines += [f"| {cell(q)} | {cell(change)} | {cell(reason)} | {numbers} |"
                  for q, change, reason, numbers in rows[:MAX_LISTED]]
        if len(rows) > MAX_LISTED:
            lines += ["", f"{len(rows) - MAX_LISTED} more in the JSON output."]
    return "\n".join(lines) + "\n"
