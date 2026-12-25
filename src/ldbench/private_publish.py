"""`ldbench publish-private-site`: add runs to private results, and build, deploy and check the site from a computer.

The site is the one of private_site.py: a Cloudflare Worker that checks the Cloudflare Access login before every file.
Here one command does what the workflows of a private GitHub install do:

  results   a private repository (its `results` branch) or a folder; finished runs are added, never replaced
  build     the web app and the MCP server from the checkout, then private_site.build
  compare   the site that is there now must show the same results, and no run that would get lost. This comes first,
            and again before the deploy
  deploy    with the wrangler of templates/private-site/wrangler/package-lock.json
  check     without a login the site must refuse; if it answers, a Worker that refuses everything takes its place

Tokens leave the environment first. The git commands that reach the server and the check of the repository get theirs.
Cloudflare's goes to wrangler, and without a terminal to one request to Cloudflare: who has the site's address? Npm and
the build get none: what they start with is listed in PASSED_ON. When something cannot be told, the command stops.
"""

from __future__ import annotations

import filecmp
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from . import private_site, site, site_scan
from .onprem import REPO_ROOT, TEMPLATES
from .private_site import FOLDER_ID, SOURCE_VAR, InstallError
from .publishing import publish_run, push_results
from .util import log, read_json

NODE = (22, 19)   # what the pinned wrangler asks for
WRANGLER = TEMPLATES / "private-site" / "wrangler"

CLOUDFLARE_TOKEN = "CLOUDFLARE_API_TOKEN"
CLOUDFLARE_API = "https://api.cloudflare.com/client/v4/"
# other names of a Cloudflare login that wrangler reads; no program gets them
OTHER_LOGINS = ("CF_API_TOKEN", "CLOUDFLARE_API_KEY", "CF_API_KEY", "CLOUDFLARE_EMAIL", "CF_EMAIL")
# What git may take from the environment: settings, logins and how to connect. The rest (GIT_DIR, GIT_WORK_TREE,
# GIT_INDEX_FILE, ...) can make it work on another repository, and GIT_TRACE* writes the login to a file.
GIT_KEPT = re.compile(r"GIT_(?:CONFIG_(?:COUNT|KEY_\d+|VALUE_\d+|PARAMETERS|GLOBAL|SYSTEM|NOSYSTEM)|SSH(?:_COMMAND|_VARIANT)?|"
                      r"ASKPASS|TERMINAL_PROMPT|EXEC_PATH|ALLOW_PROTOCOL|(?:SSL|PROXY|HTTP)_\w+)")
# all that npm, the build and wrangler see of the environment
PASSED_ON = re.compile(
    r"PATH|HOME|USER|LOGNAME|SHELL|TERM|TZ|LANG|LANGUAGE|LC_\w+|TMPDIR|TMP|TEMP|XDG_\w+|NO_COLOR|"
    r"(?i:https?_proxy|all_proxy|no_proxy)|NODE_EXTRA_CA_CERTS|NODE_USE_SYSTEM_CA|SSL_CERT_FILE|SSL_CERT_DIR|"
    r"(?i:npm_config_(?:registry|proxy|https_proxy|noproxy|cafile|cache|userconfig))|"
    r"NVM_DIR|NVM_BIN|FNM_DIR|FNM_MULTISHELL_PATH|VOLTA_HOME|ASDF_DIR|ASDF_DATA_DIR")


@dataclass(frozen=True)
class Service:
    """A public host of private repositories, whose API says whether one is private."""

    host: str
    token: str     # environment variable
    user: str      # that goes with the token in git
    tool: str      # command line program that can ask instead
    api: str
    path: str      # of a repository in the API
    name: str      # field with its owner/name


SERVICES = (
    Service("github.com", "GITHUB_TOKEN", "x-access-token", "gh", "https://api.github.com/", "repos/{}", "full_name"),
    Service("gitlab.com", "GITLAB_TOKEN", "oauth2", "glab", "https://gitlab.com/api/v4/", "projects/{}",
            "path_with_namespace"),
)

LOGIN, CLOSED, OPEN, UNKNOWN = "login", "closed", "open", "unknown"
PATHS = ("", "index.html", "data/index.json", "data/runs.json", "data/meta.json", "mcp")   # what the check asks for
SETTLE_S, RETRY_S, CHECK_S = 10, 10, 300
VERIFIED, FAILED, NOT_VERIFIED = 0, 1, 3   # exit codes (2: wrong command line)


# ---------------------------------------------------------------- tokens and programs


def take_tokens(environ: MutableMapping[str, str]) -> dict[str, str]:
    """Remove the tokens from the environment, so that no program gets one by accident, and return them. Also remove
    what would point git to another repository: git's own environment is always added to this one."""
    found = {k: (environ.pop(k, None) or "").strip() for k in (CLOUDFLARE_TOKEN, *(s.token for s in SERVICES))}
    for key in list(environ):
        if key in OTHER_LOGINS or (key.startswith("GIT_") and not GIT_KEPT.fullmatch(key)):
            del environ[key]
    for key, value in found.items():
        if not re.fullmatch(r"[\x21-\x7e]*", value):
            raise InstallError(f"{key} has characters that no token has; copy it again")
    return {k: v for k, v in found.items() if v}


def clean_env(environ: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in environ.items() if PASSED_ON.fullmatch(k)}


