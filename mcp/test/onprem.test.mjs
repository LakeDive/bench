// Tests of /api/progress on-prem: GitLab OIDC, the file store (mcp/progress-store.mjs) and the Node server.
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/onprem.test.mjs
import worker from "../dist/index.js";
import { fileStore, memoryStore, progressStore } from "../progress-store.mjs";
import { generateKeyPairSync, createSign, createHash } from "node:crypto";
import { mkdtemp, readdir, readFile, stat, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = { ...publicKey.export({ format: "jwk" }), kid: "g1", alg: "RS256", use: "sig" };
const realFetch = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  if (String(url) === "https://gitlab.internal/oauth/discovery/keys") return new Response(JSON.stringify({ keys: [jwk] }));
  return realFetch(url, init);
};
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
function jwt(claims) {
  const h = b64({ alg: "RS256", kid: "g1", typ: "JWT" }), p = b64(claims);
  return `${h}.${p}.${createSign("RSA-SHA256").update(`${h}.${p}`).sign(privateKey).toString("base64url")}`;
}
const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };
const now = Math.floor(Date.now() / 1000);
const good = { iss: "https://gitlab.internal", aud: "lakedive-bench-progress", exp: now + 300, project_path: "data/lakedive-onprem", project_id: "12", ref_protected: "true", job_id: "991" };
const T = "ldp_onprem-token";
const H = createHash("sha256").update(T).digest("hex");

const dir = join(await mkdtemp(join(tmpdir(), "ldp-")), "progress");
const base = { PROVIDER: "gitlab", GITLAB_URL: "https://gitlab.internal/", GITLAB_PROJECT: "data/lakedive-onprem", BENCH_SITE_URL: "https://bench.internal", TOKEN_SECRET: "x".repeat(40) };
let env = { ...base, PROGRESS_STORE: fileStore(dir) };
const call = (path, method, auth, body) => worker.fetch(new Request(`https://mcp.internal${path}`, { method, headers: auth ? { Authorization: `Bearer ${auth}` } : {}, body: body === undefined ? undefined : JSON.stringify(body) }), env);

check("GitLab: unprotected ref -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, ref_protected: "false" }), { issue: 3, token_sha256: H })).status === 401);
check("GitLab: other project -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, project_path: "evil/x", project_id: "13" }), { issue: 3, token_sha256: H })).status === 401);
check("GitLab: other issuer -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, iss: "https://gitlab.example.com" }), { issue: 3, token_sha256: H })).status === 401);
const reg = await call("/api/progress/register", "POST", jwt(good), { issue: 3, token_sha256: H });
check("GitLab: register -> 201", reg.status === 201);
const files = await readdir(dir);
check("file store: one file per issue", files.length === 1 && files[0] === "issue-3.json");
const raw = await readFile(join(dir, "issue-3.json"), "utf8");
check("file store: hash kept, token not", raw.includes(H) && !raw.includes(T));
check("file store: mode 0600", ((await stat(join(dir, "issue-3.json"))).mode & 0o777) === 0o600);
check("GitLab: progress -> 204", (await call("/api/progress/3", "POST", T, { phase: "measuring", done: 10, total: 40 })).status === 204);

env = { ...base, PROGRESS_STORE: fileStore(dir) };   // a restart: a new process reads the same directory
const g = await (await call("/api/progress/3", "GET", T)).json();
check("after restart: progress and job link kept", g.progress?.percent === 25 && g.workflow_url === "https://gitlab.internal/data/lakedive-onprem/-/jobs/991");
check("GitLab: end -> 204", (await call("/api/progress/3/end", "POST", jwt(good), { conclusion: "success" })).status === 204);
check("after end: token refused", (await call("/api/progress/3", "POST", T, { phase: "done" })).status === 401);

await writeFile(join(dir, "issue-9.json"), JSON.stringify({ expires_at: Date.now() - 1 }));
check("file store: expired record reads null", (await env.PROGRESS_STORE.get(9)) === null);
await writeFile(join(dir, "issue-10.json"), JSON.stringify({ expires_at: Date.now() - 1 }));
await env.PROGRESS_STORE.put(11, { expires_at: Date.now() + 60000 });
check("file store: expired files swept on write", !(await readdir(dir)).includes("issue-10.json"));
let threw = false;
try { await env.PROGRESS_STORE.put("../x", { expires_at: 1 }); } catch { threw = true; }
check("file store: refuses a bad issue number", threw);

const mem = memoryStore();
await mem.put(4, { expires_at: Date.now() + 1000 });
check("memory store: get", (await mem.get(4))?.expires_at > 0);
check("progressStore picks the file store with PROGRESS_DIR", typeof progressStore({ PROGRESS_DIR: dir }).put === "function");

env = { ...base, GITLAB_OIDC_ISSUER: "https://gitlab.example.com/", PROGRESS_STORE: memoryStore() };
check("GITLAB_OIDC_ISSUER: external issuer accepted", (await call("/api/progress/register", "POST", jwt({ ...good, iss: "https://gitlab.example.com" }), { issue: 5, token_sha256: H })).status === 201);
check("GITLAB_OIDC_ISSUER: GITLAB_URL issuer then refused", (await call("/api/progress/register", "POST", jwt(good), { issue: 5, token_sha256: H })).status === 401);

// The Node server routes /api/progress and keeps records in PROGRESS_DIR.
const port = 18000 + Math.floor(Math.random() * 1000);
const srvDir = join(dir, "..", "srv");
const child = spawn(process.execPath, ["server.mjs"], { cwd: new URL("..", import.meta.url), env: { ...process.env, ...base, PORT: String(port), PROGRESS_DIR: srvDir } });
let log = "";
child.stdout.on("data", (d) => (log += d));
for (let i = 0; i < 50 && !log.includes("listening"); i++) await new Promise((r) => setTimeout(r, 100));
check("server: says where progress is kept", log.includes(`progress in ${srvDir}`));
const res = await realFetch(`http://127.0.0.1:${port}/api/progress/register`, { method: "POST", body: JSON.stringify({ issue: 1, token_sha256: H }) });
check("server: /api/progress answers (401 without OIDC)", res.status === 401);
child.kill();
