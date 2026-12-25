"""Publishing a run into a results repository (the `results` branch the site is built from).

Every kind of run (benchmark, load, replay, JMH-free runs of any profile) is published the same way, by the GitHub
workflow (`ldbench publish`) and by the GitLab bot (`push_results`): listed under `runs/<run_id>/`, or unlisted under
`unlisted/<run_id>/` with a secret share token (the site serves it at `/u/<token>` and lists it nowhere).

The run's result.json is stored gzip-compressed as `result.json.gz`: plan texts of recursive or many-join queries
make it hundreds of MB, over GitHub's 100 MB file limit. Readers use `util.read_json`, which takes both.
"""

from __future__ import annotations

import re
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from . import benchmarks
from .util import log, read_json, result_file, run, write_json_gz

# files of a run directory that go to the results repository (besides result.json)
RUN_FILES = ("summary.md", "load.json", "events.csv", "telemetry.csv", "resource_groups.csv", "sql_groups.csv")

# GitHub rejects a push with any file over 100 MB; stop before committing one, with a message that says which
MAX_FILE_BYTES = 95 * 1024 * 1024


def without_logins(text: str) -> str:
    """A message of git without the login that a URL in it can have (git's `insteadOf` setting can add one)."""
    return re.sub(r"://[^/@\s]+@", "://", text)


def _check_sizes(dest: Path) -> None:
    big = [(p, p.stat().st_size) for p in dest.rglob("*") if p.is_file() and p.stat().st_size > MAX_FILE_BYTES]
    if big:
        listed = ", ".join(f"{p.relative_to(dest)} ({n / 2**20:.0f} MB)" for p, n in big)
        raise RuntimeError(f"files too large for the results branch (GitHub's limit is 100 MB): {listed}")


def _check_public_benchmark(data: dict) -> None:
    """Refuse to publish a non-built-in (plugin) benchmark to a public results repository."""
    if (data.get("run_config") or {}).get("kind") == "replay":
        return
    bench = data.get("benchmark") if isinstance(data.get("benchmark"), dict) else {}
    bname = bench.get("name")
    if not isinstance(bname, str) or not bname or not benchmarks.is_builtin(bname) or bench.get("plugin"):
        raise ValueError(
            f"benchmark {bname!r} is not built in and cannot be published to a public results repository; "
            "use `ldbench publish-private-site` for private benchmarks"
        )


def publish_run(run_dir: Path, results_repo: Path, unlisted: bool, *, private: bool = False) -> tuple[Path, str | None]:
    """Copy result.json (gzip-compressed), summary.md, load-test files and profiles into a results repository
    checkout; returns the destination and, for unlisted runs, the share token (kept when the run was published
    unlisted before). Raises when a file would exceed GitHub's file size limit, or when `private` is False and the
    run is of a benchmark that is not built in. A run that was stopped while it was profiled is published without its
    profiles: its measurements are complete."""
    src = result_file(run_dir)
    data = read_json(src) if src else None
    if data is not None and not private:
        _check_public_benchmark(data)
    dest = results_repo / ("unlisted" if unlisted else "runs") / run_dir.name
    dest.mkdir(parents=True, exist_ok=True)
    token: str | None = None
    pending = False
    if data is not None:
        pending = bool(data.get("profile_pending"))
        if data.get("storage_requests_pending"):
            log.warning("the storage requests of %s were not counted: publishing its measurements without them. If it "
                        "still runs, publish it again when it is done", run_dir.name)
        if pending:
            log.warning("%s was not profiled to the end: publishing its measurements without profiles. If it still runs, "
                        "publish it again when it is done", run_dir.name)
        if unlisted:
            existing = None
            prev = result_file(dest)
            if prev:
                try:
                    existing = read_json(prev).get("share_token")
                except (OSError, ValueError):
                    existing = None
            token = str(data.get("share_token") or existing or secrets.token_urlsafe(16))
            data["share_token"] = token
            data["visibility"] = "unlisted"
        write_json_gz(dest / "result.json.gz", data)
        (dest / "result.json").unlink(missing_ok=True)   # an earlier, uncompressed copy of the same run
    for f in RUN_FILES:
        if (run_dir / f).exists():
            shutil.copy(run_dir / f, dest / f)
    if (run_dir / "profiles").is_dir() and not pending:
        shutil.copytree(run_dir / "profiles", dest / "profiles", dirs_exist_ok=True)
    _check_sizes(dest)
    return dest, token


def push_results(run_dir: Path, repo_url: str, unlisted: bool, branch: str = "results", replace: bool = True,
                 env: dict[str, str] | None = None, login: dict[str, str] | None = None,
                 before_push: Callable[[Path], None] | None = None, *, private: bool = False) -> str | None:
    """Clone the results branch of `repo_url`, publish the run into it and push (retrying on concurrent pushes);
    returns the share token of an unlisted run. Without `replace`, a run that the branch has already may only be
    published again unchanged, which does nothing. `env` is for git only, and `login` [default: env]
    for the git commands that reach the server: the others can start programs of this computer (filters, merge
    drivers), which must not see it. `before_push` gets the clone and can stop the push."""
    git, remote = partial(run, env=env), partial(run, env=env if login is None else login)
    with tempfile.TemporaryDirectory(prefix="lakedive-publish-") as tmp:
        dest = Path(tmp) / "repo"
        clone = remote(["git", "clone", "--no-checkout", "--depth", "1", "--branch", branch, repo_url, str(dest)],
                       capture=True, check=False)
        if clone.returncode == 0:
            git(["git", "-C", str(dest), "reset", "-q", "--hard"])
        else:
            git(["git", "init", "-q", str(dest)])
            git(["git", "-C", str(dest), "checkout", "-q", "--orphan", branch])
            git(["git", "-C", str(dest), "remote", "add", "origin", repo_url])
        known = (dest / ("unlisted" if unlisted else "runs") / run_dir.name).exists()
        _, token = publish_run(run_dir, dest, unlisted, private=private)
        if known and not replace:
            if git(["git", "-C", str(dest), "status", "--porcelain"], capture=True).stdout.strip():
                raise RuntimeError(f"{branch} already has a run {run_dir.name} with other content; it was not changed")
            log.info("%s already has run %s", branch, run_dir.name)
            return token
        git(["git", "-C", str(dest), "config", "user.name", "lakedive-bot"])
        git(["git", "-C", str(dest), "config", "user.email", "maintainers@lakedive.org"])
        git(["git", "-C", str(dest), "add", "-A"])
        git(["git", "-C", str(dest), "commit", "-q", "-m", f"Add run {run_dir.name}"])
        if before_push:
            before_push(dest)
        for attempt in range(1, 6):
            push = remote(["git", "-C", str(dest), "push", "origin", f"HEAD:{branch}"], capture=True, check=False)
            if push.returncode == 0:
                log.info("published %s to %s (%s%s)", run_dir.name, repo_url, branch, ", unlisted" if unlisted else "")
                return token
            fetch = remote(["git", "-C", str(dest), "fetch", "origin", branch], capture=True, check=False)
            if fetch.returncode == 0 and git(["git", "-C", str(dest), "rebase", "FETCH_HEAD"], capture=True,
                                             check=False).returncode != 0:
                # e.g. another job published other content under this id. A rebase that stopped leaves HEAD on their
                # commit: the next push would have nothing to push and look like a success
                git(["git", "-C", str(dest), "rebase", "--abort"], capture=True, check=False)
            time.sleep(attempt * 3)
    raise RuntimeError(f"failed to push {run_dir.name} to {repo_url} ({branch}): {without_logins(push.stderr).strip()[-300:]}")