def _start(cmd: Sequence[str], env: Mapping[str, str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    log.debug("$ %s", " ".join(cmd))
    return subprocess.run(cmd, check=False, capture_output=True, text=True, cwd=cwd, env=dict(env),
                          stdin=subprocess.DEVNULL)


def _tail(r: subprocess.CompletedProcess, chars: int = 1500) -> str:
    text = re.sub(r"\x1b\[[0-9;]*m", "", f"{r.stdout}\n{r.stderr}")
    return "\n".join(line for line in text.splitlines() if line.strip())[-chars:]


def _errors(r: subprocess.CompletedProcess) -> str:
    """What a failed wrangler says: its error lines first, which can be far above the end, then the end."""
    lines = _tail(r, 1_000_000).splitlines()
    errors = [line[:500] for line in lines if "[ERROR]" in line or "[code: " in line][:20]
    return "\n".join([*errors, "...", _tail(r)]) if errors else _tail(r)


def _step(what: str, cmd: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
    log.info("%s ...", what)
    r = _start(cmd, env, cwd)
    if r.returncode != 0:
        raise InstallError(f"{what} failed:\n{_tail(r)}")


def check_tools(env: Mapping[str, str]) -> None:
    missing = [t for t in ("git", "node", "npm") if not shutil.which(t)]
    if missing:
        raise InstallError(f"{', '.join(missing)} not found. This command needs git and Node.js {NODE[0]}.{NODE[1]} or "
                           "newer with npm. The LakeDive image has no npm: run it from a checkout on your computer")
    version = _start(["node", "--version"], env).stdout.strip()
    m = re.match(r"v(\d+)\.(\d+)\.", version)
    if not m or (int(m[1]), int(m[2])) < NODE:
        raise InstallError(f"Node.js {NODE[0]}.{NODE[1]} or newer is needed, not {version or 'an unknown version'}")


# ---------------------------------------------------------------- the results


@dataclass(frozen=True)
class Repository:
    url: str       # for git; never with a login
    server: str    # https://host[:port], or "" for ssh
    host: str
    path: str      # owner/name
    port: str = ""   # ":2222" when it is not the usual one of https or ssh

    @property
    def service(self) -> Service | None:
        return next((s for s in SERVICES if self.host == s.host), None)


def _parse(url: str) -> tuple[str, str, str] | None:
    """(host, unusual port, owner/name) of a repository's URL as git takes it; None for anything else."""
    host = r"(?P<host>[A-Za-z0-9][A-Za-z0-9.-]*)"
    m = (re.fullmatch(rf"https://(?:[^/@\s]*@)?{host}(?P<port>:\d+)?/(?P<path>.+)", url)
         or re.fullmatch(rf"ssh://(?:[\w.-]+@)?{host}(?P<port>:\d+)?/(?P<path>.+)", url)
         or re.fullmatch(rf"[\w.-]+@{host}:(?P<path>.+)", url))
    path = m["path"].strip("/").removesuffix(".git") if m else ""
    if not m or not re.fullmatch(r"[A-Za-z0-9_~-][\w.~-]*(?:/[A-Za-z0-9_~-][\w.~-]*)*", path, re.ASCII):
        return None
    name = m["host"].lower().rstrip(".")
    # www.github.com, ssh.github.com and altssh.gitlab.com are the same service
    name = next((s.host for s in SERVICES if name.endswith(f".{s.host}")), name)
    port = m.groupdict().get("port") or ""
    return name, "" if port == (":443" if url.startswith("https://") else ":22") else port, path


def results_at(text: str) -> Repository | Path:
    """What --results-repo names: a repository's URL or an existing folder."""
    if "://" not in text and not re.match(r"[\w.-]+@[^/]+:", text):
        folder = Path(text)
        if not folder.is_dir():
            raise InstallError("--results-repo is no folder. Create it to start a new one, or give a repository with "
                               "its full URL, e.g. https://github.com/acme/bench-results")
        return folder.absolute()
    if text.startswith("https://") and "@" in text:   # not repeated: this can be a token
        raise InstallError("--results-repo has a login in its URL. Leave it out and set GITHUB_TOKEN or GITLAB_TOKEN")
    if not (parsed := _parse(text)):
        raise InstallError("--results-repo takes a folder, or a repository as https://host/owner/name or "
                           "git@host:owner/name")
    name, port, path = parsed
    if not text.startswith("https://"):
        return Repository(text, "", name, path, port)
    server = f"https://{name}{port}"
    return Repository(f"{server}/{path}.git", server, name, path, port)


def _bearer(token: str):
    def sign(r: requests.PreparedRequest) -> requests.PreparedRequest:   # an auth function: a ~/.netrc is not used
        r.headers["Authorization"] = f"Bearer {token}"
        return r
    return sign


def check_private(repo: Repository, tokens: Mapping[str, str], said_private: bool) -> None:
    """Stop unless the repository is private: its service says so or, for another host, the person who runs this."""
    service = repo.service
    if not service:
        if not said_private:
            raise InstallError(f"ldbench cannot tell whether {repo.path} on {repo.host} is private. If only people who "
                               "may see the results can read it, add --results-repo-is-private")
        return
    where = service.path.format(quote(repo.path, safe="") if service.tool == "glab" else repo.path)
    token, data, problem = tokens.get(service.token), None, ""
    if token:
        try:
            r = requests.get(service.api + where, auth=_bearer(token), timeout=30, allow_redirects=False)
            data = r.json() if r.status_code == 200 else None
            problem = f"{service.host} answers {service.token} with HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            problem = f"{service.host} gave no answer ({type(e).__name__})"
    elif shutil.which(service.tool):
        r = _start([service.tool, "api", "--hostname", service.host, where], os.environ)
        try:
            data = json.loads(r.stdout) if r.returncode == 0 else None
        except ValueError:
            pass
        problem = f"`{service.tool} api` gave no answer; is it signed in (`{service.tool} auth login`)?"
    else:
        problem = f"set {service.token}, or install {service.tool} and sign in with `{service.tool} auth login`"
    if not isinstance(data, dict):
        raise InstallError(f"cannot tell whether {repo.path} is private, so nothing was sent there: {problem}")
    if str(data.get(service.name, "")).lower() != repo.path.lower():
        raise InstallError(f"{service.host} answers for another repository than {repo.path}; use its current name")
    if data.get("visibility") != "private":
        raise InstallError(f"{repo.path} is not private ({service.host} says: {data.get('visibility') or 'unknown'}), "
                           "so nothing was sent there. The results and the site's files must be in a private repository")


def git_login(repo: Repository, tokens: Mapping[str, str], environ: Mapping[str, str]) -> tuple[dict, dict]:
    """Environments for git: for commands that stay on this computer, and with the login for those that reach the server.
    Without a token git uses its own login there."""
    service = repo.service
    try:
        own = [(environ[f"GIT_CONFIG_KEY_{i}"], environ[f"GIT_CONFIG_VALUE_{i}"])
               for i in range(int(environ.get("GIT_CONFIG_COUNT") or 0))]
    except (KeyError, ValueError):
        own = []
    # Programs that git would start and nobody needs here. Git reads GIT_CONFIG_PARAMETERS last, so these win.
    off = {"core.hooksPath": os.devnull, "core.fsmonitor": "false", "commit.gpgSign": "false", "push.gpgSign": "false",
           "maintenance.auto": "false", "gc.auto": "0"}

    def env(token: str | None, off: Mapping[str, str]) -> dict[str, str]:
        parameters = [environ.get("GIT_CONFIG_PARAMETERS", ""), *(f"'{k}'='{v}'" for k, v in off.items())]
        # the trace settings of a config file would write what git does, with its settings, to another file
        return {**private_site.git_env(repo.server, token, service.user if service else "", own),
                "GIT_CONFIG_PARAMETERS": " ".join(parameters).strip(),
                "GIT_TRACE2": "0", "GIT_TRACE2_EVENT": "0", "GIT_TRACE2_PERF": "0"}

    token = tokens.get(service.token) if service and repo.server else None
    local = env(None, off)
    # with a token nobody needs the programs that ask for a login; an empty helper removes all others
    return local, {**env(token, off | {"credential.helper": ""}), "GIT_ASKPASS": ""} if token else local


def check_remote(clone: Path, repo: Repository, git: Mapping[str, str]) -> bool:
    """Stop unless git reads from and pushes to the repository that was checked. Its settings can send both elsewhere
    (insteadOf, pushInsteadOf, pushurl, includeIf), so ask git itself, in the clone that pushes. Returns whether
    it uses https."""
    env, https = {**os.environ, **git}, False
    # a program that git would start in the place of its own transport
    other = _start(["git", "-C", str(clone), "config", "--get-all", "remote.origin.vcs"], env).stdout.strip()
    for args in (["origin"], ["--push", "--all", "origin"]):
        r = _start(["git", "-C", str(clone), "remote", "get-url", *args], env)
        urls = r.stdout.splitlines()
        for url in urls if r.returncode == 0 and urls else [""]:
            at, by_https = _parse(url), url.startswith("https://")
            https |= by_https
            same_path = at and (at[2].lower() == repo.path.lower() if repo.service else at[2] == repo.path)
            # another port is another server; from https to ssh and back only the usual port is known to be the same
            port = repo.port if by_https == bool(repo.server) else ""
            same_port = at and (at[1] == port or (repo.service and not by_https))   # ssh.github.com:443
            if other or not at or at[0] != repo.host or not same_path or not same_port:
                raise InstallError(f"git on this computer would not use {repo.path} on {repo.host}, but another address, "
                                   "so nothing was sent. See `git config --show-origin --get-regexp "
                                   "'insteadof|pushurl|vcs'` and remove that setting, or name the other address in "
                                   "--results-repo")
    return https


def check_folder(folder: Path) -> None:
    """Stop when the next commit of a git checkout could publish the results in this folder."""
    # `git -C` finds the checkout as a commit there would; also one that starts on another file system
    env = {**os.environ, "LC_ALL": "C", "GIT_DISCOVERY_ACROSS_FILESYSTEM": "1"}
    git = ["git", "-C", str(folder)]
    inside = _start([*git, "rev-parse", "--is-inside-work-tree"], env)
    if inside.returncode != 0 and "not a git repository (or any" in inside.stderr:
        return
    if inside.returncode != 0:
        raise InstallError(f"cannot tell whether {folder} is in a git checkout: {_tail(inside, 300)}")
    if inside.stdout.strip() == "true":
        probes = [FOLDER_ID, *(f"{d}/x/{f}" for d in ("runs", "unlisted") for f in ("result.json.gz", "events.csv"))]
        ignored = _start([*git, "check-ignore", *probes], env).stdout.splitlines()
        tracked = _start([*git, "ls-files", "--", "."], env)
        if len(ignored) < len(probes) or tracked.returncode != 0 or tracked.stdout:
            raise InstallError(f"{folder} is in a git checkout that does not ignore it, so a commit there could publish "
                               "the results. Keep them in a folder outside any checkout, or give a private repository")


def _runs(folder: Path) -> set[str]:
    return {p.name for p in (folder / "runs").iterdir()} if (folder / "runs").is_dir() else set()


def _same(a: Path, b: Path) -> bool:
    def equal(x: Path, y: Path) -> bool:   # another computer can compress the same result to other bytes
        return filecmp.cmp(x, y, shallow=False) or (x.name == "result.json.gz" and read_json(x) == read_json(y))

    files = [{p.relative_to(d) for p in d.rglob("*") if p.is_file()} for d in (a, b)]
    return files[0] == files[1] and all(equal(a / f, b / f) for f in files[0])


def add_run(run_dir: Path, folder: Path) -> None:
    """Add a run to a results folder. A run that is there already is never replaced."""
    with tempfile.TemporaryDirectory(prefix="lakedive-run-") as tmp:
        ready, _ = publish_run(run_dir, Path(tmp), unlisted=False, private=True)
        dest = folder / "runs" / run_dir.name
        if dest.exists():
            if not _same(ready, dest):
                raise InstallError(f"the results already have a run {run_dir.name} with other content; it was not changed")
            log.info("the results already have run %s", run_dir.name)
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = folder / f".adding-{run_dir.name}-{os.getpid()}"   # half a copy never counts as a run
        try:
            shutil.copytree(ready, part)
            part.rename(dest)
        finally:
            shutil.rmtree(part, ignore_errors=True)


def check_shown(runs: Sequence[Path], tmp: Path, forbid_words: Path | None = None) -> None:
    """Stop when the site cannot show one of the runs or it holds private values: nothing is added or pushed."""
    for run in runs:
        trial = tmp / "trial" / run.name
        publish_run(run, trial / "results", unlisted=False, private=True)
        try:
            site.build_data(trial / "results", trial / "site", links=False)
            problem = "" if private_site.served_runs(trial / "site") == {f"runs/{run.name}"} else "its result.json cannot be read"
        except Exception as e:  # noqa: BLE001 - whatever is wrong with it, it is not added
            problem = f"{type(e).__name__}: {e}"
        if problem:
            raise InstallError(f"the site cannot show run {run.name} ({problem}); nothing was added")
        site_scan.check_directory(trial / "site", forbid_words)
        site_scan.check_directory(trial / "results", forbid_words)


def _check_links(folder: Path) -> None:
    for d in ("runs", "unlisted"):   # a link could put any file of this computer on the site
        if (folder / d).exists() or (folder / d).is_symlink():
            private_site.no_links(folder / d)


class Results:
    """The results the site is built from: `before` they change, `add` runs, then `latest` is the folder to build from."""

    def __init__(self, at: Repository | Path, tmp: Path, git: Mapping[str, str], login: Mapping[str, str], dry_run: bool):
        self.at, self.tmp, self.git, self.login, self.dry_run = at, tmp, git, login, dry_run
        self.before = self._fetch("before")
        self.added: set[str] = set()
        self.new_id = secrets.token_hex(16)   # for a folder that has none

    def add(self, runs: Sequence[Path]) -> None:
        folder = self.before
        known = _runs(folder)
        if self.dry_run and isinstance(self.at, Path) and runs:
            folder = self._overlay(folder)
        if isinstance(self.at, Path) and not self.dry_run and not (self.at / FOLDER_ID).exists():
            with (self.at / FOLDER_ID).open("x") as f:   # "x": another publish at this moment must not lose its id
                f.write(self.new_id + "\n")
        for run in runs:
            if isinstance(self.at, Path) or self.dry_run or run.name in known:
                add_run(run, folder)
            else:
                push_results(run, self.at.url, unlisted=False, replace=False, env=dict(self.git),
                             login=dict(self.login), before_push=lambda clone: check_remote(clone, self.at, self.git),
                             private=True)
        self.added = {r.name for r in runs} - known
        for run in sorted(self.added):
            log.info("%s run %s", "dry run: would add" if self.dry_run else "added", run)
        self.folder = folder

    def latest(self) -> Path:
        """Fetched again: somebody else may have added a run while the site was prepared."""
        if self.dry_run:
            return self.folder
        folder = self._fetch("latest")
        if gone := self.added - _runs(folder):
            raise InstallError(f"{', '.join(sorted(gone))} is no longer in the results; the site was not changed")
        return folder

    def source(self) -> str:
        if isinstance(self.at, Repository):
            return private_site.repository_source(self.at.host, self.at.path)
        return private_site.folder_source(self.at) or private_site.source_of_id(self.new_id)

    def _fetch(self, name: str) -> Path:
        if isinstance(self.at, Path):
            folder = self.at
        else:
            folder, empty = self.tmp / name, self.tmp / f"{name}-remote"
            # before anything is read: another repository without results would look like the first publish
            for cmd in (["init", "-q", str(empty)], ["-C", str(empty), "remote", "add", "origin", self.at.url]):
                _start(["git", *cmd], {**os.environ, **self.git})
            if not check_remote(empty, self.at, self.git):
                self.login = self.git   # ssh signs in by itself
            if private_site.clone_results(self.at.url, folder, self.login, self.git):
                check_remote(folder, self.at, self.git)
            else:
                log.info("%s has no results branch yet", self.at.path)
        _check_links(folder)
        return folder

    def _overlay(self, folder: Path) -> Path:
        """A stand-in for the results folder that a dry run can add to."""
        overlay = self.tmp / "overlay"
        for d in ("runs", "unlisted"):
            (overlay / d).mkdir(parents=True)
            for p in (folder / d).iterdir() if (folder / d).is_dir() else ():
                (overlay / d / p.name).symlink_to(p)
        return overlay


# ---------------------------------------------------------------- the web app, the MCP server, wrangler


def terminal() -> bool:
    """Whether wrangler can ask a person."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def build_app(tmp: Path, env: Mapping[str, str], site_dir: Path | None, mcp: Path | None, *,
              offline: bool = False) -> tuple[Path, Path]:
    """The built web app and MCP server: those given, else built from copies of this checkout's sources."""
    if site_dir and mcp:
        return site_dir.absolute(), mcp.absolute()
    web = REPO_ROOT / "web" / "bench"
    if not (web / "package-lock.json").is_file() or not (REPO_ROOT / "mcp" / "src" / "index.ts").is_file():
        raise InstallError("this ldbench has no sources of the site next to it. Run it from a checkout of the "
                           "repository (`uv run ldbench ...`), or give --site-dir and --mcp")
    work = tmp / "src" / "web" / "bench"

    def skip(folder: str, names: list[str]) -> set[str]:
        top = {"node_modules", "dist"} if Path(folder) == web else set()
        # results of local development, and settings that vite would build in
        local = {"data", "runs", "u"} if Path(folder) == web / "public" else set()
        return {n for n in names if n in top | local or n.startswith(".env")}

    shutil.copytree(web, work, ignore=skip)
    shutil.copytree(REPO_ROOT / "docs", tmp / "src" / "docs")   # the site's docs pages
    if offline:
        nm = web / "node_modules"
        need_esbuild = not mcp and not (nm / ".bin" / "esbuild").is_file()
        need_vite = not site_dir and not (nm / ".bin" / "vite").is_file()
        if not nm.is_dir() or need_esbuild or need_vite:
            raise InstallError(
                "offline mode needs web/bench/node_modules prepared first. Run once with a network:\n"
                "  npm ci --prefix web/bench --ignore-scripts --no-audit --no-fund")
        (work / "node_modules").symlink_to(nm)
    else:
        _step("npm ci (web app)", ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], env, work)
    if not site_dir:
        _step("build the web app", ["npm", "run", "build"], env, work)
    if not mcp:
        _step("build the MCP server", [str(work / "node_modules" / ".bin" / "esbuild"),
                                       str(REPO_ROOT / "mcp" / "src" / "index.ts"), "--format=esm", "--target=es2022",
                                       f"--outfile={tmp / 'mcp' / 'index.js'}"], env, work)
    return (site_dir or work / "dist").absolute(), (mcp or tmp / "mcp" / "index.js").absolute()


def install_wrangler(tmp: Path, env: Mapping[str, str], *, offline: bool = False) -> Path:
    if offline:
        program = WRANGLER / "node_modules" / ".bin" / "wrangler"
        if not program.is_file():
            raise InstallError(
                "offline mode needs wrangler's node_modules prepared first. Run once with a network:\n"
                "  npm ci --prefix src/ldbench/templates/private-site/wrangler --ignore-scripts --no-audit --no-fund")
        return program
    shutil.copytree(WRANGLER, tmp / "wrangler", ignore=shutil.ignore_patterns("node_modules"))
    _step(f"install wrangler {private_site.WRANGLER_VERSION}",
          ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], env, tmp / "wrangler")
    return tmp / "wrangler" / "node_modules" / ".bin" / "wrangler"


@dataclass(frozen=True)
class Wrangler:
    """The pinned wrangler; the only program that gets the Cloudflare token (address_problem asks with it too)."""

    program: Path
    env: Mapping[str, str]
    token: str | None

    def _env(self, **more: str) -> dict[str, str]:
        login = {CLOUDFLARE_TOKEN: self.token} if self.token else {}
        return {**self.env, "WRANGLER_SEND_METRICS": "false", **login, **more}

    def read(self, folder: Path, *args: str) -> subprocess.CompletedProcess:
        return _start([str(self.program), *args, "--json", "--config", "wrangler.json"], self._env(), folder)

    def dry_run(self, folder: Path) -> None:
        env = {**self.env, "WRANGLER_SEND_METRICS": "false"}
        _step("wrangler deploy --dry-run", [str(self.program), "deploy", "--config", "wrangler.json", "--dry-run",
                                            "--outdir", str(folder.parent / "dry-run")], env, folder)

    def deploy(self, folder: Path, questions: bool) -> str | None:
        """Deploy the folder; None, or what went wrong. With `questions` and a terminal, wrangler asks before it takes
        the address from another Worker or DNS record; otherwise it takes it."""
        done = folder.parent / f"{folder.name}.deployed"
        cmd, env = [str(self.program), "deploy", "--config", "wrangler.json"], self._env(WRANGLER_OUTPUT_FILE_PATH=str(done))
        if questions and terminal():
            log.debug("$ %s", " ".join(cmd))
            r = subprocess.run(cmd, check=False, cwd=folder, env=env)
        else:
            r = _start(cmd, env, folder)
        if r.returncode != 0:
            return f"wrangler deploy failed (exit {r.returncode})" + (f":\n{_errors(r)}" if r.stderr is not None else "")
        # after a "no" to one of its questions wrangler ends without an error
        text = done.read_text() if done.is_file() else ""
        return None if re.search(r'^\{"type":"deploy",', text, re.MULTILINE) else "wrangler ended without a deploy"


def check_config(folder: Path, s: Mapping[str, str]) -> None:
    """Read back what is about to be deployed, and stop if one of the settings that keep the site closed is not there."""
    config = json.loads((folder / "wrangler.json").read_text())
    assets, variables = config.get("assets") or {}, config.get("vars") or {}
    template = TEMPLATES / "private-site" / "worker.mjs"
    checks = {
        "assets.run_worker_first": assets.get("run_worker_first") is True,
        "workers_dev": config.get("workers_dev") is False,
        "preview_urls": config.get("preview_urls") is False,
        "routes": config.get("routes") == [{"pattern": s["domain"], "custom_domain": True}],
        "vars.ACCESS_TEAM_DOMAIN": bool(s["team"]) and variables.get("ACCESS_TEAM_DOMAIN") == s["team"],
        "vars.ACCESS_AUD": bool(s["aud"]) and variables.get("ACCESS_AUD") == s["aud"],
        "worker.mjs": config.get("main") == "worker.mjs"
                      and (folder / "worker.mjs").read_bytes() == template.read_bytes(),
    }
    if wrong := [k for k, ok in checks.items() if not ok]:
        raise InstallError(f"the site was not deployed: {', '.join(wrong)} in its configuration would leave it open")


# ---------------------------------------------------------------- what is deployed now


def deployed(wrangler: Wrangler, folder: Path, name: str) -> list[dict[str, str]] | None:
    """The variables of every version of the Worker that serves requests now; None when there is no such Worker."""
    def answer(r: subprocess.CompletedProcess) -> dict:
        try:
            data = json.loads(r.stdout) if r.returncode == 0 else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise InstallError(f"cannot read what is deployed as {name} now, so nothing was deployed. Is "
                               f"{CLOUDFLARE_TOKEN} right, or wrangler signed in (`npx wrangler login`)?\n{_errors(r)}")
        return data

    r = wrangler.read(folder, "deployments", "status", "--name", name)
    # Cloudflare's codes for "this Worker does not exist" (wrangler: isWorkerNotFoundError)
    codes = set(re.findall(r"\[code: (\d+)\]", r.stderr))
    if r.returncode != 0 and codes and codes <= {"10007", "10090"}:
        return None
    versions = answer(r).get("versions")
    ids = [v.get("version_id") if isinstance(v, dict) else None for v in versions] if isinstance(versions, list) else []
    if not ids or not all(isinstance(i, str) and re.fullmatch(r"[0-9a-f-]{36}", i) for i in ids):
        raise InstallError(f"cannot read which version of {name} is deployed now, so nothing was deployed")
    found = []
    for i in ids:
        bindings = (answer(wrangler.read(folder, "versions", "view", i, "--name", name)).get("resources") or {}).get("bindings")
        found.append({b["name"]: str(b.get("text")) for b in bindings if isinstance(b, dict) and b.get("name")
                      and b.get("type") == "plain_text"} if isinstance(bindings, list) else {})
    return found


def refusal(now: list[dict[str, str]] | None, source: str, served: set[str]) -> str | None:
    """Why a site with these runs (their folders) must not take the place of the one that is there, or None."""
    new = private_site.run_hashes(private_site.run_variables(served)) or set()
    lost: set[str] = set()
    for variables in now or ():
        there = private_site.run_hashes(variables)
        if not variables.get(SOURCE_VAR) or there is None:
            return "it does not say which results it shows (another Worker, or a site of an older or newer LakeDive)"
        if variables[SOURCE_VAR] != source:
            return "it shows the results of another repository or folder"
        lost |= there - new
    return f"runs that it shows and the results do not have: {len(lost)}" if lost else None


def address_problem(token: str | None, s: Mapping[str, str]) -> str | None:
    """None when Cloudflare says that the site's address belongs to its Worker already. The Worker itself cannot tell:
    wrangler uploads it before it handles the address.
    https://developers.cloudflare.com/api/resources/workers/subresources/domains/methods/list/"""
    unknown = f"it is not known whether the Worker {s['name']} has the address {s['domain']}"
    if not token:
        return f"{unknown} ({CLOUDFLARE_TOKEN} is not set, so ldbench cannot ask Cloudflare)"
    try:
        r = requests.get(f"{CLOUDFLARE_API}accounts/{s['account']}/workers/domains", params={"hostname": s["domain"]},
                         auth=_bearer(token), timeout=30, allow_redirects=False)
        data = r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError) as e:
        return f"{unknown} (Cloudflare gave no answer: {type(e).__name__})"
    found = data.get("result") if isinstance(data, dict) and data.get("success") is True else None
    if not isinstance(found, list) or not all(isinstance(d, dict) for d in found):
        return f"{unknown} (Cloudflare answers with HTTP {r.status_code})"
    owners = [d.get("service") for d in found if d.get("hostname") == s["domain"]]
    if owners != [s["name"]]:
        return f"the Worker {s['name']} does not have the address {s['domain']} yet"
    return None


