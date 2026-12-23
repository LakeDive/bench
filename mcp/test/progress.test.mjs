// Tests of /api/progress (live progress of running benchmarks) against the compiled Worker, with a local OIDC key:
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/progress.test.mjs
import worker from "../dist/index.js";
import { openProgressDb } from "../progress-db.mjs";
import { generateKeyPairSync, createSign, createHash } from "node:crypto";
const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = { ...publicKey.export({ format: "jwk" }), kid: "k1", alg: "RS256", use: "sig" };
const realFetch = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  if (String(url).includes("token.actions.githubusercontent.com/.well-known/jwks")) return new Response(JSON.stringify({ keys: [jwk] }));
  return realFetch(url, init);
};
const b64 = (o) => Buffer.from(typeof o === "string" ? o : JSON.stringify(o)).toString("base64url");
function jwt(claims, key = privateKey) {
  const h = b64({ alg: "RS256", kid: "k1", typ: "JWT" }), p = b64(claims);
  const sig = createSign("RSA-SHA256").update(`${h}.${p}`).sign(key).toString("base64url");
  return `${h}.${p}.${sig}`;
}
const now = Math.floor(Date.now() / 1000);
const good = { iss: "https://token.actions.githubusercontent.com", aud: "lakedive-bench-progress", exp: now + 300, repository: "LakeDive/bench", job_workflow_ref: "LakeDive/bench/.github/workflows/benchmark.yml@refs/heads/main", run_id: "4242" };
// The same SQL as D1, on an in-memory SQLite database (node:sqlite).
const db = openProgressDb();
const env = { BENCH_SITE_URL: "https://bench.lakedive.org", GITHUB_REPO: "LakeDive/bench", TOKEN_SECRET: "x".repeat(40), PROGRESS_DB: db };
const call = (path, method, auth, body) => worker.fetch(new Request(`https://bench.lakedive.org${path}`, { method, headers: auth ? { Authorization: `Bearer ${auth}` } : {}, body: body === undefined ? undefined : (typeof body === "string" ? body : JSON.stringify(body)) }), env);
const T = "ldp_secret-token";
const H = createHash("sha256").update(T).digest("hex");
const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };

