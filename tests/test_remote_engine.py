"""An engine that is a Python library on a server of its own (engines/_remote.py, engines/_service.py). The scripts of
a command cluster start the real service on this machine, most of the time with a small engine in place of a real one."""

import hashlib
import io
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from ldbench import command_cluster, gate, report, runconfig, runner, stack
from ldbench.engines import _child, _process, _remote
from ldbench.engines.base import ResolvedTarget
from ldbench.engines.datafusion import worker as datafusion_worker
from ldbench.engines.duckdb import worker as duckdb_worker

# A statement is `rows N`, `sleep S`, `crash`, `eat` (all memory), `key` (the keys of now) or `error` (with the keys).
ENGINE = '''
import os, time

class Session:
    stopped = False

    def __init__(self, worker):
        self.worker = worker

    def execute(self, m):
        what, _, n = m["sql"].partition(" ")
        w, rows = self.worker, [[1]]
        if what == "rows":
            rows = [[i, "x" * 100] for i in range(int(n))]
        elif what == "sleep":
            end = time.monotonic() + float(n)
            while time.monotonic() < end:
                time.sleep(0.01)
                if self.stopped:
                    self.stopped = False
                    raise RuntimeError("interrupted")
        elif what == "crash":
            os._exit(3)
        elif what == "partial":
            m["stream"].requests.send(b'{"id": 2, "arrow": true, "bytes": 100')
            os._exit(3)
        elif what == "slow_stats":
            m["stream"].values([[1]], [None])
            m["stream"].end()
            time.sleep(float(n))
            return {"wall_ms": 0.0, "columns": ["a"], "kinds": [None], "row_count": 1, "rows": None, "stats": {}}
        elif what == "eat":
            w.eaten = bytearray(os.urandom(2**20)) * 400
            time.sleep(10)
        elif what == "key":
            rows = [[w.keys_now["access_key"][-1], len(w.secrets)]]
        elif what == "error":
            print("in the log:", *w.secrets, flush=True)
            raise ValueError("no access with " + " ".join(map(str, w.keys_now.values())))
        width = [None] * len(rows[0])
        m["stream"].values(rows, width)
        m["stream"].end()
        return {"wall_ms": 0.0, "columns": ["a"] * len(width), "kinds": width, "row_count": len(rows), "rows": None,
                "stats": {}}

    def interrupt(self):
        self.stopped = True

    def close(self):
        return {"clean": True}

class Worker:
    def __init__(self, sessions):
        self.secrets, self.keys_now = set(), {}

    def start(self, m):
        import thing   # a package of the build
        if m.get("storage"):
            self.keys(m["storage"])
        return {"settings": {"thing": thing.VERSION, "cpus": m["cpus"], "in": m["temp_directory"]}}

    def keys(self, m):
        self.keys_now = {k: m.get(k, "") for k in ("access_key", "secret_key", "session_token")}
        self.secrets |= {x for x in self.keys_now.values() if x}

    def open(self, m):
        return Session(self)
'''
# deploy and restart: replaces the service of before. METADATA: where it finds the keys of its role in this test
START = '''
set -eu
cd HERE
[ -e pid ] && kill -9 "$(cat pid)" || true
echo "$0 $LDBENCH_ENGINE $LDBENCH_PYTHON" >>calls
rm -rf server && : >service.log && cp -r "$LDBENCH_CONFIG_DIR/service" server
[ ! -e site ] || { mkdir -p data && sha=$(sed 's/.*build_sha256": "\\(.\\{16\\}\\).*/\\1/' server/service.json) &&
  mkdir -p "data/build-$sha" && ln -sfn "$PWD/site" "data/build-$sha/site"; }
setsid PYTHON -I -S -c '
import sys
sys.path.insert(0, "server")
import _service
_service.METADATA = sys.argv[1]
_service.main("127.0.0.1", "0", "data")' "$(cat metadata 2>/dev/null)" >service.log 2>&1 </dev/null &
echo $! >pid
until grep -q "listening on port" service.log; do sleep 0.05; done
echo "http://127.0.0.1:$(sed -n 's/.*listening on port //p' service.log)" >"$LDBENCH_CONFIG_DIR/coordinator-url"
'''


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    """A command cluster on this machine. Its folder has `calls`, `service.log`, `pid` and the server's files."""
    here = tmp_path / "machine"
    here.mkdir()
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(command_cluster, "_run_id", None)
    command_cluster._deployments.clear()
    (here / "start.sh").write_text(START.replace("HERE", str(here)).replace("PYTHON -I", f"{sys.executable} -I"))
    end = f"cd {here}; echo teardown >>calls; kill -9 $(cat pid) || true"
    yield {"type": "command", "workers": 0, "deploy": f"bash -c \"$(cat {here}/start.sh)\" deploy",
           "restart": f"bash -c \"$(cat {here}/start.sh)\" restart", "teardown": end, "startup_timeout": 10}
    command_cluster._deployments.clear()
    if (here / "pid").exists():
        try:
            os.kill(int((here / "pid").read_text()), signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.fixture
def machine(cluster, tmp_path):
    return tmp_path / "machine"


@pytest.fixture
def start(cluster, tmp_path):
    """The small engine on the cluster."""
    build, worker = tmp_path / "build", tmp_path / "worker.py"
    (build / "site").mkdir(parents=True)
    (build / "site" / "thing.py").write_text("VERSION = 7\n")
    worker.write_text(ENGINE)
    target = ResolvedTarget("small", "1", None, "1", None)
    started = []

    def start(resources=None, storage=None, **request):
        resources = resources or {}
        workdir = tmp_path / f"work-{len(started)}"
        workdir.mkdir()
        with _process.place("small", "Small", target, worker, build, workdir, cluster, resources, "a label") as place:
            memory = _process.memory_bytes(resources["memory"]) if resources.get("memory") else None
            cpus = place.cpu_ids(resources["cpus"], "Small") if resources.get("cpus") else None
            started.append(_process.RunningProcess(target, "Small", worker, build / "site", workdir,
                                                   {"cpus": cpus, **({"storage": storage} if storage else {}), **request},
                                                   resources, memory, place))
        return started[-1]

    yield start
    for r in started:
        r.stop()


def fails(fn, *args) -> tuple:
    try:
        fn(*args)
    except RuntimeError as e:
        return str(e), getattr(e, "error_kind", None)
    raise AssertionError("it did not fail")


def children(pid: int) -> list[int]:
    out = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            state, parent = stat.read_text().rpartition(")")[2].split()[:2]
        except OSError:
            continue
        if int(parent) == pid and state != "Z":
            out.append(int(stat.parent.name))
    return out


def until(what, seconds=10) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.02)