MAX_CF_PAGES = 50


def _covers_domain(app_domain: str, site_domain: str) -> bool:
    """Whether a Cloudflare Access application domain pattern covers the entire site domain."""
    cleaned = app_domain.strip().lower().removeprefix("https://").removeprefix("http://")
    host, _, path = cleaned.partition("/")
    if path and path != "*":
        return False
    host, target = host.rstrip("."), site_domain.strip().lower().rstrip(".")
    if host == target:
        return True
    return host.startswith("*.") and target.endswith(host[1:]) and target.count(".") >= host.count(".")


def _is_unrestricted(rule: object) -> bool:
    """Whether an Access rule lets everyone in (everyone, or 0.0.0.0/0 / ::/0 CIDR)."""
    if not isinstance(rule, dict):
        return False
    if "everyone" in rule:
        return True
    ip_rule = rule.get("ip")
    if isinstance(ip_rule, dict) and isinstance(ip_rule.get("ip"), str):
        try:
            if ipaddress.ip_network(ip_rule["ip"].strip(), strict=False).prefixlen == 0:
                return True
        except ValueError:
            return True
    return False


def _has_restricting_rule(rules: object) -> bool:
    return isinstance(rules, list) and any(isinstance(r, dict) and bool(r) and not _is_unrestricted(r) for r in rules)


