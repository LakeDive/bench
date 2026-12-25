"""`ldbench publish-private-site`: npm, node and wrangler are stand-ins that write down how they were started, git is
the real one, and GitHub, GitLab and the deployed site are local HTTP servers. Nothing reaches the internet."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from click.testing import CliRunner

from ldbench import private_publish as pp
from ldbench import private_site, publishing
from ldbench import site as site_data
from ldbench.cli import main

ROOT = Path(__file__).resolve().parents[1]
RUN, SECOND, THIRD = "20261201-101500-abc123", "20261202-101500-abc123", "20261203-101500-abc123"
GIT = shutil.which("git")   # the tests' own calls; "git" is a stand-in that writes them down first
REPO = "https://github.com/acme/bench-results"
TEAM = "https://example.cloudflareaccess.com"
SETTINGS = {
    "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef" * 2,
    "LAKEDIVE_SITE_NAME": "bench-private",
    "LAKEDIVE_SITE_DOMAIN": "bench.example.com",
    "LAKEDIVE_ACCESS_TEAM": "example.cloudflareaccess.com",
    "LAKEDIVE_ACCESS_AUD": "a" * 64,
}
TOKENS = {"CLOUDFLARE_API_TOKEN": "cf-secret-1", "GITHUB_TOKEN": "gh-secret-2", "GITLAB_TOKEN": "gl-secret-3"}
OTHERS = {"CF_API_TOKEN": "other-secret-4", "CLOUDFLARE_API_KEY": "other-secret-5", "TRINO_PASSWORD": "other-secret-6"}

# Every stand-in program: writes down its arguments, its environment and whether a token is in a file next to it.
PROGRAM = """#!{python}
import json, os, sys
from pathlib import Path
place = Path({place!r})
name, args = Path(sys.argv[0]).name, sys.argv[1:]
files = [p for p in Path.cwd().rglob("*") if p.is_file()] if name == "wrangler" else []
leaks = [str(p) for p in files if b"-secret-" in p.read_bytes()]
with open(place / "started.jsonl", "a") as f:
    f.write(json.dumps({{"program": name, "args": args, "env": dict(os.environ), "leaks": leaks}}) + "\\n")
