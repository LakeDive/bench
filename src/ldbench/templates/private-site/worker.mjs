// The private site: a Cloudflare Worker in front of the static files of a LakeDive install.
//
// Every request runs this code before any file is read (assets.run_worker_first is true), on the custom domain and
// on any other address the Worker may get. Nothing is served without a valid Cloudflare Access token, and a missing
// or wrong setting refuses everything: the site is closed until the login works.
//
// The token is checked here and not only at Cloudflare's edge, because an Access application covers the addresses it
// was set up for and nothing else. (ctx.access is not available to Workers with static assets.)
// Rules: https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/

import { siteMcp } from './mcp.mjs'; // mcp/src/index.ts, copied here by `ldbench private-site`

const TEAM_RX = /^https:\/\/[a-z0-9][a-z0-9-]*\.cloudflareaccess\.com$/;
const AUD_RX = /^[0-9a-f]{64}$/;
const MAX_TOKEN = 16 * 1024;
const KEYS_TTL_MS = 10 * 60 * 1000; // how long the team's signing keys are kept
const KEYS_RETRY_MS = 30 * 1000; // a token with an unknown key refreshes the keys at most this often
const CLOCK_SKEW_S = 30; // only for "not yet valid"; an expired token is refused at once

const BASE_HEADERS = {
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Content-Type-Options': 'nosniff',
  'X-Robots-Tag': 'noindex, nofollow',
  'Referrer-Policy': 'same-origin',
  'Content-Security-Policy': "frame-ancestors 'self'",
};

// Flame graphs are HTML files a run produced, not part of the app. Without this, a script in one of them could read
// all results with the visitor's login. The sandbox gives the page an origin of its own: its scripts run, but the
// site's data stays out of reach.
const RUN_FILE_CSP = "sandbox allow-scripts; frame-ancestors 'self'";

/** Whether the path is a file a run produced. An unreadable path counts as one. */
function isRunFile(pathname) {
  try {
    return /^\/+(runs|u)\/+[^/]+\/+profiles(\/|$)/i.test(decodeURIComponent(pathname));
  } catch {
    return true;
  }
}

