// Tests of the MCP authorization flow: discovery, registration, consent, PKCE, tokens, refresh, and the 401s on /mcp.
//   npx -p typescript tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck
//   node test/oauth.test.mjs
import worker from "../dist/index.js";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

const check = (name, cond) => { console.log(cond ? "ok  " : "FAIL", name); if (!cond) process.exitCode = 1; };
const ORIGIN = "https://bench.test";
const SECRET = "s".repeat(40);
const REDIRECT = "https://client.example/callback";

// --- A fake GitHub and GitLab ---
let issued = 0;
const revoked = new Set();
const calls = { refresh: 0 };
let gitlabTtl = 7200;
const realFetch = globalThis.fetch;
globalThis.fetch = async (input, init = {}) => {
  const url = String(input);
  const auth = new Headers(init.headers || {}).get("Authorization") || "";
  const tok = auth.replace(/^Bearer /, "");
  if (url === "https://github.com/login/oauth/access_token" || url === "https://gitlab.test/oauth/token") {
    const body = JSON.parse(init.body);
    if (body.grant_type === "refresh_token") {
      calls.refresh++;
      if (body.refresh_token !== "glr-1") return Response.json({ error: "invalid_grant" }, { status: 400 });
      return Response.json({ access_token: `gl-renewed-${++issued}`, refresh_token: "glr-2", expires_in: 7200 });
    }
    if (body.code !== "provider-code") return Response.json({ error: "bad_verification_code" });
    if (url.includes("gitlab")) return Response.json({ access_token: `gl-${++issued}`, refresh_token: "glr-1", expires_in: gitlabTtl });
    return Response.json({ access_token: `gho-${++issued}`, token_type: "bearer", scope: "public_repo,read:user" });
  }
  if (url === "https://api.github.com/user" || url === "https://gitlab.test/api/v4/user") {
    if (!tok || revoked.has(tok)) return Response.json({ message: "Bad credentials" }, { status: 401 });
    return Response.json(url.includes("gitlab") ? { username: "ana" } : { login: "ana" });
  }
  if (url.startsWith("https://api.github.com/repos/LakeDive/bench/issues")) {
    if (revoked.has(tok)) return Response.json({ message: "Bad credentials" }, { status: 401 });
    return Response.json([]);
  }
  return realFetch(input, init);
};

const githubEnv = { GITHUB_REPO: "LakeDive/bench", BENCH_SITE_URL: "https://site.test", TOKEN_SECRET: SECRET, GITHUB_CLIENT_ID: "cid", GITHUB_CLIENT_SECRET: "csec" };
const gitlabEnv = { PROVIDER: "gitlab", GITLAB_URL: "https://gitlab.test", GITLAB_PROJECT: "g/bench", BENCH_SITE_URL: "https://site.test", TOKEN_SECRET: SECRET, OAUTH_CLIENT_ID: "gcid", OAUTH_CLIENT_SECRET: "gsec" };

function req(env, path, { method = "GET", headers = {}, body, form } = {}) {
  const h = new Headers(headers);
  let b = body;
  if (form) {
    b = new URLSearchParams(form).toString();
    h.set("Content-Type", "application/x-www-form-urlencoded");
  } else if (body !== undefined && typeof body !== "string") {
    b = JSON.stringify(body);
    h.set("Content-Type", "application/json");
  }
  return worker.fetch(new Request(`${ORIGIN}${path}`, { method, headers: h, body: b, redirect: "manual" }), env);
}
const cookieOf = (res, name) => {
  for (const c of res.headers.getSetCookie()) if (c.startsWith(`${name}=`)) return decodeURIComponent(c.split(";")[0].slice(name.length + 1));
  return null;
};
const b64u = (buf) => Buffer.from(buf).toString("base64url");
const verifier = b64u(randomBytes(32));
const challenge = b64u(createHash("sha256").update(verifier).digest());
const rpc = (env, token, method, params, id = 1) =>
  req(env, "/mcp", { method: "POST", headers: token ? { Authorization: `Bearer ${token}` } : {}, body: { jsonrpc: "2.0", id, method, params } });

