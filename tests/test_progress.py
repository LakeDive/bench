import json

from ldbench import progress


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_progress_file_percent_and_eta(tmp_path):
    clock = Clock()
    path = tmp_path / "p" / "progress.json"
    p = progress.Progress(path, clock=clock)
    p.phase("preparing", "targets and datasets")
    clock.t += 600   # builds: not part of the percentage or the estimate
    p.plan(total=20, rounds=2, configurations=2)
    p.phase("measuring")
    p.at(round=1, configuration="change/default", index=2, query="q05")
    for _ in range(5):
        clock.t += 60
        p.advance()
    clock.t += 10   # a later write is not throttled away
    p.at(round=2, configuration="baseline/default", index=1, query="q01")
    data = json.loads(path.read_text())
    assert data["phase"] == "measuring"
    assert (data["done"], data["total"], data["percent"]) == (5, 20, 25.0)
    assert data["round"] == 2 and data["configuration"] == "baseline/default" and data["query"] == "q01"
    # 5 units in 310 s of measuring -> 15 units left take about 930 s
    assert data["eta_seconds"] == 930
    assert data["elapsed_seconds"] == 910
    p.finish()
    data = json.loads(path.read_text())
    assert data["phase"] == "done" and data["percent"] == 100.0 and data["eta_seconds"] is None


def test_advance_never_passes_total():
    p = progress.Progress(None, clock=Clock())
    p.plan(total=3, rounds=1, configurations=1)
    p.advance(10)
    assert p.snapshot()["done"] == 3


def test_sanitize_drops_unknown_and_bad_values():
    raw = {"phase": "measuring", "done": 7, "total": 5, "configuration": "x/y", "query": "q1`; rm -rf /",
           "round": "2", "eta_seconds": -5, "evil": "<script>", "updated_at": "2026-12-12T23:00:00Z",
           "started_at": "yesterday"}
    s = progress.sanitize(raw)
    assert s["done"] == 5 and s["percent"] == 100.0
    assert s["query"] is None and s["round"] is None and s["eta_seconds"] is None
    assert s["started_at"] is None and s["updated_at"] == "2026-12-12T23:00:00Z"
    assert "evil" not in s
    assert progress.sanitize({"phase": "hacking"}) is None
    assert progress.sanitize([1, 2]) is None


def test_comment_has_link_progress_and_marker():
    data = {"phase": "measuring", "done": 30, "total": 120, "round": 1, "rounds": 2,
            "configuration": "change/default", "configuration_index": 2, "configurations": 3, "query": "q14",
            "elapsed_seconds": 3000, "eta_seconds": 5400, "updated_at": "2026-12-12T23:41:00Z"}
    body = progress.comment(data, "https://github.com/LakeDive/bench/actions/runs/1")
    assert body.startswith(progress.STARTED_MARKER + "\nBenchmark started: https://github.com/LakeDive/bench/")
    assert "**25.0%**" in body and "30 of 120 query runs" in body and "about 1 h 30 min left" in body
    marker = body.split("<!-- ldbench-progress ", 1)[1].split(" -->", 1)[0]
    assert json.loads(marker)["percent"] == 25.0


def test_comment_before_any_progress_and_after_the_end():
    assert "preparing" in progress.comment(None, None)
    done = progress.comment({"phase": "done", "done": 4, "total": 4}, None, finished="success")
    assert "Measurement finished" in done and "100.0%" in done