def program(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(Path(__file__).read_text())
    path.chmod(0o755)
"""
NODE = 'print("{version}")\n'
NPM = """
if args[0] == "ci":
    if (place / "npm-ci-fails").exists():
        sys.exit("npm ERR! network")
    for tool in ("esbuild", "wrangler"):
        program(Path("node_modules/.bin") / tool)
elif args == ["run", "build"]:
    Path("dist/assets").mkdir(parents=True)
    Path("dist/assets/index-test.js").write_text("console.log('ok');")
    Path("dist/index.html").write_text("<!doctype html>")
    Path("dist/_headers").write_text("/data/*")
if (place / "npm-fails").exists():
    sys.exit("npm ERR! network")
"""
TOOLS = """
if name == "esbuild":
    out = Path(next(a for a in args if a.startswith("--outfile=")).removeprefix("--outfile="))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("export const siteMcp = null;")
if name == "wrangler":
    state = place / "worker.json"        # the deployed Worker
    canned = place / "canned.json"       # answers that a test sets
    said = json.loads(canned.read_text()) if canned.exists() else {}
    what = " ".join(args[:2])
    if args[0] == "deploy" and "--dry-run" not in args:
        config = json.loads(Path("wrangler.json").read_text())
        fails = said.get("deploy " + config["main"])
        if fails == "error":
            sys.exit("X [ERROR] A request to the Cloudflare API failed.")
        if fails != "nothing":
            state.write_text(json.dumps(config))
            if fails == "address":   # the Worker is there, and then its address is not
                sys.exit("X [ERROR] Publishing to Custom Domain was skipped, fix conflict and try again")
            (place / "address.json").write_text(json.dumps([config["routes"][0]["pattern"], config["name"]]))
            with open(os.environ["WRANGLER_OUTPUT_FILE_PATH"], "a") as f:
                f.write('{"type":"wrangler-session","version":1}\\n{"type":"deploy","version":1}\\n')
    elif what in said:
        code, out, err = said[what]
        sys.stdout.write(out)
        sys.stderr.write(err)
        sys.exit(code)
    elif what == "deployments status":
        if not state.exists():
            sys.exit("X [ERROR] A request to the Cloudflare API (/accounts/0/workers/scripts/x/deployments) failed."
                     "\\n\\n  This Worker does not exist on your account. [code: 10007]")
        print(json.dumps({"id": "d1", "source": "wrangler", "strategy": "percentage", "author_email": "a@example.com",
                          "versions": [{"version_id": "11111111-2222-3333-4444-555555555555", "percentage": 100}]}, indent=2))
    elif what == "versions view":
        found = json.loads(state.read_text())["vars"]
        print(json.dumps({"id": args[2], "number": 1, "metadata": {}, "resources": {"script": {}, "script_runtime": {},
              "bindings": [{"type": "assets", "name": "ASSETS"},
                           *({"type": "plain_text", "name": k, "text": v} for k, v in found.items())]}}, indent=2))
"""


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _run(folder: Path, run_id: str = RUN, **result) -> Path:
    d = folder / run_id
    d.mkdir(parents=True)
    r = {"run_id": run_id, "name": "x", "started_at": "2026-12-01T10:15:00Z", "machine": {"display": "4 cores", "fingerprint": "f"},
         "benchmark": {"name": "tpch", "title": "TPC-H", "scale_factor": 1, "layout": "default"}, "configurations": [], "queries": []}
    (d / "result.json").write_text(json.dumps({**r, **result}))
    (d / "summary.md").write_text("summary")
    return d


class World:
    """The computer, the results repository, the two APIs, Cloudflare and the site."""

    def __init__(self, tmp: Path):
        self.tmp, self.place, self.bin = tmp, tmp / "place", tmp / "bin"
        self.bare = tmp / "server" / "acme" / "bench-results.git"
        self.visibility = {"visibility": "private", "full_name": "acme/bench-results",
                           "path_with_namespace": "acme/bench-results"}
        self.api_status, self.api_seen = 200, []
        self.answers = {
            "": (302, f"{TEAM}/cdn-cgi/access/login/x"),
            "index.html": (302, f"{TEAM}/cdn-cgi/access/login/x"),
            "data/index.json": (302, f"{TEAM}/cdn-cgi/access/login/x"),
            "data/runs.json": (302, f"{TEAM}/cdn-cgi/access/login/x"),
            "data/meta.json": (302, f"{TEAM}/cdn-cgi/access/login/x"),
            "mcp": (401, ""),
        }
        self.default_answer = (302, f"{TEAM}/cdn-cgi/access/login/x")
        self.asked: list[tuple[str, str | None]] = []
        self.terminal = True
        self.cloudflare, self.cloudflare_seen = None, []   # (status, answer) instead of the usual one
        self.access_apps = None   # (status, answer) override for /access/apps
        self.access_policies = None   # (status, answer) override for /access/apps/<id>/policies

    def program(self, name: str, body: str) -> None:
        text = PROGRAM.format(python=sys.executable, place=str(self.place)) + body
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def say(self, **answers) -> None:
        (self.place / "canned.json").write_text(json.dumps({k.replace("_", " "): v for k, v in answers.items()}))

    def started(self, program: str | None = None) -> list[dict]:
        log = self.place / "started.jsonl"
        found = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [p for p in found if program in (None, p["program"])]

    def worker(self) -> dict | None:
        state = self.place / "worker.json"
        return json.loads(state.read_text()) if state.exists() else None

    def deploys(self) -> list[dict]:
        return [p for p in self.started("wrangler") if p["args"][0] == "deploy" and "--dry-run" not in p["args"]]

    def published(self) -> list[str]:
        env = {"PATH": os.environ["PATH"], "HOME": "/nowhere"}
        r = subprocess.run([GIT, "-C", str(self.bare), "ls-tree", "-r", "--name-only", "results"], check=False,
                           capture_output=True, text=True, env=env)
        return sorted({p.split("/")[1] for p in r.stdout.split() if p.startswith("runs/")})

    def __call__(self, *args, code: int | None = 0):
        res = CliRunner().invoke(main, ["publish-private-site", *map(str, args)])
        assert code is None or res.exit_code == code, (res.exit_code, res.output, res.exception)
        return res


@pytest.fixture
def world(tmp_path, monkeypatch, caplog):
    w = World(tmp_path)
    w.place.mkdir()
    w.bin.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(w.bare)], check=True)
    w.program("node", NODE.format(version="v22.19.0"))
    w.program("npm", NPM + TOOLS)
    # the servers of the tests. `git remote get-url` answers without them, so that it shows what git would really use
    hosts = ("https://github.com/acme/", "https://gitlab.com/acme/", "https://git.example.com/acme/",
             "git@github.com:acme/", "git@git.example.com:acme/")
    servers = [a for u in hosts for a in ("-c", f"url.file://{tmp_path}/server/acme/.insteadOf={u}")]
    w.program("git", f"os.execv({GIT!r}, ['git', *([] if 'get-url' in args else {servers!r}), *args])\n")

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/cloudflare/"):
                return self.cloudflare()
            w.api_seen.append((self.path, self.headers["Authorization"]))
            self.send_response(w.api_status)
            self.send_header("Location", self.path)
            self.end_headers()
            self.wfile.write(json.dumps(w.visibility).encode())

        def cloudflare(self):
            """Workers domains & Access apps/policies APIs."""
            if "/access/apps" in self.path:
                from urllib.parse import parse_qs, urlsplit
                qs = parse_qs(urlsplit(self.path).query)
                page = int(qs.get("page", ["1"])[0])
                if "/policies" in self.path:
                    default_pol = [{"id": "p1", "decision": "allow",
                                    "include": [{"email_domain": {"domain": "acme.com"}}]}]
                    if callable(w.access_policies):
                        status, answer = w.access_policies(page)
                    else:
                        status, answer = w.access_policies or (
                            200, {"success": True, "errors": [], "messages": [], "result": default_pol})
                else:
                    default_app = [{
                        "id": "app-1",
                        "aud": "a" * 64,
                        "type": "self_hosted",
                        "domain": os.environ.get("LAKEDIVE_SITE_DOMAIN", "bench.example.com"),
                        "policies": [{"id": "p1", "decision": "allow",
                                      "include": [{"email_domain": {"domain": "acme.com"}}]}],
                    }]
                    if callable(w.access_apps):
                        status, answer = w.access_apps(page)
                    else:
                        status, answer = w.access_apps or (
                            200, {"success": True, "errors": [], "messages": [], "result": default_app})
                self.send_response(status)
                self.send_header("Location", self.path)
                self.end_headers()
                self.wfile.write(answer.encode() if isinstance(answer, str) else json.dumps(answer).encode())
                return
            w.cloudflare_seen.append((self.path, self.headers["Authorization"]))
            file, asked = w.place / "address.json", self.path.partition("hostname=")[2]
            hostname, service = json.loads(file.read_text()) if file.exists() else (None, None)
            found = [{"id": "d", "zone_name": "example.com", "hostname": hostname, "service": service,
                      "environment": "production", "enabled": True}] if hostname == asked else []
            status, answer = w.cloudflare or (200, {"success": True, "errors": [], "messages": [], "result": found})
            self.send_response(status)
            self.send_header("Location", self.path)
            self.end_headers()
            self.wfile.write(answer.encode() if isinstance(answer, str) else json.dumps(answer).encode())

        def log_message(self, *args):
            pass

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            w.asked.append((self.path, self.headers["Authorization"]))
            answers = w.answers(w.worker()) if callable(w.answers) else w.answers
            key = self.path.lstrip("/")
            status, location = answers.get(key, w.default_answer)
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.end_headers()
            self.wfile.write(b"x")

        def log_message(self, *args):
            pass

    (api, api_url), (site, w.url) = _serve(Api), _serve(Site)
    monkeypatch.setattr(pp, "SERVICES", tuple(dataclasses.replace(s, api=f"{api_url}/{s.tool}/") for s in pp.SERVICES))
    monkeypatch.setattr(pp, "address", lambda s: w.url)
    monkeypatch.setattr(pp, "CLOUDFLARE_API", f"{api_url}/cloudflare/")
    monkeypatch.setattr(pp, "terminal", lambda: w.terminal)
    monkeypatch.setattr(site_data, "_build_meta", lambda out, runs=None: {})   # slow, and the same for every site
    for name, value in (("SETTLE_S", 0), ("RETRY_S", 0.01), ("CHECK_S", 0.1)):
        monkeypatch.setattr(pp, name, value)
    # the command changes its environment: give it a small one, and put the old one back after the test
    config = tmp_path / "gitconfig"
    config.write_text("")
    before = dict(os.environ)
    for key in list(os.environ):
        if key not in ("PYTEST_CURRENT_TEST", "TMPDIR"):
            del os.environ[key]
    os.environ.update({"PATH": f"{w.bin}:{before['PATH']}", "HOME": str(tmp_path / "home"), "NO_PROXY": "*",
                       "GIT_CONFIG_GLOBAL": str(config), **SETTINGS, **TOKENS, **OTHERS})
    caplog.set_level("DEBUG")
    try:
        yield w
    finally:
        os.environ.clear()
        os.environ.update(before)
        api.shutdown()
        site.shutdown()


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "results"
    d.mkdir()
    return d


# ---------------------------------------------------------------- from a run to a site


def test_a_run_becomes_a_site(world, tmp_path, caplog):
    world(_run(tmp_path / "out"), "--results-repo", REPO)
    assert world.published() == [RUN]
    worker = world.worker()
    assert worker["assets"]["run_worker_first"] is True
    assert worker["workers_dev"] is False and worker["preview_urls"] is False
    assert worker["vars"] == {"ACCESS_TEAM_DOMAIN": TEAM, "ACCESS_AUD": "a" * 64,
                              **private_site.run_variables([f"runs/{RUN}"]),
                              "LAKEDIVE_RESULTS_SOURCE": private_site.repository_source("github.com", "acme/bench-results")}
    assert [" ".join(p["args"][:2]) for p in world.started("wrangler")] == [
        "deployments status", "deployments status", "deploy --config"]
    asked_paths = [p for p, auth in world.asked if auth is None]
    assert len(asked_paths) == len(world.asked)
    assert set(asked_paths) == {"/", "/index.html", "/data/index.json", "/data/runs.json", "/data/meta.json",
                                "/mcp", "/assets/index-test.js", f"/runs/{RUN}/result.json"}
    assert "OPEN" not in caplog.text
    # the next run: the same results, one more
    os.environ.update(TOKENS)
    world(_run(tmp_path / "out", SECOND), "--results-repo", "https://github.com/acme/bench-results.git/")
    assert world.published() == [RUN, SECOND] and world.worker()["vars"]["LAKEDIVE_RUNS"] == "2"


def test_every_token_reaches_only_its_program(world, tmp_path, caplog):
    """Arguments, environments, the files next to wrangler, the log and the output."""
    os.environ["GIT_TRACE_CURL"] = str(tmp_path / "trace")
    res = world(_run(tmp_path / "out"), "--results-repo", REPO)
    started = world.started()
    assert {p["program"] for p in started} == {"git", "node", "npm", "esbuild", "wrangler"}
    assert "-secret-" not in json.dumps([p["args"] for p in started]) + caplog.text + res.output
    assert not [p for p in started if p["leaks"]]
    login = private_site.git_env("https://github.com", TOKENS["GITHUB_TOKEN"])["GIT_CONFIG_VALUE_0"]
    for p in started:
        env = json.dumps(p["env"])
        cloudflare = {k: v for k, v in p["env"].items() if "cf-secret-1" in v}
        assert cloudflare == ({"CLOUDFLARE_API_TOKEN": "cf-secret-1"} if p["program"] == "wrangler" else {}), p["args"]
        assert "gh-secret-2" not in env and "gl-secret-3" not in env   # git gets it as a header
        if p["program"] == "git":
            to_server = {"clone", "fetch", "push"} & set(p["args"][:4])
            assert (login in env) == (login.split()[-1] in env) == bool(to_server), p["args"]
            assert "'core.hooksPath'='/dev/null'" in p["env"]["GIT_CONFIG_PARAMETERS"]
            assert "GIT_TRACE_CURL" not in p["env"] and "other-secret-4" not in env
        else:
            assert login.split()[-1] not in env and "-secret-" not in env.replace("cf-secret-1", "")
    # no install script of a package runs
    assert all("--ignore-scripts" in p["args"] for p in world.started("npm") if p["args"][0] == "ci")
    assert not set(TOKENS) & set(os.environ)


def test_without_a_token_deploy_stops_and_dry_run_works(world, folder, tmp_path):
    """Without CLOUDFLARE_API_TOKEN ldbench cannot verify the Access rule, so deploy stops; dry-run still works."""
    for key in (*TOKENS, *OTHERS):
        del os.environ[key]
    run = _run(tmp_path / "out")
    res = world(run, "--results-repo", folder, code=1)
    assert "CLOUDFLARE_API_TOKEN is not set" in res.output and world.deploys() == []
    world(run, "--results-repo", folder, "--dry-run")
    assert not any("CLOUDFLARE" in k for p in world.started("wrangler") for k in p["env"])


def test_a_token_that_is_none_is_not_repeated(world, folder, caplog):
    os.environ["CLOUDFLARE_API_TOKEN"] = "bad-secret-9\nx"
    res = world("--results-repo", folder, code=1)
    assert "CLOUDFLARE_API_TOKEN" in res.output and "bad-secret-9" not in res.output + caplog.text


def test_a_dry_run_changes_and_asks_nothing(world, folder, tmp_path):
    run = _run(tmp_path / "out")
    for at in (REPO, folder):
        os.environ.update(TOKENS)
        world(run, "--results-repo", at, "--dry-run")
    assert world.published() == [] and list(folder.iterdir()) == []
    assert world.api_seen == [] and world.asked == [] and world.worker() is None
    assert not [p for p in world.started("git") if "push" in p["args"]]
    calls = world.started("wrangler")
    assert len(calls) == 2 and all("--dry-run" in p["args"] for p in calls)
    assert "cf-secret-1" not in json.dumps(calls)


def test_a_dry_run_sees_the_runs_that_are_there(world, folder, tmp_path, caplog):
    world(_run(tmp_path / "out"), "--results-repo", folder)
    world(_run(tmp_path / "out", SECOND), "--results-repo", folder, "--dry-run")
    assert "runs on the site: 2" in caplog.text
    assert [p.name for p in (folder / "runs").iterdir()] == [RUN]


def test_built_folders_need_no_checkout(world, folder, tmp_path, monkeypatch):
    monkeypatch.setattr(pp, "REPO_ROOT", tmp_path / "nowhere")
    assert "checkout" in world("--results-repo", folder, code=1).output
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    (app / "index.html").write_text("x")
    (app / "data" / "left-over.json").write_text("x")
    (tmp_path / "index.js").write_text("export const siteMcp = null;")
    built = []
    real = private_site.build
    monkeypatch.setattr(private_site, "build", lambda out, *a: (real(out, *a), built.extend(
        p.name for p in (out / "public" / "data").iterdir())))
    os.environ.update(TOKENS)
    world("--results-repo", folder, "--site-dir", app, "--mcp", tmp_path / "index.js")
    assert "index.json" in built and "left-over.json" not in built
    assert not world.started("esbuild") and ["run", "build"] not in [p["args"] for p in world.started("npm")]


@pytest.mark.parametrize(("version", "ok"), [("v22.19.0", True), ("v24.1.0", True), ("v22.18.0", False),
                                             ("v20.19.0", False), ("", False)])
def test_node_must_be_new_enough(world, folder, version, ok):
    world.program("node", NODE.format(version=version))
    res = world("--results-repo", folder, code=0 if ok else 1)
    assert ok or ("22.19" in res.output and world.started("npm") == [])


def test_missing_programs_are_named(world, folder):
    os.environ["PATH"] = str(world.tmp / "empty")
    res = world("--results-repo", folder, code=1)
    assert "git, node, npm not found" in res.output and "image has no npm" in res.output


def test_a_failed_build_leaves_the_site(world, folder):
    (world.place / "npm-fails").touch()
    assert "npm ERR! network" in world("--results-repo", folder, code=1).output
    assert world.started("wrangler") == []


# ---------------------------------------------------------------- where the results are


@pytest.mark.parametrize("url", [
    "https://github.com/acme/bench-results", "https://github.com/Acme/Bench-Results.git", "git@github.com:acme/bench-results.git",
    "ssh://git@github.com/acme/bench-results", "ssh://git@ssh.github.com:443/acme/bench-results.git",
    "https://www.github.com/acme/bench-results/"])
def test_one_repository_however_it_is_written(url):
    at = pp.results_at(url)
    assert at.service.host == "github.com", "also the service's other names are asked whether it is private"
    here = private_site.repository_source(at.host, at.path)
    # what the workflow of that repository writes
    assert here == private_site._source({"GITHUB_REPOSITORY": "acme/bench-results"}, None)
    assert here != private_site.repository_source("gitlab.com", at.path)


@pytest.mark.parametrize("text", [
    "http://github.com/acme/x", "git://github.com/acme/x", "file:///srv/x", "https://user:pw-secret-7@github.com/acme/x",
    "https://pw-secret-7@github.com/acme/x", "user:pw-secret-7@github.com/acme/x", "https://github.com/", "github.com/acme/x",
    "https://github.com/acme/../x", "https://github.com/acme/x?a=b", "ext::sh -c x", "git@-oProxyCommand=x:acme/x", "no/such/folder"])
def test_other_places_are_refused(world, text):
    res = world("--results-repo", text, code=1)
    assert "--results-repo" in res.output and "pw-secret-7" not in res.output
    assert world.started("git") == [] and world.api_seen == []


def test_the_results_repository_is_never_guessed(world, tmp_path):
    os.environ["GITHUB_REPOSITORY"] = "acme/bench-results"
    assert "--results-repo is required" in world(_run(tmp_path / "out"), code=2).output
    assert world.started() == []


@pytest.mark.parametrize(("status", "answer"), [
    (200, {"visibility": "public"}), (200, {"visibility": "internal"}), (200, {"visibility": None}),
    (200, {"visibility": "PRIVATE"}), (200, {"full_name": "acme/other", "path_with_namespace": "acme/other"}),
    (404, {}), (401, {}), (301, {}), (500, {})])
@pytest.mark.parametrize("host", ["github.com", "gitlab.com"])
def test_results_only_go_to_a_private_repository(world, tmp_path, host, status, answer):
    world.api_status, world.visibility = status, {**world.visibility, **answer}
    # the person's word does not replace the answer of the service
    res = world(_run(tmp_path / "out"), "--results-repo", f"https://{host}/acme/bench-results", "--results-repo-is-private", code=1)
    assert "private" in res.output or "another repository" in res.output
    assert world.published() == [] and world.started("git") == [] and world.worker() is None


def test_an_answer_that_is_no_json_is_no_yes(world, tmp_path):
    world.visibility = ["private"]
    world(_run(tmp_path / "out"), "--results-repo", REPO, code=1)
    assert world.published() == []


def test_each_service_gets_its_own_token(world, tmp_path):
    world(_run(tmp_path / "out"), "--results-repo", REPO)
    os.environ.update(TOKENS)
    world("--results-repo", "https://gitlab.com/acme/bench-results", "--replace-site")
    assert world.api_seen == [("/gh/repos/acme/bench-results", "Bearer gh-secret-2"),
                              ("/glab/projects/acme%2Fbench-results", "Bearer gl-secret-3")]
    logins = {(p["env"]["GIT_CONFIG_KEY_0"], p["env"]["GIT_CONFIG_VALUE_0"]) for p in world.started("git")
              if "GIT_CONFIG_KEY_0" in p["env"]}
    assert logins == {(f"http.https://{host}/.extraheader", private_site.git_env("", token, user)["GIT_CONFIG_VALUE_0"])
                      for host, token, user in (("github.com", "gh-secret-2", "x-access-token"), ("gitlab.com", "gl-secret-3", "oauth2"))}


@pytest.mark.parametrize(("tool", "host", "token"), [("gh", "github.com", "GITHUB_TOKEN"), ("glab", "gitlab.com", "GITLAB_TOKEN")])
def test_without_a_token_the_command_line_program_is_asked(world, tmp_path, tool, host, token):
    del os.environ[token]
    run, url = _run(tmp_path / "out"), f"https://{host}/acme/bench-results"
    os.environ["PATH"] = f"{world.bin}:{os.environ['PATH']}"
    for body in ("sys.exit('not signed in')", "print('no json')", "print(json.dumps({'visibility': 'public'}))"):
        world.program(tool, body)
        world(run, "--results-repo", url, code=1)
        assert world.published() == []
    world.program(tool, f"print({json.dumps(world.visibility)!r})")
    os.environ["CLOUDFLARE_API_TOKEN"] = TOKENS["CLOUDFLARE_API_TOKEN"]
    world(run, "--results-repo", url)
    assert world.published() == [RUN] and world.api_seen == []
    assert "cf-secret-1" not in json.dumps(world.started(tool))
    # git signs in by itself
    assert "AUTHORIZATION" not in json.dumps(world.started("git"))


def test_another_host_needs_the_word_of_the_person(world, tmp_path):
    run = _run(tmp_path / "out")
    for url in ("https://git.example.com/acme/bench-results", "git@git.example.com:acme/bench-results.git"):
        assert "--results-repo-is-private" in world(run, "--results-repo", url, code=1).output
        assert world.published() == []
    os.environ.update(TOKENS)
    world(run, "--results-repo", url, "--results-repo-is-private")
    assert world.published() == [RUN]
    assert "-secret-" not in json.dumps([p["env"].get("GIT_CONFIG_VALUE_0") for p in world.started("git")])


def test_a_run_is_never_replaced(world, folder, tmp_path):
    first, other = _run(tmp_path / "first"), _run(tmp_path / "other", name="faster")
    for at in (folder, REPO):
        os.environ.update(TOKENS)
        world(first, "--results-repo", at, "--replace-site")
        deploys = len(world.deploys())
        os.environ.update(TOKENS)
        assert "other content" in world(other, "--results-repo", at, code=1).output
        os.environ.update(TOKENS)
        assert "other content" in world(other, "--results-repo", at, "--dry-run", code=1).output
        assert len(world.deploys()) == deploys
        os.environ.update(TOKENS)
        world(first, "--results-repo", at)   # the same run again changes nothing
        assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "1"


@pytest.mark.parametrize("break_it", [
    lambda run: (run / "load.json").symlink_to("/etc/hostname"),
    lambda run: (run / "result.json").write_text('{"run_id": "another-run"}'),
    lambda run: (run / "result.json").write_text("[]"),
    lambda run: (run / "result.json").write_text(json.dumps({"run_id": RUN})),   # the site cannot show it
    lambda run: (run / "result.json").unlink(),
    lambda run: run.rename(run.with_name("x"))])
def test_broken_runs_are_refused_first(world, folder, tmp_path, break_it):
    run = _run(tmp_path / "out")
    break_it(run)
    world(next((tmp_path / "out").iterdir()), "--results-repo", folder, code=1)
    assert list(folder.iterdir()) == [] and world.started("npm") == []


def test_links_in_the_results_are_refused(world, folder, tmp_path):
    """They could put any file of this computer on the site."""
    world(_run(tmp_path / "out"), "--results-repo", folder)
    (folder / "runs" / RUN / "events.csv").symlink_to("/etc/hostname")
    os.environ.update(TOKENS)
    assert "links are not allowed" in world("--results-repo", folder, code=1).output
    clone = tmp_path / "clone"
    git = [GIT, "-c", "user.name=x", "-c", "user.email=x@example.com"]
    subprocess.run([*git, "clone", "-q", str(world.bare), str(clone)], check=True, capture_output=True)
    subprocess.run([*git, "-C", str(clone), "checkout", "-q", "--orphan", "results"], check=True)
    (clone / "runs").symlink_to("/etc")
    subprocess.run([*git, "-C", str(clone), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(clone), "commit", "-qm", "x"], check=True)
    subprocess.run([*git, "-C", str(clone), "push", "-q", "origin", "results"], check=True)
    os.environ.update(TOKENS)
    assert "links are not allowed" in world("--results-repo", REPO, code=1).output
    assert len(world.deploys()) == 1


def test_unreadable_results_are_not_an_empty_site(world):
    shutil.rmtree(world.bare)
    assert "cannot read the results branch" in world("--results-repo", REPO, "--replace-site", code=1).output
    assert world.worker() is None


def test_what_somebody_else_added_meanwhile_is_on_the_site(world, tmp_path, monkeypatch):
    real, theirs = pp.build_app, _run(tmp_path / "theirs", THIRD)

    def slow(*args, **kwargs):
        publishing.push_results(theirs, f"file://{world.bare}", False, replace=False)
        return real(*args, **kwargs)

    monkeypatch.setattr(pp, "build_app", slow)
    world(_run(tmp_path / "out"), "--results-repo", REPO)
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "2"


# ---------------------------------------------------------------- git on this computer


def _git(*args) -> str:
    """The tests' own git, without the settings of the test."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"HOME": "/nowhere"}
    return subprocess.run([GIT, "-c", "user.name=x", "-c", "user.email=x@example.com", *map(str, args)], check=True,
                          capture_output=True, text=True, env=env).stdout


@pytest.fixture
def checkout(tmp_path):
    """Another repository, a public one, with a clone and a file that waits for a commit."""
    public, work = tmp_path / "public.git", tmp_path / "checkout"
    _git("init", "-q", "--bare", "-b", "main", public)
    _git("clone", "-q", public, work)
    (work / "a").write_text("x")
    _git("-C", work, "add", "a")
    _git("-C", work, "commit", "-qm", "x")
    _git("-C", work, "push", "-q", "origin", "HEAD:main")
    (work / "staged").write_text("x")
    _git("-C", work, "add", "staged")
    return work


def _state(work: Path) -> list[str]:
    return [_git("-C", work, *a) for a in (["status", "--porcelain", "-b"], ["for-each-ref"], ["config", "--local", "-l"],
                                           ["ls-remote", "origin"])]


def test_git_variables_do_not_choose_another_repository(world, tmp_path, checkout):
    before, git = _state(checkout), checkout / ".git"
    wrong = {"GIT_DIR": git, "GIT_WORK_TREE": checkout, "GIT_INDEX_FILE": git / "index", "GIT_COMMON_DIR": git,
             "GIT_OBJECT_DIRECTORY": git / "objects", "GIT_NAMESPACE": "x", "GIT_PREFIX": "x/",
             "GIT_CONFIG": git / "config", "GIT_TEMPLATE_DIR": git, "GIT_CEILING_DIRECTORIES": "/"}
    for i, run in enumerate((RUN, SECOND)):   # without and with a results branch
        os.environ.update({k: str(v) for k, v in wrong.items()} | TOKENS)
        world(_run(tmp_path / "out", run), "--results-repo", REPO)
        assert len(world.published()) == i + 1
    assert _state(checkout) == before
    assert not [p for p in world.started() if set(wrong) & set(p["env"])]


def test_every_repository_variable_of_git_is_removed():
    names = {*_git("rev-parse", "--local-env-vars").split(), "GIT_NAMESPACE", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    kept = {"GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_SSH_COMMAND", "GIT_CONFIG_KEY_0", "GIT_SSL_CAINFO", "GIT_ASKPASS"}
    environ = dict.fromkeys(names | kept, "x")
    pp.take_tokens(environ)
    assert set(environ) == kept


@pytest.mark.parametrize("how", ["global", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"])
@pytest.mark.parametrize("setting", [
    ("url.{public}.pushInsteadOf", "https://github.com/acme/bench-results.git"),
    ("url.{public}.insteadOf", "https://github.com/acme/bench-results.git"),
    ("url.https://github.com/other/.pushInsteadOf", "https://github.com/acme/"),
    ("url.git@github.example.com:.insteadOf", "https://github.com/"),
    ("url.https://github.com:8443/.insteadOf", "https://github.com/"),
    ("url.ssh://git@github.example.com:2222/.insteadOf", "https://github.com/"),
    ("remote.origin.vcs", "other"),
    ("remote.origin.pushurl", "{public}"),
    ("remote.origin.pushurl", "https://github.com/acme/other.git")])
@pytest.mark.parametrize("branch", [False, True])
def test_git_settings_do_not_choose_another_repository(world, tmp_path, checkout, how, setting, branch):
    if branch:
        world(_run(tmp_path / "out"), "--results-repo", REPO)
        os.environ.update(TOKENS)
    before, there, deploys = _state(checkout), world.published(), len(world.deploys())
    key, value = (x.format(public=f"file://{tmp_path}/public.git") for x in setting)
    if how == "global":
        _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], key, value)
    elif how == "GIT_CONFIG_COUNT":
        os.environ.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": value})
    else:
        os.environ["GIT_CONFIG_PARAMETERS"] = f"'{key}'='{value}'"
    res = world(_run(tmp_path / "out", SECOND), "--results-repo", REPO, code=1)
    assert "would not use acme/bench-results on github.com" in res.output
    assert _state(checkout) == before and world.published() == there and len(world.deploys()) == deploys
    assert not [p for p in world.started("git") if "push" in p["args"]] or branch


def test_the_results_are_not_read_from_another_repository(world, checkout):
    """It has no results branch, which must not look like a first publish."""
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], f"url.file://{checkout}.insteadOf",
         "https://github.com/acme/bench-results.git")
    assert "would not use" in world("--results-repo", REPO, "--replace-site", code=1).output
    assert world.worker() is None and not [p for p in world.started("git") if "clone" in p["args"]]


