"""Findings of a query profile: what stands out in it, by simple rules over the common format (queryprofile.py), so that
every engine gets them. docs/query-profile.md lists the rules.

They are not part of the document: site.py computes them when it builds the site, so better rules also reach old results.

A rule says what was measured, never a cause the profile does not show. It is silent as soon as a number it needs is null.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .report import fmt_bytes, fmt_ms

# When a rule speaks. Shares are of the wall time for phases and of the statement's scheduled time for work.
MIN_MS = 50                   # less time in a phase or in work is never worth a finding
PHASE_SHARE = {"queued": 0.1, "planning": 0.25, "starting": 0.15, "result": 0.2, "finishing": 0.15, "client": 0.2,
               "unaccounted": 0.2}
MIN_WORK_SHARE = 0.05         # work below this is never worth a finding, however odd it is
OPERATOR_SHARE = 0.4          # one operator
EXCHANGE_SHARE = 0.2          # all operators that send or receive between stages
READ_SHARE = 0.3              # read calls
OFF_CPU_SHARE = 0.5           # scheduled, but not on a processor
SCAN_BLOCKED_SHARE = 0.3      # of the lifetime of the units of the scan's stage
SKEW = 1.75                   # slowest task / average task; with two tasks it can never be more than 2
JOIN_GROWTH = 10              # rows out / rows in
ESTIMATE_OFF = 10             # estimated / actual rows, or the other way round
MANY_ROWS = 100_000           # join and estimate rules: fewer rows do not matter
SCAN_ROWS, SCAN_KEPT = 1_000_000, 0.01        # a scan of at least so many rows that returns at most this part
MANY_FILES, BYTES_PER_FILE = 100, 10**6       # so many files with at most so much read from each
MANY_DELETE_FILES = 10
CACHE_MIN_BYTES, CACHE_MISSED = 10**7, 0.5    # part of the bytes that came from storage although a cache was in use
MANY_REQUESTS, SMALL_REQUEST_BYTES = 100, 128 * 1024
MAX_PER_RULE = 3              # the ones with the most time
SERIOUS_SHARE = 0.2           # failed tasks and spill rank at least like a phase with this share of the wall time


def findings(doc: dict) -> list[dict]:
    """What stands out in a checked profile, in general most time first:

    - ``rule``: name of the rule; ``stage`` / ``operator``: ids it is about, or None
    - ``text``: one or two plain sentences with the numbers
    - ``time``: ``{"ms", "kind": wall | scheduled | blocked, "share", "of", "what"}``, or None when the profile has no time
      for it. ``share`` is the part of the field ``of``; ``what`` says whose time it is when that is not what the text is about
    - ``numbers``: the fields of the profile it was made from; lists are addressed by id, e.g. ``stages[3].tasks``

    Findings overlap, so their times must not be added up. Wall time and the time of parallel work cannot be compared.
    To order them all the same, a share of the work counts as that share of the phase in which work was done. Failed tasks
    and spill are serious even when little time or none is known. `off_cpu` holds for most statements and names no place in
    the plan, so it comes last.
    """
    phases, wall = doc["phases_ms"], doc["wall_ms"]
    busy = phases["running"] if phases["running"] is not None else phases["unaccounted"]
    working = max(0.0, busy) / wall if wall else 0.0

    def weight(rule: Any, f: dict) -> float:
        if rule is _off_cpu:
            return -2.0
        least = SERIOUS_SHARE if rule in (_failed_tasks, _spill) else -1.0
        if f["time"] is None:
            return least
        return max(least, f["time"]["share"] * (f.pop("_during", working) if f["time"]["kind"] != "wall" else 1.0))

    out = []
    for rule in _RULES:
        found = sorted(((weight(rule, f), f) for f in rule(doc)), key=lambda x: -x[0])[:MAX_PER_RULE]
        out += [(w, {"rule": rule.__name__.strip("_"), **f}) for w, f in found]
    return [f for _, f in sorted(out, key=lambda x: -x[0])]   # stable: rules in their order


# ---------------------------------------------------------------- helpers
def _finding(text: str, numbers: dict[str, Any], time: dict | None = None, stage: str | None = None,
             operator: str | None = None) -> dict:
    return {"text": text, "time": time, "stage": stage, "operator": operator,
            "numbers": {k: v for k, v in numbers.items() if v is not None}}


def _time(ms: float, whole: float, kind: str, of: str, what: str | None = None) -> dict:
    return {"ms": round(ms, 3), "kind": kind, "share": round(ms / whole, 4), "of": of, "what": what}


def _work(doc: dict, ms: float | None, what: str | None = None) -> dict | None:
    """The time of a finding about work: `ms` of the statement's scheduled time."""
    whole = doc["time"]["scheduled_ms"]
    return _time(ms, whole, "scheduled", "time.scheduled_ms", what) if ms is not None and whole else None


