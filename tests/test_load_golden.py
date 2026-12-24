"""What a recorded Trino load test shows must not change: the report, the site's data, the summaries and the live view.

`trino_load_expected.json` was written by the code before load tests ran on other engines. Fields that came later are in
`ADDED`: they may appear, everything else must be the same. To write it again after a wanted change:
`uv run python tests/test_load_golden.py`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from ldbench import live, load, site, sqlgroups
from ldbench.report import loadreport

DATA = Path(__file__).parent / "data"
EXPECTED = DATA / "trino_load_expected.json"
ADDED = {"engine"}


def recorded() -> dict:
    return json.loads((DATA / "trino_load_result.json").read_text())


def outputs(result: dict) -> dict:
    """Everything that is computed from a load result."""
    again = copy.deepcopy(result)
    again["run_id"] = "20261224T000000Z-111111"
    out = {"markdown": loadreport.markdown([result]), "markdown_two_runs": loadreport.markdown([result, again]),
           "html": loadreport.md_to_html(loadreport.markdown([result])), "load.json": loadreport.analysis([result]),
           "runs.json": site._load_summary(result), "timelines": [loadreport.timeline(e) for e in
                                                                  loadreport.entries([result])]}
    for cid, res in result["load_results"].items():
        stats = live.LiveStats(clock=lambda: 0.0)
        for lv in res["levels"]:
            stats.level(lv["name"], 0)
            for e in res["events"]:
                stats.started()
                stats.finished(e)
        out[cid] = {"summary": [load.summarize_level(res["events"], lv, res["telemetry"]) for lv in res["levels"]],
                    "groups": sqlgroups.aggregate(res["events"]), "live": stats.snapshot()}
    return json.loads(json.dumps(out))


def differences(old, new, path: str = "") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        found = [f"{path}.{k}: new" for k in new if k not in old and k not in ADDED]
        found += [f"{path}.{k}: gone" for k in old if k not in new]
        return found + [d for k in old if k in new for d in differences(old[k], new[k], f"{path}.{k}")]
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [d for i, (a, b) in enumerate(zip(old, new, strict=True)) for d in differences(a, b, f"{path}[{i}]")]
    return [] if old == new else [f"{path}: {str(old)[:200]} != {str(new)[:200]}"]


def test_a_recorded_trino_load_test_shows_what_it_showed_before():
    expected = json.loads(EXPECTED.read_text())
    assert not differences(expected, outputs(recorded()))


if __name__ == "__main__":
    EXPECTED.write_text(json.dumps(outputs(recorded()), separators=(",", ":")) + "\n")
