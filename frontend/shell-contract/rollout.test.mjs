// A deploy that has not reached every machine yet, in local workerd, and the
// deploy's own smoke check (backend/smoke.py) run against it over HTTP:
//
//   SITE_THEMES_DIR=/path/to/site-themes npm run test:rollout
//
// What it reproduces is CI run 52544794878. The merge that added
// /elections/release-notes/ was deployed to pre-prod, Cloudflare's API said the
// new version was running, and the smoke check began 0.8 seconds later. For a
// few seconds after a deploy a request can still be answered by the version
// before it, and the one request for the page only the new version has was:
// "FAIL 404 /elections/release-notes/ — expected 200", with every other line
// ok. No test had caught it, because every test ran one version at a time.
//
// So here there are two, both the Worker as deployed for pre-prod (env.preprod,
// its bindings, the real site-shell), each tagged with a commit as
// `wrangler deploy --tag` tags a version:
//
//   BEFORE  the version before the deploy: no release-notes page among its
//           assets, no rule for it, and a country list that does not link it
//   AFTER   the version the deploy made: the assembled site as it is
//
// and one address in front of both, which hands each request to one of them
// the way a test says: Cloudflare's machines while the deploy is on its way.
// The check is the script the deploy runs, unchanged, as a process of its own.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { BEFORE_NOTES_WORKER, DIST, PREPROD, SHELL, putLocally, siteThemes, startSession, versionConfig } from './session.mjs';

const BEFORE = '04543f3a00000000000000000000000000000000';
const AFTER = '61dfef9b00000000000000000000000000000000';
const short = (commit) => commit.slice(0, 12);
const COMMIT = 'x-atlas-commit';
const ROOT = '/elections/india/';
const LIST = '/elections/';
const NOTES = '/elections/release-notes/';
const NOTES_LINK = '<a href="/elections/release-notes/">Release notes</a>';
const SMOKE = new URL('../../backend/smoke.py', import.meta.url).pathname;
// The one bill PDF the check asks for: in the twin's local bucket, and in the manifest the check is given.
const PDF = Buffer.from('%PDF-1.4 the one bill of this test');
const PDF_KEY = 'data/state-legislation/IN-KA/bills/documents/rollout-bills.pdf';

const scratch = mkdtempSync(join(tmpdir(), 'atlas-rollout-'));
process.on('exit', () => rmSync(scratch, { recursive: true, force: true }));

let was, now, shell, data;
let started = [];
before(async () => {
  assert.ok(siteThemes, 'set SITE_THEMES_DIR to a checkout of akshaydev17-portfolio-apps/site-themes');
  assert.ok(existsSync(SHELL), `no site-shell config at ${SHELL}`);
  assert.ok(existsSync(join(DIST, 'elections/index.html')), 'no assembled site: run `npm run build` and backend/build_site.py first');

  // The site the version before served: this one without the page, and without the link to it.
  const site = join(scratch, 'site-before');
  cpSync(DIST, site, { recursive: true });
  const list = readFileSync(join(site, 'elections/index.html'), 'utf8');
  assert.ok(list.includes(NOTES_LINK), 'the country list links the release notes');
  writeFileSync(join(site, 'elections/index.html'), list.replaceAll(NOTES_LINK, ''));

  const configBefore = versionConfig('before', BEFORE, (config) => {
    config.main = BEFORE_NOTES_WORKER;
    config.assets.directory = site;
    config.assets.run_worker_first = config.assets.run_worker_first.filter((rule) => rule !== NOTES);
  });
  const configAfter = versionConfig('after', AFTER);

  const file = join(scratch, 'bill.pdf');
  writeFileSync(file, PDF);
  putLocally(configAfter, 'election-atlas-docs-preprod', PDF_KEY, file, PREPROD);
  data = join(scratch, 'data');
  mkdirSync(join(data, 'state-legislation/IN-KA/bills'), { recursive: true });
  writeFileSync(join(data, 'state-legislation/IN-KA/bills/manifest.json'), JSON.stringify({
    entries: [{ path: 'documents/rollout-bills.pdf', ok: true, bytes: PDF.length, sha256: createHash('sha256').update(PDF).digest('hex') }],
  }));

  const starting = await Promise.allSettled([
    startSession([configBefore, SHELL], PREPROD),
    startSession([configAfter, SHELL], PREPROD),
    startSession([SHELL], PREPROD), // /_site/, which on pre-prod is site-shell-preprod's own address
  ]);
  started = starting.flatMap((s) => (s.status === 'fulfilled' ? [s.value] : []));
  const failed = starting.find((s) => s.status === 'rejected');
  if (failed) throw failed.reason;
  [was, now, shell] = started;
});
// every session that did start, so one that did not never leaves the others running
after(() => Promise.all(started.map((s) => s.stop())));

