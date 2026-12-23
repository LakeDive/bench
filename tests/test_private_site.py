"""The private GitHub install: its workflows, publishing to its results branch, and the login-protected site."""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml
from click.testing import CliRunner

from ldbench import private_site, profiles, publishing, request, site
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
    assert set(flows) == {"benchmark.yml", "request.yml", "site.yml"}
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
    assert "TRINO_" not in text and "__" not in text
    form = flow[True]["workflow_dispatch"]["inputs"]   # yaml reads the key `on` as True
    assert form["baseline"]["default"] == "latest" and form["change"]["default"] == ""
    assert flow["jobs"]["run"]["env"] == {"LDBENCH_OWN_PROFILES": "1", "LDBENCH_PROFILES_DIR": "profiles",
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


# ---------------------------------------------------------------- private-request


BODY = "### What are you testing?\n\n$(touch pwned)\n\n### Baseline\n\nexternal\n\n### Cluster profile\n\ntrino\n"


@pytest.fixture
def github(tmp_path, monkeypatch):
    """A stand-in for GitHub's API, and the workflow's environment for a new issue in a private install."""
    assert _init(tmp_path / "repo", "--profile", "trino").exit_code == 0

    class Api(BaseHTTPRequestHandler):
        permission, status, seen, comments = {"permission": "write"}, 200, [], []

        def _answer(self, status, body):
            self.send_response(status)
            self.send_header("Location", "/repos/acme/bench/collaborators/admin/permission")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            self.seen.append((self.path, self.headers["Authorization"]))
            self._answer(self.status, self.permission)

        def do_POST(self):
            self.comments.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))["body"]))
            self._answer(201, {})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Api)
    Thread(target=server.serve_forever, daemon=True).start()
    event = {"action": "opened", "sender": {"login": "alice"}, "repository": {"private": True, "full_name": "acme/bench"},
             "issue": {"number": 7, "title": "Benchmark: x", "body": BODY, "user": {"login": "alice"}}}

    def open_issue(**change):
        """(exit code, outputs of the step)"""
        for old in ("event.json", "output"):
            (tmp_path / old).unlink(missing_ok=True)
        (tmp_path / "event.json").write_text(json.dumps({**event, **change}))
        profiles.clusters.cache_clear()
        res = CliRunner().invoke(main, ["private-request", "--out", str(tmp_path / "request")], env={
            "GITHUB_EVENT_PATH": str(tmp_path / "event.json"), "GITHUB_REPOSITORY": "acme/bench",
            "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}", "GITHUB_TOKEN": "ghs_secret",
            "GITHUB_OUTPUT": str(tmp_path / "output"), "LDBENCH_OWN_PROFILES": "1",
            "LDBENCH_PROFILES_DIR": str(tmp_path / "repo" / "profiles")})
        assert "ghs_secret" not in res.output + str(Api.comments)
        out = (tmp_path / "output").read_text() if (tmp_path / "output").exists() else ""
        return res.exit_code, dict(line.split("=", 1) for line in out.splitlines())

    open_issue.api, open_issue.issue = Api, event["issue"]
    yield open_issue
    server.shutdown()
    profiles.clusters.cache_clear()


@pytest.mark.parametrize("permission", ["admin", "write"])
def test_a_writer_starts_a_run(github, permission):
    github.api.permission = {"permission": permission}
    code, out = github()
    assert code == 0 and out["status"] == "valid" and out["runner"] == "onprem-runner"
    assert github.api.seen == [("/repos/acme/bench/collaborators/alice/permission", "Bearer ghs_secret")]
    req = json.loads(out["request"])
    assert (req["targets"], req["profile"], req["issue"], req["requested_by"]) == (["external"], "trino", 7, "alice")
    assert req["publish"] is True and req["auto_approved"] is False
    [(path, comment)] = github.api.comments
    assert path == "/repos/acme/bench/issues/7/comments" and "at once" in comment


def test_a_profile_with_a_token_starts_from_the_form(github, tmp_path, monkeypatch):
    """The check has no Trino login: only the measuring step gets the secret of the profile."""
    monkeypatch.delenv("TRINO_TOKEN", raising=False)
    shutil.rmtree(tmp_path / "repo")
    assert _init(tmp_path / "repo", "--profile", "trino", "--login", "token").exit_code == 0
    code, out = github()
    assert code == 0 and out["status"] == "valid", out
    flow = yaml.safe_load((tmp_path / "repo" / ".github" / "workflows" / "benchmark.yml").read_text())
    with_token = [s["name"] for s in flow["jobs"]["run"]["steps"] if "TRINO_TOKEN" in s.get("env", {})]
    assert with_token == ["Run"]
    assert "TRINO_" not in (tmp_path / "repo" / ".github" / "workflows" / "request.yml").read_text()


