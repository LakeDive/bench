"""Result correctness: compare query output with the official TPC answer sets.

Answer files are only published for SF1. For other scale factors the report compares
result fingerprints across configurations instead (all configurations of a run read the
same dataset, so their results must agree). Results of different engines may differ in the last
digits, so they are compared cell by cell instead (compare_results).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import hashlib
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .benchmarks import Benchmark

ABS_TOL = 0.01      # answers are printed with 2 decimals (TPC-DS sometimes 6)
REL_TOL = 1e-6


def norm_cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float, decimal.Decimal)):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return str(v).strip()


def fingerprint(rows: list[tuple]) -> str:
    h = hashlib.sha256()
    for row in rows:
        cells = []
        for c in row:
            c = norm_cell(c)
            cells.append("NULL" if c is None else f"{c:.2f}" if isinstance(c, float) else c)
        h.update(("\x1f".join(cells) + "\n").encode())
    return h.hexdigest()[:16]


def _num(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


def _cells_equal(actual: Any, expected: str | None) -> bool:
    if expected is None:
        return actual is None
    if actual is None:
        return expected == "-"  # a few answer files print NULL strings as "-"
    if actual is None:
        return False
    if isinstance(actual, float):
        e = _num(expected)
        return e is not None and abs(actual - e) <= max(ABS_TOL, REL_TOL * abs(e))
    if isinstance(actual, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", actual):
        return expected.startswith(actual)
    # CHAR padding in the reference system leaves extra spaces inside concatenated strings
    return "".join(str(actual).split()) == "".join(expected.split())


def _rows_equal(a: list[Any], e: list[str | None]) -> bool:
    return len(a) == len(e) and all(_cells_equal(x, y) for x, y in zip(a, e))


_ROWCOUNT = re.compile(r"^\(\d+ rows?\)$|^\d+ (?:rows?|record\(s\)) selected\.?$|^Elapsed:", re.IGNORECASE)
_SEPARATOR = re.compile(r"^[-|+ \t]+$")
_DASHES = re.compile(r"-+")
_NOISE = re.compile(r"^(?:-+ OUTPUT Query \d+|INSERT \d+ \d+|(?:CREATE|DROP|SELECT) \d*)\s*$"
                    r"|^(?:SQL\*Plus:|SQL>|Copyright \(c\)|Connected\.|Disconnected from|With the Partitioning"
                    r"|Advanced Analytics and Real Application Testing)")


def _fixed_width_cells(line: str, spans: list[tuple[int, int]]) -> list[str]:
    """Assign each whitespace-separated token to the column it starts in. Some answer files
    are off by one character after tab expansion, so a token starting one position before
    a column belongs to that column."""
    chunks = [(m.start(), m.group(0)) for m in re.finditer(r"\S+(?: \S+)*", line)]
    starts = [a for a, _ in spans]
    def fits(k: int, pos: int, text: str) -> bool:  # numbers are right aligned, text is left aligned
        upper = starts[k + 1] if k + 1 < len(starts) else 10**9
        return starts[k] - 3 <= pos and pos + len(text) <= upper
    if len(chunks) == len(spans) and all(fits(k, pos, text) for k, (pos, text) in enumerate(chunks)):
        return [c[1] for c in chunks]  # every column present in its own column range
    cells = [[] for _ in spans]
    for m in re.finditer(r"\S+", line):
        k = max((j for j, a in enumerate(starts) if a <= m.start() + 1), default=0)
        cells[k].append(m.group(0))
    return [" ".join(c) for c in cells]


def _null(c: str) -> str | None:
    c = c.strip()
    # answer files print NULL as an empty field, "%" (some SQL*Plus files) or "[NULL]"
    return None if c in ("", "%", "[NULL]") else c


def parse_answer(path: Path, fmt: str) -> list[list[str | None]]:
    """Parse an official answer file.

    TPC-H files and some TPC-DS files are pipe separated. Most TPC-DS files are SQL*Plus
    output: a header line, a dashed line whose dash groups give the column positions
    (after expanding tabs), records wrapped over several physical lines when they are wide
    (one header/dash pair per physical line), and a "N rows selected." trailer per result
    set (two-statement queries have two result sets).
    """
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")  # some answer files are Latin-1 (e.g. "CÔTE D'IVOIRE")
    lines = [ln.expandtabs(8) for ln in text.splitlines()]
    rows: list[list[str | None]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or _ROWCOUNT.match(line.strip()) or _NOISE.match(line.strip()):
            i += 1
            continue
        # header line followed by a dash line: SQL*Plus block (possibly several pairs)
        segments: list[list[tuple[int, int]]] = []
        while i + 1 < len(lines) and lines[i].strip() and "|" not in lines[i] \
                and _SEPARATOR.match(lines[i + 1]) and "-" in lines[i + 1]:
            segments.append([(m.start(), m.end()) for m in _DASHES.finditer(lines[i + 1])])
            i += 2
        if segments:
            record: list[str | None] = []
            part = 0
            while i < len(lines) and not _ROWCOUNT.match(lines[i].strip()) and not _NOISE.match(lines[i].strip()):
                ln = lines[i]
                if part == 0 and ln.strip() and i + 1 < len(lines) and _SEPARATOR.match(lines[i + 1]) \
                        and "-" in lines[i + 1]:
                    break  # header of the next result set
                i += 1
                if not ln.strip() and part == 0:
                    continue
                record += [_null(c) for c in _fixed_width_cells(ln, segments[part])]
                part += 1
                if part == len(segments):
                    rows.append(record)
                    record, part = [], 0
            continue
        # pipe separated: header line, optional separator, data until a blank/trailer line
        i += 1  # header
        while i < len(lines) and lines[i].strip() and not _ROWCOUNT.match(lines[i].strip()):
            if not _SEPARATOR.match(lines[i]):
                rows.append([_null(c) for c in lines[i].split("|")])
            i += 1
    return rows


def _sort_key(row: list[Any]) -> tuple:
    out = []
    for c in row:
        if c is None:
            out.append((0, ""))
        elif isinstance(c, float):
            out.append((1, f"{c:020.1f}"))
        else:
            f = _num(c) if isinstance(c, str) else None
            out.append((1, f"{f:020.1f}") if f is not None else (2, c))
    return tuple(out)


def compare(actual_rows: list[tuple], expected: list[list[str | None]]) -> dict:
    actual = [[norm_cell(c) for c in r] for r in actual_rows]
    if len(actual) != len(expected):
        return {"status": "mismatch", "detail": f"row count {len(actual)} != expected {len(expected)}"}
    if all(_rows_equal(a, e) for a, e in zip(actual, expected)):
        return {"status": "match"}
    # ties in ORDER BY may legitimately permute rows: compare order-insensitively
    a_sorted, e_sorted = sorted(actual, key=_sort_key), sorted(expected, key=_sort_key)
    for a, e in zip(a_sorted, e_sorted):
        if not _rows_equal(a, e):
            return {"status": "mismatch", "detail": f"first differing row: got {a!r}, expected {e!r}"[:500]}
    return {"status": "match", "detail": "rows match ignoring order of ties"}


# ---------------------------------------------------------------- results of two engines
ENGINE_RULES = (f"integers, text, dates and NULL must be equal (spaces at the end of a text are ignored); other "
                f"numbers may differ by {ABS_TOL} or by {REL_TOL:g} of their value, so a smaller difference is not seen; "
                "the order of rows is not checked")
MAX_ROW_COMPARISONS = 1_000_000   # 2 to 3 seconds; many rows that only differ in numbers need the square of their count
_EXACT_FLOAT = 2.0**53            # above it a float no longer holds every integer


class _Undecided(Exception):
    pass


def exact_cell(v: Any) -> Any:
    """A cell for results of different engines, as JSON: unlike in norm_cell integers stay integers, and nothing
    is turned into a text that another value could have. The Python types are those of base.StatementResult."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, decimal.Decimal):
        return int(v) if v.is_finite() and v.as_tuple().exponent >= 0 else float(v)
    if isinstance(v, dt.datetime):
        return (v.astimezone(dt.UTC) if v.tzinfo else v).isoformat()
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return f"{v // dt.timedelta(microseconds=1)} us"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "0x" + bytes(v).hex()
    if isinstance(v, (list, tuple)):
        return [exact_cell(x) for x in v]
    if isinstance(v, dict):
        return {"map": sorted(([exact_cell(k), exact_cell(x)] for k, x in v.items()), key=repr)}
    return str(v).rstrip(" ")


