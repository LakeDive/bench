"""Harness-side external cgroup v2 CPU meter.

Reads cgroup v2 `cpu.stat` (`usage_usec`), limits, `memory.events` (`oom_kill`), and process
identity (`boot_id`, `pid`, `start_time`, `cgroup`) across every container, process, or remote
server declared by a running engine (`running.cpu_targets()`).

Reads happen strictly before and after a query (or load level) — never in between.
Unknown or invalid readings never become 0.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .engines import _cpumeter
from .util import log, run

DEFAULT_IDLE_WINDOW_S = 1.0
REMOTE_TIMEOUT_S = 5.0


def enabled() -> bool:
    """Can be disabled with LDBENCH_CPU_METER=0 (e.g. for measuring overhead)."""
    return os.environ.get("LDBENCH_CPU_METER", "1").strip().lower() not in ("0", "false", "no", "off")


def idle_window_s() -> float:
    raw = os.environ.get("LDBENCH_IDLE_CPU_S", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return DEFAULT_IDLE_WINDOW_S


def _self_cgroup() -> str | None:
    try:
        return _cpumeter.parse_proc_cgroup(Path("/proc/self/cgroup").read_text(encoding="utf-8"))
    except (OSError, _cpumeter.MeterError):
        return None


def _read_docker_containers(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read all Docker container targets in one `docker inspect` call, then read cgroup v2 directly."""
    names = [t["docker"] for t in targets]
    res = run(["docker", "inspect", "-f", "{{.Id}} {{.State.Running}} {{.State.Pid}}", *names],
              capture=True, check=False)
    if res.returncode != 0:
        err = (res.stderr or "docker inspect failed").strip()[:200]
        return [{"ok": False, "role": t.get("role", "engine"), "name": t.get("name", t["docker"]), "error": err}
                for t in targets]
    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
    if len(lines) != len(targets):
        return [{"ok": False, "role": t.get("role", "engine"), "name": t.get("name", t["docker"]),
                 "error": "docker inspect returned unexpected number of containers"} for t in targets]
    out: list[dict[str, Any]] = []
    for t, line in zip(targets, lines):
        role = str(t.get("role", "engine"))
        label = str(t.get("name", t["docker"]))
        parts = line.split()
        if len(parts) != 3:
            out.append({"ok": False, "role": role, "name": label, "error": f"unexpected docker inspect: {line[:80]}"})
            continue
        cid, running_s, pid_s = parts
        if running_s != "true" or not pid_s.isdigit() or int(pid_s) <= 0:
            out.append({"ok": False, "role": role, "name": label, "error": f"container {label} is not running"})
            continue
        sample = _cpumeter.read_pid_sample(int(pid_s), role=role, name=label)
        if sample.get("ok"):
            sample["identity"]["container_id"] = cid
        out.append(sample)
    return out


def _read_kubernetes_pod(target: dict[str, Any]) -> dict[str, Any]:
    """Read cgroup v2 counters inside a Kubernetes pod via one `kubectl exec`."""
    role = str(target.get("role", "engine"))
    label = str(target.get("name", target.get("pod", "pod")))
    kube_obj = target.get("kube")
    pod = target.get("pod")
    container = target.get("container")
    if not kube_obj or not pod:
        return {"ok": False, "role": role, "name": label, "error": "missing kube pod target"}
    cmd = ["exec", pod]
    if container:
        cmd += ["-c", container]
    script = (
        "cat /proc/sys/kernel/random/boot_id; echo ---; "
        "cat /proc/1/stat; echo ---; "
        "cat /proc/1/cgroup; echo ---; "
        "cat /sys/fs/cgroup/cpu.stat; echo ---; "
        "cat /sys/fs/cgroup/cpu.max; echo ---; "
        "cat /sys/fs/cgroup/memory.max; echo ---; "
        "cat /sys/fs/cgroup/memory.events"
    )
    cmd += ["--", "sh", "-c", script]
    try:
        out = kube_obj.kubectl(cmd, check=True)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "role": role, "name": label, "error": f"kubectl exec failed: {str(e)[:180]}"}
    sections = out.split("\n---\n")
    if len(sections) != 7:
        return {"ok": False, "role": role, "name": label, "error": "incomplete cgroup v2 read from pod"}
    try:
        boot_id = sections[0].strip()
        if not boot_id:
            raise _cpumeter.MeterError("empty boot_id")
        _, sep, after = sections[1].rpartition(")")
        fields = after.split() if sep else []
        if len(fields) < 20 or not fields[19].isdigit():
            raise _cpumeter.MeterError("malformed /proc/1/stat")
        start_time = int(fields[19])
        if not any(ln.startswith("0::") for ln in sections[2].splitlines()):
            raise _cpumeter.MeterError("no cgroup v2 entry (0::) in /proc/1/cgroup")
        cpu_stat = _cpumeter.parse_cpu_stat(sections[3])
        cpu_max = _cpumeter.parse_cpu_max(sections[4])
        memory_max = _cpumeter.parse_memory_max(sections[5])
        mem_events = _cpumeter.parse_memory_events(sections[6])
        return {
            "ok": True,
            "role": role,
            "name": label,
            "identity": {"boot_id": boot_id, "pid": 1, "start_time": start_time, "pod": pod,
                         "container": container or ""},
            "usage_usec": cpu_stat["usage_usec"],
            "cpu_max": cpu_max,
            "memory_max": memory_max,
            "oom_kill": mem_events["oom_kill"],
            "oom_group_kill": mem_events.get("oom_group_kill", 0),
        }
    except _cpumeter.MeterError as e:
        return {"ok": False, "role": role, "name": label, "error": str(e)}


