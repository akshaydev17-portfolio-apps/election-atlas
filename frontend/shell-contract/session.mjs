// `wrangler dev` sessions over the assembled site, in local workerd (no
// Cloudflare account): the atlas Worker (backend/wrangler.jsonc, which serves
// ../dist) alone or together with a site-shell. Used by contract.test.mjs,
// flags.test.mjs, notes-page.test.mjs and rollout.test.mjs and, when
// SITE_THEMES_DIR is set, by smoke.test.mjs.
import { spawn, spawnSync } from 'node:child_process';
import { createServer as createHttpServer, request } from 'node:http';
import { createServer } from 'node:net';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const frontend = join(here, '..');
const backend = join(frontend, '../backend');
const wrangler = join(frontend, 'node_modules/.bin/wrangler');

/** The atlas Worker as deployed: the assembled site in dist/, the SHELL binding. */
export const APP = join(backend, 'wrangler.jsonc');
/** Test only: a site-shell whose compose() always rejects. */
export const THROWING_SHELL = join(here, 'throwing-shell.jsonc');
/** Test only: the atlas Worker with a switch declaration of the test's own (fixtures/flags-proof.js). */
const PROOF_WORKER = join(here, 'fixtures/flags-proof.js');
/** Test only: the atlas Worker without its release-notes page (rollout.test.mjs). */
export const BEFORE_NOTES_WORKER = join(here, 'fixtures/before-notes.js');
/** The checkout of akshaydev17-portfolio-apps/site-themes named by SITE_THEMES_DIR, if any. */
export const siteThemes = process.env.SITE_THEMES_DIR ? resolve(process.env.SITE_THEMES_DIR) : null;
export const SHELL = siteThemes && join(siteThemes, 'shell/wrangler.jsonc');
/** The assembled site the atlas Worker serves (backend/build_site.py --out dist). */
export const DIST = join(frontend, '../dist');

const scratch = mkdtempSync(join(tmpdir(), 'atlas-shell-'));
process.on('exit', () => rmSync(scratch, { recursive: true, force: true }));

/** A port nothing on this machine is listening on right now. */
function freePort() {
  return new Promise((done, fail) => {
    const probe = createServer().once('error', fail);
    probe.listen(0, '127.0.0.1', () => {
      const { port } = probe.address();
      probe.close(() => done(port));
    });
  });
}

/** Drops // and /* *\/ comments outside strings, and trailing commas. */
function stripJsonc(text) {
  let out = '';
  for (let i = 0; i < text.length;) {
    if (text[i] === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"') j += text[j] === '\\' ? 2 : 1;
      out += text.slice(i, j + 1);
      i = j + 1;
    } else if (text.startsWith('//', i)) {
      const nl = text.indexOf('\n', i);
      i = nl === -1 ? text.length : nl;
    } else if (text.startsWith('/*', i)) {
      i = text.indexOf('*/', i) + 2;
    } else {
      out += text[i++];
    }
  }
  return out.replace(/,(\s*[}\]])/g, '$1');
}

/**
 * Where the site-shell under test links its shared files from composed pages:
 * its ASSET_BASE var, else compose's own default, as the atlas passes none.
 */
export function shellAssetBase() {
  return JSON.parse(stripJsonc(readFileSync(SHELL, 'utf8'))).vars?.ASSET_BASE ?? '/_site/';
}

/**
 * The deployed config with one thing changed by `change`, written to a scratch
 * file (its relative paths made absolute), so a test's variant of it can never
 * drift from what is deployed.
 */
function variantConfig(name, change) {
  const config = JSON.parse(stripJsonc(readFileSync(APP, 'utf8')));
  config.main = resolve(backend, config.main);
  config.assets.directory = resolve(backend, config.assets.directory);
  for (const part of [config, ...Object.values(config.env ?? {})]) {
    for (const db of part.d1_databases ?? []) db.migrations_dir = resolve(backend, db.migrations_dir);
  }
  change(config);
  const path = join(scratch, `${name}.json`);
  writeFileSync(path, JSON.stringify(config, null, 2));
  return path;
}

/** The deployed config minus its SHELL binding. */
export const unboundConfig = () => variantConfig('unbound', (config) => delete config.services);

/**
 * The deployed config, every binding of both environments as deployed, running
 * the test-only Worker that declares the test's own switches in place of
 * flags.json (fixtures/flags-proof.js).
 */
export const proofConfig = () => variantConfig('flags-proof', (config) => (config.main = PROOF_WORKER));

/**
 * The deployed config as one deployed version of the Worker: `tag` is what
 * `wrangler deploy --tag` gave the version, the commit. Local workerd's own
 * version binding has an empty tag, so VERSION is given here as a value of the
 * binding's shape, in both environments; `change` is whatever else this
 * version differs in (its assets, its rules).
 */
export const versionConfig = (name, tag, change = () => {}) => variantConfig(name, (config) => {
  for (const part of [config, ...Object.values(config.env ?? {})]) {
    delete part.version_metadata;
    part.vars = { ...part.vars, VERSION: { id: `local-${name}`, tag, timestamp: '2026-12-29T15:04:47.000Z' } };
  }
  change(config);
});

