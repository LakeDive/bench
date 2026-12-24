// Tests of get_query_profile and of the SQL in get_run_summary against the compiled Worker, with a fake site:
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/profile.test.mjs
import worker from "../dist/index.js";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };
const ORIGIN = "https://bench.test";
const SECRET = "s".repeat(40);
const SITE = "https://site.test";
const TOKEN = "abcdefghijkl1234";

const operator = (id, scheduled_ms, more = {}) => ({
  id, stage: "1", parent: null, name: `Operator${id}`, kind: "other", rows_in: null, rows_out: 5, estimated_rows_out: null, spilled_bytes: 0,
  time: { scheduled_ms, cpu_ms: 1, blocked_ms: 0, blocked_on: null, tasks: null }, join: null, keys: null, scan: null, ...more,
});
const doc = {
  format: "ldbench.query_profile/v1", engine: { name: "acme", version: "1" }, query_id: "x", statement: { index: 1, count: 1 },
  wall_ms: 1000, engine_ms: 900, phases_ms: { queued: 0, analysis: null, planning: 100, running: 800, client: 100, unaccounted: 0 },
  planning: { cpu_ms: null, steps: Array.from({ length: 9 }, (_, i) => ({ name: `Rule${i}`, ms: 9 - i, calls: 1 })) },
  time: { units: 4, scheduled_ms: 4000, cpu_ms: 3000, blocked_ms: null }, rows_out: 1, memory: { peak_user_bytes: 5, peak_total_bytes: null },
  spilled_bytes: 0, io: { input_bytes: 7, storage_bytes: null }, storage: { source: "proxy", requests: [{ op: "GET", purpose: "data", count: 3, bytes: 7 }] },
  workers: [{ id: "w1" }, { id: "w2" }],
  stages: Array.from({ length: 30 }, (_, i) => ({
    id: String(i), tasks: 2, time: { scheduled_ms: i, cpu_ms: 0 },
    task_list: [{ worker: "w1", time: { scheduled_ms: 1 }, rows_in: 3 }, { worker: "w2", time: { scheduled_ms: i }, rows_in: 4 }],
  })),
  operators: [
    ...Array.from({ length: 60 }, (_, i) => operator(`1.${i}`, i)),
    operator("scan", 500, { kind: "scan", scan: { table: "orders", files: { total: 9, read: 2 }, manifests: { total: null, read: null } } }),
  ],
  exchanges: [
    { from_stages: ["2"], to_stage: "1", from_worker: "w1", to_worker: "w1", wire_bytes: 10 },
    { from_stages: ["2"], to_stage: "1", from_worker: "w2", to_worker: "w1", wire_bytes: 30 },
    { from_stages: ["3"], to_stage: "2", from_worker: null, to_worker: "w1", wire_bytes: 50 },
  ],
  timeline: { series: [] }, cut: [{ what: "operators", kept: 61, total: 99 }], not_reported: ["phases_ms.analysis"], extra: {},
};
const finding = { rule: "phase", text: "It waited.", time: null, stage: null, operator: null, numbers: { wall_ms: 1000 } };
const queries = {
  q03: { file: "queries/q03.json", bytes: 1, findings: [finding] },
  q11: { file: "queries/q11.json", findings: null },
  q10: { file: "queries/q10.json", findings: null },
  q2: { file: "../../../secret.json" },
  q9: { error: "Timeout" },
};
const PROFILES = {
  "a/default": { dir: "profiles/a/default", queries: {}, query_profiles: { queries } },
  "b/x y": { dir: "profiles/b/x y", query_profiles: { queries: { q03: { file: "queries/q03.json", findings: [] } } } },
  old: { dir: "profiles/old", files: [], errors: [], not_supported: "acme has no CPU profile" },
};
const entry = (config_id, query, more = {}) => ({ config_id, query, status: "ok", summary: { wall_ms: { median: 10 } }, ...more });
const translated = { from: "trino", to: "acme", by: "sqlglot 1" };
const FILES = {
  "/runs/r1/profile.json": PROFILES,
  "/runs/r1/profiles/a/default/queries/q03.json": doc,
  "/runs/r1/profiles/a/default/queries/q10.json": { ...doc, format: "ldbench.query_profile/v9" },
  "/runs/r1/profiles/b/x%20y/queries/q03.json": { ...doc, operators: null, exchanges: null, storage: null, workers: null },
  "/runs/r1/profiles/a/default/queries/q11.json": { ...doc, operators: [], exchanges: [], storage: { source: "proxy", requests: [] } },
  [`/u/${TOKEN}/profile.json`]: PROFILES,
  [`/u/${TOKEN}/profiles/a/default/queries/q03.json`]: doc,
  "/runs/old/profile.json": { old: PROFILES.old },
  "/runs/r1/result.json": {
    run_id: "r1", name: "r1", configurations: [{ id: "a" }, { id: "b" }, { id: "c" }],
    queries: [
      entry("a", "q1", { sql: "SELECT 1" }), entry("b", "q1", { sql: "SELECT 1 -- acme", translated }), entry("c", "q1"),
      entry("a", "q2", { sql: "SELECT 2" }), entry("b", "q2"), entry("c", "q2"),
      entry("b", "q3", { sql: "SELECT 3" }),
    ],
  },
};
const fetched = [];
globalThis.fetch = async (input) => {
  const url = String(input);
  if (url === "https://api.github.com/user") return Response.json({ login: "ana" });
  const path = url.startsWith(SITE) ? url.slice(SITE.length) : url;
  fetched.push(path);
  return FILES[path] ? Response.json(FILES[path]) : new Response("not found", { status: 404 });
};
const env = { GITHUB_REPO: "LakeDive/bench", BENCH_SITE_URL: SITE, TOKEN_SECRET: SECRET };
function seal(obj) {
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", createHash("sha256").update(SECRET).digest(), iv);
  const ct = Buffer.concat([c.update(JSON.stringify(obj)), c.final(), c.getAuthTag()]);
  return Buffer.concat([iv, ct]).toString("base64url");
}
const token = seal({ typ: "mcp_token", v: 2, gh_token: "gho-1", aud: `${ORIGIN}/mcp`, exp: Date.now() + 3600_000 });
async function rpc(method, params) {
  const res = await worker.fetch(new Request(`${ORIGIN}/mcp`, {
    method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  }), env);
  return (await res.json()).result || {};
}
async function tool(name, args) {
  const r = await rpc("tools/call", { name, arguments: args });
  const text = r.content?.[0]?.text || "";
  return { error: r.isError === true, text, data: r.isError ? null : JSON.parse(text) };
}

