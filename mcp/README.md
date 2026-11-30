# LakeDive MCP Server (`https://bench.lakedive.org/mcp`)

Stateless MCP server with **GitHub or GitLab OAuth (SSO) + PKCE**. Lets AI coding agents browse verified runs and open validated benchmark issues under the user's real account.

## Hosted Deploy (Cloudflare Workers on `bench.lakedive.org/mcp`)

1. Create a **GitHub OAuth App** under **LakeDive → Settings → Developer settings → OAuth Apps**:
   - **Homepage URL:** `https://bench.lakedive.org`
   - **Authorization callback URL:** `https://bench.lakedive.org/callback`
2. Deploy:
   ```bash
   cd mcp && npm install
   npx wrangler secret put GITHUB_CLIENT_ID
   npx wrangler secret put GITHUB_CLIENT_SECRET
   npx wrangler secret put TOKEN_SECRET
   npm run deploy
   ```
3. Point your AI agent to **`https://bench.lakedive.org/mcp`**.
