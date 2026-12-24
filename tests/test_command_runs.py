"""Whole runs (`ldbench run`, `load`, `replay`) on a command cluster whose storage belongs to someone else: a process of
its own, real scripts and signals, and a web server that answers like Trino."""

import http.server
import json
import os
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path
from unittest import mock

import pytest
import yaml
from test_command_cluster import _alive, _calls, _cluster, _wait

from ldbench import benchmarks, cli, command_cluster, dataset, gitlab_bot, load, publishing, replay
from ldbench.engines import trino
from ldbench.engines.base import ResolvedTarget

WHERE = "s3://acme-warehouse/tpch"


class _Trino(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/info":
            self._json({"starting": False, "nodeVersion": {"version": "484"}, "environment": "x", "uptime": "0.00s"})
        else:
            self._json({}, 200 if self.path == "/v1/config" else 404)

    def do_POST(self):
        sql = self.rfile.read(int(self.headers["Content-Length"])).decode()
        rows = [["n1", True, "484"]] if "node_id, coordinator, node_version" in sql else []   # no other question matters
        kinds = ["varchar", "boolean", "varchar"]
        columns = [{"name": f"c{i}", "type": k, "typeSignature": {"rawType": k, "arguments": []}}
                   for i, k in enumerate(kinds)]
        self._json({"id": "q1", "infoUri": "http://x/", "stats": {"state": "FINISHED"}, "columns": columns,
                    "data": rows})


def main(*args: str) -> None:
    """The process of a run: ldbench's command line, with stand-ins for what needs an image, a dataset or a log table."""
    command_cluster.RETRY_PAUSE = 0.05
    target = ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484, {})
    trino.TrinoEngine.resolve = lambda *a, **k: target
    trino.TrinoEngine._render = lambda *a, **k: ({}, {"iceberg": {"location": WHERE}}, [], "-Xmx1G")
    b = benchmarks.load("tpch")
    dataset.get_manifest = lambda ds: {
        "id": ds.schema, "schema": ds.schema, "layout": b.layout(None).as_dict(), "generator": b.generator,
        "loader": {"version": "484"}, "built_at": "2026-01-01", "stack": {},
        "tables": {"region": {"snapshot_id": 1, "rows": 5, "data_files": 1, "data_bytes": 1, "ddl": f"WITH (location = '{WHERE}')"}}}
    dataset.check_shared = lambda *a: None

    def build(*a, cluster, resources=None, **k):
        memory = (resources or {"memory": "10g"})["memory"]
        command_cluster.start(cluster, {"LDBENCH_WORKERS": "0", "LDBENCH_MEMORY": memory, "LDBENCH_CPUS": "",
                                        "LDBENCH_LABEL": "loader", "LDBENCH_CONFIG_DIR": os.getcwd()}, "loader").release()

    dataset.build_many = build
    job = load.Job("a", ("SELECT 1",), "g")
    replay.read_window = lambda *a: replay.Window([], 1, {}, {}, [job], {}, {}, False)
    cli.main(list(args))


@pytest.fixture
def place(tmp_path, monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Trino)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    for var in list(os.environ):
        if var.startswith(("LDBENCH_", "AWS_", "GITHUB_")):
            monkeypatch.delenv(var)
    for k, v in {"LDBENCH_STACK": "external", "LDBENCH_CATALOG_URI": url, "LDBENCH_S3_REGION": "eu-west-1",
                 "LDBENCH_WAREHOUSE_BUCKET": "acme-warehouse", "LDBENCH_RAW_BUCKET": "acme-raw",
                 "LDBENCH_HOME": str(tmp_path / "home"), "GITHUB_OUTPUT": str(tmp_path / "output"),
                 "PYTHONPATH": str(Path(__file__).parent), "NO_PROXY": "127.0.0.1"}.items():
        monkeypatch.setenv(k, v)
    tmp_path.joinpath("url").write_text(url)
    yield tmp_path
    server.shutdown()
    for pid in _alive(tmp_path):
        os.kill(int(pid), signal.SIGKILL)


KINDS = {
    "benchmark": {"queries": ["q01"], "warmup": 0, "repetitions": 1},
    "load": {"queries": ["q01"], "load": {"users": 1, "duration": "1s", "ramp": 0, "warmup": 0}},
    "replay": {"replay": {"source": "x.y.events", "from": "2026-01-01T00:00:00Z", "to": "2026-01-01T00:01:00Z"}},
}