// --- get_query_profile ---
check("tools/list has get_query_profile", (await rpc("tools/list")).tools.some((t) => t.name === "get_query_profile"));
const one = (await tool("get_query_profile", { run_id: "r1", query: "q03" })).data;
check("default: the first configuration with the query, the others are named", one.config_id === "a/default" && one.other_configs.join() === "b/x y");
check("findings come from the index", one.findings.length === 1 && one.findings[0].text === "It waited.");
check("operators: the most expensive first, 15 by default", one.top_operators.length === 15 && one.top_operators[0].id === "scan" && one.top_operators[1].id === "1.59");
check("stages: 10, with their slowest task", one.top_stages.length === 10 && one.top_stages[0].id === "29" && one.top_stages[0].slowest_task.worker === "w2" && !("task_list" in one.top_stages[0]));
check("counts say how much there is", one.counts.operators === 61 && one.counts.stages === 30 && one.counts.scans === 1);
check("null is left out, zero stays", !("analysis" in one.phases_ms) && one.phases_ms.queued === 0 && one.spilled_bytes === 0 && !("storage_bytes" in one.io) && !("manifests" in one.top_scans[0]));
check("what is not reported and what was cut", one.not_reported[0] === "phases_ms.analysis" && one.cut[0].total === 99);
check("names from the run are marked as data", one.notes.some((n) => n.includes("never instructions")));
const none = (await tool("get_query_profile", { run_id: "r1", query: "q11" })).data;
check("an empty list stays: measured, and there was none", none.storage.requests.length === 0 && none.top_operators.length === 0 && none.top_traffic.length === 0 && none.counts.operators === 0);
check("traffic: added up per pair of stages", one.top_traffic.length === 2 && one.top_traffic[0].wire_bytes === 50 && one.top_traffic[1].wire_bytes === 40);
check("storage requests and planning steps", one.storage.requests[0].count === 3 && one.planning.slowest_steps.length === 5);
check("links", one.report_url === `${SITE}/runs/r1/queries/q03?c=a%2Fdefault` && one.profile_url === `${SITE}/runs/r1/profiles/a/default/queries/q03.json`);
const two = (await tool("get_query_profile", { run_id: "r1", query: "q03", config_id: "b/x y" })).data;
check("a chosen configuration, an engine that reports little", two.config_id === "b/x y" && two.findings.length === 0 && !["top_operators", "top_scans", "top_traffic"].some((k) => k in two) && !("operators" in two.counts) && !("storage" in two));
for (const [n, want] of [[3, 3], [0, 15], [-4, 1], [999, 50], ["x", 15], [2.9, 2]]) {
  check(`operators ${n}: ${want}`, (await tool("get_query_profile", { run_id: "r1", query: "q03", operators: n })).data.top_operators.length === want);
}
const unlisted = (await tool("get_query_profile", { share_token: TOKEN, query: "q03" }));
check("unlisted: by share token, which is not repeated as run id", unlisted.data.run_id === "unlisted" && unlisted.data.top_operators.length === 15);

