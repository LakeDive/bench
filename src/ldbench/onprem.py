"""On-prem install with one image: `lakedive-bench setup`, `serve`, `chart` and `compose`.

`setup` prepares a GitLab project for the issue bot and is safe to run again: it creates the project if it is
missing, adds the files that are missing (CI file, cluster profile, issue template), the labels and the pipeline
schedules, and sets the CI/CD variables it knows. Files that already exist are never changed, so your edits stay;
upgrades only change the LAKEDIVE_IMAGE variable.

`serve` is the site and the MCP server in one process on one port: the UI baked into the image, the data built
from the project's `results` branch (refreshed every few minutes), and the MCP routes. The Helm chart and the
Compose file run it; `chart` and `compose` print them from the image, so an air-gapped network needs nothing else.

Every setting comes from environment variables (the chart and the Compose file set them):

  GITLAB_URL, GITLAB_PROJECT (path, e.g. data/lakedive-bench), GITLAB_TOKEN
  LAKEDIVE_IMAGE      the image the CI jobs run (registry/bench:version)
  BENCH_SITE_URL      where people open the site; also the MCP server and the live-progress server
  TRINO_URL, TRINO_CATALOG, TRINO_USER, LAKEDIVE_PROFILE   the first cluster profile
  TRINO_PASSWORD      optional: set as the CI/CD variable, else you set it in GitLab
  TRINO_LOGIN         password (default), or token: the first profile reads the CI/CD variable TRINO_TOKEN
  OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET, TOKEN_SECRET       optional: MCP sign-in with GitLab
"""

from __future__ import annotations

import io
import os
import shutil
import signal
import subprocess
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import requests

from . import __version__
from .util import log

TEMPLATES = Path(__file__).parent / "templates"
APP = Path(os.environ.get("LAKEDIVE_APP_DIR", "/opt/lakedive"))
REPO_ROOT = Path(__file__).resolve().parents[2]

LABELS = {
    "benchmark": "#1f75cb",
    "benchmark: approved": "#108548",
    "benchmark: publish": "#6e49cb",
}
BOT_SCHEDULE = "LakeDive issue bot"
SITE_SCHEDULE = "LakeDive site (GitLab Pages)"


def default_image() -> str:
    return f"ghcr.io/lakedive/bench:v{__version__}"


# ---------------------------------------------------------------- files from the image


def chart_dir() -> Path:
    for d in (APP / "chart", REPO_ROOT / "deploy" / "helm" / "lakedive-bench"):
        if (d / "Chart.yaml").exists():
            return d
    raise FileNotFoundError("the Helm chart is not in this image or checkout")