def test_a_second_push_address_is_refused(world, tmp_path):
    config = os.environ["GIT_CONFIG_GLOBAL"]
    for url in ("https://github.com/acme/bench-results.git", "https://github.com/acme/other.git"):
        _git("config", "--file", config, "--add", "remote.origin.pushurl", url)
    assert "would not use" in world(_run(tmp_path / "out"), "--results-repo", REPO, code=1).output
    assert world.published() == []


@pytest.mark.parametrize("base", ["git@github.com:", "ssh://git@github.com/", "ssh://git@ssh.github.com:443/",
                                  "https://someone:pw-secret-7@github.com/"])
def test_another_way_to_the_same_repository_works(world, tmp_path, base, caplog):
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], f"url.{base}.insteadOf", "https://github.com/")
    res = world(_run(tmp_path / "out"), "--results-repo", REPO)
    assert world.published() == [RUN] and "pw-secret-7" not in res.output + caplog.text


@pytest.mark.parametrize(("repo", "to", "ok"), [
    ("https://git.example.com/acme/x", "ssh://git@git.example.com:2222/acme/x", False),
    ("https://git.example.com/acme/x", "ssh://git@git.example.com:22/acme/x", True),
    ("https://git.example.com/acme/x", "git@git.example.com:acme/x", True),
    ("https://git.example.com/acme/x", "https://git.example.com:8443/acme/x", False),
    ("https://git.example.com:8443/acme/x", "https://git.example.com:8443/acme/x.git", True),
    ("https://git.example.com:8443/acme/x", "https://git.example.com/acme/x", False),
    ("https://git.example.com:2222/acme/x", "ssh://git@git.example.com:2222/acme/x", False),
    ("ssh://git@git.example.com:2222/acme/x", "ssh://git@git.example.com:2222/acme/x", True),
    ("ssh://git@git.example.com:2222/acme/x", "git@git.example.com:acme/x", False),
    ("ssh://git@git.example.com:2222/acme/x", "https://git.example.com/acme/x", True),
    ("ssh://git@git.example.com:2222/acme/x", "https://git.example.com:2222/acme/x", False),
    ("https://git.example.com/acme/x", "https://git.example.com/Acme/x", False),
    ("https://github.com/acme/x", "ssh://git@ssh.github.com:443/Acme/x", True)])
