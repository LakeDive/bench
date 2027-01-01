"""Clusters that a profile's own scripts deploy (`cluster.type: command`), and how they always go away again.

    cluster:
      type: command
      workers: 2
      url: http://trino.example.com:8080     # or the deploy script writes it to $LDBENCH_CONFIG_DIR/coordinator-url
      deploy: ./deploy.sh
      teardown: ./teardown.sh                # must succeed when there is nothing (left) to remove
      verify_teardown: ./verify.sh           # optional: exits with 0 only when nothing is left
      restart: ./restart.sh                  # optional: one deployment serves several configurations
      teardown_attempts: 3
      teardown_timeout: 15m                  # of each script of one attempt
      max_lifetime: 6h                       # from the start of a deployment to LDBENCH_EXPIRES_AT
      opa_url: http://127.0.0.1:8181         # optional: the scripts can start OPA beside the engine (opa.py)

Every script gets LDBENCH_RUN_ID (the caller's, else one per run) and LDBENCH_DEPLOYMENT_ID (always new), which it puts
on everything it creates, and LDBENCH_EXPIRES_AT (UTC), after which others may remove it. Two runs can have the same run
id, so what a teardown removes is chosen by the deployment id. A caller whose run must be over at some time sets
LDBENCH_EXPIRES_AT itself: no deployment gets a later one. A teardown runs once per deployment, whatever ends it: the
end of the measurement, a failed deploy, SIGTERM, SIGINT, or SIGHUP (a closed terminal). For a killed ldbench, which
is also how a cancelled CI job ends, there is a note in LDBENCH_HOME and `ldbench request cleanup`; for a dead machine
there is only LDBENCH_EXPIRES_AT.

The scripts run in sessions and threads of their own. A Ctrl-C in the terminal does not reach them, and the exception
a signal raises in the main thread cannot interrupt their bookkeeping.
"""

from __future__ import annotations

import calendar
import os
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from . import kube, profiles
from .masking import mask_command
from .telemetry import seconds
from .util import home, log, read_json, stable_hash, write_json

# the scripts and their settings: not part of the machine class
SETTINGS = ("deploy", "teardown", "verify_teardown", "restart", "teardown_attempts", "teardown_timeout",
            "max_lifetime")
