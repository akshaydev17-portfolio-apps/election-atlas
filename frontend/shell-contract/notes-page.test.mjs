// The release-notes page as a reader sees it, in a browser, once a release has a
// version: the atlas Worker in local workerd behind the real site-shell (no
// Cloudflare account), its FLAGS binding a local key-value store this test
// fills, and Chrome reading the page. It needs what flags.test.mjs needs, and a
// browser:
//
//   SITE_THEMES_DIR=/path/to/site-themes CHROME_PATH=<chrome binary> npm run test:notes
//
// The store is filled with fixtures/release-notes-v1.0.0.json: the document the
// portfolio-app tool wrote under "release-notes" at v9.0.0 (what v8.0.0 wrote,
// plus the "entry" and "after" fields v9.0.0 adds to every document) when these
// two commands were run, in this order, against the stores of its own test suite:
//
//   flags before-notes --env preprod --note "<each of the six lines>"
//   flags release --env preprod --sha <commit> --version v1.0.0 --note "Added a release notes page."
//
// So what is read here is the path from the store to the screen: the provider,
// the Worker's markup, site-shell and the page's stylesheet. The headings are
// the tool's (releaseNoteBlocks in backend/src/flags-provider.mjs) and the
// lines are the owner's, byte for byte. What the commands write to a real store
// on Cloudflare, only the first recording on pre-prod shows (README, "Feature
// switches and the release notes").
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import puppeteer from 'puppeteer-core';
import { APP, DIST, PREPROD, SHELL, siteThemes, startSession, storeLocally, zoneFront } from './session.mjs';

const NOTES = '/elections/release-notes/';
const V1 = JSON.parse(readFileSync(new URL('./fixtures/release-notes-v1.0.0.json', import.meta.url), 'utf8'));
const CHROME = process.env.CHROME_PATH
  ?? ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(existsSync);

// The lines the owner approved, exactly as written.
const ADDED = 'Added a release notes page.';
const BEFORE = [
  'The atlas covers India.',
  'The country list shows each country\'s latest national result and its V-Dem rating, and has a search.',
  'India has a national page, a page for each state, MP pages and MLA pages.',
  'India: every Lok Sabha seat on a state page opens its MP page, and an MP address that names no seat says so and lists the state\'s seats.',
  'Every page follows the theme chosen for the site and has the row of the site\'s apps at the top.',
  'Pages are laid out to a phone\'s width.',
];
const NONE = 'No release notes yet.';
const DESKTOP = { width: 1440, height: 900 };
const PHONES = [360, 390, 412].map((width) => ({ width, height: 800, isMobile: true, hasTouch: true, deviceScaleFactor: 3 }));

let browser;
before(async () => {
  assert.ok(siteThemes, 'set SITE_THEMES_DIR to a checkout of akshaydev17-portfolio-apps/site-themes');
  assert.ok(existsSync(SHELL), `no site-shell config at ${SHELL}`);
  assert.ok(existsSync(join(DIST, 'elections/release-notes/index.html')), 'no assembled site: run `npm run build` and backend/build_site.py first');
  assert.ok(CHROME, 'set CHROME_PATH to a Chrome binary');
  browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] });
});
after(() => browser?.close());

/**
 * One environment's Worker and site-shell behind the zone's routing, as a
 * browser reaches them: its origin. `extra` is PREPROD for the twin.
 */
async function site(t, extra) {
  const session = await startSession([APP, SHELL], extra);
  const front = zoneFront(session.origin);
  await new Promise((r) => front.listen(0, '127.0.0.1', r));
  t.after(async () => {
    front.close();
    await session.stop();
  });
  return `http://127.0.0.1:${front.address().port}`;
}