def test_another_port_is_another_server(world, tmp_path, repo, to, ok):
    clone = tmp_path / "clone"
    _git("init", "-q", clone)
    _git("-C", clone, "remote", "add", "origin", to)
    if ok:
        assert pp.check_remote(clone, pp.results_at(repo), {}) is to.startswith("https://")
    else:
        with pytest.raises(private_site.InstallError, match="another address"):
            pp.check_remote(clone, pp.results_at(repo), {})


@pytest.mark.parametrize("how", ["global", "GIT_CONFIG_PARAMETERS"])
def test_programs_of_git_do_not_see_the_login(world, tmp_path, how):
    """Every setting that makes git start a program in clone, fetch, reset, add, commit, rebase or push."""
    seen = tmp_path / "seen"
    seen.mkdir()
    hooks = tmp_path / "hooks"
    hooks.mkdir()

    def program(path: Path, then: str = "exit 0") -> str:
        path.write_text(f'#!/bin/sh\nenv > "{seen}/{path.name}.$$"\n{then}\n')
        path.chmod(0o755)
        return str(path)

    for hook in ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout", "pre-push", "pre-rebase",
                 "reference-transaction", "post-index-change", "pre-auto-gc", "post-rewrite", "post-merge"):
        program(hooks / hook)
    attributes = tmp_path / "attributes"
    attributes.write_text("* filter=mine merge=mine diff=mine\n")
    trace = tmp_path / "trace2"
    settings = {
        "core.hooksPath": hooks, "core.fsmonitor": program(tmp_path / "monitor"), "core.attributesFile": attributes,
        "filter.mine.clean": program(tmp_path / "clean", "cat"), "filter.mine.smudge": program(tmp_path / "smudge", "cat"),
        "merge.mine.driver": program(tmp_path / "merge"), "diff.mine.textconv": program(tmp_path / "textconv", 'cat "$1"'),
        "diff.external": program(tmp_path / "diff"), "commit.gpgSign": "true", "push.gpgSign": "if-asked",
        "gpg.program": program(tmp_path / "gpg"), "core.editor": program(tmp_path / "editor"),
        "sequence.editor": program(tmp_path / "sequence"), "core.pager": program(tmp_path / "pager"),
        "credential.helper": program(tmp_path / "helper"), "credential.https://github.com.helper": program(tmp_path / "own"),
        "core.askPass": program(tmp_path / "askpass"), "core.sshCommand": program(tmp_path / "ssh"),
        "gc.auto": "1", "gc.recentObjectsHook": program(tmp_path / "recent"), "trailer.x.command": program(tmp_path / "trailer"),
        "commit.verbose": "true"}
    if how == "global":
        for key, value in settings.items():
            _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], key, value)
        _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], "trace2.eventTarget", trace)
        _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], "trace2.configParams", "http.*")
    else:
        os.environ["GIT_CONFIG_PARAMETERS"] = " ".join(f"'{k}'='{v}'" for k, v in settings.items())
    os.environ["GIT_ASKPASS"] = str(tmp_path / "askpass")
    _git("-C", world.bare, "config", "core.hooksPath", "/dev/null")   # the server is another computer
    world(_run(tmp_path / "out"), "--results-repo", REPO)
    os.environ.update(TOKENS)
    world(_run(tmp_path / "out", SECOND), "--results-repo", REPO)
    assert world.published() == [RUN, SECOND]
    started = {p.name.partition(".")[0] for p in seen.iterdir()}
    assert started <= {"clean", "smudge", "merge", "textconv", "diff"} and "clean" in started, "the others are off"
    login = private_site.git_env("https://github.com", TOKENS["GITHUB_TOKEN"])["GIT_CONFIG_VALUE_0"].split()[-1]
    assert not [p.name for p in seen.iterdir() if login in p.read_text()]
    assert not trace.exists()


def _refusing_server():
    """A git server that asks for another login."""
    class Refuses(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="x"')
            self.end_headers()

        def log_message(self, *args):
            pass

    return _serve(Refuses)


@pytest.mark.parametrize("token", [True, False])
def test_credential_helpers_run_only_without_a_token(world, tmp_path, token):
    server, url = _refusing_server()
    helper = tmp_path / "helper"
    helper.write_text(f"#!/bin/sh\nenv > {tmp_path}/asked\n")
    helper.chmod(0o755)
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], "credential.helper", helper)
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], f"credential.{url}.helper", helper)
    os.environ["GIT_ASKPASS"] = str(helper)
    _, login = pp.git_login(pp.results_at(REPO), {"GITHUB_TOKEN": "gh-secret-2"} if token else {}, os.environ)
    r = subprocess.run([GIT, "ls-remote", f"{url}/x.git"], check=False, env={**os.environ, **login}, capture_output=True)
    server.shutdown()
    assert r.returncode != 0 and (tmp_path / "asked").exists() is not token


def test_ssh_goes_on_working_and_gets_no_token(world, tmp_path):
    """The user's ssh program and key, also when git's settings turn https into ssh."""
    ssh = tmp_path / "ssh"
    ssh.write_text(f"""#!/bin/sh\nenv >> {tmp_path}/ssh.log\nfor last; do :; done
eval "$(echo "$last" | sed "s#'/*acme/#'{tmp_path}/server/acme/#")"\n""")
    ssh.chmod(0o755)
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], "core.sshCommand", ssh)
    _git("config", "--file", os.environ["GIT_CONFIG_GLOBAL"], "url.git@github.com:.insteadOf", "https://github.com/")
    world.program("git", f"os.execv({GIT!r}, ['git', *args])\n")   # no stand-in for the server: git starts ssh
    for run in (RUN, SECOND):
        os.environ.update(TOKENS)
        world(_run(tmp_path / "out", run), "--results-repo", REPO)
    assert world.published() == [RUN, SECOND]
    log = (tmp_path / "ssh.log").read_text()
    assert "GIT_TERMINAL_PROMPT" in log and "AUTHORIZATION" not in log
    assert not [token for token in TOKENS.values() if token in log]


def test_a_message_of_git_has_no_login():
    assert publishing.without_logins("fatal: 'https://me:pw@host/x' and https://host/a@b") == (
        "fatal: 'https://host/x' and https://host/a@b")


