"""Progress of a running request: what phase it is in, how many of its query runs are done and roughly how long
the rest takes.

The harness keeps one `Progress` (`progress.get()`) and reports to it. Every change is logged (at most once a
minute) and, when `LDBENCH_PROGRESS_FILE` is set, written to that JSON file (at most every few seconds). The file
is what leaves the measurement job while it runs: on GitHub `.github/actions/progress-upload` uploads it as an
artifact and a trusted job of benchmark.yml shows it on the issue; the GitLab bot edits its note from it. Readers
treat it as untrusted data: `sanitize()` keeps only known fields with checked values, and `comment()` renders
the issue comment (with the sanitized JSON in a marker the MCP server reads).

The unit of progress is one query on one configuration in one round (its warmups and repetitions together);
load tests count configurations. The percentage covers the measurements; preparation (builds, datasets) and the
profile pass are phases without a percentage.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from .util import log

VERSION = 1
PHASES = ("preparing", "measuring", "profiling", "reporting", "remote", "done", "failed")
STARTED_MARKER = "<!-- ldbench-started -->"
PROGRESS_MARKER = "ldbench-progress"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/:+@-]{0,79}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
WRITE_EVERY = 5.0     # seconds between file writes (phase and configuration changes are written at once)
LOG_EVERY = 60.0      # seconds between progress log lines


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Progress:
    def __init__(self, path: str | Path | None = None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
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


_current: Progress | None = None


def get() -> Progress:
    """The progress of this process (writes to LDBENCH_PROGRESS_FILE when it is set)."""
    global _current
    if _current is None:
        _current = Progress(os.environ.get("LDBENCH_PROGRESS_FILE") or None)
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