def _all_of(doc: dict, o: dict) -> dict | None:
    """All time of the operator a finding is about, which can be more than what the finding costs."""
    return _work(doc, o["time"]["scheduled_ms"], "the whole operator")


def _much(time: dict | None, share: float = MIN_WORK_SHARE) -> bool:
    return time is not None and time["share"] >= share and time["ms"] >= MIN_MS


def _short(time: dict | None) -> bool:
    return time is not None and time["ms"] < MIN_MS


def _pct(share: float) -> str:
    return f"{share * 100:.0f}%" if share >= 0.01 or not share else f"{share * 100:.2g}%"


def _times(ratio: float) -> str:
    return f"{ratio:,.0f}x" if ratio >= 10 else f"{ratio:.1f}x"


def _operators(doc: dict, *kinds: str) -> list[dict]:
    return [o for o in doc["operators"] or [] if not kinds or o["kind"] in kinds]


def _scans(doc: dict) -> list[dict]:
    return [o for o in _operators(doc, "scan") if o["scan"] is not None]


def _called(o: dict) -> str:
    table = o["scan"] and o["scan"]["table"]
    return f"{o['name']} ({table})" if table else f"{o['name']} ({o['id']})"


def _table(o: dict) -> str:
    return f"The scan of {o['scan']['table'] or o['id']}"


def _of(o: dict, *fields: str) -> dict[str, Any]:
    """Numbers of an operator by the name of their field."""
    out = {}
    for field in fields:
        value: Any = o
        for key in field.split("."):
            value = None if value is None else value[key]
        out[f"operators[{o['id']}].{field}"] = value
    return out


# ---------------------------------------------------------------- phases: wall time
_PHASE_TEXT = {
    "queued": "The statement waited {ms} before it was analyzed and planned ({share} of the wall time).",
    "starting": "Scheduling the first tasks took {ms} ({share} of the wall time).",
    "result": "Sending the result to the client took {ms} after the work was done ({share} of the wall time).",
    "finishing": "{ms} passed after the last task ({share} of the wall time).",
    "client": "{ms} passed outside the engine, before it accepted the statement or after it was done "
              "({share} of the wall time).",
    "unaccounted": "The engine does not say what happened in {ms} ({share} of the wall time).",
}


def _phase(doc: dict) -> Iterator[dict]:
    phases, wall = doc["phases_ms"], doc["wall_ms"]
    for name, text in _PHASE_TEXT.items():
        ms = phases[name]
        if name == "unaccounted" and phases["running"] is None:
            continue   # the running phase is in there
        if wall and ms is not None and ms >= MIN_MS and ms / wall >= PHASE_SHARE[name]:
            time = _time(ms, wall, "wall", "wall_ms")
            yield _finding(text.format(ms=fmt_ms(ms), share=_pct(time["share"])),
                           {f"phases_ms.{name}": ms, "wall_ms": wall}, time)


def _planning(doc: dict) -> Iterator[dict]:
    phases, wall = doc["phases_ms"], doc["wall_ms"]
    known = {k: phases[k] for k in ("analysis", "planning") if phases[k] is not None}
    ms = sum(known.values())
    if not wall or ms < MIN_MS or ms / wall < PHASE_SHARE["planning"]:
        return
    time = _time(ms, wall, "wall", "wall_ms")
    text = f"{' and '.join(known).capitalize()} took {fmt_ms(ms)} ({_pct(time['share'])} of the wall time)."
    numbers = {**{f"phases_ms.{k}": v for k, v in known.items()}, "wall_ms": wall}
    slowest = max((s for s in doc["planning"]["steps"] or [] if s["ms"]), key=lambda s: s["ms"], default=None)
    if slowest:
        text += f" The slowest step the engine names is {slowest['name']} with {fmt_ms(slowest['ms'])}."
        numbers[f"planning.steps[{slowest['name']}].ms"] = slowest["ms"]
    yield _finding(text, numbers, time)


# ---------------------------------------------------------------- work: scheduled and blocked time
def _expensive_operator(doc: dict) -> Iterator[dict]:
    for o in _operators(doc):
        time = _work(doc, o["time"]["scheduled_ms"])
        if _much(time, OPERATOR_SHARE):
            yield _finding(f"{_called(o)} used {_pct(time['share'])} of the scheduled time of all operators and tasks: "
                           f"{fmt_ms(time['ms'])}.",
                           {**_of(o, "time.scheduled_ms", "time.cpu_ms"), "time.scheduled_ms": doc["time"]["scheduled_ms"]},
                           time, o["stage"], o["id"])