def test_a_folder_in_a_checkout_is_refused(world, tmp_path, checkout):
    """The next commit there would publish the results."""
    folder = checkout / "bench" / "results"
    folder.mkdir(parents=True)
    run = _run(tmp_path / "out")
    link = tmp_path / "link"
    link.symlink_to(folder)
    for at in (folder, checkout, link):
        for more in ((), ("--dry-run",)):
            res = world(run, "--results-repo", at, *more, code=1)
            assert "git checkout that does not ignore it" in res.output
    (checkout / ".gitignore").write_text("result.json.gz\n")   # not all files
    world(run, "--results-repo", folder, code=1)
    (checkout / ".gitignore").write_text("results/\n")
    (folder / "old").write_text("x")
    _git("-C", checkout, "add", "-f", folder / "old")          # ignored, but in the repository already
    world(run, "--results-repo", folder, code=1)
    _git("-C", checkout, "rm", "-q", "--cached", folder / "old")
    assert world.worker() is None
    os.environ.update(TOKENS)
    world(run, "--results-repo", folder)
    assert "bench" not in _git("-C", checkout, "status", "--porcelain")


def test_a_checkout_that_git_cannot_read_is_no_yes(world, tmp_path):
    broken = tmp_path / "broken"
    (broken / "results").mkdir(parents=True)
    (broken / ".git").write_text("gitdir: /nowhere\n")
    world(_run(tmp_path / "out"), "--results-repo", broken / "results", code=1)


# ---------------------------------------------------------------- links of the site


@pytest.mark.parametrize(("at", "own", "linked"), [
    ("folder", None, False), ("folder", "acme/bench-results", False), (REPO, None, False), (REPO, "acme/other", False),
    (REPO, "acme/bench-results", True)])
def test_links_only_to_the_repository_that_is_private(world, folder, monkeypatch, at, own, linked):
    if own:
        os.environ["GITHUB_REPOSITORY"] = own
    found = []
    real = private_site.build
    monkeypatch.setattr(private_site, "build", lambda out, *a: (real(out, *a), found.append(
        json.loads((out / "public" / "data" / "index.json").read_text()))))
    world("--results-repo", folder if at == "folder" else at)
    [index] = found
    assert index["repo"] == (own if linked else None)
    assert (index["forge"] or {}).get("repo_url") == ("https://github.com/acme/bench-results" if linked else None)
    assert linked or "github.com" not in json.dumps(index)


def test_the_links_come_from_the_checked_repository_alone(world, tmp_path, monkeypatch):
    os.environ.update({"GITHUB_REPOSITORY": "Acme/bench-results", "LDBENCH_REPO_URL": "https://github.com/LakeDive/bench",
                       "GITHUB_SERVER_URL": "https://ghe.example.com", "CI_PROJECT_URL": "https://gitlab.example.com/x",
                       "LDBENCH_PROVIDER": "gitlab"})
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "request.yml").touch()
    monkeypatch.chdir(tmp_path)
    found = []
    real = private_site.build
    monkeypatch.setattr(private_site, "build", lambda out, *a: (real(out, *a), found.append(
        json.loads((out / "public" / "data" / "index.json").read_text()))))
    world("--results-repo", REPO)
    assert found[0]["repo"] == "acme/bench-results"
    assert found[0]["forge"] == {"provider": "github", "repo_url": "https://github.com/acme/bench-results", "new_issue": None,
                                 "run_workflow": "https://github.com/acme/bench-results/actions/workflows/benchmark.yml"}


# ---------------------------------------------------------------- what is deployed now


def test_a_site_with_other_results_stays(world, folder, tmp_path):
    world(_run(tmp_path / "out"), _run(tmp_path / "out", SECOND), "--results-repo", folder)
    before = world.worker()
    other = tmp_path / "other"
    other.mkdir()
    for at in (other, REPO):
        os.environ.update(TOKENS)
        res = world(_run(tmp_path / f"new-{at == REPO}", THIRD), "--results-repo", at, code=1)
        assert "another repository or folder" in res.output and "--replace-site" in res.output
        assert world.worker() == before
    assert list(other.iterdir()) == [] and world.published() == [], "the results stay as they were too"
    assert len(world.asked) == len(pp.PATHS) + 2, "nothing was deployed, so nothing is checked again"
    os.environ.update(TOKENS)
    world("--results-repo", other, "--replace-site")
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "0"


def test_a_lost_run_stops_every_try(world, folder, tmp_path):
    """Also the second one, after a refusal or a failed build, and with as many new runs as were lost."""
    out = tmp_path / "out"
    world(_run(out), _run(out, SECOND), "--results-repo", folder)
    before = world.worker()
    (folder / "runs" / SECOND).rename(tmp_path / "lost")
    new = _run(out, THIRD)
    (world.place / "npm-fails").touch()
    world(new, "--results-repo", folder, code=1)
    (world.place / "npm-fails").unlink()
    for _ in range(3):
        os.environ.update(TOKENS)
        res = world(new, "--results-repo", folder, code=1)
        assert "the results do not have: 1." in res.output and "--replace-site" in res.output
        assert world.worker() == before and [p.name for p in (folder / "runs").iterdir()] == [RUN]
    # the lost run again, or the word of the person
    os.environ.update(TOKENS)
    world(new, out / SECOND, "--results-repo", folder)
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "3"
    shutil.rmtree(folder / "runs" / SECOND)
    os.environ.update(TOKENS)
    world("--results-repo", folder, "--replace-site")
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "2"


def test_a_run_lost_while_the_site_is_built_stops_the_deploy(world, folder, tmp_path, monkeypatch):
    world(_run(tmp_path / "out"), "--results-repo", folder)
    real = pp.Results.latest
    monkeypatch.setattr(pp.Results, "latest", lambda self: (shutil.rmtree(folder / "runs" / RUN), real(self))[1])
    os.environ.update(TOKENS)
    assert "do not have: 1." in world(_run(tmp_path / "out", SECOND), "--results-repo", folder, code=1).output
    assert len(world.deploys()) == 1


def test_two_copies_of_a_folder(world, folder, tmp_path):
    world(_run(tmp_path / "out"), "--results-repo", folder)
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    os.environ.update(TOKENS)
    world(_run(tmp_path / "out", SECOND), "--results-repo", folder)
    for _ in range(2):
        os.environ.update(TOKENS)
        world(_run(tmp_path / "out", THIRD) if not (tmp_path / "out" / THIRD).exists() else tmp_path / "out" / THIRD,
              "--results-repo", copy, code=1)


def test_unlisted_runs_count_too(world, folder, tmp_path):
    run = _run(folder / "unlisted", share_token="a-secret-share-token")
    world("--results-repo", folder)
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "1" and "share-token" not in json.dumps(world.worker())
    shutil.rmtree(run)
    os.environ.update(TOKENS)
    assert "do not have: 1." in world("--results-repo", folder, code=1).output


def test_without_a_terminal_no_address_is_taken(world, folder, tmp_path, caplog):
    """wrangler takes it from another Worker or DNS record when it cannot ask."""
    world.terminal = False
    res = world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    assert "does not have the address bench.example.com yet" in res.output and "--replace-site" in res.output
    assert world.deploys() == [] and list(folder.iterdir()) == []
    os.environ.update(TOKENS)
    world(tmp_path / "out" / RUN, "--results-repo", folder, "--replace-site")
    os.environ.update(TOKENS)
    world("--results-repo", folder)   # its own address
    assert set(world.cloudflare_seen) == {
        (f"/cloudflare/accounts/{'0123456789abcdef' * 2}/workers/domains?hostname=bench.example.com", "Bearer cf-secret-1")}
    os.environ.update(TOKENS)
    os.environ["LAKEDIVE_SITE_DOMAIN"] = "other.example.com"
    assert "does not have the address other.example.com yet" in world("--results-repo", folder, code=1).output
    assert len(world.deploys()) == 2 and "cf-secret-1" not in caplog.text
    seen = len(world.cloudflare_seen)
    world.terminal = True             # wrangler asks
    os.environ.update(TOKENS)
    world("--results-repo", folder)
    assert len(world.cloudflare_seen) == seen


def test_a_worker_whose_address_was_refused_does_not_have_it(world, folder, tmp_path):
    """wrangler uploads the Worker first: after a "no", or without the permission, it is there without the address."""
    world.say(**{"deploy worker.mjs": "address"})
    world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    assert world.worker()["main"] == "worker.mjs"
    world.say()
    world.terminal = False
    for _ in range(2):
        os.environ.update(TOKENS)
        assert "does not have the address" in world("--results-repo", folder, code=1).output
    assert len(world.deploys()) == 1


def _owner(**changes):
    return {"success": True, "result": [{"hostname": "bench.example.com", "service": "bench-private", **changes}]}


@pytest.mark.parametrize(("answer", "ok"), [
    ((200, _owner()), True), ((200, _owner(service="another")), False), ((200, _owner(hostname="x.example.com")), False),
    ((200, _owner(service=None)), False), ((200, {"success": True, "result": []}), False),
    ((200, {**_owner(), "success": False}), False), ((200, {"success": True, "result": None}), False),
    ((200, {"success": True, "result": ["x"]}), False), ((200, []), False), ((200, "no json"), False),
    ((301, _owner()), False), ((403, _owner()), False), ((500, "cf-secret-1"), False)])
def test_only_cloudflare_says_who_has_the_address(world, folder, caplog, answer, ok):
    world("--results-repo", folder)
    os.environ.update(TOKENS)
    world.terminal, world.cloudflare = False, answer
    res = world("--results-repo", folder, code=0 if ok else 1)
    assert (len(world.deploys()) == 2) is ok and "cf-secret-1" not in res.output + caplog.text


def test_nobody_to_ask_who_has_the_address(world, folder, monkeypatch, caplog):
    world("--results-repo", folder)
    world.terminal = False
    res = world("--results-repo", folder, code=1)   # wrangler's own login
    assert "CLOUDFLARE_API_TOKEN is not set" in res.output and world.cloudflare_seen == []
    os.environ.update(TOKENS)
    monkeypatch.setattr(pp, "CLOUDFLARE_API", "http://127.0.0.1:9/")
    res = world("--results-repo", folder, code=1)
    assert "gave no answer: ConnectionError" in res.output and "cf-secret-1" not in res.output + caplog.text
    assert len(world.deploys()) == 1


V1, V2 = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"


def _status(*ids):
    return [0, json.dumps({"id": "d", "versions": [{"version_id": i, "percentage": 50} for i in ids]}), "warning\n"]


def _api_error(*codes):
    return [1, "", "X [ERROR] A request to the Cloudflare API failed.\n\n" + "\n".join(f"  Text [code: {c}]" for c in codes)]


def _view(*bindings):
    return [0, json.dumps({"id": V1, "resources": {"bindings": list(bindings)}}), ""]


def _var(name, text, kind="plain_text"):
    return {"type": kind, "name": name, "text": text}


SOURCE = private_site.repository_source("github.com", "acme/bench-results")
SAME = _var("LAKEDIVE_RESULTS_SOURCE", SOURCE)


