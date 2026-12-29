// Stand-in deployments for the sweep's tests: the assembled site served from a
// directory the way the Worker's asset layer serves it (a directory URL serves its
// index.html), optionally behind a stand-in for the Access sign-in gate, optionally
// with a stand-in for Cloudflare's edge in front of that gate, and optionally with
// some answers replaced, to break one thing at a time. One address is the Worker's
// and not the asset layer's: the manifest of the MP documents, read from the
// bucket (backend/src/mpdocs.js). Here it answers as the Worker does over a bucket
// no Harvester has published to, 204 with no body, unless `replace` gives it a
// manifest.
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';

/** Where the MP page asks which roster is published. */
export const MP_MANIFEST = '/elections/india/data/mp/v1/manifest.json';

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.txt': 'text/plain', '.woff2': 'font/woff2',
  '.webp': 'image/webp',
};

/**
 * Serve `root` on 127.0.0.1.
 *
 *   replace(path)  → { status, type, body, after } to answer that path with instead
 *                    (`after`: that many milliseconds late),
 *                    { drop: true } to close the connection without an answer, or null
 *   gate           → { headers, login }: a request must carry exactly these headers,
 *                    or it is redirected to `login`, as Access redirects to its sign-in
 *   edge({ path, headers })
 *                  → { status, headers, body } to answer with before the gate is
 *                    asked, as Cloudflare answers a client it refuses, or null
 *
 * Returns { origin, seen, close }: `seen` is every request's { method, path, headers }.
 */
export async function standIn(root, { replace = () => null, gate = null, edge = () => null } = {}) {
  root = normalize(root);
  const seen = [];
  const server = createServer((req, res) => {
    const url = new URL(req.url, 'http://x');
    seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers });
    const refused = edge({ path: url.pathname + url.search, headers: req.headers });
    if (refused) {
      res.writeHead(refused.status, { 'content-type': 'text/html; charset=UTF-8', ...refused.headers }).end(refused.body ?? '');
      return;
    }
    if (gate && !Object.entries(gate.headers).every(([k, v]) => req.headers[k] === v)) {
      res.writeHead(302, { location: gate.login }).end();
      return;
    }
    const swapped = replace(url.pathname);
    if (swapped?.drop) { req.socket.destroy(); return; }
    if (swapped) {
      setTimeout(() => res.writeHead(swapped.status, { 'content-type': swapped.type ?? 'application/json' }).end(swapped.body ?? ''), swapped.after ?? 0);
      return;
    }
    if (url.pathname === MP_MANIFEST) { res.writeHead(204).end(); return; }
    let file = join(root, normalize(decodeURIComponent(url.pathname)));
    if (!file.startsWith(root)) { res.writeHead(400).end(); return; }
    if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
    if (!existsSync(file) || !statSync(file).isFile()) { res.writeHead(404).end('Not Found'); return; }
    res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' });
    res.end(readFileSync(file));
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return {
    origin: `http://127.0.0.1:${server.address().port}`,
    seen,
    close: () => new Promise((r) => { server.closeAllConnections?.(); server.close(r); }),
  };
}

/** A server that only records what reaches it: "another host", or the sign-in page. */
export async function otherHost() {
  const seen = [];
  const server = createServer((req, res) => {
    seen.push({ path: req.url, headers: req.headers });
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }).end('<!doctype html><title>Sign in</title><p>Sign in</p>');
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return {
    origin: `http://127.0.0.1:${server.address().port}`,
    seen,
    close: () => new Promise((r) => { server.closeAllConnections?.(); server.close(r); }),
  };
}