def _cf_get(token: str, path: str, what: str) -> list:
    """Fetch every page of a Cloudflare v4 list endpoint; fail closed on errors or page cap."""
    items: list = []
    for page in range(1, MAX_CF_PAGES + 1):
        try:
            r = requests.get(f"{CLOUDFLARE_API}{path}", params={"page": page, "per_page": 100},
                             auth=_bearer(token), timeout=30, allow_redirects=False)
            data = r.json() if r.status_code == 200 else None
        except (requests.RequestException, ValueError) as e:
            raise InstallError(f"the site was not deployed: cannot read {what} (Cloudflare gave no answer: "
                               f"{type(e).__name__})") from None
        result = data.get("result") if isinstance(data, dict) and data.get("success") is True else None
        if not isinstance(result, list):
            raise InstallError(f"the site was not deployed: cannot read {what} (Cloudflare answers with HTTP "
                               f"{r.status_code})")
        items.extend(result)
        info = data.get("result_info")
        if isinstance(info, dict) and isinstance(info.get("total_pages"), int):
            total_pages = info["total_pages"]
            if total_pages <= 0 or page >= total_pages:
                return items
        elif len(result) < 100:
            return items
    raise InstallError(f"the site was not deployed: {what} has more than {MAX_CF_PAGES} pages")


