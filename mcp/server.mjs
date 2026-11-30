/**
 * On-prem Node 22 HTTP adapter for the LakeDive MCP server (works with GitLab or GitHub SSO).
 */
import http from "node:http";
import worker from "./dist/index.js";

const PORT = Number(process.env.PORT || 8787);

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
  const webRes = await worker.fetch(webReq, process.env);
  res.writeHead(webRes.status, Object.fromEntries(webRes.headers.entries()));
  const buf = Buffer.from(await webRes.arrayBuffer());
  res.end(buf);
});

server.listen(PORT, () => console.log(`LakeDive MCP listening on :${PORT} (provider=${process.env.PROVIDER || "github"})`));
