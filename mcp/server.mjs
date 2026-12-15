/**
 * On-prem Node 22 HTTP adapter for the LakeDive MCP server (works with GitLab or GitHub SSO).
 *
 * With SITE_DIR set (the `lakedive-bench serve` command of the LakeDive image), the same port also serves the site:
 * the MCP routes go to the MCP server, everything else is a file from DATA_DIR (the site's data, built from the
 * results branch) or SITE_DIR (the UI), and the MCP server reads the data from DATA_DIR instead of over HTTP.
 */
import http from "node:http";
import { createReadStream } from "node:fs";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import worker from "./dist/index.js";
import { progressDb } from "./progress-db.mjs";

const PORT = Number(process.env.PORT || 8787);
const SITE_DIR = process.env.SITE_DIR || "";
const DATA_DIR = process.env.DATA_DIR || "";
// Live progress of running benchmarks (/api/progress): a SQLite file in PROGRESS_DIR, else an in-memory database.
const env = { ...process.env, PROGRESS_DB: progressDb(process.env) };

const MCP_PATHS = new Set(["/mcp", "/register", "/authorize", "/callback", "/token"]);
const isMcpPath = (p) => MCP_PATHS.has(p) || p.startsWith("/mcp/") || p.startsWith("/.well-known/") || p.startsWith("/api/");
const DATA_PATH = /^\/(data|runs|u)\//;

const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".webp": "image/webp", ".woff2": "font/woff2",
  ".csv": "text/csv; charset=utf-8", ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
  ".xml": "application/xml", ".webmanifest": "application/manifest+json",
};

/** The file for a URL path under one root, or null (never outside the root). */
async function fileUnder(root, urlPath) {
  if (!root) return null;
  let decoded;
  try {
    decoded = decodeURIComponent(urlPath);
  } catch {
    return null;
  }
  const full = path.resolve(root, "." + decoded);
  if (full !== root && !full.startsWith(path.resolve(root) + path.sep)) return null;
  try {
    const s = await stat(full);
    return s.isFile() ? full : null;
  } catch {
    return null;
  }
}

async function serveStatic(req, res, pathname) {
  const fromData = DATA_PATH.test(pathname) ? await fileUnder(DATA_DIR, pathname) : null;
  let file = fromData || (pathname !== "/" ? await fileUnder(SITE_DIR, pathname) : null);
  // data files that are missing are a 404; every other path is a page of the app
  if (!file && DATA_PATH.test(pathname) && /\.[a-z0-9]+$/i.test(pathname)) {
    res.writeHead(404, { "content-type": "text/plain" });
    return res.end("not found");
  }
  file = file || path.join(SITE_DIR, "index.html");
  const type = TYPES[path.extname(file).toLowerCase()] || "application/octet-stream";
  const headers = { "content-type": type };
  if (fromData) headers["cache-control"] = pathname.startsWith("/u/") ? "private, max-age=300" : "public, max-age=300";
  else if (pathname.startsWith("/assets/")) headers["cache-control"] = "public, max-age=31536000, immutable";
  else headers["cache-control"] = "no-cache";
  if (pathname.startsWith("/u/")) headers["x-robots-tag"] = "noindex, nofollow";
  res.writeHead(200, headers);
  if (req.method === "HEAD") return res.end();
  createReadStream(file).pipe(res);
}

// The MCP server reads the site's data with fetch(`${BENCH_SITE_URL}/data/...`): answer those from DATA_DIR.
if (SITE_DIR && DATA_DIR && process.env.BENCH_SITE_URL) {
  const site = process.env.BENCH_SITE_URL.replace(/\/+$/, "");
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (url.startsWith(site + "/")) {
      const p = new URL(url).pathname;
      if (DATA_PATH.test(p)) {
        const file = await fileUnder(DATA_DIR, p);
        if (!file) return new Response("not found", { status: 404 });
        const type = TYPES[path.extname(file).toLowerCase()] || "application/octet-stream";
        return new Response(await readFile(file), { status: 200, headers: { "content-type": type } });
      }
    }
    return realFetch(input, init);
  };
}

const server = http.createServer(async (req, res) => {
  const proto = req.headers["x-forwarded-proto"] || "http";
  const host = req.headers["x-forwarded-host"] || req.headers.host || `localhost:${PORT}`;
  const url = `${proto}://${host}${req.url || "/"}`;
  const pathname = new URL(url).pathname;
  if (SITE_DIR && (req.method === "GET" || req.method === "HEAD") && !isMcpPath(pathname)) {
    try {
      return await serveStatic(req, res, pathname);
    } catch (e) {
      res.writeHead(500, { "content-type": "text/plain" });
      return res.end("error");
    }
  }
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const body = chunks.length ? Buffer.concat(chunks) : undefined;
  const webReq = new Request(url, {
    method: req.method,
    headers: req.headers,
    body: req.method === "GET" || req.method === "HEAD" ? undefined : body,
  });
  const webRes = await worker.fetch(webReq, env);
  const outHeaders = {};
  for (const [k, v] of webRes.headers.entries()) {
    if (k.toLowerCase() !== "set-cookie") outHeaders[k] = v;
  }
  const setCookies = typeof webRes.headers.getSetCookie === "function" ? webRes.headers.getSetCookie() : [];
  if (setCookies.length) outHeaders["set-cookie"] = setCookies;
  res.writeHead(webRes.status, outHeaders);
  const buf = Buffer.from(await webRes.arrayBuffer());
  res.end(buf);
});

server.listen(PORT, () => console.log(
    `LakeDive ${SITE_DIR ? "site and MCP server" : "MCP"} listening on :${PORT} (provider=${process.env.PROVIDER || "github"}, progress ${process.env.PROGRESS_DIR ? `in ${env.PROGRESS_DB.path}` : "in memory"})`,
  ));