def _start(place: Path, kind: str = "benchmark", *args, memory="4g", rounds=1, targets=None,
           profile_mode=False, **change) -> subprocess.Popen:
    cluster = _cluster(**{"url": (place / "url").read_text(), "restart": None, **change})
    cluster["deploy"] += f"; : {WHERE}"
    cfg = {"benchmark": "tpch", "scale_factor": 1, "telemetry": False, "cluster": cluster,
           "resources": {"memory": memory}, "rounds": rounds, "profile_mode": profile_mode,
           "targets": targets or [{"name": "a", "source": "484"}], **KINDS[kind]}
    (place / "run.yaml").write_text(yaml.safe_dump(cfg))
    code = f"import test_command_runs as t; t.main('run', 'run.yaml', '-o', 'results', *{args!r})"
    with (place / "log").open("w") as log:   # a file: servers that stay would keep a pipe open
        return subprocess.Popen([sys.executable, "-c", code], cwd=place, stdout=log, stderr=log, start_new_session=True)


def _run(place: Path, *args, **change) -> tuple[int, str]:
    return _start(place, *args, **change).wait(timeout=60), (place / "log").read_text()


def _result(place: Path) -> dict:
    [path] = (place / "results").glob("*/result.json")
    return json.loads(path.read_text())


@pytest.mark.parametrize("kind", KINDS)
def test_a_run_cleans_up_and_keeps_the_storage_to_itself(place, kind):
    code, out = _run(place, kind)
    assert code == 0, out
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)
    r = _result(place)
    [d] = r["deployments"]
    assert d["teardown"] == {"status": "ok", "attempts": [{"exit_code": 0, "verify_exit_code": 0}], "verified": True}
    assert r["configurations"][0]["effective_config"]["catalogs"], out   # it really ran
    use = r["time_use"]
    [c] = use["configurations"]
    assert sum(c["parts"].values()) == pytest.approx(c["seconds"])
    assert {"start", "measured", "stop"} <= set(c["parts"])
    assert c["seconds"] <= use["deployments"][0]["seconds"] + 0.5 and 0 < use["busy_share"] < 1
    files = [f for f in (place / "results").rglob("*") if f.suffix in (".json", ".md", ".html")]
    assert files and not [f.name for f in files if "acme-" in f.read_text()]
    assert "<warehouse bucket>" in json.dumps(r)


@pytest.mark.parametrize("kind", KINDS)
def test_a_failed_teardown_fails_the_job_but_keeps_the_result(place, kind):
    code, out = _run(place, kind, teardown="exit 3", teardown_attempts=1)
    assert code == cli.TeardownFailed.exit_code == 80 and "servers may still be running" in out
    r = _result(place)
    assert r["deployments"][0]["teardown"]["status"] == "failed"
    [run_dir] = (place / "results").iterdir()
    assert "cluster teardown failed" in (run_dir / "summary.md").read_text()
    assert re.search(rf"^run_id={run_dir.name}$", (place / "output").read_text(), re.MULTILINE)   # what CI publishes


def test_a_failed_teardown_of_the_loader_fails_the_job(place):
    flaky = "if [ $LDBENCH_LABEL = loader ]; then exit 3; fi; true"
    code, out = _run(place, "benchmark", "--build-dataset", teardown=flaky, verify_teardown=None, teardown_attempts=1)
    assert code == 80, out
    assert _result(place)["deployments"][0]["teardown"]["status"] == "failed"


@pytest.mark.parametrize("memory,change,deploys", [("48g", {}, 1), ("4g", {}, 2), ("48g", {"loader": {"workers": 1}}, 2)])
def test_the_loader_uses_the_servers_of_the_run(place, memory, change, deploys):
    code, out = _run(place, "benchmark", "--build-dataset", memory=memory, restart="echo restart >> calls", **change)
    assert code == 0, out
    assert _calls(place).count("deploy") == deploys and not _alive(place)


def _two(place: Path) -> dict:
    """The second configuration does not run on the servers of the first."""
    return {"restart": "echo restart >> calls", "targets": [
        {"name": "a", "source": "484"},
        {"name": "b", "source": "484", "cluster": {"type": "external", "url": (place / "url").read_text()}}]}


@pytest.mark.parametrize("kind", ["benchmark", "load"])
def test_servers_do_not_wait_for_a_configuration_elsewhere(place, kind):
    """Neither while b runs, nor, after the last round, until the end of the run."""
    code, out = _run(place, kind, rounds=2, **_two(place))
    assert code == 0, out
    assert _calls(place) == ["deploy", "teardown", "verify"] * 2 and not _alive(place)
    assert out.count("does not use the servers") == 2 and out.count("deploying the same servers again") == 1
    use = _result(place)["time_use"]
    assert [c["id"] for c in use["configurations"]] == [f"{t}/default" for t in "abab"]
    assert [d["configurations"] for d in use["deployments"]] == [["a/default"]] * 2
    assert use["parts"]["teardown"] >= 0.4 and "Queries ran in " in out   # each teardown sleeps 0.2 s
    assert sum(use["parts"].values()) == pytest.approx(use["seconds"])