@pytest.mark.parametrize(("status", "view", "ok"), [
    (_api_error(10007), None, True), (_api_error(10090), None, True),
    (_api_error(10000), None, False), (_api_error(10007, 10000), None, False), (_api_error(100070), None, False),
    (_api_error(), None, False), ([1, "", "X [ERROR] fetch failed"], None, False),
    ([1, "", "it's necessary to set a CLOUDFLARE_API_TOKEN environment variable"], None, False),
    ([1, "", "X [ERROR] The Worker bench-private has no deployments."], None, False),
    ([0, "", ""], None, False), ([0, "[]", ""], None, False), ([0, "{}", ""], None, False), (_status(), None, False),
    (_status("--config"), None, False), ([0, '{"versions": ["x"]}', ""], None, False),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "0")), True),
    (_status(V1, V2), _view(SAME, _var("LAKEDIVE_RUNS", "0")), True),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "1")), False),   # a count alone
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "1"), _var("LAKEDIVE_RUNS_1", "AAAAAAAA")), False),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "0"), _var("LAKEDIVE_RUNS_1", "AAAAAAAA")), False),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS_1", "AAAAAAAA")), False),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "-1")), False),
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "many")), False),
    (_status(V1), _view(SAME), False), (_status(V1), _view(_var("LAKEDIVE_RUNS", "0")), False), (_status(V1), _view(), False),
    (_status(V1), _view(_var("LAKEDIVE_RESULTS_SOURCE", SOURCE, "secret_text"), _var("LAKEDIVE_RUNS", "0")), False),
    (_status(V1), [0, '{"resources": null}', ""], False), (_status(V1), [0, "x", ""], False),
    (_status(V1), _api_error(10007), False)])
def test_only_a_clear_answer_lets_the_deploy_go_on(world, status, view, ok):
    """The JSON and the error texts are those of wrangler 4.177.0."""
    world.say(deployments_status=status, **({"versions_view": view} if view else {}))
    world("--results-repo", REPO, code=0 if ok else 1)
    assert bool(world.deploys()) is ok


def test_every_deployed_version_counts(world, monkeypatch):
    now = [{"LAKEDIVE_RESULTS_SOURCE": "a", **private_site.run_variables(runs)} for runs in (["runs/1"], ["runs/1", "runs/2"])]
    assert pp.refusal(now, "a", {"runs/1", "runs/2", "runs/3"}) is None and pp.refusal(None, "a", set()) is None
    assert "have: 1" in pp.refusal(now, "a", {"runs/1", "runs/3"}) and "have: 2" in pp.refusal(now, "a", set())


@pytest.mark.parametrize(("key", "value"), [
    (("assets", "run_worker_first"), False), (("assets", "run_worker_first"), ["/x"]), (("workers_dev",), True),
    (("preview_urls",), True), (("vars", "ACCESS_AUD"), ""), (("vars", "ACCESS_TEAM_DOMAIN"), "https://evil.example"),
    (("main",), "other.mjs"), (("routes",), []), (("assets",), None), (("vars",), None)])
def test_an_open_configuration_is_not_deployed(world, folder, monkeypatch, key, value):
    real = private_site.build

    def build(out, *args):
        real(out, *args)
        config = place = json.loads((out / "wrangler.json").read_text())
        for k in key[:-1]:
            place = place[k]
        place[key[-1]] = value
        (out / "wrangler.json").write_text(json.dumps(config))

    monkeypatch.setattr(private_site, "build", build)
    res = world("--results-repo", folder, "--replace-site", code=1)
    assert ".".join(key) in res.output or key[0] in res.output or "worker.mjs" in res.output
    assert world.started("wrangler") == []


@pytest.mark.parametrize("how", ["error", "nothing"])
def test_a_deploy_that_did_not_happen_is_no_success(world, folder, how):
    world.say(**{"deploy worker.mjs": how})
    res = world("--results-repo", folder, code=1)
    assert "--check-only" in res.output and world.asked == []


def test_the_errors_of_wrangler_come_first(world, folder):
    world.terminal = False
    text = "X [ERROR] A request to the Cloudflare API failed.\n  conflict [code: 100117]\n" + "+ /assets/x.js\n" * 500 + "the end"
    world.say(deployments_status=[1, "", text])
    lines = world("--results-repo", folder, code=1).output.splitlines()
    assert lines[1:4] == ["X [ERROR] A request to the Cloudflare API failed.", "  conflict [code: 100117]", "..."]
    assert lines[-1] == "the end" and len(lines) < 150
    r = subprocess.CompletedProcess([], 1, "no error line", "")
    assert pp._errors(r) == "no error line"


# ---------------------------------------------------------------- the check


LOGIN_PAGE = f"{TEAM}/cdn-cgi/access/login/bench.example.com?kid=x"


@pytest.mark.parametrize(("status", "location", "state"), [
    (401, "", pp.LOGIN), (302, LOGIN_PAGE, pp.LOGIN),
    (403, "", pp.CLOSED), (503, "", pp.CLOSED),
    (200, "", pp.OPEN), (204, "", pp.OPEN), (206, "", pp.OPEN), (405, "", pp.OPEN),
    (302, "https://other.cloudflareaccess.com/x", pp.UNKNOWN), (302, "http://example.cloudflareaccess.com/", pp.UNKNOWN),
    (302, "https://example.cloudflareaccess.com.evil.example/", pp.UNKNOWN), (302, "/login", pp.UNKNOWN),
    (302, "https://x@evil.example/", pp.UNKNOWN), (302, "https://[", pp.UNKNOWN), (302, "", pp.UNKNOWN),
    (301, LOGIN_PAGE, pp.UNKNOWN), (307, LOGIN_PAGE, pp.UNKNOWN),
    (404, "", pp.UNKNOWN), (500, "", pp.UNKNOWN), (522, "", pp.UNKNOWN), (530, "", pp.UNKNOWN)])
@pytest.mark.parametrize("path", pp.PATHS)
def test_each_answer_of_the_check(world, caplog, path, status, location, state):
    world.answers = {**world.answers, path: (status, location)}
    code = {pp.LOGIN: 0, pp.CLOSED: 0, pp.OPEN: 1, pp.UNKNOWN: 3}[state]
    world("--check-only", code=code)
    assert ("OPEN" in caplog.text) == (state == pp.OPEN)
    assert ("NOT VERIFIED" in caplog.text) == (state == pp.UNKNOWN)
    assert ("closed" in caplog.text) == (state != pp.LOGIN and state != pp.OPEN)
    assert world.started() == [] and world.worker() is None, "only a check"


def test_no_answer_is_not_verified(world, caplog):
    pp.address = lambda s: "http://127.0.0.1:9"   # undone by the fixture's monkeypatch
    world("--check-only", code=3)
    assert "no answer" in caplog.text and "--check-only" in caplog.text


def test_the_check_waits_for_a_new_domain(world, monkeypatch, caplog):
    monkeypatch.setattr(pp, "CHECK_S", 30)
    good = world.answers
    world.answers = lambda worker: good if len(world.asked) > 6 else {**good, "mcp": (530, ""), "data/index.json": (530, "")}
    world("--check-only")


def test_the_check_uses_no_login_of_this_computer(world):
    home = Path(os.environ["HOME"])
    home.mkdir()
    (home / ".netrc").write_text("machine 127.0.0.1 login a password b\n")
    (home / ".netrc").chmod(0o600)
    world("--check-only")
    assert world.asked and all(login is None for _, login in world.asked)


def test_an_open_site_is_closed(world, folder, tmp_path, caplog):
    good, opened = world.answers, {"data/index.json": (200, ""), "mcp": (405, "")}
    world.answers = lambda worker: opened if worker["main"] == "worker.mjs" else {p: (403, "") for p in pp.PATHS}
    world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    worker = world.worker()
    assert "OPEN" in caplog.text and "is closed now" in caplog.text and len(world.deploys()) == 2
    assert worker["main"] == "closed.mjs" and "assets" not in worker
    assert (worker["name"], worker["routes"]) == ("bench-private", [{"pattern": "bench.example.com", "custom_domain": True}])
    assert worker["workers_dev"] is False and worker["preview_urls"] is False
    # what it stood for is still known: the same results may take their place again, others not
    world.answers = good
    os.environ.update(TOKENS)
    world("--results-repo", REPO, code=1)
    os.environ.update(TOKENS)
    world("--results-repo", folder)
    assert world.worker()["main"] == "worker.mjs"


def test_something_else_serves_the_address(world, folder, caplog):
    world.answers = lambda worker: {p: (200, "") for p in pp.PATHS}
    world("--results-repo", folder, code=1)
    assert world.worker()["main"] == "closed.mjs"
    assert "Something else serves this address" in caplog.text and "DNS record" in caplog.text
    assert "is closed now" not in caplog.text


def test_a_site_that_cannot_be_closed_says_so(world, folder, caplog):
    world.answers = lambda worker: {p: (200, "") for p in pp.PATHS}
    world.say(**{"deploy closed.mjs": "error"})
    world("--results-repo", folder, code=1)
    assert "could not be closed" in caplog.text and "Delete the Worker bench-private now" in caplog.text


@pytest.mark.parametrize(("first", "code"), [(302, 3), (200, 1)])
def test_ctrl_c_keeps_the_answers_so_far(world, folder, monkeypatch, caplog, first, code):
    real = pp.ask

    def ask(url, team):
        if url.endswith("mcp") and len(world.deploys()) == 1:
            raise KeyboardInterrupt
        return real(url, team)

    monkeypatch.setattr(pp, "ask", ask)
    good = world.answers
    world.answers = lambda worker: (
        {p: (403, "") for p in pp.PATHS} if worker["main"] == "closed.mjs" else {**good, "data/index.json": (first, LOGIN_PAGE)})
    world("--results-repo", folder, code=code)
    assert ("NOT VERIFIED" in caplog.text) == (code == 3) and ("OPEN" in caplog.text) == (code == 1)
    assert world.worker()["main"] == ("closed.mjs" if code == 1 else "worker.mjs")


def test_ctrl_c_before_the_first_answer_is_not_verified(world, folder, monkeypatch, caplog):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    for name in ("ask", "check"):
        os.environ.update(TOKENS)
        monkeypatch.setattr(pp, name, stop)
        world("--results-repo", folder, code=3)
        assert "NOT VERIFIED" in caplog.text
        caplog.clear()


@pytest.mark.parametrize("args", [["--check-only", "--dry-run"], ["--check-only", "--replace-site"],
                                  ["--check-only", "--results-repo", "x"]])
def test_only_a_check_or_a_publish(world, args):
    world(*args, code=2)


# ---------------------------------------------------------------- files of the package