def test_run_benchmark_counts_every_query_of_every_configuration(tmp_path, monkeypatch):
    """Failed starts, query errors and aborted configurations still add up to 100%."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from ldbench import runconfig, runner

    cfg = runconfig.from_dict({"benchmark": "tpch", "scale_factor": 1, "queries": ["q01", "q02", "q03"],
                               "rounds": 2, "targets": [{"name": "a", "source": "483"},
                                                        {"name": "b", "source": "484"}]})
    bench = runner.benchmarks.load("tpch")
    monkeypatch.setattr(runner, "prepare", lambda c: (bench, {"a": SimpleNamespace(version="483"),
                                                              "b": SimpleNamespace(version="484")},
                                                      {cfg.layouts[0]: {"schema": "s"}}))
    monkeypatch.setattr(runner, "describe_machine", lambda *a, **k: {})
    starts = {"n": 0}

    @contextmanager
    def fake_open(config_id, *a, **k):
        starts["n"] += 1
        if starts["n"] == 3:   # round 2, target a: the cluster does not start
            raise RuntimeError("no cluster")
        yield SimpleNamespace(record={"id": config_id}, telemetry=None, telemetry_info=None)

    def fake_measure(conf, bench, q, rec, rnd, *a):
        if conf.record["id"].startswith("b/") and q.id == "q02":
            rec.status = "error"   # later rounds skip it
        if rnd == 1 and q.id == "q03":
            raise RuntimeError("cluster died")   # aborts the rest of the configuration
        rec.executions.append({"round": rnd, "rep": 0, "warmup": False, "ok": True, "wall_ms": 1.0,
                               "query_ids": [], "stats": {}})

    monkeypatch.setattr(runner, "open_configuration", fake_open)
    monkeypatch.setattr(runner, "measure_query", fake_measure)
    seen = []
    p = progress.Progress(tmp_path / "progress.json", clock=Clock())
    real_advance = p.advance
    p.advance = lambda n=1: (real_advance(n), seen.append(p.snapshot()["done"]))
    progress.reset(p)
    try:
        runner.run_benchmark(cfg, tmp_path / "out")
    finally:
        progress.reset()
    snap = p.snapshot()
    assert snap["total"] == 12 and snap["done"] == 12   # 3 queries x 2 targets x 2 rounds
    assert seen == sorted(seen)


class FakeResponse:
    def __init__(self, status=204, data=None):
        self.status_code, self._data = status, data

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise progress.requests.HTTPError(f"HTTP {self.status_code}")


def test_reporter_sends_the_newest_snapshot_and_the_last_one(monkeypatch):
    sent = []
    monkeypatch.setattr(progress, "POST_MIN_GAP", 0.0)
    monkeypatch.setattr(progress.requests, "post",
                        lambda url, json, timeout, headers, verify: sent.append((url, json, headers)) or FakeResponse())
    r = progress.Reporter("https://bench.example/api/progress/7", "ldp_x", every=3600)
    p = progress.Progress(None, clock=Clock(), reporter=r)
    p.plan(total=4, rounds=1, configurations=1)   # urgent: sent at once
    for _ in range(3):
        p.advance()   # not urgent: waits for the next send
    p.finish()        # sends the last state and stops the thread
    assert not r.thread.is_alive()
    assert all(u == "https://bench.example/api/progress/7" and h == {"Authorization": "Bearer ldp_x"}
               for u, _, h in sent)
    assert sent[-1][1]["phase"] == "done" and sent[-1][1]["done"] == 4
    assert len(sent) <= 3


def test_reporter_failures_never_raise(monkeypatch):
    def boom(*a, **k):
        raise progress.requests.ConnectionError("down")

    monkeypatch.setattr(progress, "POST_MIN_GAP", 0.0)
    monkeypatch.setattr(progress.requests, "post", boom)
    r = progress.Reporter("https://bench.example/api/progress/7", "ldp_x")
    p = progress.Progress(None, reporter=r)
    p.phase("measuring")
    p.finish(ok=False)
    assert r.failures >= 1 and not r.thread.is_alive()


def test_register_sends_only_the_token_hash(monkeypatch):
    calls = []
    monkeypatch.setattr(progress.requests, "post",
                        lambda url, **kw: calls.append((url, kw)) or FakeResponse(201, {}))
    token = progress.new_token()
    url = progress.register("https://bench.example/", 12, token, oidc="jwt")
    assert url == "https://bench.example/api/progress/12"
    (u, kw), = calls
    assert u == "https://bench.example/api/progress/register"
    assert kw["headers"] == {"Authorization": "Bearer jwt"}
    assert kw["json"] == {"issue": 12, "token_sha256": progress.token_hash(token)}
    assert token not in json.dumps(kw["json"])


def test_fetch_sanitizes_and_rejects_odd_servers(monkeypatch):
    monkeypatch.setattr(progress.requests, "get", lambda url, **kw: FakeResponse(
        200, {"progress": {"phase": "measuring", "done": 3, "total": 4, "query": "q01; rm -rf /"}}))
    data = progress.fetch("https://bench.example", 3, "ldp_x")
    assert data["percent"] == 75.0 and data["query"] is None
    for bad in ("file:///etc", "https://a.example/x?y", "https://user@a.example"):
        try:
            progress.api_url(bad, 3)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_oidc_token_from_github(monkeypatch):
    monkeypatch.delenv("LDBENCH_ID_TOKEN", raising=False)
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.example/req?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "bearer-1")
    seen = {}

    def get(url, params, headers, timeout):
        seen.update(url=url, params=params, headers=headers)
        return FakeResponse(200, {"value": "jwt"})

    monkeypatch.setattr(progress.requests, "get", get)
    assert progress.oidc_token() == "jwt"
    assert seen["params"] == {"audience": progress.AUDIENCE}
    monkeypatch.setenv("LDBENCH_ID_TOKEN", "gitlab-jwt")
    assert progress.oidc_token() == "gitlab-jwt"


def test_progress_calls_use_the_onprem_ca(monkeypatch):
    for var in ("LDBENCH_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        monkeypatch.delenv(var, raising=False)
    assert progress.ca_verify() is True
    monkeypatch.setenv("LDBENCH_CA_BUNDLE", "/etc/ssl/internal-ca.pem")
    calls = []
    monkeypatch.setattr(progress.requests, "post", lambda url, **kw: calls.append(kw) or FakeResponse(204, {}))
    progress.register("https://mcp.internal", 4, "ldp_x", oidc="jwt")
    progress.end("https://mcp.internal", 4, "success", oidc="jwt")
    progress.register("https://mcp.internal", 4, "ldp_x", oidc="jwt", verify=False)   # the bot's --insecure
    assert [kw["verify"] for kw in calls] == ["/etc/ssl/internal-ca.pem", "/etc/ssl/internal-ca.pem", False]
    reporter = progress.Reporter("https://mcp.internal/api/progress/4", "ldp_x", every=0.01)
    reporter.offer({"phase": "measuring"}, urgent=True)
    reporter.close()
    assert calls[-1]["verify"] == "/etc/ssl/internal-ca.pem"


def test_init_onprem_gitlab_asks_for_an_oidc_token(tmp_path):
    import yaml
    from click.testing import CliRunner

    from ldbench.cli import main

    res = CliRunner().invoke(main, ["init-onprem", "--provider", "gitlab", "--host", "https://trino.internal",
                                    "--out", str(tmp_path)])
    assert res.exit_code == 0, res.output
    ci = yaml.safe_load((tmp_path / ".gitlab-ci.yml").read_text())
    assert ci["issue-bot"]["id_tokens"] == {"LDBENCH_ID_TOKEN": {"aud": "lakedive-bench-progress"}}


def test_repository_gitlab_ci_is_the_setup_template():
    from pathlib import Path

    from ldbench import onprem

    root = Path(__file__).resolve().parents[1]
    assert (root / ".gitlab-ci.yml").read_text() == onprem.gitlab_ci()


def test_init_onprem_image(tmp_path):
    import yaml
    from click.testing import CliRunner

    from ldbench.cli import main

    res = CliRunner().invoke(main, ["init-onprem", "--provider", "gitlab", "--host", "https://trino.internal",
                                    "--image", "registry.internal:5000/lakedive/bench:v9.9.9", "--out", str(tmp_path)])
    assert res.exit_code == 0, res.output
    ci = yaml.safe_load((tmp_path / ".gitlab-ci.yml").read_text())
    assert ci["variables"]["LAKEDIVE_IMAGE"] == "registry.internal:5000/lakedive/bench:v9.9.9"
    assert ci["issue-bot"]["image"]["name"] == "$LAKEDIVE_IMAGE"


def test_init_onprem_gitlab_kubernetes(tmp_path):
    import yaml
    from click.testing import CliRunner

    from ldbench.cli import main

    res = CliRunner().invoke(main, ["init-onprem", "--provider", "gitlab", "--profile", "k8s", "--kubernetes-namespace",
                                    "bench", "--image-registry", "registry.internal/mirror", "--out", str(tmp_path)])
    assert res.exit_code == 0, res.output
    ci = yaml.safe_load((tmp_path / ".gitlab-ci.yml").read_text())
    assert ci["variables"]["LDBENCH_IMAGE_REGISTRY"] == "registry.internal/mirror"
    assert ci["variables"]["LDBENCH_PROFILES_DIR"] == "$CI_PROJECT_DIR/profiles"
    prof = yaml.safe_load((tmp_path / "profiles" / "clusters" / "k8s.yaml").read_text())
    assert prof["cluster"]["type"] == "kubernetes" and prof["cluster"]["namespace"] == "bench"
    form = (tmp_path / ".gitlab" / "issue_templates" / "benchmark.md").read_text()
    assert "### Baseline\n\nlatest\n" in form and "### Cluster profile\n\nk8s\n" in form
