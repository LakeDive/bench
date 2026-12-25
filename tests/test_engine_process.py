"""What engines that are a Python library share (engines/_process.py, engines/_worker.py), with a small engine in place
of a real one. A statement of it is a number of seconds, `panic`, `odd` (a result that is not JSON) or `busy`."""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ldbench.engines import _process
from ldbench.engines.base import ResolvedTarget

ENGINE = '''
import socket, time

class Panic(BaseException):
    pass

class Session:
    stopped = False

    def execute(self, m):
        if m["sql"] == "panic":
            raise Panic("index out of bounds, secret")
        if m["sql"] == "busy":
            e = RuntimeError("no memory left")
            e.error_kind = "rejected"
            raise e
        end = time.monotonic() + (0 if m["sql"] == "odd" else float(m["sql"]))
        while time.monotonic() < end:
            time.sleep(0.01)
            if self.stopped:
                self.stopped = False
                raise RuntimeError("interrupted")
        return {"wall_ms": 1.0, "columns": ["a"], "kinds": [None], "row_count": 1, "rows": [[1]],
                "stats": {"odd": object()} if m["sql"] == "odd" else {}}

    def interrupt(self):
        self.stopped = True

    def close(self):
        return {"clean": True}

class Worker:
    def __init__(self, sessions):
        self.secrets = {"secret"}

    def start(self, m):
        if m.get("catalog"):
            socket.create_connection(("127.0.0.1", m["catalog"])).recv(1)
        return {} if m.get("odd") else {"settings": {"a": "b"}, "more": 1}

    def open(self, m):
        return Session()
'''


