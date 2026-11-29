"""Run a validated request on a Google Colab runtime and bring the results back.

Cluster profiles with a ``remote: {kind: colab, ...}`` section run their measurements on a Colab VM
paid with the repository owner's Colab compute units instead of on the GitHub runner. The GitHub job
stays the driver:

1. source targets (pull requests, branches) are built on the GitHub runner with docker and pushed to
   the image cache (BENCHOLAP_IMAGE_CACHE), because Colab cannot run docker; the VM gets the
   resolutions (image, version, commit) as a file and pulls the images anonymously, so the cache
   package must be public and no GitHub token ever reaches the VM, which runs the code under test;
2. a runtime is allocated with the official Colab CLI (``colab new``), authenticated with the
   owner's application default credentials (repository secret COLAB_ADC_JSON);
3. this repository at the checked-out commit and the request are uploaded, and the request runs there
   with the process runtime (images unpacked and run as processes, see images.py);
4. the job polls the run log, downloads the results and releases the runtime (``colab stop``) whatever
   happened, so no compute units are spent after the job ends.

Nothing from the request reaches a shell: the request is a validated JSON file that is uploaded, and
the commands run on the VM are fixed here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from .util import log

COLAB_CLI = os.environ.get("BENCHOLAP_COLAB_CLI", "google-colab-cli==0.8.0")
GPUS = {"T4", "L4", "G4", "A100", "H100"}
TPUS = {"v5e1", "v6e1"}
# Everything on the VM lives under ROOT ($UP in the scripts), the Colab kernel's working directory. Transfers use
# absolute paths: `colab upload` puts a relative path at the file system root, not in the kernel's directory.
ROOT = "/content"
REMOTE_DIR = "$UP/bencholap"        # repository checkout
REMOTE_HOME = "$UP/bencholap-home"  # BENCHOLAP_HOME
MARK = "@@bencholap"
# `colab new` output when the account has no free runtime slot or Colab is short of capacity: worth waiting for
REFUSED = re.compile(r"allocation refused|precondition failed|too many active sessions|capacity", re.IGNORECASE)
WAIT_MINUTES = float(os.environ.get("BENCHOLAP_COLAB_WAIT_MINUTES", "90"))   # longest wait for a free runtime
MIN_RUN_MINUTES = 60   # waiting stops when less than this would be left for the run itself
STALL_NO_ANSWER = 15 * 60     # seconds without an answer from the runtime before the run is given up
STALL_NO_PROGRESS = 60 * 60   # seconds without a new line in the run log (one query may take long)


def remote_of(profile: dict) -> dict | None:
    r = profile.get("remote")
    if not r:
        return None
    if r.get("kind") != "colab":
        raise ValueError(f"profile {profile['name']}: unknown remote kind {r.get('kind')!r}")
    if r.get("gpu") and str(r["gpu"]).upper() not in GPUS:
        raise ValueError(f"profile {profile['name']}: gpu must be one of {sorted(GPUS)}")
    if r.get("tpu") and str(r["tpu"]).lower() not in TPUS:
        raise ValueError(f"profile {profile['name']}: tpu must be one of {sorted(TPUS)}")
    return r


class Colab:
    """The Colab CLI for one session (runtime)."""

    def __init__(self, session: str, credentials: Path | None):
        self.session = session
        self.env = {**os.environ}
        if credentials:
            self.env["GOOGLE_APPLICATION_CREDENTIALS"] = str(credentials)
        auth = ["--auth", "adc"] if credentials or os.environ.get("BENCHOLAP_COLAB_AUTH") == "adc" else []
        self.base = ["uvx", "--from", COLAB_CLI, "colab", *auth]

    def cli(self, *args: str, input_text: str | None = None, timeout: float = 900, check: bool = True,
            capture: bool = True) -> subprocess.CompletedProcess:
        cmd = [*self.base, *args]
        log.debug("$ %s", " ".join(cmd))
        # stdin is closed when nothing is sent, as in CI: a prompt fails instead of waiting for an answer
        out = subprocess.run(cmd, input=input_text, text=True, env=self.env, timeout=timeout, check=False,
                             **({} if input_text is not None else {"stdin": subprocess.DEVNULL}),
                             stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
        if check and out.returncode != 0:
            raise RuntimeError(f"colab {args[0]} failed ({out.returncode}): "
                               f"{(out.stderr or '')[-2000:]}{(out.stdout or '')[-2000:]}")
        return out

    def new(self, remote: dict, wait_until: float | None = None, retry_seconds: float = 60) -> None:
        """Allocate the runtime. When Colab refuses because the account has no free slot (Colab Pro allows three
        High-RAM CPU runtimes at once) or capacity is short, wait and retry until `wait_until` (epoch seconds):
        requests queue for a free runtime instead of failing."""
        args = ["new", "-s", self.session]
        if remote.get("gpu"):
            args += ["--gpu", str(remote["gpu"]).upper()]
        if remote.get("tpu"):
            args += ["--tpu", str(remote["tpu"]).lower()]
        if remote.get("high_mem"):
            args.append("--high-mem")
        self.env["COLAB_CLI_ASSIGN_RETRIES"] = "1"   # this loop does the retrying
        started, attempt = time.time(), 0
        while True:
            attempt += 1
            out = self.cli(*args, timeout=1200, check=False)
            text = f"{out.stdout or ''}{out.stderr or ''}"
            if out.returncode == 0:
                if attempt > 1:
                    log.info("Colab runtime allocated after waiting %.0f min", (time.time() - started) / 60)
                return
            if not REFUSED.search(text):
                raise RuntimeError(f"colab new failed ({out.returncode}): {text[-2000:]}")
            if wait_until is None or time.time() + retry_seconds > wait_until:
                raise RuntimeError(f"no Colab runtime became free (waited {(time.time() - started) / 60:.0f} min): "
                                   f"{text.strip()[-500:]}")
            if attempt == 1 or attempt % 10 == 0:
                log.info("no free Colab runtime (other runs use the account's slots); waiting and retrying "
                         "every %.0f s", retry_seconds)
            time.sleep(retry_seconds)

    def python(self, code: str, timeout: float = 600) -> str:
        """Run Python on the runtime's kernel and return what it printed."""
        return self.cli("exec", "-s", self.session, "--timeout", str(int(timeout)), input_text=code,
                        timeout=timeout + 300).stdout or ""

    def upload(self, local: Path, remote: str) -> None:
        self.cli("upload", "-s", self.session, str(local), remote, timeout=1800)

    def download(self, remote: str, local: Path) -> None:
        self.cli("download", "-s", self.session, remote, str(local), timeout=1800)

    def stop(self) -> None:
        out = self.cli("stop", "-s", self.session, timeout=300, check=False)
        log.info("colab stop %s: exit %d %s", self.session, out.returncode, (out.stderr or out.stdout or "").strip()[-300:])


