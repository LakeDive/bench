"""`ldbench engines check <name>`: does an engine keep the promises of base.py that every run relies on?

It resolves and starts the engine, runs a few statements that need no tables, and stops it. It does not look at
speed, benchmark tables or how complete the engine's statistics are."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import sqlglot

from .. import queryprofile, stack, validate
from ..benchmarks import CANONICAL_DIALECT, translate
from .base import CAPABILITIES, PULLED_SPEC, Engine

TYPED = ("SELECT 7 AS an_int, CAST(12.34 AS DECIMAL(10, 2)) AS a_decimal, CAST(1.5 AS DOUBLE) AS a_double, "
         "'x' AS a_string, DATE '2020-02-29' AS a_date, TRUE AS a_bool, CAST(NULL AS INTEGER) AS a_null")
TYPED_ROW = [7, 12.34, 1.5, "x", "2020-02-29", True, None]   # as validate.exact_cell sees it
THREE_ROWS = "WITH t (x) AS (VALUES (2), (3), (1)) SELECT x FROM t ORDER BY x"
NO_TABLE = "SELECT count(*) FROM ldbench_no_such_table"
# 10^13 combinations that all have to be looked at
SLOW = ("WITH d (x) AS (VALUES (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)) SELECT count(*) FROM "
        + " CROSS JOIN ".join(f"d AS d{i}" for i in range(13))
        + " WHERE (" + " + ".join(f"d{i}.x * {i + 1}" for i in range(13)) + ") % 1009 = 1")
CANCEL_AFTER_S = 3
CANCEL_WITHIN_S = 60


class Failed(Exception):
    pass


def _expect(ok: Any, message: str) -> None:
    if not ok:
        raise Failed(message)


def check(engine: Engine, spec: str, cluster: dict | None = None, resources: dict | None = None,
          report: Callable[[str, str | None], None] = lambda name, error: None) -> bool:
    """Runs every check, tells `report(check, error or None)` and returns whether all passed. After a failed
    resolve or start the rest cannot run; a started engine is always stopped."""
    passed = True

    def run(name: str, fn: Callable[[], Any]) -> Any:
        nonlocal passed
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001 - whatever the plugin raises is its result
            passed = False
            report(name, str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}")
            return None
        report(name, None)
        return out

    run("interface", lambda: _interface(engine))
    target = run(f"resolve {spec}", lambda: _resolve(engine, spec))
    if target is None:
        return False
    running = run("start", lambda: engine.start(target, {}, resources or {}, cluster=cluster, label="engine-check"))
    if running is None:
        return False
    external = (cluster or {}).get("type") == "external"
    try:
        run("effective config", lambda: _effective_config(running))
        limit = engine.timeout_settings("10m") if hasattr(engine, "timeout_settings") else None
        session = run("open a session", lambda: running.session(None, limit or {}))
        if session is not None:
            def sql(text: str) -> str:
                return text if engine.sql_dialect == CANONICAL_DIALECT else translate(text, engine.sql_dialect)

            run("typed rows", lambda: _typed_rows(session, sql))
            run("a failed query raises", lambda: _failed_query(session, sql))
            run("cancel", lambda: _cancel(session, sql))
            if "explain" in engine.capabilities:
                run("explain", lambda: _expect((session.explain(sql(THREE_ROWS)) or "").strip(), "no plan text"))
            if "query_profile" in engine.capabilities:
                run("query profile", lambda: _query_profile(session, engine, sql(THREE_ROWS)))
            for owner, hook in (CAPABILITIES[c] for c in sorted(engine.capabilities & set(CAPABILITIES))):
                if owner == "running":
                    run(hook, lambda hook=hook: _expect(callable(getattr(running, hook, None)),
                                                        f"the running engine has no {hook}()"))
            run("close the session", session.close)
    finally:
        run("stop", lambda: _stop(running, external))
    return passed


def _interface(engine: Engine) -> None:
    sqlglot.Dialect.get_or_raise(engine.sql_dialect)
    unknown = set(engine.capabilities) - set(CAPABILITIES)
    _expect(not unknown, f"unknown capabilities {sorted(unknown)}; known: {sorted(CAPABILITIES)}")
    missing = [CAPABILITIES[c][1] for c in sorted(engine.capabilities)
               if CAPABILITIES[c][0] == "engine" and not callable(getattr(engine, CAPABILITIES[c][1], None))]
    _expect(not missing, f"the engine has no {', '.join(missing)}()")


def _resolve(engine: Engine, spec: str):
    target = engine.resolve(spec)
    if PULLED_SPEC.fullmatch(spec):
        with ThreadPoolExecutor(2) as pool:
            again = list(pool.map(engine.resolve, [spec] * 2))
        _expect(again == [target] * 2, f"calls from two threads gave {again!r}, not {target!r}")
    _expect(target.engine == engine.name, f"target.engine is {target.engine!r}, not {engine.name!r}")
    _expect(target.version and isinstance(target.version, str), f"target.version is {target.version!r}")
    json.dumps([target.source, target.image, target.version_number])   # stored in result.json
    return target


def _effective_config(running) -> None:
    text = json.dumps(running.effective_config)   # stored in result.json and published
    _expect(not any(k in text for k in stack.secret_keys()),
            "effective_config contains the storage secret key; it is published")


def _typed_rows(session, sql: Callable[[str], str]) -> None:
    r = session.execute(sql(TYPED))
    got = [validate.exact_cell(c) for c in r.rows[0]]
    _expect(len(r.rows) == 1 and got == TYPED_ROW and list(map(type, got)) == list(map(type, TYPED_ROW)), f"got {r.rows!r}, expected one row like {TYPED_ROW!r}")
    names = ["an_int", "a_decimal", "a_double", "a_string", "a_date", "a_bool", "a_null"]
    _expect([c.lower() for c in r.columns or []] == names, f"column names are {r.columns!r}")
    _expect(isinstance(r.wall_ms, (int, float)) and r.wall_ms > 0, f"wall_ms is {r.wall_ms!r}")
    json.dumps(r.engine_stats)
    rows = session.execute(sql(THREE_ROWS)).rows
    _expect([validate.norm_cell(x) for (x,) in rows] == [1.0, 2.0, 3.0], f"ORDER BY returned {rows!r}")
    session.execute(sql(THREE_ROWS), fetch=False)


def _usable(session, sql: Callable[[str], str], after: str) -> None:
    try:
        rows = session.execute(sql(THREE_ROWS)).rows
    except Exception as e:
        raise Failed(f"the session is not usable after {after}: {e}") from e
    _expect(len(rows) == 3, f"after {after} the session returned {rows!r}")


def _failed_query(session, sql: Callable[[str], str]) -> None:
    try:
        r = session.execute(sql(NO_TABLE))
    except Exception as e:  # noqa: BLE001 - this is what should happen
        _expect(str(e).strip(), "the error has no message")
    else:
        raise Failed(f"a query on a table that does not exist returned {r.rows!r}")
    _usable(session, sql, "a failed query")


def _cancel(session, sql: Callable[[str], str]) -> None:
    session.cancel()   # nothing runs: must not fail
    outcome: list[str] = []

    def slow() -> None:
        try:
            outcome.append(f"returned {session.execute(sql(SLOW)).rows!r}")
        except Exception:  # noqa: BLE001
            outcome.append("raised")

    thread = threading.Thread(target=slow, daemon=True)
    thread.start()
    thread.join(CANCEL_AFTER_S)
    _expect(thread.is_alive(), f"the long query {(outcome or ['?'])[0]} before it was cancelled")
    started = time.monotonic()
    session.cancel()
    thread.join(CANCEL_WITHIN_S)
    _expect(not thread.is_alive(), f"the query still runs {CANCEL_WITHIN_S} s after cancel()")
    _expect(outcome == ["raised"], f"the cancelled query {outcome[0]} instead of raising "
                                   f"({time.monotonic() - started:.1f} s after cancel())")
    _usable(session, sql, "a cancelled query")


def _query_profile(session, engine: Engine, statement: str) -> None:
    doc = queryprofile.finish(session.query_profile(statement), engine.name)
    _expect(doc["wall_ms"] > 0, f"wall_ms is {doc['wall_ms']!r}")
    _expect(doc["rows_out"] in (None, 3), f"rows_out is {doc['rows_out']!r} for a query that returns 3 rows")
    text = json.dumps(doc)
    _expect(not any(k in text for k in stack.secret_keys()), "the profile contains the storage secret key; it is published")


def _stop(running, external: bool) -> None:
    running.stop()
    if external:
        return   # ldbench does not stop a cluster it did not start
    try:
        session = running.session(None, {})
        session.execute("SELECT 1")
    except Exception:  # noqa: BLE001 - nothing answers any more
        return
    raise Failed("the engine still answers queries after stop()")
