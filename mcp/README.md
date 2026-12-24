# LakeDive MCP Server (`https://bench.lakedive.org/mcp`)

Stateless MCP server with **GitHub or GitLab OAuth (SSO) + PKCE**. Gives AI coding agents end-to-end access to LakeDive Bench so developers can research benchmarks & SQL queries, diagnose regressions & query plans, inspect their own unpublished runs, and submit new benchmark PR comparisons.

## Available MCP Tools (17)

### Benchmarks, Queries & SQL Catalog
- `list_benchmarks` — All benchmarks (`tpch`, `tpcds`, `clickbench`, `hierarchy`, `logistics`), plain-English intros, layouts, run counts, and all 24 SQL tags with meanings.
- `get_benchmark_details` — Tables, Iceberg layout details, named subsets, recent runs, and filtered queries (with optional canonical SQL).
- `get_query_details` — Plain-English explanation of what a query examines, SQL tags with meanings, canonical SQL, official release history (with plan-change markers), and related runs.
- `search_queries_catalog` — Search across all 218 queries by tag, description keyword, or SQL text.

### Published Runs, Comparisons & Diagnostics
- `list_published_runs` — Filter published runs by benchmark, profile, layout, kind, author/requester, PR #, free-text search, and sort order.
- `list_community_prs` — Ranked community PR & branch benchmarks.
- `get_run_summary` — Config totals (wall, CPU, input bytes, peak memory), geomean deltas, `config_diff`, and optional per-query metrics & executed SQL.
- `compare_configs` — Compare any two configurations (same-run or cross-run, published `run_a`/`run_b` or unlisted `share_token_a`/`share_token_b`) on any Trino metric with per-SQL-tag geomean breakdown, top improvements/regressions, and a shareable compare URL (published runs only).
- `get_query_plan_diff` — Fetch & diff Trino `EXPLAIN` plans for any query across configurations (published or unlisted runs).
- `get_run_profiling` — Async-profiler flame graph URLs, top Trino operators by CPU, and JMX GC/storage counter deltas, for a published (`run_id`) or unlisted (`share_token`) run that ran with profile mode. Lists the queries that have a query profile.
- `get_query_profile` — Where the time of one query went, in the [common format](../docs/query-profile.md) of every engine: findings with the numbers behind them, phases, the most expensive operators and stages, scans, storage requests and traffic (`run_id` or `share_token`, `query`, optional `config_id`).
- `explore_query_changes` — Search all published per-query comparisons for largest speedups, regressions, and plan changes.

### Load Tests & Workload Replays
Load tests (`kind: load`) and replays of a cluster's audit table (`kind: replay`) are runs like any other:
- `list_published_runs(kind="load" | "replay", workload_id=..., label=...)` lists them; runs with the same `workload_id` did the same work.
- `get_run_summary` / `get_unlisted_run_summary` return their levels (throughput, latency percentiles, queued time, failures, harness lag, cluster peaks, verdict), resource groups (limits, running/queued, time at limit, queued and wall percentiles, rejections), a replay's comparison with the original executions, the costliest SQL groups, the cluster profile and download URLs of `load.json` and the `events` / `telemetry` / `resource_groups` / `sql_groups` CSV files (`sections`, `level` narrow it).
- `compare_configs(run_a, run_b)` puts two load or replay runs side by side, with the cluster profile fields that differ. A level in which the engine restarted, or cancelled queries still ran, has `not_comparable` and no changes; for different engines `note` says how long their users wait between two queries.
- `open_benchmark_issue` requests them (`load_preset`; `replay_table`, `replay_from`, `replay_to`, `replay_filters`, `replay_speed`, `replay_multiplier`, `replay_identity`, `replay_source_from`, `replay_client_tags_from` on a profile that can replay).