@pytest.mark.parametrize(("status", "answer"), [
    (200, {"permission": "read"}), (200, {"permission": "none"}), (200, {"permission": "read", "role_name": "triage"}),
    (200, {"permission": "WRITE"}), (200, {"role_name": "admin"}), (200, []), (404, {"permission": "admin"}),
    (500, {"permission": "admin"}), (302, {"permission": "admin"})])
def test_without_write_access_nothing_starts(github, status, answer):
    """Also when GitHub does not answer the question."""
    github.api.status, github.api.permission = status, answer
    assert github() == (0, {"status": "refused"})
    [(_, comment)] = github.api.comments
    assert "write access" in comment


@pytest.mark.parametrize("change", [
    {"action": "edited"}, {"action": "labeled"}, {"action": "reopened"},
    {"sender": {"login": "mallory"}},
    {"repository": {"private": False, "full_name": "acme/bench"}}, {"repository": {"full_name": "acme/bench"}},
    {"repository": {"private": True, "full_name": "acme/other"}}])
def test_only_a_new_issue_of_the_person_who_asks(github, change):
    assert github(**change) == (0, {"status": "refused"})
    assert github.api.seen == [], "refused before GitHub is asked"


@pytest.mark.parametrize("login", ["helper[bot]", "../../orgs/acme", "", "a/b?x=1"])
def test_apps_and_odd_names_start_nothing(github, login):
    assert github(sender={"login": login}, issue={**github.issue, "user": {"login": login}}) == (0, {"status": "refused"})
    assert github.api.seen == []


def test_a_request_picks_only_what_the_repository_reviewed(github, tmp_path):
    """The machines of the hosted service, profiles that do not exist and targets the profile does not run."""
    for old, new in (("trino\n", "gh-standard\n"), ("trino\n", "../../x\n"), ("external", "pr:1"), ("external", "484")):
        assert old in BODY
        code, out = github(issue={**github.issue, "body": BODY.replace(old, new)})
        assert code == 2 and out["status"] == "invalid" and out["runner"] == ""
        assert "cannot run" in github.api.comments[-1][1]
    assert not (tmp_path / "pwned").exists() and not Path("pwned").exists()


def test_a_damaged_event_starts_nothing(github):
    code, out = github(issue={})
    assert code == 1 and "status" not in out


def test_request_workflow_runs_only_what_was_checked(flows):
    flow = flows["request.yml"][1]
    assert flow[True] == {"issues": {"types": ["opened"]}} and flow["permissions"] == {}
    jobs = flow["jobs"]
    assert {n: j["permissions"] for n, j in jobs.items()} == {
        "check": {"contents": "read", "issues": "write"}, "run": {"contents": "write"}, "report": {"issues": "write"}}
    assert jobs["run"]["if"] == "needs.check.outputs.status == 'valid'" and jobs["run"]["needs"] == "check"
    assert jobs["run"]["with"] == {"request": "${{ needs.check.outputs.request }}",
                                   "runner": "${{ needs.check.outputs.runner }}"}
    assert "secrets." not in json.dumps(jobs)
    # the request is checked again where it runs, against the same profiles
    run = flows["benchmark.yml"][1]["jobs"]["run"]
    [step] = [s for s in run["steps"] if s.get("name") == "Check the request"]
    assert step["env"]["REQ_JSON"] == "${{ inputs.request }}" and "from-json" in step["run"]
    # who checks a request, who runs it and who offers the choices know the same profiles: the repository's own
    [check] = [s for s in jobs["check"]["steps"] if s.get("id") == "request"]
    [build] = [s for s in flows["site.yml"][1]["jobs"]["build"]["steps"] if s.get("name") == "Build the site"]
    for env in (check["env"], run["env"], build["env"]):
        assert (env.get("LDBENCH_OWN_PROFILES"), env.get("LDBENCH_PROFILES_DIR")) == ("1", "profiles")


