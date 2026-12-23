"""Trino plan text: normalization, so that "plan changed" means the plan itself changed, and its joins."""

from __future__ import annotations

import re


def normalize_plan(text: str) -> str:
    lines = [ln for ln in text.splitlines()
             if "Estimates:" not in ln and not ln.startswith("Trino version:")]
    # Trino symbol names carry generated numeric suffixes (sum_123); they change without the
    # plan shape changing.
    return re.sub(r"\b([a-z_]+)_\d+\b", r"\1", "\n".join(lines))


def plan_joins(text: str) -> dict[str, int]:
    """Join operators of a distributed plan by kind and distribution, e.g. {"InnerJoin REPLICATED": 3, "SemiJoin
    PARTITIONED": 1}: shows whether row filters with sub-queries turn into broadcast or partitioned semi joins."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.search(r"\b(\w*Join)\[", line)
        if m:
            dist = re.search(r"distribution = (\w+)", line)
            key = f"{m.group(1)} {dist.group(1)}" if dist else m.group(1)
            out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))