def check_access_policy(token: str | None, s: Mapping[str, str]) -> None:
    """Read the Cloudflare Access application and its policies before deploying; refuse a missing or open rule.
    https://developers.cloudflare.com/api/resources/zero_trust/subresources/access/subresources/applications/"""
    if not token:
        raise InstallError(
            f"the site was not deployed: {CLOUDFLARE_TOKEN} is not set, so ldbench cannot read the Cloudflare Access "
            f"policy for {s['domain']}. Set {CLOUDFLARE_TOKEN} with Account -> Access: Apps and Policies -> Read")
    apps = _cf_get(token, f"accounts/{s['account']}/access/apps", "Cloudflare Access applications")
    app = next((a for a in apps if isinstance(a, dict) and a.get("aud") == s["aud"]), None)
    if not app:
        raise InstallError(
            f"the site was not deployed: no Cloudflare Access application matching LAKEDIVE_ACCESS_AUD was found "
            f"for {s['domain']}")
    app_type = app.get("type")
    if app_type is not None and app_type != "self_hosted":
        raise InstallError(
            f"the site was not deployed: the Cloudflare Access application type {app_type!r} is not self_hosted")
    domains: list[str] = []
    if isinstance(app.get("domain"), str) and app["domain"].strip():
        domains.append(app["domain"])
    if isinstance(app.get("self_hosted_domains"), list):
        domains.extend(d for d in app["self_hosted_domains"] if isinstance(d, str) and d.strip())
    if not domains or not any(_covers_domain(d, s["domain"]) for d in domains):
        raise InstallError(
            f"the site was not deployed: the Cloudflare Access application does not cover {s['domain']}")
    inline = app.get("policies")
    if isinstance(inline, list) and inline and all(isinstance(p, dict) and "decision" in p and "include" in p for p in inline):
        policies = inline
    else:
        app_id = app.get("id")
        if not isinstance(app_id, str) or not app_id.strip():
            raise InstallError("the site was not deployed: the Cloudflare Access application has no login policy")
        policies = _cf_get(token, f"accounts/{s['account']}/access/apps/{app_id}/policies",
                           "Cloudflare Access policies")
    if not policies:
        raise InstallError("the site was not deployed: the Cloudflare Access application has no login policy")
    has_allow = False
    for policy in policies:
        if not isinstance(policy, dict):
            raise InstallError("the site was not deployed: the Cloudflare Access application has a malformed policy")
        decision = policy.get("decision")
        if decision == "bypass":
            raise InstallError(
                "the site was not deployed: the Cloudflare Access application has a bypass policy that skips login")
        if decision in ("allow", "non_identity"):
            include = policy.get("include")
            require = policy.get("require") or []
            if not isinstance(include, list) or not include or not all(isinstance(r, dict) and r for r in include):
                raise InstallError(
                    "the site was not deployed: a Cloudflare Access policy has no valid include rules")
            if any(_is_unrestricted(r) for r in include) and not _has_restricting_rule(require):
                raise InstallError(
                    "the site was not deployed: a Cloudflare Access policy lets everyone in without restricting who "
                    "may sign in")
            has_allow = True
        elif decision == "deny":
            continue
        else:
            raise InstallError(
                f"the site was not deployed: unknown Cloudflare Access policy decision {decision!r}")
    if not has_allow:
        raise InstallError("the site was not deployed: the Cloudflare Access application has no allow policy")