def exact_hash(rows: list[list[Any]]) -> str:
    """For results that are too large to keep: equal only if every exact_cell is, in the same order."""
    h = hashlib.sha256()
    for r in rows:
        h.update((json.dumps([exact_cell(c) for c in r]) + "\n").encode())
    return h.hexdigest()[:16]


def _has_float(v: Any) -> bool:
    if isinstance(v, dict):
        v = v["map"]
    return any(map(_has_float, v)) if isinstance(v, list) else isinstance(v, float)


def _text(v: str) -> str:
    """Engines differ in whether a date plus an interval is a date or a timestamp at midnight."""
    return re.sub(r"^(\d{4}-\d{2}-\d{2})T00:00:00$", r"\1", v)


def _all_agree(ours: list[Any], theirs: list[Any]) -> bool | None:
    agree: bool | None = True
    for a, b in zip(ours, theirs):
        one = _cells_agree(a, b)
        if one is False:
            return False
        agree = agree and one
    return agree


def _cells_agree(a: Any, b: Any) -> bool | None:
    """Two exact_cells of different engines (ENGINE_RULES); None: cannot be said."""
    if isinstance(a, dict) and isinstance(b, dict):
        a, b = a["map"], b["map"]
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and _all_agree(a, b)
    numbers = [isinstance(x, (int, float)) and not isinstance(x, bool) for x in (a, b)]
    if not all(numbers):
        return _text(a) == _text(b) if isinstance(a, str) and isinstance(b, str) else type(a) is type(b) and a == b
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if not (math.isfinite(a) and math.isfinite(b)):
        return a == b or (math.isnan(a) and math.isnan(b))
    near = abs(a - b) <= max(ABS_TOL, REL_TOL * max(abs(a), abs(b)))
    if isinstance(a, float) and isinstance(b, float):
        return near
    # An integer (or DECIMAL without decimals) of one engine is a floating number of the other. Two whole numbers are
    # compared exactly, because results of older versions kept integers as floats; otherwise it may be a rounding error.
    if float(a).is_integer() and float(b).is_integer() and abs(a) < _EXACT_FLOAT:
        return a == b
    return None if near else False


