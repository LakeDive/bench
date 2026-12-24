"""`time_use` of result.json (its fields: docs/how-to.md, "Where the time of a run goes").

A `Clock` gives every moment to exactly one part, so the parts add up and nothing is counted twice. Queries
that run at the same time in a load test count once: the clock measures how long the phase took."""

from __future__ import annotations

import math
import time
from contextlib import contextmanager

from . import command_cluster

QUERIES = ("warmup", "ramp", "measured", "drain")   # the parts of a configuration in which queries run
PARTS = ("prepare", "configurations", "extra_passes", "start", "plans", *QUERIES, "statistics", "results",
         "stop", "teardown", "other")   # in the order they are shown


class Clock:
    def __init__(self, part: str = "other", began: float | None = None):
        self.began = self._since = time.monotonic() if began is None else began
        self.ended: float | None = None
        self._part = part
        self._seconds: dict[str, float] = {}

    def switch(self, part: str, after: float = math.inf) -> str:
        """From now on the time belongs to `part`, or already from `after` seconds into the present part.
        Returns the present part."""
        before, spent = self._part, min(max(after, 0.0), time.monotonic() - self._since)
        self._seconds[before] = self._seconds.get(before, 0.0) + spent
        self._part, self._since = part, self._since + spent
        return before

    @contextmanager
    def part(self, name: str):
        before = self.switch(name)
        try:
            yield
        finally:
            self.switch(before)

    def end(self) -> None:
        if self.ended is None:
            self.switch("other")
            self.ended = self._since

    def record(self) -> dict:
        """The seconds until now, or until the end."""
        if self.ended is None:
            self.switch(self._part)
        parts = {k: s for k in PARTS if (s := round(self._seconds.get(k, 0.0), 3))}
        return {"seconds": round(sum(parts.values()), 3), "parts": parts}


def _covered(spans: list[tuple[float, float]]) -> float:
    """How long at least one of the spans lasted."""
    total, until = 0.0, -math.inf
    for start, end in sorted(spans):
        total += max(0.0, end - max(start, until))
        until = max(until, end)
    return total


class TimeUse:
    """The clocks of one run. `began`: when its preparation started (time.monotonic()), if before now."""

    def __init__(self, began: float | None = None):
        self.run = Clock("prepare", began)
        self._configurations: list[tuple[str, int, Clock]] = []
        self._passes: list[tuple[float, float]] = []

    def next(self, config_id: str, rnd: int, cluster: dict | None, resources: dict) -> Clock:
        """The clock of the configuration that starts now, after the servers that it does not use are gone."""
        with self.teardown():
            command_cluster.tear_down_unused(cluster, resources)
        self.run.switch("configurations")
        clock = Clock("start")
        self._configurations.append((config_id, rnd, clock))
        return clock

    def done(self) -> None:
        self._configurations[-1][2].end()
        self.run.switch("other")

    def teardown(self):
        return self.run.part("teardown" if command_cluster.spans() else "other")

    @contextmanager
    def extra_pass(self):
        """An untimed pass after the measurement."""
        began = time.monotonic()
        try:
            with self.run.part("extra_passes"):
                yield
        finally:
            self._passes.append((began, time.monotonic()))

    def record(self) -> dict:
        configurations = [{"id": c, "round": rnd, **clock.record()} for c, rnd, clock in self._configurations]
        now, deployed = time.monotonic(), command_cluster.spans()
        up = [(clock.began, clock.ended or now) for _, _, clock in self._configurations]
        up += [(start, end) for _, start, end in deployed]
        up_s = round(_covered(up + self._passes) - _covered(self._passes), 3)
        queries = sum(c["parts"].get(p, 0.0) for c in configurations for p in QUERIES)
        return {**self.run.record(), "configurations": configurations,
                **({"deployments": [{"configurations": ids, "seconds": round(end - start, 3)}
                                    for ids, start, end in deployed]} if deployed else {}),
                "up_seconds": up_s, **({"busy_share": round(min(1.0, queries / up_s), 4)} if up_s else {})}


def text(result: dict) -> str | None:
    """`time_use` of a result in one sentence or two; None for a result that has none."""
    use = result.get("time_use")
    if not use or "busy_share" not in use:
        return None
    spent: dict[str, float] = {}
    for parts in [use["parts"], *(c["parts"] for c in use["configurations"])]:
        for k, v in parts.items():
            if k not in ("configurations", *QUERIES):
                spent[k] = spent.get(k, 0.0) + v
    rest = ", ".join(f"{k.replace('_', ' ')} {spent[k]:.1f} s" for k in PARTS if spent.get(k, 0) >= 0.05)
    return (f"Queries ran in {use['busy_share']:.0%} of the {use['up_seconds']:.1f} s in which an engine or "
            f"its servers were up." + (f" The rest of the run: {rest}." if rest else ""))
