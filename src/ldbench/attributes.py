"""Run attributes: `key=value` facts about a run, e.g. `cache=on`, `worker_memory=16GB`, `rg=v2`.

They are written as run labels (`--label cache=on`, `--attr cache=on`, the request form's run labels, the MCP
server's `run_labels`), so every way of starting a run carries them without new fields. A label with `=` is an
attribute; the others stay plain labels. Reports and the compare views put the values of the same key side by
side, so runs that differ in one setting show which one and what it did.
"""

from __future__ import annotations

import re
from typing import Any

LABEL = re.compile(r"^[A-Za-z0-9._:/-]{1,40}$")
ATTRIBUTE = re.compile(r"^([A-Za-z0-9._:/-]{1,40})=([A-Za-z0-9._:/+%@-]{0,60})$")
MAX = 20
PATTERN_TEXT = ("each label 1-40 characters of letters, digits and . _ : / -, or an attribute key=value "
                "(value up to 60 characters, also + % @)")


def valid(label: str) -> bool:
    return bool(LABEL.match(label) or ATTRIBUTE.match(label))


def split(labels: list[str] | None) -> tuple[list[str], dict[str, str]]:
    """(plain labels, {key: value}) of a label list; invalid entries are dropped, the last value of a key wins."""
    plain, attrs = [], {}
    for x in labels or []:
        x = str(x).strip()
        m = ATTRIBUTE.match(x)
        if m:
            attrs[m.group(1)] = m.group(2)
        elif LABEL.match(x):
            plain.append(x)
    return list(dict.fromkeys(plain)), attrs


def of(annotations: dict[str, Any] | None) -> dict[str, str]:
    """The attributes of a run's annotations (`attributes`, and `key=value` labels of older runs)."""
    a = annotations or {}
    out = dict(split(a.get("labels"))[1])
    if isinstance(a.get("attributes"), dict):
        out.update({str(k): str(v) for k, v in a["attributes"].items() if ATTRIBUTE.match(f"{k}={v}")})
    return out


def annotate(annotations: dict[str, Any]) -> dict[str, Any]:
    """Annotations with the `key=value` labels moved into `attributes`."""
    labels, attrs = split(annotations.get("labels"))
    out = {k: v for k, v in annotations.items() if k != "labels"}
    if labels:
        out["labels"] = labels
    attrs = {**(annotations.get("attributes") or {}), **attrs}
    if attrs:
        out["attributes"] = attrs
    return out


def diff(runs: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """Every key of any run, with each run's value, keys whose values differ first: [{key, values, differs}]."""
    keys = sorted({k for a in runs.values() for k in a})
    rows = [{"key": k, "values": {r: a.get(k) for r, a in runs.items()},
             "differs": len({a.get(k) for a in runs.values()}) > 1} for k in keys]
    return sorted(rows, key=lambda r: (not r["differs"], r["key"]))
