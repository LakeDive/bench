/**
 * Progress records (live progress of running benchmarks, /api/progress) for the on-prem Node server.
 *
 * On Cloudflare the Worker keeps them in the ProgressRoom Durable Object. On-prem, server.mjs passes one of these
 * stores to the same code as env.PROGRESS_STORE:
 *   - fileStore(dir): one JSON file per issue in `dir` (PROGRESS_DIR), so a restart of the container keeps the
 *     records of runs still going; expired files are removed as new records are written.
 *   - memoryStore(): kept in this process (no PROGRESS_DIR); a restart forgets them and the MCP tools fall back to
 *     the bot's comment on the issue until the next run.
 * A record holds the SHA-256 of the run token, never the token, and the files are written with mode 0600.
 */
import { mkdir, readFile, readdir, rename, unlink, writeFile } from "node:fs/promises";
import { join } from "node:path";

const issueNumber = (issue) => {
  const n = Number(issue);
  if (!Number.isInteger(n) || n < 1) throw new Error(`bad issue number: ${issue}`);
  return n;
};

export function memoryStore() {
  const recs = new Map();
  return {
    async get(issue) {
      const rec = recs.get(issueNumber(issue));
      if (rec && rec.expires_at <= Date.now()) recs.delete(issueNumber(issue));
      return rec && rec.expires_at > Date.now() ? rec : null;
    },
    async put(issue, rec) {
      for (const [k, v] of recs) if (v.expires_at <= Date.now()) recs.delete(k);
      recs.set(issueNumber(issue), rec);
    },
  };
}

export function fileStore(dir) {
  const file = (issue) => join(dir, `issue-${issueNumber(issue)}.json`);
  let ready = null;
  const ensureDir = () => (ready ??= mkdir(dir, { recursive: true, mode: 0o700 }));
  async function sweep() {
    for (const name of await readdir(dir).catch(() => [])) {
      if (!/^issue-\d+\.json$/.test(name)) continue;
      const path = join(dir, name);
      try {
        const rec = JSON.parse(await readFile(path, "utf8"));
        if (!(rec?.expires_at > Date.now())) await unlink(path);
      } catch {
        await unlink(path).catch(() => {});
      }
    }
  }
  return {
    async get(issue) {
      let rec;
      try {
        rec = JSON.parse(await readFile(file(issue), "utf8"));
      } catch {
        return null;
      }
      if (rec?.expires_at > Date.now()) return rec;
      await unlink(file(issue)).catch(() => {});
      return null;
    },
    async put(issue, rec) {
      await ensureDir();
      const path = file(issue);
      const tmp = `${path}.${process.pid}.${Date.now()}.tmp`;
      await writeFile(tmp, JSON.stringify(rec), { mode: 0o600 });
      await rename(tmp, path);
      await sweep();
    },
  };
}

export function progressStore(env = process.env) {
  return env.PROGRESS_DIR ? fileStore(env.PROGRESS_DIR) : memoryStore();
}
