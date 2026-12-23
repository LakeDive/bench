"""The live view of a replay level, run attributes, the file system cache metrics, and the comparison of runs."""

import json

from ldbench import attributes, live, progress, telemetry
from ldbench.report import loadreport


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Sampler:
    def __init__(self):
        self.samples = []


def sample(ts, **kw):
    return {"ts": ts, "running": 4, "queued": 9, "blocked": 0, "nodes": 2, "cpu_load": 0.4, "cpu_load_max": 0.6,
            "heap_used_max_frac": 0.5, "pool_reserved_max_frac": 0.1, "cluster_total_memory_bytes": 1e8,
            "running_splits": 40, "groups": {"global.bi": [3, 8], "global.etl": [1, 1]}, **kw}


def test_live_stats_snapshot_counts_progress_and_cluster(tmp_path):
    clock = Clock()
    prog = progress.Progress(tmp_path / "progress.json", clock=clock)
    prog.plan(total=10, rounds=1, configurations=1)
    sampler = Sampler()
    sampler.samples.append(sample(clock.t, cache_read_bytes_total=1000.0, external_read_bytes_total=0.0))
    stats = live.LiveStats(sampler=sampler, clock=clock, progress=prog)
    stats.level("s1-m1", 10, index=1, levels=2, speed=1.5, multiplier=1, round=1,
                window_from="2026-12-13T18:22:00+00:00", window_to="2026-12-13T18:23:00+00:00", expected_s=60)
    for i in range(6):
        stats.started()
        clock.t += 2
        ev = {"level": "s1-m1", "status": "ok" if i < 5 else "error", "wall_ms": 1000 + 100 * i, "queued_ms": 200 * i,
              "cpu_ms": 50, "input_bytes": 1000, "input_rows": 10, "cache_bytes": 750, "storage_bytes": 250,
              "resource_group": "global.bi", "lag_ms": 3}
        stats.finished(ev)
    sampler.samples.append(sample(clock.t, cache_read_bytes_total=4000.0, external_read_bytes_total=1000.0))
    snap = stats.snapshot()
    assert snap["level"] == "s1-m1" and snap["speed"] == 1.5 and "expected_s" not in snap
    assert (snap["planned"], snap["started"], snap["finished"], snap["in_flight"]) == (10, 6, 6, 0)
    assert snap["status"] == {"ok": 5, "error": 1}
    assert snap["qps"] == 0.5   # 6 queries in the 12 s since the level started
    assert snap["input_bytes"] == 6000 and snap["cache_hit_ratio"] == 0.75
    assert snap["cluster"]["queued"] == 9 and snap["cluster"]["cache_hit_ratio"] == 0.75
    assert snap["cluster"]["cache_read_bytes"] == 3000.0
    bi = next(g for g in snap["groups"] if g["name"] == "global.bi")
    assert (bi["running"], bi["queued"], bi["finished"], bi["failed"]) == (3, 8, 6, 1)
    assert bi["wait_p95_ms"] > bi["wait_avg_ms"] > 0
    assert len(snap["series"]["t"]) == len(snap["series"]["qps"]) >= 1
    # every finished query advanced the run's progress
    clock.t += 10   # the file is written at most every few seconds
    prog.live(snap)
    data = json.loads((tmp_path / "progress.json").read_text())
    assert data["done"] == 6 and data["live"]["level"] == "s1-m1"


def test_live_stats_without_progress_counts_nothing_else(tmp_path):
    stats = live.LiveStats(clock=Clock())
    stats.level("u4", 0, users=4)
    stats.started()
    stats.finished({"level": "u4", "status": "ok", "wall_ms": 10})
    snap = stats.snapshot()
    assert snap["users"] == 4 and snap["finished"] == 1 and "cluster" not in snap


def test_sanitize_live_keeps_only_known_numbers_and_names():
    raw = {"level": "s1-m1", "speed": 2, "window_from": "2026-12-13T18:22:00+00:00", "window_to": "<script>",
           "planned": 5, "finished": float("nan"), "qps": 1.5, "cache_hit_ratio": 7, "evil": "x",
           "status": {"ok": 3, "pwned": 1}, "cluster": {"queued": 4, "heap_frac": 0.5, "cmd": "rm"},
           "groups": [{"name": "global.bi", "queued": 2}, {"name": "<img>", "queued": 1}],
           "series": {"bucket_seconds": 5, "t": [0, 5], "qps": [1, 2], "extra": [1]}}
    lv = progress.sanitize_live(raw)
    assert lv["level"] == "s1-m1" and lv["speed"] == 2 and lv["window_from"].startswith("2026-12-13")
    assert "window_to" not in lv and "finished" not in lv and "cache_hit_ratio" not in lv and "evil" not in lv
    assert lv["status"] == {"ok": 3} and lv["cluster"] == {"queued": 4, "heap_frac": 0.5}
    assert [g["name"] for g in lv["groups"]] == ["global.bi"]
    assert "extra" not in lv["series"] and lv["series"]["qps"] == [1, 2]
    assert progress.sanitize({"phase": "measuring", "live": raw})["live"]["level"] == "s1-m1"