# ---------------------------------------------------------------- the handshake
@pytest.fixture
def service(tmp_path):
    """service(...) starts _service.py alone; (address, token, its folder)."""
    procs = []

    def service(build=b"", **patches):
        folder = tmp_path / f"service-{len(procs)}"
        folder.mkdir()
        source = Path(_child.__file__).parent
        for name in ("_service.py", "_child.py", "_cpumeter.py", "_worker.py"):
            (folder / name).write_bytes((source / name).read_bytes())
        (folder / "worker.py").write_text(ENGINE)
        token = secrets.token_bytes(32)
        (folder / "service.json").write_text(json.dumps({
            "token": token.hex(), "build_size": len(build), "build_sha256": hashlib.sha256(build).hexdigest()}))
        with open(folder / "log", "w") as log:
            procs.append(subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", ("import json, sys; sys.path.insert(0, sys.argv[1]); import _service; "
                 "vars(_service).update(json.loads(sys.argv[2])); _service.main('127.0.0.1', '0', sys.argv[1] + '/data')"),
                 str(folder), json.dumps(patches)], stderr=log, stdout=log))
        until(lambda: "listening on port" in (folder / "log").read_text())
        return ("127.0.0.1", int((folder / "log").read_text().split("port ")[1].split()[0])), token, folder

    yield service
    for p in procs:
        p.kill()
        p.wait()


def rest(conn) -> bytes:
    """All that still comes until the service closes the connection."""
    conn.settimeout(10)
    out = b""
    try:
        while piece := conn.recv(2**16):
            out += piece
    except ConnectionResetError:   # it closed with something unread
        pass
    return out


def shake(address, token, ours=None):
    """A right handshake; the connection, and what was sent and received."""
    conn = socket.create_connection(address, 10)
    theirs, ours = _child.receive(conn, 32, time.monotonic() + 10), ours or secrets.token_bytes(32)
    sent = ours + _child.proof(token, b"client", theirs, ours)
    conn.sendall(sent)
    return conn, sent, _child.receive(conn, 32, time.monotonic() + 10)


def works(address, token) -> bool:
    conn, _, _ = shake(address, token)
    with conn:
        return json.loads(conn.makefile("rb").readline())["python"] == sys.implementation.cache_tag


@pytest.mark.parametrize("say", [
    lambda theirs, token: secrets.token_bytes(32) + _child.proof(b"x" * 32, b"client", theirs, b"y" * 32),
    lambda theirs, token: bytes(64),                                           # no token
    lambda theirs, token: b"y" * 32 + _child.proof(token, b"service", theirs, b"y" * 32),   # the proof of the other side
    lambda theirs, token: b'{"op": "start", "id": 1}\n' + bytes(2**20),        # not this protocol, and too much
    lambda theirs, token: b"GET / HTTP/1.1\r\nHost: x\r\n\r\n" + bytes(100)])