def test_the_locked_wrangler_is_the_one_of_the_workflow():
    package, lock = (json.loads((pp.WRANGLER / f).read_text()) for f in ("package.json", "package-lock.json"))
    assert package["dependencies"] == {"wrangler": private_site.WRANGLER_VERSION}
    assert lock["packages"]["node_modules/wrangler"]["version"] == private_site.WRANGLER_VERSION
    packages = [p for name, p in lock["packages"].items() if name]
    assert all(p["resolved"].startswith("https://registry.npmjs.org/") and p["integrity"] for p in packages)
    engine = lock["packages"]["node_modules/wrangler"]["engines"]["node"]
    assert engine == f">={pp.NODE[0]}.{pp.NODE[1]}.0"
    guide = (ROOT / "docs" / "install.md").read_text()
    assert f"npx wrangler@{private_site.WRANGLER_VERSION} login" in guide
    assert f"Node.js {pp.NODE[0]}.{pp.NODE[1]} or newer" in guide


def test_the_closed_worker_refuses_everything():
    node = shutil.which("node")
    if not node:
        assert not os.environ.get("CI"), "CI must run the Worker tests"
        pytest.skip("node is not installed")
    script = """
      const worker = (await import(process.argv[1])).default;
      for (const [path, method] of [['/', 'GET'], ['/data/index.json', 'GET'], ['/mcp', 'POST'], ['/x', 'HEAD']]) {
        const res = await worker.fetch(new Request('https://bench.example.com' + path, { method }), {});
        if (res.status !== 403 || res.headers.get('cache-control') !== 'no-store') process.exit(1);
      }"""
    file = private_site.TEMPLATES / "private-site" / "closed.mjs"
    r = subprocess.run([node, "--input-type=module", "-e", script, str(file)], check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- issue #129: scan, Access rules, fonts, offline


def test_scan_catches_every_kind_without_printing_values(world, folder, tmp_path, caplog):
    """Put one synthetic value of each kind into a result; every kind is found and none of the values is printed."""
    secrets = {
        "key": "AKIAIOSFODNN7EXAMPLE",
        "token": "ghp_1234567890abcdefghijklmnopqrstuvwx",
        "password": "password=S3cur3P@ssw0rdValue",
        "account_id": "arn:aws:iam::123456789012:role/bench-runner",
        "private_address": "10.42.7.99",
        "email": "operator.alice@corp-example.org",
        "home_folder": "/home/alice_dev/bench-work",
        "forbidden_word": "ProjectCodenameZephyr",
    }
    words_file = tmp_path / "forbid.txt"
    words_file.write_text("# comment line\n\nProjectCodenameZephyr\n")

    # Each kind individually, in --dry-run, must stop before deploy and never print the secret value
    for kind, secret_val in secrets.items():
        caplog.clear()
        run_id = f"20261201-101500-{kind[:6]:0<6}"
        run = _run(tmp_path / f"one-{kind}", run_id, name=f"run with {secret_val}")
        res = world(run, "--results-repo", folder, "--dry-run", "--forbid-words", words_file, code=1)
        combined = res.output + caplog.text
        assert kind in combined, f"expected kind {kind!r} in output: {combined}"
        assert f"runs/{run_id}/result.json" in combined
        assert secret_val not in combined, f"secret value for {kind!r} leaked into output!"
        assert "123456789012" not in combined
        assert "alice_dev" not in combined
        assert world.deploys() == []

    # All kinds together in one result: every kind is reported, zero values appear, and nothing is written or pushed
    for at in (folder, REPO):
        caplog.clear()
        all_run = _run(tmp_path / f"all-{at == REPO}", RUN, name=" ".join(secrets.values()))
        os.environ.update(TOKENS)
        res = world(all_run, "--results-repo", at, "--forbid-words", words_file, code=1)
        combined = res.output + caplog.text
        for kind, secret_val in secrets.items():
            assert kind in combined
            assert secret_val not in combined
        assert world.deploys() == []
    assert list(folder.iterdir()) == [] and world.published() == []


def test_scan_checks_compressed_files_and_extra_patterns(tmp_path):
    """Compressed files (.gz, .bz2, .xz, .zip) are decompressed and scanned; corrupt ones fail closed."""
    import bz2
    import gzip
    import lzma
    import zipfile

    from ldbench import site_scan

    site_dir = tmp_path / "site"
    pub = site_dir / "public"
    pub.mkdir(parents=True)
    (pub / "a.json.gz").write_bytes(gzip.compress(b'{"note": "-----BEGIN RSA PRIVATE KEY-----\\nabc"}'))
    (pub / "b.txt.bz2").write_bytes(bz2.compress(b"host=db.prod.internal"))
    (pub / "c.txt.xz").write_bytes(lzma.compress(br"path=C:\Users\bob_win\work"))
    with zipfile.ZipFile(pub / "d.zip", "w") as zf:
        zf.writestr("inner.txt", "contact carol@private-org.net")

    findings = site_scan.scan_site(site_dir)
    got = {(f.path, f.kind) for f in findings}
    assert got == {
        ("a.json.gz", "key"),
        ("b.txt.bz2", "private_address"),
        ("c.txt.xz", "home_folder"),
        ("d.zip!inner.txt", "email"),
    }
    with pytest.raises(private_site.InstallError) as exc:
        site_scan.check_site(site_dir)
    msg = str(exc.value)
    for leaked in ("PRIVATE KEY", "db.prod.internal", "bob_win", "carol@private-org.net"):
        assert leaked not in msg

    # Corrupt compressed file fails closed
    bad_dir = tmp_path / "bad"
    (bad_dir / "public").mkdir(parents=True)
    (bad_dir / "public" / "broken.json.gz").write_bytes(b"not a gzip stream")
    with pytest.raises(private_site.InstallError, match="cannot scan compressed file broken.json.gz"):
        site_scan.check_site(bad_dir)


def _cf_app(policies=None, **extra):
    base = {"id": "app-1", "aud": "a" * 64, "domain": "bench.example.com"}
    if policies is not None:
        base["policies"] = policies
    return base | extra


@pytest.mark.parametrize(("apps_resp", "pols_resp", "ok"), [
    # Missing app or wrong AUD or wrong/empty/subpath domain or non-self_hosted type -> refused
    ((200, {"success": True, "result": []}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], aud="b" * 64)]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain="other.example.com")]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain="bench.example.com/sub")]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain="", self_hosted_domains=[])]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain=None)]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], type="saas")]}), None, False),
    # Missing policies -> refused
    ((200, {"success": True, "result": [_cf_app([])]}), (200, {"success": True, "result": []}), False),
    # Bypass policy -> refused
    ((200, {"success": True, "result": [_cf_app([{"decision": "bypass", "include": [{"everyone": {}}]}])]}), None, False),
    ((200, {"success": True, "result": [_cf_app([
        {"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]},
        {"decision": "bypass", "include": [{"ip": {"ip": "1.2.3.4/32"}}]},
    ])]}), None, False),
    # Everyone or unrestricted CIDR (0.0.0.0/0, ::/0) include without restricting require -> refused
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"everyone": {}}]}])]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"everyone": {}}], "require": []}])]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"ip": {"ip": "0.0.0.0/0"}}]}])]}), None, False),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"ip": {"ip": "::/0"}}]}])]}), None, False),
    # Only deny policy (no allow) -> refused
    ((200, {"success": True, "result": [_cf_app([{"decision": "deny", "include": [{"everyone": {}}]}])]}), None, False),
    # API errors / malformed responses -> refused
    ((403, {"success": False, "errors": [{"message": "cf-secret-1"}]}), None, False),
    ((500, "cf-secret-1"), None, False),
    ((200, "not json"), None, False),
    # Valid: everyone + restricting require
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"everyone": {}}], "require": [{"email_domain": {"domain": "acme.com"}}]}])]}), None, True),
    # Valid: policies fetched from /access/apps/<id>/policies
    ((200, {"success": True, "result": [_cf_app()]}), (200, {"success": True, "result": [{"decision": "allow", "include": [{"email": {"email": "a@acme.com"}}]}]}), True),
    # Valid: wildcard domain and uppercase scheme covering bench.example.com
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain="*.example.com")]}), None, True),
    ((200, {"success": True, "result": [_cf_app([{"decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}], domain="HTTPS://BENCH.EXAMPLE.COM")]}), None, True),
])
def test_missing_or_open_access_rule_stops_before_deploy(world, folder, tmp_path, caplog, apps_resp, pols_resp, ok):
    world.access_apps = apps_resp
    world.access_policies = pols_resp
    res = world(_run(tmp_path / "out"), "--results-repo", folder, code=0 if ok else 1)
    assert bool(world.deploys()) is ok
    assert "cf-secret-1" not in res.output + caplog.text
    if not ok:
        assert list(folder.iterdir()) == []


@pytest.mark.parametrize("open_path", [
    "", "index.html", "data/index.json", "data/runs.json", "data/meta.json", "mcp",
    "assets/index-test.js", f"runs/{RUN}/result.json",
])
def test_any_unprotected_path_after_deploy_closes_site(world, folder, tmp_path, caplog, open_path):
    """Every kind of path is probed after deploy; if any single one answers HTTP 200, closed.mjs replaces the Worker."""
    good = dict(world.answers)
    opened = {**good, open_path: (200, "")}
    world.answers = lambda worker: opened if worker["main"] == "worker.mjs" else {p: (403, "") for p in opened}
    world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    assert "OPEN" in caplog.text
    assert world.worker()["main"] == "closed.mjs"
    assert len(world.deploys()) == 2


def test_web_app_has_no_third_party_autoloaded_urls():
    """The web app bundles fonts locally and has no third-party URLs loaded automatically by the browser."""
    import re

    web = ROOT / "web" / "bench"
    pkg = json.loads((web / "package.json").read_text())
    deps = pkg.get("dependencies") or {}
    assert "@fontsource-variable/inter" in deps
    assert "@fontsource-variable/jetbrains-mono" in deps
    main_tsx = (web / "src" / "main.tsx").read_text()
    assert "@fontsource-variable/inter" in main_tsx
    assert "@fontsource-variable/jetbrains-mono" in main_tsx

    # Check source files and (if built) dist/ files for any auto-loaded third-party URLs
    targets = [web / "index.html", *(p for p in (web / "src").rglob("*") if p.is_file())]
    dist = web / "dist"
    if dist.is_dir():
        targets.extend(p for p in dist.rglob("*") if p.is_file() and p.suffix in (".html", ".css", ".js"))

    auto_load_html = re.compile(
        r"""<(?:link|script|img|iframe|source)\b[^>]*\b(?:href|src)\s*=\s*["']\s*(?:https?:)?//""", re.IGNORECASE)
    auto_load_css = re.compile(
        r"""(?:@import\s+(?:url\()?["']?|url\(\s*["']?)\s*(?:https?:)?//""", re.IGNORECASE)

    for path in targets:
        text = path.read_text(encoding="utf-8", errors="replace")
        assert "fonts.googleapis.com" not in text, f"third-party font URL in {path}"
        assert "fonts.gstatic.com" not in text, f"third-party font URL in {path}"
        if path.suffix == ".html":
            assert not auto_load_html.search(text), f"third-party auto-loaded tag in {path}"
        if path.suffix == ".css":
            assert not auto_load_css.search(text), f"third-party CSS resource in {path}"


def test_offline_dry_run_uses_prepared_node_modules_without_network(world, folder, tmp_path, monkeypatch):
    """--dry-run --offline uses pre-installed node_modules and never calls npm ci."""
    fake_repo = tmp_path / "repo"
    (fake_repo / "web" / "bench" / "public").mkdir(parents=True)
    (fake_repo / "web" / "bench" / "package-lock.json").write_text("{}")
    (fake_repo / "docs").mkdir(parents=True)
    (fake_repo / "mcp" / "src").mkdir(parents=True)
    (fake_repo / "mcp" / "src" / "index.ts").write_text("export const siteMcp = null;")
    fake_wrangler = tmp_path / "wrangler-tpl"
    fake_wrangler.mkdir()
    (fake_wrangler / "package-lock.json").write_text("{}")

    monkeypatch.setattr(pp, "REPO_ROOT", fake_repo)
    monkeypatch.setattr(pp, "WRANGLER", fake_wrangler)

    # Simulate network switched off: any `npm ci` call fails immediately
    (world.place / "npm-ci-fails").touch()

    # Without prepared node_modules -> fails clearly with preparation instructions
    res = world("--results-repo", folder, "--dry-run", "--offline", code=1)
    assert "npm ci --prefix web/bench" in res.output

    # Prepare web/bench/node_modules with esbuild only (missing vite) -> still fails clearly
    esbuild = fake_repo / "web" / "bench" / "node_modules" / ".bin" / "esbuild"
    esbuild.parent.mkdir(parents=True)
    esbuild.write_text((world.bin / "npm").read_text())
    esbuild.chmod(0o755)
    res = world("--results-repo", folder, "--dry-run", "--offline", code=1)
    assert "npm ci --prefix web/bench" in res.output

    # Add vite -> now fails clearly about wrangler/node_modules
    vite = fake_repo / "web" / "bench" / "node_modules" / ".bin" / "vite"
    vite.write_text((world.bin / "npm").read_text())
    vite.chmod(0o755)
    res = world("--results-repo", folder, "--dry-run", "--offline", code=1)
    assert "npm ci --prefix src/ldbench/templates/private-site/wrangler" in res.output

    # Prepare wrangler/node_modules too -> offline dry-run succeeds with zero `npm ci` calls
    wrangler_bin = fake_wrangler / "node_modules" / ".bin" / "wrangler"
    wrangler_bin.parent.mkdir(parents=True)
    wrangler_bin.write_text((world.bin / "npm").read_text())
    wrangler_bin.chmod(0o755)
    world(_run(tmp_path / "out"), "--results-repo", folder, "--dry-run", "--offline")
    assert not [p for p in world.started("npm") if p["args"] and p["args"][0] == "ci"]
    assert any("--dry-run" in p["args"] for p in world.started("wrangler"))

    # --offline requires --dry-run and a local folder
    world("--results-repo", folder, "--offline", code=2)
    world("--results-repo", REPO, "--dry-run", "--offline", code=1)


@pytest.mark.parametrize("bad_page2", [
    {"id": "p2", "decision": "bypass", "include": [{"everyone": {}}]},
    {"id": "p2", "decision": "allow", "include": [{"everyone": {}}]},
])
def test_access_policy_paginates_and_catches_page2_bypass_or_everyone(world, folder, tmp_path, bad_page2):
    """P1-1: Cloudflare /access/apps and /policies pagination is followed; page 2 bypass/everyone fails closed."""
    world.access_apps = lambda page: (
        200,
        {"success": True, "result": [_cf_app(aud="b" * 64)] if page == 1 else [_cf_app()],
         "result_info": {"page": page, "per_page": 100, "total_pages": 2}},
    )
    world.access_policies = lambda page: (
        200,
        {"success": True,
         "result": [{"id": "p1", "decision": "allow", "include": [{"email_domain": {"domain": "acme.com"}}]}]
         if page == 1 else [bad_page2],
         "result_info": {"page": page, "per_page": 100, "total_pages": 2}},
    )
    res = world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    assert world.deploys() == [] and list(folder.iterdir()) == []
    assert "bypass" in res.output or "everyone" in res.output


def test_access_policy_page_cap_fails_closed(world, folder, tmp_path, monkeypatch):
    """Exceeding MAX_CF_PAGES fails closed instead of silently trusting partial results."""
    monkeypatch.setattr(pp, "MAX_CF_PAGES", 2)
    world.access_apps = lambda page: (
        200,
        {"success": True, "result": [_cf_app(aud="b" * 64)],
         "result_info": {"page": page, "per_page": 100, "total_pages": 5}},
    )
    res = world(_run(tmp_path / "out"), "--results-repo", folder, code=1)
    assert "more than 2 pages" in res.output and world.deploys() == []


def test_scan_catches_json_escaped_assignments(tmp_path):
    """P1-4: JSON-escaped quotes around key/token/password/account_id assignments are all caught."""
    from ldbench import site_scan

    cases = [
        ("password", 'password="S3cur3P@ss"'),
        ("key", 'api_key="sk-secretkey12345"'),
        ("token", 'access_token="tok_secret123456"'),
        ("account_id", 'aws_account_id="123456789012"'),
    ]
    for expected_kind, snippet in cases:
        site_dir = tmp_path / expected_kind
        pub = site_dir / "public"
        pub.mkdir(parents=True)
        (pub / "result.json").write_text(json.dumps({"err": snippet}))
        findings = site_scan.scan_site(site_dir)
        assert (expected_kind in {f.kind for f in findings}), (expected_kind, findings)
        with pytest.raises(private_site.InstallError) as exc:
            site_scan.check_site(site_dir)
        assert expected_kind in str(exc.value)
        assert "S3cur3P@ss" not in str(exc.value)
        assert "sk-secretkey12345" not in str(exc.value)
        assert "tok_secret123456" not in str(exc.value)
        assert "123456789012" not in str(exc.value)


def test_scan_nested_archives_and_decompression_limits(tmp_path, monkeypatch):
    """P1-5: nested archives (.zip containing .gz) are scanned, and oversized/deep/many-entry archives fail closed."""
    import gzip
    import zipfile

    from ldbench import site_scan

    # Nested .zip -> inner/result.json.gz containing a secret
    nested = tmp_path / "nested"
    (nested / "public").mkdir(parents=True)
    inner_gz = gzip.compress(b'{"note": "operator.nested@corp-example.org"}')
    with zipfile.ZipFile(nested / "public" / "bundle.zip", "w") as zf:
        zf.writestr("inner/result.json.gz", inner_gz)
    findings = site_scan.scan_site(nested)
    assert {(f.path, f.kind) for f in findings} == {("bundle.zip!inner/result.json.gz", "email")}
    with pytest.raises(private_site.InstallError) as exc:
        site_scan.check_site(nested)
    assert "operator.nested@corp-example.org" not in str(exc.value)

    # Oversized compressed entry (bomb) fails closed
    bomb = tmp_path / "bomb"
    (bomb / "public").mkdir(parents=True)
    (bomb / "public" / "bomb.txt.gz").write_bytes(gzip.compress(b"a" * 4096))
    monkeypatch.setattr(site_scan, "MAX_ENTRY_BYTES", 1024)
    with pytest.raises(private_site.InstallError, match="uncompressed size exceeds limit"):
        site_scan.check_site(bomb)

    # Total uncompressed budget exceeded across multiple files fails closed
    monkeypatch.setattr(site_scan, "MAX_ENTRY_BYTES", 8192)
    monkeypatch.setattr(site_scan, "MAX_TOTAL_BYTES", 1500)
    total = tmp_path / "total"
    (total / "public").mkdir(parents=True)
    (total / "public" / "a.txt.gz").write_bytes(gzip.compress(b"a" * 1000))
    (total / "public" / "b.txt.gz").write_bytes(gzip.compress(b"b" * 1000))
    with pytest.raises(private_site.InstallError, match="total uncompressed size exceeds limit"):
        site_scan.check_site(total)

    # Excessive zip entry count fails closed
    monkeypatch.setattr(site_scan, "MAX_TOTAL_BYTES", 1024 * 1024)
    monkeypatch.setattr(site_scan, "MAX_ZIP_ENTRIES", 3)
    many = tmp_path / "many"
    (many / "public").mkdir(parents=True)
    with zipfile.ZipFile(many / "public" / "many.zip", "w") as zf:
        for i in range(4):
            zf.writestr(f"f{i}.txt", "ok")
    with pytest.raises(private_site.InstallError, match="too many entries"):
        site_scan.check_site(many)

    # Excessive archive nesting depth fails closed
    deep = tmp_path / "deep"
    (deep / "public").mkdir(parents=True)
    blob = b"ok"
    for _ in range(site_scan.MAX_ARCHIVE_DEPTH + 1):
        blob = gzip.compress(blob)
    (deep / "public" / "a.txt.gz.gz.gz.gz").write_bytes(blob)
    with pytest.raises(private_site.InstallError, match="archive nesting exceeds limit"):
        site_scan.check_site(deep)


def test_scan_refuses_symlinks(tmp_path):
    """P2: symlinks in the site directory are refused by site_scan."""
    from ldbench import site_scan

    site_dir = tmp_path / "sym"
    (site_dir / "public").mkdir(parents=True)
    (site_dir / "public" / "leak.txt").symlink_to("/etc/hostname")
    with pytest.raises(private_site.InstallError, match="links are not allowed"):
        site_scan.check_site(site_dir)


def test_scan_has_no_false_positives_on_worker_and_mcp_source(tmp_path):
    """Real worker.mjs, mcp/src/index.ts (and compiled mcp.mjs when esbuild is present) have zero scan findings."""
    from ldbench import site_scan

    worker = private_site.TEMPLATES / "private-site" / "worker.mjs"
    assert site_scan.scan_text(worker.read_text(), "worker.mjs") == []

    mcp_src = ROOT / "mcp" / "src" / "index.ts"
    assert site_scan.scan_text(mcp_src.read_text(), "mcp.mjs") == []

    esbuild = ROOT / "web" / "bench" / "node_modules" / ".bin" / "esbuild"
    if esbuild.is_file():
        mcp_out = tmp_path / "mcp.mjs"
        subprocess.run([str(esbuild), str(mcp_src), "--format=esm", "--target=es2022", f"--outfile={mcp_out}"],
                       check=True, capture_output=True)
        assert site_scan.scan_text(mcp_out.read_text(), "mcp.mjs") == []
