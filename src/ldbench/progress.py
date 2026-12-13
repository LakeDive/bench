"""Progress of a running request: what phase it is in, how many of its query runs are done and roughly how long
the rest takes.

The harness keeps one `Progress` (`progress.get()`) and reports to it. Every change is logged (at most once a
minute), written to `LDBENCH_PROGRESS_FILE` when that is set (at most every few seconds), and sent to the LakeDive
server when `LDBENCH_PROGRESS_URL` and `LDBENCH_PROGRESS_TOKEN` are set (at most once a minute, from a background
thread). That server is what leaves the measurement job while it runs: the job builds and runs code nobody
reviewed, so it holds no GitHub token, only a random token that lets it write its own run's progress. A trusted
job registers that token for the run with the CI's OIDC token (`register()`), mirrors the progress into the issue
comment (`fetch()`, `comment()`) and ends the record (`end()`); the MCP server reads the record directly. The
GitLab bot does the same in its own process. Readers treat progress as untrusted data: `sanitize()` keeps only
known fields with checked values, and `comment()` renders the issue comment (with the sanitized JSON in a marker
the MCP server can also read).

The unit of progress is one query on one configuration in one round (its warmups and repetitions together);
load tests count configurations. The percentage covers the measurements; preparation (builds, datasets) and the
profile pass are phases without a percentage.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import requests

from .util import log

VERSION = 1
PHASES = ("preparing", "measuring", "profiling", "reporting", "remote", "done", "failed")
STARTED_MARKER = "<!-- ldbench-started -->"
PROGRESS_MARKER = "ldbench-progress"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/:+@-]{0,79}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
WRITE_EVERY = 5.0     # seconds between file writes (phase and configuration changes are written at once)
LOG_EVERY = 60.0      # seconds between progress log lines
POST_EVERY = 60.0     # seconds between updates sent to the server
POST_MIN_GAP = 16.0   # the server takes one update per run every 15 s
AUDIENCE = "lakedive-bench-progress"   # audience of the CI OIDC token (the server checks it)


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Progress:
    def __init__(self, path: str | Path | None = None, clock=time.time, reporter: Reporter | None = None):
        self.path = Path(path) if path else None
        self.clock = clock
        self.reporter = reporter
        self.started = clock()
        self.state: dict[str, Any] = {"version": VERSION, "phase": "preparing", "done": 0, "total": 0,
                                      "round": 0, "rounds": 0, "configuration": None, "configuration_index": 0,
                                      "configurations": 0, "query": None, "started_at": _iso(self.started)}
        self.measuring_since: float | None = None
        self.measured_at_start = 0
        self._written = 0.0
        self._logged = 0.0

    # ------------------------------------------------------------------ reporting
    def phase(self, name: str, detail: str | None = None) -> None:
        if name not in PHASES:
            raise ValueError(f"unknown phase {name}")
        changed = name != self.state["phase"]
        self.state["phase"] = name
        self.state["detail"] = detail
        if name == "measuring" and self.measuring_since is None:
            self.measuring_since = self.clock()
            self.measured_at_start = self.state["done"]
        self._emit(force=True, log_line=changed)

    def plan(self, total: int, rounds: int, configurations: int) -> None:
        """The amount of work: `total` units over `rounds` rounds of `configurations` configurations."""
        self.state.update(total=max(int(total), 0), rounds=int(rounds), configurations=int(configurations), done=0)
        self._emit(force=True)

    def at(self, *, round: int, configuration: str, index: int, query: str | None = None) -> None:
        """Where the run is: round and configuration (1-based) and the query being measured."""
        moved = (round, configuration) != (self.state["round"], self.state["configuration"])
        self.state.update(round=round, configuration=configuration, configuration_index=index, query=query)
        self._emit(force=moved, log_line=moved)

    def advance(self, n: int = 1) -> None:
        self.state["done"] = min(self.state["done"] + max(int(n), 0), self.state["total"])
        self._emit()

    def finish(self, ok: bool = True) -> None:
        if ok:
            self.state["done"] = self.state["total"]
        self.state["query"] = None
        self.phase("done" if ok else "failed")
        if self.reporter:
            self.reporter.close()

    # ------------------------------------------------------------------ derived values
    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        s = dict(self.state)
        done, total = s["done"], s["total"]
        s["percent"] = round(100.0 * done / total, 1) if total else None
        s["elapsed_seconds"] = int(now - self.started)
        s["eta_seconds"] = None
        measured = done - self.measured_at_start
        if s["phase"] == "measuring" and self.measuring_since is not None and measured > 0 and total > done:
            s["eta_seconds"] = int((now - self.measuring_since) / measured * (total - done))
        s["updated_at"] = _iso(now)
        return s

    def _emit(self, force: bool = False, log_line: bool = False) -> None:
        now = self.clock()
        if log_line or now - self._logged >= LOG_EVERY:
            self._logged = now
            log.info("progress: %s", line(self.snapshot()))
        if self.path and (force or now - self._written >= WRITE_EVERY):
            self._written = now
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.snapshot()) + "\n")
                tmp.replace(self.path)
            except OSError as e:   # progress never fails a run
                log.warning("could not write progress file %s: %s", self.path, e)
        if self.reporter:
            self.reporter.offer(self.snapshot(), urgent=force)


class Reporter:
    """Sends progress snapshots to the server from a background thread, so a slow or unreachable server never holds
    up a measurement: the newest snapshot waits until the next send, at most one a minute (sooner for a phase or
    configuration change). Failures are logged and dropped."""

    def __init__(self, url: str, token: str, every: float = POST_EVERY, verify: bool | str | None = None):
        self.url, self.token, self.every = url, token, every
        self.verify = ca_verify() if verify is None else verify
        self.pending: dict[str, Any] | None = None
        self.urgent = False
        self.sent = 0.0
        self.failures = 0
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.closed = False
        self.thread = threading.Thread(target=self._loop, name="progress-reporter", daemon=True)
        self.thread.start()

    def offer(self, snapshot: dict[str, Any], urgent: bool = False) -> None:
        with self.lock:
            self.pending = snapshot
            self.urgent = self.urgent or urgent
        if urgent:
            self.wake.set()

    def close(self, timeout: float = 30.0) -> None:
        """Send the last snapshot and stop."""
        self.closed = True
        self.wake.set()
        self.thread.join(timeout)

    def _loop(self) -> None:
        while True:
            self.wake.wait(5.0)
            self.wake.clear()
            with self.lock:
                snap, urgent = self.pending, self.urgent
            gap = time.monotonic() - self.sent
            due = snap is not None and (gap >= self.every or ((urgent or self.closed) and gap >= POST_MIN_GAP))
            if due:
                with self.lock:
                    if self.pending is snap:
                        self.pending, self.urgent = None, False
                self._send(snap)
            elif self.closed and snap is not None:
                time.sleep(max(POST_MIN_GAP - gap, 0))
                continue
            if self.closed and self.pending is None:
                return

    def _send(self, snap: dict[str, Any]) -> None:
        self.sent = time.monotonic()
        try:
            r = requests.post(self.url, json=snap, timeout=10, verify=self.verify,
                              headers={"Authorization": f"Bearer {self.token}"})
            if r.status_code >= 400 and r.status_code != 429:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            self.failures = 0
        except requests.RequestException as e:   # progress never fails a run
            self.failures += 1
            if self.failures in (1, 10) or self.failures % 60 == 0:
                log.warning("could not send progress (%d failures): %s", self.failures, e)


_current: Progress | None = None


def get() -> Progress:
    """The progress of this process (writes to LDBENCH_PROGRESS_FILE and sends to LDBENCH_PROGRESS_URL with
    LDBENCH_PROGRESS_TOKEN when they are set)."""
    global _current
    if _current is None:
        url, token = os.environ.get("LDBENCH_PROGRESS_URL"), os.environ.get("LDBENCH_PROGRESS_TOKEN")
        reporter = Reporter(url, token) if url and token else None
        _current = Progress(os.environ.get("LDBENCH_PROGRESS_FILE") or None, reporter=reporter)
    return _current


def reset(p: Progress | None = None) -> None:
    global _current
    _current = p


# ---------------------------------------------------------------------- reading (untrusted data)
def _int(v, lo: int = 0, hi: int = 10**9) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = int(v)
    return v if lo <= v <= hi else None


def sanitize(data: Any) -> dict[str, Any] | None:
    """Only the known fields, with checked types and ranges; None if it is not a progress record."""
    if not isinstance(data, dict) or data.get("phase") not in PHASES:
        return None
    out: dict[str, Any] = {"version": VERSION, "phase": data["phase"]}
    for k in ("done", "total", "round", "rounds", "configuration_index", "configurations", "elapsed_seconds",
              "eta_seconds"):
        out[k] = _int(data.get(k))
    if out["total"] is not None and out["done"] is not None and out["done"] > out["total"]:
        out["done"] = out["total"]
    out["percent"] = (round(100.0 * out["done"] / out["total"], 1)
                      if out["total"] and out["done"] is not None else None)
    for k in ("configuration", "query", "detail"):
        v = data.get(k)
        out[k] = v if isinstance(v, str) and _NAME.match(v) else None
    for k in ("started_at", "updated_at"):
        v = data.get(k)
        out[k] = v if isinstance(v, str) and _ISO.match(v) else None
    return out


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    m = round(seconds / 60)
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60} min"


def line(s: dict[str, Any]) -> str:
    """One line: phase, percentage, position and time (used in the log and the issue comment)."""
    parts = [s["phase"]]
    if s.get("detail"):
        parts[0] += f" ({s['detail']})"
    if s.get("total"):
        parts.append(f"{s.get('percent', 0)}% ({s.get('done', 0)} of {s['total']} query runs)")
    if s.get("rounds") and s.get("round"):
        parts.append(f"round {s['round']} of {s['rounds']}")
    if s.get("configuration"):
        parts.append(f"configuration {s['configuration']} ({s.get('configuration_index')} of "
                     f"{s.get('configurations')})")
    if s.get("query"):
        parts.append(f"query {s['query']}")
    t = f"running {_duration(s.get('elapsed_seconds'))}"
    if s.get("eta_seconds") is not None:
        t += f", about {_duration(s['eta_seconds'])} left"
    parts.append(t)
    return " · ".join(parts)


def bar(percent: float | None, width: int = 20) -> str:
    if percent is None:
        return ""
    filled = round(width * min(max(percent, 0.0), 100.0) / 100.0)
    return "▓" * filled + "░" * (width - filled)


def comment(data: Any, workflow_url: str | None, finished: str | None = None) -> str:
    """The issue comment of a started request: the workflow link, the progress (sanitized) and, for the MCP
    server, the sanitized record in a marker. `finished`: the measurement job's conclusion once it ended."""
    s = sanitize(data)
    out = [STARTED_MARKER, f"Benchmark started: {workflow_url}" if workflow_url else "Benchmark started.", ""]
    if finished:
        word = {"success": "finished", "failure": "failed", "cancelled": "was cancelled"}.get(finished, "ended")
        out.append(f"**Measurement {word}.** The results follow in the next comment.")
    if s:
        if s.get("percent") is not None:
            out.append(f"`{bar(s['percent'])}` **{s['percent']}%**")
            out.append("")
        out.append(f"**Progress:** {line(s)}" + (f" (updated {s['updated_at'][11:16]} UTC)" if s.get("updated_at")
                                                 else ""))
        if s.get("eta_seconds") is not None:
            out.append("")
            out.append("_The time left is an estimate from the queries measured so far._")
        out.append(f"<!-- {PROGRESS_MARKER} {json.dumps(s, separators=(',', ':'))} -->")
    elif not finished:
        out.append("**Progress:** preparing (building targets and datasets).")
    return "\n".join(out) + "\n"


