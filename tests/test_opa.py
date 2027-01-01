"""Access control on a command cluster: OPA that the scripts start (opa.py), and engines with rules of their own."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from ldbench import benchmarks, command_cluster, cpumeter, engines, opa, runconfig, runner
from ldbench.engines import trino
from ldbench.engines.base import ResolvedTarget

BENCH = benchmarks.load("logistics")
POLICY = BENCH.dir / "opa" / "trino.rego"
TARGET = ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484, {})


class FakeOpa(HTTPServer):
    """The metrics of an OPA; `asked` counts the policy queries."""

    def __init__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = (f"go_memstats_sys_bytes 1.3e+07\nhttp_request_duration_seconds_count"
                        f'{{code="200",handler="v1/data",method="post"}} {fake.asked}\n').encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.asked = 0
        self.url = f"http://127.0.0.1:{self.server_port}/metrics"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def end(self):
        self.shutdown()
        self.server_close()


@pytest.fixture
def fake_opa():
    server = FakeOpa()
    yield server
    server.end()


@pytest.fixture
def place(tmp_path, monkeypatch, fake_opa):
    """Trino on a command cluster: the scripts and the OPA are real processes and connections, Trino is not."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LDBENCH_OPA_IMAGE", "a-setting-of-ldbench")   # must not reach scripts without access control
    monkeypatch.setattr(command_cluster, "RETRY_PAUSE", 0.05)
    monkeypatch.setattr(trino.TrinoEngine, "_render", lambda *a, **k: ({}, {}, [], "-Xmx1G"))
    monkeypatch.setattr(trino, "_cluster_info", lambda *a, **k: {
        "starting": False, "nodes": 1, "workers": 0, "node_versions": ["484"], "version": "484", "environment": "x"})
    monkeypatch.setattr(trino, "_check_restarted", lambda *a: None)
    state = SimpleNamespace(dir=tmp_path, opa=fake_opa, asks=True)

    def execute(self, sql, **kw):
        fake_opa.asked += 3 * state.asks

    monkeypatch.setattr(trino.TrinoSession, "execute", execute)
    command_cluster._deployments.clear()
    yield state
    command_cluster._deployments.clear()


def cluster(place, **change) -> dict:
    start = (f'echo "start opa=$LDBENCH_OPA_IMAGE" >> {place.dir}/calls; cd "$LDBENCH_CONFIG_DIR"; '
             f'if [ -n "$LDBENCH_OPA_IMAGE" ]; then cat opa/policy.rego access-control.properties > {place.dir}/seen; '
             f"echo {place.opa.url} > opa-metrics-url; fi")
    c = {"type": "command", "url": "http://trino.example.com:8080", "opa_url": "http://127.0.0.1:8181/", "deploy": start,
         "restart": start, "teardown": f"echo teardown >> {place.dir}/calls", **change}
    return {k: v for k, v in c.items() if v is not None}


def start(c: dict, mode: str | None, label: str = "a"):
    return trino.ENGINE.start(TARGET, {}, {"memory": "4g"}, label=label, cluster=c,
                              access_control=runconfig.access_settings(BENCH, mode))


def calls(place) -> list[str]:
    return (place.dir / "calls").read_text().splitlines()


def test_the_scripts_start_opa_with_the_policy(place):
    r = start(cluster(place), "opa-batched")
    seen = (place.dir / "seen").read_text()
    assert seen.startswith(POLICY.read_text())
    assert "opa.policy.batched-uri=http://127.0.0.1:8181/v1/data/trino/batch" in seen
    assert calls(place) == [f"start opa={opa.IMAGE}"]
    assert r.effective_config["access_control"] == {"name": "opa-batched", "opa_image": opa.IMAGE,
                                                    "policy": "trino.rego"}
    place.opa.asked = 10
    assert r.opa_request_count() == 10 and r.opa_memory_bytes() == 13_000_000
    r.stop()
    assert calls(place)[-1] == "teardown"


def test_a_cluster_without_opa_url_is_refused_before_a_deploy(place):
    with pytest.raises(ValueError, match="needs `opa_url`"):
        start(cluster(place, opa_url=None), "opa")
    assert not (place.dir / "calls").exists()
    with pytest.raises(ValueError, match="opa_url must be an http"):
        command_cluster.check(cluster(place, opa_url="127.0.0.1:8181"))


@pytest.mark.parametrize(("break_it", "why"), [
    ("no address", "opa-metrics-url: they have to start OPA"),
    ("trino without its configuration", "answers without asking OPA")])
