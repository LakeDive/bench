"""External cgroup v2 CPU meter and read-only server.

Measures CPU time from outside an engine using cgroup v2 `cpu.stat` (`usage_usec`), plus
kernel-enforced limits (`cpu.max`, `memory.max`), memory kill counters (`memory.events`),
and process identity (`boot_id`, `pid`, `start_time`, `cgroup`).

Only imports the Python standard library so it can run on engine servers that have an older
Python than the harness:

    python3 -I -S cpu-meter/_cpumeter.py ADDRESS PORT --token-file cpu-meter/cpu-meter.json --match REGEX
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_ROOT = Path("/proc")
NONCE = PROOF = 32
HANDSHAKE_S = 5.0
STRANGERS = 16
MAX_LINE = 65536

_INT_RE = re.compile(r"\d+")
_POS_INT_RE = re.compile(r"[1-9]\d*")
# Strict Kubernetes pod cgroup step matchers for both cgroup drivers:
# - cgroupfs: /kubepods/burstable/pod<uid>/<container> or /kubepods/pod<uid>/<container>
# - systemd:  /kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod<uid>.slice/<container>.scope
_KUBE_CGROUPFS_POD = re.compile(r"^pod[0-9a-fA-F_-]{8,}$")
_KUBE_SYSTEMD_POD = re.compile(r"^kubepods(?:-[a-z]+)?-pod[0-9a-fA-F_-]{8,}\.slice$")


class MeterError(ValueError):
    """Any unreadable, missing, malformed, or unsafe cgroup / process state."""


# ---------------------------------------------------------------- cgroup path validation
def _check_rel_path(rel_path: str) -> list[str]:
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
        raise MeterError("empty or invalid cgroup path")
    parts = [p for p in rel_path.split("/") if p != ""]
    if not parts:
        raise MeterError("refusing root cgroup '/'")
    if any(p in (".", "..") for p in parts):
        raise MeterError(f"refusing unsafe cgroup path {rel_path!r}")
    return parts


def resolve_cgroup_path(rel_path: str, root: Path = CGROUP_ROOT) -> Path:
    """Resolve `rel_path` strictly inside `root`, refusing root itself, `..`, and escaping symlinks."""
    parts = _check_rel_path(rel_path)
    root_real = root.resolve()
    candidate = root_real.joinpath(*parts)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as e:
        raise MeterError(f"cgroup path does not exist or is unreadable: {rel_path} ({type(e).__name__})") from None
    if resolved == root_real or root_real not in resolved.parents:
        raise MeterError(f"cgroup path escapes cgroup root or is root: {rel_path!r}")
    if not resolved.is_dir():
        raise MeterError(f"cgroup path is not a directory: {rel_path!r}")
    return resolved


def parse_proc_cgroup(text: str) -> str:
    """Extract the cgroup v2 path (`0::...`) from `/proc/<pid>/cgroup`, refusing root and `..`."""
    if not text or not text.strip():
        raise MeterError("empty /proc/<pid>/cgroup")
    for line in text.splitlines():
        if line.startswith("0::"):
            rel = line[3:].strip()
            parts = _check_rel_path(rel)
            return "/" + "/".join(parts)
    raise MeterError("no cgroup v2 entry (0::) in /proc/<pid>/cgroup")


def pod_cgroup_of(rel_path: str) -> str | None:
    """If `rel_path` is a container inside a Kubernetes pod cgroup (cgroupfs or systemd driver),
    return the pod's relative cgroup path; otherwise None. Refuses root and `..`."""
    parts = _check_rel_path(rel_path)
    if len(parts) < 3:
        return None
    # Match only when the container is a child of a strict pod step inside kubepods / kubepods.slice
    for i in range(1, len(parts) - 1):
        step = parts[i]
        ancestors = parts[:i]
        if _KUBE_CGROUPFS_POD.fullmatch(step) and "kubepods" in ancestors:
            return "/" + "/".join(parts[: i + 1])
        if _KUBE_SYSTEMD_POD.fullmatch(step) and "kubepods.slice" in ancestors:
            return "/" + "/".join(parts[: i + 1])
    return None