def _reading(doc: dict) -> Iterator[dict]:
    io = doc["io"]
    time = _work(doc, io["read_ms"])
    if _much(time, READ_SHARE):
        size = "" if io["input_bytes"] is None else f" for {fmt_bytes(io['input_bytes'])} of table data"
        yield _finding(f"{_pct(time['share'])} of the scheduled time was spent in read calls: {fmt_ms(time['ms'])}{size}.",
                       {"io.read_ms": io["read_ms"], "io.input_bytes": io["input_bytes"],
                        "time.scheduled_ms": doc["time"]["scheduled_ms"]}, time)


def _off_cpu(doc: dict) -> Iterator[dict]:
    t = doc["time"]
    if t["scheduled_ms"] is None or t["cpu_ms"] is None:
        return
    time = _work(doc, t["scheduled_ms"] - t["cpu_ms"])
    if _much(time, OFF_CPU_SHARE):
        yield _finding(f"{_pct(time['share'])} of the scheduled time was not CPU time: threads were held for "
                       f"{fmt_ms(time['ms'])} without computing. The profile does not say why; reads that block the thread, "
                       "garbage collection and more threads than cores look the same here.",
                       {"time.scheduled_ms": t["scheduled_ms"], "time.cpu_ms": t["cpu_ms"]}, time)


def _scan_waited(doc: dict) -> Iterator[dict]:
    stages = {s["id"]: s for s in doc["stages"]}
    for o in _scans(doc):
        s, blocked = stages[o["stage"]], o["time"]["blocked_ms"]
        lived = s["time"]["total_ms"]
        if o["time"]["blocked_on"] != "scan_input" or not blocked or not lived or None in (s["start_ms"], s["end_ms"]):
            continue
        time = _time(blocked, lived, "blocked", f"stages[{s['id']}].time.total_ms")
        if blocked >= MIN_MS and time["share"] >= SCAN_BLOCKED_SHARE:
            text = (f"{_table(o)} was blocked for {fmt_ms(blocked)}, {_pct(time['share'])} of the lifetime of all units of "
                    f"stage {s['id']}. A scan waits for the next piece of the table, an asynchronous read or memory.")
            during = min(1.0, max(0.0, s["end_ms"] - s["start_ms"]) / doc["wall_ms"]) if doc["wall_ms"] else 0.0
            yield {**_finding(text, {**_of(o, "time.blocked_ms"), f"stages[{s['id']}].time.total_ms": lived}, time,
                              s["id"], o["id"]), "_during": during}


def _task_skew(doc: dict) -> Iterator[dict]:
    for s in doc["stages"]:
        tasks, spent = s["task_list"] or [], s["time"]["scheduled_ms"]
        if (s["tasks"] or 0) < 2 or not spent or not tasks or any(t["time"]["scheduled_ms"] is None for t in tasks):
            continue
        # the list can be cut, but it keeps the slowest task, and tasks and time of the stage count all of them
        slowest, average = max(tasks, key=lambda t: t["time"]["scheduled_ms"]), spent / s["tasks"]
        ms = slowest["time"]["scheduled_ms"]
        time = _work(doc, ms - average, "above the average task")
        if ms / average < SKEW or not _much(time):
            continue
        path = f"stages[{s['id']}]"
        numbers = {f"{path}.task_list[{slowest['worker']}].time.scheduled_ms": ms, f"{path}.time.scheduled_ms": spent,
                   f"{path}.tasks": s["tasks"]}
        text = (f"The slowest of {s['tasks']} tasks of stage {s['id']} (on {slowest['worker']}) was scheduled for "
                f"{fmt_ms(ms)}, {_times(ms / average)} the average of {fmt_ms(average)}.")
        if s["rows_in"] and slowest["rows_in"] is not None:
            text += f" It got {_times(slowest['rows_in'] / (s['rows_in'] / s['tasks']))} the average number of rows."
            numbers |= {f"{path}.task_list[{slowest['worker']}].rows_in": slowest["rows_in"], f"{path}.rows_in": s["rows_in"]}
        yield _finding(text, numbers, time, s["id"])


