// The login check of the private site's Worker, with real RS256 tokens. Run by tests/test_private_site.py, or:
//   node --test tests/private_site_worker.test.mjs
import assert from 'node:assert/strict';
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

// The deployed folder, with a stand-in for the MCP server (mcp/test/private.test.mjs tests the real one).
const DIR = mkdtempSync(join(tmpdir(), 'private-site-'));
after(() => rmSync(DIR, { recursive: true }));
copyFileSync(fileURLToPath(new URL('../src/ldbench/templates/private-site/worker.mjs', import.meta.url)), join(DIR, 'worker.mjs'));
writeFileSync(join(DIR, 'mcp.mjs'), "export const siteMcp = async () => new Response('MCP');");

const TEAM = 'https://example.cloudflareaccess.com';
const AUD = 'a'.repeat(64);
const ENV = { ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD };
const PATHS = ['/', '/index.html', '/assets/index-abc.js', '/data/index.json', '/runs/r1/result.json',
  '/runs/r1/profiles/q01.html', '/u/token123456/result.json', '/docs/install', '/no/such/page'];

const rsa = { name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' };
const team = await crypto.subtle.generateKey(rsa, true, ['sign', 'verify']);
const other = await crypto.subtle.generateKey(rsa, true, ['sign', 'verify']);
const jwk = async (pair, kid) => ({ ...(await crypto.subtle.exportKey('jwk', pair.publicKey)), kid, alg: 'RS256', use: 'sig' });
const JWKS = { keys: [await jwk(team, 'k1')] };

const b64 = (v) => Buffer.from(typeof v === 'string' ? v : JSON.stringify(v)).toString('base64url');
const now = () => Math.floor(Date.now() / 1000);
async function token(claims = {}, { header = {}, key = team.privateKey } = {}) {
  const head = b64({ alg: 'RS256', kid: 'k1', typ: 'JWT', ...header });
  const body = b64({ aud: [AUD], iss: TEAM, exp: now() + 600, iat: now(), nbf: now(), email: 'a@example.com', type: 'app', ...claims });
  const sig = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', key, new TextEncoder().encode(`${head}.${body}`));
  return `${head}.${body}.${Buffer.from(sig).toString('base64url')}`;
}

let worker, served, certs, certCalls;
beforeEach(async () => {
  // a fresh copy of the module: its key cache starts empty
  worker = (await import(`${join(DIR, 'worker.mjs')}?${Math.random()}`)).default;
  served = [];
  certCalls = [];
  certs = () => Response.json(JWKS);
  globalThis.fetch = async (url, init) => {
    // Workers throw on any other value than follow and manual, and a redirect must not be followed
    assert.equal(init?.redirect, 'manual');
    certCalls.push(String(url));
    return certs();
  };
  console.log = () => {};
});

const ASSETS = {
  fetch: async (req) => {
    served.push(new URL(req.url).pathname);
    return new Response('SECRET', { headers: { 'Access-Control-Allow-Origin': '*', 'Cache-Control': 'public, max-age=300', ETag: '"x"' } });
  },
};
const get = (path, jwt, { env = ENV, host = 'bench.example.com', headers = {}, ...init } = {}) =>
  worker.fetch(new Request(`https://${host}${path}`, { ...init, headers: { ...headers, ...(jwt ? { 'Cf-Access-Jwt-Assertion': jwt } : {}) } }),
    { ...env, ASSETS });
async function refused(res, status = 403) {
  assert.equal(res.status, status);
  assert.doesNotMatch(await res.text(), /SECRET/);
  assert.equal(res.headers.get('cache-control'), 'no-store');
  assert.deepEqual(served, [], 'no file may be read');
}

test('a valid token reads every kind of file, without open CORS or public caching', async () => {
  const jwt = await token();
  for (const p of PATHS) {
    const res = await get(p, jwt);
    assert.equal(res.status, 200, p);
    assert.equal(await res.text(), 'SECRET');
    assert.equal(res.headers.get('access-control-allow-origin'), null);
    assert.equal(res.headers.get('cache-control'), 'private, no-cache');
    assert.equal(res.headers.get('etag'), '"x"');
    assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
    assert.match(res.headers.get('content-security-policy'), /frame-ancestors 'self'/);
  }
  assert.deepEqual(certCalls, [`${TEAM}/cdn-cgi/access/certs`], 'the keys are fetched once');
});

test('files a run produced are sandboxed, the app is not', async () => {
  const jwt = await token();
  const csp = async (p) => (await get(p, jwt)).headers.get('content-security-policy');
  for (const p of ['/runs/r1/profiles/q01.html', '/runs/r1/profiles/a/b/q01.html', '/u/token123456/profiles/q01.html',
    '/runs/r1/%70rofiles/q01.html', '/run%73/r1/profiles/q01.html', '/runs/r1%2Fprofiles%2Fq01.html', '//runs//r1//profiles//q01.html',
    '/runs/r1/x/../profiles/q01.html', '/runs/r1/profiles/%ff.html']) {
    assert.equal(await csp(p), "sandbox allow-scripts; frame-ancestors 'self'", p);
  }
  for (const p of ['/', '/runs/r1', '/runs/r1/result.json', '/u/token123456', '/assets/index-abc.js']) {
    assert.doesNotMatch(await csp(p), /sandbox/, p);
  }
});

test('no token: every kind of file is refused, on every address', async () => {
  for (const host of ['bench.example.com', 'bench-private.example.workers.dev', 'abc123-bench-private.example.workers.dev']) {
    for (const p of PATHS) await refused(await get(p, null, { host }));
  }
  assert.deepEqual(certCalls, []);
});

test('a token elsewhere than in the Access header does not count', async () => {
  const jwt = await token();
  await refused(await get(`/?token=${jwt}`, null, {
    headers: { Cookie: `CF_Authorization=${jwt}`, Authorization: `Bearer ${jwt}`, 'Cf-Access-Authenticated-User-Email': 'a@example.com' },
  }));
});

test('wrong claims are refused', async () => {
  const bad = {
    'wrong audience': { aud: ['b'.repeat(64)] },
    'no audience': { aud: undefined },
    'audience prefix': { aud: [AUD.slice(0, 63)] },
    'wrong issuer': { iss: 'https://evil.cloudflareaccess.com' },
    'issuer with a slash': { iss: `${TEAM}/` },
    'no issuer': { iss: undefined },
    expired: { exp: now() - 1 },
    'no expiry': { exp: undefined },
    'expiry as text': { exp: String(now() + 600) },
    'not valid yet': { nbf: now() + 600 },
    'nbf as text': { nbf: 'soon' },
  };
  for (const [name, claims] of Object.entries(bad)) {
    await test(name, async () => refused(await get('/data/index.json', await token(claims))));
  }
});

test('an audience given as a string works', async () => {
  assert.equal((await get('/', await token({ aud: AUD }))).status, 200);
});

test('wrong signatures and headers are refused', async () => {
  const good = await token();
  const [h, , s] = good.split('.');
  const hmacKey = await crypto.subtle.importKey('raw', new TextEncoder().encode(JSON.stringify(JWKS.keys[0])), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const claims = good.split('.')[1];
  const hs = b64({ alg: 'HS256', kid: 'k1' });
  const hsSig = Buffer.from(await crypto.subtle.sign('HMAC', hmacKey, new TextEncoder().encode(`${hs}.${claims}`))).toString('base64url');
  const bad = {
    'signed by another key': await token({}, { key: other.privateKey }),
    'changed claims': `${h}.${b64({ aud: [AUD], iss: TEAM, exp: now() + 9999 })}.${s}`,
    'empty signature': `${h}.${claims}.`,
    'alg none': `${b64({ alg: 'none', kid: 'k1' })}.${claims}.`,
    'alg none with a signature': `${b64({ alg: 'none', kid: 'k1' })}.${claims}.${s}`,
    'alg HS256 with the public key': `${hs}.${claims}.${hsSig}`,
    'no key id': await token({}, { header: { kid: undefined } }),
    'unknown key id': await token({}, { header: { kid: 'k9' } }),
    'critical extension': await token({}, { header: { crit: ['x'] } }),
    'keys named by the token': await token({}, { header: { kid: 'k9', jku: 'https://evil.example/certs', jwk: await jwk(other, 'k9') }, key: other.privateKey }),
    'not a token': 'hello',
    'two parts': `${h}.${claims}`,
    'not base64': '%%.%%.%%',
    'not JSON': `${b64('x')}.${b64('y')}.${s}`,
    'JSON null': `${b64('null')}.${b64('null')}.${s}`,
    'too long': `${h}.${claims}.${'A'.repeat(20000)}`,
  };
  for (const [name, jwt] of Object.entries(bad)) await test(name, async () => refused(await get('/data/index.json', jwt)));
  assert.ok(certCalls.every((u) => u === `${TEAM}/cdn-cgi/access/certs`), 'keys come only from the configured team');
});

test('missing or wrong settings refuse even a valid token', async () => {
  const jwt = await token();
  for (const env of [{}, { ACCESS_TEAM_DOMAIN: TEAM }, { ACCESS_AUD: AUD }, { ...ENV, ACCESS_AUD: '' }, { ...ENV, ACCESS_AUD: 'undefined' },
    { ...ENV, ACCESS_TEAM_DOMAIN: '' }, { ...ENV, ACCESS_TEAM_DOMAIN: 'https://evil.example' },
    { ...ENV, ACCESS_TEAM_DOMAIN: `${TEAM}.evil.example` },
    { ...ENV, ACCESS_TEAM_DOMAIN: 'http://example.cloudflareaccess.com' }]) {
    await refused(await get('/', jwt, { env }), 503);
  }
  await refused(await get('/', await token({ aud: undefined, iss: undefined }), { env: {} }), 503);
  assert.deepEqual(certCalls, []);
});

test('when the signing keys cannot be read, everything is refused', async () => {
  const jwt = await token();
  for (const answer of [() => new Response('no', { status: 500 }), () => Response.json(JWKS, { status: 500 }),
    () => new Response(null, { status: 302, headers: { Location: 'https://evil.example/certs' } }), () => Response.json({ keys: [] }), () => new Response('<html>'),
    () => { throw new TypeError('network'); }, () => Response.json({ keys: [{ kty: 'oct', kid: 'k1', k: 'AAAA' }] })]) {
    certs = answer;
    await refused(await get('/', jwt), 503);
  }
});

test('a new signing key is picked up, but unknown keys do not cause a fetch each', async (t) => {
  assert.equal((await get('/', await token())).status, 200);
  served = [];
  const rotated = await token({ exp: now() + 6000 }, { header: { kid: 'k2' }, key: other.privateKey });
  certs = async () => Response.json({ keys: [...JWKS.keys, await jwk(other, 'k2')] });
  await refused(await get('/', rotated));
  await refused(await get('/', rotated));
  assert.equal(certCalls.length, 1);
  const real = Date.now;
  t.after(() => { Date.now = real; });
  Date.now = () => real() + 31_000;
  assert.equal((await get('/', rotated)).status, 200);
  assert.equal(certCalls.length, 2);
});

test('a signing key that was withdrawn stops working', async (t) => {
  const jwt = await token({ exp: now() + 6000 });
  assert.equal((await get('/', jwt)).status, 200);
  served = [];
  certs = async () => Response.json({ keys: [await jwk(other, 'k2')] });
  const real = Date.now;
  t.after(() => { Date.now = real; });
  Date.now = () => real() + 11 * 60_000;
  await refused(await get('/', jwt));
});

test('the MCP server needs the same login and refuses pages of other sites', async () => {
  const jwt = await token();
  const res = await get('/mcp', jwt, { method: 'POST' });
  assert.equal(await res.text(), 'MCP');
  assert.equal(res.headers.get('cache-control'), 'no-store');
  assert.equal((await get('/mcp', jwt, { method: 'POST', headers: { Origin: 'https://evil.example' } })).status, 403);
  for (const method of ['GET', 'POST', 'OPTIONS']) await refused(await get('/mcp', null, { method }));
  await refused(await get('/mcp', await token({ exp: now() - 1 }), { method: 'POST' }));
});

test('the site is read only and has no API', async () => {
  const jwt = await token();
  for (const method of ['POST', 'PUT', 'DELETE', 'OPTIONS']) {
    assert.equal((await get('/data/index.json', jwt, { method })).status, 405);
    await refused(await get('/data/index.json', null, { method }));
  }
  for (const p of ['/mcp/', '/mcp/x', '/api/auth/me']) assert.equal((await get(p, jwt)).status, 404);
  assert.deepEqual(served, []);
});
