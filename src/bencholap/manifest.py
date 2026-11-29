"""Feature manifest: what each target adds on top of the baseline.

For every target that lives in a GitHub repository (github:..., GitHub tree/commit URLs, pr:N,
release numbers of trinodb/trino) the commits between the baseline commit and the target commit
are resolved, so a run records which changes it measured: the branch name (named in the target
spec or passed as a label) and the title of every commit. The GitHub compare API is used across
forks of one network (`owner:repo:sha`); a treeless fetch of both commits is the fallback.

A manifest never fails a run: problems are recorded in the entry's `error` field.
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import tempfile

from .util import log

MAX_COMMITS = 250          # commits stored per target (the rest is counted, not listed)
MAX_LISTED = 40            # commit titles shown per target in Markdown
LABEL_RX = re.compile(r"^[A-Za-z0-9_./+:#@-]{1,100}$")
_SHA_RX = re.compile(r"^[0-9a-f]{7,40}$")
_REPO_RX = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # unknown repositories fail instead of asking


def parse_labels(value) -> list[str | None]:
    """Labels in target order (baseline, change, more targets), comma separated; an empty entry
    or `-` means no label for that target."""
    if value is None:
        return []
    items = value if isinstance(value, list) else str(value).split(",")
    out = [(str(x).strip() if x is not None else "") for x in items]
    out = [None if x in ("", "-") else x for x in out]
    while out and out[-1] is None:
        out.pop()
    return out


def label_errors(labels: list[str | None], target_count: int) -> list[str]:
    errs = []
    if len(labels) > target_count:
        errs.append(f"{len(labels)} labels given for {target_count} targets")
    for x in labels:
        if x is not None and not LABEL_RX.match(x):
            errs.append(f"label `{x[:40]}` is not accepted (letters, digits and _./+:#@- only, at most 100)")
    return errs


def _role(i: int) -> str:
    return "baseline" if i == 0 else "change" if i == 1 else f"target{i}"


def _github_get(path: str) -> dict:
    from .engines.trino.target import _github_get as get

    return get(path)


def _pr_ci_status(repo: str, sha: str) -> str:
    """Summarize GitHub check-runs / commit status on a PR head SHA: passed, failed, pending, or unknown."""
    try:
        checks = _github_get(f"repos/{repo}/commits/{sha}/check-runs")
        runs = checks.get("check_runs") or []
        if runs:
            conclusions = [r.get("conclusion") for r in runs if r.get("status") == "completed"]
            if any(c in ("failure", "timed_out", "cancelled", "action_required") for c in conclusions):
                return "failed"
            if any(r.get("status") != "completed" for r in runs):
                return "pending"
            if conclusions:
                return "passed"
        status = _github_get(f"repos/{repo}/commits/{sha}/status")
        state = status.get("state")
        if state == "success":
            return "passed"
        if state in ("failure", "error"):
            return "failed"
        if state == "pending":
            return "pending"
    except Exception as e:  # noqa: BLE001
        log.debug("could not read CI status for %s@%s: %s", repo, sha[:8], e)
    return "unknown"


def _locate(spec: str) -> dict | None:
    """GitHub repository and ref of a target spec, or None (images, tarballs, other hosts)."""
    from .engines.trino import target as tt

    s = spec.strip()
    m = re.fullmatch(r"(?:release:|trino:)?(\d{3,4})", s)
    if m:
        return {"repo": "trinodb/trino", "ref": m.group(1)}
    if s.startswith(("pr:", "pr-base:")):
        repo, num = tt._pull_request(s)
        pr = _github_get(f"repos/{repo}/pulls/{num}")
        head_sha = pr["head"]["sha"]
        loc = {
            "pull_request": f"{repo}#{num}",
            "pr_title": pr.get("title"),
            "pr_url": pr.get("html_url") or f"https://github.com/{repo}/pull/{num}",
            "pr_state": "merged" if pr.get("merged") else (pr.get("state") or "open"),
            "pr_author": (pr.get("user") or {}).get("login"),
        }
        if s.startswith("pr:"):
            return {**loc, "ci_status": _pr_ci_status(repo, head_sha),
                    "repo": pr["head"]["repo"]["full_name"], "ref": head_sha}
        cmp = _github_get(f"repos/{repo}/compare/{pr['base']['sha']}...{head_sha}")
        return {**loc, "repo": pr["base"]["repo"]["full_name"], "ref": cmp["merge_base_commit"]["sha"]}
    git = tt._parse_git(s)
    if git and git[2] and _REPO_RX.match(git[2]):
        return {"repo": git[2], "ref": git[1]}
    return None


def _resolve_commit(repo: str, ref: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        return ref
    try:
        return _github_get(f"repos/{repo}/commits/{ref}")["sha"]
    except Exception as e:
        url = f"https://github.com/{repo}.git"
        out = subprocess.run(["git", "ls-remote", url, ref, f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}",
                              f"refs/tags/{ref}"], capture_output=True, text=True, timeout=120, check=False,
                             env=_GIT_ENV)
        lines = [ln.split() for ln in out.stdout.splitlines() if ln.strip()]
        peeled = [x for x in lines if x[1].endswith("^{}")]
        if peeled or lines:
            return (peeled or lines)[0][0]
        raise ValueError(f"cannot resolve {repo}@{ref}: {e}") from e


def _title(message: str) -> str:
    first = (message or "").strip().splitlines()[0] if (message or "").strip() else ""
    return re.sub(r"[\x00-\x1f\x7f]", " ", first)[:200]


def _compare_api(base: dict, head: dict) -> dict:
    bo, bn = base["repo"].split("/")
    ho, hn = head["repo"].split("/")
    path = f"repos/{bo}/{bn}/compare/{bo}:{bn}:{base['commit']}...{ho}:{hn}:{head['commit']}"
    commits, info, page = [], None, 1
    while True:
        d = _github_get(f"{path}?per_page=100&page={page}")
        info = info or d
        commits += [{"sha": c["sha"], "title": _title(c["commit"]["message"])} for c in d.get("commits", [])]
        if len(d.get("commits", [])) < 100 or len(commits) >= MAX_COMMITS:
            break
        page += 1
    total = info.get("total_commits", info.get("ahead_by", len(commits)))
    return {"method": "github-compare", "status": info.get("status"), "ahead_by": info.get("ahead_by"),
            "behind_by": info.get("behind_by"), "merge_base": (info.get("merge_base_commit") or {}).get("sha"),
            "total_commits": total, "commits": commits[:MAX_COMMITS], "truncated": total > MAX_COMMITS}


def _git(args: list[str], cwd: str, timeout: int = 600) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                          check=True, env=_GIT_ENV).stdout


def _compare_git(base: dict, head: dict) -> dict:
    """Fallback: fetch both commits' history without trees or blobs and list base..head."""
    with tempfile.TemporaryDirectory(prefix="bencholap-manifest-") as d:
        _git(["init", "-q", "--bare"], d)
        for t in (base, head):
            _git(["fetch", "-q", "--no-tags", "--filter=tree:0", f"https://github.com/{t['repo']}.git",
                  t["commit"]], d)
        b, h = base["commit"], head["commit"]
        log_out = _git(["log", "--format=%H%x00%s", f"--max-count={MAX_COMMITS}", "--reverse", f"{b}..{h}"], d)
        ahead = int(_git(["rev-list", "--count", f"{b}..{h}"], d).strip())
        behind = int(_git(["rev-list", "--count", f"{h}..{b}"], d).strip())
        mb = _git(["merge-base", b, h], d).strip() or None
    commits = [{"sha": ln.split("\0")[0], "title": _title(ln.split("\0", 1)[1])}
               for ln in log_out.splitlines() if "\0" in ln]
    status = "identical" if not ahead and not behind else "ahead" if not behind else \
        "behind" if not ahead else "diverged"
    return {"method": "git", "status": status, "ahead_by": ahead, "behind_by": behind, "merge_base": mb,
            "total_commits": ahead, "commits": commits, "truncated": ahead > len(commits)}