def _read_single(target: dict[str, Any], self_cg: str | None) -> dict[str, Any]:
    role = str(target.get("role", "engine"))
    label = str(target.get("name", role))
    if "sample" in target and callable(target["sample"]):
        try:
            return target["sample"]()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "role": role, "name": label, "error": f"{type(e).__name__}: {e}"}
    if "pid" in target:
        pid = target["pid"]
        if callable(pid):
            pid = pid()
        if pid is None:
            return {"ok": False, "role": role, "name": label, "error": "engine process is not running"}
        return _cpumeter.read_pid_sample(int(pid), role=role, name=label, forbid_cgroup=self_cg)
    if "cgroup" in target:
        return _cpumeter.read_cgroup_sample(str(target["cgroup"]), role=role, name=label,
                                            identity=target.get("identity"), forbid_cgroup=self_cg)
    if "service" in target:
        srv = target["service"]
        try:
            sample = srv.cpu_sample()
            sample.setdefault("role", role)
            sample.setdefault("name", label)
            return sample
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "role": role, "name": label, "error": f"remote service unreachable: {type(e).__name__}"}
    if "meter" in target:
        addr = target["meter"]
        token = target["token"]
        try:
            sample = _cpumeter.query_remote_meter(addr, token, timeout=REMOTE_TIMEOUT_S)
            sample.setdefault("role", role)
            sample.setdefault("name", label)
            return sample
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "role": role, "name": label, "error": f"CPU meter unreachable: {type(e).__name__}"}
    if "pod" in target:
        return _read_kubernetes_pod(target)
    return {"ok": False, "role": role, "name": label, "error": "unsupported CPU meter target"}


def render_meter_bundle(workdir: Path) -> bytes:
    """Write `cpu-meter/_cpumeter.py` and `cpu-meter/cpu-meter.json` (0600, random token) into `workdir`.
    Returns the 32-byte token. Call `cleanup_meter_secret(workdir)` after deploy scripts finish."""
    token = secrets.token_bytes(32)
    folder = workdir / "cpu-meter"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, mode=0o700)
    shutil.copyfile(Path(_cpumeter.__file__), folder / "_cpumeter.py")
    fd = os.open(folder / "cpu-meter.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(fd, "w", encoding="utf-8") as f:
        json.dump({"token": token.hex()}, f)
    return token


def cleanup_meter_secret(workdir: Path) -> None:
    (workdir / "cpu-meter" / "cpu-meter.json").unlink(missing_ok=True)


def parse_meter_file(path: Path, token: bytes) -> list[dict[str, Any]]:
    """Parse `$LDBENCH_CONFIG_DIR/cpu-meters` written by a command cluster's deploy/restart script.

    Accepts either JSON (`[{"role": "coordinator", "name": "trino-coord", "url": "tcp://10.0.0.2:19100"}]`)
    or plain lines (`<role> <name> <host:port>`).
    """
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    entries: list[dict[str, Any]] = []
    if text.startswith("["):
        raw = json.loads(text)
        for item in raw:
            host, port = _parse_host_port(item.get("url") or item.get("address") or "")
            entries.append({"role": str(item.get("role") or "engine"),
                            "name": str(item.get("name") or item.get("role") or "engine"),
                            "meter": (host, port), "token": token})
    else:
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) == 2:
                role, addr = parts
                name = role
            elif len(parts) >= 3:
                role, name, addr = parts[0], parts[1], parts[2]
            else:
                raise ValueError(f"invalid cpu-meters line: {line!r}")
            host, port = _parse_host_port(addr)
            entries.append({"role": role, "name": name, "meter": (host, port), "token": token})
    # Disambiguate duplicate names (e.g. multiple `worker <host:port>` lines) so every target is unique
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["name"]] = counts.get(entry["name"], 0) + 1
    seen: dict[str, int] = {}
    for entry in entries:
        base = entry["name"]
        if counts[base] > 1:
            seen[base] = seen.get(base, 0) + 1
            entry["name"] = f"{base}-{seen[base]}"
    return entries


