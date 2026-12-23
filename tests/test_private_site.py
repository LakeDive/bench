"""The private GitHub install: its workflows, publishing to its results branch, and the login-protected site."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from ldbench import private_site, site
from ldbench.cli import main

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/lakedive/bench:v9.9.9"
RUN = "20261201-101500-abc123"
SETTINGS = {
    "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef" * 2,
    "LAKEDIVE_SITE_NAME": "bench-private",
    "LAKEDIVE_SITE_DOMAIN": "bench.example.com",
    "LAKEDIVE_ACCESS_TEAM": "example.cloudflareaccess.com",
    "LAKEDIVE_ACCESS_AUD": "a" * 64,
}


def test_worker_login_check():
    """tests/private_site_worker.test.mjs: valid, missing, expired, foreign and forged tokens, missing settings."""
    node = shutil.which("node")
    if not node:
        assert not os.environ.get("CI"), "CI must run the Worker tests"
        pytest.skip("node is not installed")
    r = subprocess.run([node, "--test", str(ROOT / "tests" / "private_site_worker.test.mjs")], capture_output=True,
                       text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


# ---------------------------------------------------------------- init-onprem --provider github


def _init(out: Path, *args: str):
    return CliRunner().invoke(main, ["init-onprem", "--provider", "github", "--host", "https://trino.internal",
                                     "--out", str(out), *args])


@pytest.fixture
def flows(tmp_path):
    res = _init(tmp_path, "--image", IMAGE, "--profile", "prod-trino")
    assert res.exit_code == 0, res.output
    # yaml reads the key `on` as True
    return {p.name: (p.read_text(), yaml.safe_load(p.read_text())) for p in
            (tmp_path / ".github" / "workflows").iterdir()}


def _steps(flow):
    return [(job, step) for job, j in flow["jobs"].items() for step in j.get("steps", [])]


def test_workflows_pin_the_image_and_wrangler(flows):
    assert set(flows) == {"benchmark.yml", "site.yml"}
    for text, flow in flows.values():
        assert "__" not in text
        for job in flow["jobs"].values():
            assert job.get("container", IMAGE) == IMAGE
        for _, step in _steps(flow):
            assert re.fullmatch(r"actions/[a-z-]+@v\d+", step.get("uses", "actions/x@v1"))
    # wrangler is installed before the step that has the Cloudflare token, so no install script can read it
    deploy = flows["site.yml"][1]["jobs"]["deploy"]
    assert "env" not in deploy
    install, run = (next(i for i, s in enumerate(deploy["steps"]) if part in s.get("run", ""))
                    for part in (f" wrangler@{private_site.WRANGLER_VERSION}", "bin/wrangler\" deploy"))
    assert install < run and "npx" not in flows["site.yml"][0]
    assert [i for i, s in enumerate(deploy["steps"]) if "CLOUDFLARE_API_TOKEN" in str(s.get("env"))] == [run]
    env = next(s["env"] for _, s in _steps(flows["benchmark.yml"][1]) if s.get("name") == "Check the request")
    assert env["REQ_PROFILE"] == "prod-trino" and env["REQ_BASELINE"] == "external"


def test_workflows_default_to_this_release(tmp_path):
    from ldbench import __version__

    assert _init(tmp_path).exit_code == 0
    assert f"container: ghcr.io/lakedive/bench:v{__version__}\n" in \
        (tmp_path / ".github" / "workflows" / "site.yml").read_text()


def test_workflow_permissions_and_secrets(flows):
    """Least permissions, and each secret only where it is used: the measuring job has neither the push token nor the
    Cloudflare token."""
    bench, site_flow = flows["benchmark.yml"][1], flows["site.yml"][1]
    assert bench["permissions"] == site_flow["permissions"] == {}
    assert {n: j["permissions"] for n, j in bench["jobs"].items()} == {
        "run": {"contents": "read"}, "publish": {"contents": "write"}, "site": {"contents": "read"}}
    assert {n: j["permissions"] for n, j in site_flow["jobs"].items()} == {
        "build": {"contents": "read"}, "deploy": {}}

    def users(flow, needle):
        return {n for n, j in flow["jobs"].items() if needle in json.dumps(j)}

    assert users(bench, "secrets.TRINO_PASSWORD") == {"run"}
    assert users(bench, "github.token") == {"publish"}
    assert users(bench, "CLOUDFLARE_API_TOKEN") == {"site"}
    assert users(site_flow, "CLOUDFLARE_API_TOKEN") == {"deploy"}
    assert "LDBENCH" not in json.dumps(site_flow["jobs"]["deploy"]) and "container" not in site_flow["jobs"]["deploy"]
    for flow in (bench, site_flow):
        for _, step in _steps(flow):
            if step.get("uses", "").startswith("actions/checkout"):
                assert step["with"]["persist-credentials"] is False


def test_nothing_is_pasted_into_a_script(flows):
    """Inputs, variables, outputs and secrets reach scripts through env only."""
    for _, flow in flows.values():
        for _, step in _steps(flow):
            assert "${{" not in step.get("run", "")


def test_public_repository_stops_first(flows):
    for name, job in (("benchmark.yml", "run"), ("site.yml", "build")):
        first = flows[name][1]["jobs"][job]["steps"][0]
        assert first["env"] == {"PRIVATE": "${{ github.event.repository.private }}"}
        for value, code in (("true", 0), ("false", 1), ("", 1)):
            r = subprocess.run(["bash", "-ec", first["run"]], env={**os.environ, "PRIVATE": value}, check=False,
                               capture_output=True)
            assert r.returncode == code, value


@pytest.mark.parametrize("args", [
    ["--version", "latest"], ["--image", "ghcr.io/lakedive/bench"], ["--image", "registry.internal:5000/lakedive/bench"],
    ["--image", "x:v1\n    env: {A: b}"], ["--profile", "a b"], ["--profile", "../x"], ["--profile", "x\ny: z"]])
def test_bad_image_or_profile_writes_nothing(tmp_path, args):
    res = _init(tmp_path / "repo", *args)
    assert res.exit_code != 0
    assert not (tmp_path / "repo").exists()


def test_workflows_of_a_kubernetes_profile(tmp_path):
    """The form names the targets; the kubeconfig and the registry login reach the measuring step only, which cannot
    build code under test; the step that cleans up after it has the kubeconfig too."""
    def init(out, *args):
        return CliRunner().invoke(main, ["init-onprem", "--provider", "github", "--profile", "k8s", "--image", IMAGE,
                                         "--kubernetes-namespace", "bench", "--out", str(out), *args])

    res = init(tmp_path, "--image-registry", "registry.example.com:5000/mirror")
    assert res.exit_code == 0, res.output
    text = (tmp_path / ".github" / "workflows" / "benchmark.yml").read_text()
    flow = yaml.safe_load(text)
    assert "TRINO_PASSWORD" not in text and "__" not in text
    form = flow[True]["workflow_dispatch"]["inputs"]   # yaml reads the key `on` as True
    assert form["baseline"]["default"] == "latest" and form["change"]["default"] == ""
    assert flow["jobs"]["run"]["env"] == {"LDBENCH_PROFILES_DIR": "profiles",
                                          "LDBENCH_IMAGE_REGISTRY": "registry.example.com:5000/mirror"}
    steps = {s.get("name"): s.get("env") or {} for _, s in _steps(flow)}
    assert steps["Check the request"]["REQ_BASELINE"] == "${{ inputs.baseline }}"
    assert steps["Check the request"]["REQ_CHANGE"] == "${{ inputs.change }}"
    assert steps["Run"] == {"LDBENCH_KUBECONFIG": "${{ secrets.LDBENCH_KUBECONFIG }}",
                            "DOCKER_AUTH_CONFIG": "${{ secrets.DOCKER_AUTH_CONFIG }}", "LDBENCH_NO_BUILDS": "1"}
    clean = "Remove what a cancelled run left in the namespace"
    assert steps[clean] == {"LDBENCH_KUBECONFIG": "${{ secrets.LDBENCH_KUBECONFIG }}"}
    assert [n for n, env in steps.items() if "secrets." in str(env)] == ["Run", clean]
    [step] = [s for _, s in _steps(flow) if s.get("name") == clean]
    assert step["if"] == "always()" and step["run"] == "ldbench request cleanup --stop"
    [run] = [s for _, s in _steps(flow) if s.get("name") == "Run"]
    assert run["run"].startswith("exec ldbench request run ")
    assert all("${{" not in s.get("run", "") for _, s in _steps(flow))

    assert init(tmp_path / "bad", "--image-registry", "x\n    env: {A: b}").exit_code != 0
    assert init(tmp_path / "bad", "--host", "https://trino.internal").exit_code != 0
    assert not (tmp_path / "bad").exists()


# ---------------------------------------------------------------- publish-github


def _run(artifact: Path, run_id: str = RUN, **result) -> Path:
    d = artifact / run_id
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"run_id": run_id, **result}))
    (d / "summary.md").write_text("summary")
    return d


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A bare repository that stands in for the install's repository on GitHub."""
    bare = tmp_path / "server" / "acme" / "bench.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    monkeypatch.setenv("GITHUB_SERVER_URL", f"file://{tmp_path / 'server'}")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/bench")
    # publish() signs git in through the environment of its own process: undo it after the test
    for key in ("GITHUB_TOKEN", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TERMINAL_PROMPT"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    return bare


def _published(bare: Path) -> list[str]:
    return subprocess.run(["git", "-C", str(bare), "ls-tree", "-r", "--name-only", "results"], check=True,
                          capture_output=True, text=True).stdout.split()


def test_publish_creates_and_extends_the_results_branch(tmp_path, remote):
    second = "20261202-101500-abc123"
    _run(tmp_path / "artifact")
    _run(tmp_path / "artifact", second)
    for run_id in (RUN, second):
        res = CliRunner().invoke(main, ["publish-github", str(tmp_path / "artifact"), "--run-id", run_id])
        assert res.exit_code == 0, res.output
    assert _published(remote) == [f"runs/{r}/{f}" for r in (RUN, second) for f in ("result.json.gz", "summary.md")]


@pytest.mark.parametrize("run_id", ["../../etc", "", "a/b/c/d/e", "-rf-------", "20261201-101500-other1"])
def test_publish_refuses_unexpected_run_ids(tmp_path, remote, run_id):
    _run(tmp_path / "artifact")
    res = CliRunner().invoke(main, ["publish-github", str(tmp_path / "artifact"), "--run-id", run_id])
    assert res.exit_code == 1 and "run" in res.output


def test_publish_refuses_links_and_foreign_results(tmp_path, remote):
    d = _run(tmp_path / "a")
    (d / "load.json").symlink_to("/proc/self/environ")
    with pytest.raises(private_site.InstallError, match="links are not allowed"):
        private_site.publish(tmp_path / "a", RUN)
    d = _run(tmp_path / "b")
    (d / "result.json").write_text('{"run_id": "another-run"}')
    with pytest.raises(private_site.InstallError, match="another run"):
        private_site.publish(tmp_path / "b", RUN)


def test_token_is_only_in_the_environment(tmp_path, remote, monkeypatch, caplog):
    """No command line and no log line of publishing or of reading results carries the token."""
    commands = []
    real = subprocess.run

    def spy(cmd, *a, **kw):
        commands.append((cmd, kw.get("env") or os.environ.copy()))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_secret")
    basic = private_site.git_env("https://github.com", "ghs_secret")["GIT_CONFIG_VALUE_0"].split()[-1]
    _run(tmp_path / "artifact")
    with caplog.at_level("DEBUG"):
        assert private_site.fetch_results(tmp_path / "before") is False
        private_site.publish(tmp_path / "artifact", RUN)
    push = next(env for cmd, env in commands if "push" in cmd)
    assert basic in push["GIT_CONFIG_VALUE_0"] and push["GIT_CONFIG_KEY_0"].endswith("/.extraheader")
    seen = " ".join(str(c) for c, _ in commands) + caplog.text
    assert "ghs_secret" not in seen and basic not in seen


def test_unreadable_results_are_not_an_empty_site(tmp_path, remote):
    assert private_site.fetch_results(tmp_path / "none") is False
    shutil.rmtree(remote)
    with pytest.raises(private_site.InstallError, match="cannot read the results branch"):
        private_site.fetch_results(tmp_path / "gone")


# ---------------------------------------------------------------- private-site


@pytest.fixture
def app(tmp_path):
    d = tmp_path / "app"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html>")
    (d / "assets" / "index.js").write_text("1")
    (d / "_headers").write_text("/data/*\n  Access-Control-Allow-Origin: *\n")
    (d / "_redirects").write_text("/* /index.html 200\n")
    return d


@pytest.fixture
def results(tmp_path):
    d = tmp_path / "results-branch"
    (d / "runs").mkdir(parents=True)
    return d


def test_site_runs_the_login_check_before_every_file(tmp_path, app, results):
    out = tmp_path / "out"
    res = CliRunner().invoke(main, ["private-site", "--out", str(out), "--results", str(results), "--site-dir",
                                    str(app)], env={**SETTINGS, "GITHUB_REPOSITORY": "acme/bench"})
    assert res.exit_code == 0, res.output
    cfg = json.loads((out / "wrangler.json").read_text())
    assert cfg["assets"]["run_worker_first"] is True
    assert cfg["workers_dev"] is False and cfg["preview_urls"] is False
    assert cfg["routes"] == [{"pattern": "bench.example.com", "custom_domain": True}]
    assert (cfg["name"], cfg["account_id"]) == ("bench-private", SETTINGS["CLOUDFLARE_ACCOUNT_ID"])
    assert cfg["vars"] == {"ACCESS_TEAM_DOMAIN": "https://example.cloudflareaccess.com", "ACCESS_AUD": "a" * 64}
    assert cfg["observability"]["logs"]["invocation_logs"] is False
    assert (out / cfg["main"]).read_text() == (private_site.TEMPLATES / "private-site" / "worker.mjs").read_text()
    # the rules of the public site (open CORS, public caching) stay out, and the Worker is not a public file
    assert {p.name for p in (out / "public").iterdir()} == {"index.html", "assets", "data"}
    index = json.loads((out / "public" / "data" / "index.json").read_text())
    assert index["repo"] == "acme/bench"
    assert index["forge"] == {"provider": "github", "repo_url": "https://github.com/acme/bench", "new_issue": None,
                              "run_workflow": "https://github.com/acme/bench/actions/workflows/benchmark.yml"}


@pytest.mark.parametrize("key", sorted(SETTINGS))
def test_missing_setting_stops_the_build(tmp_path, app, results, key):
    for value in ("", "not valid!"):
        with pytest.raises(private_site.InstallError, match=key):
            private_site.build(tmp_path / "out", {**SETTINGS, key: value}, results, app)
    assert not (tmp_path / "out").exists()


def test_every_missing_setting_is_named_at_once():
    with pytest.raises(private_site.InstallError) as e:
        private_site.settings({})
    assert all(key in str(e.value) for key in SETTINGS)


@pytest.mark.parametrize(("key", "value"), [
    ("LAKEDIVE_SITE_DOMAIN", "bench-private.example.workers.dev"), ("LAKEDIVE_SITE_DOMAIN", "bench.pages.dev"),
    ("LAKEDIVE_SITE_DOMAIN", "*.example.com"), ("LAKEDIVE_SITE_DOMAIN", "https://bench.example.com"),
    ("LAKEDIVE_SITE_DOMAIN", "bench.example.com/x"), ("LAKEDIVE_ACCESS_TEAM", "https://evil.example"),
    ("LAKEDIVE_ACCESS_TEAM", "http://example.cloudflareaccess.com"),
    ("LAKEDIVE_ACCESS_TEAM", "cloudflareaccess.com.evil.example"), ("LAKEDIVE_ACCESS_AUD", "A" * 64)])
def test_wrong_settings_are_refused(key, value):
    with pytest.raises(private_site.InstallError, match=key):
        private_site.settings({**SETTINGS, key: value})


def test_team_domain_with_or_without_https():
    for value in ("example.cloudflareaccess.com", "https://example.cloudflareaccess.com/"):
        s = private_site.settings({**SETTINGS, "LAKEDIVE_ACCESS_TEAM": value})
        assert s["team"] == "https://example.cloudflareaccess.com"


def test_files_over_the_limit_are_named(tmp_path):
    big = tmp_path / "runs" / RUN / "profiles" / "q01.html"
    big.parent.mkdir(parents=True)
    with big.open("wb") as f:
        f.truncate(private_site.MAX_ASSET_BYTES)
    assert private_site.check_assets(tmp_path) == 1
    with big.open("wb") as f:
        f.truncate(private_site.MAX_ASSET_BYTES + 1)
    with pytest.raises(private_site.InstallError, match=rf"25 MiB.*\n.*runs/{RUN}/profiles/q01.html \(25.0 MiB\)"):
        private_site.check_assets(tmp_path)


def test_too_many_files_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(private_site, "MAX_ASSETS", 2)
    for i in range(3):
        (tmp_path / f"{i}.json").write_text("1")
    with pytest.raises(private_site.InstallError, match="3 files"):
        private_site.check_assets(tmp_path)


# ---------------------------------------------------------------- other installs


def test_other_sites_open_requests_as_before(monkeypatch):
    for key in ("CI_PROJECT_URL", "LDBENCH_PROVIDER", "LDBENCH_REPO_URL", "GITHUB_SERVER_URL", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(key, raising=False)
    url = "https://github.com/LakeDive/bench"
    assert site._forge() == {"provider": "github", "repo_url": url,
                             "new_issue": f"{url}/issues/new?template=benchmark.yml"}
    monkeypatch.setenv("CI_PROJECT_URL", "https://gitlab.example/data/bench")
    assert site._forge() == {"provider": "gitlab", "repo_url": "https://gitlab.example/data/bench",
                             "new_issue": "https://gitlab.example/data/bench/-/issues/new?issuable_template=benchmark"}
