/**
 * LakeDive MCP Server (Cloudflare Worker) with GitHub OAuth (SSO).
 *
 * Lets AI coding agents authenticate as the real GitHub user via OAuth 2.0 + PKCE,
 * browse verified published runs on bench.lakedive.org, and open validated
 * benchmark request issues on LakeDive/bench under the user's own GitHub identity.
 */

export interface Env {
  /** "github" (default) or "gitlab" (for on-prem / self-hosted GitLab). */
  PROVIDER?: string;
  GITHUB_REPO?: string;
  GITLAB_URL?: string;
  GITLAB_PROJECT?: string;
  BENCH_SITE_URL: string;
  OAUTH_CLIENT_ID?: string;
  OAUTH_CLIENT_SECRET?: string;
  GITHUB_CLIENT_ID?: string;
  GITHUB_CLIENT_SECRET?: string;
  /** 32+ char random secret used to encrypt/sign stateless OAuth codes and bearer tokens. */
  TOKEN_SECRET: string;
}

function providerConfig(env: Env) {
  const isGitLab = (env.PROVIDER || "github").toLowerCase() === "gitlab";
  const gitlabBase = (env.GITLAB_URL || "https://gitlab.com").replace(/\/+$/, "");
  return {
    isGitLab,
    clientId: env.OAUTH_CLIENT_ID || env.GITHUB_CLIENT_ID || "",
    clientSecret: env.OAUTH_CLIENT_SECRET || env.GITHUB_CLIENT_SECRET || "",
    authorizeUrl: isGitLab ? `${gitlabBase}/oauth/authorize` : "https://github.com/login/oauth/authorize",
    tokenUrl: isGitLab ? `${gitlabBase}/oauth/token` : "https://github.com/login/oauth/access_token",
    scope: isGitLab ? "api read_user" : "public_repo read:user",
    gitlabBase,
    gitlabProject: env.GITLAB_PROJECT || "",
    githubRepo: env.GITHUB_REPO || "LakeDive/bench",
  };
}

const BENCHMARKS = ["tpch", "tpcds", "clickbench", "hierarchy", "logistics"] as const;
const PROFILES = ["gh-standard", "gh-distributed", "colab-highmem"] as const;
const PRESETS = ["quick", "standard", "thorough"] as const;
const VARIANTS = ["defaults", "access-control", "dynamic-filtering", "large-dynamic-filters"] as const;
const ACCESS_CONTROLS = ["defaults", "opa", "opa-batched"] as const;

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Mcp-Session-Id",
};

function json(data: unknown, status = 200, extraHeaders: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", ...CORS_HEADERS, ...extraHeaders },
  });
}

// --- Stateless AES-GCM sealing for OAuth state, auth codes, and bearer tokens ---

async function deriveKey(secret: string): Promise<CryptoKey> {
  const raw = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(secret));
  return crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

function b64uEncode(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64uDecode(s: string): Uint8Array {
  const pad = s.length % 4 === 0 ? "" : "=".repeat(4 - (s.length % 4));
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function seal(payload: Record<string, unknown>, secret: string): Promise<string> {
  const key = await deriveKey(secret);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plain = new TextEncoder().encode(JSON.stringify(payload));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plain));
  const combined = new Uint8Array(iv.length + ct.length);
  combined.set(iv, 0);
  combined.set(ct, iv.length);
  return b64uEncode(combined);
}

async function unseal<T = Record<string, unknown>>(token: string, secret: string): Promise<T | null> {
  try {
    const combined = b64uDecode(token);
    if (combined.length < 28) return null;
    const key = await deriveKey(secret);
    const pt = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: combined.slice(0, 12) },
      key,
      combined.slice(12),
    );
    const obj = JSON.parse(new TextDecoder().decode(pt)) as T & { exp?: number };
    if (obj.exp && Date.now() > obj.exp) return null;
    return obj;
  } catch {
    return null;
  }
}

async function sha256B64u(input: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(input));
  return b64uEncode(new Uint8Array(digest));
}

// --- MCP Tools ---