@pytest.fixture
def start(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    (tmp_path / "worker.py").write_text(ENGINE)
    started = []

    def start(kind=_process.RunningProcess, **request):
        r = kind.__new__(kind)
        started.append(r)
        r.__init__(ResolvedTarget("small", "1", None, "1", None), "Small", tmp_path / "worker.py", tmp_path, tmp_path,
                   request, {}, None)
        return r

    yield start
    for r in started:
        r.stop()


@pytest.fixture
def silent():
    """The port of a catalog that accepts connections and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


def ended(r) -> None:
    """The process of `r` ends while nothing runs."""
    r.process.proc.kill()
    r.process._reader.join(10)


def fails(fn, *args) -> tuple:
    """The error of a call, its error_kind and how long it took."""
    started = time.monotonic()
    try:
        fn(*args)
    except RuntimeError as e:
        return str(e), getattr(e, "error_kind", None), time.monotonic() - started
    raise AssertionError("it did not fail")


# ---------------------------------------------------------------- cancel and close while the process starts
def test_sessions_that_wait_for_a_start_can_be_cancelled_and_closed(start, silent, monkeypatch):
    monkeypatch.setattr(_process, "CANCEL_GRACE_S", 2)
    r = start()
    first, *waiting = sessions = [r.session(None, {}) for _ in range(6)]
    for s in sessions:
        s.execute("0")
    ended(r)
    r.request = {"catalog": silent}
    with ThreadPoolExecutor(6) as pool:
        starts = pool.submit(fails, first.execute, "0")
        time.sleep(0.3)
        others = [pool.submit(fails, s.execute, "0") for s in waiting]
        time.sleep(0.3)
        assert not starts.done() and not any(f.done() for f in others)
        t = time.monotonic()
        for s in waiting[:-1]:
            s.cancel()
        waiting[-1].close()
        assert [f.result(1)[:2] for f in others] == [("the statement was cancelled", "cancelled")] * 5
        for s in waiting:
            s.close()
        assert time.monotonic() - t < 1 and not starts.done()   # it is not theirs to end
        first.cancel()
        text, kind, _ = starts.result(10)
        assert time.monotonic() - t < 4
    assert "the start still ran 2 s after it was cancelled" in text and kind == "cancelled"
    assert len(r.effective_config["restarts"]) == 1   # a start that failed is none
    r.request = {}
    assert first.execute("0").rows == [(1,)]


def test_a_start_that_ends_after_its_cancel_is_used_by_the_next_statement(start, monkeypatch):
    r = start()
    s = r.session(None, {})
    s.execute("0")
    ended(r)
    real, pids = _process.ProcessSession.send, []

    def send(self, process, op, *args, **message):
        out = real(self, process, op, *args, **message)
        if op == "start":
            pids.append(process.proc.pid)
            self.cancel()
        return out

    monkeypatch.setattr(_process.ProcessSession, "send", send)
    assert fails(s.execute, "0")[1] == "cancelled"
    assert s.execute("0").rows == [(1,)] and pids == [r.process.proc.pid]


def test_a_cancel_before_the_start_is_sent_starts_nothing(start, monkeypatch):
    r = start()
    s = r.session(None, {})
    s.execute("0")
    ended(r)
    real, made = _process.Process.__init__, []

    def process(self, *args):
        real(self, *args)
        made.append(self)
        if len(made) == 1:
            s.cancel()

    monkeypatch.setattr(_process.Process, "__init__", process)
    assert fails(s.execute, "0")[1] == "cancelled"
    assert made[0].proc.poll() is not None and s.execute("0").rows == [(1,)] and len(made) == 2


def test_stop_does_not_wait_for_a_start_that_was_interrupted(start, monkeypatch):
    r = start()
    s = r.session(None, {})
    s.execute("0")
    ended(r)

    def interrupted(self, name, value):
        object.__setattr__(self, name, value)
        if name == "_starter" and value:   # right after the session said that it starts the process
            raise KeyboardInterrupt

    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(_process.RunningProcess, "__setattr__", interrupted, raising=False)
        s.execute("0")
    with ThreadPoolExecutor(1) as pool:
        pool.submit(r.stop).result(5)


def test_stop_ends_a_start(start, silent):
    r = start()
    s = r.session(None, {})
    s.execute("0")
    ended(r)
    r.request = {"catalog": silent}
    with ThreadPoolExecutor(1) as pool:
        starts = pool.submit(fails, s.execute, "0")
        time.sleep(0.5)
        pid = r.process.proc.pid
        t = time.monotonic()
        r.stop()
        assert starts.result(5) and time.monotonic() - t < 3
    assert not Path(f"/proc/{pid}").exists() and not r.spill.exists()


def test_many_sessions_after_a_restart_start_one_process(start, monkeypatch):
    r = start()
    sessions = [r.session(None, {}) for _ in range(12)]
    for s in sessions:
        s.execute("0")
    ended(r)
    real, made = _process.Process.__init__, []

    def process(self, *args):
        made.append(self)
        real(self, *args)

    monkeypatch.setattr(_process.Process, "__init__", process)
    with ThreadPoolExecutor(12) as pool:
        assert [x.rows for x in pool.map(lambda s: s.execute("0"), sessions)] == [[(1,)]] * 12
    assert len(made) == 1 and len(r.effective_config["restarts"]) == 1


# ---------------------------------------------------------------- close
def test_close_stops_the_statement_that_runs(start):
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    with ThreadPoolExecutor(2) as pool:
        long, fine = pool.submit(fails, s.execute, "60"), pool.submit(other.execute, "1")
        time.sleep(0.4)
        s.close()
        assert long.result(5)[:2] == ("the statement was cancelled", "cancelled") and fine.result(5).rows == [(1,)]
    assert not r.effective_config["restarts"]


@pytest.mark.parametrize("before", ["open", "execute"])
def test_a_statement_is_not_sent_after_a_close(start, monkeypatch, before):
    """close() comes between ready() and the statement, or before the session is open."""
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    other.execute("0")
    if before == "execute":
        s.execute("0")
    real, sent = _process.ProcessSession.send, []

    def send(self, process, op, *args, **message):
        if self is s and op == before:
            self.close()
        out = real(self, process, op, *args, **message)
        if self is s:
            sent.append(op)
        return out

    monkeypatch.setattr(_process.ProcessSession, "send", send)
    assert fails(s.execute, "60")[1] == "cancelled" and not sent
    assert "closed" in fails(s.execute, "0")[0]
    other.close()
    pid = r.process.proc.pid
    assert r.session(None, {}).execute("0").rows == [(1,)]
    assert r.process.proc.pid == pid and not r.effective_config["restarts"]   # nothing was left behind


# ---------------------------------------------------------------- the worker
@pytest.mark.parametrize("sql, text, kind", [("panic", "Panic: index out of bounds, ***", None),
                                             ("odd", "not JSON serializable", None), ("busy", "no memory", "rejected")])
def test_every_error_is_an_answer_with_the_kind_that_the_engine_gives(start, sql, text, kind):
    s = start().session(None, {})
    with ThreadPoolExecutor(1) as pool:
        error, got, _ = pool.submit(fails, s.execute, sql).result(5)
    assert text in error and got == kind
    assert s.execute("0").rows == [(1,)] and not s.running.effective_config["restarts"]


def test_unknown_operations_and_sessions_get_an_error(start):
    r = start()
    r.session(None, {}).execute("0")
    for op, key, text in (("nonsense", 1, "unknown operation 'nonsense'"), ("nonsense", 9, "unknown operation"),
                          ("execute", 9, "not open"), ("explain", 9, "not open"), ("close", 9, "not open")):
        with pytest.raises(RuntimeError, match=text):
            _process.result(r.process.send(op, key, sql="0"), 5)
    assert r.session(None, {}).execute("0").rows == [(1,)]


# ---------------------------------------------------------------- the end of a process
@pytest.mark.parametrize("by_other", [True, False])
def test_the_statement_of_another_session_did_not_end_the_process(start, by_other):
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    other.execute("0")   # it has its answer, but the engine still works on it
    threading.Timer(0.3, lambda: r.process.kill("a test", (other if by_other else s).key)).start()
    text, kind, _ = fails(s.execute, "60")
    assert "a test" in text and kind == ("engine_restarted" if by_other else None)


def test_an_engine_adds_its_own_to_the_effective_config(start):
    class Running(_process.RunningProcess):
        def describe(self, info):
            return {**super().describe(info), "more": info["more"]}

    config = start(Running).effective_config
    assert (config["settings"], config["more"], config["client"]) == ({"a": "b"}, 1, "in-process")


def test_no_process_is_left_when_the_engine_does_not_start(start, monkeypatch):
    real, made = _process.Process.__init__, []

    def process(self, *args):
        made.append(self)
        real(self, *args)

    monkeypatch.setattr(_process.Process, "__init__", process)
    with pytest.raises(KeyError, match="settings"):
        start(odd=True)
    assert len(made) == 1 and made[0].proc.poll() is not None
