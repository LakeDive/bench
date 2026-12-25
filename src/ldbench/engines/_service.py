"""An engine that is a Python library, on a server of its own: started there by the scripts of a command cluster as

    python3 -I -S service/_service.py ADDRESS PORT DIRECTORY

with the folder `service` that ldbench rendered (_remote.py): this file, _child.py, _worker.py, the engine's worker.py and
service.json with the token of this start and the hash of the engine's build. DIRECTORY holds the build and what the
engine spills. ADDRESS is one of a private network: what goes over the connection is not encrypted.

One connection is one process of the engine:

  handshake   service: 32 random bytes. Client: 32 random bytes and a proof that it knows the token. Service: its own
              proof. A client with a wrong one gets no answer. All sizes are fixed, so nothing is parsed before that.
  service     a line with what this machine has (_child.machine), and whether the build is here already
  client      `build` with the packages, which are used only when they have the hash of service.json; and `start` with
              the limits. After that the lines go to _worker.py and back as they are.

When the connection ends, the process of the engine ends, and the other way round: then the last line has `ended`, the
reason. It imports only the standard library, never ldbench."""

from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import os
import secrets
import shutil
import signal
import socket
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _child

try:
    import _cpumeter
except ImportError:
    _cpumeter = None

HANDSHAKE_S = 5
STRANGERS = 16           # connections at a time that did not show the token yet
BEFORE_S = 30            # the process of the connection before gets this long to end
MAX_LINE = 64 * 2**20
METADATA = "http://169.254.169.254"                      # of an EC2 server; no setting changes it
CONTAINER_METADATA = ("169.254.170.2", "169.254.170.23", "fd00:ec2::23")   # of a container on ECS and EKS
RENEW_BEFORE_S = 600     # AWS has new keys at least five minutes before the old ones expire
RENEW_AGAIN_S = 60


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- keys
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _ask(url: str, headers: dict, method: str = "GET") -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    with opener.open(urllib.request.Request(url, headers=headers, method=method), timeout=5) as answer:
        return answer.read(2**16).decode()


def _role() -> dict:
    """The temporary keys of this container's role, else of this server's (IMDSv2), as AWS answers."""
    url = os.environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI", "")
    if path := os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        url = f"http://{CONTAINER_METADATA[0]}{path}"
    if url:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in CONTAINER_METADATA:
            raise ValueError("the address of the container's credentials is not one of AWS")
        token = os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN", "")
        if file := os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE"):
            token = Path(file).read_text().strip()
        return json.loads(_ask(url, {"Authorization": token} if token else {}))
    token = _ask(f"{METADATA}/latest/api/token", {"X-aws-ec2-metadata-token-ttl-seconds": "300"}, "PUT")
    headers, roles = {"X-aws-ec2-metadata-token": token}, f"{METADATA}/latest/meta-data/iam/security-credentials/"
    name = _ask(roles, headers).split("\n")[0].strip()
    return json.loads(_ask(roles + urllib.parse.quote(name), headers))


def role_keys() -> tuple[dict, float]:
    """The keys as a worker takes them, and when to ask again (seconds)."""
    try:
        answer = _role()
        keys = {"access_key": answer["AccessKeyId"], "secret_key": answer["SecretAccessKey"],
                "session_token": answer["Token"]}
        end = calendar.timegm(time.strptime(answer["Expiration"], "%Y-%m-%dT%H:%M:%SZ"))
    except (OSError, ValueError, KeyError, TypeError) as e:   # its text could have a part of the answer
        raise RuntimeError(f"this server has no keys of a role: {type(e).__name__}") from None
    return keys, _renew_in(end - time.time())


def _renew_in(left: float) -> float:
    return left - RENEW_BEFORE_S if left > RENEW_BEFORE_S + RENEW_AGAIN_S else max(1, min(RENEW_AGAIN_S, left / 4))