def read(path: Path) -> dict[str, Any] | None:
    try:
        return sanitize(json.loads(path.read_text()[:20000]))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------- the server's progress API (trusted side)
def ca_verify() -> bool | str:
    """TLS verification for the progress server: the CA bundle in LDBENCH_CA_BUNDLE, REQUESTS_CA_BUNDLE or
    SSL_CERT_FILE (an on-prem server with an internal CA), as for Trino and GitLab; else the default CAs."""
    for var in ("LDBENCH_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        val = (os.environ.get(var) or "").strip()
        if val:
            return val
    return True


def new_token() -> str:
    """A random per-run token; the server keeps only its SHA-256."""
    return "ldp_" + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def oidc_token() -> str:
    """The CI's OIDC token for AUDIENCE: GitHub Actions (a job with `id-token: write`) or GitLab CI (`id_tokens:`
    LDBENCH_ID_TOKEN with this audience)."""
    if os.environ.get("LDBENCH_ID_TOKEN"):
        return os.environ["LDBENCH_ID_TOKEN"]
    url, bearer = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL"), os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise RuntimeError("no CI OIDC token: needs `id-token: write` (GitHub) or LDBENCH_ID_TOKEN (GitLab)")
    r = requests.get(url, params={"audience": AUDIENCE}, headers={"Authorization": f"bearer {bearer}"}, timeout=30)
    r.raise_for_status()
    return r.json()["value"]


def api_url(server: str, issue: int, suffix: str = "") -> str:
    if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::\d+)?", server.rstrip("/")):
        raise ValueError(f"not a server URL: {server}")
    return f"{server.rstrip('/')}/api/progress/{int(issue)}{suffix}"


