// Tests of /api/progress on-prem: GitLab OIDC, the SQLite file (mcp/progress-db.mjs) and the Node server.
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/onprem.test.mjs
import worker from "../dist/index.js";
import { openProgressDb, progressDb } from "../progress-db.mjs";
import { generateKeyPairSync, createSign, createHash } from "node:crypto";
import { mkdtemp, readFile, stat } from "node:fs/promises";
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
let env = { ...base, PROGRESS_DB: progressDb({ PROGRESS_DIR: dir }) };
const call = (path, method, auth, body) => worker.fetch(new Request(`https://mcp.internal${path}`, { method, headers: auth ? { Authorization: `Bearer ${auth}` } : {}, body: body === undefined ? undefined : JSON.stringify(body) }), env);

check("GitLab: unprotected ref -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, ref_protected: "false" }), { issue: 3, token_sha256: H })).status === 401);
check("GitLab: other project -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, project_path: "evil/x", project_id: "13" }), { issue: 3, token_sha256: H })).status === 401);
check("GitLab: other issuer -> 401", (await call("/api/progress/register", "POST", jwt({ ...good, iss: "https://gitlab.example.com" }), { issue: 3, token_sha256: H })).status === 401);
const reg = await call("/api/progress/register", "POST", jwt(good), { issue: 3, token_sha256: H });
check("GitLab: register -> 201", reg.status === 201);
const file = join(dir, "progress.sqlite");
check("SQLite: file in PROGRESS_DIR, mode 0600", ((await stat(file)).mode & 0o777) === 0o600);
const raw = (await readFile(file)).toString("latin1");
check("SQLite: hash kept, token not", raw.includes(H) && !raw.includes(T));
check("GitLab: progress -> 204", (await call("/api/progress/3", "POST", T, { phase: "measuring", done: 10, total: 40 })).status === 204);

env.PROGRESS_DB.close();
env = { ...base, PROGRESS_DB: progressDb({ PROGRESS_DIR: dir }) };   // a restart: a new process opens the same file
const g = await (await call("/api/progress/3", "GET", T)).json();
check("after restart: progress and job link kept", g.progress?.percent === 25 && g.workflow_url === "https://gitlab.internal/data/lakedive-onprem/-/jobs/991");
check("GitLab: end -> 204", (await call("/api/progress/3/end", "POST", jwt(good), { conclusion: "success" })).status === 204);
check("after end: token refused", (await call("/api/progress/3", "POST", T, { phase: "done" })).status === 401);

const mem = openProgressDb();
check("without PROGRESS_DIR: an in-memory database", mem.path === ":memory:" && progressDb({}).path === ":memory:");

env = { ...base, GITLAB_OIDC_ISSUER: "https://gitlab.example.com/", PROGRESS_DB: openProgressDb() };
check("GITLAB_OIDC_ISSUER: external issuer accepted", (await call("/api/progress/register", "POST", jwt({ ...good, iss: "https://gitlab.example.com" }), { issue: 5, token_sha256: H })).status === 201);
check("GITLAB_OIDC_ISSUER: GITLAB_URL issuer then refused", (await call("/api/progress/register", "POST", jwt(good), { issue: 5, token_sha256: H })).status === 401);

// The Node server routes /api/progress and keeps records in PROGRESS_DIR.
const port = 18000 + Math.floor(Math.random() * 1000);
const srvDir = join(dir, "..", "srv");
const child = spawn(process.execPath, ["--disable-warning=ExperimentalWarning", "server.mjs"], { cwd: new URL("..", import.meta.url), env: { ...process.env, ...base, PORT: String(port), PROGRESS_DIR: srvDir } });
let log = "";
child.stdout.on("data", (d) => (log += d));
for (let i = 0; i < 50 && !log.includes("listening"); i++) await new Promise((r) => setTimeout(r, 100));
check("server: keeps progress in PROGRESS_DIR/progress.sqlite", log.includes(`progress in ${join(srvDir, "progress.sqlite")}`));
const res = await realFetch(`http://127.0.0.1:${port}/api/progress/register`, { method: "POST", body: JSON.stringify({ issue: 1, token_sha256: H }) });
check("server: /api/progress answers (401 without OIDC)", res.status === 401);
const mcp = await realFetch(`http://127.0.0.1:${port}/mcp`, { method: "POST", headers: { "Content-Type": "application/json", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "bench.internal" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
check("server: /mcp without sign-in -> 401 with the on-prem metadata URL", mcp.status === 401 && (mcp.headers.get("www-authenticate") || "").includes('resource_metadata="https://bench.internal/.well-known/oauth-protected-resource/mcp"'));
const prm = await (await realFetch(`http://127.0.0.1:${port}/.well-known/oauth-protected-resource/mcp`, { headers: { "X-Forwarded-Proto": "https", "X-Forwarded-Host": "bench.internal" } })).json();
check("server: protected resource metadata names the on-prem server", prm.resource === "https://bench.internal/mcp" && prm.authorization_servers[0] === "https://bench.internal");
child.kill();
