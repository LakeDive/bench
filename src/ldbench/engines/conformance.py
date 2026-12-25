"""`ldbench engines check <name>`: does an engine keep the promises of base.py that every run relies on?

It resolves and starts the engine, runs a few statements that need no tables, and stops it. It does not look at
speed, benchmark tables or how complete the engine's statistics are."""

from __future__ import annotations

import functools
import json
import math
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from typing import Any

import sqlglot

from .. import command_cluster, queryprofile, stack, validate
from ..benchmarks import CANONICAL_DIALECT, translate
from ..runner import _TimeLimit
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
STATEMENT_TIMEOUT_S = 60
SESSIONS = 4   # at the same time


class Failed(Exception):
    pass


class _TimedOut(Failed):
    pass


class _EngineStuck(Failed):
    """The engine kept running a statement after cancel(); skip later checks and stop it."""


def _expect(ok: Any, message: str) -> None:
    if not ok:
        raise Failed(message)


def _call(fn: Callable[[], Any], timeout_s: float, what: str,
          on_timeout: Callable[[], None] | None = None) -> Any:
    """Run fn() in a daemon thread with a hard wall-clock time limit."""
    done = threading.Event()
    box: list[Any] = []
    err: list[BaseException] = []

    def target() -> None:
        try:
            box.append(fn())
        except BaseException as e:  # noqa: BLE001
            err.append(e)
        finally:
            done.set()

    threading.Thread(target=target, daemon=True).start()
    if not done.wait(timeout_s):
        if on_timeout is not None:
            with suppress(Exception):
                on_timeout()
        raise _TimedOut(f"{what} did not finish within {timeout_s:g} s")
    if err:
        raise err[0]
    return box[0]


class _BoundedSession:
    """Wraps a session so every statement, cancel() and close() has a wall-clock time limit."""

    def __init__(self, session: Any, timeout_s: float):
        self.raw = session
        self._timeout_s = timeout_s

    def _best_effort_cancel(self) -> None:
        def _cancel() -> None:
            with suppress(Exception):
                self.raw.cancel()

        t = threading.Thread(target=_cancel, daemon=True)
        t.start()
        t.join(min(2.0, self._timeout_s))

    def execute(self, sql: str, fetch: bool = True):
        return _call(lambda: self.raw.execute(sql, fetch=fetch), self._timeout_s,
                     "a statement", on_timeout=self._best_effort_cancel)

    def explain(self, sql: str):
        return _call(lambda: self.raw.explain(sql), self._timeout_s,
                     "explain()", on_timeout=self._best_effort_cancel)

    def query_profile(self, sql: str):
        return _call(lambda: self.raw.query_profile(sql), self._timeout_s,
                     "query_profile()", on_timeout=self._best_effort_cancel)

    def cancel(self) -> None:
        _call(self.raw.cancel, self._timeout_s, "cancel()")

    def close(self) -> None:
        _call(self.raw.close, self._timeout_s, "close()")


