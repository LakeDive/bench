// Tests of the load test and replay views of the MCP tools (get_run_summary, compare_configs, compare_load_runs)
// against the compiled Worker, with a fake site serving load.json files:
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/load.test.mjs
import worker from "../dist/index.js";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };
const ORIGIN = "https://bench.test";
const SECRET = "s".repeat(40);
const SITE = "https://site.test";

function level(name, { qps, p95, queued, hit, peakQueued, groupQueued }) {
  return {
    name, speed: Number(name.slice(1, 2)), multiplier: 1,
    window_from: "2026-12-13T18:22:00+00:00", window_to: "2026-12-13T18:23:00+00:00",
    summary: {
      qps, success_rate: 1, wall_ms: { p50: p95 / 4, p95, p99: p95 * 1.2 }, queued_ms: { p50: queued / 3, p95: queued },
      lag_ms: { p95: 20 }, cpu_ms_total: 90000, input_bytes_total: 5e9, cache_bytes_total: hit * 5e9, storage_bytes_total: (1 - hit) * 5e9,
      cache_hit_ratio: hit, cluster: { peak_running: 11, peak_queued: peakQueued, mean_queued: peakQueued / 2, peak_heap_frac: 0.6, cache_hit_ratio: hit },
      phases: { planning: { p50: 40, p95: 120, mean: 50 }, reading: { p50: 100, p95: 900 * (2 - hit), mean: 200 } },
      tables: Array.from({ length: 14 }, (_, i) => ({ table: `iceberg.tpch.t${i}`, queries: 100 - i, bytes: 4e9 / (i + 1), read_ms: 5000 * (2 - hit) / (i + 1), cache_hit_ratio: hit })),
      original: {
        executions: 365, ok: 365, qps: 6, wall_ms: { p50: 300, p95: 2600 }, queued_ms: { p95: 1200 }, input_bytes_total: 5e9, cache_hit_ratio: 1,
        phases: { planning: { p50: 50, p95: 140, mean: 60 } },
        tables: Array.from({ length: 14 }, (_, i) => ({ table: `iceberg.tpch.t${i}`, queries: 100 - i, bytes: 4e9 / (i + 1), cache_hit_ratio: 1 })),
      },
    },
    resource_groups: [
      { group: "global.bi", queries: 300, queued_ms: { p95: groupQueued }, wall_ms: { p95: p95 }, peak_queued: peakQueued },
      { group: "global.etl", queries: 80, queued_ms: { p95: 100 }, wall_ms: { p95: 900 }, peak_queued: 1 },
    ],
    compare: { wall_ratio: { p50: 1.1, p95: p95 / 1000 }, newly_failed: 0 },
    timeline: {
      bucket_s: 5,
      telemetry: Array.from({ length: 200 }, (_, i) => ({ t: i * 5, running: 6, queued: peakQueued, cache_hit: hit })),
      latency: Array.from({ length: 12 }, (_, i) => ({ t: i * 5, qps, p95 })),
      groups: { "global.bi": [{ t: 0, running: 3, queued: 9 }], "global.etl": [{ t: 0, running: 1, queued: 0 }] },
      group_waits: { "global.bi": [{ t: 0, queued_p95: groupQueued, n: 40 }], "global.etl": [{ t: 0, queued_p95: 100, n: 5 }] },
    },
    experience: {
      bucket_s: 5,
      by: {
        user: [{ name: "ana", queries: 300, wall_ms: { p50: p95 / 4, p90: p95 / 2, p95 }, queued_ms: { p50: queued / 3, p95: queued }, run_ms: { p50: 200, p95: 900 }, queued_share: 0.5 },
               { name: "etl", queries: 80, wall_ms: { p50: 5000, p90: 8000, p95: 9000 }, queued_ms: { p50: 0, p95: 100 }, run_ms: { p50: 5000, p95: 9000 }, cpu_share: 0.8 }],
        source: [{ name: "superset", queries: 380, wall_ms: { p50: 300, p95: 900 } }],
      },
      over_time: { user: { ana: [{ t: 0, n: 20, p50: 100, p95: p95, queued_p95: queued }] } },
      distribution: { wall_ms: [[50, p95 / 4], [95, p95]] },
    },
    experience_original: { by: { user: [{ name: "ana", queries: 300, wall_ms: { p50: 250, p95: 1000 } }, { name: "etl", queries: 80, wall_ms: { p50: 4000, p95: 8000 } }] } },
    queries: {
      slowest: [{ query_id: "q1", resource_group: "global.bi", wall_ms: p95 }, { query_id: "q2", resource_group: "global.etl", wall_ms: 900 }],
      by_resource_group: [{ name: "global.bi", queries: 300 }],
    },
  };
}
const entry = (label, attributes, opts) => ({
  label, run_id: label, config_id: "cluster/default", attributes, notes: `Alluxio cache ${attributes.cache}`,
  replay_window: { from: "2026-12-13T18:22:00+00:00", to: "2026-12-13T18:23:00+00:00" },
  levels: [level("s1-m1", opts[0]), level("s2-m1", opts[1])], cluster_profile_flat: { "catalog.iceberg.fs.cache.enabled": attributes.cache === "on" ? "true" : "false" },
});
const LOADS = {
  "/runs/on/load.json": { kind: "replay", workload_id: "w1", replay: { from: "18:22", to: "18:23", speeds: [1, 2], multipliers: [1] },
    entries: [entry("on", { cache: "on", worker_heap: "3G" }, [{ qps: 9, p95: 2000, queued: 500, hit: 1, peakQueued: 10, groupQueued: 800 }, { qps: 8.7, p95: 32500, queued: 30000, hit: 1, peakQueued: 40, groupQueued: 30000 }])] },
  "/runs/off/load.json": { kind: "replay", workload_id: "w1", replay: { from: "18:22", to: "18:23", speeds: [1, 2], multipliers: [1] },
    entries: [entry("off", { cache: "off", worker_heap: "3G" }, [{ qps: 4, p95: 28500, queued: 25000, hit: 0, peakQueued: 228, groupQueued: 26000 }, { qps: 4.1, p95: 60000, queued: 55000, hit: 0, peakQueued: 400, groupQueued: 56000 }])] },
};
// a load test of two engines: the second reports neither CPU nor data read, and restarted at u2
const users = (name, summary) => ({ name, users: Number(name.slice(1)), summary: { success_rate: 1, wall_ms: { p50: 10, p95: 20 }, ...summary },
  experience: { by: { sql_group: ["q01", "q06"].map((q) => ({ name: q, queries: 5, wall_ms: { p50: 10, p95: 20 * summary.qps } })) } } });