def _exchange(doc: dict) -> Iterator[dict]:
    ops = _operators(doc, "exchange_send", "exchange_receive")
    parts, cut = [o["time"]["scheduled_ms"] for o in ops], {c["what"] for c in doc["cut"]}
    if None in parts or cut & {"operators", "stages"}:
        return
    time = _work(doc, sum(parts))
    if _much(time, EXCHANGE_SHARE):
        received = [w["exchange_bytes_in"] for w in doc["workers"] or []]
        known = bool(received) and None not in received and "workers" not in cut
        numbers = {f"operators[{o['id']}].time.scheduled_ms": p for o, p in zip(ops, parts, strict=True)}
        yield _finding(f"Sending and receiving data between stages took {_pct(time['share'])} of the scheduled time: "
                       f"{fmt_ms(time['ms'])}{f' for {fmt_bytes(sum(received))}' if known else ''}.",
                       {**dict(sorted(numbers.items(), key=lambda x: -x[1])[:10]),
                        "time.scheduled_ms": doc["time"]["scheduled_ms"],
                        **{f"workers[{w['id']}].exchange_bytes_in": w["exchange_bytes_in"]
                           for w in (doc["workers"] or [])[:10] if known}}, time)


def _spill(doc: dict) -> Iterator[dict]:
    if not doc["spilled_bytes"]:
        return
    text, numbers = f"{fmt_bytes(doc['spilled_bytes'])} were spilled to local disk because memory was short.", {
        "spilled_bytes": doc["spilled_bytes"], "memory.peak_user_bytes": doc["memory"]["peak_user_bytes"]}
    top = max((o for o in _operators(doc) if o["spilled_bytes"]), key=lambda o: o["spilled_bytes"], default=None)
    if top is None:
        yield _finding(text, numbers)
    else:
        yield _finding(f"{text} {_called(top)} spilled the most: {fmt_bytes(top['spilled_bytes'])}.",
                       {**numbers, **_of(top, "spilled_bytes", "time.scheduled_ms")},
                       _work(doc, top["time"]["scheduled_ms"], "the whole operator that spilled the most"), top["stage"],
                       top["id"])


# ---------------------------------------------------------------- rows
def _join_growth(doc: dict) -> Iterator[dict]:
    built = {o["parent"] for o in _operators(doc, "join_build")}
    for o in _operators(doc, "join"):
        if not o["rows_in"] or (o["rows_out"] or 0) < MANY_ROWS or o["rows_out"] / o["rows_in"] < JOIN_GROWTH:
            continue
        time = _all_of(doc, o)
        if _short(time):
            continue
        side = "the rows of its probe side" if o["id"] in built else "its input rows"
        yield _finding(f"{_called(o)} returned {_times(o['rows_out'] / o['rows_in'])} {side}: {o['rows_out']:,} rows from "
                       f"{o['rows_in']:,}.", _of(o, "rows_in", "rows_out", "time.scheduled_ms"),
                       time, o["stage"], o["id"])


def _estimate(doc: dict) -> Iterator[dict]:
    # Only scans and joins: other operators can run once per task before the results are merged, or receive a copy per
    # worker. Their rows then differ from the estimate although the optimizer was right.
    for o in _operators(doc, "scan", "join"):
        expected, got = o["estimated_rows_out"], o["rows_out"]
        if o["kind"] == "join" and (o["join"] or {}).get("type") not in ("inner", "semi", "cross"):
            continue   # another operator can return the rows of an outer join that found no partner
        if expected is None or got is None or max(expected, got) < MANY_ROWS:
            continue
        off, time = max(expected, got) / max(1, min(expected, got)), _all_of(doc, o)
        if off < ESTIMATE_OFF or _short(time):
            continue
        text = f"The optimizer expected {expected:,} rows from {_called(o)}, it returned {got:,} ({_times(off)} "
        text += "more)." if got > expected else (
            "fewer). Filters added while the query ran and a LIMIT also lower the number of rows.")
        yield _finding(text, _of(o, "estimated_rows_out", "rows_out", "time.scheduled_ms"), time, o["stage"], o["id"])


# ---------------------------------------------------------------- scans and storage
def _low_selectivity(doc: dict) -> Iterator[dict]:
    for o in _scans(doc):
        read, kept, time = o["scan"]["io"]["input_rows"], o["rows_out"], _all_of(doc, o)
        if read is None or kept is None or read < SCAN_ROWS or kept / read > SCAN_KEPT or not _much(time):
            continue
        pruned = [f"{p['read']:,} of {p['total']:,} {name}" for name, p in (
            ("files", o["scan"]["files"]), ("row groups", o["scan"]["row_groups"])) if None not in (p["read"], p["total"])]
        yield _finding(f"{_table(o)} read {read:,} rows and returned {kept:,} ({_pct(kept / read)})."
                       + (f" It read {' and '.join(pruned)}." if pruned else ""),
                       _of(o, "scan.io.input_rows", "rows_out", "scan.files.read", "scan.files.total",
                           "scan.row_groups.read", "scan.row_groups.total", "time.scheduled_ms"),
                       time, o["stage"], o["id"])


