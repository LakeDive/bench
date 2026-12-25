"""Tests for external cgroup v2 CPU measurement (`_cpumeter.py`, `cpumeter.py`, reports, and gate)."""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ldbench import cpumeter, gate, load, report, site
from ldbench.engines import _child, _cpumeter
from ldbench.report import loadreport


def _write_fake_cgroup(root: Path, rel: str, *, usage_usec: int = 1_000_000, cpu_max: str = "200000 100000",
                       memory_max: str = "4294967296", oom_kill: int = 0, oom_group_kill: int = 0) -> Path:
    d = root / rel.lstrip("/")
    d.mkdir(parents=True, exist_ok=True)
    (d / "cpu.stat").write_text(f"usage_usec {usage_usec}\nuser_usec {usage_usec}\nsystem_usec 0\n")
    (d / "cpu.max").write_text(f"{cpu_max}\n")
    (d / "memory.max").write_text(f"{memory_max}\n")
    (d / "memory.events").write_text(f"low 0\nhigh 0\nmax 0\noom 0\noom_kill {oom_kill}\noom_group_kill {oom_group_kill}\n")
    return d


def _write_fake_proc(proc: Path, pid: int, *, cgroup: str, start_time: int = 12345, ppid: int = 1,
                     cmdline: str = "java io.trino.server.TrinoServer", boot_id: str = "boot-1") -> None:
    (proc / "sys" / "kernel" / "random").mkdir(parents=True, exist_ok=True)
    (proc / "sys" / "kernel" / "random" / "boot_id").write_text(f"{boot_id}\n")
    pdir = proc / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "cgroup").write_text(f"0::{cgroup}\n")
    # /proc/<pid>/stat: pid (comm) state ppid ... field22=start_time (index 19 after ')')
    fields = ["S", str(ppid)] + ["0"] * 17 + [str(start_time), "0"]
    (pdir / "stat").write_text(f"{pid} (engine) {' '.join(fields)}\n")
    (pdir / "cmdline").write_bytes(cmdline.replace(" ", "\x00").encode() + b"\x00")


# ---------------------------------------------------------------- path & parser validation
def test_cgroup_path_refuses_root_traversal_and_symlink_escape(tmp_path):
    cg_root = tmp_path / "cgroup"
    cg_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (cg_root / "escape").symlink_to(outside)

    for bad in ("", "/", "///", ".", "..", "/a/../b", "/escape", "/does/not/exist", "/a\x00b"):
        with pytest.raises(_cpumeter.MeterError):
            _cpumeter.resolve_cgroup_path(bad, root=cg_root)

    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_proc_cgroup("0::/\n")
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_proc_cgroup("0::/a/../b\n")
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_proc_cgroup("1:cpu:/legacy\n")


def test_pod_cgroup_matching_both_drivers():
    cgfs = "/kubepods/burstable/pod12345678-abcd-1234-abcd-1234567890ab/cri-container-1"
    assert _cpumeter.pod_cgroup_of(cgfs) == "/kubepods/burstable/pod12345678-abcd-1234-abcd-1234567890ab"

    systemd = ("/kubepods.slice/kubepods-burstable.slice/"
               "kubepods-burstable-pod12345678_abcd_1234_abcd_1234567890ab.slice/cri-containerd-abc.scope")
    assert _cpumeter.pod_cgroup_of(systemd) == (
        "/kubepods.slice/kubepods-burstable.slice/"
        "kubepods-burstable-pod12345678_abcd_1234_abcd_1234567890ab.slice"
    )
    assert _cpumeter.pod_cgroup_of("/system.slice/docker-1234567890abcdef.scope") is None
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.pod_cgroup_of("/")
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.pod_cgroup_of("/kubepods/../etc")


@pytest.mark.parametrize("bad_stat", ["", "   \n", "usage_usec max\n", "usage_usec -5\n", "usage_usec abc\n",
                                      "usage_usec 12.5\n", "user_usec 100\n"])
def test_bad_cpu_stat_is_rejected(bad_stat):
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_cpu_stat(bad_stat)


@pytest.mark.parametrize("bad_max", ["", "max", "0 100000", "abc 100000", "100000 0", "100000 max"])
def test_bad_cpu_max_is_rejected(bad_max):
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_cpu_max(bad_max)