const why = "the engine restarted during this level: out of memory";
LOADS["/runs/engines/load.json"] = { kind: "load", workload_id: "load-1",
  load: { users: [1, 2], left_out: [{ query: "q15", configuration: "acme/default", reason: "not supported by acme" }] },
  entries: [
    { label: "trino/default", run_id: "engines", config_id: "trino/default", version: "484", levels: [users("u1", { qps: 2, between_ms: 40, cpu_ms_total: 90 }), users("u2", { qps: 3, between_ms: 41, cpu_ms_total: 99 })] },
    { label: "acme/default", run_id: "engines", config_id: "acme/default", engine: "acme", client: "in-process", version: "1.2", levels: [users("u1", { qps: 4, between_ms: 0.1 }), users("u2", { qps: 9, between_ms: 0.1, disturbed: why })] },
  ] };
LOADS["/runs/acme/load.json"] = { ...LOADS["/runs/engines/load.json"], entries: [{ ...LOADS["/runs/engines/load.json"].entries[1], run_id: "acme" }] };
// a benchmark run has no load.json; results of older versions have no time_use
const timeUse = { seconds: 9, parts: { configurations: 9 }, configurations: [], up_seconds: 9, busy_share: 0.8 };
const bench = { run_id: "bench", started_at: "2026-12-13T18:22:00Z", benchmark: { name: "tpch" }, configurations: [], queries: [] };
LOADS["/runs/bench/result.json"] = { ...bench, time_use: timeUse };
LOADS["/runs/timed/load.json"] = { ...LOADS["/runs/acme/load.json"], time_use: timeUse };
// two configurations, two queries: with plans, without, and with a second configuration that did not start
const planned = (run_id, a, b, status = "ok") => {
  const rows = (config_id, hashes, st) => hashes.map((plan_hash, i) => (
    { config_id, query: `q0${i}`, status: st, plan_hash, summary: { wall_ms: { median: 100 } }, executions: [] }));
  return { ...bench, run_id, configurations: [{ id: "a" }, { id: "b" }], queries: [...rows("a", a, "ok"), ...rows("b", b, status)] };
};
LOADS["/runs/plans/result.json"] = planned("plans", ["1", "2"], ["1", "3"]);
LOADS["/runs/noplans/result.json"] = planned("noplans", [null, null], [undefined, undefined]);
LOADS["/runs/broken/result.json"] = planned("broken", ["1", "2"], [null, null], "failed");
LOADS["/runs/old/result.json"] = { ...bench, run_id: "old" };
const fetched = [];
const realFetch = globalThis.fetch;
globalThis.fetch = async (input, init = {}) => {
  const url = String(input);
  if (url === "https://api.github.com/user") return Response.json({ login: "ana" });
  if (url.startsWith(SITE)) {
    const path = url.slice(SITE.length);
    fetched.push(path);
    return LOADS[path] ? Response.json(LOADS[path]) : new Response("not found", { status: 404 });
  }
  return realFetch(input, init);
};
const env = { GITHUB_REPO: "LakeDive/bench", BENCH_SITE_URL: SITE, TOKEN_SECRET: SECRET };
function seal(obj) {
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", createHash("sha256").update(SECRET).digest(), iv);
  const ct = Buffer.concat([c.update(JSON.stringify(obj)), c.final(), c.getAuthTag()]);
  return Buffer.concat([iv, ct]).toString("base64url");
}
const token = seal({ typ: "mcp_token", v: 2, gh_token: "gho-1", aud: `${ORIGIN}/mcp`, exp: Date.now() + 3600_000 });
async function tool(name, args) {
  const res = await worker.fetch(new Request(`${ORIGIN}/mcp`, {
    method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }),
  }), env);
  const body = await res.json();
  const r = body.result || {};
  const text = r.content?.[0]?.text || "";
  return { error: r.isError === true, text, data: r.isError ? null : JSON.parse(text) };
}