def build(targets: list[str], labels: list[str | None] | None = None) -> dict:
    """Manifest for a request: one entry per target, the first one is the baseline."""
    labels = list(labels or [])
    entries = []
    for i, spec in enumerate(targets):
        label = labels[i] if i < len(labels) else None
        e: dict = {"role": _role(i), "spec": spec, "label": label}
        try:
            loc = _locate(spec)
            if loc:
                e.update(loc)
                e["commit"] = _resolve_commit(loc["repo"], loc["ref"])
                # a branch or tag named in the spec is the label unless one was given
                if not label and not _SHA_RX.match(loc["ref"]) and "pull_request" not in loc:
                    e["label"] = loc["ref"]
        except Exception as ex:  # noqa: BLE001 - the manifest is informational
            e["error"] = f"cannot resolve target: {str(ex)[:300]}"
        entries.append(e)
    base = entries[0] if entries else None
    for e in entries[1:]:
        if "commit" not in e or not base or "commit" not in base:
            if "error" not in e:
                e["error"] = "no commit list: " + ("target is not a GitHub commit" if "commit" not in e
                                                   else "baseline is not a GitHub commit")
            continue
        e["base_commit"] = base["commit"]
        try:
            e.update(_compare_api(base, e))
        except Exception as ex:  # noqa: BLE001 - try git next
            log.info("compare API failed for %s (%s); fetching history", e["spec"], str(ex)[:200])
            try:
                e.update(_compare_git(base, e))
            except Exception as ex2:  # noqa: BLE001
                e["error"] = f"cannot list commits: {str(ex)[:200]}; git: {str(ex2)[:200]}"
    return {"version": 1, "baseline": base and {k: base.get(k) for k in ("spec", "label", "repo", "commit")},
            "targets": entries}