def test_a_client_without_the_token_is_refused_and_told_nothing(service, say):
    address, token, folder = service()
    with socket.create_connection(address, 10) as conn:
        theirs = _child.receive(conn, 32, time.monotonic() + 10)
        try:
            conn.sendall(say(theirs, token))
        except OSError:   # it closed before it took all
            pass
        assert rest(conn) == b""
    until(lambda: "refused a client" in (folder / "log").read_text())
    assert works(address, token)
    assert token.hex() not in (folder / "log").read_text() and "Traceback" not in (folder / "log").read_text()


def test_a_recorded_handshake_is_worth_nothing(service):
    address, token, _ = service()
    conn, sent, _ = shake(address, token)
    conn.close()
    with socket.create_connection(address, 10) as again:
        _child.receive(again, 32, time.monotonic() + 10)
        again.sendall(sent)
        assert rest(again) == b""
    assert works(address, token)


def test_who_says_nothing_or_too_little_is_dropped_and_does_not_keep_others_out(service):
    address, token, _ = service(HANDSHAKE_S=1, STRANGERS=4)
    started = time.monotonic()
    silent = [socket.create_connection(address, 10) for _ in range(4)]
    for s in silent:
        assert len(_child.receive(s, 32, time.monotonic() + 10)) == 32
    with socket.create_connection(address, 10) as fifth:
        assert rest(fifth) == b""   # at once, without the 32 bytes
    assert time.monotonic() - started < 0.9
    silent[0].sendall(b"slowly")   # does not give it more time
    for s in silent:
        assert rest(s) == b""
        s.close()
    assert 0.9 < time.monotonic() - started < 5
    assert works(address, token)


def test_a_server_that_does_not_know_the_token_is_noticed_and_gets_nothing(tmp_path):
    got = []

    def wrong(server):
        conn, _ = server.accept()
        with conn:
            conn.sendall(bytes(32))
            got.append(conn.recv(100))
            conn.sendall(bytes(32))
            got.append(rest(conn))

    s = _remote.Server("small", "Small", None, None, None, tmp_path, {}, {}, "x")
    with socket.create_server(("127.0.0.1", 0)) as server:
        s.address = server.getsockname()
        t = threading.Thread(target=wrong, args=(server,))
        t.start()
        with pytest.raises(RuntimeError, match="the server does not know the token") as e:
            s.connect()
        t.join()
    assert len(got[0]) == 64 and got[1] == b"" and s.token not in got[0]
    assert "127.0.0.1" not in str(e.value) and str(s.address[1]) not in str(e.value)


@pytest.mark.parametrize("address", ["0.0.0.0", "::", ""])
def test_it_listens_on_all_addresses_only_when_told_to(service, address):
    _, _, folder = service()
    out = subprocess.run([sys.executable, "-I", "-S", folder / "_service.py", address, "0", folder / "data"],
                         capture_output=True, text=True, timeout=20, check=False)
    assert out.returncode == 1 and "--every-address" in out.stderr


# ---------------------------------------------------------------- the build
def packed(*members) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, kind in members:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, "/etc/passwd" if kind == tarfile.SYMTYPE else ""
            tar.addfile(info)
    return out.getvalue()


def send_build(address, token, build) -> dict:
    conn, _, _ = shake(address, token)
    with conn, conn.makefile("rb") as lines:
        lines.readline()
        conn.sendall(json.dumps({"op": "build", "id": 0, "size": len(build)}).encode() + b"\n" + build)
        return json.loads(lines.readline())


def test_only_the_build_with_the_right_hash_is_unpacked(service):
    build = packed(("site", tarfile.DIRTYPE), ("site/a.py", tarfile.REGTYPE))
    address, token, folder = service(build)
    for other in (build[:-1] + b"\1", build + b"\0"):   # changed on the way, longer
        assert "not the build that the service was started for" in send_build(address, token, other)["error"]
        assert not [p for p in (folder / "data").iterdir() if p.is_dir()]
    assert send_build(address, token, build) == {"id": 0, "ok": True}
    unpacked, = (folder / "data").glob("build-*")
    assert (unpacked / "site" / "a.py").exists()


@pytest.mark.parametrize("member, message", [
    (("site/link", tarfile.SYMTYPE), "is no file"), (("../outside", tarfile.REGTYPE), "OutsideDestination")])
def test_a_build_cannot_write_elsewhere(service, member, message):
    build = packed(member)
    address, token, folder = service(build)
    assert message in send_build(address, token, build)["error"]
    assert not (folder / "outside").exists() and not list((folder / "data").iterdir())