/** Same sealing as the server (AES-256-GCM, key = SHA-256 of the secret), for tokens the server issued before this change. */
function seal(obj) {
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", createHash("sha256").update(SECRET).digest(), iv);
  const ct = Buffer.concat([c.update(JSON.stringify(obj)), c.final(), c.getAuthTag()]);
  return b64u(Buffer.concat([iv, ct]));
}

/** Registration, consent, provider sign-in and code exchange, as an MCP client does it. */
async function signIn(env, { clientId } = {}) {
  let cid = clientId;
  if (!cid) cid = (await (await req(env, "/register", { method: "POST", body: { client_name: "Test", redirect_uris: [REDIRECT] } })).json()).client_id;
  const q = new URLSearchParams({ response_type: "code", client_id: cid, redirect_uri: REDIRECT, state: "cs", code_challenge: challenge, code_challenge_method: "S256", resource: `${ORIGIN}/mcp` });
  const page = await req(env, `/authorize?${q}`);
  const html = await page.text();
  const sealed = html.match(/name="request" value="([^"]+)"/)[1];
  const consent = cookieOf(page, "ld_consent");
  const approve = await req(env, "/authorize", { method: "POST", headers: { Cookie: `ld_consent=${consent}`, Origin: ORIGIN, "Sec-Fetch-Site": "same-origin" }, form: { request: sealed, decision: "approve" } });
  const toProvider = new URL(approve.headers.get("Location"));
  const nonce = cookieOf(approve, "ld_oauth_nonce");
  const cb = await req(env, `/callback?code=provider-code&state=${encodeURIComponent(toProvider.searchParams.get("state"))}`, { headers: { Cookie: `ld_oauth_nonce=${nonce}` } });
  const back = new URL(cb.headers.get("Location"));
  const providerToken = env.PROVIDER === "gitlab" ? `gl-${issued}` : `gho-${issued}`;
  const tokRes = await req(env, "/token", { method: "POST", form: { grant_type: "authorization_code", code: back.searchParams.get("code"), code_verifier: verifier, client_id: cid, redirect_uri: REDIRECT, resource: `${ORIGIN}/mcp` } });
  return { cid, back, tokens: await tokRes.json(), toProvider, status: tokRes.status, providerToken };
}

// --- Discovery ---
const unauth = await rpc(githubEnv, null, "initialize", { protocolVersion: "2025-06-18" });
const wa = unauth.headers.get("WWW-Authenticate") || "";
check("/mcp without a token -> 401", unauth.status === 401);
check("401 points at the protected resource metadata", wa.includes(`resource_metadata="${ORIGIN}/.well-known/oauth-protected-resource/mcp"`) && wa.startsWith("Bearer "));
check("tools/list without a token -> 401 too", (await rpc(githubEnv, null, "tools/list")).status === 401);
check("GET /mcp without a token -> 401", (await req(githubEnv, "/mcp")).status === 401);
const prm = await (await req(githubEnv, "/.well-known/oauth-protected-resource/mcp")).json();
check("protected resource metadata: resource and authorization server", prm.resource === `${ORIGIN}/mcp` && prm.authorization_servers[0] === ORIGIN);
check("protected resource metadata also at the root", (await (await req(githubEnv, "/.well-known/oauth-protected-resource")).json()).resource === `${ORIGIN}/mcp`);
const asm = await (await req(githubEnv, "/.well-known/oauth-authorization-server")).json();
check("authorization server metadata: S256, refresh_token, registration", asm.issuer === ORIGIN && asm.code_challenge_methods_supported.join() === "S256" && asm.grant_types_supported.includes("refresh_token") && asm.registration_endpoint === `${ORIGIN}/register`);

