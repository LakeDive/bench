"""`ldbench gate`: did the change make a run slower or wrong? Turns one result.json into an exit code.

Every other target of the run is compared with the baseline target in the same variant and layout. A query fails a
check when its median grew by more than the limit, by at least the minimum absolute change, and the bootstrap
interval of the ratio (stats.ratio_ci) excludes "no change". Wrong results and new errors always fail. Whatever
could not be compared is listed; it never counts as a pass.
"""

from __future__ import annotations

import copy
import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from . import benchmarks, runconfig, stats, validate
from .report import _measured, fmt_bytes, fmt_ms
from .report.loadreport import is_load
from .util import read_json, result_file

PASS, REGRESSION, UNKNOWN = 0, 1, 2          # exit codes
VERDICTS = {PASS: "pass", REGRESSION: "regression", UNKNOWN: "can't tell"}


class GateError(ValueError):
    """The gate cannot judge this input (exit 2)."""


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
    # measured runs do not count storage requests yet (profile mode does, but only once per query): listed as not
    # checked until an engine reports them in its statistics
    Check("requests", "storage requests", "storage_requests", "count", 0.10, 10),
    # what the table scans read, from storage or a file system cache; hardly varies between runs
    Check("bytes", "bytes read", "physical_input_bytes", "bytes", 0.05, 1e6),
)


# ---------------------------------------------------------------- options
_UNITS = {"time": {"ms": 1, "s": 1000}, "bytes": {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9}, "count": {"": 1}}


def parse_percent(text: str) -> float:
    """"10%" -> 0.1. The sign is required: 0.1 could mean 10% or 0.1%."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", text.strip())
    if not m:
        raise GateError(f"{text!r} is not a percentage such as 10%")
    return float(m.group(1)) / 100


def parse_amount(text: str, kind: str) -> float:
    """"50ms", "1.5s", "1MB" or a plain count, in the unit result.json uses."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]*)", text.strip().lower())
    if not m or m.group(2) not in _UNITS[kind]:
        example = {"time": "50ms or 1s", "bytes": "1MB", "count": "10"}[kind]
        raise GateError(f"{text!r} is not an amount such as {example}")
    return float(m.group(1)) * _UNITS[kind][m.group(2)]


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
    baseline = baseline or targets[0]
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
    try:
        return (benchmarks.load(result["benchmark"]["name"]).user_queries.get(query) or {}).get("requires")
    except (KeyError, OSError, ValueError):
        return None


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


def _same_rows(a: dict, b: dict) -> bool:
    """Whether two recorded results agree, with the tolerance and tie handling of the answer check."""
    if a.get("fingerprint") == b.get("fingerprint"):
        return True
    if "data" not in a or "data" not in b:
        return False
    expected = [[None if c is None else str(c) for c in row] for row in a["data"]]
    return validate.compare([tuple(row) for row in b["data"]], expected)["status"] == "match"


def compare(check: Check, base: Sequence[float], change: Sequence[float]) -> dict:
    """One check of one query, both sides with at least stats.MIN_SAMPLES values: status ok, regression or noisy
    (over the limit, but the interval includes "no change")."""
    b, c = statistics.median(base), statistics.median(change)
    out = {"status": "ok", "base": b, "value": c, "ratio": c / b if b else None}
    if c - b < check.min_change or c <= b:
        return out
    if b == 0:   # no ratio: more than nothing is over any limit; the runs must not overlap
        return {**out, "status": "regression" if min(change) > max(base) else "noisy"}
    if c / b - 1 <= check.max_increase:
        return out
    r = stats.ratio_ci(base, change)
    return {**out, "low": r["low"], "high": r["high"], "status": "regression" if r["significant"] else "noisy"}


def _error(q: dict) -> str:
    return " ".join(str(q.get("error") or "no message").split())[:200]