# ---------------------------------------------------------------- the engine there
def test_it_runs_there_and_the_result_says_so(start, machine):
    r = start({"cpus": 1, "memory": "300m"})
    c = r.effective_config
    assert c["client"] == "network" and c["cluster"]["type"] == "command" and c["cluster"]["nodes"] == 1
    assert c["settings"]["thing"] == 7 and len(c["settings"]["cpus"]) == 1
    assert c["settings"]["in"].startswith(str(machine / "data"))
    assert 1 <= c["server"]["cpus"] <= len(os.sched_getaffinity(0)) and c["server"]["memory_gb"] > 0
    s = r.session(None, {})
    out = s.execute("rows 2500")
    assert out.rows == [(i, "x" * 100) for i in range(2500)] and out.row_count == 2500 and out.wall_ms > 0
    counted = s.execute("rows 2500", fetch=False)
    assert counted.rows is None and counted.row_count == 2500
    assert s.execute("sleep 0.3").wall_ms >= 300
    assert (machine / "calls").read_text() == f"deploy small {sys.version_info[0]}.{sys.version_info[1]}\n"


def test_cancel_and_closing_reach_the_statement(start):
    r = start()
    s, other = r.session(None, {}), r.session(None, {})
    with ThreadPoolExecutor(2) as pool:
        one, two = pool.submit(fails, s.execute, "sleep 20"), pool.submit(other.execute, "sleep 1")
        time.sleep(0.4)
        s.cancel()
        assert one.result(5) == ("the statement was cancelled", "cancelled")
        assert two.result(5).rows == [(1,)]
        three = pool.submit(fails, s.execute, "sleep 20")
        time.sleep(0.3)
        s.close()
        assert three.result(5)[1] == "cancelled"
    assert r.effective_config["restarts"] == []


@pytest.mark.parametrize("sql, why", [("crash", "exit code 3"), ("eat", "the limit is 300 MiB")])
def test_an_engine_that_ends_is_started_again(start, sql, why):
    r = start({"memory": "300m"})
    s, other = r.session(None, {}), r.session(None, {})
    other.execute("rows 1")
    with ThreadPoolExecutor() as pool:
        runs = pool.submit(fails, other.execute, "sleep 20")
        time.sleep(0.3)
        text, _ = fails(s.execute, sql)
        assert why in text and runs.result(5)[1] == "engine_restarted"
    assert s.execute("rows 1").row_count == other.execute("rows 1").row_count == 1
    assert len(r.effective_config["restarts"]) == 1 and why in r.effective_config["restarts"][0]


def test_when_the_server_dies_statements_fail_soon(start, machine):
    r = start()
    s = r.session(None, {})
    with ThreadPoolExecutor() as pool:
        runs = pool.submit(fails, s.execute, "sleep 30")
        time.sleep(0.3)
        os.kill(int((machine / "pid").read_text()), signal.SIGKILL)
        assert "the connection to its server was lost" in runs.result(5)[0]
    assert "cannot reach the Small service" in fails(s.execute, "rows 1")[0]


@pytest.mark.parametrize("last, why", [
    (None, "the connection to its server was lost"), (b"not an answer\n", "its answers cannot be read")])
def test_a_connection_that_breaks_leaves_nobody_waiting(last, why):
    with socket.create_server(("127.0.0.1", 0)) as server:
        conn = socket.create_connection(server.getsockname())
        there, _ = server.accept()
    told = []
    p = _remote.RemoteProcess("Small", conn, conn.makefile("rb"), lambda process, text: told.append(text))
    answer = p.send("execute", 1, sql="x")
    if last:
        there.sendall(last)
    else:   # closed with a reset, as with something unread
        there.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        there.close()
    assert why in fails(_process.result, answer, 5)[0] and why in told[0]
    there.close()
    p.stop()


def test_a_worker_dying_mid_line_does_not_hang_the_client(start):
    r = start()
    s = r.session(None, {})
    with ThreadPoolExecutor(1) as pool:
        text, _ = pool.submit(fails, s.execute, "partial").result(5)
    assert "exit code 3" in text
    assert s.execute("rows 1").row_count == 1


def test_remote_wall_ms_stops_at_end_of_rows_and_includes_restart_wait(start, monkeypatch):
    r = start()
    s = r.session(None, {})
    s.execute("rows 1")   # open the session first
    called = time.perf_counter()
    out = s.execute("slow_stats 0.3", fetch=False)
    took_ms = (time.perf_counter() - called) * 1000
    assert took_ms >= 300 and out.wall_ms < 200 and out.row_count == 1

    real_ready = _process.RunningProcess.ready

    def slow_ready(self, session):
        time.sleep(0.2)
        return real_ready(self, session)

    monkeypatch.setattr(_process.RunningProcess, "ready", slow_ready)
    assert s.execute("rows 1", fetch=False).wall_ms >= 200