def check(engine: Engine, spec: str, cluster: dict | None = None, resources: dict | None = None,
          report: Callable[[str, str | None], None] = lambda name, error: None,
          statement_timeout_s: float | None = None) -> bool:
    """Runs every check, tells `report(check, error or None)` and returns whether all passed. After a failed
    resolve or start the rest cannot run; a started engine is always stopped."""
    timeout_s = STATEMENT_TIMEOUT_S if statement_timeout_s is None else float(statement_timeout_s)
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"statement_timeout_s must be a finite positive number, not {timeout_s}")
    passed = True
    stuck = False

    def run(name: str, fn: Callable[[], Any]) -> Any:
        nonlocal passed, stuck
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001 - whatever the plugin raises is its result
            passed = False
            if isinstance(e, _EngineStuck):
                stuck = True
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
        env = command_cluster.script_env() if (cluster or {}).get("type") == "command" else None
        if env is not None:   # else the engine starts its servers without command_cluster.start()
            run("the scripts get the engine's name", lambda: _expect(
                env.get("LDBENCH_ENGINE") == engine.name,
                f"LDBENCH_ENGINE is {env.get('LDBENCH_ENGINE')!r}, so a `restart` script for several engines "
                'cannot tell which one to start. Add "LDBENCH_ENGINE": self.name to the env that start() '
                "passes to command_cluster.start() (see start() in engines/base.py)"))
        run("effective config", lambda: _effective_config(running))
        limit = engine.timeout_settings("10m") if hasattr(engine, "timeout_settings") else None
        raw_session = run("open a session",
                          lambda: _call(lambda: running.session(None, limit or {}), timeout_s, "session()"))
        if raw_session is not None:
            session = _BoundedSession(raw_session, timeout_s)

            @functools.cache
            def sql(text: str) -> str:
                return text if engine.sql_dialect == CANONICAL_DIALECT else translate(text, engine.sql_dialect)

            run("typed rows", lambda: _typed_rows(session, sql))
            run("a failed query raises", lambda: _failed_query(session, sql))
            run("cancel", lambda: _cancel(session, sql, timeout_s))
            if not stuck:
                if "explain" in engine.capabilities:
                    run("explain", lambda: _expect((session.explain(sql(THREE_ROWS)) or "").strip(), "no plan text"))
                if "query_profile" in engine.capabilities:
                    run("query profile", lambda: _query_profile(session, engine, sql(THREE_ROWS)))
                for owner, hook in (CAPABILITIES[c] for c in sorted(engine.capabilities & set(CAPABILITIES))):
                    if owner == "running" and hook != "session":
                        run(hook, lambda hook=hook: _expect(callable(getattr(running, hook, None)),
                                                            f"the running engine has no {hook}()"))
                run("close the session", session.close)
                if "concurrent_sessions" in engine.capabilities:   # without the session above: these close all sessions
                    def sessions(**limits):
                        return _sessions(running, {**(limit or {}), **limits}, timeout_s)

                    run("concurrent sessions", lambda: _concurrent_sessions(sessions, sql, timeout_s))
                    run("closing sessions", lambda: _closing_sessions(running, sessions, sql))
                    run("time limit in every session", lambda: _time_limit(engine, running, sessions, sql, timeout_s))
                    run("cancel one of several sessions", lambda: _cancel_one(running, sessions, sql, timeout_s))
    finally:
        run("stop", lambda: _stop(running, external, timeout_s))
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
    except _TimedOut as e:
        raise _TimedOut(f"the session is not usable after {after}: {e}") from e
    except Exception as e:
        raise Failed(f"the session is not usable after {after}: {e}") from e
    _expect(len(rows) == 3, f"after {after} the session returned {rows!r}")


def _failed_query(session, sql: Callable[[str], str]) -> None:
    try:
        r = session.execute(sql(NO_TABLE))
    except _TimedOut:
        raise
    except Exception as e:  # noqa: BLE001 - this is what should happen
        _expect(str(e).strip(), "the error has no message")
    else:
        raise Failed(f"a query on a table that does not exist returned {r.rows!r}")
    _usable(session, sql, "a failed query")


def _cancel(session: _BoundedSession, sql: Callable[[str], str], timeout_s: float) -> None:
    session.cancel()   # nothing runs: must not fail
    outcome: list[str] = []

    def slow() -> None:
        try:
            outcome.append(f"returned {session.raw.execute(sql(SLOW)).rows!r}")
        except Exception:  # noqa: BLE001
            outcome.append("raised")

    thread = threading.Thread(target=slow, daemon=True)
    thread.start()
    thread.join(CANCEL_AFTER_S)
    _expect(thread.is_alive(), f"the long query {(outcome or ['?'])[0]} before it was cancelled")
    started = time.monotonic()
    try:
        session.cancel()
    except _TimedOut as e:
        raise _EngineStuck(f"cancel() did not finish within {timeout_s:g} s") from e
    except Exception as e:
        if thread.is_alive():
            raise _EngineStuck(f"cancel() failed: {e}") from e
        raise
    wait_s = min(CANCEL_WITHIN_S, timeout_s)
    thread.join(wait_s)
    if thread.is_alive():
        raise _EngineStuck(f"the query still runs {wait_s:g} s after cancel()")
    _expect(outcome == ["raised"], f"the cancelled query {outcome[0]} instead of raising "
                                   f"({time.monotonic() - started:.1f} s after cancel())")
    try:
        _usable(session, sql, "a cancelled query")
    except _TimedOut as e:
        raise _EngineStuck(str(e)) from e


