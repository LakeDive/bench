"""The process of an engine that is a Python library (see _process.py), started as
`python -I -S _worker.py <directory with the packages> <worker.py of the engine>`.

It reads one JSON request per line from stdin and answers each with one JSON line, except `cancel`. Every session has a
thread, so the statements of several sessions run at the same time. It imports only the standard library and the
packages of that directory, never ldbench. It ends when stdin closes, so it never outlives the harness.

The engine's file has a class `Worker`:
  Worker(sessions)      `sessions`: how many are open (Sessions)
  .secret               a text that no error may show, or None
  .start(m) -> dict     load the library and prepare it, with the limits of the request; the answer has `settings`
  .open(m) -> session   with execute(m) -> dict, explain(m) -> dict, close() -> {"clean": nothing is left of it},
                        and interrupt(), which another thread calls until the statement ended; optionally
                        profile(m) -> dict
An exception may have an `error_kind` (base.ERROR_KINDS), or `end_process`, a text: the process then ends for this
reason.
"""

from __future__ import annotations

import datetime as dt
import decimal
import importlib.util
import json
import os
import queue
import sys
import threading
import time


def encode(cell, kind=None):
    """A value as JSON; {type: text or items} where JSON has no such type (decoded in _process.py). `kind`: the
    engine's type with `id` and `children`, which tells a struct from a map (both are a dict)."""
    if cell is None or isinstance(cell, (bool, int, float, str)):
        return cell
    if isinstance(cell, decimal.Decimal):
        return {"decimal": str(cell)}
    for name, cls in (("datetime", dt.datetime), ("date", dt.date), ("time", dt.time)):   # a datetime is a date too
        if isinstance(cell, cls):
            return {name: cell.isoformat()}
    if isinstance(cell, dt.timedelta):
        return {"interval": [cell.days, cell.seconds, cell.microseconds]}
    if isinstance(cell, bytes):
        return {"bytes": cell.hex()}
    name = getattr(kind, "id", None)
    parts = [t for _, t in kind.children] if name in ("list", "array", "struct", "map") else []
    if name in ("list", "array"):
        return {"list": [encode(c, parts[0]) for c in cell]}
    if name == "map":
        return {"map": [[encode(k, parts[0]), encode(v, parts[1])] for k, v in cell.items()]}
    if name in ("struct", "tuple"):
        cells = list(cell.values() if isinstance(cell, dict) else cell)
        return {"row": [encode(c, t) for c, t in zip(cells, parts or [None] * len(cells))]}
    return str(cell)


def limit(cpus: list[int] | None) -> None:
    """Before the library is loaded: its threads inherit the CPUs of this one."""
    if cpus:
        for thread in os.listdir("/proc/self/task"):
            os.sched_setaffinity(int(thread), cpus)
    with open("/proc/self/oom_score_adj", "w") as f:   # a machine out of memory ends the engine, not the harness
        f.write("1000")


class Sessions:
    """The open sessions. Numbers of the whole process belong to a statement only when its session was the only one."""

    def __init__(self) -> None:
        self.count = self.changes = 0
        self.lock = threading.Lock()

    def add(self, n: int) -> None:
        with self.lock:
            self.count += n
            self.changes += 1

    def alone(self) -> int | None:
        """Not None when one session is open; the same number later: no other one was open in between."""
        with self.lock:
            return self.changes if self.count == 1 else None


def failed(m: dict, error: str, kind: str | None = None) -> dict:
    return {"id": m["id"], "ok": False, "error": error, "error_kind": kind}


class Requests:
    """The requests of one session (or of none: start), one after the other in a thread."""

    def __init__(self, worker, send, sessions: Sessions, key: int | None):
        self.worker, self.send, self.sessions, self.key = worker, send, sessions, key
        self.session = None
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.lock = threading.Lock()
        self.running: int | None = None     # id of the request that runs
        self.cancelled: int | None = None
        if key is not None:
            sessions.add(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def put(self, m: dict) -> None:
        if m["op"] != "close":   # it may wait for the statement before it, which then is still the one that runs
            self.running = m["id"]
        self.queue.put(m)

    def serve(self) -> None:
        m = {}
        while m.get("op") != "close":
            m = self.queue.get()
            self.send(self.answer(m))

    def run(self, m: dict) -> dict:
        if m["op"] == "start":
            limit(m.get("cpus"))
            return self.worker.start(m)
        if m["op"] == "open":
            self.session = self.worker.open(m)
            return {}
        if m["op"] == "close":
            try:
                return self.session.close() if self.session else {"clean": True}
            finally:
                self.sessions.add(-1)
        if self.session is None:
            raise RuntimeError("the session is not open")
        if m["op"] in ("explain", "profile"):
            return getattr(self.session, m["op"])(m)
        out = self.session.execute(m)
        kinds = out.pop("kinds")
        if out["rows"]:
            out["rows"] = [[encode(c, k) for c, k in zip(row, kinds)] for row in out["rows"]]
        return out

    def answer(self, m: dict) -> dict:
        try:
            out = {"id": m["id"], "ok": True, **self.run(m)}
        except BaseException as e:  # noqa: BLE001 - the error is the answer, also a panic of a library in Rust
            if why := getattr(e, "end_process", None):
                return {"id": m["id"], "end": why}
            text = f"{type(e).__name__}: {e}"
            if self.worker.secret:
                text = text.replace(self.worker.secret, "***")
            out = failed(m, text, getattr(e, "error_kind", None))
        with self.lock:
            if self.running == m["id"]:
                self.running = None
        return failed(m, "the statement was cancelled", "cancelled") if self.cancelled == m["id"] else out

    def cancel(self, request: int) -> None:
        if self.running == request != self.cancelled:
            self.cancelled = request
            threading.Thread(target=self.interrupt, args=(request,), daemon=True).start()

    def interrupt(self, request: int) -> None:
        """An interrupt that arrives before the statement really runs is lost, so repeat it until it ended."""
        while True:
            with self.lock:   # never reaches the statement after this one
                if self.running != request:
                    return
                if self.session:
                    self.session.interrupt()
            time.sleep(0.05)


def main(site: str, engine: str) -> None:
    sys.path.insert(0, site)
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)   # whatever a library prints goes to the log, not between the answers
    spec = importlib.util.spec_from_file_location("engine_worker", engine)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sessions, lock = Sessions(), threading.Lock()
    worker = module.Worker(sessions)

    def send(answer: dict) -> None:   # always something: somebody waits for it
        try:
            line = json.dumps(answer)
        except Exception as e:  # noqa: BLE001 - what the engine returned is no JSON
            line = json.dumps(failed(answer, f"{type(e).__name__}: {e}"))
        with lock:
            out.write(line + "\n")
            out.flush()

    requests: dict[int | None, Requests] = {}
    for line in sys.stdin:
        m = json.loads(line)
        key = m["session"]
        if m["op"] == "cancel":
            if key in requests:
                requests[key].cancel(m["id"])
        elif m["op"] not in ("start", "open", "execute", "explain", "profile", "close"):
            send(failed(m, f"unknown operation {m['op']!r}"))
        elif key not in requests and m["op"] not in ("start", "open"):
            send(failed(m, "the session is not open"))
        else:
            if key not in requests:
                requests[key] = Requests(worker, send, sessions, key)
            (requests.pop(key) if m["op"] == "close" else requests[key]).put(m)
    os._exit(0)   # also while a statement runs


if __name__ == "__main__":
    main(*sys.argv[1:])