def _match_rows(rows: list[list[Any]], others: list[list[Any]]) -> dict:
    """Pairs rows regardless of their order: by the cells that must be equal, then, among rows that only differ in
    other numbers, with the first free one within the tolerance."""
    tolerant = [any(_has_float(r[k]) for r in (*rows, *others)) for k in range(len(rows[0]))]
    work = 0

    def key(row: list[Any]) -> str:
        return json.dumps(["" if t else _text(c) if isinstance(c, str) else c for c, t in zip(row, tolerant)])

    def by_number(row: list[Any]) -> list[tuple]:
        return [(1, c) if isinstance(c, (int, float)) and not math.isnan(c) else (0, 0.0)
                for c, t in zip(row, tolerant) if t]

    def agree(r: list[Any], o: list[Any]) -> bool | None:
        nonlocal work
        work += 1
        if work > MAX_ROW_COMPARISONS:
            raise _Undecided("too many rows that only differ in numbers to pair them")
        return _all_agree(r, o)

    def missing(r: list[Any], candidates: list[list[Any]], who: str) -> dict:
        near = f"; the closest one is {candidates[0]!r}" if candidates else ""
        return {"status": "mismatch", "detail": f"{who} for {r!r}{near}"[:500]}

    groups: dict[str, tuple[list, list]] = {}
    for side, all_rows in enumerate((rows, others)):
        for r in sorted(all_rows, key=by_number):
            groups.setdefault(key(r), ([], []))[side].append(r)
    undecided = False
    for ours, theirs in groups.values():
        left, unpaired = list(theirs), []
        for r in ours:
            k = next((k for k, o in enumerate(left) if agree(r, o)), None)
            if k is None:
                unpaired.append(r)
            else:
                left.pop(k)
        for r in unpaired:
            if all(agree(r, o) is False for o in theirs):
                return missing(r, left or theirs, "no matching row of the other engine")
        for o in left:
            if all(agree(r, o) is False for r in ours):
                return missing(o, unpaired or ours, "no matching row, only the other engine has one")
        if len(ours) != len(theirs):
            return missing((unpaired or left)[0], [], "the engines do not return the same number of rows")
        undecided = undecided or bool(unpaired)
    if undecided:
        raise _Undecided("rows are within the tolerance of several others, or an integer is close to a rounded number")
    return {"status": "match", "detail": "the same rows in another order, which is not checked"}