### Authenticated User's Unpublished Runs & Submissions
- `list_my_benchmark_requests` — Lists **only** the signed-in user's own benchmark requests (including pending and unpublished runs); requests that may be running also carry `workflow_url` and `progress`.
- `get_my_benchmark_request` — Returns full bot validation feedback and unpublished `summary.md` results for an issue created by the signed-in user (rejects issues created by other users). While a run goes on: `status: running`, `workflow_url` and `progress` (phase, percent and count of query runs measured, round, configuration, query, elapsed and estimated remaining seconds), reported by the run itself to `/api/progress` on this server (or, without that, read from the bot's "Benchmark started" comment), so they are right even when a label is missing.
- `open_benchmark_issue` — Opens a validated benchmark request issue under the user's own GitHub/GitLab identity (`profile_mode: true` adds the profiled pass, `load_preset` runs a load test). Requests on `gh-standard` / `gh-distributed` start automatically.
- `open_jmh_issue` — Opens a JMH micro-benchmark request (GitHub only); it starts automatically and the results table is posted to the issue (read it with `get_my_benchmark_request`).

## Sign-in (required for every tool)

Every request to `/mcp` needs a bearer token; there are no anonymous tools. The server follows the MCP
authorization spec, so MCP clients (Claude, VS Code, Cursor, Codex and others) find and run the sign-in by themselves:

1. A request without a token gets `401` with
   `WWW-Authenticate: Bearer resource_metadata="https://bench.lakedive.org/.well-known/oauth-protected-resource/mcp", scope="mcp"`.
2. Protected resource metadata (RFC 9728) at `/.well-known/oauth-protected-resource/mcp` (also at the root) names
   this server as the authorization server; its metadata (RFC 8414) is at `/.well-known/oauth-authorization-server`.
3. The client registers at `/register` (RFC 7591). Registration is stateless: the redirect URIs are sealed into the
   `client_id`. Redirect URIs must be `https`, `http` on a loopback address (any port), or an app's own scheme
   (`vscode:`, `cursor:`).
4. `/authorize` checks the redirect URI against the registration, requires PKCE with `S256`, accepts the `resource`
   parameter (RFC 8707) only for this server's `/mcp`, and shows a consent page that names the client and where the
   browser goes back to. Only after **Continue with GitHub/GitLab** does the browser go to the provider. (The MCP
   spec requires this consent for dynamically registered clients: without it, a crafted sign-in link could hand a
   person's GitHub token to whoever registered the client.)
5. `/token` exchanges the code (PKCE verified, same client and redirect URI) for an access token (1 hour) and a
   refresh token (30 days); `grant_type=refresh_token` gives new ones.

Tokens are bound to `https://<host>/mcp`. A refresh asks GitHub/GitLab whether it still accepts the sign-in and, where
the provider's token expires (GitLab: after two hours), renews it with the provider's refresh token; if the provider
refuses, the refresh answers `invalid_grant` and the client signs in again. While a token is in use, a `401` from
GitHub/GitLab turns into `401 invalid_token` on `/mcp` (instead of a tool error with "Bad credentials"), so clients
start a new sign-in. Access tokens issued before this version (7 days, no refresh token) keep working until they
expire.

`node test/oauth.test.mjs` (after compiling to `dist/`) tests discovery, registration, consent, PKCE, tokens,
refresh, provider revocation and GitLab token renewal.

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

## Live progress of running benchmarks (`/api/progress`)

| Call | Auth | |
| --- | --- | --- |
| `POST /api/progress/register` `{issue, token_sha256}` | CI OIDC token, audience `lakedive-bench-progress`: GitHub, a job of `benchmark.yml` on `main` of `GITHUB_REPO`; GitLab, a job of `GITLAB_PROJECT` on a protected ref | registers a per-run token (only its SHA-256 is kept); the run id and workflow link come from the OIDC token |
| `POST /api/progress/<issue>` | the run token | progress (`ldbench progress`, at most 4 KB, one update per 15 s; only checked fields are kept) |
| `GET /api/progress/<issue>` | the run token | the record without the hash (the trusted job mirrors it into the issue comment) |
| `POST /api/progress/<issue>/end` `{conclusion}` | CI OIDC token of the same run | forgets the token; the record is deleted an hour later |

Records expire eight hours after registration. Where they live:

- **Cloudflare:** the D1 database `lakedive-mcp-progress` (binding `PROGRESS_DB` in `wrangler.jsonc`), one table
  `progress` (one row per issue) that the Worker creates on first use. A Worker keeps nothing between requests, and
  two requests of one run can reach different machines, so the record lives in D1, which every request reads at once
  (read replication is off).
- **On-prem (`server.mjs`, `progress-db.mjs`):** the same table and the same SQL in a SQLite file,
  `PROGRESS_DIR/progress.sqlite` (mode 0600, the token's hash only), through Node's built-in `node:sqlite`; no
  database server. Without `PROGRESS_DIR` the database is in memory. The Helm chart sets `PROGRESS_DIR` on an
  `emptyDir` (kept across container restarts) or on `mcp.progress.existingClaim`, routes `/api/progress` to the
  server, and runs one replica. Set
  `LDBENCH_PROGRESS_SERVER` in `.gitlab-ci.yml` to the server's URL; when GitLab's external URL (the `iss` of its
  OIDC tokens) differs from `GITLAB_URL`, set `GITLAB_OIDC_ISSUER` (`mcp.gitlabOidcIssuer`). The bot uses the same
  CA bundle (`LDBENCH_CA_BUNDLE`) for the server as for GitLab.

`node test/private.test.mjs` tests the read-only server of a private site on Cloudflare (`siteMcp`, no sign-in of its
own: [install](../docs/install.md#connect-ai-agents)). `node test/progress.test.mjs` and `node test/onprem.test.mjs` (after compiling to `dist/`) test the API, the GitLab
OIDC checks, the SQLite file and the Node server; `mcp.yml` runs them before deploying.

## Who uses the server (usage per user)

The Worker writes one JSON line per request to `/mcp` and per sign-in or refresh, and nothing for anything else. Tokens are never
logged.

| `event` | When | Fields |
| --- | --- | --- |
| `mcp_request` | every request to `/mcp` | `login`, `auth` (`none` / `token` / `invalid_token` / `provider_revoked`), `client_id`, `http_method`, `method`, `tool`, `outcome`, `status`, `duration_ms`, `user_agent`; `client_name` / `client_version` on `initialize` |
| `mcp_token_issued` | an MCP client got tokens at `/token` | `login`, `grant` (`authorization_code` / `refresh_token`), `client_id`, `user_agent` |
| `browser_login` | a sign-in on the website | `login`, `provider` |

`login` is the GitHub (or GitLab) user name. Tokens issued from this version on carry it; older tokens are looked up
once per token and cached in memory. `client_id` is the first 10 characters of the SHA-256 of the bearer token, so two
clients of the same user show up separately.

To see usage per user: Cloudflare dashboard → **Workers & Pages → lakedive-mcp → Observability → Query builder**,
filter `event = mcp_request`, visualize **Count** grouped by `login` (add `tool` to see which tools each user calls,
or `outcome` to see failures). Save it as a query to reopen it in one click.

Logging is set in `wrangler.jsonc`: the Worker's own lines are kept unsampled, the automatic per-request invocation
log is off (it was most of the volume and stored the `Authorization` header), and traces are sampled at 1%.