def chart_tgz() -> bytes:
    """The Helm chart as a .tgz (what `helm package` writes), for `helm install <file>`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(chart_dir(), arcname="lakedive-bench", filter=lambda t: None if t.name.endswith(".tgz") else t)
    return buf.getvalue()


def compose_file() -> str:
    return (TEMPLATES / "compose.yaml").read_text().replace("__LAKEDIVE_IMAGE__", default_image())


def gitlab_ci() -> str:
    return (TEMPLATES / "gitlab-ci.yml").read_text().replace("__LAKEDIVE_IMAGE__", default_image())


def profile_yaml(name: str, url: str, catalog: str, user: str, login: str = "password") -> str:
    return (
        f"name: {name}\n"
        f"title: Trino ({name})\n"
        "status: available\n"
        "runner: onprem-runner\n"
        "cluster:\n"
        "  type: external\n"
        f"  url: {url}\n"
        f"  catalog: {catalog}\n"
        f"  user: {user}\n"
        f"  {login}_env: TRINO_{login.upper()}   # the CI/CD variable with the {login}\n"
        "resources: {}\n"
        "scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100]}\n"
        "max_targets: 1\n"
        "load: {max_users: 32}\n"
    )


def issue_template(profile: str) -> str:
    return (
        "### What are you testing?\n\n<!-- Short description -->\n\n"
        "### Baseline\n\nexternal\n\n### Change\n\n_No response_\n\n### Benchmark\n\ntpch\n\n"
        f"### Scale factor\n\n10\n\n### Cluster profile\n\n{profile}\n\n"
        "### Repetitions\n\nstandard\n\n### Queries\n\nall\n\n/label ~benchmark\n"
    )


# ---------------------------------------------------------------- setup


class GitLab:
    def __init__(self, url: str, token: str):
        self.base = url.rstrip("/") + "/api/v4"
        self.s = requests.Session()
        self.s.headers["PRIVATE-TOKEN"] = token

    def req(self, method: str, path: str, ok404: bool = False, **kw) -> Any:
        r = self.s.request(method, self.base + path, timeout=30, **kw)
        if ok404 and r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise RuntimeError(f"GitLab {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.text else None


def _enc(s: str) -> str:
    return quote(s, safe="")


def setup_gitlab(gitlab_url: str, project: str, token: str, *, image: str, site_url: str | None = None,
                 trino_url: str | None = None, trino_catalog: str = "iceberg", trino_user: str = "ldbench",
                 profile: str = "trino", trino_password: str | None = None, progress: bool = False,
                 pages: bool = False, trino_login: str = "password") -> dict:
    """Make the GitLab project ready for the issue bot. Returns what it did, for the log."""
    gl = GitLab(gitlab_url, token)
    done: dict[str, list[str]] = {"created": [], "kept": []}

    proj = gl.req("GET", f"/projects/{_enc(project)}", ok404=True)
    if proj is None:
        ns_path, _, name = project.rpartition("/")
        body: dict[str, Any] = {"path": name, "name": name, "visibility": "private",
                                "default_branch": "main", "initialize_with_readme": True}
        if ns_path:
            ns = gl.req("GET", f"/namespaces/{_enc(ns_path)}", ok404=True)
            if ns is None:
                raise RuntimeError(f"GitLab group {ns_path!r} not found, or the token cannot see it")
            body["namespace_id"] = ns["id"]
        proj = gl.req("POST", "/projects", json=body)
        done["created"].append(f"project {project}")
    pid = proj["id"]
    branch = proj.get("default_branch") or "main"

    files = {".gitlab-ci.yml": gitlab_ci(), ".gitlab/issue_templates/benchmark.md": issue_template(profile)}
    if trino_url:
        files[f"profiles/clusters/{profile}.yaml"] = profile_yaml(profile, trino_url, trino_catalog, trino_user,
                                                                 trino_login)
    actions = []
    for path, content in files.items():
        if not _file_exists(gl, pid, path, branch):
            actions.append({"action": "create", "file_path": path, "content": content})
            done["created"].append(path)
        else:
            done["kept"].append(path)
    if actions:
        gl.req("POST", f"/projects/{pid}/repository/commits",
               json={"branch": branch, "commit_message": "LakeDive Bench setup", "actions": actions})

    existing = {lb["name"] for lb in gl.req("GET", f"/projects/{pid}/labels", params={"per_page": 100}) or []}
    for name, color in LABELS.items():
        if name not in existing:
            gl.req("POST", f"/projects/{pid}/labels", json={"name": name, "color": color})
            done["created"].append(f"label {name}")

    variables: dict[str, tuple[str, bool]] = {"LAKEDIVE_IMAGE": (image, False), "GITLAB_TOKEN": (token, True)}
    if site_url:
        variables["BENCH_SITE_URL"] = (site_url, False)
        if progress:
            variables["LDBENCH_PROGRESS_SERVER"] = (site_url, False)
    if trino_password:
        variables["TRINO_PASSWORD"] = (trino_password, True)
    for key, (value, masked) in variables.items():
        body = {"value": value, "masked": masked, "protected": False}
        if gl.req("GET", f"/projects/{pid}/variables/{key}", ok404=True) is None:
            gl.req("POST", f"/projects/{pid}/variables", json={"key": key, **body})
        else:
            gl.req("PUT", f"/projects/{pid}/variables/{key}", json=body)
    done["created"].append("CI/CD variables " + ", ".join(variables))

    schedules = {s["description"] for s in gl.req("GET", f"/projects/{pid}/pipeline_schedules") or []}
    wanted = [(BOT_SCHEDULE, "*/2 * * * *", None)]
    if pages:
        wanted.append((SITE_SCHEDULE, "*/15 * * * *", ("LAKEDIVE_JOB", "site")))
    for desc, cron, var in wanted:
        if desc in schedules:
            continue
        s = gl.req("POST", f"/projects/{pid}/pipeline_schedules",
                   json={"description": desc, "ref": branch, "cron": cron, "active": True})
        if var:
            gl.req("POST", f"/projects/{pid}/pipeline_schedules/{s['id']}/variables",
                   json={"key": var[0], "value": var[1]})
        done["created"].append(f"schedule {desc}")

    secret = f"TRINO_{trino_login.upper()}"
    has_secret = secret in variables or gl.req("GET", f"/projects/{pid}/variables/{secret}", ok404=True)
    done["todo"] = [] if has_secret else [
        f"Add the CI/CD variable {secret} (masked) in {proj.get('web_url', project)}/-/settings/ci_cd"]
    done["project_url"] = proj.get("web_url", "")
    return done


def _file_exists(gl: GitLab, pid: int, path: str, branch: str) -> bool:
    return gl.req("GET", f"/projects/{pid}/repository/files/{_enc(path)}", ok404=True,
                  params={"ref": branch}) is not None


# ---------------------------------------------------------------- serve


def results_repo_url(gitlab_url: str, project: str, token: str) -> str:
    u = urlsplit(gitlab_url.rstrip("/"))
    return urlunsplit((u.scheme, f"oauth2:{quote(token, safe='')}@{u.netloc}", f"{u.path}/{project}.git", "", ""))


def build_site_data(repo_url: str, root: Path, repo_label: str | None = None) -> bool:
    """Clone the results branch and build the site's data into a new folder under `root`, then point
    `root/current` at it (one atomic symlink swap, so the server never sees half a build). False when there is
    no results branch yet (no benchmark has finished): the site then shows no runs."""
    from . import site

    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "results"
        r = subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", "results", repo_url, str(src)],
                           check=False, capture_output=True, text=True)
        found = r.returncode == 0
        if not found:
            if "not found" not in r.stderr and "Remote branch" not in r.stderr:
                raise RuntimeError("git clone of the results branch failed: "
                                   + r.stderr.replace(repo_url, "<repo>")[-300:])
            src.mkdir()  # no results yet: an empty site
        build = Path(tempfile.mkdtemp(prefix="build-", dir=root))
        build.chmod(0o755)
        site.build_data(src, build, repo_label)
    link = root / "current"
    tmp_link = root / f".current-{os.getpid()}"
    tmp_link.unlink(missing_ok=True)
    tmp_link.symlink_to(build.name)
    os.replace(tmp_link, link)
    for old in root.glob("build-*"):
        if old != build:
            shutil.rmtree(old, ignore_errors=True)
    return found


def serve(port: int, site_dir: Path, data_dir: Path, refresh: int, repo_url: str | None,
          repo_label: str | None) -> None:
    """Run the site + MCP server (node) and refresh the data from the results branch every `refresh` seconds."""
    data_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PORT": str(port), "SITE_DIR": str(site_dir), "DATA_DIR": str(data_dir / "current")}
    env.setdefault("PROVIDER", "gitlab")
    node = subprocess.Popen(["node", "--disable-warning=ExperimentalWarning", str(APP / "mcp" / "server.mjs")],
                            env=env)
    stop = threading.Event()

    def _term(*_):
        stop.set()
        node.terminate()

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    try:
        while not stop.is_set() and node.poll() is None:
            if repo_url:
                try:
                    if not build_site_data(repo_url, data_dir, repo_label):
                        log.info("no results branch yet: the site shows no runs until the first benchmark finishes")
                except Exception as e:  # noqa: BLE001 - keep serving the last data
                    log.warning("site data refresh failed: %s", e)
            stop.wait(refresh)
    finally:
        if node.poll() is None:
            node.terminate()
            try:
                node.wait(10)
            except subprocess.TimeoutExpired:
                node.kill()
    if not stop.is_set():
        raise SystemExit(node.returncode or 1)