// --- Registration ---
const reg = async (uris) => req(githubEnv, "/register", { method: "POST", body: { client_name: "<b>Evil</b>", redirect_uris: uris } });
check("register: javascript: refused", (await reg(["javascript:alert(1)"])).status === 400);
check("register: plain http on a public host refused", (await reg(["http://client.example/cb"])).status === 400);
check("register: no redirect URIs refused", (await reg([])).status === 400);
check("register: loopback http allowed", (await reg(["http://127.0.0.1:33418/"])).status === 201);
check("register: app scheme allowed", (await reg(["vscode://vscode.github-authentication/did-authenticate"])).status === 201);
const evil = await (await reg([REDIRECT])).json();
check("register: sealed client id", evil.client_id.startsWith("ldc_") && evil.grant_types.includes("refresh_token"));

// --- Authorize and consent ---
const authQ = (extra) => new URLSearchParams({ response_type: "code", client_id: evil.client_id, redirect_uri: REDIRECT, state: "s1", code_challenge: challenge, code_challenge_method: "S256", ...extra });
const other = await req(githubEnv, `/authorize?${authQ({ redirect_uri: "https://attacker.example/cb" })}`);
check("authorize: unregistered redirect URI -> error page, no redirect", other.status === 400 && !other.headers.get("Location"));
check("authorize: unknown client -> error page", (await req(githubEnv, `/authorize?${authQ({ client_id: "nope" })}`)).status === 400);
const noPkce = await req(githubEnv, `/authorize?${authQ({ code_challenge: "" })}`);
check("authorize: PKCE required", noPkce.status === 302 && new URL(noPkce.headers.get("Location")).searchParams.get("error") === "invalid_request");
const plain = await req(githubEnv, `/authorize?${authQ({ code_challenge_method: "plain" })}`);
check("authorize: plain PKCE refused", new URL(plain.headers.get("Location")).searchParams.get("error") === "invalid_request");
const wrongRes = await req(githubEnv, `/authorize?${authQ({ resource: "https://other.example/mcp" })}`);
check("authorize: other resource -> invalid_target", new URL(wrongRes.headers.get("Location")).searchParams.get("error") === "invalid_target");
const page = await req(githubEnv, `/authorize?${authQ({})}`);
const html = await page.text();
check("authorize: consent page, not a redirect", page.status === 200 && html.includes("Continue with GitHub"));
check("consent page: client name escaped, target shown", html.includes("&lt;b&gt;Evil&lt;/b&gt;") && !html.includes("<b>Evil</b>") && html.includes("client.example"));
check("consent page: no framing", page.headers.get("X-Frame-Options") === "DENY");
const sealed = html.match(/name="request" value="([^"]+)"/)[1];
const consent = cookieOf(page, "ld_consent");
const post = (headers, decision = "approve") => req(githubEnv, "/authorize", { method: "POST", headers, form: { request: sealed, decision } });
check("consent: without the cookie -> refused", (await post({ Origin: ORIGIN })).status === 400);
check("consent: from another site -> refused", (await post({ Cookie: `ld_consent=${consent}`, Origin: "https://attacker.example", "Sec-Fetch-Site": "cross-site" })).status === 400);
const deny = await post({ Cookie: `ld_consent=${consent}`, Origin: ORIGIN }, "deny");
check("consent: cancel -> access_denied to the client", new URL(deny.headers.get("Location")).searchParams.get("error") === "access_denied");

// --- Full sign-in (GitHub) ---
const gh = await signIn(githubEnv);
check("approve -> GitHub authorize with our callback", gh.toProvider.origin === "https://github.com" && gh.toProvider.searchParams.get("redirect_uri") === `${ORIGIN}/callback`);
check("callback -> client redirect with code, state and iss", gh.back.origin === "https://client.example" && gh.back.searchParams.get("state") === "cs" && gh.back.searchParams.get("iss") === ORIGIN);
check("token: access + refresh token, an hour", gh.status === 200 && gh.tokens.refresh_token && gh.tokens.expires_in === 3600 && gh.tokens.token_type === "Bearer");