def _bash(script: str) -> str:
    """Python for the kernel that runs a fixed bash script and prints its output and exit code."""
    return ("import os, subprocess\n"
            f"r = subprocess.run(['bash', '-c', {script!r}], capture_output=True, text=True,\n"
            f"                   env=dict(os.environ, UP={ROOT!r}))\n"
            "print(r.stdout[-20000:]); print(r.stderr[-20000:])\n"
            f"print('{MARK} rc=%d' % r.returncode)\n")


def _rc(out: str) -> int:
    m = re.search(rf"{MARK} rc=(-?\d+)", out)
    return int(m.group(1)) if m else -1


def _source_targets(request_file: Path) -> list[str]:
    req = json.loads(request_file.read_text())
    pull = re.compile(r"(?:latest|(?:release:|trino:)?\d+|image:.+)")
    return [t for t in req.get("targets", []) if not pull.fullmatch(t.strip())]


def prepare(request_file: Path) -> dict:
    """Build the request's source targets (pull requests, branches) with docker and push them to the image cache;
    returns spec -> ResolvedTarget fields with the cache image, for the VM (BENCHOLAP_RESOLVED there)."""
    from .engines import get as get_engine

    resolved = {}
    os.environ["BENCHOLAP_PUSH_LOCAL_BUILDS"] = "1"   # a build that exists only in local docker is pushed too
    for spec in _source_targets(request_file):
        if not os.environ.get("BENCHOLAP_IMAGE_CACHE"):
            raise RuntimeError(f"{spec} must be built before the Colab run and BENCHOLAP_IMAGE_CACHE is not set")
        log.info("building %s for the Colab run", spec)
        t = get_engine("trino").resolve(spec)
        image = t.source.get("cached_image")
        if not image:
            raise RuntimeError(f"{spec}: the build was not pushed to the image cache, so Colab cannot pull it")
        resolved[spec] = {**t.__dict__, "image": image}
    return resolved


def _bundle(dest: Path) -> None:
    """The repository as checked out (tracked and new files, without ignored ones such as .bencholap)."""
    files = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard"], check=True,
                           capture_output=True).stdout.decode().split("\0")
    with tarfile.open(dest, "w:gz") as tar:
        for f in files:
            if f and os.path.lexists(f) and not f.startswith((".claude/", ".github/", ".bencholap")):
                tar.add(f, recursive=False)


def _deadline() -> float:
    """Wall clock (epoch seconds) by which the remote run must end: the job's time limit minus a margin for
    packing, downloading and releasing the runtime. BENCHOLAP_JOB_STARTED / BENCHOLAP_JOB_MINUTES come from the
    workflow; without them (manual use) six hours from now."""
    started = float(os.environ.get("BENCHOLAP_JOB_STARTED") or time.time())
    minutes = float(os.environ.get("BENCHOLAP_JOB_MINUTES") or 360)
    return started + (minutes - 20) * 60