const list = await (await worker.fetch(new Request(`${ORIGIN}/mcp`, { method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) }), env)).json();
const tools = Object.fromEntries(list.result.tools.map((t) => [t.name, t]));
check("tools/list has compare_load_runs", Boolean(tools.compare_load_runs));
check("sections offer queries", tools.get_run_summary.inputSchema.properties.sections.items.enum.includes("queries"));

// --- one run: load.json first, attributes, window, sections ---
fetched.length = 0;
const one = await tool("get_run_summary", { run_id: "on" });
check("get_run_summary reads load.json, not result.json", !one.error && fetched.includes("/runs/on/load.json") && !fetched.some((p) => p.endsWith("result.json")));
const [timed, old] = [await tool("get_run_summary", { run_id: "bench" }), await tool("get_run_summary", { run_id: "old" })];
check("get_run_summary has time_use", timed.data?.time_use?.busy_share === 0.8 && old.data && !("time_use" in old.data));
check("get_run_summary has time_use of a load run", (await tool("get_run_summary", { run_id: "timed" })).data.time_use.busy_share === 0.8 && !("time_use" in one.data));
const e = one.data.entries[0];
check("attributes, notes and replay window", e.attributes.cache === "on" && e.notes === "Alluxio cache on" && e.replay_window.from.startsWith("2026-12-13T18:22"));
check("level window and speed", e.levels[1].speed === 2 && e.levels[0].window_to.startsWith("2026-12-13T18:23"));
check("default sections leave out timeline and queries", !("timeline" in e.levels[0]) && !("queries" in e.levels[0]));
const deep = await tool("get_run_summary", { run_id: "on", level: "s1-m1", sections: ["timeline", "queries"], points: 20 });
const lv = deep.data.entries[0].levels;
check("level filter", lv.length === 1 && lv[0].name === "s1-m1");
check("timeline downsampled to the points asked", lv[0].timeline.telemetry.length <= 20 && lv[0].timeline.telemetry.length >= 10);
check("timeline has queued time per resource group", lv[0].timeline.group_waits["global.bi"][0].queued_p95 === 800);
check("queries drill-down", lv[0].queries.slowest.length === 2);
const rg = await tool("get_run_summary", { run_id: "on", sections: ["resource_groups", "timeline", "queries"], resource_group: "global.etl" });
const rl = rg.data.entries[0].levels[0];
check("resource_group filter", rl.resource_groups.length === 1 && Object.keys(rl.timeline.group_waits).join() === "global.etl" && rl.queries.slowest.every((q) => q.resource_group === "global.etl"));