@contextmanager
def _sessions(running, properties: dict, timeout_s: float):
    """SESSIONS sessions, opened at the same time."""
    opened = _together(lambda _: _BoundedSession(running.session(None, properties), timeout_s),
                       list(range(SESSIONS)), timeout_s)
    for s in opened:
        if isinstance(s, Exception):
            for ok in opened:
                if not isinstance(ok, Exception):
                    with suppress(Exception):
                        ok.close()
            raise s
    try:
        yield opened
    finally:
        def _close_quietly(s: _BoundedSession) -> None:
            with suppress(Exception):
                s.close()

        with suppress(Failed):
            _together(_close_quietly, opened, timeout_s)


def _together(fn: Callable[[Any], Any], sessions: list, within_s: float) -> list:
    """fn(session) in a thread for each session; Failed when one is not back in time."""
    results: list = [None] * len(sessions)

    def call(i: int) -> None:
        try:
            results[i] = fn(sessions[i])
        except Exception as e:  # noqa: BLE001 - looked at by the caller
            results[i] = e

    threads = [threading.Thread(target=call, args=(i,), daemon=True) for i in range(len(sessions))]
    for t in threads:
        t.start()
    deadline = time.monotonic() + within_s
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    _expect(not any(t.is_alive() for t in threads), f"a session did not answer within {within_s:g} s")
    return results


def _values(result) -> list:
    return [validate.norm_cell(x) for (x,) in result.rows]


def _concurrent_sessions(sessions, sql: Callable[[str], str], timeout_s: float) -> None:
    def right(session) -> None:
        for _ in range(5):
            _expect(_values(r := session.execute(sql(THREE_ROWS))) == [1.0, 2.0, 3.0],
                    f"a session returned {r.rows!r} while others ran")
            count = session.execute(sql(THREE_ROWS), fetch=False).row_count
            _expect(count == 3, f"row_count is {count!r} for 3 rows with fetch=False")

    wait_s = min(CANCEL_WITHIN_S, timeout_s)
    with sessions() as opened:
        for e in _together(right, opened, wait_s):
            if e:
                raise e if isinstance(e, Failed) else Failed(f"a query failed while others ran: {e}")
        slow = _LongQuery(opened[0], sql, timeout_s)
        try:
            next_to_it = _together(right, opened[1:], wait_s)
            still_running = slow.running()
        finally:
            if slow.running():
                slow.cancel()
        for e in next_to_it:
            if e:
                raise e if isinstance(e, Failed) else Failed(f"a query failed next to a long one: {e}")
        _expect(still_running, "the other sessions waited until the long query ended")


class _LongQuery:
    """SLOW in a session, in its own thread."""

    def __init__(self, session: _BoundedSession, sql: Callable[[str], str], timeout_s: float):
        self.session, self.timeout_s, self.error, self.rows = session, timeout_s, None, None

        def run() -> None:
            try:
                self.rows = session.raw.execute(sql(SLOW)).rows
            except Exception as e:  # noqa: BLE001
                self.error = e

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.thread.join(CANCEL_AFTER_S)

    def running(self) -> bool:
        return self.thread.is_alive()

    def cancel(self) -> None:
        self.session.cancel()
        wait_s = min(CANCEL_WITHIN_S, self.timeout_s)
        self.thread.join(wait_s)
        _expect(not self.running(), f"a query still runs {wait_s:g} s after cancel()")
        _expect(self.error is not None, f"the cancelled query returned {self.rows!r}")


def _closing_sessions(running, sessions, sql: Callable[[str], str]) -> None:
    before = json.dumps(running.effective_config, sort_keys=True)
    with sessions() as opened:
        opened.pop().close()
        for s in opened:
            _usable(s, sql, "another one was closed")
    with sessions() as opened:   # a load test closes every session between its levels
        _usable(opened[0], sql, "all sessions were closed")
    _expect(json.dumps(running.effective_config, sort_keys=True) == before,
            "the engine is not the same after its sessions were closed (effective_config, e.g. a restart)")


def _restart_said(running) -> Callable[[Exception | None], str | None]:
    """A function that says what is wrong with the error of a statement which another one ended, None if nothing: it
    has the error_kind, and the restart is recorded when it fails."""
    def restarts() -> int:
        return len((running.effective_config or {}).get("restarts") or [])

    before = restarts()

    def wrong(e: Exception | None) -> str | None:
        if getattr(e, "error_kind", None) != "engine_restarted":
            return f"failed without the error_kind engine_restarted: {e}"
        return None if restarts() > before else \
            f"failed with engine_restarted, but effective_config['restarts'] has no entry for it: {e}"
    return wrong