def test_live_markdown_on_the_comment():
    lv = progress.sanitize_live({"level": "s2-m1", "speed": 2, "multiplier": 1, "planned": 546, "finished": 100,
                                 "in_flight": 6, "qps": 7.3, "qps_avg": 6.9, "wall_p95_ms": 2100,
                                 "cluster": {"running": 6, "queued": 30},
                                 "groups": [{"name": "global.bi", "running": 3, "queued": 20, "wait_p95_ms": 9000}]})
    md = "\n".join(progress.live_markdown(lv))
    assert "s2-m1" in md and "speed 2x" in md and "100 of 546 finished" in md and "global.bi" in md
    assert "pwned" not in md


def test_attributes_from_labels_side_by_side():
    plain, attrs = attributes.split(["rg-v2", "cache=on", "worker_memory=16GB", "bad label", "cache=off"])
    assert plain == ["rg-v2"] and attrs == {"cache": "off", "worker_memory": "16GB"}
    ann = attributes.annotate({"labels": ["x", "cache=on"], "attributes": {"jvm": "warm"}, "notes": "n"})
    assert ann == {"labels": ["x"], "attributes": {"jvm": "warm", "cache": "on"}, "notes": "n"}
    assert attributes.of({"labels": ["k=v"], "attributes": {"a": "b"}}) == {"a": "b", "k": "v"}
    assert attributes.valid("cache=on") and attributes.valid("rg-v2") and not attributes.valid("a b")
    rows = attributes.diff({"on": {"cache": "on", "heap": "3G"}, "off": {"cache": "off", "heap": "3G"}})
    assert [r["key"] for r in rows] == ["cache", "heap"] and rows[0]["differs"] and not rows[1]["differs"]


def test_cache_window_and_ratio():
    ss = [sample(0, cache_read_bytes_total=100.0, external_read_bytes_total=100.0),
          sample(10, cache_read_bytes_total=400.0, external_read_bytes_total=200.0)]
    w = telemetry.window(ss)
    assert (w["cache_read_bytes"], w["external_read_bytes"], w["cache_hit_ratio"]) == (300.0, 100.0, 0.75)
    assert telemetry.cache_hit_ratio(None, 5) is None and telemetry.cache_hit_ratio(0, 0) is None
    assert "cache_hit_ratio" not in telemetry.window([sample(0), sample(10)])   # no cache: nothing, not zero


def _level(name, qps, p95, queued_p95, hit, group_queued):
    return {"name": name, "summary": {"qps": qps, "success_rate": 1.0, "wall_ms": {"p50": p95 / 3, "p95": p95},
                                      "queued_ms": {"p95": queued_p95}, "cache_hit_ratio": hit,
                                      "cluster": {"peak_queued": queued_p95 / 100}},
            "resource_groups": [{"group": "global.bi", "queries": 50, "queued_ms": {"p95": group_queued}}]}


def test_compare_entries_says_what_changed():
    on = {"label": "cache=on", "run_id": "r1", "config_id": "c", "attributes": {"cache": "on"},
          "levels": [_level("s1-m1", 9.0, 1800, 1100, 1.0, 650)]}
    off = {"label": "cache=off", "run_id": "r2", "config_id": "c", "attributes": {"cache": "off"},
           "levels": [_level("s1-m1", 5.4, 41000, 40000, None, 39000), _level("s9-m1", 1, 1, 1, 1, 1)]}
    c = loadreport.compare_entries([on, off])
    assert c["baseline"] == "cache=on"
    o = c["others"][0]
    assert o["attributes"] == {"cache": "off"} and [lv["level"] for lv in o["levels"]] == ["s1-m1"]
    m = o["levels"][0]["metrics"]
    assert m["qps"]["better"] is False and round(m["qps"]["change"], 2) == -0.4
    assert m["wall_p95_ms"]["better"] is False and m["cache_hit_ratio"]["value"] is None
    g = o["levels"][0]["resource_groups"][0]
    assert g["group"] == "global.bi" and g["queued_p95_ms"]["better"] is False
    top = o["highlights"]
    assert top[0]["metric"] == "queued_p95_ms" and all(abs(h["change"]) >= 0.1 for h in top)
    assert abs(top[0]["change"]) >= abs(top[-1]["change"])


class FakeSession:
    """Trino after a restart: only the groups that ran a query are exported to JMX."""

    def __init__(self, beans):
        self.beans = beans

    def execute(self, sql):
        class R:
            pass

        r = R()
        if "information_schema.tables" in sql:
            r.columns, r.rows = ["table_name"], [(b,) for b in self.beans]
        elif "system.runtime.queries" in sql:
            r.columns, r.rows = ["g", "state", "n"], [("global.bi", "RUNNING", 2), ("global.etl", "QUEUED", 5)]
        elif sql.startswith("SELECT * FROM") and "internalresourcegroup" in sql:
            r.columns, r.rows = ["hardconcurrencylimit", "maxqueuedqueries", "runningqueries"], [(3, 100, 3)]
        elif "UNION ALL" in sql or "internalresourcegroup" in sql:
            r.columns, r.rows = ["g", "runningqueries", "queuedqueries"], [("global.bi", 3, 7)]
        else:
            r.columns, r.rows = [], []
        return r