// --- compare_load_runs ---
const cmp = await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "off" }] });
check("compare: same workload", !cmp.error && cmp.data.same_workload === true);
const cache = cmp.data.attributes_diff.find((a) => a.key === "cache");
check("attributes_diff: differing key first, side by side", cmp.data.attributes_diff[0].key === "cache" && cache.differs && cache.values["run on on"] === "on" && cache.values["run off off"] === "off");
check("attributes_diff: same key not differing", cmp.data.attributes_diff.find((a) => a.key === "worker_heap").differs === false);
check("profile_diff names the cache setting", cmp.data.profile_diff.some((p) => p.key === "catalog.iceberg.fs.cache.enabled"));
const other = cmp.data.comparison.others[0];
const s1 = other.levels.find((l) => l.level === "s1-m1").metrics;
check("comparison: qps change and worse", s1.qps.baseline === 9 && s1.qps.value === 4 && s1.qps.better === false && Math.abs(s1.qps.change + 0.5556) < 0.001);
check("comparison: cache hit ratio drop", s1.cache_hit_ratio.baseline === 1 && s1.cache_hit_ratio.value === 0 && s1.cache_hit_ratio.better === false);
const bi = other.levels[0].resource_groups.find((g) => g.group === "global.bi");
check("comparison per resource group", bi.queued_p95_ms.baseline === 800 && bi.queued_p95_ms.value === 26000 && bi.queued_p95_ms.better === false);
check("highlights sorted by size", other.highlights.length > 3 && Math.abs(other.highlights[0].change) >= Math.abs(other.highlights[other.highlights.length - 1].change));
check("default compare sections: no timelines", !("timeline" in cmp.data.entries[0].levels[0]));
const overlay = await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "off" }], sections: ["timeline"], level: "s2-m1" });
check("timeline overlay of both runs", overlay.data.entries.length === 2 && overlay.data.entries.every((x) => x.levels.length === 1 && x.levels[0].timeline.latency.length > 0));
check("compare: one run refused", (await tool("compare_load_runs", { runs: [{ run_id: "on" }] })).error);
check("compare: the same run twice refused", (await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "on" }] })).error);
check("compare: bad run id refused", (await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "../x" }] })).error);
check("compare: missing run is an error", (await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "gone" }] })).error);

// --- compare_configs routes load runs to the same view, from load.json ---
fetched.length = 0;
const cc = await tool("compare_configs", { run_a: "on", run_b: "off" });
check("compare_configs on replays: comparison from load.json", !cc.error && cc.data.comparison.others.length === 1 && !fetched.some((p) => p.endsWith("result.json")));

// --- plan changes are unknown without plans ---
for (const [run, count, each] of [["plans", 1, [false, true]], ["noplans", null, [null, null]], ["broken", 0, [null, null]]]) {
  const s = await tool("get_run_summary", { run_id: run, include_queries: true });
  check(`${run}: plan changes of a run`, s.data?.configurations.find((c) => c.id === "b").plan_changes === count);
  const d = await tool("compare_configs", { run_a: run, config_a: "a", run_b: run, config_b: "b" });
  check(`${run}: plan changes of a comparison`, d.data?.plan_changes === count && JSON.stringify(d.data.queries.map((q) => q.plan_changed)) === JSON.stringify(each));
}
const half = await tool("compare_configs", { run_a: "plans", config_a: "a", run_b: "noplans", config_b: "b" });
check("one run without plans", half.data?.plan_changes === null);

