"""Tests for `ldbench prepare`, the shared package cache, `--from-dir`, and `--offline` / `LDBENCH_OFFLINE=1`."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from ldbench import dataset, images, prepare, runconfig, stack, util
from ldbench.cli import main
from ldbench.engines import _process, datafusion, duckdb
from ldbench.engines.trino import profiler as trino_profiler
from ldbench.engines.trino import target as trino_target


class _Response:
    def __init__(self, content: bytes = b"", data: dict | None = None, headers: dict | None = None,
                 status_code: int = 200):
        self.content = content
        self._data = data
        self.headers = headers or {}
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def raise_for_status(self) -> None:
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._data


def _record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")


def _make_wheel(dest_dir: Path, name: str, version: str, files: dict[str, bytes] | None = None) -> Path:
    """Create a real, valid wheel file installable by `uv pip install --no-deps`."""
    tag = str(next(_process.sys_tags()))
    norm = name.replace("-", "_")
    whl = dest_dir / f"{norm}-{version}-{tag}.whl"
    dist_info = f"{norm}-{version}.dist-info"
    payload = dict(files or {f"{norm}/__init__.py": f"VERSION = {version!r}\n".encode()})
    payload[f"{dist_info}/METADATA"] = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode()
    payload[f"{dist_info}/WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: {tag}\n".encode()
    )
    record_lines = [f"{path},{_record_hash(data)},{len(data)}" for path, data in sorted(payload.items())]
    record_lines.append(f"{dist_info}/RECORD,,")
    payload[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    with zipfile.ZipFile(whl, "w") as zf:
        for path, data in payload.items():
            zf.writestr(path, data)
    return whl


def _fake_site_install(site: Path, wheel_paths: list[str]) -> None:
    """Unpack wheels into `site` just like `uv pip install --target`, without invoking uv."""
    site.mkdir(parents=True, exist_ok=True)
    for wp in wheel_paths:
        with zipfile.ZipFile(wp) as zf:
            zf.extractall(site)


def _sample_config(tmp_path: Path, *, load: bool = False, targets: list[dict] | None = None) -> Path:
    cfg = {
        "name": "offline-test",
        "benchmark": "tpch",
        "scale_factor": 1,
        "layout": "unpartitioned",
        "queries": ["q01"],
        "warmup": 0,
        "repetitions": 1,
        "targets": targets or [
            {"name": "trino-484", "engine": "trino", "source": "484"},
            {"name": "duckdb-2", "engine": "duckdb", "source": "2.0.1"},
            {"name": "datafusion-56", "engine": "datafusion", "source": "56.0.0"},
        ],
    }
    if load:
        cfg["load"] = {"users": "1", "duration": "1s", "ramp": "0s", "warmup": 0}
    p = tmp_path / "run.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return p


# ---------------------------------------------------------------- 1. --list
def test_prepare_list_shows_versions_sizes_sources_and_deduplicates_pyarrow(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    tag = str(next(_process.sys_tags()))
    downloads: list[str] = []

    def fake_get(url, timeout=60):
        downloads.append(url)
        if not url.endswith("/json"):
            pytest.fail(f"--list must not download {url}")
        parts = url.rstrip("/").split("/")
        pkg, ver = parts[-3], parts[-2]
        fn = f"{pkg.replace('-', '_')}-{ver}-{tag}.whl"
        size = {"pyarrow": 50_000_000, "duckdb": 20_000_000, "datafusion": 30_000_000,
                "cloudpickle": 25_000, "tpcgen-cli": 5_500_000}.get(pkg, 10_000)
        return _Response(data={"urls": [{
            "packagetype": "bdist_wheel", "filename": fn, "size": size,
            "url": f"https://files.pythonhosted.org/{fn}", "digests": {"sha256": "a" * 64},
        }]})

    def fake_head(url, timeout=15, allow_redirects=True):
        return _Response(headers={"Content-Length": "4194304"})

    monkeypatch.setattr(_process.requests, "get", fake_get)
    monkeypatch.setattr(prepare.requests, "head", fake_head)
    monkeypatch.setattr(prepare, "_local_image_size", lambda ref: 500_000_000 if "trino" in ref else None)

    cfg_path = _sample_config(tmp_path)
    res = CliRunner().invoke(main, ["prepare", str(cfg_path), "--list"])
    assert res.exit_code == 0, res.output
    out = res.output
    assert "trino" in out and "484" in out and "trinodb/trino:484" in out
    assert "duckdb" in out and "2.0.1" in out
    assert "datafusion" in out and "56.0.0" in out
    assert "tpcgen-cli" in out and "4.0.0" in out
    assert "duckdb:iceberg" in out and "extensions.duckdb.org" in out
    assert "47.7 MB" in out   # 50_000_000 bytes for pyarrow
    # pyarrow appears once, shared by both engines
    pyarrow_lines = [ln for ln in out.splitlines() if "pyarrow" in ln]
    assert len(pyarrow_lines) == 1
    assert "duckdb" in pyarrow_lines[0] and "datafusion" in pyarrow_lines[0]
    # nothing was written to the package cache or engine build dirs
    assert not _process.packages_dir().exists()


# ---------------------------------------------------------------- 2. pyarrow fetched once
def test_pyarrow_is_fetched_once_for_duckdb_and_datafusion(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    whl_dir = tmp_path / "pypi-files"
    whl_dir.mkdir()
    wheels_by_pkg: dict[tuple[str, str], Path] = {}
    for pkg, ver in [
        ("duckdb", "2.0.1"),
        ("datafusion", "56.0.0"),
        ("pyarrow", duckdb.PYARROW),
        ("cloudpickle", datafusion.PACKAGES["cloudpickle"]),
        *([] if sys.version_info >= (3, 13) else [("typing-extensions", datafusion.PACKAGES["typing-extensions"])]),
    ]:
        wheels_by_pkg[(pkg, ver)] = _make_wheel(whl_dir, pkg, ver)

    fetched_urls: list[str] = []

    def fake_get(url, timeout=60):
        fetched_urls.append(url)
        if url.endswith("/json"):
            parts = url.rstrip("/").split("/")
            pkg, ver = parts[-3], parts[-2]
            whl = wheels_by_pkg[(pkg, ver)]
            data = whl.read_bytes()
            return _Response(data={"urls": [{
                "packagetype": "bdist_wheel", "filename": whl.name, "size": len(data),
                "url": f"https://files.pythonhosted.org/{whl.name}",
                "digests": {"sha256": hashlib.sha256(data).hexdigest()},
            }]})
        if url.startswith("https://files.pythonhosted.org/"):
            name = url.rsplit("/", 1)[-1]
            return _Response(content=(whl_dir / name).read_bytes())
        if url.startswith(duckdb.EXTENSION_REPOSITORY):
            return _Response(content=gzip.compress(b"fake-extension"))
        raise AssertionError(f"unexpected URL {url}")

    def fake_subproc(cmd, **kw):
        idx = cmd.index("--target")
        site = Path(cmd[idx + 1])
        wheel_args = cmd[idx + 2:]
        _fake_site_install(site, wheel_args)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeProc:
        def __init__(self, name, *a, **kw):
            self.name = name

        def ask(self, op, **kw):
            return {"version": "56.0.0"}

        def stop(self):
            pass

    monkeypatch.setattr(_process.requests, "get", fake_get)
    monkeypatch.setattr(_process.subprocess, "run", fake_subproc)
    monkeypatch.setattr(duckdb, "_ask_once", lambda build, exts: {
        "version": "2.0.1", "commit": "abc", "platform": "linux_amd64",
        "extensions": {Path(x).name.split(".")[0]: "deadbeef" for x in exts},
    })
    monkeypatch.setattr(datafusion, "Process", FakeProc)

    b_duck = duckdb._install("2.0.1")
    b_df = datafusion._install("56.0.0")

    pyarrow_whl = wheels_by_pkg[("pyarrow", duckdb.PYARROW)].name
    assert pyarrow_whl in b_duck["wheels"] and pyarrow_whl in b_df["wheels"]
    # pyarrow metadata and wheel file were each fetched strictly ONCE across both engines
    assert sum(1 for u in fetched_urls if "pyarrow" in u and u.endswith(".whl")) == 1
    assert sum(1 for u in fetched_urls if "/pypi/pyarrow/" in u) == 1
    assert (_process.packages_dir() / pyarrow_whl).is_file()


# ---------------------------------------------------------------- 3. --from-dir without network
def test_prepare_from_dir_installs_without_network(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    local_dir = tmp_path / "local-pkgs"
    local_dir.mkdir(parents=True, exist_ok=True)
    for pkg, ver in [
        ("duckdb", "2.0.1"),
        ("datafusion", "56.0.0"),
        ("pyarrow", duckdb.PYARROW),
        ("cloudpickle", datafusion.PACKAGES["cloudpickle"]),
        *([] if sys.version_info >= (3, 13) else [("typing-extensions", datafusion.PACKAGES["typing-extensions"])]),
    ]:
        _make_wheel(local_dir, pkg, ver)
    _make_wheel(local_dir, "tpcgen-cli", "4.0.0", files={"bin/tpcgen-cli": b"#!/bin/sh\necho ok\n"})
    for ext in duckdb.EXTENSIONS:
        (local_dir / f"{ext}.duckdb_extension.gz").write_bytes(gzip.compress(f"ext-{ext}".encode()))

    # forbid ALL network access
    monkeypatch.setattr(_process.requests, "get", lambda *a, **kw: pytest.fail("network GET called"))
    monkeypatch.setattr(prepare.requests, "head", lambda *a, **kw: pytest.fail("network HEAD called"))
    monkeypatch.setattr(trino_target, "_image_exists_locally", lambda img: True)
    monkeypatch.setattr(trino_target, "image_digest", lambda img: "sha256:fake")

    def fake_subproc(cmd, **kw):
        idx = cmd.index("--target")
        _fake_site_install(Path(cmd[idx + 1]), cmd[idx + 2:])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeProc:
        def __init__(self, name, *a, **kw):
            pass

        def ask(self, op, **kw):
            return {"version": "56.0.0"}

        def stop(self):
            pass

    monkeypatch.setattr(_process.subprocess, "run", fake_subproc)
    monkeypatch.setattr(duckdb, "_ask_once", lambda build, exts: {
        "version": "2.0.1", "commit": "abc", "platform": "linux_amd64",
        "extensions": {Path(x).name.split(".")[0]: "deadbeef" for x in exts},
    })
    monkeypatch.setattr(datafusion, "Process", FakeProc)

    cfg_path = _sample_config(tmp_path)
    res = CliRunner().invoke(main, ["prepare", str(cfg_path), "--from-dir", str(local_dir), "--offline"])
    assert res.exit_code == 0, res.output
    assert "prepared 3 target(s)" in res.output
    assert (duckdb._build_dir("2.0.1") / "build.json").is_file()
    assert (datafusion._build_dir("56.0.0") / "build.json").is_file()
    assert (dataset.tool_dir("tpcgen-cli", "4.0.0") / "site" / "bin" / "tpcgen-cli").is_file()

    # Missing file in --from-dir fails clearly naming the missing package
    empty_dir = tmp_path / "empty-dir"
    empty_dir.mkdir()
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home2"))
    bad = CliRunner().invoke(main, ["prepare", str(cfg_path), "--from-dir", str(empty_dir), "--offline"])
    assert bad.exit_code == 1
    assert "missing wheel" in bad.output and "duckdb==2.0.1" in bad.output


# ---------------------------------------------------------------- 4. missing or changed file stops before engine start
def _prepare_fake_local_env(monkeypatch, tmp_path) -> tuple[Path, Path]:
    """Prepare DuckDB 2.0.1, DataFusion 56.0.0, Trino 484 in tmp_path/home via --from-dir."""
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    local_dir = tmp_path / "local-pkgs"
    local_dir.mkdir(parents=True, exist_ok=True)
    for pkg, ver in [
        ("duckdb", "2.0.1"),
        ("datafusion", "56.0.0"),
        ("pyarrow", duckdb.PYARROW),
        ("cloudpickle", datafusion.PACKAGES["cloudpickle"]),
        *([] if sys.version_info >= (3, 13) else [("typing-extensions", datafusion.PACKAGES["typing-extensions"])]),
    ]:
        _make_wheel(local_dir, pkg, ver)
    for ext in duckdb.EXTENSIONS:
        (local_dir / f"{ext}.duckdb_extension.gz").write_bytes(gzip.compress(f"ext-{ext}".encode()))

    def fake_subproc(cmd, **kw):
        idx = cmd.index("--target")
        _fake_site_install(Path(cmd[idx + 1]), cmd[idx + 2:])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeProc:
        def __init__(self, name, *a, **kw):
            pass

        def ask(self, op, **kw):
            return {"version": "56.0.0"}

        def stop(self):
            pass

    monkeypatch.setattr(_process.subprocess, "run", fake_subproc)
    monkeypatch.setattr(duckdb, "_ask_once", lambda build, exts: {
        "version": "2.0.1", "commit": "abc", "platform": "linux_amd64",
        "extensions": {Path(x).name.split(".")[0]: "deadbeef" for x in exts},
    })
    monkeypatch.setattr(datafusion, "Process", FakeProc)
    monkeypatch.setattr(trino_target, "_image_exists_locally", lambda img: True)
    monkeypatch.setattr(trino_target, "image_digest", lambda img: "sha256:fake")

    cfg_path = _sample_config(tmp_path)
    cfg = runconfig.from_dict(yaml.safe_load(cfg_path.read_text()))
    prepare.prepare_run(cfg, from_dir=local_dir, include_tools=False)
    return cfg_path, local_dir


@pytest.mark.parametrize("kind", ["run", "load"])
@pytest.mark.parametrize("tamper", [
    "missing_build",
    "changed_extension",
    "changed_site_file",
    "missing_site_file",
    "changed_cached_wheel",
    "missing_image",
])
def test_offline_stops_before_starting_any_engine_on_missing_or_changed_file(monkeypatch, tmp_path, kind, tamper):
    _prepare_fake_local_env(monkeypatch, tmp_path)
    cfg_path = _sample_config(tmp_path, load=(kind == "load"))

    started: list[str] = []
    monkeypatch.setattr(stack, "ensure_up", lambda: started.append("stack"))
    monkeypatch.setattr(duckdb.DuckDBEngine, "start", lambda *a, **kw: started.append("duckdb"))
    monkeypatch.setattr(datafusion.DataFusionEngine, "start", lambda *a, **kw: started.append("datafusion"))

    expected_name = ""
    if tamper == "missing_build":
        p = duckdb._build_dir("2.0.1") / "build.json"
        p.unlink()
        expected_name = "build.json"
    elif tamper == "changed_extension":
        p = duckdb._build_dir("2.0.1") / "httpfs.duckdb_extension"
        p.write_bytes(b"tampered-extension")
        expected_name = "httpfs.duckdb_extension"
    elif tamper == "changed_site_file":
        p = datafusion._build_dir("56.0.0") / "site" / "datafusion" / "__init__.py"
        p.write_text("# tampered\n")
        expected_name = "__init__.py"
    elif tamper == "missing_site_file":
        p = datafusion._build_dir("56.0.0") / "site" / "cloudpickle" / "__init__.py"
        p.unlink()
        expected_name = "cloudpickle"
    elif tamper == "changed_cached_wheel":
        whl = next(_process.packages_dir().glob("pyarrow-*.whl"))
        whl.write_bytes(b"corrupted-wheel")
        expected_name = whl.name
    elif tamper == "missing_image":
        monkeypatch.setattr(trino_target, "_image_exists_locally", lambda img: "trinodb/trino:484" not in img)
        expected_name = "trinodb/trino:484"

    res = CliRunner().invoke(main, ["run", str(cfg_path), "--offline", "-o", str(tmp_path / "out")])
    assert res.exit_code == 1
    assert expected_name in res.output, res.output
    assert not started, f"nothing may start before preflight passes, got {started}"


def test_offline_refuses_latest_before_starting_any_engine(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(_process.requests, "get", lambda *a, **kw: pytest.fail("network called"))
    monkeypatch.setattr(trino_target.requests, "get", lambda *a, **kw: pytest.fail("network called"))
    for engine, source in [("trino", "latest"), ("duckdb", "latest"), ("datafusion", "latest")]:
        res = CliRunner().invoke(main, ["compare", source, "--engine", engine, "--offline",
                                        "-o", str(tmp_path / "out")])
        assert res.exit_code == 1
        assert "latest" in res.output


def test_offline_load_cli_flag_and_env_var_check_before_start(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(trino_target, "_image_exists_locally", lambda img: False)
    res = CliRunner().invoke(main, ["load", "484", "--offline", "--users", "1", "--duration", "1s",
                                    "-o", str(tmp_path / "out")])
    assert res.exit_code == 1
    assert "trinodb/trino:484" in res.output

    monkeypatch.setenv("LDBENCH_OFFLINE", "1")
    res2 = CliRunner().invoke(main, ["load", "2.0.1", "--engine", "duckdb", "--users", "1", "--duration", "1s",
                                     "-o", str(tmp_path / "out")])
    assert res2.exit_code == 1
    assert "duckdb" in res2.output and "build.json" in res2.output


def test_process_runtime_images_pull_offline_uses_cached_tag_and_refuses_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(images, "_pulled", {})
    digest_dir = tmp_path / "home" / "images" / "sha256-abc123"
    (digest_dir / "rootfs").mkdir(parents=True)
    (digest_dir / "config.json").write_text(json.dumps({"Env": ["A=1"]}))
    (digest_dir / "complete").write_text("")
    (tmp_path / "home" / "images" / "refs.json").write_text(json.dumps({"trinodb/trino:484": "sha256-abc123"}))

    with util.offline_mode(True):
        img = images.pull("trinodb/trino:484")
        assert img.digest == "sha256:abc123" and img.env == {"A": "1"}
        with pytest.raises(util.OfflineError, match="trinodb/trino:485"):
            images.pull("trinodb/trino:485")


def test_verify_build_rejects_deleted_site_symlinked_site_and_symlinked_cached_wheel(monkeypatch, tmp_path):
    # 1. deleted site/
    _prepare_fake_local_env(monkeypatch, tmp_path / "case1")
    site1 = datafusion._build_dir("56.0.0") / "site"
    shutil.rmtree(site1)
    with pytest.raises(ValueError, match="missing site directory"):
        _process.verify_build(datafusion._build_dir("56.0.0"))

    # 2. symlinked site/
    _prepare_fake_local_env(monkeypatch, tmp_path / "case2")
    site2 = datafusion._build_dir("56.0.0") / "site"
    alt = tmp_path / "case2" / "alt-site"
    shutil.move(str(site2), str(alt))
    site2.symlink_to(alt)
    with pytest.raises(ValueError, match="symlink"):
        _process.verify_build(datafusion._build_dir("56.0.0"))

    # 3. symlinked cached wheel
    _prepare_fake_local_env(monkeypatch, tmp_path / "case3")
    whl = next(_process.packages_dir().glob("pyarrow-*.whl"))
    real_whl = tmp_path / "case3" / "real.whl"
    shutil.move(str(whl), str(real_whl))
    whl.symlink_to(real_whl)
    with pytest.raises(ValueError, match="symlink"):
        _process.verify_build(datafusion._build_dir("56.0.0"))


def test_from_dir_extension_url_does_not_leak_local_host_path(monkeypatch, tmp_path):
    _, local_dir = _prepare_fake_local_env(monkeypatch, tmp_path)
    build = json.loads((duckdb._build_dir("2.0.1") / "build.json").read_text())
    for ext in duckdb.EXTENSIONS:
        url = build["extensions"][ext]["url"]
        assert url == f"local:{ext}.duckdb_extension.gz"
        assert str(local_dir) not in url and not url.startswith("/")


def test_offline_guards_async_profiler_mvnd_and_pull_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(trino_target, "_image_exists_locally", lambda img: True)
    cfg = runconfig.from_dict({
        "name": "prof-offline",
        "benchmark": "tpch",
        "scale_factor": 1,
        "layout": "unpartitioned",
        "profile_mode": True,
        "targets": [{"name": "trino-484", "engine": "trino", "source": "484"}],
    })
    with util.offline_mode(True):
        with pytest.raises(util.OfflineError, match="async-profiler"):
            prepare.preflight_offline(cfg)
        with pytest.raises(util.OfflineError, match="async-profiler"):
            trino_profiler._async_profiler()
        assert trino_target._mvnd() is None
        monkeypatch.setenv("LDBENCH_IMAGE_CACHE", "ghcr.io/example/trino")
        assert trino_target._pull_cached("a" * 40, "ldbench/trino:test") is False


def test_supporting_images_skips_haproxy_for_command_cluster():
    cfg = runconfig.from_dict({
        "name": "cmd-cluster",
        "benchmark": "tpch",
        "scale_factor": 1,
        "layout": "unpartitioned",
        "storage_requests": True,
        "cluster": {"type": "command", "deploy": "deploy.sh", "restart": "restart.sh", "teardown": "teardown.sh"},
        "targets": [{"name": "trino-484", "engine": "trino", "source": "484"}],
    })
    assert all(name != "storage-proxy" for name, _, _ in prepare._supporting_images(cfg))
