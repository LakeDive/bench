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
    for tool in ("esbuild", "wrangler"):
        program(Path("node_modules/.bin") / tool)
elif args == ["run", "build"]:
    Path("dist/assets").mkdir(parents=True)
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
        self.answers = {"data/index.json": (302, f"{TEAM}/cdn-cgi/access/login/x"), "mcp": (401, "")}
        self.asked: list[tuple[str, str | None]] = []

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
        r = subprocess.run([GIT, "-C", str(self.bare), "ls-tree", "-r", "--name-only", "results"], check=False,
                           capture_output=True, text=True)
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
    w.program("git", f"os.execv({GIT!r}, ['git', *args])\n")

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            w.api_seen.append((self.path, self.headers["Authorization"]))
            self.send_response(w.api_status)
            self.send_header("Location", self.path)
            self.end_headers()
            self.wfile.write(json.dumps(w.visibility).encode())

        def log_message(self, *args):
            pass

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            w.asked.append((self.path, self.headers["Authorization"]))
            answers = w.answers(w.worker()) if callable(w.answers) else w.answers
            status, location = answers[self.path.lstrip("/")]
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
    monkeypatch.setattr(site_data, "_build_meta", lambda out: {})   # slow, and the same for every site
    for name, value in (("SETTLE_S", 0), ("RETRY_S", 0.01), ("CHECK_S", 0.1)):
        monkeypatch.setattr(pp, name, value)
    # the command changes its environment: give it a small one, and put the old one back after the test
    config = tmp_path / "gitconfig"
    config.write_text("".join(f'[url "file://{tmp_path}/server/"]\n\tinsteadOf = {u}\n' for u in (
        "https://github.com/", "https://gitlab.com/", "https://git.example.com/", "git@git.example.com:")))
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
    assert worker["vars"] == {"ACCESS_TEAM_DOMAIN": TEAM, "ACCESS_AUD": "a" * 64, "LAKEDIVE_RUNS": "1",
                              "LAKEDIVE_RESULTS_SOURCE": private_site.repository_source("github.com", "acme/bench-results")}
    assert [" ".join(p["args"][:2]) for p in world.started("wrangler")] == ["deployments status", "deploy --config"]
    assert world.asked == [("/data/index.json", None), ("/mcp", None)]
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
            assert p["env"]["GIT_CONFIG_VALUE_0"] == login and "GIT_TRACE_CURL" not in p["env"]
            assert p["env"]["GIT_CONFIG_KEY_1"] == "core.hooksPath" and "other-secret-4" not in env
        else:
            assert login.split()[-1] not in env and "-secret-" not in env.replace("cf-secret-1", "")
    # no install script of a package runs
    assert all("--ignore-scripts" in p["args"] for p in world.started("npm") if p["args"][0] == "ci")
    assert not set(TOKENS) & set(os.environ)


def test_without_a_token_wrangler_uses_its_own_login(world, folder, tmp_path):
    for key in (*TOKENS, *OTHERS):
        del os.environ[key]
    world(_run(tmp_path / "out"), "--results-repo", folder)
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
    logins = {(p["env"]["GIT_CONFIG_KEY_0"], p["env"]["GIT_CONFIG_VALUE_0"]) for p in world.started("git")}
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

    def slow(*args):
        publishing.push_results(theirs, f"file://{world.bare}", False, replace=False)
        return real(*args)

    monkeypatch.setattr(pp, "build_app", slow)
    world(_run(tmp_path / "out"), "--results-repo", REPO)
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "2"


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


# ---------------------------------------------------------------- what is deployed now


def test_a_site_with_other_results_stays(world, folder, tmp_path):
    world(_run(tmp_path / "out"), _run(tmp_path / "out", SECOND), "--results-repo", folder)
    before = world.worker()
    other = tmp_path / "other"
    other.mkdir()
    refused = [(other, "another repository or folder"), (REPO, "another repository or folder")]
    shutil.rmtree(folder / "runs" / SECOND)
    refused.append((folder, "2 runs, but the results have only 1"))
    for at, why in refused:
        os.environ.update(TOKENS)
        # a run added now does not hide that another one is missing
        res = world(_run(tmp_path / f"new-{len(why)}-{at == other}", THIRD), "--results-repo", at, code=1)
        assert why in res.output and "--replace-site" in res.output and world.worker() == before
    assert world.asked == [("/data/index.json", None), ("/mcp", None)], "nothing was deployed, so nothing is checked"
    world("--results-repo", other, "--replace-site")
    assert world.worker()["vars"]["LAKEDIVE_RUNS"] == "1"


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
    (_status(V1), _view(SAME, _var("LAKEDIVE_RUNS", "1")), False),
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
    now = [{"LAKEDIVE_RESULTS_SOURCE": "a", "LAKEDIVE_RUNS": "1"}, {"LAKEDIVE_RESULTS_SOURCE": "a", "LAKEDIVE_RUNS": "5"}]
    assert pp.refusal(now, "a", 5, 0) is None and pp.refusal(None, "a", 0, 0) is None
    assert "5 runs" in pp.refusal(now, "a", 4, 0) and "5 runs" in pp.refusal(now, "a", 5, 1)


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
    world("--results-repo", REPO, code=1)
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


def test_an_interrupted_check_is_not_verified(world, folder, monkeypatch, caplog):
    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(pp, "check", stop)
    world("--results-repo", folder, code=3)
    assert "NOT VERIFIED" in caplog.text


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