def test_the_engine_ends_with_its_client(start, machine):
    r = start()
    service = int((machine / "pid").read_text())
    engine, = children(service)
    r.process.conn.shutdown(socket.SHUT_RDWR)   # as when ldbench is killed
    until(lambda: engine not in children(service))
    assert r.session(None, {}).execute("rows 1").row_count == 1 and len(children(service)) == 1
    r.stop()
    until(lambda: not children(service))
    until(lambda: not list((machine / "data").glob("spill-*")))


def test_many_sessions_at_once(start):
    r = start()
    sessions = [r.session(None, {}) for _ in range(24)]
    with ThreadPoolExecutor(24) as pool:
        out = list(pool.map(lambda x: x[1].execute(f"rows {1000 + x[0]}").rows, enumerate(sessions)))
    assert [len(rows) for rows in out] == [1000 + i for i in range(24)]


def test_a_client_that_does_not_read_stops_only_its_own_statement(start, monkeypatch):
    r = start()
    slow, other = r.session(None, {}), r.session(None, {})
    other.execute("rows 1")
    seen, wait, real = [], threading.Event(), _process.Process.has_read

    def has_read(self, session, part):
        if session == slow.key:
            seen.append(part["size"])
            wait.wait(20)
        real(self, session, part)

    monkeypatch.setattr(_process.Process, "has_read", has_read)
    queued = []
    with ThreadPoolExecutor(2) as pool:
        runs = pool.submit(slow.execute, "rows 400000", False)   # about 45 MB
        until(lambda: seen)
        for _ in range(3):
            assert other.execute("rows 2000").row_count == 2000
        time.sleep(1)
        with r.process._lock:
            answer = next(a for a, s in r.process._waiting.values() if s == slow.key)
        while not answer.rows.empty():
            queued.append(answer.rows.get())
        assert 8e6 < sum(p["size"] for p in queued) < 17 * 2**20
        for part in queued:
            answer.rows.put(part)
        wait.set()
        assert runs.result(20).row_count == 400000

        wait.clear()
        seen.clear()
        runs = pool.submit(fails, slow.execute, "rows 400000", False)
        until(lambda: seen)
        time.sleep(0.5)
        slow.cancel()   # while the statement waits for the client
        wait.set()
        assert runs.result(5)[1] == "cancelled"
    assert slow.execute("rows 1").row_count == 1 and r.effective_config["restarts"] == []


# ---------------------------------------------------------------- limits
def server_with(has: dict, resources: dict, wheels=(), tmp_path=Path()) -> _remote.Server:
    target = ResolvedTarget("small", "1", None, "1", None, source={"wheels": dict.fromkeys(wheels, "hash")})
    s = _remote.Server("small", "Small", target, None, None, tmp_path, {}, resources, "x")
    s.has = {**_child.machine(Path("/")), **has}
    return s


@pytest.mark.parametrize("has, resources, wheels, message", [
    ({"python": "cpython-39"}, {}, (), "has python cpython-39 instead of .*same version of Python"),
    ({"machine": "riscv"}, {}, (), "machine riscv"),
    ({"libc": ["", ""]}, {}, (), "libc unknown instead of glibc"),   # e.g. musl
    ({"libc": ["glibc", "2.26"]}, {}, ["x-1-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"],
     "needs glibc 2.27 or newer, its server has 2.26"),
    ({"memory": 2**30}, {"memory": "2g"}, (), "resources.memory is 2g, but the Small server has only 1.0 GiB")])
def test_a_server_that_does_not_fit_is_refused(has, resources, wheels, message):
    with pytest.raises(ValueError, match=message):
        server_with(has, resources, wheels)._check_server()
    server_with({}, {})._check_server()


def test_the_limits_are_those_of_the_server():
    s = server_with({"cpus": [0, 1, 2, 3], "memory": 8 * 2**30, "disk": 100 * 2**30}, {})
    assert s.cpu_ids(3, "Small") == [1, 2, 3] and s.machine_memory() == 8 * 2**30
    with pytest.raises(ValueError, match="whole CPUs"):
        s.cpu_ids(5, "Small")
    assert s.spill_limit(2**30) == 10 * 2**30 and s.spill_limit(None) == 80 * 2**30
    assert s.spill_limit(20 * 2**30) == 90 * 2**30


def test_the_service_checks_the_limits_itself(start):
    r = start()
    for request, message in (({"cpus": [9999]}, "does not have these CPUs"), ({"cpus": []}, "does not have these CPUs"),
                             ({"memory": 2**60}, "does not have that much memory")):
        r.process.stop()
        p = r.place.process(lambda *_: None)
        assert message in fails(lambda p=p, m=request: p.ask("start", cpus=m.get("cpus"), memory=m.get("memory")))[0]
        p.stop()