def test_servers_do_not_wait_in_the_profile_pass(place):
    code, out = _run(place, profile_mode=True, **_two(place))
    assert code == 0, out
    assert _calls(place) == ["deploy", "teardown", "verify"] * 2 and not _alive(place)
    assert "deploying the same servers again" in out and "rounds: 1" not in out   # no choice in this pass
    use = _result(place)["time_use"]
    assert use["parts"]["extra_passes"] >= 0.2 and out.count("does not use the servers") == 2
    # the first deployment ended before the pass; of the second only what is outside the pass would count
    assert use["up_seconds"] <= use["seconds"] - use["parts"]["extra_passes"] + 0.01


def test_servers_are_deployed_twice_when_the_targets_are_not_in_a_row(place):
    two = _two(place)
    a, b = two["targets"]
    code, out = _run(place, **{**two, "targets": [a, b, {**a, "name": "a2"}]})
    assert code == 0 and _calls(place).count("deploy") == 2, out
    assert "the targets that share them next to each other" in out
    code, out = _run(place, **{**two, "targets": [a, {**a, "name": "a2"}, b]})
    assert code == 0 and _calls(place).count("deploy") == 3 and "deploying the same" not in out, out


def test_a_failed_early_teardown_only_stops_what_needs_servers(place):
    code, out = _run(place, rounds=2, **{**_two(place), "teardown": "exit 3", "teardown_attempts": 1})
    assert code == 80 and _calls(place).count("deploy") == 1, out
    r = _result(place)
    assert ["start_error" in c for c in r["configurations"]] == [False, False]   # both ran in the first round
    assert out.count("could not start a/default") == 1 and "could not start b/default" not in out
    assert "not deploying another cluster" in out
    assert _calls(place).count("verify") == 2   # it is tried once more at the end


@pytest.mark.parametrize("kind", KINDS)
def test_a_cancelled_run_leaves_no_servers(place, kind):
    """The signal arrives while the deploy script runs and has already started a server."""
    deploy = _cluster()["deploy"] + "; sleep 100"
    p = _start(place, kind, deploy=deploy)
    _wait(lambda: _alive(place), 40)
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=30) == 143
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)


def test_gitlab_publishes_the_result_of_a_failed_job(tmp_path, monkeypatch):
    run_dir = tmp_path / "20260101T000000Z-abcdef"
    run_dir.mkdir()
    (run_dir / "summary.md").write_text("THE SUMMARY")
    pushed, gl = [], mock.MagicMock(verify=True)

    def run_request(*args):
        raise cli.TeardownFailed("the results are here", run_dir)

    monkeypatch.delenv("LDBENCH_PROGRESS_SERVER", raising=False)
    monkeypatch.setattr(cli, "run_request", run_request)
    monkeypatch.setattr(publishing, "push_results", lambda d, *a, **k: pushed.append(d) or "token")
    monkeypatch.setattr(gitlab_bot.rq, "parse_issue", lambda *a: gitlab_bot.rq.Request(targets=["484"]))
    gitlab_bot.handle_issue(gl, {"iid": 3, "labels": ["benchmark: approved"]}, tmp_path, results_repo="r")
    comment = gl.add_comment.call_args.args[1]
    assert pushed == [run_dir] and "THE SUMMARY" in comment and "servers may still be running" in comment
    assert gl.update_issue.call_args == mock.call(3, add_labels=["benchmark: failed"],
                                                  remove_labels=["benchmark: running"])   # and stays open


@pytest.mark.parametrize("workflow,job", [(".github/workflows/benchmark.yml", "bench"),
                                          ("src/ldbench/templates/github-benchmark.yml", "run")])
def test_github_publishes_the_result_of_a_failed_job(workflow, job):
    """What the conditions say; GitHub evaluates them."""
    text = (Path(__file__).parents[1] / workflow).read_text()
    condition = " ".join(yaml.safe_load(re.sub(r"__\w+__", "x", text))["jobs"]["publish"]["if"].split())
    assert condition.startswith("always() && (")
    assert f"(needs.{job}.result == 'failure' && needs.{job}.outputs.run_id != '')" in condition