def check_deployed(wrangler: Wrangler, tmp: Path, s: Mapping[str, str], source: str, served: set[str]) -> None:
    """Stop when the deploy would take something away: runs of the site that is there, or an address in use."""
    folder = tmp / "now"
    folder.mkdir(exist_ok=True)
    (folder / "wrangler.json").write_text(json.dumps({"name": s["name"], "account_id": s["account"]}))
    now = deployed(wrangler, folder, s["name"])
    if why := refusal(now, source, served):
        raise InstallError(f"the site was not deployed, because the Worker {s['name']} would lose something: {why}. "
                           "Check --results-repo and LAKEDIVE_SITE_NAME. If it is right to replace it, add "
                           "--replace-site")
    if not terminal() and (problem := address_problem(wrangler.token, s)):
        raise InstallError(f"the site was not deployed: {problem}. Without a terminal wrangler cannot ask, and takes the "
                           "address from another Worker or DNS record that uses it. Run this in a terminal, or look in the "
                           "Cloudflare dashboard that nothing else uses the address and add --replace-site")


# ---------------------------------------------------------------- the check


def address(s: Mapping[str, str]) -> str:
    return f"https://{s['domain']}"


def ask(url: str, team: str) -> tuple[str, str]:
    """(state, what happened) of one request without a login."""
    try:
        # an auth function that adds nothing: no login of a ~/.netrc
        with requests.get(url, auth=lambda r: r, allow_redirects=False, timeout=20, stream=True) as r:
            code, location = r.status_code, r.headers.get("Location", "")
    except (requests.RequestException, OSError, ValueError) as e:
        return UNKNOWN, f"no answer ({type(e).__name__})"
    if 200 <= code < 300 or code == 405:   # 405: the Worker's answer after its login check
        return OPEN, f"HTTP {code}"
    if code == 401:   # Cloudflare Access with Managed OAuth
        return LOGIN, "HTTP 401"
    if code == 302:
        try:
            to = urlsplit(location)
            same = to.scheme == "https" and to.netloc.lower() == urlsplit(team).netloc
        except ValueError:
            same = False
        return (LOGIN, "asks for the login") if same else (UNKNOWN, "HTTP 302 to something else than your Access team")
    return (CLOSED if code in (403, 503) else UNKNOWN), f"HTTP {code}"


