/**
 * The progress database (live progress of running benchmarks, /api/progress) for the on-prem Node server.
 *
 * On Cloudflare the Worker uses the D1 database bound as PROGRESS_DB. On-prem, server.mjs opens a SQLite file with
 * Node's built-in node:sqlite and passes it as env.PROGRESS_DB with the small part of D1's API the Worker uses
 * (prepare, bind, first, run), so the same SQL runs in both:
 *   - with PROGRESS_DIR: `progress.sqlite` in that directory (mode 0600), kept across restarts of the server;
 *   - without it: an in-memory database, forgotten on restart (the MCP tools then fall back to the bot's comment).
 * A record holds the SHA-256 of the run token, never the token.
 */
import { chmodSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";

/** A D1-like wrapper around a node:sqlite database at `path` (":memory:" for one in memory). */
export function openProgressDb(path = ":memory:") {
  const db = new DatabaseSync(path);
  if (path !== ":memory:") chmodSync(path, 0o600);
  const statement = (sql, values = []) => ({
    bind: (...v) => statement(sql, v),
    first: async () => db.prepare(sql).get(...values) ?? null,
    run: async () => db.prepare(sql).run(...values),
    all: async () => ({ results: db.prepare(sql).all(...values) }),
  });
  return { prepare: (sql) => statement(sql), close: () => db.close(), path };
}

export function progressDb(env = process.env) {
  if (!env.PROGRESS_DIR) return openProgressDb();
  mkdirSync(env.PROGRESS_DIR, { recursive: true, mode: 0o700 });
  return openProgressDb(join(env.PROGRESS_DIR, "progress.sqlite"));
}
