# LakeDive MCP Server (`mcp.lakedive.org`)

A stateless Cloudflare Worker implementing **Streamable HTTP MCP** with **GitHub OAuth (SSO) + PKCE** so AI coding agents can:
- Browse verified published runs (`list_published_runs`, `get_run_summary`) from `https://bench.lakedive.org`.
- Open validated benchmark request issues on `LakeDive/bench` (`open_benchmark_issue`) **under the authenticated user's own GitHub account**, with `publish` defaulting to `no` (strictly opt-in).

## Deploy (2 minutes)

1. Create a **GitHub OAuth App** under **LakeDive → Settings → Developer settings → OAuth Apps**:
   - **Homepage URL:** `https://lakedive.org`
   - **Authorization callback URL:** `https://mcp.lakedive.org/callback`
2. Set the Worker secrets and deploy:
   ```bash
   cd mcp
   npm install
   npx wrangler secret put GITHUB_CLIENT_ID
   npx wrangler secret put GITHUB_CLIENT_SECRET
   npx wrangler secret put TOKEN_SECRET   # any 32+ char random string
   npm run deploy
   ```
3. Point your MCP client (Claude, Codex, Antigravity, Cursor) to `https://mcp.lakedive.org/mcp` — it will automatically discover OAuth metadata and sign you in via GitHub SSO.