def command_meters(workdir: Path, token: bytes, sidecar: bool = False) -> tuple[list[dict[str, Any]], str | None]:
    """The CPU meters that the scripts of a command cluster started, and why there are none. `sidecar`: something runs
    beside the engine (OPA). Without a meter of its own the CPU of the engine would look lower than it is."""
    meters = parse_meter_file(workdir / "cpu-meters", token)
    if not meters:
        return [], "command cluster did not write $LDBENCH_CONFIG_DIR/cpu-meters"
    if sidecar and not any(m["role"] == "sidecar" for m in meters):
        return [], "$LDBENCH_CONFIG_DIR/cpu-meters has no line with the role sidecar for OPA"
    return meters, None


def _parse_host_port(addr: str) -> tuple[str, int]:
    u = urlsplit(addr if "://" in addr else f"tcp://{addr}")
    if not u.hostname or not u.port:
        raise ValueError(f"CPU meter address must be host:port, not {addr!r}")
    return u.hostname, int(u.port)


class CpuMeter:
    """Measures external cgroup v2 CPU time across all declared targets of a running engine."""

    def __init__(self, target_provider, *, reason: str | None = None):
        """`target_provider`: callable returning the current list of target dicts (or a static list)."""
        self._provider = target_provider if callable(target_provider) else (lambda: list(target_provider))
        self.reason = reason
        self._self_cg = _self_cgroup()

    def sample(self) -> list[dict[str, Any]]:
        targets = self._provider()
        if not targets:
            return [{"ok": False, "role": "engine", "name": "engine",
                     "error": self.reason or "no CPU meter targets declared"}]
        docker_targets = [t for t in targets if "docker" in t]
        other_targets = [t for t in targets if "docker" not in t]
        results: list[dict[str, Any]] = []
        if docker_targets:
            results.extend(_read_docker_containers(docker_targets))
        if len(other_targets) == 1:
            results.append(_read_single(other_targets[0], self._self_cg))
        elif other_targets:
            with ThreadPoolExecutor(max_workers=min(len(other_targets), 16)) as pool:
                results.extend(pool.map(lambda t: _read_single(t, self._self_cg), other_targets))
        return results

    def diff(self, before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, Any]:
        return _cpumeter.diff_samples(before, after)

    def measure_idle(self, window_s: float | None = None) -> dict[str, Any]:
        """Measure idle CPU rate once and inspect what targets are being counted. Never subtracted."""
        before = self.sample()
        if not before or not all(s.get("ok") for s in before):
            bad = next((s for s in before if not s.get("ok")), {})
            return {
                "measured": False,
                "targets": [],
                "reason": bad.get("error") or self.reason or "CPU meter unavailable",
            }
        w = idle_window_s() if window_s is None else window_s
        t0 = time.monotonic()
        if w > 0:
            time.sleep(w)
        after = self.sample()
        elapsed = max(time.monotonic() - t0, 1e-6)
        diff = self.diff(before, after)
        counted = [
            {
                "name": s["name"],
                "role": s["role"],
                "pod": bool(s.get("pod")),
                **({"cpu_max": s["cpu_max"]} if s.get("cpu_max") is not None else {}),
                **({"memory_max": s["memory_max"]} if s.get("memory_max") is not None else {}),
            }
            for s in before
        ]
        if not diff["ok"]:
            return {
                "measured": False,
                "targets": counted,
                "reason": diff["reason"],
            }
        info: dict[str, Any] = {
            "measured": True,
            "targets": counted,
            "idle_window_s": round(elapsed, 3),
        }
        if w > 0:
            info["idle_cpu_ms_per_s"] = round(diff["engine_cpu_ms"] / elapsed, 3)
            info["idle_by_role_ms_per_s"] = {
                role: round(ms / elapsed, 3) for role, ms in diff["by_role"].items()
            }
        return info


def from_engine(running) -> tuple[CpuMeter | None, dict[str, Any]]:
    """Build a CpuMeter from a `RunningEngine` and measure its idle CPU once.

    Returns `(meter_or_none, metadata_dict)` for `configuration["cpu_meter"]`.
    """
    if not enabled():
        return None, {"measured": False, "targets": [], "reason": "disabled by LDBENCH_CPU_METER=0"}
    hook = getattr(running, "cpu_targets", None)
    if not callable(hook):
        return None, {"measured": False, "targets": [],
                      "reason": "engine did not declare control groups or processes"}
    try:
        initial = hook()
    except Exception as e:  # noqa: BLE001
        log.warning("cpu_targets() failed: %s", e)
        return None, {"measured": False, "targets": [], "reason": f"cpu_targets() failed: {type(e).__name__}"}
    if not initial:
        reason = getattr(running, "cpu_meter_reason", None) or "no cgroup v2 targets available for this cluster"
        return None, {"measured": False, "targets": [], "reason": reason}
    meter = CpuMeter(hook)
    meta = meter.measure_idle()
    if not meta["measured"]:
        log.info("external CPU meter not active: %s", meta["reason"])
        return None, meta
    return meter, meta