// --- tables, phases and the original window ---
const t1 = one.data.entries[0].levels[0].summary;
check("summary carries the top 10 tables and the phases", t1.tables.length === 10 && t1.tables[0].table === "iceberg.tpch.t0" && t1.phases.planning.p95 === 120 && t1.original.tables.length === 10);
check("sections offer tables", tools.get_run_summary.inputSchema.properties.sections.items.enum.includes("tables"));
const tb = await tool("get_run_summary", { run_id: "on", sections: ["tables"] });
const tl = tb.data.entries[0].levels[0];
check("tables section: every table of the run and of the original window", tl.tables.run.length === 14 && tl.tables.original.length === 14 && !("summary" in tl));
const wo = one.data.comparison_with_original;
check("one replay: compared with the original window by default", wo && wo.baseline === "original" && wo.others.length === 1);
const wol = wo.others[0].levels.find((l) => l.level === "s1-m1");
check("against the original: latency and phases", wol.metrics.wall_p95_ms.baseline === 2600 && wol.metrics.wall_p95_ms.value === 2000 && wol.metrics.wall_p95_ms.better === true && wol.metrics.planning_p95_ms.baseline === 140);
check("against the original: no cluster metrics", !("peak_queued" in wol.metrics) || wol.metrics.peak_queued.baseline === null);
check("against the original: per table", wol.tables[0].table === "iceberg.tpch.t0" && wol.tables[0].bytes.change === 0 && wol.tables[0].read_ms.baseline === null);
const tc = cmp.data.comparison.others[0].levels[0].tables.find((t) => t.table === "iceberg.tpch.t0");
check("compare runs: per table read time and cache", tc.read_ms.value > tc.read_ms.baseline && tc.read_ms.better === false && tc.cache_hit_ratio.better === false);
check("compare runs: phases", cmp.data.comparison.others[0].levels[0].metrics.planning_p95_ms.baseline === 120);
const cwo = cmp.data.comparison_with_original;
check("compare runs of one window: each against the original", cwo.baseline === "original" && cwo.others.length === 2 && cwo.others[1].levels[0].metrics.wall_p95_ms.value === 28500);
// --- experience: per user / source / resource group / SQL group ---
check("sections offer experience", tools.get_run_summary.inputSchema.properties.sections.items.enum.includes("experience"));
check("default sections leave out experience", !("experience" in e.levels[0]));
const ex = (await tool("get_run_summary", { run_id: "on", sections: ["experience"], level: "s1-m1" })).data.entries[0].levels[0];
check("experience section: per user, over time, distribution and the original", ex.experience.by.user[0].name === "ana" && ex.experience.over_time.user.ana.length === 1 && ex.experience.distribution.wall_ms.length === 2 && ex.experience_original.by.user.length === 2);
const xc = cmp.data.experience_comparison;
const xana = xc.levels.find((l) => l.level === "s1-m1").by.user.find((r) => r.name === "ana");
check("experience_comparison: original first, then every run", xc.first === "original" && Object.keys(xana.runs).join() === "original,run on on,run off off");
check("experience_comparison: values and change against the first", xana.runs["run off off"].wall_ms.p95 === 28500 && xana.runs["run off off"].wall_ms.p90 === 14250 && xana.runs["run off off"].vs_first.wall_p95 === 27.5);
check("experience_comparison: a dimension with one name is left out", !("source" in xc.levels[0].by));
check("experience_comparison: level filter", (await tool("compare_load_runs", { runs: [{ run_id: "on" }, { run_id: "off" }], level: "s2-m1" })).data.experience_comparison.levels.length === 1);
check("downloads include tables.csv", one.data.downloads.tables.endsWith("/runs/on/tables.csv"));

// --- load tests of other engines ---
const two = (await tool("get_run_summary", { run_id: "engines" })).data;
check("engines: name, version and what was left out", two.entries.map((x) => `${x.engine} ${x.version}`).join() === "trino 484,acme 1.2" && two.entries[1].client === "in-process" && two.load.left_out[0].query === "q15");
check("engines: what an engine does not report stays absent", !("cpu_ms_total" in two.entries[1].levels[0].summary));
check("engines: a run without the name of its engine is Trino's", one.data.entries[0].engine === "trino");
const mixed = (await tool("compare_load_runs", { runs: [{ run_id: "engines" }, { run_id: "acme" }] })).data;
const [u1, u2] = mixed.comparison.others.find((o) => o.run_id === "acme").levels;
check("engines: the note names the wait between queries of both", u1.note.includes("run engines trino/default 40 ms, run acme acme/default 0.1 ms"));
check("engines: compared, but not CPU that only one reports", u1.metrics.qps.change === 1 && u1.metrics.between_ms.better === undefined && u1.metrics.cpu_ms_total.value === null && !("change" in u1.metrics.cpu_ms_total));
check("a disturbed level has values only", u2.not_comparable === why && u2.metrics.qps.value === 9 && !("change" in u2.metrics.qps));
check("a disturbed level has no highlights", mixed.comparison.others.every((o) => o.highlights.length > 0 && o.highlights.every((h) => h.level === "u1")));
const names = mixed.experience_comparison.levels.map((l) => l.by.sql_group[0].runs["run acme acme/default"]);
check("a disturbed level: no change per query either", "vs_first" in names[0] && !("vs_first" in names[1]));
check("one engine: no note and nothing incomparable", other.levels.every((l) => !("note" in l) && !("not_comparable" in l)));