# ---------------------------------------------------------------- strict kernel file parsers
def _parse_kv_ints(text: str, filename: str, required: tuple[str, ...]) -> dict[str, int]:
    if not text or not text.strip():
        raise MeterError(f"{filename} is empty")
    out: dict[str, int] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2:
            raise MeterError(f"unexpected line in {filename}: {line[:80]!r}")
        key, val = parts
        if not _INT_RE.fullmatch(val):
            raise MeterError(f"unexpected value for {key} in {filename}: {val[:40]!r}")
        out[key] = int(val)
    for key in required:
        if key not in out:
            raise MeterError(f"{filename} is missing {key}")
    return out


def parse_cpu_stat(text: str) -> dict[str, int]:
    return _parse_kv_ints(text, "cpu.stat", ("usage_usec",))


def parse_memory_events(text: str) -> dict[str, int]:
    return _parse_kv_ints(text, "memory.events", ("oom_kill",))


def parse_cpu_max(text: str) -> str:
    tokens = (text or "").strip().split()
    if len(tokens) != 2:
        raise MeterError(f"unexpected cpu.max: {(text or '').strip()[:60]!r}")
    quota, period = tokens
    if quota != "max" and not _POS_INT_RE.fullmatch(quota):
        raise MeterError(f"unexpected quota in cpu.max: {quota[:40]!r}")
    if not _POS_INT_RE.fullmatch(period):
        raise MeterError(f"unexpected period in cpu.max: {period[:40]!r}")
    return f"{quota} {period}"


def parse_memory_max(text: str) -> str:
    val = (text or "").strip()
    if not val:
        raise MeterError("memory.max is empty")
    if val != "max" and not _INT_RE.fullmatch(val):
        raise MeterError(f"unexpected memory.max: {val[:40]!r}")
    return val


