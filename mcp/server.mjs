/**
 * On-prem Node 22 HTTP adapter for the LakeDive MCP server (works with GitLab or GitHub SSO).
 */
import http from "node:http";
import worker from "./dist/index.js";
import { progressStore } from "./progress-store.mjs";

const PORT = Number(process.env.PORT || 8787);
// Live progress of running benchmarks (/api/progress): on disk in PROGRESS_DIR, else in this process.
const env = { ...process.env, PROGRESS_STORE: progressStore(process.env) };

const server = http.createServer(async (req, res) => {
  const proto = req.headers["x-forwarded-proto"] || "http";
  const host = req.headers["x-forwarded-host"] || req.headers.host || `localhost:${PORT}`;
  const url = `${proto}://${host}${req.url || "/"}`;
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
    `LakeDive MCP listening on :${PORT} (provider=${process.env.PROVIDER || "github"}, progress ${process.env.PROGRESS_DIR ? `in ${process.env.PROGRESS_DIR}` : "in memory"})`,
  ));