# ---------------------------------------------------------------- the process of one connection
class Engine:
    """The process, and the threads that go with it."""

    def __init__(self, service: Service, conn: socket.socket, m: dict):
        self.conn = conn
        self.why: str | None = None
        self.secrets: set[str] = set()
        self.over = threading.Event()
        self.lock = threading.Lock()     # of the worker's stdin
        memory, renew_in = m.pop("memory"), None
        storage = m.get("catalog") or m.get("storage")   # as the engine calls it
        if storage and not storage["access_key"]:
            keys, renew_in = role_keys()
            storage.update(keys)
        self.hide(storage or {})
        m["extensions"] = [str(service.build / Path(name).name) for name in m.get("extensions") or []]
        self.spill, lock = _child.new_spill_directory(service.directory)
        m["temp_directory"] = str(self.spill)
        try:
            self.proc = _child.start(service.build / "site", HERE / "worker.py", service.directory, -1, lock)
        except BaseException:
            shutil.rmtree(self.spill, ignore_errors=True)
            raise
        finally:
            os.close(lock)
        self.threads = [threading.Thread(target=self.relay_log), threading.Thread(target=self.relay_answers)]
        if memory:
            self.threads.append(threading.Thread(target=_child.watch_memory, args=(self.proc, memory, self.kill)))
        if renew_in:
            self.threads.append(threading.Thread(target=self.renew_keys, args=(renew_in,)))
        for t in self.threads:
            t.daemon = True
            t.start()
        self.tell(json.dumps(m).encode() + b"\n")

    def hide(self, keys: dict) -> None:
        names = ("access_key", "secret_key", "session_token") if keys.get("session_token") else ("secret_key",)
        self.secrets |= {keys[k] for k in names if keys.get(k)}

    def tell(self, line: bytes) -> None:
        try:
            with self.lock:
                self.proc.stdin.write(line)
                self.proc.stdin.flush()
        except OSError:   # it ended, and relay_answers() says so
            pass

    def kill(self, why: str) -> None:
        self.why = self.why or why
        self.proc.kill()

    def relay_log(self) -> None:
        for line in self.proc.stderr:
            text = line.decode(errors="replace").rstrip()
            for secret in list(self.secrets):
                text = text.replace(secret, "***")
            log(text)

    def relay_answers(self) -> None:
        """Whole lines only, with the bytes that belong to them, so that the client can always read the last one."""
        try:
            for line in self.proc.stdout:
                if not line.endswith(b"\n"):
                    break
                try:
                    size = (json.loads(line).get("bytes", 0)
                            if line.startswith(b'{"id"') and b'"bytes": ' in line[-32:] else 0)
                except ValueError:
                    self.kill("its answers cannot be read")
                    break
                data = self.proc.stdout.read(size) if size else b""
                if len(data) < size:
                    break
                self.conn.sendall(line + data)
            code = self.proc.wait()
            self.conn.sendall(json.dumps({"ended": self.why or _child.exit_text(code)}).encode() + b"\n")
            self.conn.shutdown(socket.SHUT_WR)
        except OSError:   # the client is gone
            self.proc.kill()

    def renew_keys(self, pause: float) -> None:
        now = None
        while not self.over.wait(pause):
            try:
                keys, pause = role_keys()
            except RuntimeError as e:
                log(f"{e}; the engine goes on with the keys it has")
                pause = min(RENEW_AGAIN_S, pause)
                continue
            if keys != now:
                now = keys
                self.hide(keys)
                self.tell(json.dumps({"op": "keys", "id": 0, "session": None, **keys}).encode() + b"\n")

    def end(self) -> None:
        self.over.set()
        self.proc.kill()
        self.proc.wait()
        for t in self.threads:
            t.join(5)
        shutil.rmtree(self.spill, ignore_errors=True)


