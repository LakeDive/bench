# AI agents (MCP)

Connect your AI coding agent to the LakeDive MCP server. It can then request benchmarks of your change, read the
verified results, compare query plans and find what got faster or slower.

- Hosted: `https://bench.lakedive.org/mcp`, sign in with GitHub.
- Your own install: `https://<your site>/mcp`, sign in with your GitLab ([install](install.md)).
- Your private site on Cloudflare: `https://<your site>/mcp`, sign in with its Cloudflare login, read only
  ([install](install.md#connect-ai-agents)).

Your client opens the sign-in by itself the first time. Requests are opened under your own account, and you see
only your own unpublished runs.

## Connect your client

**Claude Code:**

```bash
claude mcp add --transport http lakedive https://bench.lakedive.org/mcp
```

**VS Code or GitHub Copilot** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "lakedive": { "type": "http", "url": "https://bench.lakedive.org/mcp" }
  }
}
```

**Cursor** (`.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "lakedive": { "url": "https://bench.lakedive.org/mcp" }
  }
}
```

**OpenAI Codex CLI** (`~/.codex/config.toml`):

```toml
[mcp_servers.lakedive]
url = "https://bench.lakedive.org/mcp"
```

## What the agent can do

| to | tools |
|---|---|
| learn the benchmarks and their 218 queries | `list_benchmarks`, `get_benchmark_details`, `get_query_details`, `search_queries_catalog` |
| read published runs | `list_published_runs`, `list_community_prs`, `get_run_summary`, `compare_configs` |
| find the cause of a change | `get_query_plan_diff`, `get_run_profiling`, `get_query_profile`, `explore_query_changes` |
| request a benchmark and follow it | `open_benchmark_issue`, `open_jmh_issue`, `list_my_benchmark_requests`, `get_my_benchmark_request` |

The same reviewed profiles and measurement rules apply to agents and people, so an agent cannot tune the benchmark
to flatter its change. Every tool and how sign-in works: [mcp/README.md](../mcp/README.md).

## On your own install

With GitLab, agents need sign-in, which you turn on once: create a GitLab OAuth application (Admin → Applications,
or the group's Settings → Applications) with the redirect URI `https://<your site>/callback` and the scopes `api`
and `read_user`. Then set `oauth.clientId` and `oauth.clientSecret` in the Helm values (or `OAUTH_CLIENT_ID` and
`OAUTH_CLIENT_SECRET` in the Compose `.env`, with `TOKEN_SECRET` set to a random string such as the output of
`openssl rand -hex 32`). Without it the site works, but agents cannot connect.
