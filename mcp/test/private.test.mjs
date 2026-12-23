// Tests of /mcp on a private site: the real Worker (src/ldbench/templates/private-site/worker.mjs) with the compiled
// MCP server next to it, as `ldbench private-site` puts them.
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/private.test.mjs
import { copyFile, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const at = (p) => fileURLToPath(new URL(p, import.meta.url));
const dir = await mkdtemp(join(tmpdir(), "private-site-"));
await copyFile(at("../../src/ldbench/templates/private-site/worker.mjs"), join(dir, "worker.mjs"));
await copyFile(at("../dist/index.js"), join(dir, "mcp.mjs"));
const worker = (await import(pathToFileURL(join(dir, "worker.mjs")))).default;
await rm(dir, { recursive: true });

const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };
const TEAM = "https://example.cloudflareaccess.com", AUD = "a".repeat(64), SITE = "https://bench.example.com";
const alg = { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" };
const keys = await crypto.subtle.generateKey(alg, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", keys.publicKey)), kid: "k1", alg: "RS256", use: "sig" };
const b64 = (v) => Buffer.from(JSON.stringify(v)).toString("base64url");
async function token(claims = {}) {
  const now = Math.floor(Date.now() / 1000);
  const text = `${b64({ alg: "RS256", kid: "k1" })}.${b64({ aud: [AUD], iss: TEAM, iat: now, exp: now + 600, ...claims })}`;
  return `${text}.${Buffer.from(await crypto.subtle.sign(alg.name, keys.privateKey, new TextEncoder().encode(text))).toString("base64url")}`;
}

// The only address outside that may be asked is the team's signing keys: no GitHub, no public site.
const outside = [];
globalThis.fetch = async (url) => { outside.push(String(url)); return Response.json({ keys: [jwk] }); };
const logged = [];
console.error = (line) => logged.push(line);

const FILES = {
  "/data/meta.json": { benchmarks: { tpch: { title: "TPC-H", queries: { q01: {} } } }, profiles: {} },
  "/data/runs.json": [{ run_id: "r1", benchmark_id: "tpch" }],
  "/runs/r1/profile.json": { "a/x": { dir: "profiles/a/x", query_profiles: { queries: { q01: { file: "queries/q01.json", findings: [] } } } } },
  "/runs/r1/profiles/a/x/queries/q01.json": {
    format: "ldbench.query_profile/v1", engine: { name: "acme", version: "1" }, statement: { index: 1, count: 1 }, wall_ms: 7,
    phases_ms: {}, planning: { cpu_ms: null, steps: null }, time: {}, memory: {}, io: {}, storage: null, workers: null, stages: [],
    operators: null, exchanges: null, cut: [], not_reported: [],
  },
  "/runs/r1/result.json": { run_id: "r1", configurations: [{ id: "SECRET" }], queries: [] },
};
let read = [], broken = false;
const ASSETS = {
  fetch: async (url) => {
    if (broken) throw new Error("internal detail");
    const { origin, pathname } = new URL(url);
    read.push(origin + pathname);
    // a missing file is the app's page, as with not_found_handling: single-page-application
    return FILES[pathname] ? Response.json(FILES[pathname]) : new Response("<!doctype html>", { headers: { "content-type": "text/html" } });
  },
};
const ENV = { ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD, ASSETS };
async function mcp(jwt, body, { method = "POST", headers = {}, env = ENV } = {}) {
  read = [];
  const res = await worker.fetch(new Request(`${SITE}/mcp`, {
    method, headers: { ...headers, ...(jwt ? { "Cf-Access-Jwt-Assertion": jwt } : {}) },
    ...(method === "POST" ? { body: typeof body === "string" ? body : JSON.stringify(body) } : {}),
  }), env);
  const text = await res.text();
  return { status: res.status, headers: res.headers, text, json: text.startsWith("{") ? JSON.parse(text) : null };
}
const rpc = (method, params) => ({ jsonrpc: "2.0", id: 1, method, params });
const call = (name, args = {}) => rpc("tools/call", { name, arguments: args });
const good = await token();

// who may use it: exactly who may read the site
const now = Math.floor(Date.now() / 1000);
for (const [name, jwt, extra] of [
  ["no login", null], ["a bearer token of the caller's own", null, { headers: { Authorization: `Bearer ${good}` } }],
  ["an expired login", await token({ exp: now - 1 })], ["another application", await token({ aud: ["b".repeat(64)] })],
  ["another team", await token({ iss: "https://other.cloudflareaccess.com" })], ["a changed token", good.slice(0, -8) + "AAAAAAAA"],
]) {
  for (const body of [call("get_run_summary", { run_id: "r1" }), rpc("initialize"), rpc("tools/list")]) {
    const r = await mcp(jwt, body, extra);
    check(`${name}: ${body.method} refused, nothing read`, r.status === 403 && !r.json && read.length === 0);
  }
}
const off = await mcp(good, call("list_benchmarks"), { env: { ASSETS } });
check("no login set up: refused", off.status === 503 && !off.json && read.length === 0);
for (const Origin of ["https://evil.example", "http://bench.example.com", "null"]) {
  const r = await mcp(good, call("list_benchmarks"), { headers: { Origin } });
  check(`a page of ${Origin}: refused`, r.status === 403 && read.length === 0);
}
check("a page of the site itself: allowed", (await mcp(good, rpc("ping"), { headers: { Origin: SITE } })).status === 200);

// what it does
const init = await mcp(good, rpc("initialize", { protocolVersion: "2025-06-18" }));
check("initialize", init.json.result.protocolVersion === "2025-06-18" && !!init.json.result.capabilities.tools);
check("no open CORS, not stored", !init.headers.get("access-control-allow-origin") && init.headers.get("cache-control") === "no-store");
check("notification: 202", (await mcp(good, { jsonrpc: "2.0", method: "notifications/initialized" })).status === 202);
for (const method of ["GET", "DELETE"]) check(`${method}: 405`, (await mcp(good, null, { method })).status === 405);
for (const bad of ["{", "[]", "null", '{"id":1}', '{"id":1,"method":{}}']) check(`invalid ${bad}: 400`, (await mcp(good, bad)).status === 400);

const tools = (await mcp(good, rpc("tools/list"))).json.result.tools;
const text = JSON.stringify(tools);
check("only tools that read the site", tools.length === 13 && !tools.some((t) => /^open_|my_|unlisted/.test(t.name)));
check("the texts name this site and only tools it has", !/lakedive\.org|open_\w+_issue|get_my_/.test(text) && text.includes("bench.example.com"));
for (const name of ["open_benchmark_issue", "open_jmh_issue", "list_my_benchmark_requests", "get_my_benchmark_request", "get_unlisted_run_summary", "constructor", ""]) {
  const r = await mcp(good, call(name));
  check(`tool "${name}" is not there`, r.json.error?.code === -32602 && !r.json.result && read.length === 0);
}

const list = JSON.parse((await mcp(good, call("list_benchmarks"))).json.result.content[0].text);
check("data and links are this site's", list.benchmarks[0].published_runs === 1 && list.benchmarks[0].catalog_url === `${SITE}/benchmarks/tpch`
  && read.length === 2 && read.every((u) => u.startsWith(`${SITE}/data/`)));
const run = JSON.parse((await mcp(good, call("get_run_summary", { run_id: "r1" }))).json.result.content[0].text);
check("a run is read, and not called public", run.configurations[0].id === "SECRET" && run.visibility === "private");
const profile = JSON.parse((await mcp(good, call("get_query_profile", { run_id: "r1", query: "q01" }))).json.result.content[0].text);
check("a query profile comes from this site", profile.wall_ms === 7 && profile.report_url.startsWith(`${SITE}/runs/r1/queries/q01`)
  && read.every((u) => u.startsWith(SITE)));
const missing = await mcp(good, call("get_run_summary", { run_id: "../../data/x" }));
check("a missing run is an error, not the app's page", missing.json.result.isError === true && !missing.text.includes("doctype"));
check("no path outside /runs", read.every((u) => u.startsWith(`${SITE}/runs/`)));
broken = true;
const failed = await mcp(good, call("list_benchmarks"));
check("a failure is reported without internals", failed.json.error?.code === -32603 && !failed.text.includes("internal detail") && logged.some((l) => l.includes("internal detail")));
check("nothing outside but the team's signing keys", outside.length > 0 && outside.every((u) => u === `${TEAM}/cdn-cgi/access/certs`));
