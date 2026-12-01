# LakeDive MCP Server (`https://bench.lakedive.org/mcp`)

Stateless MCP server with **GitHub or GitLab OAuth (SSO) + PKCE**. Gives AI coding agents end-to-end access to LakeDive Bench so developers can research benchmarks & SQL queries, diagnose regressions & query plans, inspect their own unpublished runs, and submit new benchmark PR comparisons.

## Available MCP Tools (14)

### Benchmarks, Queries & SQL Catalog
- `list_benchmarks` — All benchmarks (`tpch`, `tpcds`, `clickbench`, `hierarchy`, `logistics`), plain-English intros, layouts, run counts, and all 24 SQL tags with meanings.
- `get_benchmark_details` — Tables, Iceberg layout details, named subsets, recent runs, and filtered queries (with optional canonical SQL).
- `get_query_details` — Plain-English explanation of what a query examines, SQL tags with meanings, canonical SQL, official release history (with plan-change markers), and related runs.
- `search_queries_catalog` — Search across all 218 queries by tag, description keyword, or SQL text.

### Published Runs, Comparisons & Diagnostics
- `list_published_runs` — Filter published runs by benchmark, profile, layout, kind, author/requester, PR #, free-text search, and sort order.
- `list_community_prs` — Ranked community PR & branch benchmarks.
- `get_run_summary` — Config totals (wall, CPU, input bytes, peak memory), geomean deltas, `config_diff`, and optional per-query metrics & executed SQL.
- `compare_configs` — Compare any two configurations (same-run or cross-run) on any Trino metric with per-SQL-tag geomean breakdown, top improvements/regressions, and a shareable compare URL.
- `get_query_plan_diff` — Fetch & diff Trino `EXPLAIN` plans for any query across configurations.
- `get_run_profiling` — Async-profiler flame graph URLs, top Trino operators by CPU, and JMX GC/storage counter deltas.
- `explore_query_changes` — Search all published per-query comparisons for largest speedups, regressions, and plan changes.

### Authenticated User's Unpublished Runs & Submissions (SSO Required)
- `list_my_benchmark_requests` — Lists **only** the signed-in user's own benchmark requests (including pending and unpublished runs).
- `get_my_benchmark_request` — Returns full bot validation feedback and unpublished `summary.md` results for an issue created by the signed-in user (rejects issues created by other users).
- `open_benchmark_issue` — Opens a validated benchmark request issue under the user's own GitHub/GitLab identity.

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
