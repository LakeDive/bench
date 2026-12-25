"""On-prem install in a private GitHub repository with its site on the install's own Cloudflare account.

`lakedive-bench init-onprem --provider github` writes the workflows and the request form (templates/github-*.yml). They
use the commands here, from the same image that runs the benchmark:

  private-request  checks who opened a request on the site's form, and what it asks for
  publish-github   adds a finished run to the repository's `results` branch
  private-site     builds the site from that branch into a folder `wrangler deploy` takes as it is

private_publish.py builds and deploys the same site from a computer, without GitHub Actions.

The site is a Cloudflare Worker with static files (templates/private-site/worker.mjs). The Worker runs before every
file and checks the Cloudflare Access token itself, so no address of the site is open by accident: not the custom
domain without an Access application, not workers.dev, not a preview. The workers.dev and preview addresses are
switched off as well. A missing setting stops the build here, and the Worker refuses everything without one.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .onprem import APP, REPO_ROOT, TEMPLATES
from .publishing import push_results, without_logins
from .util import log, read_json, result_file

WRANGLER_VERSION = "4.177.0"
COMPATIBILITY_DATE = "2026-12-01"
RUN_WORKFLOW = "benchmark.yml"
FILES = {
    f".github/workflows/{RUN_WORKFLOW}": "github-benchmark.yml",
    ".github/workflows/request.yml": "github-request.yml",
    ".github/workflows/site.yml": "github-site.yml",
    ".github/ISSUE_TEMPLATE/benchmark.yml": "github-issue-form.yml",
}

# https://developers.cloudflare.com/workers/platform/limits/#static-assets
MAX_ASSET_BYTES = 25 * 2**20
MAX_ASSETS_FREE = 20_000
MAX_ASSETS = 100_000

# Variables of the deployed Worker: which results it shows, the number of runs, and a hash of each run in
# LAKEDIVE_RUNS_1, _2, ... private_publish.py reads them before it replaces a site.
SOURCE_VAR, RUNS_VAR = "LAKEDIVE_RESULTS_SOURCE", "LAKEDIVE_RUNS"
# Cloudflare takes 64 variables per Worker (128 on a paid plan) of 5 KB each:
# https://developers.cloudflare.com/workers/platform/limits/#environment-variables
HASH_CHARS, HASHES_PER_VAR, MAX_HASH_VARS = 8, 600, 50
FOLDER_ID = ".lakedive-results-id"

LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")   # no apps: their names end in [bot]
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{5,79}")
PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
IMAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9./:_-]*(?::[A-Za-z0-9_][A-Za-z0-9._-]*|@sha256:[0-9a-f]{64})")
REGISTRY = re.compile(r"[A-Za-z0-9][A-Za-z0-9./:_-]*")
HOSTNAME = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")


class InstallError(RuntimeError):
    """A setting, a run or a file the install cannot use; the message says what to do."""


# ---------------------------------------------------------------- init-onprem --provider github


# What a kubernetes profile changes in templates/github-benchmark.yml: ldbench deploys the targets, so the form names
# them, and the measuring step gets the kubeconfig and the registry login instead of a Trino login.
KUBERNETES = (
    (("#   TRINO_PASSWORD   secret: password of the Trino user in profiles/clusters/*.yaml\n"
      "#   TRINO_TOKEN      secret: or its bearer token, for a profile with token_env\n"),
     ("#   LDBENCH_KUBECONFIG   secret: the kubeconfig that deploy/kubernetes/access/grant.sh wrote\n"
      "#   DOCKER_AUTH_CONFIG   secret: login of your private registry (the JSON of a docker config.json)\n")),
    ("      description: {type: string, required: true}\n",
     ("      description: {type: string, required: true}\n"
      "      baseline: {type: string, default: latest, description: 'release, image:<ref> or latest'}\n"
      "      change: {type: string, default: '', description: 'second target (optional)'}\n")),
    ("  # Measures. Has the Trino login and a read-only token;",
     "  # Measures. Has the kubeconfig, the registry login and a read-only token;"),
    ("          REQ_BASELINE: external\n",
     "          REQ_BASELINE: ${{ inputs.baseline }}\n          REQ_CHANGE: ${{ inputs.change }}\n"),
    (("          TRINO_PASSWORD: ${{ secrets.TRINO_PASSWORD }}\n"
      "          TRINO_TOKEN: ${{ secrets.TRINO_TOKEN }}\n"),
     ("          LDBENCH_KUBECONFIG: ${{ secrets.LDBENCH_KUBECONFIG }}\n"
      "          DOCKER_AUTH_CONFIG: ${{ secrets.DOCKER_AUTH_CONFIG }}\n"
      "          LDBENCH_NO_BUILDS: '1'   # code under test never builds next to the kubeconfig: image: targets\n")),
    ("        run: ldbench request run request/request.json -o results\n",
     ("        # exec: a cancelled job signals only the step's shell, and that would not pass it on\n"
      "        run: exec ldbench request run request/request.json -o results\n"
      "      # a cancelled job has 10 seconds, too few to remove Trino: this ends the run if it is still going and\n"
      "      # removes its Trino. It does nothing after a run that ended by itself\n"
      "      - name: Remove what a cancelled run left in the namespace\n"
      "        if: always()\n"
      "        env:\n"
      "          LDBENCH_KUBECONFIG: ${{ secrets.LDBENCH_KUBECONFIG }}\n"
      "        run: ldbench request cleanup --stop\n")),
)


# What temporary servers on AWS change: the measuring job of templates/github-benchmark.yml becomes the three jobs of
# templates/github-aws.yml, and a schedule sweeps up. Trino's address and login have no part in it.
AWS = (
    (KUBERNETES[0][0],
     ("# NEVER RUN ON AWS YET: try it with small servers first. Setup, IAM roles and limits: deploy/aws-ec2-k3s/README.md\n"
      "# Variables (no secrets):\n"
      "#   LDBENCH_AWS_ROLE               role that starts the load generator (GitHub OIDC)\n"
      "#   LDBENCH_AWS_CLEANUP_ROLE       role that can only list and terminate servers (GitHub OIDC)\n"
      "#   LDBENCH_AWS_REGION, LDBENCH_AWS_SUBNET, LDBENCH_AWS_SECURITY_GROUP\n"
      "#   LDBENCH_AWS_LOADGEN_PROFILE    instance profile of the load generator\n"
      "#   LDBENCH_AWS_INSTANCE_PROFILE   instance profile of the Trino servers\n"
      "#   LDBENCH_AWS_INSTANCE_TYPE      type of the Trino servers, e.g. r6i.2xlarge\n"
      "#   LDBENCH_CATALOG_URI, LDBENCH_WAREHOUSE_BUCKET, LDBENCH_RAW_BUCKET\n"
      "#   LDBENCH_RESULTS_BUCKET         bucket for the results of the runs; the role of the Trino servers must have no\n"
      "#                                  access to it, because the Trino under test can use that role\n")),
    KUBERNETES[1],
    ("      replay: {type: string, default: '', description: 'table=...; from=...; to=...; speed=1; filters'}\n", ""),
    # the scale factor of the profile's template
    ("options: ['1', '10', '100'], default: '10'}", "options: ['100'], default: '100'}"),
)
AWS_DIR = "deploy/aws-ec2-k3s"


def workflows(image: str, profile: str, kubernetes: bool = False, image_registry: str | None = None,
              aws: bool = False) -> dict[str, str]:
    """The files of a GitHub install under .github: path in the repository -> content."""
    if not IMAGE.fullmatch(image) or image.endswith(":latest"):
        raise InstallError(f"image {image!r}: name a release, e.g. ghcr.io/lakedive/bench:v1.2.3 (not latest)")
    if not PROFILE.fullmatch(profile):
        raise InstallError(f"profile {profile!r}: use letters, digits, '.', '_' and '-'")
    if image_registry and not REGISTRY.fullmatch(image_registry):
        raise InstallError(f"image registry {image_registry!r}: give a prefix, e.g. registry.internal/mirror")
    if aws and image_registry:
        raise InstallError("--image-registry does not work with --aws: the servers have no login for a registry")
    changes = list(KUBERNETES if kubernetes else AWS if aws else ())
    files = dict(FILES)
    if aws:
        files[".github/workflows/cloud-sweep.yml"] = "github-aws-sweep.yml"
    if image_registry:
        env = "      LDBENCH_PROFILES_DIR: profiles\n"
        changes.append((env, f"{env}      LDBENCH_IMAGE_REGISTRY: {image_registry}\n"))
    out = {}
    for name, template in files.items():
        text = (TEMPLATES / template).read_text()
        if aws and template == "github-benchmark.yml":
            start, end = text.index("  # Measures. "), text.index("  # Adds the run to the results branch.")
            text = text[:start] + (TEMPLATES / "github-aws.yml").read_text() + text[end:]
        if aws and template == "github-request.yml":
            text = text.replace("      contents: write\n    secrets: inherit",
                                "      contents: write\n      id-token: write\n    secrets: inherit")
        for key, value in (("__LAKEDIVE_IMAGE__", image), ("__PROFILE__", profile),
                           ("__WRANGLER_VERSION__", WRANGLER_VERSION)):
            text = text.replace(key, value)
        for old, new in changes if name.endswith(f"workflows/{RUN_WORKFLOW}") else ():
            if text.count(old) != 1:
                raise RuntimeError(f"{template} no longer has exactly one {old.strip()!r}")
            text = text.replace(old, new)
        out[name] = text
    return out


def aws_files() -> dict[str, Path]:
    """The scripts for temporary servers and the template of their profile: path in the repository -> file."""
    for d in (APP / "aws-ec2-k3s", REPO_ROOT / AWS_DIR):
        if (d / "common.sh").is_file():
            return {f"{AWS_DIR}/{p.name}": p for p in sorted(d.iterdir())}
    raise InstallError(f"no {AWS_DIR} here: run this from the LakeDive image")


def cloud_run(req, env: Mapping[str, str]) -> dict[str, object]:
    """The id and the lifetime in minutes of the servers for a request, or InstallError. The id is made of what GitHub
    counts, never of the request: the teardown removes every server that has it."""
    from . import command_cluster, profiles
    from .telemetry import seconds

    if req.errors:
        raise InstallError("; ".join(req.errors))
    if req.auto_approved:
        raise InstallError("servers are never started for a request that nobody approved")
    ids = [env.get(k, "") for k in ("GITHUB_REPOSITORY_ID", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")]
    if not all(re.fullmatch(r"[1-9][0-9]{0,17}", i) for i in ids):
        raise InstallError("GITHUB_REPOSITORY_ID, GITHUB_RUN_ID or GITHUB_RUN_ATTEMPT is missing")
    if other := [t for t in req.targets if not re.fullmatch(r"\d+|latest|image:.+", t)]:
        raise InstallError(f"temporary servers run releases and image: targets, not {', '.join(other)}")
    cluster = profiles.cluster(req.profile).get("cluster") or {}
    scripts = {"deploy": "deploy.sh", "teardown": "teardown.sh", "verify_teardown": "verify.sh"}
    if cluster.get("restart"):
        scripts["restart"] = "restart.sh"
    if cluster.get("type") != "command" or any(cluster.get(k) != f"{AWS_DIR}/{v}" for k, v in scripts.items()):
        raise InstallError(f"profile {req.profile} does not start and remove its servers with the scripts of {AWS_DIR}")
    command_cluster.check(cluster)
    try:
        max_workers, max_hours = int(env["LDBENCH_CLOUD_MAX_WORKERS"]), float(env["LDBENCH_CLOUD_MAX_HOURS"])
    except (KeyError, ValueError):
        raise InstallError("LDBENCH_CLOUD_MAX_WORKERS and LDBENCH_CLOUD_MAX_HOURS must be set") from None
    lifetime = seconds(cluster.get("max_lifetime"), 6 * 3600)
    workers = [int((c or {}).get("workers") or 0) for c in (cluster, cluster.get("loader"))]
    if max(workers) > max_workers:
        raise InstallError(f"profile {req.profile} has {max(workers)} workers; the limit is {max_workers}")
    if not lifetime <= max_hours * 3600:
        raise InstallError(f"max_lifetime of profile {req.profile} is over the limit of {max_hours:g} hours")
    # the load generator starts before the Trino servers and also removes them
    return {"run_id": "gh-" + "-".join(ids), "minutes": int(lifetime // 60) + 45}


# ---------------------------------------------------------------- requests: issues opened with the site's form


class GitHub:
    """The API of the repository whose workflow is running, with the job's own token."""

    def __init__(self, env: Mapping[str, str]):
        self.repo = this_repository(env)[1]
        self.base = (env.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/") + f"/repos/{self.repo}"
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {env['GITHUB_TOKEN']}",
                                     "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})

    def permission(self, login: str) -> str:
        """admin, write, read or none; "unknown" when GitHub does not say (then nobody may start anything)."""
        try:
            r = self.session.get(f"{self.base}/collaborators/{login}/permission", timeout=30, allow_redirects=False)
            return str(r.json()["permission"]) if r.status_code == 200 else "unknown"
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return "unknown"

    def comment(self, issue: int, body: str) -> None:
        self.session.post(f"{self.base}/issues/{issue}/comments", json={"body": body}, timeout=30,
                          allow_redirects=False).raise_for_status()


def may_start(event: Mapping, api: GitHub) -> str | None:
    """Why the author of a new issue gets no run, or None. The rule is GitHub's own for `Run workflow`: write access.
    It is asked now, for the person who opened the issue, so a label, an edit or another person's issue starts nothing."""
    if event["repository"].get("private") is not True or event["repository"].get("full_name") != api.repo:
        return "This repository is not private, so its results would be public."
    if event.get("action") != "opened":
        return "Only a new issue starts a run."
    author, sender = event["issue"]["user"]["login"], event["sender"]["login"]
    if author != sender:
        return "The issue was not opened by its author."
    if not LOGIN.fullmatch(author):
        return "Only a person can start a run."
    if api.permission(author) not in ("admin", "write"):
        return ("Starting a run needs write access to this repository, as in Actions → benchmark → Run workflow. "
                "Somebody who has it can open the same request.")
    return None


def issue_request(event: Mapping):
    """The validated request in an issue whose author may start it."""
    from . import request as rq

    issue = event["issue"]
    req = rq.parse_issue(issue.get("body") or "", issue.get("title"), issue["number"], issue["user"]["login"])
    req.publish = True   # listed on the site, which only signed-in people can read
    return req


def comment(event: Mapping, api: GitHub, body: str) -> None:
    try:
        api.comment(event["issue"]["number"], body)
    except requests.RequestException as e:   # the workflow's log has the same text
        log.warning("could not comment on the issue: %s", type(e).__name__)


# ---------------------------------------------------------------- the results branch


def git_env(server: str, token: str | None, user: str = "x-access-token",
            config: Sequence[tuple[str, str]] = ()) -> dict[str, str]:
    """Environment for git to sign in to GitHub (or GitLab: user `oauth2`), with more git settings in `config`. The
    token is in no command line, no URL and no file."""
    env = {"GIT_TERMINAL_PROMPT": "0"}
    pairs = list(config)
    if token:
        basic = base64.b64encode(f"{user}:{token}".encode()).decode()
        pairs.insert(0, (f"http.{server}/.extraheader", f"AUTHORIZATION: basic {basic}"))
    if pairs:
        env["GIT_CONFIG_COUNT"] = str(len(pairs))
    for i, (key, value) in enumerate(pairs):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    return env


def this_repository(env: Mapping[str, str]) -> tuple[str, str]:
    """(server URL, owner/name) of the repository whose workflow is running."""
    server = (env.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
    repo = env.get("GITHUB_REPOSITORY") or ""
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", repo):
        raise InstallError("GITHUB_REPOSITORY is not set to owner/name (GitHub Actions sets it)")
    return server, repo


def no_links(root: Path) -> None:
    """A link in files another job wrote could point at this job's own files (its token, for one)."""
    links = [p for p in [root, *root.rglob("*")] if p.is_symlink()]
    if links:
        raise InstallError(f"links are not allowed in a run: {', '.join(str(p) for p in links[:5])}")


def check_run(run_dir: Path) -> None:
    """Stop unless the folder holds the run it is named after, and nothing that points elsewhere."""
    run_id = run_dir.name
    if not RUN_ID.fullmatch(run_id):
        raise InstallError(f"unexpected run id {run_id[:100]!r}")
    no_links(run_dir)
    src = result_file(run_dir)
    if not src:
        raise InstallError(f"run {run_id} has no result.json")
    result = read_json(src)
    if not isinstance(result, dict) or result.get("run_id") != run_id:
        raise InstallError(f"result.json of {run_id} belongs to another run")


def publish(artifact: Path, run_id: str) -> Path:
    """Push the run `run_id` from a downloaded results artifact to this repository's results branch. Every run is
    listed: the repository and its site are private. A run that is there already is never replaced: the files come from
    another job, and a wrong or forged id must not change an older result."""
    if not RUN_ID.fullmatch(run_id):
        raise InstallError(f"unexpected run id {run_id[:100]!r}")
    run_dir = artifact / run_id
    if not run_dir.is_dir():
        raise InstallError(f"the results artifact has no run {run_id}")
    check_run(run_dir)
    server, repo = this_repository(os.environ)
    os.environ.update(git_env(server, os.environ.pop("GITHUB_TOKEN", None)))
    push_results(run_dir, f"{server}/{repo}.git", unlisted=False, replace=False, private=True)
    return run_dir


def fetch_results(dest: Path) -> bool:
    """Clone this repository's results branch; False when there is none yet (no benchmark has finished)."""
    server, repo = this_repository(os.environ)
    return clone_results(f"{server}/{repo}.git", dest, git_env(server, os.environ.get("GITHUB_TOKEN")))


def clone_results(url: str, dest: Path, login: Mapping[str, str], env: Mapping[str, str] | None = None) -> bool:
    """Clone the results branch of a repository; False when there is none yet. `login` is the environment of the git that
    reaches the server, `env` [default: the same] of the one that writes the files and can start filters."""
    r = subprocess.run(["git", "clone", "--quiet", "--no-checkout", "--depth", "1", "--branch", "results", url, str(dest)],
                       check=False, capture_output=True, text=True, env={**os.environ, "LC_ALL": "C", **login})
    if r.returncode == 0:
        subprocess.run(["git", "-C", str(dest), "reset", "--quiet", "--hard"], check=True,
                       env={**os.environ, **(login if env is None else env)})
        return True
    # only this answer means "no results yet"; anything else must not replace the site with an empty one
    if "Remote branch results not found" not in r.stderr:
        raise InstallError(f"cannot read the results branch: {without_logins(r.stderr).strip()[-300:]}")
    dest.mkdir(parents=True, exist_ok=True)
    return False


# ---------------------------------------------------------------- the site


def settings(env: Mapping[str, str]) -> dict[str, str]:
    """The install's Cloudflare settings from the environment, checked. Raises with every problem at once."""
    problems = []

    def get(key: str, rx: str, example: str) -> str:
        value = (env.get(key) or "").strip()
        if not value:
            problems.append(f"{key} is not set (example: {example})")
        elif not re.fullmatch(rx, value):
            problems.append(f"{key} is not valid (example: {example})")
        return value

    out = {
        "account": get("CLOUDFLARE_ACCOUNT_ID", r"[0-9a-f]{32}", "the 32 characters shown in the dashboard"),
        "name": get("LAKEDIVE_SITE_NAME", r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", "bench-private"),
        "domain": get("LAKEDIVE_SITE_DOMAIN", HOSTNAME.pattern, "bench.example.com"),
        "team": get("LAKEDIVE_ACCESS_TEAM", r"(?:https://)?[a-z0-9][a-z0-9-]*\.cloudflareaccess\.com/?",
                    "example.cloudflareaccess.com"),
        "aud": get("LAKEDIVE_ACCESS_AUD", r"[0-9a-f]{64}", "the 64 characters of the application's AUD tag"),
    }
    if re.search(r"(^|\.)(workers|pages)\.dev$", out["domain"]):
        problems.append("LAKEDIVE_SITE_DOMAIN must be a name in a domain of your Cloudflare account, "
                        "not a workers.dev or pages.dev address")
    if problems:
        raise InstallError("the site is not deployed, because its settings are not complete:\n  - "
                           + "\n  - ".join(problems))
    out["team"] = "https://" + out["team"].removeprefix("https://").rstrip("/")
    return out


def repository_source(host: str, path: str) -> str:
    """What the deployed site keeps of the repository its results are in: a hash of host/owner/name, in any case."""
    return hashlib.sha256(f"repository {host}/{path}".lower().encode()).hexdigest()[:32]


def folder_source(folder: Path) -> str | None:
    """The same for a results folder: a hash of the random id it holds; None without one."""
    file = folder / FOLDER_ID
    if not file.is_file():
        return None
    value = file.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise InstallError(f"{file} is damaged; restore it, or remove it and publish with --replace-site")
    return source_of_id(value)


def source_of_id(value: str) -> str:
    return hashlib.sha256(f"folder {value}".encode()).hexdigest()[:32]


def _source(env: Mapping[str, str], results: Path | None) -> str | None:
    if env.get("GITHUB_REPOSITORY"):
        server, repo = this_repository(env)
        return repository_source(urlsplit(server).hostname or "", repo)
    return folder_source(results) if results else None


def run_variables(served: Iterable[str]) -> dict[str, str]:
    """The number of runs, and 48 bits of the hash of each: `served` are their folders on the site."""
    hashes = "".join(sorted({base64.urlsafe_b64encode(hashlib.sha256(p.encode()).digest())[:HASH_CHARS].decode()
                             for p in served}))
    size = HASH_CHARS * HASHES_PER_VAR
    parts = [hashes[i:i + size] for i in range(0, len(hashes), size)]
    if len(parts) > MAX_HASH_VARS:
        raise InstallError(f"the results have {len(hashes) // HASH_CHARS} runs, and a site takes up to "
                           f"{HASHES_PER_VAR * MAX_HASH_VARS}: its Worker lists them in its variables, whose number and "
                           "size Cloudflare limits. The site was not changed. Remove old runs from the results")
    return {RUNS_VAR: str(len(hashes) // HASH_CHARS)} | {f"{RUNS_VAR}_{i}": p for i, p in enumerate(parts, 1)}


def run_hashes(variables: Mapping[str, str]) -> set[str] | None:
    """What run_variables wrote, read back; None when anything else is there."""
    parts = {k: v for k, v in variables.items() if k.startswith(f"{RUNS_VAR}_")}
    hashes = []
    for i in range(1, len(parts) + 1):
        part = parts.get(f"{RUNS_VAR}_{i}", "")
        if not re.fullmatch(rf"(?:[A-Za-z0-9_-]{{{HASH_CHARS}}})+", part):
            return None
        hashes += [part[j:j + HASH_CHARS] for j in range(0, len(part), HASH_CHARS)]
    found = set(hashes)
    return found if variables.get(RUNS_VAR) == str(len(found)) and len(found) == len(hashes) else None


def wrangler_config(s: Mapping[str, str], source: str | None = None, served: Iterable[str] = ()) -> dict:
    return {
        "name": s["name"],
        "account_id": s["account"],
        "main": "worker.mjs",
        "compatibility_date": COMPATIBILITY_DATE,
        # one address: the custom domain. The Worker refuses on the others too, should someone switch them on.
        "workers_dev": False,
        "preview_urls": False,
        "routes": [{"pattern": s["domain"], "custom_domain": True}],
        "assets": {
            "directory": "public",
            "binding": "ASSETS",
            "run_worker_first": True,   # the login check; without it Cloudflare serves the files directly
            "not_found_handling": "single-page-application",
        },
        "vars": {"ACCESS_TEAM_DOMAIN": s["team"], "ACCESS_AUD": s["aud"],
                 **({SOURCE_VAR: source} if source else {}), **run_variables(served)},
        # the automatic request log would store the visitors' login tokens
        "observability": {"enabled": True, "logs": {"enabled": True, "invocation_logs": False}},
    }


def check_assets(public: Path) -> int:
    """Stop before a deploy Cloudflare would refuse, with a message that names the files. Returns the file count."""
    no_links(public)
    files = [(p, p.stat().st_size) for p in sorted(public.rglob("*")) if p.is_file()]
    big = [f"{p.relative_to(public)} ({n / 2**20:.1f} MiB)" for p, n in files if n > MAX_ASSET_BYTES]
    if big:
        raise InstallError(
            "Cloudflare takes files up to 25 MiB; these are larger:\n  - " + "\n  - ".join(big) +
            "\nThe site was not changed and the results are safe where they are. Remove the file (or its run) "
            "from the results and publish the site again. Larger files are not supported yet.")
    if len(files) > MAX_ASSETS:
        raise InstallError(f"the site has {len(files)} files; Cloudflare takes up to {MAX_ASSETS} per Worker. "
                           "Remove old runs from the results.")
    if len(files) > MAX_ASSETS_FREE:
        log.warning("the site has %d files; the free Workers plan takes %d", len(files), MAX_ASSETS_FREE)
    return len(files)


def served_runs(public: Path) -> set[str]:
    """The folders of the runs of a built site, listed and unlisted."""
    return {f"{d}/{p.name}" for d in ("runs", "u") if (public / d).is_dir() for p in (public / d).iterdir() if p.is_dir()}


def build(out: Path, env: Mapping[str, str], results: Path | None = None, app: Path | None = None,
          mcp: Path | None = None, source: str | None = None, repo_url: str | None = None) -> int:
    """Write the deployable folder: worker.mjs with its mcp.mjs, wrangler.json and public/ (the UI and the data).
    `source` says where the results are from [default: GITHUB_REPOSITORY, or the id of the results folder]. Without
    GITHUB_REPOSITORY the site links to no repository and offers no requests. With `repo_url` it links to that one, and
    to its workflow for requests. Returns the number of files in public/."""
    from . import site

    s = settings(env)
    app = app or APP / "site"
    if not (app / "index.html").is_file():
        raise InstallError(f"no built site in {app}: run this from the LakeDive image")
    mcp = mcp or APP / "mcp" / "dist" / "index.js"
    if not mcp.is_file():
        raise InstallError(f"no MCP server in {mcp}: run this from the LakeDive image")
    if out.exists() and any(out.iterdir()):
        raise InstallError(f"{out} is not empty")
    source = source or _source(env, results)
    public = out / "public"
    # _headers and _redirects are rules for the public site (open CORS, public caching); data, runs and u can be left
    # over from local development and are written below
    skip = {"_headers", "_redirects", "data", "runs", "u"}
    shutil.copytree(app, public, ignore=lambda d, names: skip & set(names) if Path(d) == app else ())
    with tempfile.TemporaryDirectory(prefix="lakedive-results-") as tmp:
        if results is None:
            results = Path(tmp) / "results"
            if not fetch_results(results):
                log.info("no results branch yet: the site shows no runs until the first benchmark finishes")
        # without the workflow that answers the form (say, issues are switched off), the site links to the runs' own
        form = not repo_url and Path(".github/workflows/request.yml").is_file()
        repo = env.get("GITHUB_REPOSITORY")
        site.build_data(results, public, repo, run_workflow=RUN_WORKFLOW, request_form=form, links=bool(repo),
                        repo_url=repo_url)
    count = check_assets(public)
    shutil.copy(TEMPLATES / "private-site" / "worker.mjs", out / "worker.mjs")
    shutil.copy(mcp, out / "mcp.mjs")
    (out / "wrangler.json").write_text(json.dumps(wrangler_config(s, source, served_runs(public)), indent=2) + "\n")
    return count