def _little_per_file(doc: dict) -> Iterator[dict]:
    for o in _scans(doc):
        files, size = o["scan"]["files"]["read"], o["scan"]["io"]["input_bytes"]
        time = _all_of(doc, o)
        if files is None or size is None or files < MANY_FILES or size / files > BYTES_PER_FILE or not _much(time):
            continue
        yield _finding(f"{_table(o)} read {files:,} files and only {fmt_bytes(size / files)} from each on average.",
                       _of(o, "scan.files.read", "scan.io.input_bytes", "time.scheduled_ms"), time, o["stage"], o["id"])


def _delete_files(doc: dict) -> Iterator[dict]:
    for o in _scans(doc):
        files, deletes = o["scan"]["files"]["read"], sum(v or 0 for v in o["scan"]["delete_files"].values())
        time = _all_of(doc, o)
        if not files or deletes < max(MANY_DELETE_FILES, files) or not _much(time):
            continue
        yield _finding(f"{_table(o)} applied {deletes:,} delete files or deletion vectors to {files:,} data files.",
                       _of(o, "scan.files.read", *(f"scan.delete_files.{k}" for k in o["scan"]["delete_files"]),
                           "time.scheduled_ms"), time, o["stage"], o["id"])


def _cache_missed(doc: dict) -> Iterator[dict]:
    io = doc["io"]
    size, stored, cached = io["input_bytes"], io["storage_bytes"], io["cache_read_bytes"]
    if None in (size, stored, cached) or not (cached or io["cache_loaded_bytes"]) or size < CACHE_MIN_BYTES \
            or stored / size < CACHE_MISSED:
        return
    yield _finding(f"The file system cache was in use, but {fmt_bytes(stored)} came from storage for "
                   f"{fmt_bytes(size)} of table data.",
                   {f"io.{k}": io[k] for k in ("input_bytes", "storage_bytes", "cache_read_bytes", "cache_loaded_bytes",
                                               "read_ms")}, _work(doc, io["read_ms"], "all read calls"))


def _requests(doc: dict) -> list[dict]:
    return (doc["storage"] or {}).get("requests") or []


def _small_requests(doc: dict) -> Iterator[dict]:
    for r in _requests(doc):
        count, size = r["count"], r["bytes"]
        if (r["op"], r["purpose"]) != ("GET", "data") or not count or size is None or count < MANY_REQUESTS \
                or size / count > SMALL_REQUEST_BYTES:
            continue
        took = "" if r["ms"]["p50"] is None else f" Half of them took more than {fmt_ms(r['ms']['p50'])}."
        yield _finding(f"{count:,} requests read data from the storage, {fmt_bytes(size / count)} each on average.{took}",
                       {f"storage.requests[GET data].{k}": v for k, v in (("count", count), ("bytes", size),
                                                                         ("ms.p50", r["ms"]["p50"]))})


def _storage_pushback(doc: dict) -> Iterator[dict]:
    counts = {k: sum(r[k] or 0 for r in _requests(doc)) for k in ("throttled", "retries")}
    if not any(counts.values()):
        return
    said = {"throttled": "{:,} told to slow down", "retries": "{:,} repeated after a failure"}
    text = ", ".join(said[k].format(n) for k, n in counts.items() if n)
    yield _finding(f"Requests to the object storage: {text}.", {
        f"storage.requests[{r['op']} {r['purpose']}].{k}": r[k] for r in _requests(doc) for k in counts if r[k]})


def _failed_tasks(doc: dict) -> Iterator[dict]:
    failed = {f"stages[{s['id']}].failed_tasks": s["failed_tasks"] for s in doc["stages"] if s["failed_tasks"]}
    if failed:
        n = sum(failed.values())
        said = "1 task failed and was repeated" if n == 1 else f"{n:,} tasks failed and were repeated"
        yield _finding(f"{said} or ended the query.", failed)


_RULES = (_phase, _planning, _expensive_operator, _reading, _off_cpu, _scan_waited, _task_skew, _exchange, _spill,
          _join_growth, _estimate, _low_selectivity, _little_per_file, _delete_files, _cache_missed, _small_requests,
          _storage_pushback, _failed_tasks)