const TOOLS = [
  {
    name: "list_published_runs",
    description: "List published LakeDive benchmark runs from bench.lakedive.org (optionally filtered by benchmark, profile, or verified-only).",
    inputSchema: {
      type: "object",
      properties: {
        benchmark: { type: "string", enum: [...BENCHMARKS], description: "Filter by benchmark id." },
        profile: { type: "string", enum: [...PROFILES], description: "Filter by cluster profile." },
        verified_only: { type: "boolean", default: true, description: "Only return 100% verified runs." },
        limit: { type: "integer", minimum: 1, maximum: 50, default: 15 },
      },
    },
  },
  {
    name: "get_run_summary",
    description: "Fetch detailed configuration totals and per-query deltas for a published LakeDive run ID.",
    inputSchema: {
      type: "object",
      required: ["run_id"],
      properties: {
        run_id: { type: "string", description: "Run ID from list_published_runs." },
      },
    },
  },
  {
    name: "open_benchmark_issue",
    description: "Open a validated benchmark request issue on LakeDive/bench under the authenticated user's GitHub account. Publishing to bench.lakedive.org is controlled by maintainers via the `benchmark: publish` label.",
    inputSchema: {
      type: "object",
      required: ["baseline", "change", "benchmark", "description"],
      properties: {
        title: { type: "string", description: "Short issue title (e.g. 'Trino PR 24512: Iceberg pruning speedup')." },
        description: { type: "string", description: "Short description of what the change or optimization does (shown in reports)." },
        baseline: { type: "string", description: "Baseline target: release (484), pr-base:N, image:..., or github:owner/repo@ref." },
        change: { type: "string", description: "Change target: pr:N, github:owner/repo@branch, image:..., or release." },
        more_targets: { type: "string", description: "Optional space-separated extra targets." },
        benchmark: { type: "string", enum: [...BENCHMARKS], default: "tpch" },
        scale_factor: { type: "string", enum: ["1", "10", "100"], default: "1" },
        profile: { type: "string", enum: [...PROFILES], default: "gh-standard" },
        preset: { type: "string", enum: [...PRESETS], default: "standard" },
        layouts: { type: "string", description: "Comma-separated layouts (empty = benchmark default)." },
        queries: { type: "string", default: "all", description: "all, quick, tag:<name>, or comma-separated query ids." },
        match: { type: "string", description: "Optional regex filter over canonical SQL." },
        variants: { type: "string", enum: [...VARIANTS], default: "defaults" },
        access_control: { type: "string", enum: [...ACCESS_CONTROLS], default: "defaults" },
      },
    },
  },
];

function renderIssueBody(args: Record<string, unknown>): string {
  const val = (k: string, fallback = "_No response_") => {
    const v = args[k];
    return v === undefined || v === null || String(v).trim() === "" ? fallback : String(v).trim();
  };
  return [
    "### Baseline",
    "",
    val("baseline"),
    "",
    "### Change",
    "",
    val("change"),
    "",
    "### More targets",
    "",
    val("more_targets"),
    "",
    "### Benchmark",
    "",
    val("benchmark", "tpch"),
    "",
    "### Table layouts",
    "",
    val("layouts"),
    "",
    "### Scale factor",
    "",
    val("scale_factor", "1"),
    "",
    "### Cluster profile",
    "",
    val("profile", "gh-standard"),
    "",
    "### Repetitions",
    "",
    val("preset", "standard"),
    "",
    "### Queries",
    "",
    val("queries", "all"),
    "",
    "### Query filter",
    "",
    val("match"),
    "",
    "### Settings variants",
    "",
    val("variants", "defaults"),
    "",
    "### Access control",
    "",
    val("access_control", "defaults"),
    "",
    "### Publish results",
    "",
    args.publish === true ? "yes" : "no",
    "",
    "### What are you testing?",
    "",
    val("description"),
  ].join("\n");
}