@pytest.mark.parametrize("bad_mem", ["", "abc", "-1", "100GB"])
def test_bad_memory_max_is_rejected(bad_mem):
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_memory_max(bad_mem)


@pytest.mark.parametrize("bad_ev", ["", "oom_kill max\n", "oom_kill text\n", "low 0\n"])
def test_bad_memory_events_is_rejected(bad_ev):
    with pytest.raises(_cpumeter.MeterError):
        _cpumeter.parse_memory_events(bad_ev)


def test_missing_or_corrupt_cgroup_file_gives_reason_not_zero(tmp_path):
    cg_root, proc = tmp_path / "cg", tmp_path / "proc"
    cg_dir = _write_fake_cgroup(cg_root, "/engine.scope")
    _write_fake_proc(proc, 42, cgroup="/engine.scope")

    (cg_dir / "cpu.stat").write_text("usage_usec max\n")
    s = _cpumeter.read_pid_sample(42, cgroup_root=cg_root, proc_root=proc)
    assert s["ok"] is False and "usage_usec" in s["error"]
    assert "usage_usec" not in s

    (cg_dir / "cpu.stat").unlink()
    s2 = _cpumeter.read_pid_sample(42, cgroup_root=cg_root, proc_root=proc)
    assert s2["ok"] is False and "cpu.stat" in s2["error"]