# ---------------------------------------------------------------- connections
class Service:
    def __init__(self, directory: Path):
        settings = json.loads((HERE / "service.json").read_text())
        self.token = bytes.fromhex(settings["token"])
        self.sha256, self.size = settings["build_sha256"], settings["build_size"]
        self.directory = directory
        self.build = directory / f"build-{self.sha256[:16]}"
        self.strangers = threading.BoundedSemaphore(STRANGERS)
        self.engine = threading.Lock()   # one process at a time: it has the whole server
        self.active_engine: Engine | None = None
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        for old in directory.glob("build-*"):
            if old != self.build:
                shutil.rmtree(old, ignore_errors=True)

    def accept(self, server: socket.socket) -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError as e:   # e.g. too many open files
                log(f"accept: {e.strerror}")
                time.sleep(0.1)
                continue
            if self.strangers.acquire(blocking=False):
                threading.Thread(target=self.serve, args=(conn,), daemon=True).start()
            else:
                conn.close()

    def serve(self, conn: socket.socket) -> None:
        with conn:
            try:
                known = self.knows_token(conn)
            except OSError:   # it said nothing, too little or too late: a port check, for example
                known = False
            finally:
                self.strangers.release()
            if not known:
                return
            try:
                _child.tune(conn)
                self.talk(conn, conn.makefile("rb", buffering=2**16))
            except OSError as e:
                log(f"the connection to the client ended: {type(e).__name__}")

    def knows_token(self, conn: socket.socket) -> bool:
        deadline, ours = time.monotonic() + HANDSHAKE_S, secrets.token_bytes(_child.NONCE)
        conn.settimeout(HANDSHAKE_S)
        conn.sendall(ours)
        theirs = _child.receive(conn, _child.NONCE, deadline)
        shown = _child.receive(conn, _child.PROOF, deadline)
        if not hmac.compare_digest(shown, _child.proof(self.token, b"client", ours, theirs)):
            log("refused a client that does not know the token of this start")
            return False
        conn.sendall(_child.proof(self.token, b"service", theirs, ours))
        return True

    def talk(self, conn: socket.socket, lines) -> None:
        def say(**answer) -> None:
            conn.sendall(json.dumps(answer).encode() + b"\n")

        say(**_child.machine(self.directory), build=self.build.exists())
        while line := lines.readline(MAX_LINE):
            m = json.loads(line)
            try:
                if m["op"] == "cpu":
                    eng = self.active_engine
                    if _cpumeter is None:
                        say(ok=False, role="engine", name="engine", error="cpu meter module not installed")
                    elif eng is None or eng.proc.poll() is not None:
                        say(ok=False, role="engine", name="engine", error="no engine process running")
                    else:
                        say(**_cpumeter.read_pid_sample(eng.proc.pid, role="engine", name="engine",
                                                        allow_namespace_root=True))
                    return
                elif m["op"] == "build":
                    self.install(lines, m["size"])
                    say(id=m["id"], ok=True)
                elif m["op"] == "start":
                    with self.started(conn, m) as engine:
                        while (line := lines.readline(MAX_LINE)).endswith(b"\n"):
                            engine.tell(line)
                    return
                else:
                    raise ValueError("unknown operation")
            except Exception as e:  # noqa: BLE001 - the answer to a client that showed the token, if it is still there
                say(id=m["id"], ok=False, error=f"{type(e).__name__}: {e}")
                return

    def install(self, lines, size: int) -> None:
        """Nothing of the build is looked at before its hash is known to be right."""
        if size != self.size:
            raise ValueError("this is not the build that the service was started for")
        with tempfile.TemporaryFile(dir=self.directory) as f:
            sha256, left = hashlib.sha256(), size
            while left and (piece := lines.read(min(left, 2**20))):
                sha256.update(piece)
                f.write(piece)
                left -= len(piece)
            if left or sha256.hexdigest() != self.sha256:
                raise ValueError("this is not the build that the service was started for")
            f.seek(0)
            tmp = Path(tempfile.mkdtemp(prefix="unpack-", dir=self.directory))
            try:
                with tarfile.open(fileobj=f, mode="r:") as tar:
                    if odd := next((x.name for x in tar if not (x.isreg() or x.isdir())), None):
                        raise ValueError(f"{odd} in the build is no file")
                    tar.extractall(tmp, filter="data")
                if not self.build.exists():
                    tmp.rename(self.build)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    @contextmanager
    def started(self, conn: socket.socket, m: dict):
        has = _child.machine(self.directory)
        if m["cpus"] is not None and not (m["cpus"] and set(m["cpus"]) <= set(has["cpus"])):
            raise ValueError("this server does not have these CPUs")
        if m["memory"] is not None and not 0 < m["memory"] <= has["memory"]:
            raise ValueError("this server does not have that much memory")
        if not self.build.exists():
            raise ValueError("the build is not here")
        if not self.engine.acquire(timeout=BEFORE_S):
            raise RuntimeError("the engine of another connection still runs")
        try:
            engine = Engine(self, conn, m)
            self.active_engine = engine
            try:
                yield engine
            finally:
                self.active_engine = None
                engine.end()
        finally:
            self.engine.release()


def main(address: str, port: str, directory: str, *options: str) -> None:
    if address in ("", "0", "0.0.0.0", "::", "*") and options != ("--every-address",):
        sys.exit("ADDRESS must be the one in the private network. --every-address as the last argument allows all of them, "
                 "for a container whose network is private")
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))   # also as the first process of a container; the engine sees
    service = Service(Path(directory).resolve())            # its stdin close and ends too
    family = socket.getaddrinfo(address, int(port), type=socket.SOCK_STREAM)[0][0]
    with socket.create_server((address, int(port)), family=family, backlog=64) as server:
        log(f"listening on port {server.getsockname()[1]}")
        service.accept(server)


if __name__ == "__main__":
    main(*sys.argv[1:])