RETRY_PAUSE = 15.0   # seconds after the first failed teardown attempt; four times as long after each further one,
MAX_PAUSE = 120.0    # up to this
STOP_GRACE = 30.0    # seconds a deploy script gets to end after SIGTERM
RECORDS = "command-runs"    # in LDBENCH_HOME: the deployments that are not known to be gone
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT)
_RUN_ID = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")   # also a valid tag value and Kubernetes name
_IDS = {"LDBENCH_RUN_ID": _RUN_ID, "LDBENCH_DEPLOYMENT_ID": re.compile(r"[0-9a-f]{16}"),
        "LDBENCH_EXPIRES_AT": re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")}

_deployments: list[Deployment] = []
_guarded = False                    # a guard() is active: it closes what is kept for reuse
_stopping: int | None = None        # the signal that ends this run: no more deploys
_run_id: str | None = None
_next: tuple[dict | None, str | None] = (None, None)   # cluster and key of what tear_down_unused() was told
_measuring = True                   # it is one of the measured ones, not of an extra pass


def check(cluster: dict) -> None:
    """ValueError for a command cluster section that cannot work, before anything is deployed."""
    if (cluster or {}).get("type") != "command":
        return
    if not cluster.get("deploy"):
        raise ValueError("a command cluster needs `deploy`")
    for key in ("verify_teardown", "restart"):
        if cluster.get(key) and not cluster.get("teardown"):
            raise ValueError(f"cluster.{key} needs `teardown`")
    if not 1 <= int(cluster.get("teardown_attempts", 3)) <= 10:
        raise ValueError("cluster.teardown_attempts must be 1 to 10")
    for key in ("teardown_timeout", "max_lifetime"):
        if seconds(cluster.get(key), 1) <= 0:
            raise ValueError(f"cluster.{key} must be positive")
    if cluster.get("opa_url") and not _is_address(str(cluster["opa_url"])):
        raise ValueError("cluster.opa_url must be an http(s) address")
    try:
        sizes(cluster, {})
    except (TypeError, ValueError):
        raise ValueError("cluster.workers must be a whole number") from None
    run_id()
    run_end()


def can_load(cluster: dict | None, resources: dict | None) -> bool:
    """Whether the dataset loader can use the servers of the measurement, so that `restart` avoids a second set for it:
    they have at least the loader's default memory of 10 GB, and the profile has no `loader` section."""
    size = re.fullmatch(r"(\d+)g[bi]?", str((resources or {}).get("memory", "")).lower())
    return (cluster or {}).get("type") == "command" and bool(cluster.get("restart")) and not cluster.get("loader") \
        and size is not None and int(size[1]) >= 10


def run_id() -> str:
    global _run_id
    given = os.environ.get("LDBENCH_RUN_ID", "").strip()
    if given:
        if not _RUN_ID.fullmatch(given):
            raise ValueError("LDBENCH_RUN_ID may have up to 63 lower-case letters, digits and dashes, and starts and "
                             f"ends with a letter or digit: {given[:80]!r}")
        return given
    _run_id = _run_id or f"ldb-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}-{secrets.token_hex(3)}"
    return _run_id


def run_end() -> float:
    """When the whole run must be over: the caller's LDBENCH_EXPIRES_AT, or never."""
    given = os.environ.get("LDBENCH_EXPIRES_AT", "").strip()
    try:
        return calendar.timegm(time.strptime(given, "%Y-%m-%dT%H:%M:%SZ")) if given else float("inf")
    except ValueError:
        raise ValueError(f"LDBENCH_EXPIRES_AT must look like 2026-01-31T18:00:00Z: {given[:80]!r}") from None


def _is_address(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc


def reported_url(workdir: str | Path, name: str) -> str | None:
    """The address that a script wrote to the file `name` in LDBENCH_CONFIG_DIR; None without a usable one."""
    path = Path(workdir) / name
    url = path.read_text().strip() if path.exists() else ""
    return url.rstrip("/") if _is_address(url) else None


class Deployment:
    def __init__(self, cluster: dict, key: str, env: dict[str, str] | None = None):
        """`env`: what the scripts of a deployment that exists already got (from its note)."""
        self.cluster, self.key = cluster, key
        self.expires = time.time() + seconds(cluster.get("max_lifetime"), 6 * 3600)
        if not env:
            self.expires = min(self.expires, run_end())
        self.env = env or {
            "LDBENCH_RUN_ID": run_id(), "LDBENCH_DEPLOYMENT_ID": secrets.token_hex(8),
            "LDBENCH_EXPIRES_AT": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.expires))}
        for name, pattern in _IDS.items():
            if not pattern.fullmatch(str(self.env.get(name))):
                raise ValueError(f"no valid {name}")
        self.run_id, self.id, self.expires_at = (self.env[name] for name in _IDS)
        self.configurations: list[str] = []
        self.restarted_at: float | None = None   # when the restart for the current configuration began
        self.restarts = 0
        self.attempts: list[dict] = []
        self.status: str | None = None           # of the teardown: ok, failed, not_configured
        self._start_lock = threading.Lock()      # both are only taken in this module's threads, which no signal
        self._close_lock = threading.Lock()      # handler interrupts
        self._closing = False
        self._second_round = False
        self._proc: subprocess.Popen | None = None
        self._record = home() / RECORDS / f"{self.run_id}-{self.id}.json"
        self._deployed = False                   # a deploy script was started: there may be something to remove
        self.span: list[float] = []              # time.monotonic(): first script, last teardown
        self.unused = False                      # torn down because the next configuration did not use it
        self.opa_metrics_url: str | None = None  # of the OPA that the scripts started last (opa.py)

    # ------------------------------------------------------------ deploy and restart
    def start(self, env: dict[str, str], label: str) -> None:
        """Deploy, or restart for the next configuration."""
        restart = self._deployed
        self.env = {**env, **{name: self.env[name] for name in _IDS}}   # never from outside
        self.configurations.append(label)
        self.restarted_at = time.monotonic() if restart else None
        self.restarts += restart
        what = "restart" if restart else "deploy"
        log.info("cluster %s (run %s, expires %s): %s", what, self.run_id, self.expires_at,
                 mask_command(self.cluster[what]))
        out: list = []
        _in_thread(lambda: out.append(self._try_start(what)))
        if out[0]:
            raise RuntimeError(f"the cluster's {what} command {out[0]}")
        if self.opa_metrics_url and not env.get("LDBENCH_OPA_IMAGE"):
            self._expect_no_opa()

    def _expect_no_opa(self) -> None:
        """Without this, an engine that still has the access control configuration of the one before would be measured
        as one without access control."""
        try:
            runs = requests.get(self.opa_metrics_url, timeout=5).ok
        except requests.RequestException:
            runs = False
        if runs:
            raise RuntimeError("the OPA of the configuration before still runs: the cluster's restart command has to "
                               "remove it, and the engine's access control configuration, when LDBENCH_OPA_IMAGE is empty")
        self.opa_metrics_url = None

    def _try_start(self, what: str) -> str | None:
        try:
            code = self._script(self.cluster[what], self.expires - time.time(), starting=True)
        except Exception as e:  # noqa: BLE001 - reported by the caller's thread
            return f"failed: {e}"
        return None if code == 0 else "ran until the cluster's max_lifetime" if code is None else \
            f"failed with exit code {code}"

    def _script(self, command: str, timeout: float, starting: bool = False) -> int | None:
        """Exit code, None after a timeout (the script and its children are gone then)."""
        with self._start_lock:
            if starting:
                if self._closing or _stopping:
                    raise RuntimeError("the run is stopping")
                self.span = self.span or [time.monotonic()]
                self._deployed = True
                self._remember()
            with _output() as out:
                # LDBENCH_OPA_IMAGE is also a setting of ldbench; the scripts get it only when they have to start OPA
                proc = subprocess.Popen(["bash", "-c", command],
                                        env={**os.environ, "LDBENCH_OPA_IMAGE": "", **self.env}, stdout=out,
                                        stderr=out, stdin=subprocess.DEVNULL, start_new_session=True)
            self._proc = proc
            try:
                self._remember(proc.pid)
            except OSError as e:   # a full disk must not stop a teardown
                log.warning("could not note the running script for `ldbench request cleanup`: %s", e)
        try:
            return proc.wait(max(timeout, 1))
        except subprocess.TimeoutExpired:
            _stop_group(proc.pid, lambda: proc.poll() is not None)
            return None

    def _remember(self, script: int | None = None) -> None:
        """Note this deployment on this machine, so that `ldbench request cleanup` can tear it down when this process
        is killed. Of the scripts only the name of their profile: commands can contain secrets."""
        if not self.cluster.get("teardown"):
            return
        profile = next((name for name, p in profiles.clusters().items()
                        if _scripts(p.get("cluster") or {}) == _scripts(self.cluster)), None)
        write_json(self._record, {
            "profile": profile, "env": self.env,
            "host": socket.gethostname(), "pid": os.getpid(), "started": kube._process_start(os.getpid()),
            "job": kube.ci_job(), "script": script and {"pid": script, "started": kube._process_start(script)}})

    def url(self) -> str:
        """The coordinator: `url` of the profile, or what the deploy script found out."""
        if self.cluster.get("url"):
            return self.cluster["url"].rstrip("/")
        url = reported_url(self.env["LDBENCH_CONFIG_DIR"], "coordinator-url")
        if not url:
            raise RuntimeError("the cluster section has no `url` and the deploy command wrote no http(s) address to "
                               "$LDBENCH_CONFIG_DIR/coordinator-url")
        return url

    # ------------------------------------------------------------ teardown
    def close(self) -> None:
        """Tear down, once, or wait for the teardown that runs."""
        if self.status is None:
            _in_thread(self._teardown)

    def close_again(self) -> None:
        """One more round for a teardown that failed: by the end of the run a cloud's outage may be over."""
        if self.status == "failed":
            _in_thread(self._teardown)

    def release(self) -> None:
        """The configuration is done. The deployment stays for the next one if it can be restarted and a guard
        will close it."""
        if not (self.cluster.get("restart") and _guarded and not _stopping):
            self.close()

    def _teardown(self) -> None:
        with self._close_lock:
            if self.status == "failed" and not self._second_round:
                self._second_round = True
                log.warning("trying the failed teardown of run %s once more", self.run_id)
                self._teardown_once()
            elif self.status is None:
                self._teardown_once()

    def _teardown_once(self) -> None:
        try:
            with self._start_lock:
                self._closing = True
                proc = self._proc
            if proc and proc.poll() is None:
                log.warning("stopping the running deploy or restart command first")
                _stop_group(proc.pid, lambda: proc.poll() is not None)
            command = self.cluster.get("teardown")
            if not self._deployed:
                self.status = "ok"
            elif not command:
                self.status = "not_configured"
            else:
                self._tear_down(command)
        except Exception as e:  # noqa: BLE001 - whatever happened, it is not known to be gone
            log.error("cluster teardown: %s", e)
            self.status = "failed"
        self.span[1:] = [time.monotonic()]
        if self.status == "ok":
            self._record.unlink(missing_ok=True)
        elif self.status == "failed":
            log.error("CLUSTER TEARDOWN FAILED: servers of run %s may still be running and cost money. Remove what "
                      "carries its deployment id %s; it was meant to end by %s", self.run_id, self.id, self.expires_at)

    def _tear_down(self, command: str) -> None:
        verify = self.cluster.get("verify_teardown")
        timeout = seconds(self.cluster.get("teardown_timeout"), 900)
        attempts = int(self.cluster.get("teardown_attempts", 3))
        for n in range(1, attempts + 1):
            if self.attempts:
                time.sleep(min(RETRY_PAUSE * 4 ** (len(self.attempts) - 1), MAX_PAUSE))
            log.info("cluster teardown (attempt %d of %d): %s", n, attempts, mask_command(command))
            code = self._script(command, timeout)
            checked = self._script(verify, timeout) if verify else None
            self.attempts.append({"exit_code": code, **({"verify_exit_code": checked} if verify else {})})
            if code == 0 and (not verify or checked == 0):
                self.status = "ok"
                log.info("cluster of run %s is torn down%s", self.run_id, " and nothing is left" if verify else "")
                return
            log.error("cluster teardown attempt %d of %d failed: teardown %s%s", n, attempts, _outcome(code),
                      f", verify_teardown {_outcome(checked)}" if verify else "")
        self.status = "failed"

    def record(self) -> dict[str, Any]:
        """For result.json. An exit code of null: the script was stopped after its timeout. `verified` is null
        when the profile has no verify_teardown."""
        verified = None
        if self.cluster.get("verify_teardown") and self.attempts:
            verified = self.attempts[-1]["verify_exit_code"] == 0
        return {"run_id": self.run_id, "expires_at": self.expires_at, "configurations": self.configurations,
                "restarts": self.restarts,
                "teardown": {"status": self.status, "attempts": self.attempts, "verified": verified}}


