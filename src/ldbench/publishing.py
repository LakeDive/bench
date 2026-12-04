"""Publishing a run into a results repository (the `results` branch the site is built from).

Every kind of run (benchmark, load, replay, JMH-free runs of any profile) is published the same way, by the GitHub
workflow (`ldbench publish`) and by the GitLab bot (`push_results`): listed under `runs/<run_id>/`, or unlisted under
`unlisted/<run_id>/` with a secret share token (the site serves it at `/u/<token>` and lists it nowhere).
"""

from __future__ import annotations

import secrets
import shutil
import tempfile
import time
from pathlib import Path

from .util import log, read_json, run, write_json

# files of a run directory that go to the results repository (besides result.json)
RUN_FILES = ("summary.md", "load.json", "events.csv", "telemetry.csv", "resource_groups.csv", "sql_groups.csv")


def publish_run(run_dir: Path, results_repo: Path, unlisted: bool) -> tuple[Path, str | None]:
    """Copy result.json, summary.md, load-test files and profiles into a results repository checkout; returns the
    destination and, for unlisted runs, the share token (kept when the run was published unlisted before)."""
    dest = results_repo / ("unlisted" if unlisted else "runs") / run_dir.name
    dest.mkdir(parents=True, exist_ok=True)
    token: str | None = None
    src = run_dir / "result.json"
    if src.exists():
        if unlisted:
            data = read_json(src)
            existing = None
            if (dest / "result.json").exists():
                try:
                    existing = read_json(dest / "result.json").get("share_token")
                except (OSError, ValueError):
                    existing = None
            token = str(data.get("share_token") or existing or secrets.token_urlsafe(16))
            data["share_token"] = token
            data["visibility"] = "unlisted"
            write_json(dest / "result.json", data)
        else:
            shutil.copy(src, dest / "result.json")
    for f in RUN_FILES:
        if (run_dir / f).exists():
            shutil.copy(run_dir / f, dest / f)
    if (run_dir / "profiles").is_dir():
        shutil.copytree(run_dir / "profiles", dest / "profiles", dirs_exist_ok=True)
    return dest, token


def push_results(run_dir: Path, repo_url: str, unlisted: bool, branch: str = "results") -> str | None:
    """Clone the results branch of `repo_url`, publish the run into it and push (retrying on concurrent pushes);
    returns the share token of an unlisted run."""
    with tempfile.TemporaryDirectory(prefix="lakedive-publish-") as tmp:
        dest = Path(tmp) / "repo"
        clone = run(["git", "clone", "--depth", "1", "--branch", branch, repo_url, str(dest)], capture=True,
                    check=False)
        if clone.returncode != 0:
            run(["git", "init", "-q", str(dest)])
            run(["git", "-C", str(dest), "checkout", "-q", "--orphan", branch])
            run(["git", "-C", str(dest), "remote", "add", "origin", repo_url])
        _, token = publish_run(run_dir, dest, unlisted)
        run(["git", "-C", str(dest), "config", "user.name", "lakedive-bot"])
        run(["git", "-C", str(dest), "config", "user.email", "maintainers@lakedive.org"])
        run(["git", "-C", str(dest), "add", "-A"])
        run(["git", "-C", str(dest), "commit", "-q", "-m", f"Add run {run_dir.name}"])
        for attempt in range(1, 6):
            if run(["git", "-C", str(dest), "push", "origin", f"HEAD:{branch}"], capture=True,
                   check=False).returncode == 0:
                log.info("published %s to %s (%s%s)", run_dir.name, repo_url, branch, ", unlisted" if unlisted else "")
                return token
            run(["git", "-C", str(dest), "pull", "--rebase", "origin", branch], capture=True, check=False)
            time.sleep(attempt * 3)
    raise RuntimeError(f"failed to push {run_dir.name} to {repo_url} ({branch})")