# ---------------------------------------------------------------- process discovery
def test_find_engine_pid_zero_one_two_engines(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    with pytest.raises(_cpumeter.MeterError, match="no engine process"):
        _cpumeter.find_engine_pid("TrinoServer", proc_root=proc)

    _write_fake_proc(proc, 100, cgroup="/trino-a.scope", cmdline="java io.trino.server.TrinoServer")
    assert _cpumeter.find_engine_pid("TrinoServer", proc_root=proc) == 100

    # Two engines in different cgroups -> refused
    _write_fake_proc(proc, 200, cgroup="/trino-b.scope", cmdline="java io.trino.server.TrinoServer")
    with pytest.raises(_cpumeter.MeterError, match="multiple engine processes"):
        _cpumeter.find_engine_pid("TrinoServer", proc_root=proc)

    # Two unrelated engines in the same cgroup -> refused
    _write_fake_proc(proc, 200, cgroup="/trino-a.scope", ppid=1, cmdline="java io.trino.server.TrinoServer")
    with pytest.raises(_cpumeter.MeterError, match="multiple engine processes"):
        _cpumeter.find_engine_pid("TrinoServer", proc_root=proc)

    # Single parent -> child wrapper chain in the same cgroup -> picks child
    _write_fake_proc(proc, 200, cgroup="/trino-a.scope", ppid=100, cmdline="java io.trino.server.TrinoServer")
    assert _cpumeter.find_engine_pid("TrinoServer", proc_root=proc) == 200


# ---------------------------------------------------------------- diff_samples fail-closed checks
def _sample(name="coord", role="coordinator", usage_usec=1_000_000, pid=10, start_time=100,
            boot_id="b1", cgroup="/c.scope", cpu_max="200000 100000", memory_max="4096",
            oom_kill=0, pod=None):
    s = {
        "ok": True, "role": role, "name": name,
        "identity": {"boot_id": boot_id, "pid": pid, "start_time": start_time, "cgroup": cgroup},
        "usage_usec": usage_usec, "cpu_max": cpu_max, "memory_max": memory_max,
        "oom_kill": oom_kill, "oom_group_kill": 0,
    }
    if pod is not None:
        s["pod"] = pod
    return s


def test_diff_samples_valid_multi_server_and_pod_sidecar():
    pod_b = {"cgroup": "/kubepods/pod12345678", "usage_usec": 5_000_000,
             "cpu_max": "max 100000", "memory_max": "max", "oom_kill": 0, "oom_group_kill": 0}
    pod_a = {**pod_b, "usage_usec": 5_750_000}   # 750 ms total pod: 500 ms coordinator + 250 ms TLS proxy sidecar
    before = [_sample("coord", "coordinator", 1_000_000, pod=pod_b),
              _sample("w1", "worker", 2_000_000, pid=20)]
    after = [_sample("coord", "coordinator", 1_500_000, pod=pod_a),
             _sample("w1", "worker", 2_400_000, pid=20)]
    d = _cpumeter.diff_samples(before, after)
    assert d["ok"] is True
    assert d["engine_cpu_ms"] == pytest.approx(1150.0)
    assert d["by_role"] == {"coordinator": 500.0, "sidecar": 250.0, "worker": 400.0}
    assert d["targets"][0]["sidecar_ms"] == pytest.approx(250.0)


@pytest.mark.parametrize("case,mutate_after", [
    ("restart_pid", lambda a: a[0]["identity"].update(pid=99)),
    ("restart_start_time", lambda a: a[0]["identity"].update(start_time=999)),
    ("restart_boot_id", lambda a: a[0]["identity"].update(boot_id="b2")),
    ("cpu_limit_changed", lambda a: a[0].update(cpu_max="100000 100000")),
    ("mem_limit_changed", lambda a: a[0].update(memory_max="2048")),
    ("oom_kill", lambda a: a[0].update(oom_kill=1)),
    ("silent_worker", lambda a: a.__setitem__(1, {"ok": False, "role": "worker", "name": "w1", "error": "timeout"})),
    ("counter_backwards", lambda a: a[0].update(usage_usec=500_000)),
])
def test_diff_samples_fail_closed(case, mutate_after):
    before = [_sample("coord", "coordinator", 1_000_000), _sample("w1", "worker", 2_000_000, pid=20)]
    after = [_sample("coord", "coordinator", 1_500_000), _sample("w1", "worker", 2_500_000, pid=20)]
    mutate_after(after)
    d = _cpumeter.diff_samples(before, after)
    assert d["ok"] is False, case
    assert d["reason"]
    assert "engine_cpu_ms" not in d


# ---------------------------------------------------------------- authenticated remote meter server
def test_remote_meter_server_auth_and_sample(tmp_path):
    cg_root, proc = tmp_path / "cg", tmp_path / "proc"
    _write_fake_cgroup(cg_root, "/trino.scope", usage_usec=4_200_000)
    _write_fake_proc(proc, 77, cgroup="/trino.scope", cmdline="java io.trino.server.TrinoServer")
    token = secrets.token_bytes(32)
    srv = _cpumeter.MeterServer(token, match="TrinoServer", role="coordinator", name="coord",
                                cgroup_root=cg_root, proc_root=proc)
    sock = socket.create_server(("127.0.0.1", 0))
    addr = sock.getsockname()
    t = threading.Thread(target=srv.accept, args=(sock,), daemon=True)
    t.start()
    try:
        # Wrong token gets rejected with no data
        with pytest.raises((OSError, ValueError)):
            _cpumeter.query_remote_meter(addr, secrets.token_bytes(32), timeout=2.0)

        # Valid token gets the sample
        sample = _cpumeter.query_remote_meter(addr, token, timeout=2.0)
        assert sample["ok"] is True
        assert sample["usage_usec"] == 4_200_000
        assert sample["identity"]["pid"] == 77
    finally:
        sock.close()


# ---------------------------------------------------------------- real Linux cgroup v2 known-CPU accuracy test
def test_known_cpu_accuracy_within_5_percent():
    if not _child._can_systemd_scope():
        pytest.skip("systemd-run --user --scope not available in this environment")
    # Spawn a child in its own cgroup v2 scope that burns ~0.5s of CPU on command and reports its own process_time()
    code = (
        "import sys, time\n"
        "print('ready', flush=True)\n"
        "sys.stdin.readline()\n"
        "t0 = time.process_time()\n"
        "x = 0\n"
        "while time.process_time() - t0 < 0.5:\n"
        "    for i in range(10000):\n"
        "        x = (x + i * i) & 0xFFFFFFFF\n"
        "dt_ms = (time.process_time() - t0) * 1000.0\n"
        "print(f'{dt_ms:.3f}', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    proc = subprocess.Popen(
        ["systemd-run", "--user", "--scope", "-q", "--", sys.executable, "-c", code],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert proc.stdout.readline().strip() == "ready"
        meter = cpumeter.CpuMeter([{"name": "burner", "role": "engine", "pid": proc.pid}])
        before = meter.sample()
        assert before[0]["ok"] is True, before
        proc.stdin.write("go\n")
        proc.stdin.flush()
        actual_ms = float(proc.stdout.readline().strip())
        after = meter.sample()
        diff = meter.diff(before, after)
        assert diff["ok"] is True, diff
        measured_ms = diff["engine_cpu_ms"]
        rel_err = abs(measured_ms - actual_ms) / actual_ms
        assert rel_err <= 0.05, f"measured {measured_ms:.1f} ms vs actual {actual_ms:.1f} ms ({rel_err:.1%})"
    finally:
        proc.kill()
        proc.wait()


def test_shared_cgroup_refuses_to_measure():
    """A process in the same cgroup as ldbench must report not measured, never a number or 0."""
    meter = cpumeter.CpuMeter([{"name": "self", "role": "engine", "pid": os.getpid()}])
    meta = meter.measure_idle(window_s=0.0)
    assert meta["measured"] is False
    assert "shares a cgroup" in (meta["reason"] or "")


# ---------------------------------------------------------------- old results compatibility, reports, gate, load
def _old_result(with_ecpu: bool = False, head_ecpu: float = 100.0) -> dict:
    def _execs(wall, cpu, ecpu):
        out = []
        for i in range(3):
            st = {"total_cpu_ms": cpu}
            if with_ecpu:
                st["engine_cpu_ms"] = ecpu
            rec = {"round": 0, "rep": i, "warmup": False, "ok": True, "wall_ms": wall, "query_ids": [], "stats": st}
            if with_ecpu:
                rec["engine_cpu"] = {"ms": ecpu, "by_role": {"coordinator": ecpu}, "targets": []}
            out.append(rec)
        return out

    def _q(cid, wall, cpu, ecpu):
        summary = {"wall_ms": {"n": 3, "median": wall, "mean": wall, "min": wall, "max": wall, "stdev": 0, "cv": 0},
                   "total_cpu_ms": {"n": 3, "median": cpu, "mean": cpu, "min": cpu, "max": cpu, "stdev": 0, "cv": 0}}
        if with_ecpu:
            summary["engine_cpu_ms"] = {"n": 3, "median": ecpu, "mean": ecpu, "min": ecpu, "max": ecpu, "stdev": 0, "cv": 0}
        return {"config_id": cid, "query": "q01", "status": "ok", "error": None, "sql_sha256": "abc", "sql": "SELECT 1",
                "override": None, "validation": {"status": "match"},
                "result": {"rows": 1, "fingerprint": "fp", "data": [[1]]},
                "plan": None, "summary": summary, "executions": _execs(wall, cpu, ecpu)}

    configs = [
        {"id": "base/default", "target": "base", "variant": "default", "engine": "trino", "target_spec": "484",
         "version": "484", "version_number": 484, "source": {"kind": "release"}, "effective_config": {}},
        {"id": "head/default", "target": "head", "variant": "default", "engine": "trino", "target_spec": "485",
         "version": "485", "version_number": 485, "source": {"kind": "release"}, "effective_config": {}},
    ]
    if with_ecpu:
        for c in configs:
            c["cpu_meter"] = {"measured": True, "targets": [{"name": "coord", "role": "coordinator", "pod": False}],
                              "idle_cpu_ms_per_s": 5.2, "idle_window_s": 1.0}
    return {
        "schema_version": 1, "run_id": "20260101T000000Z-abc123", "name": "old-run",
        "started_at": "2026-01-01T00:00:00Z", "duration_seconds": 10.0,
        "machine": {"display": "test-machine", "fingerprint": "fp1", "profile": "local"},
        "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": "1", "layout": "default", "layouts": ["default"]},
        "settings": {"warmup": 0, "repetitions": 3, "rounds": 1, "timeout": "10m", "resources": {}, "cluster": {},
                     "queries": ["q01"]},
        "run_config": {"name": "old-run"},
        "configurations": configs,
        "queries": [_q("base/default", 100.0, 100.0, 100.0), _q("head/default", 100.0, 100.0, head_ecpu)],
    }


def test_old_result_without_engine_cpu_opens_and_shows_not_measured():
    res = _old_result(with_ecpu=False)
    a = report.analyze(res)
    assert a["totals"]["base/default"]["total_engine_cpu_ms"] is None
    md = report.markdown(res, a)
    assert "not measured" in md
    html_out = report.html_report(res, a)
    assert "not measured" in html_out
    s = site._summary(res, a)
    assert s["configs"][0]["engine_cpu_ms"] is None
    verdict = gate.evaluate(res)
    assert verdict["exit_code"] == gate.PASS


def test_gate_detects_engine_cpu_regression():
    res = _old_result(with_ecpu=True, head_ecpu=300.0)   # 3x increase (+200 ms > 100 ms min)
    verdict = gate.evaluate(res)
    assert verdict["exit_code"] == gate.REGRESSION
    assert any(f.get("check") == "engine_cpu" and f.get("status") == "regression"
               for f in verdict["findings"])
    md = report.markdown(res, report.analyze(res))
    assert "idle: 5.2 ms/s (not subtracted)" in md
    assert "counted: coord (coordinator)" in md


def test_load_summarize_level_engine_cpu_and_invalid():
    ev = [{"level": "u1", "start": 10.0, "end": 11.0, "status": "ok", "wall_ms": 100.0},
          {"level": "u1", "start": 11.0, "end": 12.0, "status": "ok", "wall_ms": 100.0}]
    lv_ok = {"name": "u1", "users": 1, "start": 10.0, "end": 12.0, "duration_s": 2.0,
             "engine_cpu": {"ok": True, "engine_cpu_ms": 400.0, "by_role": {"coordinator": 400.0}}}
    s_ok = load.summarize_level(ev, lv_ok)
    assert s_ok["engine_cpu_ms_total"] == 400.0
    assert s_ok["engine_cpu_ms_per_query"] == 200.0
    assert s_ok["engine_cpu_by_role"] == {"coordinator": 400.0}

    lv_bad = {"name": "u1", "users": 1, "start": 10.0, "end": 12.0, "duration_s": 2.0,
              "engine_cpu": {"ok": False, "reason": "coord: engine restarted"}}
    s_bad = load.summarize_level(ev, lv_bad)
    assert "engine_cpu_ms_total" not in s_bad
    assert "engine restarted" in s_bad["engine_cpu_invalid"]

    # Old load result without engine_cpu opens cleanly; mixed run shows "not measured" for unmeasured config
    old_load = {
        "run_id": "20260101T000000Z-load1", "name": "old-load", "started_at": "2026-01-01T00:00:00Z",
        "run_config": {"kind": "load"}, "workload_id": "load-1",
        "machine": {"display": "test-machine"},
        "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": "1", "layout": "default"},
        "load": {"users": [1], "duration": 2.0, "ramp": 0.0, "think_time": 0.0, "seed": 1},
        "configurations": [
            {"id": "trino/default", "engine": "trino", "version": "484", "effective_config": {}},
            {"id": "other/default", "engine": "duckdb", "version": "2.0.1", "effective_config": {}},
        ],
        "load_results": {
            "trino/default": {"levels": [{"name": "u1", "users": 1, "start": 10.0, "end": 12.0}],
                              "events": ev, "summary": [load.summarize_level(ev, {"name": "u1", "users": 1, "start": 10.0, "end": 12.0})]},
            "other/default": {"levels": [lv_ok], "events": ev, "summary": [s_ok]},
        },
    }
    md = loadreport.markdown([old_load])
    assert "not measured" in md
    assert "400 ms" in md
    assert "200 ms" in md