/**
 * One address answered by two versions. `pick(path, asked)` names the version
 * that answers the `asked`-th request for `path` (its query included). A
 * redirect's Location is rewritten to this address, as the Worker builds it
 * from the address it was asked at.
 */
async function front(t, pick) {
  const seen = [];
  const server = createServer(async (req, res) => {
    seen.push(req.url);
    const version = pick(req.url, seen.filter((path) => path === req.url).length);
    try {
      const up = await fetch(`${version.origin}${req.url}`, { redirect: 'manual', headers: { 'user-agent': req.headers['user-agent'] ?? '' } });
      const headers = Object.fromEntries([...up.headers].filter(([name]) => !['content-encoding', 'content-length', 'transfer-encoding', 'connection'].includes(name)));
      if (headers.location) headers.location = headers.location.replace(version.origin, origin);
      res.writeHead(up.status, headers);
      res.end(Buffer.from(await up.arrayBuffer()));
    } catch (err) {
      res.writeHead(502).end(String(err));
    }
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const origin = `http://127.0.0.1:${server.address().port}`;
  t.after(() => new Promise((done) => server.close(done)));
  return { origin, seen, asked: (path) => seen.filter((p) => p === path).length };
}

/** The deploy's smoke check, as deploy.yml runs it for pre-prod, against `base`. */
function smoke(base, ...args) {
  const child = spawn('python3', [SMOKE, base, '--site', shell.origin, '--shell', 'preprod', '--data', data, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => (out += d));
  child.stderr.on('data', (d) => (out += d));
  return new Promise((done) => child.on('exit', (code) => done({ code, out })));
}

test('each version names its own commit in every answer of the Worker\'s: through site-shell, for a redirect, a PDF and a page it does not have', async () => {
  for (const [version, commit] of [[was, BEFORE], [now, AFTER]]) {
    for (const [path, status] of [[ROOT, 200], [LIST, 200], ['/elections/india/state/?s=IN-UP', 200], ['/elections?page=1', 308], [`${ROOT}${PDF_KEY}`, 200], [`${NOTES}nothing-here`, 404]]) {
      const res = await fetch(`${version.origin}${path}`, { redirect: 'manual' });
      assert.equal(res.status, status, path);
      assert.equal(res.headers.get(COMMIT), commit, path);
      if (status === 200 && !path.endsWith('.pdf')) assert.match(res.headers.get('x-site-shell') ?? '', /; app=atlas$/, `${path}: composed, and still named`);
      await res.arrayBuffer();
    }
  }
  // The page of run 52544794878: only the new version has it. The version before says so itself.
  const missing = await fetch(`${was.origin}${NOTES}`);
  assert.deepEqual([missing.status, missing.headers.get(COMMIT), await missing.text()], [404, BEFORE, '']);
  const served = await fetch(`${now.origin}${NOTES}`);
  assert.deepEqual([served.status, served.headers.get(COMMIT)], [200, AFTER]);
  assert.match(await served.text(), /<p class="none" data-release-notes>No release notes yet\.<\/p>/);
  assert.match(served.headers.get('x-site-shell') ?? '', /; app=atlas$/);
  // A file the Worker only passes on from the assets (the bill index, under the PDFs' prefix) is named, and not a byte of it changes.
  const index = 'data/state-legislation/IN-KA/bills/index.json';
  const passed = await fetch(`${now.origin}${ROOT}${index}`);
  assert.deepEqual([passed.status, passed.headers.get(COMMIT)], [200, AFTER]);
  assert.ok(Buffer.from(await passed.arrayBuffer()).equals(readFileSync(join(DIST, 'elections/india', index))), index);
  // What the check does not hold to a commit: the files the assets serve without running the Worker.
  for (const path of [`${ROOT}data/manifest.json`, `${ROOT}data/availability.json`, `${ROOT}data/results/ac/IN-UP/2022.json`, `${LIST}index.json`]) {
    const res = await fetch(`${now.origin}${path}`);
    assert.deepEqual([res.status, res.headers.get(COMMIT)], [200, null], path);
    await res.arrayBuffer();
  }
});

test('run 52544794878: the version before answers the one page only the new version has, and the check that knows no commit fails as it did', async (t) => {
  const f = await front(t, (path, asked) => (path === NOTES && asked === 1 ? was : now));
  const { code, out } = await smoke(f.origin);
  assert.equal(code, 1, out);
  assert.match(out, /^ok {3}\/elections\/ links the release notes$/m);
  assert.match(out, /^FAIL 404 \/elections\/release-notes\/ — expected 200$/m);
  assert.match(out, /^smoke: 1 failure\(s\)$/m);
});

test('the same deploy, the check told its commit: it waits for that commit, asks the page again, and passes; nothing the new version answered is asked twice', async (t) => {
  // The root reaches the version before once, then the release-notes page does.
  const f = await front(t, (path, asked) => ((path === ROOT || path === NOTES) && asked === 1 ? was : now));
  const { code, out } = await smoke(f.origin, '--commit', AFTER, '--wait', '60');
  assert.equal(code, 0, out);
  assert.match(out, new RegExp(`^ok {3}commit ${short(AFTER)} answers /elections/india/: 3 answers in a row, after 1 that did not name it over \\d+ s, the last of them commit ${short(BEFORE)}$`, 'm'));
  assert.match(out, new RegExp(`^late /elections/release-notes/ — first answered 404 by commit ${short(BEFORE)}; this deploy's commit answered at asking 2, \\d+ s later$`, 'm'));
  assert.match(out, /^ok {3}200 \/elections\/release-notes\/$/m);
  assert.match(out, /^ok {3}\/elections\/release-notes\/ carries PRE-PROD ribbon$/m);
  assert.match(out, /^smoke: 0 failure\(s\)$/m);
  assert.doesNotMatch(out, /^FAIL/m);
  assert.equal(f.asked(ROOT), 1 + 3 + 1, 'the version before once, the new one three times in a row, then the root as a page');
  assert.equal(f.asked(NOTES), 2);
  for (const path of new Set(f.seen)) if (path !== ROOT && path !== NOTES) assert.equal(f.asked(path), 1, path);
});

test('a deploy that never arrives: the check fails within its wait, names the commit that answers, and checks no page', async (t) => {
  const f = await front(t, () => was);
  const { code, out } = await smoke(f.origin, '--commit', AFTER, '--wait', '6');
  assert.equal(code, 1, out);
  assert.match(out, new RegExp(`^FAIL 200 /elections/india/ — answered by commit ${short(BEFORE)}, not by this deploy's commit ${short(AFTER)}, \\d+ s after this check began`, 'm'));
  assert.match(out, /No page was checked/);
  assert.deepEqual([...new Set(f.seen)], [ROOT]);
  assert.ok(f.seen.length >= 2 && f.seen.length <= 4, `asked ${f.seen.length} times in 6 s`);
});

test('the new version itself without the page: its own 404 is the answer, asked once, and the check fails at once', async (t) => {
  // Every request reaches the new version but the page's, which reaches a Worker tagged as the new version with the old site.
  const broken = await startSession([versionConfig('broken', AFTER, (config) => {
    config.main = BEFORE_NOTES_WORKER;
    config.assets.directory = join(scratch, 'site-before');
  }), SHELL], PREPROD);
  t.after(broken.stop);
  const f = await front(t, (path) => (path === NOTES ? broken : now));
  const started = Date.now();
  const { code, out } = await smoke(f.origin, '--commit', AFTER, '--wait', '60');
  assert.equal(code, 1, out);
  assert.match(out, /^FAIL 404 \/elections\/release-notes\/ — expected 200$/m);
  assert.equal(f.asked(NOTES), 1, 'no check passes by being repeated');
  assert.ok(Date.now() - started < 30_000, 'not waited on');
});