def _compare_query(result: dict, base: dict, change: dict, bq: dict | None, cq: dict | None, query: str,
                   checks: Sequence[Check], reported: set[str]) -> list[dict]:
    """Findings of one query. status: regression, unknown (cannot tell), noisy, note, or ok."""
    def one(status: str, reason: str, **kw) -> list[dict]:
        return [{"status": status, "reason": reason, **kw}]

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
        elif not _same_rows(br, cr):
            out += one("note", "returns other rows than the baseline (as many); ties under a LIMIT can do that, "
                               "check the query")

    values = {c.key: (_measured(bq, c.stat), _measured(cq, c.stat)) for c in checks}
    nb, nc = len(_measured(bq, "wall_ms")), len(_measured(cq, "wall_ms"))
    if min(nb, nc) < stats.MIN_SAMPLES:
        return out + one("unknown", f"{nb} and {nc} measured runs; an interval needs {stats.MIN_SAMPLES} on each side")
    s = result.get("settings") or {}
    planned = (s.get("rounds") or 0) * (s.get("repetitions") or 0)
    if min(nb, nc) < planned:
        out += one("unknown", f"interrupted: {nb} and {nc} of {planned} measured runs")
    for c in checks:
        b, h = values[c.key]
        if len(b) >= stats.MIN_SAMPLES and len(h) >= stats.MIN_SAMPLES:
            r = compare(c, b, h)
            why = {"regression": f"more {c.label}", "noisy": f"{c.label} over the limit, but within the noise"}
            out.append({"check": c.key, "reason": why.get(r["status"], ""), **r})
        elif b or h:
            out += one("unknown", f"{c.label} reported for {len(b)} and {len(h)} runs", check=c.key)
        elif c.key in reported:
            out += one("unknown", f"{c.label} not reported", check=c.key)
    return out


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
    compared = 0
    for base, change, base_id, change_id in pairs:
        def add(items: list[dict], query: str | None, ids=(base_id, change_id)) -> None:
            findings.extend({"query": query, "baseline": ids[0], "change": ids[1], "check": None, **i} for i in items)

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
        for qid in queries:
            items = _compare_query(result, base, change, by.get((base["id"], qid)), by.get((change["id"], qid)), qid,
                                   checks, reported)
            compared += any(i.get("check") == "wall" and i["status"] != "unknown" for i in items)
            add(items, qid)
    not_checked = [c for c in checks if c.key not in reported]
    for c in not_checked:
        if c.key in required or c.key == "wall":
            findings.append({"query": None, "baseline": baseline, "change": None, "check": c.key, "status": "unknown",
                             "reason": f"{c.label}: a limit is set, but the measured runs do not report it"
                             if c.key in required else "no query was measured"})
    if not compared and not any(f["status"] == "unknown" for f in findings):
        findings.append({"query": None, "baseline": baseline, "change": None, "check": None, "status": "unknown",
                         "reason": "no query could be compared"})
    bench, settings = result.get("benchmark") or {}, result.get("settings") or {}
    out = {
        "schema_version": 1, "run_id": result.get("run_id"), "name": result.get("name"),
        "benchmark": bench.get("name"), "scale_factor": bench.get("scale_factor"),
        "rounds": settings.get("rounds"), "repetitions": settings.get("repetitions"), "baseline": baseline,
        "limits": {c.key: {"metric": c.stat, "max_increase": c.max_increase, "min_change": c.min_change}
                   for c in checks},
        "not_checked": [c.key for c in not_checked], "queries_compared": compared, "findings": findings,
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


def confirm_config(result: dict, gate: dict) -> runconfig.RunConfig:
    """The run config of a re-run of the failing queries: the one recorded in result.json, with the same targets,
    variants, layouts, warmup, repetitions and rounds. Raises GateError when a re-run here would not measure the same
    thing, or would run commands taken from a result file."""
    raw = copy.deepcopy(result.get("run_config"))
    if not isinstance(raw, dict) or not raw.get("targets"):
        raise GateError("the result does not contain its run config")
    clusters = [raw.get("cluster"), *(t.get("cluster") for t in raw["targets"] if isinstance(t, dict))]
    for kind in ((c or {}).get("type", "docker") for c in clusters):
        if kind not in ("docker", "process"):
            raise GateError(f"only clusters that ldbench starts on this machine can be re-run, not {kind!r}")
    raw["queries"] = list(dict.fromkeys(f["query"] for f in _to_confirm(gate)))
    raw["name"] = f"{result.get('name')} (confirm)"
    for k in ("match", "profile_mode"):
        raw.pop(k, None)
    try:
        cfg = runconfig.from_dict(raw)
    except (KeyError, TypeError, ValueError) as e:
        raise GateError(f"the recorded run config cannot be used: {e}") from e

    from . import runner

    if runner.describe_machine(cfg)["fingerprint"] != (result.get("machine") or {}).get("fingerprint"):
        raise GateError("the run was measured on another kind of machine")
    recorded = {c["target"]: c for c in result["configurations"] if "start_error" not in c}
    for t in cfg.targets:
        if t.name not in recorded:
            raise GateError(f"{t.name} did not start in the first run")
        now, then = runner.get_engine(t.engine).resolve(t.source), recorded[t.name]
        build = then.get("source") or {}
        if (now.image, now.source.get("commit"), now.source.get("digest")) != \
                (then.get("image"), build.get("commit"), build.get("digest")):
            raise GateError(f"{t.name} ({t.source}) is now another build than the one that was measured")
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
        report.write_report([path], path.parent / "report.html", path.parent / "summary.md")
        info["result"] = str(path)
        again = evaluate(read_json(path), gate["baseline"], checks)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - no re-run, no verdict
        info["error"] = " ".join(str(e).split())[:500] or type(e).__name__
    findings = [f if f not in failed else _confirmed(f, again, info.get("error")) for f in gate["findings"]]
    return _judge({**gate, "findings": findings, "confirm": info})


def _confirmed(first: dict, again: dict | None, error: str | None) -> dict:
    """What the re-run says about one measured regression."""
    if again is None:
        return {**first, "status": "unknown", "reason": f"{first['reason']}, not confirmed: no re-run ({error})"}
    same = [f for f in again["findings"] if f["change"] in (first["change"], None)
            and f["query"] in (first["query"], None)]
    for f in same:   # a wrong result or an error in the re-run fails, whatever was slow before
        if f["status"] == "regression" and not f["check"]:
            return {**first, "reason": f"{first['reason']}; in the re-run {f['reason']}"}
    mine = [f for f in same if f["check"] == first["check"] and f["query"]]
    second = {k: mine[0].get(k) for k in ("base", "value", "ratio", "low", "high")} if mine else None
    if mine and mine[0]["status"] == "regression":
        return {**first, "reason": f"{first['reason']}, again in the re-run", "confirm": second}
    if mine and mine[0]["status"] in ("ok", "noisy") and not any(f["status"] == "unknown" for f in same):
        return {**first, "status": "note", "reason": f"{first['reason']}, but not in the re-run", "confirm": second}
    return {**first, "status": "unknown", "reason": f"{first['reason']}; the re-run cannot tell"}


# ---------------------------------------------------------------- output
_TITLES = (("regression", "Regressions"), ("unknown", "Can't tell"), ("noisy", "Over the limit, but within the noise"),
           ("note", "Notes"))
MAX_LISTED = 30


def _change(f: dict, check: Check | None) -> str:
    if not check or f.get("value") is None:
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
    return s[gate["exit_code"]]


def _limits(gate: dict, checks: Sequence[Check]) -> str:
    return ", ".join(f"{c.label} +{c.max_increase * 100:g}% and {c.fmt(c.min_change)}" for c in checks
                     if c.key not in gate["not_checked"])


def _facts(gate: dict, checks: Sequence[Check], quote=str) -> list[str]:
    """What was compared and what was not; `quote` marks text that comes from the result file."""
    out = [(f"{gate['queries_compared']} query comparisons with {quote(gate['baseline'])}. "
            f"Limits: {_limits(gate, checks)}.")]
    missing = [c.label for c in checks if c.key in gate["not_checked"]]
    if missing:
        out.append(f"Not checked, because the measured runs do not report it: {', '.join(missing)}.")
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
        for f in gate["findings"]:
            if f["status"] == status:
                key = (f["change"] or "", f["reason"], _change(f, by_key.get(f["check"])))
                rows.setdefault(key, []).append(f["query"] or "all queries")
        if rows:
            yield title, [(", ".join(dict.fromkeys(q)), *k) for k, q in rows.items()]


def text(gate: dict, checks: Sequence[Check] = CHECKS) -> str:
    lines = [f"gate: {_headline(gate)}", *_facts(gate, checks)]
    for title, rows in _sections(gate, checks):
        lines += ["", f"{title}:"]
        lines += [f"  {q}  {change}: {reason}{f' ({numbers})' if numbers else ''}"
                  for q, change, reason, numbers in rows[:MAX_LISTED]]
        if len(rows) > MAX_LISTED:
            lines.append(f"  … {len(rows) - MAX_LISTED} more (see --json)")
    return "\n".join(lines) + "\n"


def _code(s: str) -> str:
    """Text from a result file as inline code, so it cannot add markup, links or mentions to a comment."""
    s = " ".join(str(s).replace("`", "'").split())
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