def test_trino_without_access_control_is_never_measured(place, break_it, why):
    place.asks = break_it == "no address"
    change = {"deploy": "true"} if break_it == "no address" else {}
    with command_cluster.guard([c := cluster(place, **change)]):
        with pytest.raises(RuntimeError, match=why):
            start(c, "opa")
        assert calls(place)[-1] == "teardown"   # although the servers could be reused


def test_a_restart_must_remove_the_old_opa(place):
    with command_cluster.guard([c := cluster(place)]):
        start(c, "opa").stop()
        with pytest.raises(RuntimeError, match="still runs"):
            start(c, None, "b")
        assert calls(place) == [f"start opa={opa.IMAGE}", "start opa=", "teardown"]
        start(c, "opa", "c").stop()
        place.opa.end()
        start(c, None, "d").stop()


def test_cpu_without_opa_is_not_reported(tmp_path):
    (tmp_path / "cpu-meters").write_text("coordinator trino 10.0.0.2:19100\n")
    assert len(cpumeter.command_meters(tmp_path, b"x")[0]) == 1
    meters, why = cpumeter.command_meters(tmp_path, b"x", sidecar=True)
    assert meters == [] and "sidecar" in why
    with (tmp_path / "cpu-meters").open("a") as f:
        f.write("sidecar opa 10.0.0.2:19101\n")
    meters, why = cpumeter.command_meters(tmp_path, b"x", sidecar=True)
    assert [m["role"] for m in meters] == ["coordinator", "sidecar"] and why is None


# ---------------------------------------------------------------- an engine that enforces the rules itself
class Native:
    """It gives its rules to the scripts like the rest of its configuration."""

    name, sql_dialect = "acme", "trino"
    capabilities = frozenset({"access_control", "command"})

    def start(self, target, overrides, resources, *, cluster=None, catalogs=("iceberg",), label="run",
              access_control=None):
        config = Path("config")
        config.mkdir(exist_ok=True)
        (config / "rules.json").write_text(json.dumps(access_control and access_control["rules"]))
        self.deployed = command_cluster.start(cluster, {
            "LDBENCH_ENGINE": self.name, "LDBENCH_LABEL": label, "LDBENCH_CONFIG_DIR": str(config.resolve()),
            **command_cluster.sizes(cluster, resources)}, label)
        return self.deployed


@pytest.fixture
def native(monkeypatch):
    engine, real = Native(), engines.get
    for module in (runconfig, engines):
        monkeypatch.setattr(module, "get_engine" if module is runconfig else "get",
                            lambda n: engine if n == "acme" else real(n))
    return engine


def test_an_engine_with_its_own_rules_needs_no_opa(place, native):
    c = cluster(place, opa_url=None, deploy=f'cp "$LDBENCH_CONFIG_DIR/rules.json" {place.dir}/; '
                                            f'echo "start opa=$LDBENCH_OPA_IMAGE" >> {place.dir}/calls', restart=None)
    native.start(None, {}, {}, cluster=c, access_control=runconfig.access_settings(BENCH, "rules", "acme")).release()
    assert json.loads((place.dir / "rules.json").read_text())["users"]["bench_simple"] == {"row_filter": "active"}
    assert calls(place) == ["start opa=", "teardown"]


def test_queries_with_rules_that_an_engine_does_not_enforce(native):
    assert BENCH.query("j05_mask", "1", "acme").user == "bench_mask"   # it says nothing: all of them
    native.access_rules = frozenset({"filter:column", "filter:user-lookup", "mask:null"})
    assert BENCH.query("j05", "1", "acme") and BENCH.query("j05_simple", "1", "acme") and \
        BENCH.query("j05_grants", "1", "acme") and BENCH.query("j05_mask", "1", "trino")
    for query, missing in {"j05_exists": "bench_exists need filter:lookup",
                           "j05_mask": "bench_mask need mask:hash, mask:keep_suffix"}.items():
        with pytest.raises(benchmarks.NotSupported, match=missing):
            BENCH.query(query, "1", "acme")


def test_a_configuration_without_access_control_does_not_plan_their_queries(native):
    native.access_rules = frozenset()
    cfg = runconfig.from_dict({"benchmark": "logistics", "queries": ["j05", "j05_mask"],
                               "targets": [{"name": "a", "source": "x", "engine": "acme"}],
                               "variants": [{"name": "open", "access_control": "none"},
                                            {"name": "rules", "access_control": "rules"}]})
    planned = [runner._planned_queries(cfg, BENCH, t, v) for t, v in cfg.configurations()]
    assert planned == [["j05"], ["j05", "j05_mask"]]