def compare_results(result: dict, reference: dict, sql: str = "") -> dict:
    """Whether two engines returned the same rows: {"status": match | mismatch | not-compared, "detail"}. Both are
    `result` records: {rows, data, exact}, `data` as exact_cells (missing or cut for large results), `exact` the
    exact_hash. Their fingerprints are no help: they round, also integers above 2^53. A different order of rows is a
    match that `detail` mentions, because ties in ORDER BY may permute rows. `sql`: the query, to say that a
    difference may come from its LIMIT."""
    verdict = _compare_results(result, reference)
    if verdict["status"] == "mismatch" and not (result.get("exact") and reference.get("exact")) \
            and _compare_results(*_as_older_results(result, reference))["status"] != "mismatch":
        return {"status": "not-compared", "detail": "equal except for what results of older ldbench versions did not "
                "keep: spaces around text, the types of booleans, arrays and binary values, the zone of a time"}
    if verdict["status"] == "mismatch" and _LIMIT.search(re.sub(r"--[^\n]*", "", sql)):
        verdict["detail"] = ("the query has a LIMIT, and rows that tie at its cut may differ between correct results: "
                             + verdict["detail"])
    return verdict


def _as_older_results(result: dict, reference: dict) -> list[dict]:
    """The records with no more than results from before exact_cell hold (norm_cell): text without the spaces around
    it, booleans, arrays and binary values as Python writes them, timestamps in their own zone."""
    def columns(r: dict, test: Callable[[Any], bool]) -> set[int]:
        return {k for row in r.get("data") or [] for k, c in enumerate(row) if test(c)}

    def text(c: Any) -> bool:
        return isinstance(c, str)

    unreadable: set[int] = set()   # columns whose older texts cannot be turned into values again
    for new, old in ((result, reference), (reference, result)):
        unreadable |= columns(new, lambda c: isinstance(c, (list, dict))) & columns(old, text)
        unreadable |= columns(new, lambda c: text(c) and c.startswith("0x")) & columns(
            old, lambda c: text(c) and c.startswith(("b'", 'b"')))

    def older(k: int, c: Any) -> Any:
        if k in unreadable and c is not None:
            return "?"
        if isinstance(c, bool):
            return str(c).lower()
        if isinstance(c, str) and _ZONED.fullmatch(c):
            with contextlib.suppress(ValueError, OverflowError):   # a text that only looks like a time
                return dt.datetime.fromisoformat(c).astimezone(dt.UTC).isoformat()
        return c.strip() if isinstance(c, str) else c

    return [{**r, "data": [[older(k, c) for k, c in enumerate(row)] for row in r.get("data") or []]} for r in (result, reference)]


_ZONED = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?[+-]\d\d:\d\d")


_LIMIT = re.compile(r"\blimit\s+\d|\bfetch\s+(?:first|next)\b", re.IGNORECASE)


def _compare_results(result: dict, reference: dict) -> dict:
    if result["rows"] != reference["rows"]:
        return {"status": "mismatch", "detail": f"{result['rows']} rows, the other engine returned {reference['rows']}"}
    if result.get("exact") and result.get("exact") == reference.get("exact"):
        return {"status": "match"}
    rows, others = result.get("data") or [], reference.get("data") or []
    if len(rows) < result["rows"] or len(others) < reference["rows"]:
        return {"status": "not-compared", "detail": f"the {result['rows']} rows were not kept"}
    widths = {len(r) for r in (*rows, *others)}
    if len(widths) > 1:
        return {"status": "mismatch", "detail": f"rows of {' and '.join(map(str, sorted(widths)))} columns"}
    try:
        if all(map(_all_agree, rows, others)):
            return {"status": "match"}
        return _match_rows(rows, others)
    except _Undecided as e:
        return {"status": "not-compared", "detail": str(e)}


def validate(bench: Benchmark, qid: str, sf: str, result_sets: list[list[tuple]]) -> dict:
    files = bench.answer_file(qid, sf)
    if not files:
        return {"status": "no-reference"}
    rows = [r for rs in result_sets for r in rs]
    exception = (bench.answer_exceptions or {}).get(qid)
    if exception and exception.get("skip"):
        return {"status": "no-reference", "detail": "official answer not usable: " + " ".join(exception["reason"].split())}
    drop = set(exception.get("ignore_columns", [])) if exception else set()
    last = None
    for f in files:
        try:
            expected = parse_answer(f, bench.answers_format or "")
        except Exception as e:  # noqa: BLE001
            return {"status": "unparsable-reference", "reference": f.name, "detail": str(e)}
        if drop:
            expected = [[c for k, c in enumerate(r) if k not in drop] for r in expected]
            actual = [tuple(c for k, c in enumerate(r) if k not in drop) for r in rows]
        else:
            actual = rows
        res = compare(actual, expected)
        res["reference"] = f.name
        if exception and res["status"] == "match":
            res["detail"] = (f"columns {sorted(k + 1 for k in drop)} not compared: {exception['reason']}"
                             + (f"; {res['detail']}" if res.get("detail") else ""))
        if res["status"] == "match":
            return res
        last = res
    return last or {"status": "no-reference"}