def check_paths(public: Path) -> tuple[str, ...]:
    """Every kind of path on the built site to probe without a login after deploy."""
    found = list(PATHS)
    if (public / "assets").is_dir():
        asset = next((p for p in sorted((public / "assets").rglob("*")) if p.is_file()), None)
        if asset:
            found.append(asset.relative_to(public).as_posix())
    for top in ("runs", "u"):
        if (public / top).is_dir():
            res = next((p for p in sorted((public / top).glob("*/result.json")) if p.is_file()), None)
            if res:
                found.append(res.relative_to(public).as_posix())
            prof = next((p for p in sorted((public / top).glob("*/profiles/*.html")) if p.is_file()), None)
            if prof:
                found.append(prof.relative_to(public).as_posix())
    return tuple(dict.fromkeys(found))


def check(base: str, team: str, seconds: float, paths: Sequence[str] = PATHS) -> dict[str, tuple[str, str]]:
    """Ask for every kind of path without a login, until all give a clear answer, one is open, or the time
    is up. Ctrl-C ends it with the answers so far."""
    end = time.monotonic() + seconds
    answers = dict.fromkeys(paths, (UNKNOWN, "not asked: interrupted"))
    try:
        while True:
            for path in paths:
                if answers[path][0] == UNKNOWN:
                    answers[path] = ask(f"{base}/{path}", team)
            states = {state for state, _ in answers.values()}
            if OPEN in states or UNKNOWN not in states or time.monotonic() >= end:
                break
            time.sleep(RETRY_S)
    except KeyboardInterrupt:
        log.warning("the check was interrupted")
    return answers


def verdict(base: str, answers: Mapping[str, tuple[str, str]]) -> int:
    """Say what the answers mean; the exit code."""
    states = {state for state, _ in answers.values()}
    for path, (state, what) in answers.items():
        level = log.error if state == OPEN else log.info if state == LOGIN else log.warning
        level("%s/%s without a login: %s%s", base, path, what, " - OPEN" if state == OPEN else "")
        if what == "HTTP 403":
            log.warning("closed, but Cloudflare Access does not ask for a login there: check the domain of the Access "
                        "application")
        elif what == "HTTP 503":
            log.warning("closed because its login settings do not work; the Worker's log says why")
    if OPEN in states:
        return FAILED
    if UNKNOWN in states:
        log.error("NOT VERIFIED: nobody knows yet that %s is closed. A new domain can need a few minutes. Check again "
                  "with: ldbench publish-private-site --check-only", base)
        return NOT_VERIFIED
    return VERIFIED


