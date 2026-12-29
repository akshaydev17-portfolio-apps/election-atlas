// The atlas's switch store and release-notes page in local workerd, with the
// real site-shell and no Cloudflare account: each test is `wrangler dev`
// sessions over the assembled site, the FLAGS binding a local key-value store
// the test writes itself. It needs what contract.test.mjs needs:
//
//   SITE_THEMES_DIR=/path/to/site-themes npm run test:flags
//
// Two Workers are run. The deployed one (backend/wrangler.jsonc as it is),
// whose flags.json declares no switch yet: its page can show a release's own
// lines and nothing else. And the test-only one (fixtures/flags-proof.js): the
// same Worker and bindings, handed the switches of fixtures/flags-proof.json,
// which exist for this test and never ship. That one proves what no unit test
// can: the OpenFeature SDK and the tool's provider running in workerd under
// the deployed config's compatibility settings, reading a real KV binding.
//
// What stays unproved until the first pre-prod deploy is in the README
// ("Feature switches and the release notes").
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { before, test } from 'node:test';
import { APP, DIST, PREPROD, SHELL, proofConfig, siteThemes, startSession, storeLocally } from './session.mjs';

const NOTES = '/elections/release-notes/';
const SWITCHES = '/elections/release-notes/proof-switches';
const PROOF = JSON.parse(readFileSync(new URL('./fixtures/flags-proof.json', import.meta.url), 'utf8'));
const NAMES = Object.keys(PROOF.flags);
const NONE = '<p class="none" data-release-notes>No release notes yet.</p>';
const RIBBON = /<style data-site-shell>[^<]*PRE-PROD[^<]*<\/style>/;

let build, builtPage;
before(() => {
  assert.ok(siteThemes, 'set SITE_THEMES_DIR to a checkout of akshaydev17-portfolio-apps/site-themes');
  assert.ok(existsSync(SHELL), `no site-shell config at ${SHELL}`);
  const file = join(DIST, 'elections/release-notes/index.html');
  assert.ok(existsSync(file), 'no assembled site: run `npm run build` and backend/build_site.py first');
  builtPage = readFileSync(file, 'utf8');
  build = JSON.parse(readFileSync(join(siteThemes, 'shell/generated/build.json'), 'utf8'));
});

async function session(t, configs, extra) {
  const s = await startSession(configs, extra);
  t.after(s.stop);
  return s;
}

const on = (...names) => ({ version: 1, flags: Object.fromEntries(names.map((n) => [n, { on: true, since: '2027-01-20T12:00:00Z', entry: 'x' }])), updated: '2027-01-20T12:00:00Z' });
const CHANGE = { date: '2027-01-12', kind: 'change', note: 'MP pages open for every seat.' };
// What each test that runs the twin puts in pre-prod's store: nothing on, and a line of its own.
const PREPROD_ONLY = { state: on(), 'release-notes': { entries: [{ ...CHANGE, note: 'Only pre-prod has this line.' }], updated: '2027-01-21T09:00:00Z' } };
// A line for every switch of the test, whatever its switch is: a store someone changed by hand.
const notes = () => ({
  entries: [...NAMES.map((flag) => ({ date: '2027-01-20', kind: 'feature', flag, note: PROOF.flags[flag].release_note })), CHANGE],
  updated: '2027-01-20T12:00:00Z',
});
/** The lines of the page's notes, in order; none when the page says there are none. */
const lines = (html) => [...(html.match(/<ol class="notes" data-release-notes>[\s\S]*?<\/ol>/)?.[0] ?? '').matchAll(/<ul>([\s\S]*?)<\/ul>/g)]
  .flatMap((m) => [...m[1].matchAll(/<li>([^<]*)<\/li>/g)].map((li) => li[1]));
const get = async (s, path, init) => {
  const res = await fetch(`${s.origin}${path}`, init);
  return { res, body: await res.text() };
};

// First, before any test writes a store: every session of this run shares one local state.
test('the deployed Worker: the release-notes page is the atlas\'s, composed by site-shell, linked from the country list, and says there are none yet', async (t) => {
  const s = await session(t, [APP, SHELL]);
  const { res, body } = await get(s, NOTES);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get('x-site-shell'), `${build.id}; app=atlas`);
  assert.equal(res.headers.get('etag'), null, 'the page changes without a deploy: no validator');
  assert.ok(body.includes(NONE), 'nothing is stored: the line the page was built with');
  assert.match(body, /<h1 id="h1">Release notes<\/h1>/);
  // the site path: the atlas as the current app, then this page as the trail's last crumb
  assert.match(body, /<a class="sp-app" href="\/elections\/" aria-current="true">/);
  assert.match(body, /<nav class="sp-trail" aria-label="Breadcrumb"><ol>[\s\S]*<li><span aria-current="page">Release notes<\/span><\/li><\/ol><\/nav>/);
  assert.doesNotMatch(body, /class="back"/, 'the page\'s own back link is replaced by the site path');
  // the built page plus what site-shell adds, and nothing of the Worker's own
  assert.equal(body.replace(/<site-slot name="site-path"[\s\S]*?<\/site-slot>/, ''), builtPage
    .replace('<meta charSet="utf-8"/>', `$&${build.inline}${build.scripts.map((f) => `<script defer src="/_site/${build.id}/${f}"></script>`).join('')}`)
    .replace(/<site-slot name="site-path"[\s\S]*?<\/site-slot>/, ''));

  assert.match((await get(s, '/elections/')).body, /<footer class="foot"><a href="\/">← Akshay Prabhakant<\/a><a href="\/elections\/release-notes\/">Release notes<\/a>/);
  // the address without its slash, and the file's own name, go to the one address
  for (const path of ['/elections/release-notes', '/elections/release-notes/index.html']) {
    const moved = await fetch(`${s.origin}${path}`, { redirect: 'manual' });
    assert.ok([301, 307, 308].includes(moved.status), `${path}: ${moved.status}`);
    assert.equal(new URL(moved.headers.get('location'), s.origin).pathname, NOTES, path);
  }
  // a path under it is nobody's page
  assert.equal((await fetch(`${s.origin}${NOTES}nothing-here`)).status, 404);
});

