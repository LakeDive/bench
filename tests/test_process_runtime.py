"""Process runtime (no docker): image layer handling, process management, Colab driver helpers."""

import io
import os
import tarfile
import time
import typing

import pytest

from bencholap import colab, images, procs, profiles


def _layer(entries: list[tuple[str, str, bytes | str | None]]) -> io.BytesIO:
    """A gzip tar layer from (kind, name, data) entries: kind file / dir / sym."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for kind, name, data in entries:
            ti = tarfile.TarInfo(name)
            if kind == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o555
                tar.addfile(ti)
            elif kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, data
                tar.addfile(ti)
            else:
                ti.size, ti.mode = len(data), 0o444
                tar.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    return buf


@pytest.mark.parametrize("ref,expected", [
    ("trinodb/trino:484", ("docker.io", "trinodb/trino", "484")),
    ("alpine", ("docker.io", "library/alpine", "latest")),
    ("ghcr.io/me/bencholap-trino:git-abc", ("ghcr.io", "me/bencholap-trino", "git-abc")),
    ("localhost:5000/x/y@sha256:" + "0" * 64, ("localhost:5000", "x/y", "sha256:" + "0" * 64)),
])
def test_split(ref, expected):
    assert images._split(ref) == expected


def test_layers_whiteouts_and_symlinks(tmp_path):
    root = tmp_path / "rootfs"
    root.mkdir()
    images._apply_layer(_layer([
        ("dir", "usr", None), ("dir", "usr/lib", None), ("file", "usr/lib/a.txt", b"a"),
        ("file", "usr/lib/gone.txt", b"x"), ("dir", "opt", None), ("file", "opt/old.txt", b"o"),
        ("sym", "usr/lib/jdk", "/usr/lib/a.txt"), ("file", "../escape.txt", b"no"),
    ]), root)
    images._apply_layer(_layer([
        ("file", "usr/lib/.wh.gone.txt", b""), ("file", "opt/.wh..wh..opq", b""), ("file", "opt/new.txt", b"n"),
    ]), root)
    assert (root / "usr/lib/a.txt").read_bytes() == b"a"
    assert not (root / "usr/lib/gone.txt").exists()                  # whiteout
    assert sorted(p.name for p in (root / "opt").iterdir()) == ["new.txt"]   # opaque directory
    assert os.readlink(root / "usr/lib/jdk") == "a.txt"               # absolute link made relative
    assert (root / "usr/lib/jdk").read_bytes() == b"a"
    assert not (tmp_path / "escape.txt").exists()                     # nothing outside the root
    assert os.access(root / "usr/lib", os.W_OK)                       # read-only dirs stay writable for later layers


def test_immutable_refs():
    assert images._immutable("ghcr.io/me/x:git-" + "a" * 40)
    assert images._immutable("trinodb/trino@sha256:" + "b" * 64)
    assert not images._immutable("trinodb/trino:latest")


def test_procs_start_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHOLAP_HOME", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    procs.start("sleeper", ["bash", "-c", 'echo "token=${GITHUB_TOKEN:-none}"; sleep 60'])
    for _ in range(50):
        if "token=" in procs.tail("sleeper"):
            break
        time.sleep(0.1)
    assert procs.running("sleeper")
    assert "token=none" in procs.tail("sleeper")                     # secrets stay out of engine processes
    procs.stop("sleeper", timeout=5)
    assert not procs.running("sleeper")


def test_colab_profile_and_driver_helpers(tmp_path):
    prof = profiles.cluster("colab-highmem")
    assert colab.remote_of(prof) == {"kind": "colab", "high_mem": True}
    assert colab.remote_of(profiles.cluster("gh-standard")) is None
    with pytest.raises(ValueError):
        colab.remote_of({"name": "x", "remote": {"kind": "colab", "gpu": "V100"}})
    req = tmp_path / "request.json"
    req.write_text('{"targets": ["483", "image:ghcr.io/a/b:1", "pr:123", "github:me/trino@x"]}')
    assert colab._source_targets(req) == ["pr:123", "github:me/trino@x"]
    assert colab._rc("output\n@@bencholap rc=3\n") == 3
    assert colab._rc("no marker") == -1


class FakeColab:
    """Stands in for the Colab CLI: the "VM" is a local directory, code runs in a local Python process with that
    directory as its working directory (as the Colab kernel runs in /content)."""

    calls: typing.ClassVar[list] = []

    def __init__(self, session, credentials, vm, bin_dir):
        self.session, self.vm, self.bin_dir = session, vm, bin_dir
        FakeColab.calls = []

    def new(self, remote, wait_until=None):
        FakeColab.calls.append(("new", remote))

    def python(self, code, timeout=600):
        import subprocess
        import sys
        # a fresh machine: none of the runner's environment (tokens, credentials) is there
        env = {k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "FAKE_EXIT")}
        env["PATH"] = f"{self.bin_dir}:{os.environ['PATH']}"
        return subprocess.run([sys.executable, "-c", code], check=False, cwd=self.vm, env=env, capture_output=True, text=True,
                              timeout=timeout).stdout

    def _vm_path(self, remote):
        assert remote.startswith(colab.ROOT + "/"), f"transfers must use absolute paths: {remote}"
        return self.vm / remote[len(colab.ROOT) + 1:]

    def upload(self, local, remote):
        import shutil
        shutil.copy(local, self._vm_path(remote))

    def download(self, remote, local):
        import shutil
        shutil.copy(self._vm_path(remote), local)

    def stop(self):
        FakeColab.calls.append(("stop", self.session))


FAKE_UV = r'''#!/bin/bash
# uv on the fake VM: `uv sync` does nothing, `uv run bencholap request run REQ -o OUT` writes a small result
[ "$1" = sync ] && exit 0
out=""; while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done
echo "12:00:00 INFO round 1/1: baseline-483/default (trino 483)"
echo "home=$BENCHOLAP_HOME runtime=$BENCHOLAP_RUNTIME remote=$BENCHOLAP_ON_REMOTE token=${GITHUB_TOKEN:-none}"
sleep 2
echo "12:00:02 INFO   q01 ok 1000 ms"
mkdir -p "$out/20261129T120000Z-abc"
echo '{"run_id": "20261129T120000Z-abc"}' > "$out/20261129T120000Z-abc/result.json"
echo "## bencholap: 483 vs 484" > "$out/20261129T120000Z-abc/summary.md"
exit ${FAKE_EXIT:-0}
'''


@pytest.mark.parametrize("exit_code", [0, 3])
def test_colab_driver_end_to_end(tmp_path, monkeypatch, capsys, exit_code):
    vm, bin_dir = tmp_path / "vm", tmp_path / "bin"
    vm.mkdir()
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(FAKE_UV)
    (bin_dir / "uv").chmod(0o755)
    monkeypatch.setenv("FAKE_EXIT", str(exit_code))
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-reach-the-vm")
    monkeypatch.setenv("COLAB_ADC_JSON", "{}")   # as in CI; the fake CLI ignores it
    monkeypatch.delenv("BENCHOLAP_JOB_STARTED", raising=False)
    monkeypatch.setattr(colab, "Colab", lambda session, creds: FakeColab(session, creds, vm, bin_dir))
    monkeypatch.setattr(colab, "ROOT", str(vm))
    req = tmp_path / "request.json"
    req.write_text('{"targets": ["483", "484"]}')
    out = tmp_path / "out" / "results"
    prof = profiles.cluster("colab-highmem")
    if exit_code:
        with pytest.raises(RuntimeError, match="exit 3"):
            colab.run_request(req, out, prof, poll_seconds=1)
    else:
        run_dir = colab.run_request(req, out, prof, poll_seconds=1)
        assert run_dir == out / "20261129T120000Z-abc"
        assert (run_dir / "summary.md").read_text().startswith("## bencholap")
    printed = capsys.readouterr().out
    assert "q01 ok" in printed                                         # the run log is streamed into the job log
    assert "runtime=process remote=1" in printed and "token=none" in printed
    assert f"home={vm}/bencholap-home" in printed
    assert (tmp_path / "out" / "colab-logs" / "run.log").exists()     # logs come back on failure too
    assert FakeColab.calls[0] == ("new", {"kind": "colab", "high_mem": True})
    assert FakeColab.calls[-1][0] == "stop"                           # always released


def test_colab_needs_the_secret_in_ci(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("COLAB_ADC_JSON", raising=False)
    req = tmp_path / "request.json"
    req.write_text('{"targets": ["483", "484"]}')
    with pytest.raises(RuntimeError, match="COLAB_ADC_JSON"):
        colab.run_request(req, tmp_path / "out", profiles.cluster("colab-highmem"))


def test_colab_never_builds_next_to_the_credential(tmp_path, monkeypatch):
    monkeypatch.setenv("COLAB_ADC_JSON", "{}")
    monkeypatch.delenv("BENCHOLAP_COLAB_RESOLVED", raising=False)
    monkeypatch.setattr(colab, "prepare", lambda req: pytest.fail("built while the credential was present"))
    req = tmp_path / "request.json"
    req.write_text('{"targets": ["483", "pr:123"]}')
    with pytest.raises(RuntimeError, match="colab prepare"):
        colab.run_request(req, tmp_path / "out", profiles.cluster("colab-highmem"))
    prepared = tmp_path / "resolved.json"
    prepared.write_text("{}")
    monkeypatch.setenv("BENCHOLAP_COLAB_RESOLVED", str(prepared))
    with pytest.raises(RuntimeError, match="not prepared.*pr:123"):
        colab.run_request(req, tmp_path / "out", profiles.cluster("colab-highmem"))


REFUSAL = ("[colab] Allocation refused (precondition failed). This can mean too many active sessions, or a "
           "temporary usage or capacity limit for the requested runtime.")


def _fake_cli(answers):
    import subprocess
    calls = []

    def cli(self, *args, check=True, **kw):
        calls.append(args)
        rc, text = answers[min(len(calls), len(answers)) - 1]
        return subprocess.CompletedProcess(args, rc, stdout="", stderr=text)
    return cli, calls


def test_colab_new_waits_for_a_free_runtime(monkeypatch):
    cli, calls = _fake_cli([(1, REFUSAL), (1, REFUSAL), (0, "[colab] Session READY.")])
    monkeypatch.setattr(colab.Colab, "cli", cli)
    c = colab.Colab("s", None)
    c.new({"kind": "colab", "high_mem": True}, wait_until=time.time() + 60, retry_seconds=0)
    assert len(calls) == 3 and calls[0] == ("new", "-s", "s", "--high-mem")
    assert c.env["COLAB_CLI_ASSIGN_RETRIES"] == "1"


def test_colab_new_gives_up_after_the_wait(monkeypatch):
    cli, calls = _fake_cli([(1, REFUSAL)])
    monkeypatch.setattr(colab.Colab, "cli", cli)
    with pytest.raises(RuntimeError, match="no Colab runtime became free"):
        colab.Colab("s", None).new({"kind": "colab"}, wait_until=time.time() + 0.5, retry_seconds=0.2)
    assert len(calls) >= 2


def test_colab_new_fails_fast_on_other_errors(monkeypatch):
    cli, calls = _fake_cli([(1, "invalid_grant: Token has been expired or revoked.")])
    monkeypatch.setattr(colab.Colab, "cli", cli)
    with pytest.raises(RuntimeError, match="invalid_grant"):
        colab.Colab("s", None).new({"kind": "colab"}, wait_until=time.time() + 600, retry_seconds=0)
    assert len(calls) == 1