// callback without the browser's nonce cookie
const q2 = new URLSearchParams({ response_type: "code", client_id: gh.cid, redirect_uri: REDIRECT, code_challenge: challenge, code_challenge_method: "S256" });
const p2 = await req(githubEnv, `/authorize?${q2}`);
const s2 = (await p2.text()).match(/name="request" value="([^"]+)"/)[1];
const a2 = await req(githubEnv, "/authorize", { method: "POST", headers: { Cookie: `ld_consent=${cookieOf(p2, "ld_consent")}` }, form: { request: s2, decision: "approve" } });
const st2 = new URL(a2.headers.get("Location")).searchParams.get("state");
check("callback without the sign-in cookie -> refused", (await req(githubEnv, `/callback?code=provider-code&state=${encodeURIComponent(st2)}`)).status === 400);

// code exchange checks
const cb2 = await req(githubEnv, `/callback?code=provider-code&state=${encodeURIComponent(st2)}`, { headers: { Cookie: `ld_oauth_nonce=${cookieOf(a2, "ld_oauth_nonce")}` } });
const code2 = new URL(cb2.headers.get("Location")).searchParams.get("code");
check("token: wrong PKCE verifier -> invalid_grant", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "authorization_code", code: code2, code_verifier: "x".repeat(43) } })).json()).error === "invalid_grant");
check("token: no verifier -> invalid_grant", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "authorization_code", code: code2 } })).json()).error === "invalid_grant");
check("token: other client -> invalid_grant", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "authorization_code", code: code2, code_verifier: verifier, client_id: evil.client_id } })).json()).error === "invalid_grant");
check("token: other redirect URI -> invalid_grant", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "authorization_code", code: code2, code_verifier: verifier, redirect_uri: "https://x.example/cb" } })).json()).error === "invalid_grant");
check("token: unknown grant type", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "password" } })).json()).error === "unsupported_grant_type");

// --- /mcp with a token ---
const at = gh.tokens.access_token;
const init = await (await rpc(githubEnv, at, "initialize", { protocolVersion: "2025-06-18", clientInfo: { name: "t" } })).json();
check("initialize: echoes a supported protocol version", init.result?.protocolVersion === "2025-06-18");
const ping = await rpc(githubEnv, at, "ping");
check("ping -> empty result", ping.status === 200 && JSON.stringify((await ping.json()).result) === "{}");
const unknown = await rpc(githubEnv, at, "server/discover");
check("unknown method -> HTTP 200 JSON-RPC error (not 404)", unknown.status === 200 && (await unknown.json()).error?.code === -32601);
check("notification -> 202", (await req(githubEnv, "/mcp", { method: "POST", headers: { Authorization: `Bearer ${at}` }, body: { jsonrpc: "2.0", method: "notifications/initialized" } })).status === 202);
check("tools/list with a token", (await (await rpc(githubEnv, at, "tools/list")).json()).result?.tools?.length > 10);
check("GET /mcp with a token -> 405", (await req(githubEnv, "/mcp", { headers: { Authorization: `Bearer ${at}` } })).status === 405);
const myRuns = await (await rpc(githubEnv, at, "tools/call", { name: "list_my_benchmark_requests", arguments: {} })).json();
check("list_my_benchmark_requests works", !myRuns.result?.isError);
const bad = await rpc(githubEnv, "garbage", "tools/list");
check("unreadable token -> 401 invalid_token", bad.status === 401 && bad.headers.get("WWW-Authenticate").includes('error="invalid_token"'));
const otherAud = seal({ typ: "mcp_token", v: 2, gh_token: "gho-1", aud: "https://elsewhere.example/mcp", exp: Date.now() + 60_000 });
check("token for another resource -> 401", (await rpc(githubEnv, otherAud, "tools/list")).status === 401);
const expired = seal({ typ: "mcp_token", v: 2, gh_token: "gho-1", aud: `${ORIGIN}/mcp`, exp: Date.now() - 1000 });
check("expired access token -> 401 invalid_token", (await rpc(githubEnv, expired, "tools/list")).status === 401);
const legacy = seal({ typ: "mcp_token", gh_token: "gho-1", login: "ana", exp: Date.now() + 3600_000 });
check("token issued before this change still accepted", (await rpc(githubEnv, legacy, "tools/list")).status === 200);
const refreshAsAccess = await rpc(githubEnv, gh.tokens.refresh_token, "tools/list");
check("refresh token is not an access token", refreshAsAccess.status === 401);