def _time_limit(engine: Engine, running, sessions, sql: Callable[[str], str], timeout_s: float) -> None:
    """Every session reaches the limit, or fails because the engine had to restart for the limit of another one."""
    not_restarted, reached = _restart_said(running), []
    settings = engine.timeout_settings(f"{CANCEL_AFTER_S}s") if hasattr(engine, "timeout_settings") else None
    with sessions(**(settings or {})) as opened:
        def limited(session):
            started = time.monotonic()
            try:
                rows = (session.raw if settings else _TimeLimit(session.raw, CANCEL_AFTER_S)).execute(sql(SLOW)).rows
            except Exception as e:  # noqa: BLE001 - this is what should happen
                if getattr(e, "error_kind", None) == "engine_restarted":
                    return not_restarted(e)
                if time.monotonic() - started < CANCEL_AFTER_S / 2:
                    return f"failed at once: {e}"
                if settings and getattr(e, "error_kind", None) != "timeout":
                    return f"failed without the error_kind timeout: {e}"
                if not settings and not hasattr(e, "time_limit_s"):   # another one's limit ended it
                    return not_restarted(e)
                reached.append(session)
                return None
            return f"returned {rows!r}"

        for wrong in _together(limited, opened, CANCEL_AFTER_S + min(CANCEL_WITHIN_S, timeout_s)):
            _expect(not wrong, f"a query over the time limit {wrong}")
        _expect(reached, "no query over the time limit failed because of it; all failed because of a restart")
        for s in opened:
            _usable(s, sql, "a query over the time limit")


def _cancel_one(running, sessions, sql: Callable[[str], str], timeout_s: float) -> None:
    """The others go on, or fail because the engine had to restart; they never get a wrong result."""
    not_restarted = _restart_said(running)
    wait_s = min(CANCEL_WITHIN_S, timeout_s)

    with sessions() as opened:
        cancelled, other = (_LongQuery(s, sql, timeout_s) for s in opened[:2])
        done = threading.Event()

        def work(session) -> str | None:
            if session is opened[0]:
                try:
                    cancelled.cancel()
                finally:
                    done.set()
                return None
            while not done.is_set():
                try:
                    rows = _values(session.execute(sql(THREE_ROWS)))
                except Exception as e:  # noqa: BLE001
                    if wrong := not_restarted(e):
                        return wrong
                else:
                    if rows != [1.0, 2.0, 3.0]:
                        return f"returned {rows!r}"
            return None

        for wrong in _together(work, [opened[0], *opened[2:]], 2 * wait_s):
            if isinstance(wrong, Exception):
                raise wrong
            _expect(not wrong, f"when another session was cancelled, a query {wrong}")
        other.thread.join(CANCEL_AFTER_S)   # when it was ended too, its thread may need a moment to say so
        if other.running():
            other.cancel()
        else:
            wrong = f"returned {other.rows!r}" if other.error is None else not_restarted(other.error)
            _expect(not wrong, f"when another session was cancelled, the long query {wrong}")
        for s in opened:
            _usable(s, sql, "another one was cancelled")


def _query_profile(session, engine: Engine, statement: str) -> None:
    doc = queryprofile.finish(session.query_profile(statement), engine.name)
    _expect(doc["wall_ms"] > 0, f"wall_ms is {doc['wall_ms']!r}")
    _expect(doc["rows_out"] in (None, 3), f"rows_out is {doc['rows_out']!r} for a query that returns 3 rows")
    text = json.dumps(doc)
    _expect(not any(k in text for k in stack.secret_keys()), "the profile contains the storage secret key; it is published")


def _stop(running, external: bool, timeout_s: float) -> None:
    _call(running.stop, timeout_s, "stop()")
    if external:
        return   # ldbench does not stop a cluster it did not start
    try:
        def probe() -> None:
            session = running.session(None, {})
            session.execute("SELECT 1")

        _call(probe, min(timeout_s, 10), "post-stop check")
    except Failed:
        raise
    except Exception:  # noqa: BLE001 - nothing answers any more
        return
    raise Failed("the engine still answers queries after stop()")
