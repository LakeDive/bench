"""GitLab issue-driven benchmark bot (mirrors .github/workflows/issue-benchmark.yml 1-to-1).

Works on-prem / air-gapped with zero extra servers via a scheduled GitLab CI job
(`ldbench gitlab-issue poll`) or a GitLab Issue Webhook (`ldbench gitlab-issue handle --issue <iid>`):

1. Open an issue labeled `benchmark` using `.gitlab/issue_templates/benchmark.md`.
2. The bot parses & validates the form via `request.parse_issue` and posts/updates a comment.
3. A maintainer adds label `benchmark: approved` -> bot executes the benchmark on the GitLab Runner,
   posts `summary.md` back to the issue, and closes it on success.
4. The run is published to the `results` branch of `--results-repo` like on GitHub: unlisted with a share link
   (`/u/<token>`), or listed under `runs/<run_id>/` when a maintainer ALSO adds `benchmark: publish`.
   Approval and publish labels count only when a member with Developer access or more added them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from . import request as rq
from .util import log

MARKER = "<!-- ldbench-request -->"


class GitLabClient:
    def __init__(self, base_url: str, project_id: str, token: str, verify: bool | str = True):
        self.base = base_url.rstrip("/")
        self.project = quote(str(project_id), safe="")
        self.verify = verify
        self.headers = {"PRIVATE-TOKEN": token, "Content-Type": "application/json"}

    def _req(self, method: str, path: str, **kw) -> Any:
        r = requests.request(method, f"{self.base}/api/v4/projects/{self.project}{path}",
                             headers=self.headers, verify=self.verify, timeout=30, **kw)
        r.raise_for_status()
        return r.json() if r.text else None

    def list_open_benchmark_issues(self) -> list[dict]:
        return self._req("GET", "/issues", params={"state": "opened", "labels": "benchmark", "per_page": 50})

    def get_issue(self, iid: int) -> dict:
        return self._req("GET", f"/issues/{iid}")

    def list_notes(self, iid: int) -> list[dict]:
        return self._req("GET", f"/issues/{iid}/notes", params={"per_page": 100})

    def upsert_request_comment(self, iid: int, body: str) -> None:
        notes = self.list_notes(iid)
        existing = next((n for n in notes if (n.get("body") or "").startswith(MARKER)), None)
        if existing:
            self._req("PUT", f"/issues/{iid}/notes/{existing['id']}", json={"body": body})
        else:
            self._req("POST", f"/issues/{iid}/notes", json={"body": body})

    def add_comment(self, iid: int, body: str) -> None:
        self._req("POST", f"/issues/{iid}/notes", json={"body": body})

    def label_added_by(self, iid: int, label: str) -> dict | None:
        """The user who last added `label` to the issue (resource label events), None if unknown."""
        events = self._req("GET", f"/issues/{iid}/resource_label_events", params={"per_page": 100}) or []
        added = [e for e in events if e.get("action") == "add" and (e.get("label") or {}).get("name") == label]
        return (added[-1].get("user") if added else None) or None

    def can_approve(self, user: dict | None) -> bool:
        """At least Developer access (30) in the project, inherited memberships included."""
        if not user or not user.get("id"):
            return False
        try:
            member = self._req("GET", f"/members/all/{int(user['id'])}")
        except requests.HTTPError:
            return False
        return int((member or {}).get("access_level") or 0) >= 30

    def update_issue(self, iid: int, add_labels: list[str] | None = None,
                     remove_labels: list[str] | None = None, state_event: str | None = None) -> None:
        payload: dict[str, Any] = {}
        if add_labels:
            payload["add_labels"] = ",".join(add_labels)
        if remove_labels:
            payload["remove_labels"] = ",".join(remove_labels)
        if state_event:
            payload["state_event"] = state_event
        if payload:
            self._req("PUT", f"/issues/{iid}", json=payload)


def handle_issue(gl: GitLabClient, issue: dict, output: Path, results_repo: str | None = None,
                 site_url: str | None = None) -> None:
    iid = int(issue["iid"])
    labels = set(issue.get("labels") or [])
    if "benchmark: running" in labels or "benchmark: done" in labels:
        return

    author = (issue.get("author") or {}).get("username")
    req = rq.parse_issue(issue.get("description") or "", issue.get("title"), iid, author)
    valid = not req.errors

    # Always post/update validation summary
    if valid:
        comment = (f"{MARKER}\n### Benchmark request\n\n{rq.describe(req)}\n\n"
                   "A maintainer can start it by adding **`benchmark: approved`** "
                   "(and optionally **`benchmark: publish`** to publish to the site).")
        gl.upsert_request_comment(iid, comment)
        if "benchmark: invalid" in labels:
            gl.update_issue(iid, remove_labels=["benchmark: invalid"])
    else:
        problems = "\n".join(f"- {e}" for e in req.errors)
        comment = (f"{MARKER}\n### This request cannot run yet\n\n{rq.describe(req)}\n\n"
                   f"**Problems:**\n{problems}\n\nEdit the issue to fix the problems above.")
        gl.upsert_request_comment(iid, comment)
        if "benchmark: invalid" not in labels:
            gl.update_issue(iid, add_labels=["benchmark: invalid"])
        return

    if "benchmark: approved" not in labels:
        return
    approver = gl.label_added_by(iid, "benchmark: approved")
    if not approver or not gl.can_approve(approver):
        # as on GitHub: only members with at least Developer access start runs (their label is the approval)
        log.warning("issue #%d: `benchmark: approved` was not added by a project member with Developer access", iid)
        gl.update_issue(iid, remove_labels=["benchmark: approved"])
        gl.add_comment(iid, f"{MARKER}-approval\nOnly project members with Developer access or more can approve a run.")
        return

    should_publish = "benchmark: publish" in labels and gl.can_approve(gl.label_added_by(iid, "benchmark: publish"))
    gl.update_issue(iid, add_labels=["benchmark: running"], remove_labels=["benchmark: failed"])
    log.info("starting approved GitLab issue #%d (approved by %s, publish=%s)", iid, approver, should_publish)

    try:
        from . import cli as _cli
        from .publishing import push_results

        req.auto_approved = False
        req.publish = should_publish
        req_file = output / f"issue-{iid}-request.json"
        req_file.parent.mkdir(parents=True, exist_ok=True)
        req_file.write_text(req.to_json())
        run_dir = _cli.run_request(req_file, output)   # the same entry point as the GitHub workflow
        link = ""
        if results_repo:   # listed when a maintainer added `benchmark: publish`, else unlisted with a share link
            token = push_results(run_dir, results_repo, unlisted=not should_publish)
            if site_url:
                link = (f"\n\n**Report:** {site_url.rstrip('/')}/runs/{run_dir.name}" if should_publish
                        else f"\n\n**Unlisted report (share link):** {site_url.rstrip('/')}/u/{token}")
        summary = (run_dir / "summary.md").read_text() if (run_dir / "summary.md").exists() else "Run completed."
        gl.add_comment(iid, f"<!-- ldbench-result -->\n{summary}{link}")
        gl.update_issue(iid, add_labels=["benchmark: done"], remove_labels=["benchmark: running"], state_event="close")
    except Exception as e:  # noqa: BLE001
        log.error("GitLab issue #%d failed: %s", iid, e)
        gl.add_comment(iid, f"<!-- ldbench-result -->\n### ❌ Benchmark failed\n\n```\n{str(e)[:1500]}\n```")
        gl.update_issue(iid, add_labels=["benchmark: failed"], remove_labels=["benchmark: running"])