async function handleToolCall(
  name: string,
  args: Record<string, unknown>,
  env: Env,
  githubToken: string | null,
): Promise<{ content: Array<{ type: "text"; text: string }>; isError?: boolean }> {
  if (name === "list_published_runs") {
    const res = await fetch(`${env.BENCH_SITE_URL}/data/runs.json`);
    if (!res.ok) return { isError: true, content: [{ type: "text", text: `Failed to fetch runs.json (${res.status})` }] };
    let runs = (await res.json()) as Array<Record<string, unknown>>;
    if (args.benchmark) runs = runs.filter((r) => r.benchmark_id === args.benchmark);
    if (args.profile) runs = runs.filter((r) => r.profile === args.profile);
    if (args.verified_only !== false) runs = runs.filter((r) => r.verified === true);
    const limit = Math.min(Math.max(Number(args.limit) || 15, 1), 50);
    return { content: [{ type: "text", text: JSON.stringify(runs.slice(0, limit), null, 2) }] };
  }

  if (name === "get_run_summary") {
    const runId = String(args.run_id || "").replace(/[^A-Za-z0-9._-]/g, "");
    if (!runId) return { isError: true, content: [{ type: "text", text: "Invalid run_id" }] };
    const res = await fetch(`${env.BENCH_SITE_URL}/runs/${encodeURIComponent(runId)}/result.json`);
    if (!res.ok) return { isError: true, content: [{ type: "text", text: `Run ${runId} not found (${res.status})` }] };
    const data = (await res.json()) as Record<string, unknown>;
    return {
      content: [{
        type: "text",
        text: JSON.stringify({
          run_id: data.run_id,
          name: data.name,
          started_at: data.started_at,
          benchmark: data.benchmark,
          machine: data.machine,
          configurations: (data.configurations as Array<Record<string, unknown>> || []).map((c) => ({
            id: c.id, version: c.version, layout: c.layout, variant: c.variant, start_error: c.start_error,
          })),
          report_url: `${env.BENCH_SITE_URL}/runs/${runId}/index.html`,
        }, null, 2),
      }],
    };
  }

  if (name === "open_benchmark_issue") {
    if (!githubToken) {
      return { isError: true, content: [{ type: "text", text: "SSO authentication (GitHub/GitLab) is required to open benchmark issues." }] };
    }
    const cfg = providerConfig(env);
    const title = String(args.title || `Benchmark: ${args.change} vs ${args.baseline} (${args.benchmark || "tpch"})`).slice(0, 150);
    const body = renderIssueBody(args);

    if (cfg.isGitLab) {
      const glRes = await fetch(`${cfg.gitlabBase}/api/v4/projects/${encodeURIComponent(cfg.gitlabProject)}/issues`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${githubToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ title, description: body, labels: "benchmark" }),
      });
      const glData = (await glRes.json()) as Record<string, unknown>;
      if (!glRes.ok) {
        return { isError: true, content: [{ type: "text", text: `GitLab API error (${glRes.status}): ${JSON.stringify(glData)}` }] };
      }
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            issue_number: glData.iid,
            url: glData.web_url,
            title: glData.title,
            note: "Issue opened under your GitLab account. A maintainer can approve and run it.",
          }, null, 2),
        }],
      };
    }

    const ghRes = await fetch(`https://api.github.com/repos/${cfg.githubRepo}/issues`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${githubToken}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "lakedive-mcp/0.1",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ title, body, labels: ["benchmark"] }),
    });
    const ghData = (await ghRes.json()) as Record<string, unknown>;
    if (!ghRes.ok) {
      return { isError: true, content: [{ type: "text", text: `GitHub API error (${ghRes.status}): ${JSON.stringify(ghData)}` }] };
    }
    return {
      content: [{
        type: "text",
        text: JSON.stringify({
          issue_number: ghData.number,
          url: ghData.html_url,
          title: ghData.title,
          note: "Issue opened under your GitHub account. The LakeDive bot will validate it in a few seconds.",
        }, null, 2),
      }],
    };
  }

  return { isError: true, content: [{ type: "text", text: `Unknown tool: ${name}` }] };
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS_HEADERS });
    const url = new URL(request.url);
    const origin = url.origin;

    // 1. OAuth 2.0 discovery metadata (RFC 9728 + RFC 8414) for MCP clients
    if (url.pathname === "/.well-known/oauth-protected-resource") {
      return json({
        resource: `${origin}/mcp`,
        authorization_servers: [origin],
        scopes_supported: ["public_repo", "read:user"],
      });
    }
    if (url.pathname === "/.well-known/oauth-authorization-server") {
      return json({
        issuer: origin,
        authorization_endpoint: `${origin}/authorize`,
        token_endpoint: `${origin}/token`,
        registration_endpoint: `${origin}/register`,
        response_types_supported: ["code"],
        grant_types_supported: ["authorization_code"],
        code_challenge_methods_supported: ["S256"],
        token_endpoint_auth_methods_supported: ["none"],
      });
    }

    // 2. Dynamic Client Registration (stateless)
    if (url.pathname === "/register" && request.method === "POST") {
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      return json({
        client_id: `lakedive-mcp-${crypto.randomUUID().slice(0, 8)}`,
        client_name: body.client_name || "MCP Client",
        redirect_uris: body.redirect_uris || [],
        grant_types: ["authorization_code"],
        response_types: ["code"],
        token_endpoint_auth_method: "none",
      }, 201);
    }

    // 3. OAuth Authorize -> GitHub or GitLab SSO
    if (url.pathname === "/authorize" && request.method === "GET") {
      const cfg = providerConfig(env);
      const redirectUri = url.searchParams.get("redirect_uri") || "";
      const clientState = url.searchParams.get("state") || "";
      const codeChallenge = url.searchParams.get("code_challenge") || "";
      if (!redirectUri) return json({ error: "invalid_request", error_description: "missing redirect_uri" }, 400);
      const state = await seal(
        { redirect_uri: redirectUri, client_state: clientState, code_challenge: codeChallenge, exp: Date.now() + 10 * 60_000 },
        env.TOKEN_SECRET,
      );
      const authUrl = new URL(cfg.authorizeUrl);
      authUrl.searchParams.set("client_id", cfg.clientId);
      authUrl.searchParams.set("redirect_uri", `${origin}/callback`);
      authUrl.searchParams.set("scope", cfg.scope);
      authUrl.searchParams.set("response_type", "code");
      authUrl.searchParams.set("state", state);
      return Response.redirect(authUrl.toString(), 302);
    }

    // 4. OAuth Callback -> mint encrypted authorization code
    if (url.pathname === "/callback" && request.method === "GET") {
      const cfg = providerConfig(env);
      const providerCode = url.searchParams.get("code") || "";
      const stateRaw = url.searchParams.get("state") || "";
      const state = await unseal<{ redirect_uri: string; client_state: string; code_challenge: string }>(stateRaw, env.TOKEN_SECRET);
      if (!providerCode || !state) return json({ error: "invalid_request", error_description: "invalid or expired state" }, 400);

      const tokenRes = await fetch(cfg.tokenUrl, {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({
          client_id: cfg.clientId,
          client_secret: cfg.clientSecret,
          code: providerCode,
          grant_type: "authorization_code",
          redirect_uri: `${origin}/callback`,
        }),
      });
      const tokenData = (await tokenRes.json()) as { access_token?: string; error?: string };
      if (!tokenData.access_token) return json({ error: "access_denied", error_description: tokenData.error || "OAuth failed" }, 401);

      const authCode = await seal(
        { gh_token: tokenData.access_token, code_challenge: state.code_challenge, exp: Date.now() + 5 * 60_000 },
        env.TOKEN_SECRET,
      );
      const back = new URL(state.redirect_uri);
      back.searchParams.set("code", authCode);
      if (state.client_state) back.searchParams.set("state", state.client_state);
      return Response.redirect(back.toString(), 302);
    }

    // 5. Token exchange (PKCE S256 verified)
    if (url.pathname === "/token" && request.method === "POST") {
      const form = await request.formData().catch(() => null);
      const code = String(form?.get("code") || "");
      const verifier = String(form?.get("code_verifier") || "");
      const payload = await unseal<{ gh_token: string; code_challenge?: string }>(code, env.TOKEN_SECRET);
      if (!payload) return json({ error: "invalid_grant" }, 400);
      if (payload.code_challenge) {
        const expected = await sha256B64u(verifier);
        if (expected !== payload.code_challenge) return json({ error: "invalid_grant", error_description: "PKCE mismatch" }, 400);
      }
      const accessToken = await seal({ gh_token: payload.gh_token, exp: Date.now() + 7 * 24 * 3600_000 }, env.TOKEN_SECRET);
      return json({ access_token: accessToken, token_type: "Bearer", expires_in: 7 * 24 * 3600 });
    }

    // 6. Streamable HTTP MCP Endpoint
    if (url.pathname === "/mcp" && request.method === "POST") {
      const authHeader = request.headers.get("Authorization") || "";
      let ghToken: string | null = null;
      if (authHeader.startsWith("Bearer ")) {
        const decrypted = await unseal<{ gh_token: string }>(authHeader.slice(7).trim(), env.TOKEN_SECRET);
        ghToken = decrypted?.gh_token ?? null;
      }
      const rpc = (await request.json().catch(() => null)) as { id?: unknown; method?: string; params?: Record<string, unknown> } | null;
      if (!rpc || !rpc.method) return json({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request" } }, 400);

      if (rpc.method === "initialize") {
        return json({
          jsonrpc: "2.0",
          id: rpc.id,
          result: {
            protocolVersion: "2025-03-26",
            capabilities: { tools: {} },
            serverInfo: { name: "lakedive-mcp", version: "0.1.0" },
          },
        });
      }
      if (rpc.method === "notifications/initialized") return new Response(null, { status: 202, headers: CORS_HEADERS });
      if (rpc.method === "tools/list") {
        return json({ jsonrpc: "2.0", id: rpc.id, result: { tools: TOOLS } });
      }
      if (rpc.method === "tools/call") {
        const toolName = String(rpc.params?.name || "");
        const toolArgs = (rpc.params?.arguments as Record<string, unknown>) || {};
        if (toolName === "open_benchmark_issue" && !ghToken) {
          return json(
            { jsonrpc: "2.0", id: rpc.id, error: { code: -32001, message: "GitHub SSO required" } },
            401,
            { "WWW-Authenticate": `Bearer resource_metadata="${origin}/.well-known/oauth-protected-resource"` },
          );
        }
        const result = await handleToolCall(toolName, toolArgs, env, ghToken);
        return json({ jsonrpc: "2.0", id: rpc.id, result });
      }
      return json({ jsonrpc: "2.0", id: rpc.id, error: { code: -32601, message: `Method not found: ${rpc.method}` } }, 404);
    }

    // 7. Health / info page
    return json({
      service: "LakeDive MCP Server",
      mcp_endpoint: `${origin}/mcp`,
      oauth_metadata: `${origin}/.well-known/oauth-protected-resource`,
      docs: "https://bench.lakedive.org",
    });
  },
};