def test_measurement_overhead_is_within_noise():
    """Measuring before/after cgroup v2 counters does not disturb query wall times."""
    if not _child._can_systemd_scope():
        pytest.skip("systemd-run --user --scope not available in this environment")
    code = (
        "import sys, time\n"
        "print('ready', flush=True)\n"
        "for line in sys.stdin:\n"
        "    t0 = time.perf_counter()\n"
        "    x = 0\n"
        "    for i in range(400_000):\n"
        "        x = (x + i * i) & 0xFFFFFFFF\n"
        "    print(f'{(time.perf_counter() - t0) * 1000:.3f}', flush=True)\n"
    )
    proc = subprocess.Popen(
        ["systemd-run", "--user", "--scope", "-q", "--", sys.executable, "-c", code],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert proc.stdout.readline().strip() == "ready"
        meter = cpumeter.CpuMeter([{"name": "worker", "role": "engine", "pid": proc.pid}])

        def one_query(measure: bool) -> float:
            before = meter.sample() if measure else None
            proc.stdin.write("run\n")
            proc.stdin.flush()
            wall = float(proc.stdout.readline().strip())
            if before is not None:
                after = meter.sample()
                assert meter.diff(before, after)["ok"] is True
            return wall

        # Warmup
        one_query(False)
        without = [one_query(False) for _ in range(7)]
        with_meter = [one_query(True) for _ in range(7)]
        import statistics
        med_without = statistics.median(without)
        med_with = statistics.median(with_meter)
        assert abs(med_with - med_without) / med_without < 0.15, (
            f"wall time with meter {med_with:.2f} ms vs without {med_without:.2f} ms"
        )
    finally:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------- review regression tests (P0, P1, P2)
def test_diff_samples_rejects_duplicate_target_names():
    # P0: duplicate target names must fail closed even if the duplicate hides an OOM/error
    before = [_sample("worker", "worker", 1_000_000, pid=10), _sample("worker", "worker", 2_000_000, pid=20)]
    after = [{"ok": False, "role": "worker", "name": "worker", "error": "oom"},
             _sample("worker", "worker", 2_500_000, pid=20)]
    d = _cpumeter.diff_samples(before, after)
    assert d["ok"] is False
    assert "duplicate" in d["reason"].lower()
    assert "engine_cpu_ms" not in d


def test_parse_meter_file_disambiguates_duplicate_names(tmp_path):
    # P0: 2-column format with multiple workers gets unique names
    f = tmp_path / "cpu-meters"
    f.write_text("coordinator 10.0.0.1:19100\nworker 10.0.0.2:19100\nworker 10.0.0.3:19100\n")
    entries = cpumeter.parse_meter_file(f, b"\x00" * 32)
    assert [e["name"] for e in entries] == ["coordinator", "worker-1", "worker-2"]
    assert [e["role"] for e in entries] == ["coordinator", "worker", "worker"]


def test_report_analyze_partial_invalid_and_empty_all_ok_never_becomes_zero():
    # P1-1: empty all_ok must give None ("not measured"), never 0
    res_empty = _old_result(with_ecpu=True)
    res_empty["queries"][0]["status"] = "error"
    a_empty = report.analyze(res_empty)
    assert a_empty["totals"]["base/default"]["total_engine_cpu_ms"] is None
    assert a_empty["totals"]["head/default"]["total_engine_cpu_ms"] is None
    assert "not measured" in report.markdown(res_empty, a_empty)

    # P1-1: partial invalid (one query valid, one query invalid) must give None total and surface reason
    res_partial = _old_result(with_ecpu=True)
    q2_base = {
        "config_id": "base/default", "query": "q02", "status": "ok", "error": None,
        "sql_sha256": "def", "sql": "SELECT 2", "override": None, "validation": {"status": "match"},
        "result": {"rows": 1, "fingerprint": "fp2", "data": [[2]]}, "plan": None,
        "summary": {"wall_ms": {"n": 3, "median": 50.0, "mean": 50.0, "min": 50.0, "max": 50.0, "stdev": 0, "cv": 0}},
        "executions": [{"round": 0, "rep": i, "warmup": False, "ok": True, "wall_ms": 50.0, "query_ids": [],
                        "stats": {}, "engine_cpu": {"invalid": True, "reason": "coord: engine restarted"}}
                       for i in range(3)],
    }
    q2_head = {**q2_base, "config_id": "head/default"}
    res_partial["queries"].extend([q2_base, q2_head])
    a_partial = report.analyze(res_partial)
    assert a_partial["totals"]["base/default"]["total_engine_cpu_ms"] is None
    assert a_partial["totals"]["base/default"]["engine_cpu_by_role"] is None
    assert a_partial["totals"]["base/default"]["engine_cpu_invalid_count"] == 3
    md = report.markdown(res_partial, a_partial)
    assert "not measured" in md
    assert "3 invalid execution(s): coord: engine restarted" in md


def test_load_summarize_level_with_ramp_does_not_inflate_per_query():
    # P1-2: 2 ok queries during ramp + 2 ok queries post-ramp = 4 ok queries in [start, end]
    ev = [
        {"level": "u2", "start": 11.0, "end": 12.0, "status": "ok", "wall_ms": 100.0},
        {"level": "u2", "start": 15.0, "end": 16.0, "status": "ok", "wall_ms": 100.0},
        {"level": "u2", "start": 21.0, "end": 22.0, "status": "ok", "wall_ms": 100.0},
        {"level": "u2", "start": 25.0, "end": 26.0, "status": "ok", "wall_ms": 100.0},
    ]
    lv = {"name": "u2", "users": 2, "start": 10.0, "measure_start": 20.0, "end": 30.0, "duration_s": 10.0,
          "engine_cpu": {"ok": True, "engine_cpu_ms": 400.0, "by_role": {"coordinator": 400.0}}}
    s = load.summarize_level(ev, lv)
    assert s["ok"] == 2
    assert s["engine_cpu_ms_total"] == 400.0
    assert s["engine_cpu_ms_per_query"] == 100.0


def test_kubernetes_multi_container_pod_and_invalid_proc_cgroup():
    # P1-3: sidecar containers in same pod are enumerated with -c <container>, and /proc/1/cgroup is validated
    import json
    from types import SimpleNamespace

    from ldbench.engines.trino import RunningTrino

    pods_json = json.dumps({"items": [{
        "metadata": {"name": "trino-coord-0", "labels": {"app.kubernetes.io/component": "coordinator"}},
        "spec": {"containers": [{"name": "trino"}, {"name": "tls-proxy"}]},
    }]})
    calls: list[list[str]] = []

    class FakeKube:
        release = "rel"

        def kubectl(self, args, check=True):
            calls.append(args)
            if args[0] == "get":
                return pods_json
            return "\n---\n".join([
                "boot-1",
                "1 (trino) S 0 " + " ".join(["0"] * 17) + " 12345 0",
                "1:cpu:/legacy",   # invalid: no cgroup v2 0:: line
                "usage_usec 1000\n",
                "max 100000\n",
                "max\n",
                "oom_kill 0\n",
            ])

    running = RunningTrino(SimpleNamespace(version="484"), {}, Path("/tmp"), "http://localhost:8080", [])
    running.kube_cluster = FakeKube()
    targets = running.cpu_targets()
    assert [(t["name"], t["role"], t["container"]) for t in targets] == [
        ("trino-coord-0/trino", "coordinator", "trino"),
        ("trino-coord-0/tls-proxy", "sidecar", "tls-proxy"),
    ]
    sample = cpumeter._read_kubernetes_pod(targets[1])
    assert "-c" in calls[-1] and "tls-proxy" in calls[-1]
    assert sample["ok"] is False and "0::" in sample["error"]


def test_systemd_scope_never_puts_env_values_in_argv(tmp_path, monkeypatch):
    # P2-1: secrets/env values must never appear in systemd-run argv
    from ldbench import procs

    captured: list[tuple[list[str], dict[str, str]]] = []

    class FakeProc:
        pid = 12345

    def fake_popen(cmd, **kwargs):
        captured.append((list(cmd), dict(kwargs.get("env") or {})))
        return FakeProc()

    monkeypatch.setattr(_child, "_can_systemd_scope", lambda: True)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")

    secret = "super-secret-value-xyz"
    procs.start("test-proc", ["echo", "hi"], env={"AWS_SECRET_ACCESS_KEY": secret})
    cmd, env = captured[-1]
    assert not any(secret in arg for arg in cmd), f"secret leaked into argv: {cmd}"
    assert "-u" in cmd and "DBUS_SESSION_BUS_ADDRESS" in cmd and "--" in cmd
    assert env["AWS_SECRET_ACCESS_KEY"] == secret

    _child.start(tmp_path, tmp_path / "w.py", tmp_path, subprocess.DEVNULL)
    cmd2, env2 = captured[-1]
    assert not any(str(tmp_path) in arg and arg.startswith("HOME=") for arg in cmd2)
    assert "-u" in cmd2 and "XDG_RUNTIME_DIR" in cmd2 and "--" in cmd2
    assert env2["HOME"] == str(tmp_path)


def test_forbid_ancestor_cgroup_and_non_dict_json_request(tmp_path):
    # P2-2: ancestor cgroups containing ldbench must be refused too
    cg_root, proc = tmp_path / "cg", tmp_path / "proc"
    _write_fake_cgroup(cg_root, "/user.slice")
    _write_fake_proc(proc, 10, cgroup="/user.slice")
    s = _cpumeter.read_cgroup_sample(
        "/user.slice", cgroup_root=cg_root, proc_root=proc,
        forbid_cgroup="/user.slice/user-1000.slice/app.scope",
    )
    assert s["ok"] is False and "shares a cgroup" in s["error"]

    # P2-2: non-dict JSON request to MeterServer returns ok=False without crashing
    token = secrets.token_bytes(32)
    srv = _cpumeter.MeterServer(token, pid=10, cgroup_root=cg_root, proc_root=proc)
    sock = socket.create_server(("127.0.0.1", 0))
    addr = sock.getsockname()
    threading.Thread(target=srv.accept, args=(sock,), daemon=True).start()
    try:
        import time
        with socket.create_connection(addr, 2.0) as conn:
            deadline = time.monotonic() + 5.0
            ours = secrets.token_bytes(_cpumeter.NONCE)
            theirs = _cpumeter._receive(conn, _cpumeter.NONCE, deadline)
            conn.sendall(ours + _cpumeter.proof(token, b"client", theirs, ours))
            _cpumeter._receive(conn, _cpumeter.PROOF, deadline)
            conn.sendall(b"[1, 2, 3]\n")
            resp = conn.makefile("rb").readline(4096)
            assert b'"ok": false' in resp
    finally:
        sock.close()


def test_non_root_cgroup_without_delegated_limit_files_still_measures_and_checks_changes(tmp_path):
    # Non-root cgroup (e.g. systemd user scope without cpu/memory delegation) has cpu.stat but no cpu.max/memory.*
    cg_root, proc = tmp_path / "cg", tmp_path / "proc"
    cg_dir = cg_root / "user.scope"
    cg_dir.mkdir(parents=True)
    (cg_dir / "cpu.stat").write_text("usage_usec 1000000\n")
    _write_fake_proc(proc, 55, cgroup="/user.scope")

    s1 = _cpumeter.read_pid_sample(55, cgroup_root=cg_root, proc_root=proc)
    assert s1["ok"] is True
    assert s1["cpu_max"] is None and s1["memory_max"] is None and s1["oom_kill"] is None

    (cg_dir / "cpu.stat").write_text("usage_usec 1250000\n")
    s2 = _cpumeter.read_pid_sample(55, cgroup_root=cg_root, proc_root=proc)
    assert s2["ok"] is True
    d = _cpumeter.diff_samples([s1], [s2])
    assert d["ok"] is True and d["engine_cpu_ms"] == pytest.approx(250.0)

    # If cpu.max appears mid-measurement (None -> value), diff_samples must fail closed
    (cg_dir / "cpu.max").write_text("200000 100000\n")
    s3 = _cpumeter.read_pid_sample(55, cgroup_root=cg_root, proc_root=proc)
    d_changed = _cpumeter.diff_samples([s1], [s3])
    assert d_changed["ok"] is False and "cpu.max changed" in d_changed["reason"]

    # If cpu.max exists but is malformed, sample must fail closed
    (cg_dir / "cpu.max").write_text("bad\n")
    s_bad = _cpumeter.read_pid_sample(55, cgroup_root=cg_root, proc_root=proc)
    assert s_bad["ok"] is False and "cpu.max" in s_bad["error"]

    # Host root `/` without cpu.max/memory.max must STILL be refused even with allow_namespace_root=True
    (cg_root / "cpu.stat").write_text("usage_usec 999999\n")
    _write_fake_proc(proc, 56, cgroup="/")
    s_root = _cpumeter.read_pid_sample(56, cgroup_root=cg_root, proc_root=proc, allow_namespace_root=True)
    assert s_root["ok"] is False and "root cgroup" in s_root["error"]