def _in_thread(fn) -> None:
    """Run it where the exception of a signal handler (always raised in the main thread) cannot cut it in half."""
    t = threading.Thread(target=fn, name="command-cluster")
    t.start()
    while t.is_alive():   # not one long join(): a signal just before it would only be handled when the script is done
        t.join(0.5)


def _output_file() -> Path:
    return home() / f"teardown-{run_id()}.log"


@contextmanager
def _output():
    """Where the output of a script goes: ldbench's own, but a file once the run is stopping. The terminal may close
    before the teardown is done, and then a script ends at its first `echo`."""
    if not _stopping:
        yield None
        return
    try:
        out = _output_file().open("a")
    except OSError:   # e.g. a full disk
        yield subprocess.DEVNULL
        return
    with out:
        yield out


def _leave_terminal(fds: list[int]) -> None:
    """The terminal is gone: ldbench's own output goes where that of the scripts goes. Otherwise its last messages
    are lost, and Python ends with exit code 120 because it cannot write them."""
    try:
        out = os.open(_output_file(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    except OSError:   # e.g. a full disk
        out = os.open(os.devnull, os.O_WRONLY)
    for fd in fds:
        os.dup2(out, fd)
    os.close(out)


def _outcome(code: int | None) -> str:
    return "timed out" if code is None else f"exit code {code}"


def _scripts(cluster: dict) -> dict:
    return {k: cluster.get(k) for k in SETTINGS}


def _stop_group(pid: int, ended) -> None:
    """End a script and everything it started (SIGKILL also when the script itself is gone: a child may not be)."""
    for sig, grace in ((signal.SIGTERM, STOP_GRACE), (signal.SIGKILL, 10)):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            pass
        end = time.monotonic() + grace
        while not ended() and time.monotonic() < end:
            time.sleep(0.05)


# --------------------------------------------------------------------------- one run
def sizes(cluster: dict, resources: dict) -> dict[str, str]:
    """The size of the cluster and of each server, as the scripts get it."""
    return {"LDBENCH_WORKERS": str(int(cluster.get("workers") or 0)),
            "LDBENCH_MEMORY": str(resources.get("memory", "")),
            "LDBENCH_CPUS": str(resources.get("cpus", ""))}


def _key(cluster: dict, size: dict[str, str]) -> str:
    """Configurations with the same one can share a deployment, also those of different engines."""
    return stable_hash([cluster, size["LDBENCH_WORKERS"], size["LDBENCH_MEMORY"], size["LDBENCH_CPUS"]])


def start(cluster: dict, env: dict[str, str], label: str) -> Deployment:
    """A deployment for one configuration: the kept one after a restart, else a new one. There is one at a
    time. `env`: what the scripts get; the engine adds `sizes()` and its name as LDBENCH_ENGINE."""
    check(cluster)
    # the key of what the run asked for: an engine may write the same size in another way in `env`
    key = _next[1] if _next[0] == cluster else _key(cluster, env)
    live = [d for d in _deployments if d.status is None]
    for d in live:
        if d.key != key or time.time() > d.expires or not cluster.get("restart"):
            d.close()
    failed = next((d for d in _deployments if d.status == "failed"), None)
    if failed:
        raise RuntimeError(f"not deploying another cluster: the teardown of run {failed.run_id} failed before")
    d = next((d for d in live if d.status is None), None)
    if d is None:
        if run_end() <= time.time():
            raise RuntimeError("not deploying a cluster: the run was to be over by LDBENCH_EXPIRES_AT")
        if any(x.unused and x.key == key for x in _deployments):
            log.warning("deploying the same servers again: another configuration ran in between%s",
                        ". They are deployed once with `rounds: 1` and the targets that share them next to "
                        "each other, or in a run of their own; but then the configurations do not alternate"
                        if _measuring else "")
        d = Deployment(cluster, key)
        _deployments.append(d)
    try:
        d.start(env, label)
    except BaseException:   # a half-deployed cluster is not left behind
        d.close()
        raise
    return d


def tear_down_unused(cluster: dict | None, resources: dict, measuring: bool = True) -> None:
    """Before a configuration on `cluster`: tear down kept servers that it does not use. They would cost money
    while something else is measured. After a failure, start() deploys nothing and finish() tries again.
    `measuring`: not in an extra pass, whose order nobody can choose."""
    global _next, _measuring
    key = _key(cluster, sizes(cluster, resources)) if (cluster or {}).get("type") == "command" else None
    _next, _measuring = (cluster, key), measuring
    for d in _deployments:
        if d.status is None and d.key != key:
            log.info("the next configuration does not use the servers of run %s (deployment %s)", d.run_id,
                     d.id)
            d.unused = True
            d.close()


def script_env() -> dict[str, str] | None:
    """What the scripts of the newest deployment got; None when there was none."""
    return _deployments[-1].env if _deployments else None


def spans() -> list[tuple[list[str], float, float]]:
    """Of every deployment of this run: its configurations, when the deploy started, and when the teardown
    ended, or now (time.monotonic())."""
    return [(d.configurations, *[*d.span, time.monotonic()][:2]) for d in _deployments if d._deployed]


def finish() -> list[dict]:
    """Close what is left; the records of all deployments of this run."""
    for d in _deployments:
        d.close()
        d.close_again()
    return [d.record() for d in _deployments if d._deployed]


def cleanup(stop: bool = False) -> bool:
    """Tear down what runs of this machine left that were killed, or whose teardown failed. Runs that are still going
    are left alone; `stop` ends those of the same CI job first. Returns False when something may still be there."""
    done = True
    for f in sorted((home() / RECORDS).glob("*.json")):
        try:
            done = _cleanup_run(f, stop) and done
        except Exception as e:  # noqa: BLE001 - a damaged note, a profile that is gone: go on with the others
            log.error("%s: %s", f, e or type(e).__name__)
            done = False
    return done


def _cleanup_run(f: Path, stop: bool) -> bool:
    note = read_json(f)
    env = note["env"]
    run = env["LDBENCH_RUN_ID"]
    if note["host"] != socket.gethostname():   # LDBENCH_HOME on a shared disk
        log.warning("run %s belongs to another machine, %s; if it was killed, clean up there", run, note["host"])
        return True
    if note["started"] and kube._process_start(note["pid"]) == note["started"]:
        if not stop or note["job"] != kube.ci_job():
            log.info("run %s is still running", run)
            return True
        log.info("stopping run %s", run)
        kube._stop(note["pid"], note["started"])
        if not f.exists():   # it removed everything itself
            return True
        note = read_json(f)   # it may have started another script
    script = note["script"]
    if script and script["started"]:   # it has a session of its own, so it can outlive ldbench
        def ended():
            return kube._process_start(script["pid"]) != script["started"]

        if not ended():
            log.warning("stopping the script that run %s left behind", run)
            _stop_group(script["pid"], ended)
    if not note["profile"]:
        raise RuntimeError(f"run {run} did not use a cluster profile, so its scripts are not known here: run its "
                           f"teardown yourself, with {' '.join(f'{name}={env[name]}' for name in _IDS)}, then delete "
                           "this file")
    # the ids come from the note alone: those of this shell can be another run's
    d = Deployment(profiles.cluster(note["profile"])["cluster"], "", env)
    if not d.cluster.get("teardown"):
        raise RuntimeError(f"cluster profile {note['profile']} has no teardown command any more, so the servers of run "
                           f"{run} (deployment id {d.id}) may still be there")
    d._record, d._deployed = f, True
    log.info("tearing down what run %s left", d.run_id)
    d.close()
    return d.status == "ok"


def failed() -> bool:
    """Whether servers of this run may still be there."""
    return any(d.status == "failed" for d in _deployments)


def notes(result: dict) -> list[str]:
    """What a reader of the summary must know about the deployments of a result."""
    out = []
    for d in result.get("deployments") or []:
        if d["teardown"]["status"] == "failed":
            out += [(f"> **Warning:** the cluster teardown failed; servers of run `{d['run_id']}` may still be running "
                     f"(meant to end by {d['expires_at']})."), ""]
        if d["restarts"]:
            out += [(f"> These configurations shared one deployment, with the engine restarted in between, instead of a "
                     f"fresh cluster each: {', '.join(d['configurations'])}."), ""]
    return out


@contextmanager
def guard(sections: list[dict]):
    """While a run may deploy command clusters: SIGNALS start the teardown at once and end the run; more
    signals do not cut it short. Leaving the block waits until every teardown is done."""
    global _guarded, _stopping, _run_id, _next
    _deployments.clear()   # one process can do several runs (the GitLab bot): of an earlier one
    _run_id, _next = None, (None, None)
    if not any((cl or {}).get("type") == "command" for cl in sections):
        yield
        return
    for cl in sections:
        check(cl)

    def stop(signum, frame):
        global _stopping
        name = signal.Signals(signum).name
        if signum == signal.SIGHUP:
            _leave_terminal(terminal)
        if _stopping:
            log.warning("%s: already stopping, waiting for the cluster teardown", name)
            return
        _stopping = signum
        log.warning("%s: tearing the cluster down, then exiting; the scripts write to %s", name, _output_file())
        wake.set()
        if signum == signal.SIGINT:
            raise KeyboardInterrupt
        raise SystemExit(128 + signum)

    def tear_down_on_signal():   # at once, however long the main thread takes to unwind
        wake.wait()
        if _stopping:
            for d in _deployments:
                d.close()

    terminal = [fd for fd in (1, 2) if os.isatty(fd)]   # asked now: a closed terminal is none any more
    wake = threading.Event()
    watcher = threading.Thread(target=tear_down_on_signal, name="cluster-signals")
    main = threading.current_thread() is threading.main_thread()
    _guarded, _stopping = True, None
    watcher.start()
    before = {s: signal.signal(s, stop) for s in SIGNALS     # nohup ignores SIGHUP on purpose
              if s != signal.SIGHUP or signal.getsignal(s) != signal.SIG_IGN} if main else {}
    try:
        yield
    finally:
        interrupted = None
        while True:   # a first signal that arrives only now must not end the wait
            try:
                finish()
                wake.set()
                watcher.join()
                break
            except (KeyboardInterrupt, SystemExit) as e:
                interrupted = e
        _guarded = False
        for s, handler in before.items():
            signal.signal(s, handler)
        if interrupted:
            raise interrupted