def test_workers_and_https_are_refused(start, cluster, machine):
    d = {"targets": [{"source": "2.0.1", "engine": "duckdb"}], "cluster": {**cluster, "workers": 2}}
    with pytest.raises(ValueError, match="cannot have workers"):
        runconfig.from_dict(d)
    with pytest.raises(ValueError, match="cannot share a query between servers"):
        _process.check_start("DuckDB", {}, d["cluster"])
    cluster["url"] = "https://127.0.0.1:1"
    with pytest.raises(ValueError, match="must start with http://"):
        start()
    assert (machine / "calls").read_text().split()[0::3][:1] == ["deploy"]
    assert "teardown" in (machine / "calls").read_text()


# ---------------------------------------------------------------- one deployment for several configurations
def test_the_next_configuration_restarts_and_the_one_before_cannot_come_back(start, machine, cluster):
    with command_cluster.guard([cluster]):
        first = start()
        first.stop()
        second = start()
        with pytest.raises(RuntimeError, match="cannot reach the Small service"):
            first.place.connect()   # its token is that of the start before
        assert second.session(None, {}).execute("rows 1").row_count == 1
        assert second.effective_config["cluster"]["restarted"] and not first.effective_config["cluster"]["restarted"]
        second.stop()
    assert [c.split()[0] for c in (machine / "calls").read_text().splitlines()] == ["deploy", "restart", "teardown"]


# ---------------------------------------------------------------- keys
@pytest.fixture
def role(machine):
    """The metadata service of a server with a role (IMDSv2), whose keys live for `life` seconds."""
    now = SimpleNamespace(life=2.0, asked=Counter(), number=0, broken=False)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def answer(self, text, code=200):
            self.send_response(code)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text.encode())

        def do_PUT(self):
            now.asked["token"] += 1
            self.answer("ROLE-METADATA" if self.headers["X-aws-ec2-metadata-token-ttl-seconds"] else "")

        def do_GET(self):
            path = self.path.removeprefix("/latest/meta-data/iam/security-credentials/")
            if self.headers["X-aws-ec2-metadata-token"] != "ROLE-METADATA" or now.broken:
                return self.answer("no", 401)
            if not path:
                return self.answer("a role")
            with lock:
                now.number += 1
                n = now.number % 10
            now.asked["keys"] += 1
            self.answer(json.dumps({
                "AccessKeyId": f"ROLE-ACCESS-{n}", "SecretAccessKey": f"ROLE-SECRET-{n}", "Token": f"ROLE-TOKEN-{n}",
                "Expiration": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + now.life))}))

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        (machine / "metadata").write_text(f"http://127.0.0.1:{server.server_port}")
        yield now
        server.shutdown()


NO_KEYS = {"access_key": "", "secret_key": ""}


def test_the_keys_of_the_role_are_renewed_also_while_statements_run_and_never_shown(start, role, machine, tmp_path):
    r = start(storage=dict(NO_KEYS), memory=None)
    s, runs = r.session(None, {}), r.session(None, {})
    first = s.execute("key").rows[0]
    with ThreadPoolExecutor() as pool:
        long = pool.submit(runs.execute, "sleep 4")
        until(lambda: s.execute("key").rows[0][0] not in (first[0], str(int(first[0]) + 1)))   # twice
        assert not long.done()
        assert long.result(10).rows == [(1,)]
    assert s.execute("key").rows[0][1] >= 9   # the old ones are still hidden
    error, _ = fails(s.execute, "error")
    assert error == "ValueError: no access with *** *** ***"
    role.broken = True
    until(lambda: "goes on with the keys it has" in (machine / "service.log").read_text())
    role.broken = False
    fails(s.execute, "crash")
    s.execute("key")   # the next process asks for its own
    token = r.place.token.hex()
    r.stop()
    log = (machine / "service.log").read_text()
    assert "in the log: ***" in log
    told = json.dumps(r.effective_config) + log + error
    files = [p for p in tmp_path.rglob("*") if p.is_file() and "server" not in p.relative_to(tmp_path).parts]
    assert any("service" in p.parts for p in files) and not any(p.name == "service.json" for p in files)
    for text in (told, *(p.read_text(errors="replace") for p in files)):
        assert not re.search("ROLE-(ACCESS|SECRET|TOKEN|METADATA)", text) and token not in text


def test_the_token_and_the_keys_are_in_no_command_line_or_environment(start, machine):
    r = start(storage={"access_key": "STATIC-ACCESS", "secret_key": "STATIC-SECRET"})
    service = int((machine / "pid").read_text())
    for pid in (service, *children(service), os.getpid()):
        shown = Path(f"/proc/{pid}/cmdline").read_bytes() + (
            Path(f"/proc/{pid}/environ").read_bytes() if pid != os.getpid() else b"")
        assert r.place.token.hex().encode() not in shown and b"STATIC-SECRET" not in shown
    assert "STATIC-SECRET" not in fails(r.session(None, {}).execute, "error")[0]