/** `wrangler dev` arguments that run every config's pre-prod environment (env.preprod). */
export const PREPROD = ['--env', 'preprod'];

// Where every session of this run keeps its local resources.
const STATE = join(scratch, 'state');

/**
 * Writes `values` (key to JSON value, or to a string written as it is) into
 * the local switch store `config` binds as FLAGS, in the environment `extra`
 * selects (PREPROD), for the sessions of this run. Local workerd only: the
 * wrangler command is given --local, and no test here holds a token.
 */
export function storeLocally(config, values, extra = []) {
  for (const [key, value] of Object.entries(values)) {
    const text = typeof value === 'string' ? value : JSON.stringify(value);
    const run = spawnSync(wrangler, ['kv', 'key', 'put', key, text, '--binding', 'FLAGS', '--local', '--persist-to', STATE, '-c', config, ...extra],
      { cwd: backend, env: { ...process.env, WRANGLER_SEND_METRICS: 'false' }, encoding: 'utf8' });
    if (run.status !== 0) throw new Error(`could not write ${key} to the local switch store:\n${run.stdout}${run.stderr}`);
  }
}

/**
 * Puts `file` under `key` into the local bucket named `bucket`, one `config`
 * binds in the environment `extra` selects, for the sessions of this run.
 * Local workerd only, like storeLocally.
 */
export function putLocally(config, bucket, key, file, extra = []) {
  const run = spawnSync(wrangler, ['r2', 'object', 'put', `${bucket}/${key}`, '--file', file, '--local', '--persist-to', STATE, '-c', config, ...extra],
    { cwd: backend, env: { ...process.env, WRANGLER_SEND_METRICS: 'false' }, encoding: 'utf8' });
  if (run.status !== 0) throw new Error(`could not put ${key} into the local bucket ${bucket}:\n${run.stdout}${run.stderr}`);
}

/**
 * Starts one `wrangler dev` over `configs` (the first is the Worker that
 * answers) and returns its origin, its log so far, and a stop function. `extra`
 * is more arguments for it (PREPROD). The dev registry is private to this run:
 * a site-shell left running by any other `wrangler dev` on the machine would
 * otherwise answer this session's binding.
 */
export async function startSession(configs, extra = []) {
  const [port, inspector] = [await freePort(), await freePort()];
  const args = ['dev', ...configs.flatMap((c) => ['-c', c]), ...extra, '--ip', '127.0.0.1', '--port', String(port),
    '--inspector-port', String(inspector), '--persist-to', STATE, '--log-level', 'info'];
  const env = { ...process.env, WRANGLER_SEND_METRICS: 'false', WRANGLER_REGISTRY_PATH: join(scratch, 'registry') };
  const child = spawn(wrangler, args, { cwd: backend, env, stdio: ['ignore', 'pipe', 'pipe'] });
  let log = '';
  child.stdout.on('data', (d) => (log += d));
  child.stderr.on('data', (d) => (log += d));
  const exited = new Promise((r) => child.on('exit', r));
  const stop = () => {
    child.kill('SIGTERM');
    return exited;
  };
  for (let i = 0; i < 120 && !/Ready on/.test(log); i++) await new Promise((r) => setTimeout(r, 500));
  if (!/Ready on/.test(log)) {
    await stop();
    throw new Error(`wrangler dev did not start:\n${log}`);
  }
  return { origin: `http://127.0.0.1:${port}`, log: () => log, stop };
}

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.txt': 'text/plain', '.woff2': 'font/woff2',
};

/** Answers `req` with the file under `root` its path names, the way the Worker's asset layer does: a directory serves its index.html. */
export function serveFile(root, req, res) {
  const url = new URL(req.url, 'http://x');
  const path = normalize(decodeURIComponent(url.pathname));
  let file = join(root, path);
  if (!file.startsWith(root)) { res.writeHead(400).end(); return; }
  if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
  if (!existsSync(file) || !statSync(file).isFile()) { res.writeHead(404).end('Not Found'); return; }
  res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' });
  res.end(readFileSync(file));
}

/**
 * The zone's routing in front of a local atlas Worker, for a browser: a server
 * (not yet listening) that answers site-shell's asset base
 * (akshayprabhakant.com/_site/*) from site-shell's own static files and hands
 * everything else to the Worker at `workerOrigin`.
 */
export function zoneFront(workerOrigin) {
  const assetBase = shellAssetBase();
  const shared = join(siteThemes, 'shell/public');
  return createHttpServer((req, res) => {
    if (req.url.startsWith(assetBase)) { serveFile(shared, req, res); return; }
    const upstream = request(new URL(req.url, workerOrigin), { method: req.method, headers: req.headers }, (up) => {
      res.writeHead(up.statusCode, up.headers);
      up.pipe(res);
    });
    upstream.on('error', (err) => res.destroy(err));
    req.pipe(upstream);
  });
}

/** Worker console output reaches wrangler's stdout a moment after the response. */
export async function logMatching(session, re) {
  for (let i = 0; i < 40 && !re.test(session.log()); i++) await new Promise((r) => setTimeout(r, 100));
  return session.log();
}