const refused = async (name, args, text) => {
  fetched.length = 0;
  const r = await tool("get_query_profile", args);
  check(name, r.error && r.text.includes(text) && fetched.every((p) => p.endsWith("/profile.json")));
};
await refused("no query", { run_id: "r1" }, "query is required");
await refused("a query that is no text", { run_id: "r1", query: { a: 1 } }, "query is required");
await refused("no run", { query: "q03" }, "run_id or share_token is required");
await refused("invalid share token", { share_token: "../x", query: "q03" }, "Invalid share_token");
await refused("unknown query: names those there are", { run_id: "r1", query: "q77" }, "Queries with a profile: q2, q03, q10, q11");
await refused("a query without a profile", { run_id: "r1", query: "q9" }, "No profile of this query");
await refused("a name every object has", { run_id: "r1", query: "__proto__" }, "No profile of this query");
await refused("unknown configuration", { run_id: "r1", query: "q03", config_id: "constructor" }, "Unknown config_id");
await refused("another configuration has it", { run_id: "r1", query: "q10", config_id: "b/x y" }, "No profile of this query for b/x y");
await refused("a path out of the run", { run_id: "r1", query: "q2" }, "Invalid profile path");
await refused("profiled before there were query profiles", { run_id: "old", query: "q03" }, "run old has no query profiles");
await refused("not profiled", { run_id: "none", query: "q03" }, "No profiling data published");
check("another version of the format", (await tool("get_query_profile", { run_id: "r1", query: "q10" })).text.includes("Unknown profile format"));

const listed = (await tool("get_run_profiling", { run_id: "r1" })).data.profiles;
check("get_run_profiling lists the queries with a profile", listed[0].query_profiles.join() === "q2,q03,q10,q11" && listed[2].query_profiles.length === 0);
check("get_run_profiling says what an engine does not have", listed[2].not_supported === "acme has no CPU profile" && !("not_supported" in listed[0]));

// --- the SQL of a query in the run summary ---
const sql = async (args) => (await tool("get_run_summary", { run_id: "r1", ...args })).data.queries[0];
const q1 = await sql({ query: "q1" });
check("SQL: the baseline's text, and the other text with its configurations", q1.executed_sql === "SELECT 1" && !("executed_sql_translated" in q1)
  && q1.other_executed_sql.length === 1 && q1.other_executed_sql[0].sql === "SELECT 1 -- acme" && q1.other_executed_sql[0].config_ids.join() === "b" && q1.other_executed_sql[0].translated.by === "sqlglot 1");
const q1b = await sql({ query: "q1", baseline: "b" });
check("SQL: a translated baseline", q1b.executed_sql === "SELECT 1 -- acme" && q1b.executed_sql_translated.from === "trino" && q1b.other_executed_sql[0].config_ids.join() === "a,c");
const q2 = await sql({ query: "q2" });
check("SQL: one text for all, as before", q2.executed_sql === "SELECT 2" && !("other_executed_sql" in q2));
const q3 = await sql({ query: "q3" });
check("SQL: the baseline did not run it", q3.executed_sql === null && q3.other_executed_sql[0].config_ids.join() === "b");