/** Opens the notes page at `origin` and reads what it shows, and what went wrong on the way. */
async function read(origin, viewport = DESKTOP) {
  const page = await browser.newPage();
  await page.setViewport(viewport);
  const problems = [];
  page.on('console', (m) => { if (m.type() === 'error') problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('requestfailed', (r) => problems.push(`failed: ${r.url()} ${r.failure()?.errorText}`));
  page.on('response', (r) => { if (r.status() >= 400 && r.url().startsWith(origin)) problems.push(`${r.status()}: ${r.url()}`); });
  await page.goto(origin + NOTES, { waitUntil: 'networkidle0' });
  await page.waitForSelector('main .log [data-release-notes]', { timeout: 15000 });
  const seen = await page.evaluate(() => {
    const box = (el) => { const r = el.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }; };
    // how many lines of the screen a text takes: one box for each
    const rows = (el) => { const range = document.createRange(); range.selectNodeContents(el); return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size; };
    const shown = (el) => { const cs = getComputedStyle(el); const r = el.getBoundingClientRect(); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
    const place = document.querySelectorAll('main .log [data-release-notes]');
    return {
      places: place.length,
      none: document.querySelector('main .log p.none')?.textContent ?? null,
      blocks: [...document.querySelectorAll('main .log ol.notes > li')].map((li) => {
        const heading = li.querySelector(':scope > h3');
        const lines = [...li.querySelectorAll(':scope > ul > li')];
        return {
          heading: heading?.textContent ?? null, headingRows: heading ? rows(heading) : 0, headingBox: heading && box(heading),
          lines: lines.map((line) => line.textContent), linesBox: box(li.querySelector(':scope > ul')),
          allShown: !!heading && shown(heading) && lines.every(shown),
          pastTheEdge: [heading, ...lines].filter((el) => el && el.getBoundingClientRect().right > innerWidth + 0.5).length,
        };
      }),
      asOf: document.querySelector('main .log p.asof')?.textContent ?? null,
      headings: [...document.querySelectorAll('main h1, main h2, main h3')].map((h) => `${h.tagName} ${h.textContent}`),
      text: document.body.innerText,
      ribbon: getComputedStyle(document.documentElement, '::before').content.includes('PRE-PROD'),
      scrollWidth: document.documentElement.scrollWidth, innerWidth,
    };
  });
  await page.close();
  return { ...seen, problems };
}

/** The blocks as `[heading, lines]` pairs: what a reader reads, top to bottom. */
const said = (seen) => seen.blocks.map((b) => [b.heading, b.lines]);
const V1_BLOCKS = [['v1.0.0 \u00b7 30 December 2026', [ADDED]], ['Before v1.0.0', BEFORE]];

// First, before any test writes a store: every session of this run shares one local state.
test('nothing recorded in either store, as right after a deploy: pre-prod\'s page and the live one both say there are no notes yet', async (t) => {
  for (const [name, extra] of [['live', []], ['pre-prod', PREPROD]]) {
    const seen = await read(await site(t, extra));
    assert.deepEqual(seen.problems, [], name);
    assert.deepEqual([seen.places, seen.none, seen.blocks.length, seen.asOf], [1, NONE, 0, null], name);
    assert.equal(seen.ribbon, name === 'pre-prod', `${name}: composed by its own site-shell`);
  }
});

test('the lines from before versions, recorded on pre-prod while no version is: the page still says there are no notes yet', async (t) => {
  // what `flags before-notes` alone leaves under "release-notes": the lines wait in the tool's
  // release record, which no page reads, until the first release recorded with a version
  storeLocally(APP, { 'release-notes': { version: 1, updated: '2026-12-30T09:00:00Z', entries: [] } }, PREPROD);
  const seen = await read(await site(t, PREPROD));
  assert.deepEqual(seen.problems, []);
  assert.deepEqual([seen.places, seen.none, seen.blocks.length], [1, NONE, 0]);
  for (const line of BEFORE) assert.equal(seen.text.includes(line), false, line);
});

test('pre-prod\'s store holds v1.0.0 and the lines from before versions: its page shows the two blocks, headed "v1.0.0 · 30 December 2026" and "Before v1.0.0", with the approved lines; the live page shows none of it', async (t) => {
  storeLocally(APP, { 'release-notes': V1 }, PREPROD);
  const preprod = await site(t, PREPROD);
  const live = await site(t, []);

  const seen = await read(preprod);
  assert.deepEqual(seen.problems, []);
  assert.equal(seen.ribbon, true, 'this is the twin');
  assert.deepEqual(said(seen), V1_BLOCKS, 'two blocks, in this order, each line exactly as approved');
  assert.deepEqual([seen.places, seen.none], [1, null], 'the notes stand where the line was');
  assert.equal(seen.text.includes(NONE), false);
  assert.equal(seen.asOf, 'Last updated 30 December 2026.');
  // the page's outline: its title, the section, then one heading for each block
  assert.deepEqual(seen.headings, ['H1 Release notes', 'H2 Changes', 'H3 v1.0.0 \u00b7 30 December 2026', 'H3 Before v1.0.0']);
  const [version, earlier] = seen.blocks;
  for (const [name, block] of [['v1.0.0', version], ['Before v1.0.0', earlier]]) {
    assert.ok(block.allShown, `${name}: its heading and every line are drawn`);
    assert.equal(block.headingRows, 1, `${name}: the heading is one line on a wide screen`);
    assert.ok(block.headingBox.right <= block.linesBox.left, `${name}: the heading stands beside its lines`);
    assert.equal(block.pastTheEdge, 0, name);
  }
  assert.ok(version.linesBox.bottom <= earlier.headingBox.top, 'the version is above what came before it');
  assert.equal(version.headingBox.left, earlier.headingBox.left, 'the headings share a column');
  assert.equal(version.linesBox.left, earlier.linesBox.left, 'and so do the lines');

  // the live Worker reads its own store, which holds nothing
  const other = await read(live);
  assert.deepEqual(other.problems, []);
  assert.deepEqual([other.ribbon, other.places, other.none, other.blocks.length, other.asOf], [false, 1, NONE, 0, null]);
  for (const line of [ADDED, ...BEFORE, 'v1.0.0']) assert.equal(other.text.includes(line), false, `the live page: ${line}`);
});

test('on a phone the two blocks are laid out to the screen\'s width: each heading above its lines, nothing past the edge', async (t) => {
  storeLocally(APP, { 'release-notes': V1 }, PREPROD);
  const preprod = await site(t, PREPROD);
  for (const viewport of PHONES) {
    const seen = await read(preprod, viewport);
    const at = `${viewport.width} px`;
    assert.deepEqual(seen.problems, [], at);
    assert.deepEqual(said(seen), V1_BLOCKS, at);
    assert.deepEqual([seen.scrollWidth, seen.innerWidth], [viewport.width, viewport.width], `${at}: the page lays out at the screen's width`);
    for (const block of seen.blocks) {
      assert.ok(block.allShown, `${at}: ${block.heading}`);
      assert.ok(block.headingBox.bottom <= block.linesBox.top, `${at}: ${block.heading} stands above its lines`);
      assert.equal(block.headingRows, 1, `${at}: ${block.heading} is one line`);
      assert.equal(block.pastTheEdge, 0, `${at}: ${block.heading}`);
      assert.ok(block.linesBox.width > viewport.width * 0.8, `${at}: the lines take the width of the screen`);
    }
  }
});

test('once live has recorded the release, the live page shows live\'s own blocks, with live\'s own day; pre-prod keeps its own', async (t) => {
  // live recorded v1.0.0 three days after the preview on pre-prod: the same lines, its own day
  const LIVE = { ...V1, updated: '2027-01-02T10:00:00Z', entries: V1.entries.map((entry) => ({ ...entry, date: '2027-01-02', released: '2027-01-02' })) };
  storeLocally(APP, { 'release-notes': LIVE });
  storeLocally(APP, { 'release-notes': V1 }, PREPROD);
  const live = await read(await site(t, []));
  assert.deepEqual(live.problems, []);
  assert.equal(live.ribbon, false);
  assert.deepEqual(said(live), [['v1.0.0 \u00b7 2 January 2027', [ADDED]], ['Before v1.0.0', BEFORE]]);
  assert.equal(live.asOf, 'Last updated 2 January 2027.');
  assert.equal(live.text.includes('30 December 2026'), false, 'nothing of pre-prod\'s record');
  const preprod = await read(await site(t, PREPROD));
  assert.deepEqual(said(preprod), V1_BLOCKS);
  assert.equal(preprod.text.includes('2 January 2027'), false, 'nothing of live\'s record');
});