def close(wrangler: Wrangler, folder: Path, s: Mapping[str, str], variables: Mapping[str, str],
          paths: Sequence[str] = PATHS) -> None:
    """Put a Worker that refuses everything in the place of the site, and check again. It keeps the variables of the
    site, so that the next publish still compares."""
    base = address(s)
    log.error("OPEN: %s answers without a login. Replacing it with a Worker that refuses everything ...", base)
    folder.mkdir()
    shutil.copy(TEMPLATES / "private-site" / "closed.mjs", folder / "closed.mjs")
    config = private_site.wrangler_config(s) | {"main": "closed.mjs", "vars": dict(variables)}
    del config["assets"]
    (folder / "wrangler.json").write_text(json.dumps(config, indent=2) + "\n")
    if problem := wrangler.deploy(folder, questions=False):
        log.error("%s", problem)
        log.error("OPEN: the site could not be closed. Delete the Worker %s now: Cloudflare dashboard, Workers & Pages, "
                  "%s, Settings, Delete", s["name"], s["name"])
        return
    end = time.monotonic() + CHECK_S
    while True:   # the old version answers for a few seconds more
        time.sleep(SETTLE_S)
        states = {ask(f"{base}/{path}", s["team"])[0] for path in paths}
        if OPEN not in states:
            break
        if time.monotonic() >= end:
            log.error("OPEN: %s still answers, although the Worker %s now refuses everything. Something else serves this "
                      "address. In the Cloudflare dashboard, switch off what uses it: a route of another Worker, a "
                      "custom domain of a Pages project, or a DNS record of that name", base, s["name"])
            return
    if UNKNOWN in states:
        log.error("the Worker %s now refuses everything, but %s gives no clear answer yet. Check again with: ldbench "
                  "publish-private-site --check-only", s["name"], base)
    else:
        log.error("%s is closed now: it refuses everybody. Find out why it was open before you publish again", base)


# ---------------------------------------------------------------- the command


def check_only(env: Mapping[str, str]) -> int:
    s = private_site.settings(env)
    code = verdict(address(s), check(address(s), s["team"], CHECK_S))
    if code == FAILED:
        log.error("nothing was changed. Close it: publish the site again, or delete the Worker %s in the Cloudflare "
                  "dashboard", s["name"])
    return code


def publish(run_dirs: Sequence[Path], results_repo: str, *, said_private: bool = False, site_dir: Path | None = None,
            mcp: Path | None = None, replace_site: bool = False, dry_run: bool = False,
            forbid_words: Path | None = None, offline: bool = False) -> int:
    """Everything; the exit code. Raises before the deploy when something is wrong, and then the site is unchanged."""
    tokens = take_tokens(os.environ)
    s = private_site.settings(os.environ)
    env = clean_env(os.environ)
    if offline and not dry_run:
        raise InstallError("--offline only works with --dry-run")
    check_tools(env)
    at = results_at(results_repo)
    if offline and not isinstance(at, Path):
        raise InstallError("--offline needs a local folder for --results-repo, not a repository URL")
    if forbid_words is not None:
        site_scan.load_forbid_words(forbid_words)
    runs = [Path(os.path.abspath(d)) for d in run_dirs]
    for run in runs:
        private_site.check_run(run)
    if len({r.name for r in runs}) < len(runs):
        raise InstallError("a run is named twice")
    git: Mapping[str, str] = {}
    login: Mapping[str, str] = {}
    if isinstance(at, Path):
        check_folder(at)
    else:
        if dry_run:
            log.info("dry run: not asked whether %s is private", at.path)
        else:
            check_private(at, tokens, said_private)
        git, login = git_login(at, tokens, os.environ)

    with tempfile.TemporaryDirectory(prefix="lakedive-site-") as name:   # only its owner can read it
        tmp = Path(name).resolve()
        check_shown(runs, tmp, forbid_words=forbid_words)
        if not dry_run:
            check_access_policy(tokens.get(CLOUDFLARE_TOKEN), s)
        results = Results(at, tmp, git, login, dry_run)
        app, mcp_file = build_app(tmp, env, site_dir, mcp, offline=offline)
        wrangler = Wrangler(install_wrangler(tmp, env, offline=offline), env, tokens.get(CLOUDFLARE_TOKEN))
        folder, source = tmp / "site", results.source()
        if replace_site:
            log.warning("--replace-site: what is deployed as %s now is not compared", s["name"])
        elif not dry_run:   # before the results change, so that they stay as they are when this stops
            check_deployed(wrangler, tmp, s, source, site.served(results.before) | {f"runs/{r.name}" for r in runs})
        results.add(runs)
        # links to a repository and its workflow only when it is the one that was found to be private
        linked = isinstance(at, Repository) and at.host == "github.com" and not dry_run \
            and os.environ.get("GITHUB_REPOSITORY", "").lower() == at.path.lower()
        site_env = {k: v for k, v in os.environ.items() if k != "GITHUB_REPOSITORY"}
        repo_url = None
        if linked:
            site_env["GITHUB_REPOSITORY"], repo_url = at.path, f"https://{at.host}/{at.path}"
        private_site.build(folder, site_env, results.latest(), app, mcp_file, source, repo_url)
        check_config(folder, s)
        site_scan.check_site(folder, forbid_words)
        served = private_site.served_runs(folder / "public")
        log.info("runs on the site: %d", len(served))
        if dry_run:
            wrangler.dry_run(folder)
            log.info("dry run: nothing was added to the results, deployed or checked at %s", address(s))
            return VERIFIED
        if not replace_site:   # again: somebody else may have published meanwhile
            check_deployed(wrangler, tmp, s, source, served)
        probe_paths = check_paths(folder / "public")
        log.info("deploying %s to %s ...", s["name"], address(s))
        try:
            if problem := wrangler.deploy(folder, questions=True):
                raise InstallError(f"{problem}\nThe site may have changed in part. After a minute, run: "
                                   "ldbench publish-private-site --check-only")
            log.info("checking that the site refuses without a login (up to %d minutes) ...", CHECK_S // 60)
            time.sleep(SETTLE_S)   # the new version needs a moment to replace the previous one
            answers = check(address(s), s["team"], CHECK_S, paths=probe_paths)
        except KeyboardInterrupt:
            answers = {path: (UNKNOWN, "not asked: interrupted") for path in probe_paths}
        code = verdict(address(s), answers)
        if code == FAILED:
            try:
                close(wrangler, tmp / "closed", s, private_site.wrangler_config(s, source, served)["vars"],
                      paths=probe_paths)
            except (KeyboardInterrupt, OSError) as e:
                log.error("OPEN: closing the site was interrupted (%s). Delete the Worker %s now in the Cloudflare "
                          "dashboard", type(e).__name__, s["name"])
        return code