def test_own_profiles_only(tmp_path, monkeypatch):
    monkeypatch.setenv("LDBENCH_OWN_PROFILES", "1")
    for where in (tmp_path / "missing", profiles.DIR):   # no directory of its own: nothing to choose, not everything
        monkeypatch.setenv("LDBENCH_PROFILES_DIR", str(where))
        profiles.clusters.cache_clear()
        assert profiles.clusters() == {}
    monkeypatch.delenv("LDBENCH_OWN_PROFILES")
    profiles.clusters.cache_clear()
    assert "gh-standard" in profiles.clusters()


def test_the_form_has_every_field_of_the_request_page(tmp_path):
    """The page prefills fields by id, and the parser reads their labels."""
    assert _init(tmp_path, "--profile", "trino").exit_code == 0
    form = yaml.safe_load((tmp_path / ".github" / "ISSUE_TEMPLATE" / "benchmark.yml").read_text())
    labels = {f["id"]: f["attributes"]["label"] for f in form["body"]}
    page = (ROOT / "web" / "bench" / "src" / "pages" / "RequestPage.tsx").read_text()
    # the page writes the same labels as headings where a forge takes no fields (GitLab)
    headings = dict(re.findall(r"^  \['(\w+)', '([^']+)'\],$", page[:page.index("const sfsOf")], re.MULTILINE))
    assert len(headings) > 20 and headings == labels
    assert {label.lower() for label in labels.values()} == set(request.ISSUE_FIELDS) - {"publish results"}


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


def test_publish_never_replaces_a_run(tmp_path, remote):
    """The files come from another job. A repeated job may bring the same ones again; nothing else changes a run."""
    def publish(where):
        return CliRunner().invoke(main, ["publish-github", str(tmp_path / where), "--run-id", RUN])

    def head():
        return subprocess.run(["git", "-C", str(remote), "rev-parse", "results"], check=True, capture_output=True).stdout

    _run(tmp_path / "first")
    assert publish("first").exit_code == 0
    before = head()
    assert publish("first").exit_code == 0 and head() == before
    _run(tmp_path / "forged", queries=["faster"])
    (_run(tmp_path / "more") / "load.json").write_text("{}")
    for where in ("forged", "more"):
        res = publish(where)
        assert res.exit_code == 1 and "already has a run" in res.output and head() == before


def test_the_loser_of_two_publishers_of_one_id_does_not_report_success(tmp_path, remote, monkeypatch):
    """Another job publishes the id between our clone and our push."""
    _run(tmp_path / "earlier", "20261130-101500-abc123")
    assert CliRunner().invoke(main, ["publish-github", str(tmp_path / "earlier"), "--run-id", "20261130-101500-abc123"]).exit_code == 0
    theirs, ours = _run(tmp_path / "theirs", queries=["theirs"]), _run(tmp_path / "ours", queries=["ours"])
    real_run, url = publishing.run, f"file://{remote}"
    raced = []

    def run(cmd, **kwargs):
        if "push" in cmd and not raced:
            raced.append(True)
            publishing.push_results(theirs, url, False, replace=False)
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(publishing, "run", run)
    monkeypatch.setattr(publishing.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="failed to push"):
        publishing.push_results(ours, url, False, replace=False)
    stored = subprocess.run(["git", "-C", str(remote), "show", f"results:runs/{RUN}/result.json.gz"], check=True, capture_output=True)
    assert json.loads(gzip.decompress(stored.stdout))["queries"] == ["theirs"]
    raced.clear()   # another id at the same moment: both get in
    other = _run(tmp_path / "other", "20261203-101500-abc123")
    theirs = _run(tmp_path / "third", "20261204-101500-abc123")
    publishing.push_results(other, url, False, replace=False)
    assert {p.split("/")[1] for p in _published(remote)} >= {"20261203-101500-abc123", "20261204-101500-abc123"}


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
def app(tmp_path, monkeypatch):
    d = tmp_path / "app"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html>")
    (d / "assets" / "index.js").write_text("1")
    (d / "_headers").write_text("/data/*\n  Access-Control-Allow-Origin: *\n")
    (d / "_redirects").write_text("/* /index.html 200\n")
    (tmp_path / "mcp" / "dist").mkdir(parents=True)
    (tmp_path / "mcp" / "dist" / "index.js").write_text("export const siteMcp = null;\n")
    monkeypatch.setattr(private_site, "APP", tmp_path)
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
    assert cfg["vars"] == {"ACCESS_TEAM_DOMAIN": "https://example.cloudflareaccess.com", "ACCESS_AUD": "a" * 64,
                           "LAKEDIVE_RESULTS_SOURCE": private_site.repository_source("github.com", "acme/bench"),
                           "LAKEDIVE_SITE_ADDRESS": "bench.example.com", "LAKEDIVE_RUNS": "0"}
    assert cfg["observability"]["logs"]["invocation_logs"] is False
    assert (out / cfg["main"]).read_text() == (private_site.TEMPLATES / "private-site" / "worker.mjs").read_text()
    assert (out / "mcp.mjs").read_text() == "export const siteMcp = null;\n", "next to the Worker, not in public/"
    # the rules of the public site (open CORS, public caching) stay out, and the Worker is not a public file
    assert {p.name for p in (out / "public").iterdir()} == {"index.html", "assets", "data"}
    index = json.loads((out / "public" / "data" / "index.json").read_text())
    assert index["repo"] == "acme/bench"
    assert index["forge"] == {"provider": "github", "repo_url": "https://github.com/acme/bench", "new_issue": None,
                              "run_workflow": "https://github.com/acme/bench/actions/workflows/benchmark.yml"}


