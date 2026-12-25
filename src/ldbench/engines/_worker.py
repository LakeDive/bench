"""The process of an engine that is a Python library (see _process.py), started as
`python -I -S _worker.py <directory with the packages> <worker.py of the engine>`.

It reads one JSON request per line from stdin and answers each with one JSON line, except `cancel`, `read` and `keys`.
Every session has a thread, so the statements of several sessions run at the same time. It imports only the standard
library and the packages of that directory, never ldbench. It ends when stdin closes, so it never outlives the harness.

For a client on another machine (_service.py) an `execute` has `stream`: all rows go there before the answer, in pieces
(Rows). `bytes` in a line says how many bytes that are no JSON follow it.

The engine's file has a class `Worker`:
  Worker(sessions)      `sessions`: how many are open (Sessions)
  .secrets              a set of texts that no error, plan or setting may show
  .keys(m)              new keys of the storage, for all sessions, also while statements run
  .start(m) -> dict     load the library and prepare it, with the limits of the request; the answer has `settings`
  .open(m) -> session   with execute(m) -> dict (with a `stream` in m, Rows gets the rows), explain(m) -> dict,
                        close() -> {"clean": nothing is left of it}, and interrupt(), which another thread calls until
                        the statement ended; optionally profile(m) -> dict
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

WINDOW = 16 * 2**20    # bytes of rows that a client on another machine has not read yet, for each statement ...
PIECE = 2**20          # ... which go there in pieces of about this size
VALUES = 1000          # rows in one line of JSON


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


class Rows:
    """The rows of one statement on their way to a client on another machine. It says what it has read (`read`), and
    no more than WINDOW is on the way: a slow client stops the statement, not the other sessions, and nobody needs
    memory for the whole result."""

    def __init__(self, requests: Requests, request: int):
        self.requests, self.request = requests, request
        self.unread = 0
        self.changed = threading.Condition()
        self.batches: list = []
        self.size = 0

    def put(self, part: dict, data=b"") -> None:
        line = json.dumps({"id": self.request, **part, **({"bytes": len(data)} if data else {})}).encode() + b"\n"
        with self.changed:
            while self.unread >= WINDOW and self.requests.cancelled != self.request:
                self.changed.wait(0.1)
            self.unread += len(line) + len(data)
        if self.requests.cancelled == self.request:
            import asyncio

            raise asyncio.CancelledError   # as if the engine's own task was cancelled
        self.requests.send(line, data)

    def read(self, size: int) -> None:
        with self.changed:
            self.unread -= size
            self.changed.notify()

    def values(self, rows: list, kinds: list) -> None:
        for i in range(0, len(rows), VALUES):
            self.put({"rows": [[encode(c, k) for c, k in zip(row, kinds)] for row in rows[i:i + VALUES]]})

    def arrow(self, batch) -> None:
        """Rows that the client only counts, in the format that the engine has them in."""
        self.batches.append(batch)
        self.size += batch.nbytes
        if self.size >= PIECE:
            self.flush()

    def flush(self) -> None:
        if not self.batches:
            return
        import pyarrow as pa

        # a batch of views would take the whole buffers along that it points to
        plain = {pa.string_view(): pa.string(), pa.binary_view(): pa.binary()}
        schema = pa.schema([f.with_type(plain.get(f.type, f.type)) for f in self.batches[0].schema])
        out = pa.BufferOutputStream()
        with pa.ipc.new_stream(out, schema) as stream:
            for batch in self.batches:
                stream.write_batch(batch if schema == batch.schema else batch.cast(schema))
        self.batches, self.size = [], 0
        self.put({"arrow": True}, memoryview(out.getvalue()))

    def end(self) -> None:
        """The client's clock stops here; statistics come after it."""
        self.flush()
        self.put({"end_of_rows": True})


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
        self.rows: Rows | None = None       # of the statement that runs, when they go to another machine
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
            answer = self.answer(m)
            if m["op"] != "keys":
                self.send(answer)
            elif not answer["ok"]:   # the statements with the old keys will fail and say so
                print(f"the new keys of the storage were not taken: {answer['error']}", file=sys.stderr, flush=True)

    def run(self, m: dict) -> dict:
        if m["op"] == "start":
            limit(m.get("cpus"))
            return self.hide(self.worker.start(m))
        if m["op"] == "keys":
            self.worker.keys(m)
            return {}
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
            return self.hide(getattr(self.session, m["op"])(m))
        if m.get("stream"):
            m["stream"] = self.rows = Rows(self, m["id"])
        out = self.session.execute(m)
        kinds = out.pop("kinds")
        if out["rows"]:
            out["rows"] = [[encode(c, k) for c, k in zip(row, kinds)] for row in out["rows"]]
        return out

    def hide(self, value):
        """Without the keys of the storage, also those of before."""
        if isinstance(value, str):
            for secret in list(self.worker.secrets):
                value = value.replace(secret, "***")
        elif isinstance(value, dict):
            return {k: self.hide(v) for k, v in value.items()}
        elif isinstance(value, list):
            return [self.hide(v) for v in value]
        return value

    def answer(self, m: dict) -> dict:
        try:
            out = {"id": m["id"], "ok": True, **self.run(m)}
        except BaseException as e:  # noqa: BLE001 - the error is the answer, also a panic of a library in Rust
            if why := getattr(e, "end_process", None):
                return {"id": m["id"], "end": why}
            out = failed(m, self.hide(f"{type(e).__name__}: {e}"), getattr(e, "error_kind", None))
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
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)   # whatever a library prints goes to the log, not between the answers
    spec = importlib.util.spec_from_file_location("engine_worker", engine)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sessions, lock = Sessions(), threading.Lock()
    worker = module.Worker(sessions)

    def send(answer: dict | bytes, data=b"") -> None:   # always something: somebody waits for it
        try:
            line = answer if isinstance(answer, bytes) else json.dumps(answer).encode() + b"\n"
        except Exception as e:  # noqa: BLE001 - what the engine returned is no JSON
            line = json.dumps(failed(answer, f"{type(e).__name__}: {e}")).encode() + b"\n"
        with lock:
            out.write(line)
            out.write(data)
            out.flush()

    requests: dict[int | None, Requests] = {}
    for line in sys.stdin:
        m = json.loads(line)
        key = m["session"]
        if m["op"] == "cancel":
            if key in requests:
                requests[key].cancel(m["id"])
        elif m["op"] == "read":
            if key in requests and (rows := requests[key].rows) and rows.request == m["id"]:
                rows.read(m["bytes"])
        elif m["op"] not in ("start", "keys", "open", "execute", "explain", "profile", "close"):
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