def _read_text(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise MeterError(f"cannot read {label}: {e.strerror or type(e).__name__}") from None


def _read_optional_text(path: Path, label: str, *, required: bool) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if required:
            raise MeterError(f"cannot read {label}: No such file or directory") from None
        return None
    except OSError as e:
        raise MeterError(f"cannot read {label}: {e.strerror or type(e).__name__}") from None


def read_cgroup_counters(cgroup_dir: Path, *, require_limits: bool = False) -> dict[str, Any]:
    """Read and validate cgroup v2 CPU counters, limits, and memory.events.

    `cpu.stat` (`usage_usec`) is always required. For non-root cgroups (e.g. a systemd user scope
    where `cpu` or `memory` is not delegated in `cgroup.subtree_control`), missing `cpu.max`,
    `memory.max`, or `memory.events` are recorded as None; if present they are still strictly parsed,
    and any change between before/after (including None <-> value) fails closed. For cgroup-namespaced
    roots (`require_limits=True`), all limit and event files must exist so host root `/` is refused."""
    cpu_stat = parse_cpu_stat(_read_text(cgroup_dir / "cpu.stat", "cpu.stat"))
    cpu_max_raw = _read_optional_text(cgroup_dir / "cpu.max", "cpu.max", required=require_limits)
    mem_max_raw = _read_optional_text(cgroup_dir / "memory.max", "memory.max", required=require_limits)
    mem_ev_raw = _read_optional_text(cgroup_dir / "memory.events", "memory.events", required=require_limits)
    cpu_max = parse_cpu_max(cpu_max_raw) if cpu_max_raw is not None else None
    memory_max = parse_memory_max(mem_max_raw) if mem_max_raw is not None else None
    mem_events = parse_memory_events(mem_ev_raw) if mem_ev_raw is not None else None
    out: dict[str, Any] = {
        "usage_usec": cpu_stat["usage_usec"],
        "cpu_max": cpu_max,
        "memory_max": memory_max,
        "oom_kill": mem_events["oom_kill"] if mem_events is not None else None,
        "oom_group_kill": mem_events.get("oom_group_kill", 0) if mem_events is not None else None,
    }
    for extra in ("user_usec", "system_usec", "nr_throttled", "throttled_usec"):
        if extra in cpu_stat:
            out[extra] = cpu_stat[extra]
    return out


# ---------------------------------------------------------------- process identity & sampling
def read_boot_id(proc_root: Path = PROC_ROOT) -> str:
    val = _read_text(proc_root / "sys" / "kernel" / "random" / "boot_id", "boot_id").strip()
    if not val:
        raise MeterError("boot_id is empty")
    return val


def read_pid_start_time(pid: int, proc_root: Path = PROC_ROOT) -> int:
    text = _read_text(proc_root / str(pid) / "stat", f"/proc/{pid}/stat")
    _, sep, after = text.rpartition(")")
    if not sep:
        raise MeterError(f"malformed /proc/{pid}/stat")
    fields = after.split()
    if len(fields) < 20 or not _INT_RE.fullmatch(fields[19]):
        raise MeterError(f"missing start_time in /proc/{pid}/stat")
    return int(fields[19])


def read_pid_ppid(pid: int, proc_root: Path = PROC_ROOT) -> int | None:
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
        _, sep, after = text.rpartition(")")
        if not sep:
            return None
        fields = after.split()
        return int(fields[1]) if len(fields) >= 2 and _INT_RE.fullmatch(fields[1]) else None
    except (OSError, ValueError):
        return None


def _forbids(cgroup: str, forbid_cgroup: str | None) -> bool:
    """True when `cgroup` is the harness's own cgroup or an ancestor containing it."""
    if not forbid_cgroup:
        return False
    return cgroup == forbid_cgroup or forbid_cgroup.startswith(cgroup.rstrip("/") + "/")


def read_pid_sample(
    pid: int,
    *,
    role: str = "engine",
    name: str = "",
    cgroup_root: Path = CGROUP_ROOT,
    proc_root: Path = PROC_ROOT,
    include_pod: bool = True,
    forbid_cgroup: str | None = None,
    allow_namespace_root: bool = False,
) -> dict[str, Any]:
    """Read one monotonic cgroup v2 sample for `pid` (and its Kubernetes pod cgroup if present).
    `allow_namespace_root`: inside a cgroup-namespaced container, `/proc/<pid>/cgroup` is `0::/`
    and `cgroup_root` IS the container's own cgroup (which has `cpu.max` and `memory.max`, unlike
    the host root cgroup). Never raises; returns `{ok: False, error: ...}` on any failure."""
    label = name or role
    try:
        if not isinstance(pid, int) or pid <= 0:
            raise MeterError(f"invalid pid {pid!r}")
        boot_id = read_boot_id(proc_root)
        start_time = read_pid_start_time(pid, proc_root)
        raw_cg = _read_text(proc_root / str(pid) / "cgroup", f"/proc/{pid}/cgroup")
        is_ns_root = (allow_namespace_root and any(ln.strip() == "0::/" for ln in raw_cg.splitlines())
                      and (cgroup_root / "cpu.max").is_file() and (cgroup_root / "memory.max").is_file()
                      and (cgroup_root / "memory.events").is_file())
        if is_ns_root:
            cgroup = "/"
            cg_dir = cgroup_root.resolve()
        else:
            cgroup = parse_proc_cgroup(raw_cg)
            if _forbids(cgroup, forbid_cgroup):
                raise MeterError("engine shares a cgroup with ldbench (dedicated cgroup v2 required)")
            cg_dir = resolve_cgroup_path(cgroup, cgroup_root)
        counters = read_cgroup_counters(cg_dir, require_limits=is_ns_root)
        sample: dict[str, Any] = {
            "ok": True,
            "role": role,
            "name": label,
            "identity": {
                "boot_id": boot_id,
                "pid": pid,
                "start_time": start_time,
                "cgroup": cgroup,
            },
            **counters,
        }
        if include_pod and not is_ns_root and (pod_cg := pod_cgroup_of(cgroup)):
            pod_dir = resolve_cgroup_path(pod_cg, cgroup_root)
            pod_counters = read_cgroup_counters(pod_dir)
            sample["pod"] = {"cgroup": pod_cg, **pod_counters}
        return sample
    except MeterError as e:
        return {"ok": False, "role": role, "name": label, "error": str(e)}


def read_cgroup_sample(
    cgroup: str,
    *,
    role: str = "engine",
    name: str = "",
    identity: dict[str, Any] | None = None,
    cgroup_root: Path = CGROUP_ROOT,
    proc_root: Path = PROC_ROOT,
    include_pod: bool = True,
    forbid_cgroup: str | None = None,
) -> dict[str, Any]:
    """Read a sample directly from a known cgroup path (e.g. a plugin-declared cgroup)."""
    label = name or role
    try:
        parts = _check_rel_path(cgroup)
        norm = "/" + "/".join(parts)
        if _forbids(norm, forbid_cgroup):
            raise MeterError("engine shares a cgroup with ldbench (dedicated cgroup v2 required)")
        boot_id = read_boot_id(proc_root)
        cg_dir = resolve_cgroup_path(norm, cgroup_root)
        counters = read_cgroup_counters(cg_dir)
        ident = {"boot_id": boot_id, "cgroup": norm, **(identity or {})}
        sample: dict[str, Any] = {
            "ok": True,
            "role": role,
            "name": label,
            "identity": ident,
            **counters,
        }
        if include_pod and (pod_cg := pod_cgroup_of(norm)):
            pod_dir = resolve_cgroup_path(pod_cg, cgroup_root)
            pod_counters = read_cgroup_counters(pod_dir)
            sample["pod"] = {"cgroup": pod_cg, **pod_counters}
        return sample
    except MeterError as e:
        return {"ok": False, "role": role, "name": label, "error": str(e)}


def find_engine_pid(
    pattern: str,
    *,
    proc_root: Path = PROC_ROOT,
    exclude_pids: set[int] | None = None,
) -> int:
    """Find the single engine process matching regex `pattern` on its `/proc/<pid>/cmdline`.
    Refuses 0 matches and refuses >1 unrelated matches (or matches in different cgroups)."""
    regex = re.compile(pattern)
    excluded = set(exclude_pids or ()) | {os.getpid()}
    matches: list[tuple[int, str]] = []
    try:
        entries = list(proc_root.iterdir())
    except OSError as e:
        raise MeterError(f"cannot scan {proc_root}: {e.strerror or type(e).__name__}") from None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in excluded:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
        if not regex.search(cmdline):
            continue
        try:
            cg = parse_proc_cgroup((entry / "cgroup").read_text(encoding="utf-8"))
        except (OSError, MeterError) as e:
            raise MeterError(f"matched pid {pid} has unusable cgroup: {e}") from None
        matches.append((pid, cg))
    if not matches:
        raise MeterError("no engine process found")
    cgroups = {cg for _, cg in matches}
    if len(cgroups) > 1:
        raise MeterError(f"multiple engine processes found across {len(cgroups)} cgroups")
    if len(matches) == 1:
        return matches[0][0]
    # Several matching PIDs in the same cgroup: allow only a single parent->child wrapper chain
    pids = {pid for pid, _ in matches}
    roots = [pid for pid in pids if read_pid_ppid(pid, proc_root) not in pids]
    if len(roots) > 1:
        raise MeterError(f"multiple engine processes found ({len(matches)} processes)")
    # Pick the deepest child in the single chain (the actual engine, not a launcher wrapper)
    leaves = [pid for pid in pids if not any(read_pid_ppid(other, proc_root) == pid for other in pids)]
    if len(leaves) != 1:
        raise MeterError(f"multiple engine processes found ({len(matches)} processes)")
    return leaves[0]


# ---------------------------------------------------------------- delta & fail-closed validation
def _check_counter_pair(label: str, before: dict[str, Any], after: dict[str, Any]) -> tuple[float | None, str | None]:
    if before.get("cpu_max") != after.get("cpu_max"):
        return None, f"{label}: cpu.max changed ({before.get('cpu_max')!r} -> {after.get('cpu_max')!r})"
    if before.get("memory_max") != after.get("memory_max"):
        return None, f"{label}: memory.max changed ({before.get('memory_max')!r} -> {after.get('memory_max')!r})"
    for key in ("oom_kill", "oom_group_kill"):
        b_oom, a_oom = before.get(key, 0), after.get(key, 0)
        if b_oom is None and a_oom is None:
            continue
        if b_oom is None or a_oom is None:
            return None, f"{label}: {key} visibility changed ({b_oom!r} -> {a_oom!r})"
        if not isinstance(b_oom, int) or not isinstance(a_oom, int) or a_oom < b_oom:
            return None, f"{label}: invalid {key} counter"
        if a_oom > b_oom:
            return None, f"{label}: memory kill ({key} increased from {b_oom} to {a_oom})"
    b_u, a_u = before.get("usage_usec"), after.get("usage_usec")
    if not isinstance(b_u, int) or not isinstance(a_u, int) or b_u < 0 or a_u < 0:
        return None, f"{label}: invalid usage_usec counter"
    if a_u < b_u:
        return None, f"{label}: CPU counter went backwards ({b_u} -> {a_u})"
    return (a_u - b_u) / 1000.0, None


def diff_samples(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare before/after snapshots across all engine targets.

    Fail-closed: one silent server, a restart, an identity mismatch, a limit change, an OOM kill,
    or a missing/unreadable file makes the whole measurement invalid with an explicit `reason`.
    Never returns 0 for an unknown or invalid measurement."""
    if not before or not after:
        return {"ok": False, "reason": "no CPU meter samples"}
    by_b = {s.get("name", f"#{i}"): s for i, s in enumerate(before)}
    by_a = {s.get("name", f"#{i}"): s for i, s in enumerate(after)}
    if len(by_b) != len(before) or len(by_a) != len(after):
        return {"ok": False, "reason": "duplicate CPU meter target names"}
    if set(by_b) != set(by_a):
        return {"ok": False, "reason": "CPU meter targets changed between before and after"}

    total_ms = 0.0
    by_role: dict[str, float] = {}
    targets: list[dict[str, Any]] = []
    for name, b in by_b.items():
        a = by_a[name]
        if not b.get("ok"):
            return {"ok": False, "reason": f"{name}: {b.get('error') or 'unreadable before'}"}
        if not a.get("ok"):
            return {"ok": False, "reason": f"{name}: {a.get('error') or 'unreadable after'}"}
        if b.get("identity") != a.get("identity"):
            return {"ok": False, "reason": f"{name}: engine restarted or process identity changed"}
        delta_ms, err = _check_counter_pair(name, b, a)
        if err is not None or delta_ms is None:
            return {"ok": False, "reason": err or f"{name}: invalid counter"}

        role = str(a.get("role") or "engine")
        b_pod, a_pod = b.get("pod"), a.get("pod")
        if bool(b_pod) != bool(a_pod):
            return {"ok": False, "reason": f"{name}: pod cgroup visibility changed"}
        if b_pod and a_pod:
            if b_pod.get("cgroup") != a_pod.get("cgroup"):
                return {"ok": False, "reason": f"{name}: pod cgroup changed"}
            pod_delta_ms, pod_err = _check_counter_pair(f"{name} pod", b_pod, a_pod)
            if pod_err is not None or pod_delta_ms is None:
                return {"ok": False, "reason": pod_err or f"{name}: invalid pod counter"}
            # Pod cgroup is the parent of the container cgroup; allow <= 1 ms kernel accounting race
            if pod_delta_ms + 1.0 < delta_ms:
                return {"ok": False, "reason": f"{name}: pod CPU ({pod_delta_ms:.1f} ms) < container ({delta_ms:.1f} ms)"}
            sidecar_ms = max(0.0, pod_delta_ms - delta_ms)
            effective_ms = max(pod_delta_ms, delta_ms)
            total_ms += effective_ms
            by_role[role] = by_role.get(role, 0.0) + delta_ms
            if sidecar_ms > 0.0:
                by_role["sidecar"] = by_role.get("sidecar", 0.0) + sidecar_ms
            targets.append({
                "name": name,
                "role": role,
                "cpu_ms": round(effective_ms, 3),
                "engine_ms": round(delta_ms, 3),
                "sidecar_ms": round(sidecar_ms, 3),
            })
        else:
            total_ms += delta_ms
            by_role[role] = by_role.get(role, 0.0) + delta_ms
            targets.append({"name": name, "role": role, "cpu_ms": round(delta_ms, 3)})

    return {
        "ok": True,
        "engine_cpu_ms": round(total_ms, 3),
        "by_role": {k: round(v, 3) for k, v in by_role.items()},
        "targets": targets,
    }


# ---------------------------------------------------------------- authenticated read-only TCP service
def proof(token: bytes, who: bytes, theirs: bytes, ours: bytes) -> bytes:
    """Same challenge-response HMAC as `_child.proof`; token is never sent on the wire."""
    return hmac.digest(token, b"ldbench " + who + b"\0" + theirs + ours, "sha256")


def _receive(conn: socket.socket, size: int, deadline: float) -> bytes:
    data = b""
    while len(data) < size:
        conn.settimeout(max(deadline - time.monotonic(), 0.001))
        if not (piece := conn.recv(size - len(data))):
            raise ConnectionError("the other side closed the connection")
        data += piece
    return data


def query_remote_meter(address: tuple[str, int], token: bytes, timeout: float = 5.0) -> dict[str, Any]:
    """Client helper: authenticate to a standalone `_cpumeter.py` server and read one sample."""
    deadline = time.monotonic() + timeout
    with socket.create_connection(address, timeout) as conn:
        ours = secrets.token_bytes(NONCE)
        theirs = _receive(conn, NONCE, deadline)
        conn.sendall(ours + proof(token, b"client", theirs, ours))
        shown = _receive(conn, PROOF, deadline)
        if not hmac.compare_digest(shown, proof(token, b"service", ours, theirs)):
            raise ConnectionError("CPU meter server failed token verification")
        conn.settimeout(max(deadline - time.monotonic(), 0.1))
        conn.sendall(b'{"op": "sample"}\n')
        line = conn.makefile("rb", buffering=4096).readline(MAX_LINE)
        if not line:
            raise ConnectionError("CPU meter server closed without answering")
        return json.loads(line)


class MeterServer:
    """Read-only authenticated TCP server returning one cgroup v2 sample per request."""

    def __init__(
        self,
        token: bytes,
        *,
        match: str | None = None,
        pid: int | None = None,
        role: str = "engine",
        name: str = "engine",
        cgroup_root: Path = CGROUP_ROOT,
        proc_root: Path = PROC_ROOT,
    ):
        self.token = token
        self.match = match
        self.pid = pid
        self.role = role
        self.name = name
        self.cgroup_root = cgroup_root
        self.proc_root = proc_root
        self.strangers = threading.BoundedSemaphore(STRANGERS)

    def sample(self) -> dict[str, Any]:
        try:
            pid = self.pid if self.pid is not None else find_engine_pid(self.match or "", proc_root=self.proc_root)
        except MeterError as e:
            return {"ok": False, "role": self.role, "name": self.name, "error": str(e)}
        return read_pid_sample(
            pid,
            role=self.role,
            name=self.name,
            cgroup_root=self.cgroup_root,
            proc_root=self.proc_root,
        )

    def _knows_token(self, conn: socket.socket) -> bool:
        deadline, ours = time.monotonic() + HANDSHAKE_S, secrets.token_bytes(NONCE)
        conn.settimeout(HANDSHAKE_S)
        conn.sendall(ours)
        theirs = _receive(conn, NONCE, deadline)
        shown = _receive(conn, PROOF, deadline)
        if not hmac.compare_digest(shown, proof(self.token, b"client", ours, theirs)):
            return False
        conn.sendall(proof(self.token, b"service", theirs, ours))
        return True

    def serve(self, conn: socket.socket) -> None:
        with conn:
            try:
                known = self._knows_token(conn)
            except OSError:
                known = False
            finally:
                self.strangers.release()
            if not known:
                return
            try:
                conn.settimeout(HANDSHAKE_S)
                line = conn.makefile("rb", buffering=4096).readline(MAX_LINE)
                if not line:
                    return
                req = json.loads(line)
                if not isinstance(req, dict) or req.get("op") != "sample":
                    ans: dict[str, Any] = {"ok": False, "role": self.role, "name": self.name, "error": "unknown op"}
                else:
                    ans = self.sample()
                conn.sendall(json.dumps(ans).encode() + b"\n")
            except (OSError, ValueError):
                return

    def accept(self, server: socket.socket) -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                time.sleep(0.05)
                continue
            if self.strangers.acquire(blocking=False):
                threading.Thread(target=self.serve, args=(conn,), daemon=True).start()
            else:
                conn.close()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Read-only cgroup v2 CPU meter service")
    p.add_argument("address")
    p.add_argument("port", type=int)
    p.add_argument("--token-file", required=True, help="JSON file with {\"token\": \"<hex>\"}")
    p.add_argument("--match", default=None, help="Regex matching /proc/<pid>/cmdline of the engine")
    p.add_argument("--pid", type=int, default=None, help="Explicit engine PID to measure")
    p.add_argument("--role", default="engine")
    p.add_argument("--name", default="engine")
    p.add_argument("--every-address", action="store_true")
    args = p.parse_args(argv)
    if args.address in ("", "0", "0.0.0.0", "::", "*") and not args.every_address:
        sys.exit("ADDRESS must be on a private network (pass --every-address only inside a private container network)")
    if not args.match and args.pid is None:
        sys.exit("pass either --match or --pid")
    token = bytes.fromhex(json.loads(Path(args.token_file).read_text(encoding="utf-8"))["token"])
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    srv = MeterServer(token, match=args.match, pid=args.pid, role=args.role, name=args.name)
    family = socket.getaddrinfo(args.address, args.port, type=socket.SOCK_STREAM)[0][0]
    with socket.create_server((args.address, args.port), family=family, backlog=64) as server:
        print(f"listening on port {server.getsockname()[1]}", file=sys.stderr, flush=True)
        srv.accept(server)


if __name__ == "__main__":
    main()