def register(server: str, issue: int, token: str, oidc: str | None = None, verify: bool | str | None = None) -> str:
    """Register `token` for this CI run and `issue`; returns the URL the measurement sends its progress to."""
    r = requests.post(f"{server.rstrip('/')}/api/progress/register", timeout=30,
                      verify=ca_verify() if verify is None else verify,
                      headers={"Authorization": f"Bearer {oidc or oidc_token()}"},
                      json={"issue": int(issue), "token_sha256": token_hash(token)})
    r.raise_for_status()
    return api_url(server, issue)


def end(server: str, issue: int, conclusion: str, oidc: str | None = None, verify: bool | str | None = None) -> None:
    """Mark this CI run's record ended (the server forgets the token and deletes the record an hour later)."""
    r = requests.post(api_url(server, issue, "/end"), timeout=30, json={"conclusion": conclusion},
                      verify=ca_verify() if verify is None else verify,
                      headers={"Authorization": f"Bearer {oidc or oidc_token()}"})
    r.raise_for_status()


def fetch(server: str, issue: int, token: str) -> dict[str, Any] | None:
    """The run's progress as the server has it (sanitized), None when there is none yet."""
    r = requests.get(api_url(server, issue), timeout=30, verify=ca_verify(),
                     headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return sanitize((r.json() or {}).get("progress"))