def run_request(request_file: Path, output: Path, profile: dict, poll_seconds: int = 60) -> Path | None:
    """Run the request on a fresh Colab runtime; returns the downloaded run directory."""
    remote = remote_of(profile)
    if remote is None:
        raise ValueError(f"profile {profile['name']} does not run on Colab")
    if os.environ.get("GITHUB_ACTIONS") == "true" and not os.environ.get("COLAB_ADC_JSON"):
        raise RuntimeError("the repository secret COLAB_ADC_JSON is not set, so no Colab runtime can be allocated; "
                           "see docs/how-to.md, \"Running on Google Colab\"")
    deadline = _deadline()
    work = Path(tempfile.mkdtemp(prefix="bencholap-colab-"))
    # 1. builds need docker, so they happen on this machine and the VM pulls the images from the cache. In the
    # workflow they run in an earlier step without the Colab credential (`bencholap colab prepare`), so code under
    # test never runs next to it; this step only reads their result. Locally, without a prepared file, build here.
    sources = _source_targets(request_file)
    prepared = os.environ.get("BENCHOLAP_COLAB_RESOLVED")
    if prepared:
        resolved = json.loads(Path(prepared).read_text())
        missing = [s for s in sources if s not in resolved]
        if missing:
            raise RuntimeError(f"targets not prepared by `bencholap colab prepare`: {', '.join(missing)}")
    elif sources and os.environ.get("COLAB_ADC_JSON"):
        raise RuntimeError("source targets must be built before the Colab credential is present: run "
                           "`bencholap colab prepare` in a step without COLAB_ADC_JSON and set BENCHOLAP_COLAB_RESOLVED")
    else:
        resolved = prepare(request_file)
    (work / "resolved.json").write_text(json.dumps(resolved, default=str))

    creds = None
    if os.environ.get("COLAB_ADC_JSON"):
        creds = work / "adc.json"
        creds.touch(mode=0o600)
        creds.write_text(os.environ["COLAB_ADC_JSON"])
    session = "bencholap-" + re.sub(r"[^A-Za-z0-9-]", "-",
                                    f"{os.environ.get('GITHUB_RUN_ID', int(time.time()))}-"
                                    f"{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}")
    colab = Colab(session, creds)
    try:
        bundle = work / "bundle.tar.gz"
        _bundle(bundle)
        log.info("allocating Colab runtime %s (%s)", session, remote)
        colab.new(remote, wait_until=min(time.time() + WAIT_MINUTES * 60, deadline - MIN_RUN_MINUTES * 60))
        colab.upload(bundle, f"{ROOT}/bundle.tar.gz")
        colab.upload(request_file, f"{ROOT}/request.json")
        colab.upload(work / "resolved.json", f"{ROOT}/resolved.json")

        env = {
            "BENCHOLAP_RUNTIME": "process",
            "BENCHOLAP_ON_REMOTE": "1",   # `request run` runs here instead of dispatching again
            "BENCHOLAP_RESOLVED": "$UP/resolved.json",   # source targets resolved on the GitHub runner
            "BENCHOLAP_HOME": REMOTE_HOME,
            "BENCHOLAP_MACHINE_LABEL": f"colab:{profile['name']}",
            "BENCHOLAP_REGISTRY_MIRROR": os.environ.get("BENCHOLAP_REGISTRY_MIRROR", "mirror.gcr.io"),
            "BENCHOLAP_IMAGE_CACHE": os.environ.get("BENCHOLAP_IMAGE_CACHE", ""),
            "GITHUB_REPOSITORY": os.environ.get("GITHUB_REPOSITORY", ""),
        }
        # values are fixed strings or names from reviewed profiles; double quotes keep $UP expanding
        exports = "".join(f"export {k}={json.dumps(v)}\n" for k, v in env.items())
        setup = (
            "set -euo pipefail\n"
            f"rm -rf {REMOTE_DIR} && mkdir -p {REMOTE_DIR} \"$UP/run\"\n"
            f"tar -xzf \"$UP/bundle.tar.gz\" -C {REMOTE_DIR}\n"
            "command -v uv >/dev/null || pip install -q uv\n"
            f"cd {REMOTE_DIR} && uv sync -q\n"
            "nproc; free -g | head -2; grep -m1 'model name' /proc/cpuinfo\n"
        )
        out = colab.python(_bash(setup), timeout=900)
        log.info("runtime setup:\n%s", out.strip())
        if _rc(out) != 0:
            raise RuntimeError("setting up the Colab runtime failed")

        # the run itself, detached from the kernel call: the job polls its log
        budget = int(deadline - time.time())
        if budget < 600:
            raise RuntimeError(f"only {budget} s left in the job for the run")
        start = (f"{exports}cd {REMOTE_DIR}\n"
                 "setsid nohup bash -c 'timeout " + str(budget) + " uv run bencholap request run "
                 "\"$UP/request.json\" -o \"$UP/run/results\" > \"$UP/run/run.log\" 2>&1; "
                 "echo $? > \"$UP/run/exit\"' >/dev/null 2>&1 &\n")
        if _rc(colab.python(_bash(start), timeout=120)) != 0:
            raise RuntimeError("starting the run on Colab failed")

        # A saturated VM (the hierarchy benchmark runs thousands of threads) answers slowly but keeps going; one that
        # stopped answering, or whose run log stopped growing, is given up so it does not spend units until the job
        # deadline. The logs are then fetched through the Jupyter contents API, which needs no new process on the VM.
        offset, rc = 0, None
        last_answer = last_growth = time.time()
        poll = ("import os\n"
                f"p='{ROOT}/run/run.log'; o={{offset}}\n"
                "d=open(p,'rb').read() if os.path.exists(p) else b''\n"
                "print(d[o:o+200000].decode('utf-8','replace'), end='')\n"
                f"print('\\n{MARK} offset=%d' % min(len(d), o+200000))\n"
                f"e='{ROOT}/run/exit'\n"
                f"print('{MARK} exit=' + (open(e).read().strip() if os.path.exists(e) else ''))\n")
        while time.time() < deadline + 120:
            time.sleep(poll_seconds)
            try:
                out = colab.python(poll.replace("{offset}", str(offset)), timeout=120)
            except (RuntimeError, subprocess.TimeoutExpired) as e:   # a lost connection is retried
                log.warning("polling the Colab run failed: %s", str(e)[:300])
                if time.time() - last_answer > STALL_NO_ANSWER:
                    log.error("the Colab runtime has not answered for %d min; giving up", STALL_NO_ANSWER // 60)
                    break
                continue
            last_answer = time.time()
            text, _, tail = out.rpartition(f"\n{MARK} offset=")
            if text.strip():
                print(text.rstrip("\n"), flush=True)
            m = re.match(r"(\d+)", tail)
            if m and int(m.group(1)) > offset:
                offset, last_growth = int(m.group(1)), time.time()
            elif time.time() - last_growth > STALL_NO_PROGRESS:
                log.error("the run log has not grown for %d min; giving up", STALL_NO_PROGRESS // 60)
                break
            m = re.search(rf"{MARK} exit=(-?\d+)", out)
            if m:
                rc = int(m.group(1))
                break
        log.info("Colab run finished with exit code %s", rc)

        pack = ("set -e\ncd \"$UP/run\"\ntouch run.log\nmkdir -p results\n"
                f"mkdir -p logs && cp {REMOTE_HOME}/engines/*/*.log logs/ 2>/dev/null || true\n"
                f"cp {REMOTE_HOME}/procs/*.log logs/ 2>/dev/null || true\n"
                "tar -czf \"$UP/out.tar.gz\" results logs run.log\n")
        try:
            packed = _rc(colab.python(_bash(pack), timeout=600)) == 0
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            log.warning("packing the results on Colab failed: %s", str(e)[:300])
            packed = False
        if not packed:   # at least the logs, without starting anything on the VM
            logs = output.parent / "colab-logs"
            logs.mkdir(parents=True, exist_ok=True)
            for remote_log in ("run/run.log", "bencholap-home/procs/bencholap-trino.log",
                               "bencholap-home/procs/storage.log", "bencholap-home/procs/catalog.log"):
                try:
                    colab.download(f"{ROOT}/{remote_log}", logs / Path(remote_log).name)
                except (RuntimeError, subprocess.TimeoutExpired) as e:
                    log.warning("downloading %s failed: %s", remote_log, str(e)[:200])
        if packed:
            colab.download(f"{ROOT}/out.tar.gz", work / "out.tar.gz")
            output.mkdir(parents=True, exist_ok=True)
            with tarfile.open(work / "out.tar.gz") as tar:
                tar.extractall(work / "out", filter="data")
            for d in (work / "out" / "results").iterdir() if (work / "out" / "results").exists() else []:
                shutil.move(str(d), output / d.name)
            logs = output.parent / "colab-logs"
            shutil.rmtree(logs, ignore_errors=True)
            shutil.move(str(work / "out" / "logs"), logs)
            shutil.copy(work / "out" / "run.log", logs / "run.log")
        if rc != 0:
            raise RuntimeError(f"the benchmark failed on Colab (exit {rc}); see the run log above")
        runs = sorted((d for d in output.iterdir() if (d / "result.json").exists()),
                      key=lambda d: d.stat().st_mtime)
        return runs[-1] if runs else None
    finally:
        colab.stop()
        shutil.rmtree(work, ignore_errors=True)
