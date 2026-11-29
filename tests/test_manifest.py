"""Feature manifest: labels, commit lists from the compare API (mocked) and their Markdown."""

import json

from bencholap import manifest, request

BASE = "github:trinodb/trino@" + "a" * 40
HEAD = "github:me/trino@" + "b" * 40


def _fake_api(monkeypatch, titles):
    def get(path):
        if "/commits/" in path:
            return {"sha": path.rsplit("/", 1)[1].ljust(40, "0")}
        assert "/compare/trinodb:trino:" + "a" * 40 + "...me:trino:" in path
        commits = [{"sha": f"{i:040x}", "commit": {"message": t + "\n\nbody"}} for i, t in enumerate(titles)]
        return {"status": "ahead", "ahead_by": len(titles), "behind_by": 0, "total_commits": len(titles),
                "merge_base_commit": {"sha": "a" * 40}, "commits": commits}

    monkeypatch.setattr(manifest, "_github_get", get)


def test_parse_labels():
    assert manifest.parse_labels(",perf/x") == [None, "perf/x"]
    assert manifest.parse_labels("-, perf/x ,") == [None, "perf/x"]
    assert manifest.parse_labels("") == []
    assert manifest.label_errors(["perf/x", "a b"], 2)
    assert manifest.label_errors([None, "x", "y"], 2)
    assert not manifest.label_errors([None, "perf/x"], 2)


def test_commits_and_labels(monkeypatch):
    _fake_api(monkeypatch, ["Add one", "Fix `two` | <b>"])
    m = manifest.build([BASE, HEAD, "github:me/trino@perf/branch"], [None, "perf/given"])
    base, change, third = m["targets"]
    assert base["commit"] == "a" * 40 and base["label"] is None
    assert change["label"] == "perf/given"
    assert third["label"] == "perf/branch"  # branch named in the spec
    assert [c["title"] for c in change["commits"]] == ["Add one", "Fix `two` | <b>"]
    md = manifest.markdown(m)
    assert "**change** `perf/given`" in md and "2 commit(s)" in md
    assert "<b>" not in md and "\\|" in md and "`two`" not in md


def test_errors_never_fail(monkeypatch):
    def boom(path):
        raise RuntimeError("no network")

    monkeypatch.setattr(manifest, "_github_get", boom)
    monkeypatch.setattr(manifest.subprocess, "run", boom)
    monkeypatch.setattr(manifest, "_compare_git", lambda b, h: (_ for _ in ()).throw(RuntimeError("no git")))
    m = manifest.build(["image:ghcr.io/x/y:1", HEAD])
    assert "error" in m["targets"][1]
    assert "no commit list" in manifest.markdown(m)
    m = manifest.build([BASE, HEAD])
    assert m["targets"][1]["error"].startswith("cannot list commits")


def test_request_carries_manifest(monkeypatch):
    _fake_api(monkeypatch, ["Add one"])
    req = request.validate(request.Request(targets=[BASE, HEAD], labels=",perf/x", queries="q01"))
    assert not req.errors, req.errors
    req.manifest = manifest.build(req.targets, req.labels)
    again = request.validate(request.Request(**json.loads(req.to_json())))
    cfg = request.to_run_config(again)
    assert cfg["targets"][1]["label"] == "perf/x"
    assert cfg["manifest"]["targets"][1]["name"] == cfg["targets"][1]["name"]
    assert "Feature manifest" in request.describe(again)