def with_names(manifest: dict | None, names_by_role: dict[str, str]) -> dict | None:
    """Copy of the manifest whose entries carry the run's target (configuration) names."""
    if not manifest:
        return manifest
    return {**manifest, "targets": [{**e, "name": names_by_role.get(e.get("role"))}
                                    for e in manifest.get("targets", [])]}


def _md(text: str) -> str:
    """Untrusted text as inline Markdown: no HTML, no table breaks, no code spans."""
    return html.escape(text or "", quote=False).replace("|", "\\|").replace("`", "'").replace("*", "\\*") \
        .replace("_", "\\_").replace("[", "\\[")


def _target_text(e: dict) -> str:
    where = (f"`{e['repo']}@{e['commit'][:11]}`" if e.get("repo") and e.get("commit")
             else f"`{_md(e['spec'][:120])}`")
    s = f"`{e['label']}` ({where})" if e.get("label") else where
    if e.get("pull_request"):
        s += f", PR {e['pull_request']}: {_md(e.get('pr_title') or '')}"
    return s


def markdown(manifest: dict | None, max_listed: int = MAX_LISTED) -> str:
    """Feature manifest as Markdown (request.md, summary.md, job summary)."""
    if not manifest or not manifest.get("targets"):
        return ""
    entries = manifest["targets"]
    base = entries[0]
    lines = [f"**Feature manifest** (commits of each target on top of the baseline {_target_text(base)}):", ""]
    for e in entries[1:]:
        head = f"- **{e['role']}** {_target_text(e)}"
        if e.get("error"):
            lines.append(f"{head}: {_md(e['error'])}")
            continue
        n = e.get("total_commits", len(e.get("commits") or []))
        extra = ""
        if e.get("behind_by"):
            extra = f", **{e['behind_by']} baseline commit(s) missing** (merge base `{(e.get('merge_base') or '')[:11]}`)"
        lines.append(f"{head}: {n} commit(s){extra}")
        commits = e.get("commits") or []
        for c in commits[:max_listed]:
            lines.append(f"  1. {_md(c['title'])} (`{c['sha'][:11]}`)")
        if n > min(len(commits), max_listed):
            lines.append(f"  1. … {n - min(len(commits), max_listed)} more (see result.json)")
    return "\n".join(lines) + "\n"