// --- GitHub revokes the token (the "Bad credentials" case) ---
revoked.add(gh.providerToken);
const call = await rpc(githubEnv, at, "tools/call", { name: "list_my_benchmark_requests", arguments: {} });
check("revoked provider token -> 401 invalid_token, not a tool result", call.status === 401 && call.headers.get("WWW-Authenticate").includes('error="invalid_token"'));
check("then every request asks to sign in again", (await rpc(githubEnv, at, "tools/list")).status === 401);
const rf = await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "refresh_token", refresh_token: gh.tokens.refresh_token, client_id: gh.cid } })).json();
check("refresh with a revoked provider token -> invalid_grant", rf.error === "invalid_grant");
const again = await signIn(githubEnv, { clientId: gh.cid });
check("sign in again -> works", (await rpc(githubEnv, again.tokens.access_token, "tools/list")).status === 200);
const rf2 = await req(githubEnv, "/token", { method: "POST", form: { grant_type: "refresh_token", refresh_token: again.tokens.refresh_token, client_id: again.cid } });
const rf2j = await rf2.json();
check("refresh -> new access token", rf2.status === 200 && rf2j.access_token && rf2j.refresh_token && (await rpc(githubEnv, rf2j.access_token, "tools/list")).status === 200);
check("refresh from another client -> invalid_grant", (await (await req(githubEnv, "/token", { method: "POST", form: { grant_type: "refresh_token", refresh_token: again.tokens.refresh_token, client_id: evil.client_id } })).json()).error === "invalid_grant");

// --- Legacy client ids (registered before this change) ---
const legacyPage = await req(githubEnv, `/authorize?${new URLSearchParams({ response_type: "code", client_id: "lakedive-mcp-1a2b3c4d", redirect_uri: REDIRECT, code_challenge: challenge, code_challenge_method: "S256" })}`);
check("legacy client id -> consent page", legacyPage.status === 200);

// --- GitLab: expiring tokens are renewed ---
gitlabTtl = 1800;   // shorter than the renewal margin, so the first refresh renews it at GitLab
const gl = await signIn(gitlabEnv);
check("GitLab: consent page names GitLab", gl.toProvider.origin === "https://gitlab.test");
check("GitLab: access token never outlives the GitLab token", gl.tokens.expires_in <= 1800 - 60 && gl.tokens.expires_in > 1500);
const before = calls.refresh;
const glr = await (await req(gitlabEnv, "/token", { method: "POST", form: { grant_type: "refresh_token", refresh_token: gl.tokens.refresh_token } })).json();
check("GitLab: refresh renews the GitLab token", calls.refresh === before + 1 && glr.access_token && glr.expires_in === 3600);
check("GitLab: renewed token works", (await rpc(gitlabEnv, glr.access_token, "tools/list")).status === 200);
const glr2 = await (await req(gitlabEnv, "/token", { method: "POST", form: { grant_type: "refresh_token", refresh_token: glr.refresh_token } })).json();
check("GitLab: next refresh needs no renewal (token fresh)", calls.refresh === before + 1 && glr2.access_token);