def test_sampler_counts_resource_groups_created_after_it_started():
    bi = "trino.execution.resourcegroups:name=global.bi,type=internalresourcegroup"
    etl = "trino.execution.resourcegroups:name=global.etl,type=internalresourcegroup"
    s = telemetry.Sampler(running=None)
    s._session = FakeSession([bi])
    s._discover()
    assert s.tables["groups"] == [bi]
    # global.etl has no JMX bean yet: its queries still count, from the query list
    first = s.sample()
    groups = first["groups"]
    assert groups["global.bi"] == [3, 7] and groups["global.etl"] == [0, 5]
    # its limits are read once, the first time the group is seen, and only the configured ones
    assert first["group_limits"] == {"global.bi": {"hardConcurrencyLimit": 3, "maxQueued": 100}}
    assert "group_limits" not in s.sample()
    # once Trino exports it, the next look adds it without dropping the known groups
    s._session.beans = [etl, bi]
    s._rediscover_groups()
    assert s.tables["groups"] == [bi, etl]
    assert list(s.sample()["group_limits"]) == ["global.etl"]
    # the report takes limits the sampler read when the cluster profile has none
    lim = loadreport.group_limits({"telemetry": [{"group_limits": {"global.bi": {"hardConcurrencyLimit": 3}}}]})
    assert lim == {"global.bi": {"hardConcurrencyLimit": 3}}


def test_experience_per_user_percentiles_series_and_original():
    from ldbench.report import loadreport

    t0 = 1_800_000_000.0
    evs = []
    for i in range(20):   # a light user: fast queries that waited behind the heavy one in the second half
        q = 0.0 if i < 10 else 3000.0
        evs.append({"level": "s1-m1", "user": "ana", "source": "superset", "group": "g1", "resource_group": "global.bi",
                    "status": "ok", "sched": t0 + i * 10, "start": t0 + i * 10, "end": t0 + i * 10 + 1,
                    "wall_ms": 500.0 + q, "queued_ms": q, "cpu_ms": 100.0, "peak_mem": 1e6,
                    "orig_state": "FINISHED", "orig_wall_ms": 500.0, "orig_queued_ms": 0.0, "orig_resource_group": "global.bi"})
    for i in range(5):
        evs.append({"level": "s1-m1", "user": "etl", "source": "airflow", "group": "g2", "resource_group": "global.etl",
                    "status": "ok" if i else "error", "sched": t0 + 100, "start": t0 + 100, "end": t0 + 130,
                    "wall_ms": 30000.0, "queued_ms": 10.0, "cpu_ms": 9000.0, "peak_mem": 5e8,
                    "orig_state": "FINISHED", "orig_wall_ms": 20000.0, "orig_queued_ms": 0.0, "orig_resource_group": "global.etl"})
    e = {"events": evs}
    lv = {"name": "s1-m1", "start": t0, "end": t0 + 200}
    x = loadreport.experience(e, lv)
    ana = next(r for r in x["by"]["user"] if r["name"] == "ana")
    assert ana["queries"] == 20 and ana["wall_ms"]["p50"] == 2000.0 and ana["queued_ms"]["p95"] == 3000.0
    assert ana["run_ms"]["p95"] == 500.0 and 0.4 < ana["queued_share"] < 0.9
    assert ana["slowdown_vs_original"]["p95"] == 7.0
    etl = next(r for r in x["by"]["user"] if r["name"] == "etl")
    assert etl["failed"] == 1 and etl["cpu_share"] > 0.9 and etl["peak_mem"]["p95"] == 5e8
    assert [r["name"] for r in x["by"]["source"]] == ["superset", "airflow"]
    pts = x["over_time"]["user"]["ana"]
    assert pts[0]["p95"] == 500.0 and pts[-1]["queued_p95"] == 3000.0   # the queue grew in the second half
    assert dict(x["distribution"]["wall_ms"])[50] == 3500.0 or dict(x["distribution"]["wall_ms"])[50] > 500
    orig = loadreport.experience(e, lv, orig=True)
    oana = next(r for r in orig["by"]["user"] if r["name"] == "ana")
    assert oana["wall_ms"]["p95"] == 500.0 and "slowdown_vs_original" not in oana
    assert {r["name"] for r in orig["by"]["resource_group"]} == {"global.bi", "global.etl"}


def test_live_markdown_takes_the_cache_numbers_from_one_place():
    cluster = {"cache_hit_ratio": 0.9, "cache_read_bytes": 9000, "external_read_bytes": 1000}
    md = "\n".join(progress.live_markdown({"level": "l", "storage_bytes": 5000, "cluster": cluster}))
    assert "9.0 kB cached, 1.0 kB from storage" in md, md
    md = "\n".join(progress.live_markdown({"level": "l", "cache_hit_ratio": 0.0, "cache_bytes": 0, "storage_bytes": 5000,
                                           "cluster": cluster}))
    assert "0 B cached, 5.0 kB from storage" in md, md
