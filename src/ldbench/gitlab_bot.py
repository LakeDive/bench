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

import os
import threading
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

import requests

from . import progress, stack
from . import request as rq
from .masking import mask_text
from .util import log

MARKER = "<!-- ldbench-request -->"
PROGRESS_EVERY = 60.0   # seconds between edits of the progress note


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

    def add_comment(self, iid: int, body: str) -> int | None:
        note = self._req("POST", f"/issues/{iid}/notes", json={"body": body})
        return (note or {}).get("id")

    def edit_comment(self, iid: int, note_id: int, body: str) -> None:
        self._req("PUT", f"/issues/{iid}/notes/{int(note_id)}", json={"body": body})


class ProgressNote:
    """Posts the "Benchmark started" note (with the pipeline job link) and keeps its progress current from the
    progress file while the run goes on in this process, like the progress job of benchmark.yml on GitHub."""

    def __init__(self, gl: GitLabClient, iid: int, path: Path, job_url: str | None):
        self.gl, self.iid, self.path, self.job_url = gl, iid, path, job_url
        self.note_id: int | None = None
        self.last = ""
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="progress-note", daemon=True)

    def _update(self, finished: str | None = None) -> None:
        body = progress.comment(progress.read(self.path), self.job_url, finished)
        if body == self.last:
            return
        try:
            if self.note_id is None:
                self.note_id = self.gl.add_comment(self.iid, body)
            else:
                self.gl.edit_comment(self.iid, self.note_id, body)
            self.last = body
        except requests.RequestException as e:   # progress never fails a run
            log.warning("issue #%d: could not update the progress note: %s", self.iid, e)

    def _loop(self) -> None:
        while not self.stop_event.wait(PROGRESS_EVERY):
            self._update()

    def __enter__(self) -> Self:
        self._update()
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop_event.set()
        self.thread.join(timeout=30)
        self._update("failure" if exc_type else "success")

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


def _progress_server(iid: int, verify: bool | str = True) -> tuple[str, str] | None:
    """(progress URL, run token) when the LakeDive server takes live progress: LDBENCH_PROGRESS_SERVER is set and
    the job has an OIDC token for it (`id_tokens: LDBENCH_ID_TOKEN` in .gitlab-ci.yml). None otherwise."""
    server = os.environ.get("LDBENCH_PROGRESS_SERVER")
    if not server or not os.environ.get("LDBENCH_ID_TOKEN"):
        return None
    token = progress.new_token()
    try:
        return progress.register(server, iid, token, verify=verify), token
    except (requests.RequestException, ValueError) as e:   # progress never stops a run
        log.warning("issue #%d: could not register progress with %s: %s", iid, server, e)
        return None


def _end_progress(iid: int, conclusion: str, verify: bool | str = True) -> None:
    try:
        progress.end(os.environ["LDBENCH_PROGRESS_SERVER"], iid, conclusion, verify=verify)
    except (requests.RequestException, ValueError, KeyError) as e:
        log.warning("issue #%d: could not end the progress record: %s", iid, e)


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
        progress_file = output / f"issue-{iid}-progress.json"
        progress_file.unlink(missing_ok=True)
        server = _progress_server(iid, gl.verify)   # the same TLS settings as for GitLab (internal CA, --insecure)
        reporter = progress.Reporter(server[0], server[1], verify=gl.verify) if server else None
        progress.reset(progress.Progress(progress_file, reporter=reporter))
        conclusion, failed = "failure", ""
        try:
            with ProgressNote(gl, iid, progress_file, os.environ.get("CI_JOB_URL")):
                run_dir = _cli.run_request(req_file, output)   # the same entry point as the GitHub workflow
            conclusion = "success"
        except _cli.TeardownFailed as e:   # measured: publish it, but the request did not end well
            run_dir, failed = e.run_dir, f"\n\n### ❌ {e.message}"
        finally:
            progress.reset()
            if reporter:
                reporter.close()
                _end_progress(iid, conclusion, gl.verify)
        link = ""
        if results_repo:   # listed when a maintainer added `benchmark: publish`, else unlisted with a share link
            token = push_results(run_dir, results_repo, unlisted=not should_publish)
            if site_url:
                link = (f"\n\n**Report:** {site_url.rstrip('/')}/runs/{run_dir.name}" if should_publish
                        else f"\n\n**Unlisted report (share link):** {site_url.rstrip('/')}/u/{token}")
        summary = (run_dir / "summary.md").read_text() if (run_dir / "summary.md").exists() else "Run completed."
        gl.add_comment(iid, f"<!-- ldbench-result -->\n{summary}{link}{failed}")
        if failed:
            gl.update_issue(iid, add_labels=["benchmark: failed"], remove_labels=["benchmark: running"])
        else:
            gl.update_issue(iid, add_labels=["benchmark: done"], remove_labels=["benchmark: running"],
                            state_event="close")
    except Exception as e:  # noqa: BLE001
        error = mask_text(stack.mask_secrets(str(e)))
        log.error("GitLab issue #%d failed: %s", iid, error)
        gl.add_comment(iid, f"<!-- ldbench-result -->\n### ❌ Benchmark failed\n\n```\n{error[:1500]}\n```")
        gl.update_issue(iid, add_labels=["benchmark: failed"], remove_labels=["benchmark: running"])