def test_site_offers_the_form_when_its_workflow_is_there(tmp_path, app, results, monkeypatch):
    assert _init(tmp_path / "repo").exit_code == 0
    monkeypatch.chdir(tmp_path / "repo")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/bench")
    private_site.build(tmp_path / "out", {**SETTINGS, "GITHUB_REPOSITORY": "acme/bench"}, results, app)
    index = json.loads((tmp_path / "out" / "public" / "data" / "index.json").read_text())
    assert index["forge"] == {"provider": "github", "repo_url": "https://github.com/acme/bench", "writers_start": True,
                              "new_issue": "https://github.com/acme/bench/issues/new?template=benchmark.yml"}


def test_no_site_without_its_mcp_server(tmp_path, app, results):
    (tmp_path / "mcp" / "dist" / "index.js").unlink()
    with pytest.raises(private_site.InstallError, match="no MCP server"):
        private_site.build(tmp_path / "out", SETTINGS, results, app)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("codes", "ok"), [
    ("302 302", True), ("401 401", True), ("403 403", True), ("200 302", False), ("302 200", False), ("401 405", False)])
def test_deploy_fails_when_the_site_answers_without_a_login(tmp_path, codes, ok):
    """The last step of the site workflow, with a curl that gives these answers for the data and for /mcp."""
    flow = yaml.safe_load((private_site.TEMPLATES / "github-site.yml").read_text())
    step = flow["jobs"]["deploy"]["steps"][-1]["run"]
    data, mcp = codes.split()
    (tmp_path / "curl").write_text(f'#!/bin/sh\ncase "$*" in *bench.example.com/mcp) echo {mcp} ;; *) echo {data} ;; esac\n')
    (tmp_path / "sleep").write_text("#!/bin/sh\n")
    for name in ("curl", "sleep"):
        (tmp_path / name).chmod(0o755)
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", step], check=False, env={
        "PATH": f"{tmp_path}:{os.environ['PATH']}", "SITE": "bench.example.com", "GITHUB_STEP_SUMMARY": str(tmp_path / "s")})
    assert (r.returncode == 0) is ok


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


def test_the_worker_lists_its_runs_within_cloudflares_limits():
    """5 KB for a variable, 64 variables for a Worker: https://developers.cloudflare.com/workers/platform/limits/"""
    runs = [f"runs/{i}" for i in range(private_site.HASHES_PER_VAR * private_site.MAX_HASH_VARS + 1)]
    for count in (0, 1, 600, 601, len(runs) - 1):
        found = private_site.run_variables(runs[:count])
        assert found["LAKEDIVE_RUNS"] == str(count) and len(private_site.run_hashes(found)) == count
        assert len(found) + 4 <= 64 and all(len(k) + len(v) <= 5000 for k, v in found.items())
    assert private_site.HASH_CHARS * 6 >= 48   # bits
    with pytest.raises(private_site.InstallError, match="30001 runs, and a site takes up to 30000"):
        private_site.run_variables(runs)
    # a list that is not whole is no list
    whole = private_site.run_variables(runs[:1300])
    assert private_site.run_hashes({k: v for k, v in whole.items() if k != "LAKEDIVE_RUNS_2"}) is None
    assert private_site.run_hashes(whole | {"LAKEDIVE_RUNS_3": whole["LAKEDIVE_RUNS_3"][:-8]}) is None
    assert private_site.run_hashes(whole | {"LAKEDIVE_RUNS_3": whole["LAKEDIVE_RUNS_3"][:-1]}) is None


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
