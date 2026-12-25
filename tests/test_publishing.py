import gzip
import json

import pytest

from ldbench import publishing, site
from ldbench.util import read_json, result_file, write_json_gz


def _run(tmp_path, name="20261214T074403Z-a2a959", plan="Fragment 0\n" * 1000):
    run_dir = tmp_path / "results" / name
    run_dir.mkdir(parents=True)
    r = {"run_id": name, "benchmark": {"name": "tpch"},
         "queries": [{"query": "q01", "config_id": "c1", "plan": {"text": plan}}]}
    (run_dir / "result.json").write_text(json.dumps(r, indent=2))
    (run_dir / "summary.md").write_text("summary\n")
    return run_dir, r


def test_publish_writes_compressed_result(tmp_path):
    run_dir, r = _run(tmp_path)
    repo = tmp_path / "repo"
    dest, token = publishing.publish_run(run_dir, repo, unlisted=False)
    assert token is None
    assert not (dest / "result.json").exists()
    gz = dest / "result.json.gz"
    assert read_json(gz) == r
    assert gz.stat().st_size < (run_dir / "result.json").stat().st_size / 10
    assert (dest / "summary.md").exists()
    # publishing the same run again gives the same bytes (no timestamp in the gzip header)
    before = gz.read_bytes()
    publishing.publish_run(run_dir, repo, unlisted=False)
    assert gz.read_bytes() == before


def test_publish_replaces_an_uncompressed_copy_and_keeps_the_share_token(tmp_path):
    run_dir, _ = _run(tmp_path)
    repo = tmp_path / "repo"
    old = repo / "unlisted" / run_dir.name
    old.mkdir(parents=True)
    (old / "result.json").write_text(json.dumps({"share_token": "keep-this-token-123"}))
    dest, token = publishing.publish_run(run_dir, repo, unlisted=True)
    assert token == "keep-this-token-123"
    assert result_file(dest) == dest / "result.json.gz"
    data = read_json(dest / "result.json.gz")
    assert (data["share_token"], data["visibility"]) == (token, "unlisted")


def test_a_run_stopped_while_it_was_profiled_is_published_without_profiles(tmp_path, caplog):
    run_dir, r = _run(tmp_path)
    (run_dir / "profiles").mkdir()
    (run_dir / "profiles" / "half.json.gz").write_bytes(b"x")
    (run_dir / "result.json").write_text(json.dumps({**r, "profile_pending": True}))
    dest, _ = publishing.publish_run(run_dir, tmp_path / "repo", unlisted=False)
    assert read_json(dest / "result.json.gz") == {**r, "profile_pending": True}
    assert not (dest / "profiles").exists() and "was not profiled to the end" in caplog.text
    caplog.clear()
    (run_dir / "result.json").write_text(json.dumps(r))   # the run went on
    dest, _ = publishing.publish_run(run_dir, tmp_path / "repo", unlisted=False)
    assert (dest / "profiles" / "half.json.gz").exists() and "profile_pending" not in read_json(dest / "result.json.gz")
    assert not caplog.text


def test_a_run_stopped_while_its_requests_were_counted_says_so(tmp_path, caplog):
    run_dir, r = _run(tmp_path)
    (run_dir / "result.json").write_text(json.dumps({**r, "storage_requests_pending": True}))
    dest, _ = publishing.publish_run(run_dir, tmp_path / "repo", unlisted=False)
    assert read_json(dest / "result.json.gz") == {**r, "storage_requests_pending": True}
    assert "were not counted" in caplog.text and "was not profiled" not in caplog.text


def test_publish_refuses_files_over_githubs_limit(tmp_path, monkeypatch):
    run_dir, _ = _run(tmp_path)
    monkeypatch.setattr(publishing, "MAX_FILE_BYTES", 10)
    with pytest.raises(RuntimeError, match="too large"):
        publishing.publish_run(run_dir, tmp_path / "repo", unlisted=False)


def test_site_reads_compressed_and_plain_results(tmp_path):
    for name, started, gz in (("run-plain-0001", "2026-12-01", False), ("run-gzip-0002", "2026-12-14", True)):
        d = tmp_path / "runs" / name
        d.mkdir(parents=True)
        r = {"run_id": name, "started_at": started}
        if gz:
            write_json_gz(d / "result.json.gz", r)
        else:
            (d / "result.json").write_text(json.dumps(r))
    bad = tmp_path / "runs" / "run-broken-0003"
    bad.mkdir()
    (bad / "result.json.gz").write_bytes(b"not gzip")
    assert [r["run_id"] for _, r in site._runs(tmp_path)] == ["run-gzip-0002", "run-plain-0001"]


def test_huge_plans_are_trimmed_for_the_site(tmp_path, monkeypatch):
    monkeypatch.setattr(site, "MAX_PLAN_FILE_BYTES", 4000)
    lines = "".join(f"line {i}\n" for i in range(2000))
    r = {"queries": [{"query": "q08", "config_id": c, "plan": {"text": lines}} for c in ("a", "b")]
         + [{"query": "q01", "config_id": "a", "plan": {"text": "small"}}]}
    site._write_lazy_plans(r, tmp_path)
    big = (tmp_path / "plans" / "q08.json")
    assert big.stat().st_size <= 4000
    plans = json.loads(big.read_text())
    assert plans["a"].startswith("line 0\n") and plans["a"].endswith("line 1999\n")
    assert "characters of this plan left out" in plans["a"]
    assert json.loads((tmp_path / "plans" / "q01.json").read_text()) == {"a": "small"}


def test_read_json_reads_gzip(tmp_path):
    p = tmp_path / "x.json.gz"
    with gzip.open(p, "wt") as f:
        json.dump({"a": 1}, f)
    assert read_json(p) == {"a": 1}