test('the deployed Worker: a release\'s line written to the live store shows on the live Worker only; the pre-prod twin reads its own store', async (t) => {
  // the live store holds a line, and the state and line of a switch flags.json does not declare
  storeLocally(APP, { state: on(...NAMES), 'release-notes': notes() });
  storeLocally(APP, PREPROD_ONLY, PREPROD);
  const live = await session(t, [APP, SHELL]);
  const pre = await session(t, [APP, SHELL], PREPROD);

  const served = await get(live, NOTES);
  assert.deepEqual(lines(served.body), [CHANGE.note], 'the release\'s own line; flags.json declares no switch, so no feature line can show');
  assert.doesNotMatch(served.body, /No release notes yet|PRE-PROD|Only pre-prod/);
  assert.match(served.body, /<p class="asof">Last updated <time datetime="2027-01-20">20 January 2027<\/time>\.<\/p>/);
  for (const name of NAMES) {
    for (const text of [name, PROOF.flags[name].description, PROOF.flags[name].release_note]) assert.equal(served.body.includes(text), false, text);
  }

  const twin = await get(pre, NOTES);
  assert.match(twin.body, RIBBON, 'composed by site-shell-preprod');
  assert.deepEqual(lines(twin.body), ['Only pre-prod has this line.'], 'the twin\'s own store, never the live one');
  assert.equal(twin.body.includes(CHANGE.note), false);
});

test('a switch of the test\'s own, in workerd: read through OpenFeature from the KV binding, with its dependency, and never named on the page', async (t) => {
  const config = proofConfig();
  // proof-chart is stored as on but needs proof-figures, which is not; proof-search is on.
  storeLocally(config, { state: on('proof-chart', 'proof-search'), 'release-notes': notes() });
  const held = await session(t, [config, SHELL]);
  const first = JSON.parse((await get(held, SWITCHES)).body);
  assert.deepEqual(Object.fromEntries(NAMES.map((n) => [n, first.read[n].value])), { 'proof-figures': false, 'proof-chart': false, 'proof-search': true });
  assert.deepEqual([first.read['proof-chart'].flagMetadata.cause, first.read['proof-chart'].flagMetadata.heldBy], ['dependency', 'proof-figures']);
  assert.deepEqual([first.wrongType.value, first.wrongType.errorCode], ['the default', 'TYPE_MISMATCH']);
  const page = await get(held, NOTES);
  assert.equal(page.res.status, 200);
  assert.equal(page.res.headers.get('x-site-shell'), `${build.id}; app=atlas`);
  assert.deepEqual(lines(page.body), [PROOF.flags['proof-search'].release_note, CHANGE.note], 'the one feature that is on, and the release\'s line');
  const all = page.body + JSON.stringify([...page.res.headers]);
  for (const off of ['proof-figures', 'proof-chart']) {
    for (const text of [off, PROOF.flags[off].description, PROOF.flags[off].release_note]) assert.equal(all.includes(text), false, `a switch that is off: ${text}`);
  }
  for (const name of NAMES) {
    for (const text of [name, PROOF.flags[name].description]) assert.equal(all.includes(text), false, `no switch is named or described: ${text}`);
  }
  await held.stop();

  // its dependency turned on: both read as on, and both lines show
  storeLocally(config, { state: on('proof-chart', 'proof-figures') });
  const both = await session(t, [config, SHELL]);
  const second = JSON.parse((await get(both, SWITCHES)).body);
  assert.deepEqual(Object.fromEntries(NAMES.map((n) => [n, second.read[n].value])), { 'proof-figures': true, 'proof-chart': true, 'proof-search': false });
  assert.deepEqual(lines((await get(both, NOTES)).body),
    [PROOF.flags['proof-figures'].release_note, PROOF.flags['proof-chart'].release_note, CHANGE.note]);
  await both.stop();

  // the same Worker as the pre-prod twin reads the twin's store, where nothing is on
  storeLocally(config, PREPROD_ONLY, PREPROD);
  const twin = await session(t, [config, SHELL], PREPROD);
  const third = JSON.parse((await get(twin, SWITCHES)).body);
  for (const name of NAMES) assert.equal(third.read[name].value, false, `${name} in pre-prod`);
  assert.deepEqual(lines((await get(twin, NOTES)).body), ['Only pre-prod has this line.']);
});

test('a store holding something unreadable, in workerd: every switch off, and the page served as built', async (t) => {
  const config = proofConfig();
  storeLocally(config, { state: 'this is not a state document', 'release-notes': 'nor is this a notes document' });
  const s = await session(t, [config, SHELL]);
  const { read } = JSON.parse((await get(s, SWITCHES)).body);
  for (const name of NAMES) assert.equal(read[name].value, false, name);
  const page = await get(s, NOTES);
  assert.equal(page.res.status, 200);
  assert.ok(page.body.includes(NONE));
  // the four atlas pages and the list do not depend on the store at all
  for (const path of ['/elections/', '/elections/india/', '/elections/india/state/?s=IN-UP']) {
    assert.equal((await fetch(`${s.origin}${path}`)).status, 200, path);
  }
});