check("register without token -> 401", (await call("/api/progress/register", "POST", null, { issue: 7, token_sha256: H })).status === 401);
check("register wrong branch -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, job_workflow_ref: "LakeDive/bench/.github/workflows/benchmark.yml@refs/heads/evil" }), { issue: 7, token_sha256: H })).status === 401);
check("register other repo -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, repository: "evil/bench" }), { issue: 7, token_sha256: H })).status === 401);
check("register wrong audience -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, aud: "other" }), { issue: 7, token_sha256: H })).status === 401);
check("register expired -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, exp: now - 600 }), { issue: 7, token_sha256: H })).status === 401);
const other = generateKeyPairSync("rsa", { modulusLength: 2048 }).privateKey;
check("register bad signature -> 401", (await call("/api/progress/register", "POST", jwt(good, other), { issue: 7, token_sha256: H })).status === 401);
check("register bad hash -> 400", (await call("/api/progress/register", "POST", jwt(good), { issue: 7, token_sha256: "nothex" })).status === 400);
const reg = await call("/api/progress/register", "POST", jwt(good), { issue: 7, token_sha256: H });
check("register ok -> 201", reg.status === 201);
const row = await db.prepare("SELECT rec FROM progress WHERE issue = ?").bind(7).first();
check("DB: row holds the hash, not the token", row && row.rec.includes(H) && !row.rec.includes(T));
check("post wrong token -> 401", (await call("/api/progress/7", "POST", "ldp_wrong", { phase: "measuring" })).status === 401);
check("post other issue -> 401", (await call("/api/progress/8", "POST", T, { phase: "measuring" })).status === 401);
check("post too big -> 400", (await call("/api/progress/7", "POST", T, JSON.stringify({ phase: "measuring", detail: "x".repeat(20000) }))).status === 400);
check("post bad phase -> 400", (await call("/api/progress/7", "POST", T, { phase: "pwned" })).status === 400);
check("post ok -> 204", (await call("/api/progress/7", "POST", T, { phase: "measuring", done: 5, total: 20, query: "q05", evil: "<x>" })).status === 204);
check("post again too soon -> 429", (await call("/api/progress/7", "POST", T, { phase: "measuring", done: 6, total: 20 })).status === 429);
const g = await (await call("/api/progress/7", "GET", T)).json();
check("GET with token, no hash, sanitized", g.progress.percent === 25 && g.progress.evil === undefined && g.token_sha256 === undefined);
// the live view of a load test or replay level: a whitelist of numbers and names, nothing else
const T2 = "ldp_live-token";
await call("/api/progress/register", "POST", jwt({ ...good, run_id: "4250" }), { issue: 11, token_sha256: createHash("sha256").update(T2).digest("hex") });
const live = {
  level: "s1-m1", speed: 1.5, multiplier: 2, window_from: "2026-12-13T18:22:00+00:00", window_to: "<script>", planned: 546, finished: 120,
  qps: 7.3, wall_p95_ms: 2100, cache_hit_ratio: 3, status: { ok: 118, failed: 2, engine_restarted: 1, pwned: 9 }, evil: "<x>",
  cluster: { running: 6, queued: 30, heap_frac: 0.5, shell: "rm -rf" },
  groups: [{ name: "global.bi", running: 3, queued: 20, wait_p95_ms: 9000 }, { name: "<img onerror=x>", running: 1 }],
  series: { bucket_seconds: 5, t: [0, 5], qps: [7, 8], running: [6, 6], queued: [10, 30], wall_p95_ms: [2000, 2100], extra: [1] },
};
check("post with live -> 204", (await call("/api/progress/11", "POST", T2, { phase: "measuring", done: 120, total: 1092, live })).status === 204);
const lv = (await (await call("/api/progress/11", "GET", T2)).json()).progress.live;
check("live: numbers and names kept", lv.level === "s1-m1" && lv.qps === 7.3 && lv.cluster.queued === 30 && lv.groups[0].name === "global.bi" && lv.series.queued[1] === 30);
check("live: unknown keys and bad values dropped", lv.evil === undefined && lv.cluster.shell === undefined && lv.status.pwned === undefined && lv.window_to === undefined && lv.cache_hit_ratio === undefined && lv.series.extra === undefined);
check("live: queries that a restart of the engine ended", lv.status.engine_restarted === 1);
check("live: bad group names dropped", lv.groups.length === 1);
check("end with other run -> 404", (await call("/api/progress/7/end", "POST", jwt({ ...good, run_id: "1" }), { conclusion: "success" })).status === 404);
check("end with run token -> 401", (await call("/api/progress/7/end", "POST", T, { conclusion: "success" })).status === 401);
check("end ok -> 204", (await call("/api/progress/7/end", "POST", jwt(good), { conclusion: "success" })).status === 204);
check("DB: the token's hash is gone after the end", !(await db.prepare("SELECT rec FROM progress WHERE issue = 7").first()).rec.includes(H));
check("post after end -> 401", (await call("/api/progress/7", "POST", T, { phase: "done" })).status === 401);
check("unknown path -> 404", (await call("/api/progress/abc", "GET", T)).status === 404);
// The table
await db.prepare("INSERT INTO progress (issue, rec, expires_at) VALUES (?, ?, ?)").bind(99, "{}", Date.now() - 1).run();
check("DB: an expired row reads as none", (await (await call("/api/progress/99", "GET", T)).json()).error !== undefined);
await call("/api/progress/register", "POST", jwt({ ...good, run_id: "4243" }), { issue: 8, token_sha256: H });
check("DB: expired rows deleted on the next write", (await db.prepare("SELECT COUNT(*) AS n FROM progress WHERE issue = 99").first()).n === 0);
const after = await (await call("/api/progress/7", "GET", T)).json().catch(() => null);
check("GET after end needs a live token", after?.error !== undefined);