const text = (status, body, extra = {}) =>
  new Response(body + '\n', {
    status,
    headers: { ...BASE_HEADERS, 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store', ...extra },
  });

/** Refused; the reason goes to the Worker's log, never to the visitor. */
class Refused extends Error {
  constructor(reason, status = 403) {
    super(reason);
    this.status = status;
  }
}

function bytes(b64url) {
  if (!/^[A-Za-z0-9_-]+$/.test(b64url)) throw new Refused('malformed token');
  const bin = atob(b64url.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

function json(b64url) {
  let v;
  try {
    v = JSON.parse(new TextDecoder().decode(bytes(b64url)));
  } catch {
    throw new Refused('malformed token');
  }
  if (!v || typeof v !== 'object' || Array.isArray(v)) throw new Refused('malformed token');
  return v;
}

// Only finished results are shared between requests: a Worker must not await another request's I/O.
let cache = { team: '', keys: new Map(), at: 0 };

async function fetchKeys(team) {
  // 'manual': a redirect is not ok, so it is refused below (Workers do not take 'error' here)
  const res = await fetch(`${team}/cdn-cgi/access/certs`, { redirect: 'manual' });
  if (!res.ok) throw new Refused(`signing keys: HTTP ${res.status}`, 503);
  const set = await res.json();
  const keys = new Map();
  for (const k of Array.isArray(set?.keys) ? set.keys : []) {
    if (k?.kty !== 'RSA' || !k.kid || (k.alg && k.alg !== 'RS256') || (k.use && k.use !== 'sig')) continue;
    keys.set(
      k.kid,
      await crypto.subtle.importKey(
        'jwk',
        { kty: 'RSA', n: k.n, e: k.e, alg: 'RS256', ext: true },
        { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
        false,
        ['verify'],
      ),
    );
  }
  if (!keys.size) throw new Refused('signing keys: none usable', 503);
  cache = { team, keys, at: Date.now() };
}

async function signingKey(team, kid) {
  const age = Date.now() - cache.at;
  if (cache.team !== team || age > KEYS_TTL_MS || (!cache.keys.has(kid) && age > KEYS_RETRY_MS)) await fetchKeys(team);
  const key = cache.keys.get(kid);
  if (!key) throw new Refused('unknown signing key');
  return key;
}

/** Throws unless the request carries a valid token of this install's Access application. */
export async function requireLogin(request, env) {
  const team = env.ACCESS_TEAM_DOMAIN;
  const aud = env.ACCESS_AUD;
  if (typeof team !== 'string' || !TEAM_RX.test(team) || typeof aud !== 'string' || !AUD_RX.test(aud)) {
    throw new Refused('ACCESS_TEAM_DOMAIN or ACCESS_AUD is missing or wrong', 503);
  }
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token) throw new Refused('no token');
  const parts = token.split('.');
  if (token.length > MAX_TOKEN || parts.length !== 3) throw new Refused('malformed token');
  const header = json(parts[0]);
  const claims = json(parts[1]);
  if (header.alg !== 'RS256' || typeof header.kid !== 'string' || header.crit !== undefined) {
    throw new Refused('unexpected token header');
  }
  // The claims are checked first only to save work; none of them counts before the signature is verified below.
  if (claims.iss !== team) throw new Refused('wrong issuer');
  if (!(Array.isArray(claims.aud) ? claims.aud : [claims.aud]).includes(aud)) throw new Refused('wrong audience');
  const now = Date.now() / 1000;
  if (typeof claims.exp !== 'number' || claims.exp <= now) throw new Refused('expired');
  if (claims.nbf !== undefined && !(typeof claims.nbf === 'number' && claims.nbf <= now + CLOCK_SKEW_S)) {
    throw new Refused('not valid yet');
  }
  const ok = await crypto.subtle.verify(
    'RSASSA-PKCS1-v1_5',
    await signingKey(team, header.kid),
    bytes(parts[2]),
    new TextEncoder().encode(`${parts[0]}.${parts[1]}`),
  );
  if (!ok) throw new Refused('bad signature');
}

export default {
  async fetch(request, env) {
    try {
      await requireLogin(request, env);
    } catch (e) {
      const status = e instanceof Refused ? e.status : 503;
      console.log(JSON.stringify({ event: 'refused', status, reason: String(e?.message || e).slice(0, 200) }));
      return status === 403
        ? text(403, 'This site is private. Sign in through Cloudflare Access to read it.')
        : text(503, 'This site is private and its login is not working. The Worker log says why.');
    }
    const { origin, pathname } = new URL(request.url);
    // The MCP server for AI agents reads the same files with the same login: Access signs an agent in (Managed OAuth)
    // and adds the same token. A web page of another site must not use the visitor's login for it.
    if (pathname === '/mcp') {
      const from = request.headers.get('Origin');
      if (from !== null && from !== origin) return text(403, 'Not for other web sites.');
      const res = await siteMcp(request, env);
      for (const [k, v] of Object.entries({ ...BASE_HEADERS, 'Cache-Control': 'no-store' })) res.headers.set(k, v);
      return res;
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') return text(405, 'Read only.', { Allow: 'GET, HEAD' });
    // No API here: say so instead of answering with the app's index.html.
    if (/^\/(api|mcp)(\/|$)/.test(pathname)) return text(404, 'Not found.');
    const res = await env.ASSETS.fetch(request);
    const out = new Response(res.body, res);
    out.headers.delete('Access-Control-Allow-Origin');
    for (const [k, v] of Object.entries(BASE_HEADERS)) out.headers.set(k, v);
    if (isRunFile(pathname)) out.headers.set('Content-Security-Policy', RUN_FILE_CSP);
    // the browser may keep a copy but asks again every time, so a signed-out visitor gets nothing from the cache
    out.headers.set('Cache-Control', 'private, no-cache');
    return out;
  },
};