def test_a_server_without_a_role_says_so(start, machine):
    (machine / "metadata").write_text("http://127.0.0.1:1")
    with pytest.raises(RuntimeError, match="this server has no keys of a role: URLError"):
        start(storage=dict(NO_KEYS))


def helper(code: str, env=None) -> str:
    """Python in a process of its own, with the service as `s`: its folder would hide the packages of the engines."""
    source = str(Path(_child.__file__).parent)
    out = subprocess.run([sys.executable, "-I", "-S", "-c", (f"import sys; sys.path.insert(0, {source!r})\n"
                          f"import _service as s\n{code}")], capture_output=True, text=True, env=env or {}, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_keys_are_renewed_well_before_they_expire():
    assert helper("print(*(round(s._renew_in(x)) for x in (21600, 3600, 660, 200, 20, 2, -5)))") == \
        "21000 3000 60 50 5 1 1"


@pytest.mark.parametrize("env, asked", [
    ({"AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/x"}, "http://169.254.170.2/v2/x {}"),
    ({"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://169.254.170.23/v1/x", "AWS_CONTAINER_AUTHORIZATION_TOKEN": "t"},
     "http://169.254.170.23/v1/x {'Authorization': 't'}"),
    ({"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://example.com/x"}, "refused"),
    ({"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://169.254.170.2@example.com/x"}, "refused")])
def test_keys_of_a_container_come_only_from_addresses_of_aws(env, asked):
    assert helper("s._ask = lambda url, headers: print(url, headers) or '{}'\n"
                  "try: s._role()\nexcept ValueError: print('refused')", env) == asked


def test_only_a_server_of_its_own_may_have_no_keys(monkeypatch):
    monkeypatch.setattr(stack, "STACK", SimpleNamespace(
        access_key="harness", secret_key="harness-secret", engine_access_key="", engine_secret_key="", region="r",
        path_style=False, catalog_uri_host="http://host", catalog_uri_internal="http://inside", s3_endpoint_host="",
        s3_endpoint_internal=""))
    with pytest.raises(ValueError, match="LDBENCH_S3_ENGINE_ACCESS_KEY"):
        _process.storage("DuckDB")
    there = _process.storage("DuckDB", {"type": "command"})
    assert there["access_key"] == there["secret_key"] == "" and there["uri"] == "http://inside"


def test_the_engines_take_new_keys():
    class Db:
        def __init__(self):
            self.statements = []

        def execute(self, sql):
            self.statements.append(sql)

        def cursor(self):
            return self

    w = duckdb_worker.Worker(None)
    w.db = Db()
    w._attach("http://example.com", access_key="a1", secret_key="s1", session_token="t1", s3_endpoint="", region="r",
              path_style=False)
    w.keys({"op": "keys", "id": 0, "session": None, "access_key": "a2", "secret_key": "s2", "session_token": "t2"})
    old, new = (s for s in w.db.statements if "SECRET ldbench" in s)
    assert "SESSION_TOKEN 't1'" in old and new == old.replace("CREATE", "CREATE OR REPLACE").replace("1'", "2'")
    assert w.secrets == {"a1", "s1", "t1", "a2", "s2", "t2"}

    w = datafusion_worker.Worker(None)
    w.request = {"storage": {"access_key": "a1", "secret_key": "s1"}}
    w.contexts, connected = {None: "none", "x": "ctx"}, []
    w.connect = lambda ctx: connected.append((ctx, w.request["storage"]["session_token"]))
    w.keys({"access_key": "a2", "secret_key": "s2", "session_token": "t2"})
    assert connected == [("ctx", "t2")] and w.secrets == {"a2", "s2", "t2"}


# ---------------------------------------------------------------- the real engines give the same rows here and there
DUCKDB_SQL = [
    "SELECT 1 a, 'ä\"\\n' b, NULL c, true d, 1.5::DOUBLE e, 1.10::DECIMAL(10,2) f, DATE '2020-02-29' g",
    ("SELECT TIMESTAMP '2020-01-01 00:00:00.123456' a, TIMESTAMPTZ '2020-01-01 00:00:00+00' b, TIME '01:02:03' c, "
    "INTERVAL 3 DAY d, 'ab'::BLOB e, UUID '12345678-1234-1234-1234-123456789012' f"),
    ("SELECT [1, NULL, 3] a, {'x': 1, 'y': [DATE '2020-01-01']} b, MAP {'k': 1.5} c, 'nan'::DOUBLE::VARCHAR d, "
    "'inf'::DOUBLE e, 170141183460469231731687303715884105727::HUGEINT f"),
    "SELECT i, i::VARCHAR s, i / 7 d, i::DECIMAL(18,3) m FROM range(12345) t(i)", "SELECT 1 WHERE false",
    "SELECT i, repeat('x', 200) s FROM range(2000) t(i)", "SELECT i FROM range(2001) t(i)"]
DATAFUSION_SQL = [
    "SELECT 1 a, 'ä\"' b, NULL c, true d, 1.5 e, CAST(1.1 AS DECIMAL(10,2)) f, DATE '2020-02-29' g",
    ("SELECT TIMESTAMP '2020-01-01 00:00:00.123456' a, INTERVAL '3' DAY b, X'6162' c, [1, NULL, 3] d, "
    "named_struct('x', 1, 'y', 'z') e, map(['k'], [2]) f"),
    "SELECT value i, CAST(value AS VARCHAR) s, value / 7.0 d FROM generate_series(1, 12345) ORDER BY 1",
    "SELECT 1 WHERE false", "SELECT arrow_cast('abc', 'Utf8View') a, arrow_cast(X'61', 'BinaryView') b"]


@pytest.mark.parametrize("name, sqls", [("duckdb", DUCKDB_SQL), ("datafusion", DATAFUSION_SQL)])
def test_rows_are_the_same_as_in_a_process_here(name, sqls, cluster, machine, monkeypatch, tmp_path):
    package = pytest.importorskip(name)
    from ldbench import engines

    engine = engines.get(name)
    module = sys.modules[type(engine).__module__]
    build = tmp_path / "build"
    build.mkdir()
    (build / "site").symlink_to(Path(package.__file__).parents[1])
    (machine / "site").symlink_to(Path(package.__file__).parents[1])   # so that it is not sent: it is large
    monkeypatch.setattr(_remote.Server, "_pack", lambda self, out: out.write(b"nothing"))
    monkeypatch.setattr(module, "_build_dir", lambda version: build)
    if name == "duckdb":
        monkeypatch.setattr(module, "_extension_files", lambda build: [])
        real = module.RunningDuckDB
        monkeypatch.setattr(module, "RunningDuckDB", lambda target, workdir, request, *args: real(
            target, workdir, {**request, "catalog": None}, *args))
    target = ResolvedTarget(name, package.__version__, None, package.__version__, None)
    resources = {"memory": "1g", "cpus": 2}
    here = engine.start(target, {}, resources)
    there = engine.start(target, {}, resources, cluster=cluster)
    try:
        a, b = here.session(None, {}), there.session(None, {})
        for sql in sqls:
            x, y = a.execute(sql), b.execute(sql)
            assert (repr(x.rows), x.columns, x.row_count) == (repr(y.rows), y.columns, y.row_count), sql
            assert x.engine_stats.keys() == y.engine_stats.keys()
            counted = b.execute(sql, fetch=False)
            assert (counted.rows, counted.row_count) == (None, x.row_count), sql
        assert fails(a.execute, "SELECT nothing")[0] == fails(b.execute, "SELECT nothing")[0]
        assert a.explain(sqls[0]) == b.explain(sqls[0])
        same = [{k: v for k, v in r.effective_config["settings"].items() if "directory" not in k and "spill" not in k}
                for r in (here, there)]
        assert same[0] == same[1]
    finally:
        here.stop()
        there.stop()


# ---------------------------------------------------------------- reports
def test_reports_say_how_the_engine_was_reached():
    def config(name, client):
        return {"id": name, "effective_config": {"client": client}}

    a, b = config("a", "network"), config("b", "in-process")
    (who, note), = report.engine_notes([a, {"id": "t", "effective_config": {}}])
    assert who == "a" and "on a server of its own" in note and "compare" not in note
    (_, note), = report.engine_notes([a, b])
    assert "do not compare" in note


def test_the_gate_does_not_compare_the_times_of_both_ways():
    def config(name, client):
        return {"id": name, "engine": "duckdb", "effective_config": {"client": client}}

    a, b, c = config("a", "in-process"), config("b", "network"), config("c", "network")
    result = {"configurations": [a, b, c], "queries": []}
    shared, missing = gate._shared_checks(result, a, b, gate.CHECKS, set())
    assert [m[0].key for m in missing] == ["wall"] and "wall" not in [x.key for x in shared]
    assert gate._shared_checks(result, b, c, gate.CHECKS, set()) == (list(gate.CHECKS), [])


def test_another_machine_class(cluster):
    d = {"targets": [{"source": "2.0.1", "engine": "duckdb"}]}
    here, there = (runner.describe_machine(runconfig.from_dict({**d, **c}))["fingerprint"]
                   for c in ({}, {"cluster": cluster}))
    assert here != there
