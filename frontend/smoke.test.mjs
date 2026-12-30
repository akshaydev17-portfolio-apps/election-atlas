// Browser smoke over the assembled site: node --test smoke.test.mjs   (npm run test:smoke)
//
//   SMOKE_DIST       the assembled static assets (backend/build_site.py --out), default ../dist
//   CHROME_PATH      a Chrome or Chromium binary (CI: /usr/bin/google-chrome)
//   SITE_THEMES_DIR  a checkout of akshaydev17-portfolio-apps/site-themes: serve the site through
//                    the atlas Worker and the real site-shell in `wrangler dev`
//                    instead (shell-contract/session.mjs; it serves ../dist), so
//                    every page is composed as in production, with /_site/*
//                    served from site-shell's own files as the zone route does
//
// Serves SMOKE_DIST the way the Worker's asset layer does (a directory URL serves
// its index.html), or the Worker itself with SITE_THEMES_DIR, and opens the
// country list, the release notes and the national, state, MP and MLA pages in a real browser. Each page must
// draw its content with zero console errors, no uncaught exception and no failed
// request: a page fetches only the files availability.json lists, so even a
// missing file never costs a 404.
// Every Lok Sabha seat on a state page is a link to its MP page, whether or not
// a fund or Lok Sabha record has been added for it: a click and the keyboard
// both open it, and an address that names no seat says so and lists the state's.
// Every legislature's state page draws its assembly map inside the map's own
// outline, filled with the latest result and credited to its publisher; an
// election held on a map since redrawn is drawn on that map; and an assembly
// seat opens its MLA page from its Lok Sabha seat's list.
// Every seat of both maps of every state page can be brought to a size a finger
// can land on with the map's own zoom, and Puducherry, whose territory lies in
// four parts far apart, is drawn as four named insets.
// On a phone (360, 390 and 412 px) every page must also lay out at exactly the
// screen's width, so the browser never zooms the whole page out.
// A roster is published for seven seats (ROSTER below: made-up members, in the
// shape the Parliament-record Harvester writes), as files of the static
// stand-in or, with SITE_THEMES_DIR, as objects of the Worker's local bucket,
// which the Worker then serves (backend/src/mpdocs.js). Those seven pages must
// name the roster's sitting member and party, or say the seat has none; every
// other seat's page, which the roster has no entry for, must be as it was.
// The Parliament record is published beside it (RECORD below, the documents of
// harvest/parliament.py with made-up figures): Wayanad's page must show its
// member's attendance, bills and questions from them, a seat whose documents are
// missing or another member's must say that section is not available right now,
// and a seat with no roster entry must say the record has not been added. The two
// seats with a record collected by hand show it where nothing is published for
// them (Bathinda), and the published one in its place where it is (Gorakhpur).
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join, normalize } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { APP, SHELL, putLocally, serveFile, shellAssetBase, siteThemes, startSession, zoneFront } from './shell-contract/session.mjs';
import { TAP } from './lib/mapview.ts';
import { REGIME_TIERS } from './lib/regime.ts';

const DIST = process.env.SMOKE_DIST ?? fileURLToPath(new URL('../dist/', import.meta.url));
const CHROME = process.env.CHROME_PATH
  ?? ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(existsSync);

/* ── the roster these tests publish ───────────────────────────────────────
   Eight seats of the map, by the map's ids, with made-up members: a seat whose
   member died (Shillong), one with two former members and nobody sitting
   (Srinagar), one filled at a by-election (Wayanad, under a party the atlas has
   an entry for), one the 2024 data holds no result for (Surat, under a party it
   has no entry for), one whose party the list leaves blank (Nanded), one whose party
   has only a short name (Tamluk), one more (Nagaon), and one the build has a
   record collected by hand for (Gorakhpur, under that file's member number).
   No real member's row is here. */
const ATLAS = '/elections/india/';
const MP_MANIFEST = `${ATLAS}data/mp/v1/manifest.json`;
const ROSTER_KEY = 'data/mp/v1/roster.0123456789ab.json';
const LIST_READ = '2026-12-30T21:17:05Z';      // 31 Dec 2026, 02:47 in India
const ROSTER = {
  schema: 'mp/v1', kind: 'roster', provenance: 'published',
  source: { publisher: 'sansad', url: 'https://sansad.in/api_ls/member?lang=en&loksabha=18&page=1&size=600', sha256: 'a'.repeat(64), fetched_at: LIST_READ },
  data: { loksabha: 18, seats: {
    S15_1: { sitting: null, others: [{ mpsno: 9002, name: 'Member Two', status: 'Died' }] },
    U08_2: { sitting: null, others: [{ mpsno: 9003, name: 'Member Three', status: 'Resigned' }, { mpsno: 9004, name: 'Member Four', status: 'Died' }] },
    S11_4: { sitting: { mpsno: 9010, name: 'Member Ten', party: { short: 'INC', name: 'Indian National Congress' } },
      others: [{ mpsno: 9009, name: 'Member Nine', status: 'Resigned' }] },
    S06_24: { sitting: { mpsno: 9020, name: 'D K Member-Twenty', party: { short: 'Made Up (X)', name: 'Made Up Party (X)' } }, others: [] },
    S13_16: { sitting: { mpsno: 9040, name: 'Member Forty', party: { short: '', name: '' } }, others: [] },
    S25_30: { sitting: { mpsno: 9050, name: 'Member Fifty', party: { short: 'MUP', name: '' } }, others: [] },
    S24_64: { sitting: { mpsno: 5144, name: 'Member Sixty', party: { short: 'BJP', name: 'Bharatiya Janata Party' } }, others: [] },
    S03_9: { sitting: { mpsno: 9030, name: 'Member Thirty', party: { short: 'BJP', name: 'Bharatiya Janata Party' } }, others: [] },
  } },
};
/* The Parliament record these tests publish, by kind: every figure made up.
   Wayanad's sitting member (9010) has questions in two documents, a row in both
   registers and two of the three bills; Surat's (9020) has no questions document
   and no row in a register; Nagaon's questions document is still the member's
   before (9031), as on the day after a by-election. */
const RECORD_READ = '2026-12-31T21:17:05Z';     // 1 Jan 2027 in India
const published = (kind, data) => ({ schema: 'mp/v1', kind, provenance: 'published',
  source: { publisher: 'sansad', url: 'https://sansad.in/api_ls/made-up', sha256: 'a'.repeat(64), fetched_at: RECORD_READ }, data });
const asked = (session, date, type, number) => ({ session, date, type, number, subject: `Made-up subject ${number}`, ministry: 'MADE-UP AFFAIRS',
  pdf: `https://sansad.in/getFile/loksabhaquestions/annex/made-up/${number}.pdf` });
const bill = (number, mpsno, status) => ({ number: String(number), year: 2026, title: `The Made-Up (Amendment) Bill, 2026 (${number})`, category: 'Ordinary Bill',
  ministry: 'MADE-UP AFFAIRS', introduced: '2026-12-24', status, text: `https://sansad.in/getFile/BillsTexts/made-up/${number}.pdf`, by: 'Somebody Shri', mpsno });
const MARKS = ['S', 'S*', 'S#', 'NS', 'NS@', 'NR'];
const RECORD = {
  bills: published('bills', { loksabha: 18, bills: [bill(11, 9010, 'Pending'), bill(12, 9010, 'Removed'), bill(13, null, 'Pending')] }),
  'attendance.open': published('attendance.open', { loksabha: 18, marks: MARKS, pending: ['2026-12-30'],
    sessions: [{ number: 9, dates: ['2026-12-21', '2026-12-22', '2026-12-23'] }], members: { 5144: '000', 9010: '030', 9030: '555' } }),
  'attendance.past': published('attendance.past', { loksabha: 18, marks: MARKS, pending: [],
    sessions: [{ number: 8, dates: ['2026-08-11', '2026-08-12'] }], members: { 5144: '00', 9010: '10', 9030: '55' } }),
  'questions/S11_4.open': published('questions/S11_4.open', { loksabha: 18, seat: 'S11_4', mpsno: 9010, sessions: [9],
    questions: [asked(9, '2026-12-22', 'UNSTARRED', 901), asked(9, '2026-12-24', 'STARRED', 21)] }),
  'questions/S11_4.past': published('questions/S11_4.past', { loksabha: 18, seat: 'S11_4', mpsno: 9010, sessions: [8],
    questions: [asked(8, '2026-08-12', 'UNSTARRED', 455)] }),
  'questions/S24_64.open': published('questions/S24_64.open', { loksabha: 18, seat: 'S24_64', mpsno: 5144, sessions: [9],
    questions: [asked(9, '2026-12-22', 'UNSTARRED', 601)] }),
  'questions/S24_64.past': published('questions/S24_64.past', { loksabha: 18, seat: 'S24_64', mpsno: 5144, sessions: [8],
    questions: [asked(8, '2026-08-12', 'STARRED', 602)] }),
  'questions/S03_9.open': published('questions/S03_9.open', { loksabha: 18, seat: 'S03_9', mpsno: 9031, sessions: [9],
    questions: [asked(9, '2026-12-22', 'UNSTARRED', 777)] }),
};
const recordKey = (kind) => `data/mp/v1/${kind}.0123456789ab.json`;
/* ── the fund record these tests publish ──────────────────────────────────
   The fund index (harvest/sets.py) and the documents it names for eight seats,
   in the shape the fund Harvester publishes (harvest/fund.py), with made-up
   members, works and amounts: an account in the sitting member's name
   (Wayanad), one in another name than the roster's (Nagaon), one for a seat
   nobody sits for (Srinagar), a seat the portal has no account for (Shillong),
   two accounts of which the second is the sitting member's (Nanded), a seat
   with no roster entry (Bathinda, Gorakhpur), and a seat whose document the
   index names and the bucket does not hold (Basirhat). Every other seat has no
   entry: no record of it has been published. No real row of the portal is here. */
const FUND_KEY = 'data/mp/v1/fund.0123456789ab.json';
const FUND_READ = '2027-01-02T20:43:10Z';      // 3 Jan 2027, 02:13 in India
const STAGES = ['Work Completed', 'Work partially Completed', 'Pending for Sanction', 'Physical Inspection'];
const fundAccount = (id, name, works) => ({
  id, name, name_on_works: works ? name : null, tenure: works ? { start: '2024-06-04', end: '2029-06-03' } : null,
  tiles: { allocated: 98000000, expenditure: 24500000, recommended: { works, rupees: works * 500000 }, sanctioned: { works: Math.ceil(works / 2), rupees: works * 200000 },
    completed: { works: Math.ceil(works / 4), rupees: works * 100000 }, calamity: { count: 0, rupees: 0 } },
  charts: {
    'Development Fund': { 'Allocated Limit': works * 500000, 'Available Limit': 98000000 - works * 500000 },
    'Location wise Development Work Recommendation': { Rural: works * 400000, Urban: works * 100000 },
    'Development Work Recommendation Status': { Unsanctioned: works * 300000, Completed: works * 100000, 'On Going': works * 100000 },
    'Work Category wise Development Work Recommendation': { 'Normal and Others': works * 500000, 'Repair and Renovation': 0 },
  },
  works: Array.from({ length: works }, (_, i) => ({
    id: id * 100 + i, category: 'Normal/Others', activity: 'made-up activity', description: `made-up work ${i + 1} of account ${id}`, agency: 'MADE UP AGENCY',
    letter_no: `LN/${i + 1}`, stage: STAGES[i % STAGES.length], recommended_amount: 500000, recommended_date: '02-Dec-2025', sanctioned_amount: null, sanctioned_date: null,
  })),
});
const FUND_SEATS = {
  S11_4: [fundAccount(7010, 'Smt MEMBER TEN(18th Lok Sabha)', 7)],
  S03_9: [fundAccount(7031, 'MEMBER THIRTY-ONE', 12)],     // every word of the roster's "Member Thirty" and one more: another name
  U08_2: [fundAccount(7004, 'MEMBER FOUR', 3)],
  S15_1: [],
  S13_16: [fundAccount(7039, 'Late MEMBER THIRTY-NINE', 2), fundAccount(7040, 'Shri MEMBER FORTY', 9)],
  S19_11: [fundAccount(7060, 'MEMBER SIXTY', 6)],
  S24_64: [fundAccount(7064, 'MEMBER SIXTY-FOUR', 4)],
};
const fundPartKey = (uid) => `data/mp/v1/fund/${uid}.${uid.replace(/\D/g, '').padEnd(12, 'a').slice(0, 12)}.json`;
const fundPart = (uid, accounts) => ({
  schema: 'mp/v1', kind: 'fund-seat', provenance: 'published',
  source: { publisher: 'mospi-mplads', url: 'https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getMpAndConstCombo', sha256: 'a'.repeat(64),
    fetched_at: FUND_READ, request: { method: 'POST', body: '{"const_combo":"1,2,"}' } },
  sources: [], data: { seat: uid, state: 'IN-XX', loksabha: 18, term: '18th Lok Sabha', portal: {}, accounts, empty: [] },
});
const worksOf = (accounts) => accounts.reduce((n, a) => n + a.works.length, 0);
const FUND_INDEX = {
  schema: 'mp/v1', kind: 'fund', provenance: 'published',
  source: { publisher: 'mospi-mplads', url: 'https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getStateData', sha256: 'b'.repeat(64),
    fetched_at: FUND_READ, request: { method: 'POST', body: '{}' } },
  sources: [],
  data: { loksabha: 18, term: '18th Lok Sabha', seats: {
    ...Object.fromEntries(Object.entries(FUND_SEATS).map(([uid, accounts]) => [uid, { key: fundPartKey(uid), content: 'e'.repeat(64), works: worksOf(accounts) }])),
    // the index names a document for Basirhat that the bucket does not hold
    S25_18: { key: fundPartKey('S25_18'), content: 'f'.repeat(64), works: 5 },
  } },
};
/* What the bucket holds, by key: the manifest, and the roster, the record documents and the fund index it names, and the
   fund documents the index names. */
const PUBLISHED = {
  'data/mp/v1/manifest.json': JSON.stringify({ schema: 'mp/v1', published_at: '2027-01-02T22:43:00Z', held: {},
    documents: { roster: { key: ROSTER_KEY, content: 'c'.repeat(64), sha256: 'd'.repeat(64), bytes: 0, fetched_at: LIST_READ },
      ...Object.fromEntries(Object.keys(RECORD).map((kind) => [kind, { key: recordKey(kind), content: 'c'.repeat(64), sha256: 'd'.repeat(64), bytes: 0, fetched_at: RECORD_READ }])),
      fund: { key: FUND_KEY, content: 'c'.repeat(64), sha256: 'd'.repeat(64), bytes: 0, fetched_at: FUND_READ } } }),
  [ROSTER_KEY]: JSON.stringify(ROSTER),
  ...Object.fromEntries(Object.entries(RECORD).map(([kind, doc]) => [recordKey(kind), JSON.stringify(doc)])),
  [FUND_KEY]: JSON.stringify(FUND_INDEX),
  ...Object.fromEntries(Object.entries(FUND_SEATS).map(([uid, accounts]) => [fundPartKey(uid), JSON.stringify(fundPart(uid, accounts))])),
};

/* The assembled site served as the Worker's asset layer serves it. The MP
   documents are the Worker's to serve, from the bucket: here they are answered
   from PUBLISHED, and the manifest's address answers 204 when nothing is
   published, as the Worker's does. Through the Worker, the zone's routing is
   session.mjs's zoneFront. */
const serve = (root) => createServer((req, res) => {
  const { pathname } = new URL(req.url, 'http://x');
  const key = pathname.startsWith(ATLAS) ? pathname.slice(ATLAS.length) : null;
  if (key !== null && Object.hasOwn(PUBLISHED, key)) { res.writeHead(200, { 'content-type': 'application/json; charset=utf-8' }).end(PUBLISHED[key]); return; }
  if (pathname === MP_MANIFEST) { res.writeHead(204).end(); return; }
  serveFile(root, req, res);
});

/* A console error, or any console message about hydration (React reports a
   mismatch with site-shell's head block as an error or a warning). */
const isProblem = (m) => m.type() === 'error' || /hydrat/i.test(m.text());

let server, worker, browser, origin, assetBase;

before(async () => {
  assert.ok(existsSync(join(DIST, 'elections/india/index.html')), `no assembled site at ${DIST}`);
  assert.ok(CHROME, 'set CHROME_PATH to a Chrome binary');
  if (siteThemes) {
    // the same roster, in the local bucket the Worker binds as DOCS (local workerd only: no account, no token)
    const files = mkdtempSync(join(tmpdir(), 'atlas-roster-'));
    for (const [key, body] of Object.entries(PUBLISHED)) {
      const file = join(files, key.replaceAll('/', '_'));
      writeFileSync(file, body);
      putLocally(APP, 'election-atlas-docs', key, file);
    }
    rmSync(files, { recursive: true, force: true });
    worker = await startSession([APP, SHELL]);
    assetBase = shellAssetBase();
    server = zoneFront(worker.origin);
  } else {
    server = serve(normalize(DIST));
  }
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  origin = `http://127.0.0.1:${server.address().port}`;
  browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] });
});

after(async () => {
  await browser?.close();
  server?.close();
  await worker?.stop();
});

/* Through the Worker, every page is composed by site-shell: its boot script and
   tokens sit right after <meta charset>, and its picker script loads from
   site-shell's shared asset base, which answers. */
test('site-shell: every page is composed', { skip: !siteThemes && 'set SITE_THEMES_DIR' }, async () => {
  for (const [name, path] of PAGES) {
    const res = await fetch(origin + path);
    assert.match(res.headers.get('x-site-shell') ?? '', /^[0-9a-f]{12}; app=atlas$/, name);
    const html = await res.text();
    assert.match(html, /^<!DOCTYPE html>(?:<!--[^>]*-->)?<html[^>]*><head><meta char[Ss]et="utf-8"\/?><script data-site-shell>/, name);
    const js = html.match(/<script defer src="([^"]+\/[0-9a-f]{12}\/site\.js)"><\/script>/)?.[1];
    assert.ok(js?.startsWith(assetBase), `${name}: ${js}`);
    assert.equal((await fetch(origin + js)).status, 200, `${name}: ${js}`);
  }
});

/* Open a page, wait for `ready` (a selector that only appears once the page has
   drawn) and for `expect` in its text (case-insensitive: some labels are
   uppercased by CSS), and return what went wrong on the way. */
async function visit(path, ready, expect) {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('requestfailed', (r) => problems.push(`failed: ${r.url()} ${r.failure()?.errorText}`));
  page.on('response', (r) => {
    if (r.status() >= 400 && r.url().startsWith(origin)) problems.push(`${r.status()}: ${r.url()}`);
  });
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector(ready, { timeout: 15000 });
  await page.waitForFunction((src) => new RegExp(src, 'i').test(document.body.innerText), { timeout: 15000 }, expect.source)
    .catch(() => {});
  const text = await page.evaluate(() => document.body.innerText);
  await page.close();
  return { problems, text };
}

/* For what only site-shell supplies. */
const themed = { skip: !siteThemes && 'the theme comes from site-shell: set SITE_THEMES_DIR' };

const PAGES = [
  ['country list', '/elections/', '.card img[src$=".webp"]', /Election results, by country/],
  // no file: the Worker has site-shell draw it, so it is only there through both (shell-contract/flags.test.mjs)
  ...(siteThemes ? [['release notes', '/elections/release-notes/', '[data-release-notes]', /No release notes yet/]] : []),
  ['national, 2024', '/elections/india/?y=2024', '#map path.pc', /Union council of ministers · 2024/],
  ['national, 2024 as it stands', '/elections/india/?y=2024&t=stands', '#map path.pc', /As it stands · \d+ by-election/],
  ['national, 1980 (state level)', '/elections/india/?y=1980', '#map path.stf', /state-level result/],
  ['state, Uttar Pradesh 2024', '/elections/india/state/?s=IN-UP&y=2024', '#map-pc path', /Uttar Pradesh/],
  ['state, West Bengal 2014 as it stands', '/elections/india/state/?s=IN-WB&y=2014&t=stands', '#map-pc path', /West Bengal/],
  ['state, Bihar 1980 (state level)', '/elections/india/state/?s=IN-BR&y=1980', '#map-pc', /state-level result/],
  ['MP, Gorakhpur', '/elections/india/mp/?s=IN-UP&c=gorakhpur', '.page', /Gorakhpur/],
  ['MP, Bathinda', '/elections/india/mp/?s=IN-PB&c=bathinda', '.page[data-loaded="seat"]', /Bathinda/],
  // a seat with no fund or Lok Sabha record added, and an address that names no seat
  ['MP, Ahmednagar (no record added)', '/elections/india/mp/?s=IN-MH&c=ahmednagar', '.page[data-loaded="seat"]', /Nilesh Dnyandev Lanke/],
  ['MP, no such seat (krishnagar)', '/elections/india/mp/?s=IN-WB&c=krishnagar', '#seat-links a', /no Lok Sabha seat called “krishnagar” in West Bengal/],
  // two seats of the roster these tests publish (ROSTER): a sitting member, and a seat with two former members and nobody sitting
  ['MP, Wayanad (the roster\'s sitting member)', '/elections/india/mp/?s=IN-KL&c=wayanad', '.page[data-roster]', /Member Ten/],
  ['MP, Srinagar (no sitting member)', '/elections/india/mp/?s=IN-JK&c=srinagar', '.page[data-roster]', /No sitting member/],
  ['MLA, Agiaon', '/elections/india/mla/?s=IN-BR&c=agiaon', '.page', /Agiaon/],
];

for (const [name, path, ready, expect] of PAGES) {
  test(`${name}: draws with zero console errors`, async () => {
    const { problems, text } = await visit(path, ready, expect);
    assert.deepEqual(problems, []);
    assert.match(text, new RegExp(expect.source, 'i'));
    assert.doesNotMatch(text, /could not be loaded/i);
  });
}

/* ── every seat opens its MP page; an address that names no seat says so ──
   The state page's seat links come from the state's Lok Sabha map, so a seat
   opens whether or not anything has been collected for it. These drive the
   real page: the pointer on the shape, the keyboard on the link, and the
   address bar. */

/* Open a page and keep it, with what goes wrong on it from then on. */
async function openPage(path, ready) {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('requestfailed', (r) => problems.push(`failed: ${r.url()} ${r.failure()?.errorText}`));
  page.on('response', (r) => {
    if (r.status() >= 400 && r.url().startsWith(origin)) problems.push(`${r.status()}: ${r.url()}`);
  });
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector(ready, { timeout: 15000 });
  return { page, problems };
}

/* What an MP page shows once it has resolved its address. */
const readMp = (page) => page.evaluate(() => {
  const text = (sel) => (document.querySelector(sel)?.innerText ?? '').replace(/\s+/g, ' ').trim();
  const root = document.querySelector('.page');
  return {
    address: location.pathname + location.search,
    loaded: root.getAttribute('data-loaded'), seat: root.getAttribute('data-seat'),
    tab: document.title, title: text('#p-const'), sub: text('#p-sub'), name: text('#p-name'), role: text('#p-role'),
    fund: text('#mplads-body'), record: text('#ls-body'),
    assembly: [...document.querySelectorAll('#ac-cross a')].map((a) => a.textContent),
    hasFund: document.querySelectorAll('#fund .fstep').length, hasRecord: document.querySelectorAll('#ls-stats .ls-stat').length,
    message: text('#no-seat'), heading: text('#seats-heading'),
    seatLinks: [...document.querySelectorAll('#seat-links a')].map((a) => [a.textContent, a.getAttribute('href')]),
    hero: !!document.querySelector('.hero'), sections: document.querySelectorAll('.page section.block').length,
  };
});

/* A point inside a seat's shape, in viewport coordinates, that the pointer
   really lands on that shape at (a shape's bounding box also covers its
   neighbours, so its middle may not be the seat's). */
const pointInSeat = (page, label) => page.evaluate((name) => {
  const link = [...document.querySelectorAll('#map-pc a')].find((a) => a.getAttribute('aria-label') === name);
  const path = link?.querySelector('path');
  if (!path) return null;
  const b = path.getBoundingClientRect();
  for (let i = 1; i < 20; i++) {
    for (let j = 1; j < 20; j++) {
      const x = b.left + (b.width * i) / 20, y = b.top + (b.height * j) / 20;
      if (document.elementFromPoint(x, y) === path) return { x, y, href: link.getAttribute('href') };
    }
  }
  return null;
}, label);

const NOT_ADDED = {
  fund: 'Not available yet — this seat’s MPLADS record has not been added from the eSAKSHI MPLADS portal.',
  record: 'Not available yet — this member’s Sansad record has not been added from the Lok Sabha Secretariat (sansad.in).',
};

test('state page: every Lok Sabha seat is a link to its MP page, in a state with no fund directory too', async () => {
  for (const [state, seats, one] of [
    ['IN-MH', 48, ['Ahmednagar, Lok Sabha constituency', '/elections/india/mp/?s=IN-MH&c=ahmednagar']],
    ['IN-WB', 42, ['Krishnanagar, Lok Sabha constituency', '/elections/india/mp/?s=IN-WB&c=krishnanagar']],
    ['IN-UP', 80, ['Gorakhpur, Lok Sabha constituency', '/elections/india/mp/?s=IN-UP&c=gorakhpur']],
    ['IN-PB', 13, ['Bathinda, Lok Sabha constituency', '/elections/india/mp/?s=IN-PB&c=bathinda']],
  ]) {
    const { page, problems } = await openPage(`/elections/india/state/?s=${state}&y=2024`, '#map-pc path.pc');
    const seen = await page.evaluate(() => ({
      shapes: document.querySelectorAll('#map-pc path.pc').length,
      links: [...document.querySelectorAll('#map-pc a')].map((a) => [a.getAttribute('aria-label'), a.getAttribute('href'), a.querySelectorAll('path.pc').length]),
      assemblyLinks: document.querySelectorAll('#map-ac a').length,
    }));
    await page.close();
    assert.deepEqual(problems, [], state);
    assert.equal(seen.shapes, seats, `${state}: one shape per seat`);
    assert.equal(seen.links.length, seats, `${state}: one link per seat`);
    assert.ok(seen.links.every(([, href, paths]) => paths === 1 && href.startsWith(`/elections/india/mp/?s=${state}&c=`)), state);
    assert.equal(new Set(seen.links.map(([, href]) => href)).size, seats, `${state}: each link its own address`);
    assert.deepEqual(seen.links.find(([label]) => label === one[0])?.slice(0, 2), one, state);
    assert.equal(seen.assemblyLinks, 0, `${state}: assembly seats open nothing from the map`);
  }
});

test('state page: a click on Ahmednagar, a seat with no fund or Lok Sabha record, opens its MP page, which says what has not been added', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-MH&y=2024', '#map-pc path.pc');
  const at = await pointInSeat(page, 'Ahmednagar, Lok Sabha constituency');
  assert.ok(at, 'Ahmednagar is on the map, under the pointer');
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.mouse.click(at.x, at.y)]);
  await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
  const seen = await readMp(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.equal(seen.address, '/elections/india/mp/?s=IN-MH&c=ahmednagar');
  assert.deepEqual([seen.loaded, seen.seat, seen.title, seen.tab], ['seat', 'S13_37', 'Ahmednagar', 'Ahmednagar — Election Atlas of India']);
  assert.equal(seen.sub, 'Parliamentary constituency · Maharashtra · 18th Lok Sabha');
  assert.equal(seen.name, 'Nilesh Dnyandev Lanke');
  assert.match(seen.role, /^Won the seat · 2024 general election$/i);
  // nothing collected for this seat yet: each section says so, and shows no figure
  assert.equal(seen.fund, NOT_ADDED.fund);
  assert.equal(seen.record, NOT_ADDED.record);
  assert.deepEqual([seen.hasFund, seen.hasRecord], [0, 0]);
});

test('state page: Enter on a focused seat opens its MP page (Krishnanagar, West Bengal)', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-WB&y=2024', '#map-pc path.pc');
  const marked = await page.evaluate(() => {
    const link = [...document.querySelectorAll('#map-pc a')].find((a) => a.getAttribute('aria-label') === 'Krishnanagar, Lok Sabha constituency');
    link.focus();
    return document.activeElement === link;
  });
  assert.ok(marked, 'a seat link takes the keyboard focus');
  // the focused seat is marked as a hovered one is, and its card is up
  await page.waitForSelector('#map-pc a:focus path.marked', { timeout: 5000 });
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.keyboard.press('Enter')]);
  await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
  const seen = await readMp(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.equal(seen.address, '/elections/india/mp/?s=IN-WB&c=krishnanagar');
  assert.deepEqual([seen.loaded, seen.seat, seen.title, seen.name], ['seat', 'S25_12', 'Krishnanagar', 'Mahua Moitra']);
  assert.equal(seen.assembly.length, 7);
});

test('MP page: an address that names no seat says so, lists the state\'s seats as links, and draws no member and no section', async () => {
  const { page, problems } = await openPage('/elections/india/mp/?s=IN-WB&c=krishnagar', '.page[data-loaded]');
  const seen = await readMp(page);
  assert.deepEqual(problems, []);
  assert.deepEqual([seen.loaded, seen.seat, seen.title, seen.tab], ['none', null, 'No such seat', 'No such seat — Election Atlas of India']);
  assert.equal(seen.message, 'There is no Lok Sabha seat called “krishnagar” in West Bengal.');
  assert.match(seen.heading, /^West Bengal has 42 Lok Sabha seats$/i);
  assert.equal(seen.seatLinks.length, 42);
  assert.deepEqual(seen.seatLinks.slice(0, 2), [['Alipurduars', '/elections/india/mp/?s=IN-WB&c=alipurduars'], ['Arambag', '/elections/india/mp/?s=IN-WB&c=arambag']]);
  assert.deepEqual(seen.seatLinks.find(([name]) => name === 'Krishnanagar'), ['Krishnanagar', '/elections/india/mp/?s=IN-WB&c=krishnanagar']);
  // no member block, and no section but the list of seats
  assert.deepEqual([seen.hero, seen.sections, seen.name, seen.fund, seen.record], [false, 1, '', '', '']);
  // the seat the reader meant is one click away
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.click('#seat-links a[href$="c=krishnanagar"]')]);
  await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
  const seat = await readMp(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.deepEqual([seat.loaded, seat.seat, seat.title, seat.name], ['seat', 'S25_12', 'Krishnanagar', 'Mahua Moitra']);
});

/* Bathinda's page was at ?c=bhatinda while its files were named by the fund
   portal's spelling. That address still opens the page, through the short list
   of renamed addresses (lib/mp.ts RENAMED_SEATS), and the address bar then
   shows the seat's own address. */
test('MP page: the address Bathinda had before its files were renamed opens Bathinda, and becomes the seat\'s own address', async () => {
  for (const old of ['/elections/india/mp/?s=IN-PB&c=bhatinda', '/elections/india/mp/?s=in-pb&c=BHATINDA']) {
    const { page, problems } = await openPage(old, '.page[data-loaded]');
    const seen = await readMp(page);
    const history = await page.evaluate(() => window.history.length);
    await page.close();
    assert.deepEqual(problems, [], old);
    assert.deepEqual([seen.loaded, seen.seat, seen.title, seen.name], ['seat', 'S19_11', 'Bathinda', 'Harsimrat Kaur Badal'], old);
    assert.deepEqual([seen.hasFund, seen.hasRecord, seen.assembly.length], [5, 3, 9], old);
    assert.equal(seen.address, '/elections/india/mp/?s=IN-PB&c=bathinda', old);
    assert.equal(history, 2, 'the old address is replaced, not left behind the new one (a new tab starts with one entry)');
  }
});

test('MP page: a spelling the atlas never used, a state with no seat named, and a state the atlas does not have each say what is wrong; a seat spelled as the map does resolves', async () => {
  for (const [path, expected] of [
    // one letter off the renamed address is no seat: nothing is matched by likeness
    ['/elections/india/mp/?s=IN-PB&c=batinda', { loaded: 'none', title: 'No such seat', message: 'There is no Lok Sabha seat called “batinda” in Punjab.', links: 13 }],
    // and the renamed address is Punjab's alone
    ['/elections/india/mp/?s=IN-HR&c=bhatinda', { loaded: 'none', title: 'No such seat', message: 'There is no Lok Sabha seat called “bhatinda” in Haryana.', links: 10 }],
    ['/elections/india/mp/?s=IN-WB', { loaded: 'none', title: 'No such seat', message: 'This address names no Lok Sabha seat in West Bengal.', links: 42 }],
    ['/elections/india/mp/?s=IN-XX&c=nowhere', { loaded: 'none', title: 'No such state', message: 'There is no state or union territory with the code “IN-XX” in the atlas.', links: 0 }],
    // capitals, spaces and the reservation mark are how the map writes a name, not another name
    ['/elections/india/mp/?s=IN-WB&c=Cooch%20Behar', { loaded: 'seat', title: 'Coochbehar', message: '', links: 0 }],
    ['/elections/india/mp/?s=in-up&c=GORAKHPUR', { loaded: 'seat', title: 'Gorakhpur', message: '', links: 0 }],
    // the bare address is Gorakhpur's, as it has always been
    ['/elections/india/mp/', { loaded: 'seat', title: 'Gorakhpur', message: '', links: 0 }],
  ]) {
    const { page, problems } = await openPage(path, '.page[data-loaded]');
    const seen = await readMp(page);
    await page.close();
    assert.deepEqual(problems, [], path);
    assert.deepEqual({ loaded: seen.loaded, title: seen.title, message: seen.message, links: seen.seatLinks.length }, expected, path);
    if (expected.loaded === 'none') assert.deepEqual([seen.hero, seen.sections], [false, expected.links ? 1 : 0], path);
  }
});

test('MP page: Bathinda shows its fund, and the Parliament record collected by hand; Janjgir-Champa and Fatehgarh Sahib list their assembly seats', async () => {
  const mp = async (path) => {
    const { page, problems } = await openPage(path, '.page[data-loaded]');
    const seen = await readMp(page);
    await page.close();
    assert.deepEqual(problems, [], path);
    return seen;
  };
  const bathinda = await mp('/elections/india/mp/?s=IN-PB&c=bathinda');
  assert.deepEqual([bathinda.seat, bathinda.title, bathinda.name], ['S19_11', 'Bathinda', 'Harsimrat Kaur Badal']);
  // no roster entry for the seat: nothing is published for it here, so the page shows the file of the build
  assert.deepEqual([bathinda.hasFund, bathinda.hasRecord], [5, 3]);
  assert.match(bathinda.fund, /eSAKSHI MPLADS portal/);
  assert.match(bathinda.record, /Attendance · 107 of 156 days/i);
  assert.match(bathinda.record, /Questions · 88/i);
  assert.equal(bathinda.assembly.length, 9);

  const janjgir = await mp('/elections/india/mp/?s=IN-CT&c=janjgirchampa');
  assert.deepEqual(janjgir.assembly, ['Akaltara', 'Janjgir-Champa', 'Sakti', 'Chandrapur', 'Jaijaipur', 'Pamgarh (SC)', 'Bilaigarh (SC)', 'Kasdol']);
  const fatehgarh = await mp('/elections/india/mp/?s=IN-PB&c=fatehgarhsahib');
  assert.deepEqual(fatehgarh.assembly,
    ['Bassi Pathana (SC)', 'Fatehgarh Sahib', 'Amloh', 'Khanna', 'Samrala', 'Sahnewal', 'Payal (SC)', 'Raikot (SC)', 'Amargarh']);
});

/* ── who holds the seat: the published roster, else the 2024 result ───────
   PUBLISHED holds a roster for seven seats. Their pages name who the roster says
   sits, with the party as the Lok Sabha's member list gives it, or say the seat
   has no sitting member; the 2024 result is then a line of its own. */

/* The hero of an MP page, as drawn. A label's letters are capitals on screen
   (CSS); the member's name and a sentence about a seat with no member are not. */
const readHero = (page) => page.evaluate(() => {
  const el = (sel) => document.querySelector(sel);
  const text = (sel) => (el(sel)?.innerText ?? '').replace(/\s+/g, ' ').trim();
  return {
    seat: el('.page').getAttribute('data-seat'), roster: el('.page').getAttribute('data-roster'),
    name: text('#p-name'), role: text('#p-role'), party: text('#p-party'), partyHidden: el('#p-who').hidden,
    monogram: text('#p-face'), symbol: el('#p-sym img')?.getAttribute('src') ?? null, swatch: !!el('#p-sym span.psym'),
    photo: el('#p-credit a')?.getAttribute('href') ?? null,
    source: text('#p-src'), link: el('#p-src a')?.getAttribute('href') ?? null,
    result2024: el('#p-2024') ? text('#p-2024') : null, caveat: text('#caveat'),
  };
});
const hero = async (path) => {
  const { page, problems } = await openPage(path, '.page[data-loaded="seat"]');
  const seen = await readHero(page);
  await page.close();
  assert.deepEqual(problems, [], path);
  return seen;
};
const LIST_CAVEAT = /Sitting member and party: the Lok Sabha’s member list \(sansad\.in\)\./;

test('MP page, a roster published: Wayanad names the roster\'s sitting member and party, and the 2024 result is a line of its own', async () => {
  const seen = await hero('/elections/india/mp/?s=IN-KL&c=wayanad');
  assert.deepEqual([seen.seat, seen.roster], ['S11_4', ROSTER_KEY]);
  assert.equal(seen.name, 'Member Ten');
  assert.equal(seen.party, 'INDIAN NATIONAL CONGRESS');
  assert.equal(seen.role, 'SITTING MEMBER · LOK SABHA');
  assert.equal(seen.monogram, 'MT');
  // the atlas has this party, under the same code and name: its symbol is shown
  assert.equal(seen.symbol, '/elections/india/data/photos/parties/INC.png');
  assert.equal(seen.source, 'Member and party, per the Lok Sabha’s member list, read 31 Dec 2026 · Profile: sansad.in ↗');
  assert.equal(seen.link, 'https://sansad.in/ls/members/biography/9010?locale=en');
  assert.equal(seen.photo, 'https://sansad.in/ls/members/biography/9010?locale=en');
  // who won in 2024 is still said, and said to be the 2024 result; the member the list has as resigned is not the header
  assert.match(seen.result2024, /^2024 general election: won by \S.+ \(.+\)$/);
  assert.doesNotMatch(seen.result2024, /Member Ten/);
  assert.doesNotMatch(seen.name + seen.role + seen.source, /Member Nine|won the seat/i);
  assert.match(seen.caveat, LIST_CAVEAT);
});

/* ── the Parliament record: the sitting member's, from the published documents ── */
const readRecord = (page) => page.evaluate(() => {
  const el = (sel) => document.querySelector(sel);
  const text = (sel) => (el(sel)?.innerText ?? '').replace(/\s+/g, ' ').trim();
  return {
    documents: (el('.page').getAttribute('data-record') ?? '').split(' ').filter(Boolean).sort(),
    whole: el('#ls-body') ? text('#ls-body') : null,
    attendance: text('#att-body'), signed: el('#att-body')?.getAttribute('data-signed') ?? null, days: el('#att-body')?.getAttribute('data-days') ?? null,
    bills: text('#bills-body'), billCount: el('#bills-body')?.getAttribute('data-count') ?? null,
    billRows: [...document.querySelectorAll('#bills .bill')].map((b) => b.innerText.replace(/\s+/g, ' ').trim()),
    billLinks: [...document.querySelectorAll('#bills .bill a')].map((a) => a.getAttribute('href')),
    questions: text('#q-body'), questionCount: el('#q-body')?.getAttribute('data-count') ?? null,
    questionRows: [...document.querySelectorAll('#questions .q')].map((q) => q.innerText.replace(/\s+/g, ' ').trim()),
    questionLinks: [...document.querySelectorAll('#questions .q a')].map((a) => a.getAttribute('href')),
    caveat: text('#caveat'), headings: [...document.querySelectorAll('.page section.block h3')].map((h) => h.textContent),
  };
});
const record = async (path) => {
  const { page, problems } = await openPage(path, '.page[data-loaded="seat"]');
  const seen = await readRecord(page);
  await page.close();
  assert.deepEqual(problems, [], path);
  return seen;
};

test('MP page, a record published: Wayanad shows its sitting member\'s attendance, bills and questions, each from its documents', async () => {
  const seen = await record('/elections/india/mp/?s=IN-KL&c=wayanad');
  assert.deepEqual(seen.documents, ['attendance.open', 'attendance.past', 'bills', 'questions/S11_4.open', 'questions/S11_4.past'].map(recordKey).sort());
  assert.equal(seen.whole, null, 'three sections of their own, not the one that says nothing has been added');
  assert.deepEqual(seen.headings.filter((h) => /Attendance|bills|Questions/.test(h)),
    ['Attendance · 18th Lok Sabha', 'Private members’ bills · 18th Lok Sabha', 'Questions · 18th Lok Sabha']);
  // S, NS, S in session 9 and S*, S in session 8: signed on 4 of 5
  assert.deepEqual([seen.signed, seen.days], ['4', '5']);
  assert.match(seen.attendance, /80\.0%/);
  assert.match(seen.attendance, /Signed the register on 4 of 5 sitting days/i);
  assert.match(seen.attendance, /sessions 8 to 9, read 1 Jan 2027/i);
  assert.match(seen.attendance, /The register of 1 sitting day is not out yet\./i);
  // the two bills attributed to the member, and not the one attributed to nobody; the statuses counted from the data
  assert.equal(seen.billCount, '2');
  assert.match(seen.bills, /Private members’ bills introduced: 2 · 1 pending · 1 removed/i);
  assert.equal(seen.billRows.length, 2);
  assert.match(seen.billRows.join(' | '), /No\. 12 of 2026 .*Introduced 24 Dec 2026 · Removed/i);
  assert.deepEqual(seen.billLinks.sort(), [11, 12].map((n) => `https://sansad.in/getFile/BillsTexts/made-up/${n}.pdf`));
  assert.match(seen.bills, /Government bills are listed by ministry on sansad\.in, not by member, so they are not shown here\./);
  assert.doesNotMatch(seen.bills, /all pending/i);
  // both questions documents, newest first, each linking to its official document and showing no answer text
  assert.equal(seen.questionCount, '3');
  assert.match(seen.questions, /Questions asked: 3 · 2 unstarred · 1 starred · sessions 8 to 9/i);
  assert.deepEqual(seen.questionRows.map((r) => r.match(/subject (\d+)/i)?.[1]), ['21', '901', '455']);
  assert.match(seen.questionRows[0], /Made-Up Affairs · 24 Dec 2026 · session 9 · official Q&A/i);
  assert.deepEqual(seen.questionLinks, [21, 901, 455].map((n) => `https://sansad.in/getFile/loksabhaquestions/annex/made-up/${n}.pdf`));
  assert.doesNotMatch(seen.questions, /See full answer|Answer ·/i);
  assert.match(seen.caveat, /the Lok Sabha’s questions, attendance registers and bills \(sansad\.in\)/);
});

test('MP page, a record published: a section whose document is missing or another member\'s says it is not available right now, a member in no register is said to be in none; the rest stands', async () => {
  // Surat: no questions document and no row in a register; the bills document has none of this member's
  const surat = await record('/elections/india/mp/?s=IN-GJ&c=surat');
  assert.deepEqual(surat.documents, ['attendance.open', 'attendance.past', 'bills'].map(recordKey).sort());
  assert.match(surat.attendance, /No register with this member in it yet/i);
  assert.match(surat.attendance, /The register of 1 sitting day is not out yet\./i);
  assert.equal(surat.questions, 'This member’s questions are not available right now.');
  assert.deepEqual([surat.billCount, surat.signed, surat.questionCount], ['0', '0', null]);
  assert.match(surat.bills, /No bill in the list could be matched to this member by name\./);
  assert.doesNotMatch(surat.bills, /introduced/i);
  // Nagaon: the questions document is still the member's before: none of that member's questions is shown as the sitting member's
  const nagaon = await record('/elections/india/mp/?s=IN-AS&c=nagaon');
  assert.equal(nagaon.questions, 'This member’s questions are not available right now.');
  assert.doesNotMatch(nagaon.questions, /subject 777/i);
  // and the registers mark this member "not required" on every date
  assert.deepEqual([nagaon.signed, nagaon.days], ['0', '0']);
  assert.match(nagaon.attendance, /Not required to sign the register on any of 5 sitting days/i);
  assert.doesNotMatch(nagaon.attendance, /%/);
});

test('MP page: a seat with a record collected by hand shows the published one in its place where this environment has it', async () => {
  const seen = await record('/elections/india/mp/?s=IN-UP&c=gorakhpur');
  assert.deepEqual(seen.documents, ['attendance.open', 'attendance.past', 'bills', 'questions/S24_64.open', 'questions/S24_64.past'].map(recordKey).sort());
  assert.equal(seen.whole, null, 'the section of the file is gone');
  assert.deepEqual([seen.signed, seen.days, seen.questionCount], ['5', '5', '2']);
  assert.deepEqual(seen.questionRows.map((r) => r.match(/subject (\d+)/i)?.[1]), ['601', '602']);
  assert.doesNotMatch(seen.questions, /See full answer|Answer ·/i);
});

test('MP page, a record published: a seat nobody sits for has no record, and says why', async () => {
  const seen = await record('/elections/india/mp/?s=IN-ML&c=shillong');
  assert.deepEqual(seen.documents, []);
  assert.equal(seen.whole, 'This seat has no sitting member, so there is no Parliament record to show.');
  assert.deepEqual([seen.attendance, seen.bills, seen.questions], ['', '', '']);
});

test('MP page, a roster published: Surat, which the 2024 data holds no result for, names its sitting member, with the party\'s full name and no symbol of another party', async () => {
  const seen = await hero('/elections/india/mp/?s=IN-GJ&c=surat');
  assert.deepEqual([seen.seat, seen.roster], ['S06_24', ROSTER_KEY]);
  assert.equal(seen.name, 'D K Member-Twenty', 'the list\'s own text');
  assert.equal(seen.party, 'MADE UP PARTY (X)');
  assert.deepEqual([seen.symbol, seen.swatch, seen.partyHidden], [null, false, false], 'a party the atlas has no entry for: its name, and nothing drawn for it');
  assert.equal(seen.monogram, 'DK');
  assert.equal(seen.link, 'https://sansad.in/ls/members/biography/9020?locale=en');
  assert.equal(seen.result2024, null, 'no 2024 line: the data holds no poll for Surat');
});

test('MP page, a roster published: Nanded, whose sitting member the list gives no party for, names the member and hides the party row', async () => {
  const seen = await hero('/elections/india/mp/?s=IN-MH&c=nanded');
  assert.deepEqual([seen.seat, seen.roster], ['S13_16', ROSTER_KEY]);
  assert.equal(seen.name, 'Member Forty');
  assert.equal(seen.role, 'SITTING MEMBER · LOK SABHA');
  assert.equal(seen.monogram, 'MF');
  assert.deepEqual([seen.party, seen.partyHidden, seen.symbol, seen.swatch], ['', true, null, false], 'no party row, and not the 2024 winner\'s party');
  assert.match(seen.result2024, /^2024 general election: won by \S/);
});

test('MP page, a roster published: Tamluk, whose sitting member\'s party has only a short name in the list, shows the short name', async () => {
  const seen = await hero('/elections/india/mp/?s=IN-WB&c=tamluk');
  assert.deepEqual([seen.seat, seen.roster], ['S25_30', ROSTER_KEY]);
  assert.equal(seen.name, 'Member Fifty');
  assert.deepEqual([seen.party, seen.partyHidden, seen.symbol, seen.swatch], ['MUP', false, null, false]);
});

test('MP page, a roster published: a seat with no sitting member says so, and names the member the list still has', async () => {
  const shillong = await hero('/elections/india/mp/?s=IN-ML&c=shillong');
  assert.deepEqual([shillong.seat, shillong.roster], ['S15_1', ROSTER_KEY]);
  assert.equal(shillong.name, 'No sitting member');
  assert.equal(shillong.role, 'Last member: Member Two (died), per the Lok Sabha’s member list.');
  assert.deepEqual([shillong.monogram, shillong.photo, shillong.party, shillong.partyHidden], ['', null, '', true], 'nobody is drawn, and no party');
  assert.equal(shillong.source, 'The list was read on 31 Dec 2026 · Members: sansad.in ↗');
  assert.equal(shillong.link, 'https://sansad.in/ls/members');
  assert.match(shillong.result2024, /^2024 general election: won by \S/);
  assert.match(shillong.caveat, LIST_CAVEAT);
  // two former members and nobody sitting: both, as the list has them
  const srinagar = await hero('/elections/india/mp/?s=IN-JK&c=srinagar');
  assert.equal(srinagar.name, 'No sitting member');
  assert.equal(srinagar.role, 'Former members: Member Three (resigned), Member Four (died), per the Lok Sabha’s member list.');
});

test('MP page, a roster published: a seat the roster has no entry for is as it was, the 2024 winner said to be the 2024 winner', async () => {
  const seen = await hero('/elections/india/mp/?s=IN-UP&c=aligarh');
  assert.deepEqual([seen.seat, seen.roster], ['S24_15', null]);
  assert.equal(seen.role, 'WON THE SEAT · 2024 GENERAL ELECTION');
  assert.ok(seen.name && seen.party);
  assert.equal(seen.source, 'Profile: sansad.in ↗');
  assert.equal(seen.result2024, null);
  assert.doesNotMatch(seen.caveat, /member list/);
});

test('state page: a click on Shillong opens its MP page, which says the seat has no sitting member', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-ML&y=2024', '#map-pc path.pc');
  const at = await pointInSeat(page, 'Shillong, Lok Sabha constituency');
  assert.ok(at, 'Shillong is on the map, under the pointer');
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.mouse.click(at.x, at.y)]);
  await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
  const seen = await readMp(page);
  const drawn = await readHero(page);
  // the link in the header leads to the Lok Sabha's own list
  const link = await page.$eval('#p-src a', (a) => [a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel')]);
  await page.close();
  assert.deepEqual(problems, []);
  assert.equal(seen.address, '/elections/india/mp/?s=IN-ML&c=shillong');
  assert.deepEqual([seen.loaded, seen.seat, seen.title], ['seat', 'S15_1', 'Shillong']);
  assert.equal(drawn.name, 'No sitting member');
  assert.equal(drawn.role, 'Last member: Member Two (died), per the Lok Sabha’s member list.');
  assert.deepEqual(link, ['https://sansad.in/ls/members', '_blank', 'noopener']);
});

/* ── the seat's fund record: the published documents ──────────────────────
   PUBLISHED holds a fund index and the documents it names (FUND_SEATS). A page
   shows each account under the name the portal gives it, and says in the
   roster's words whose it is; a seat the portal has no account for says so; a
   seat with no entry says the record has not been added. */
const readFund = (page) => page.evaluate(() => {
  const el = (sel) => document.querySelector(sel);
  const text = (sel) => (el(sel)?.innerText ?? '').replace(/\s+/g, ' ').trim();
  const root = el('.page');
  return {
    seat: root.getAttribute('data-seat'), state: root.getAttribute('data-fund-state'), key: root.getAttribute('data-fund'),
    total: root.getAttribute('data-fund-works'),
    label: text('#fund-label'), none: text('#fund-none'), source: text('#mplads-src'),
    accounts: [...document.querySelectorAll('#fund-accounts button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')]),
    steps: [...document.querySelectorAll('#fund .fstep')].map((s) => s.innerText.replace(/\s+/g, ' ').trim()),
    heading: text('#works-heading'), worksHidden: el('#works-block').hidden,
    rows: [...document.querySelectorAll('#works-table tbody tr .wdesc')].map((d) => d.textContent), caveat: text('#caveat'),
  };
});
/* `unheld` is a document the page is expected to ask for and not get: the 404 and Chrome's own line about it are then no problem. */
const fundOf = async (path, unheld = null) => {
  const { page, problems } = await openPage(path, '.page[data-loaded="seat"]');
  const seen = await readFund(page);
  const refused = `404: ${origin}${ATLAS}${unheld}`;
  if (unheld) assert.ok(problems.includes(refused), `${path} did not ask for ${unheld}`);
  assert.deepEqual(problems.filter((p) => !(unheld && (p === refused || /^console: Failed to load resource: .*404/.test(p)))), [], path);
  return { page, seen };
};
const squeezed = (text) => text.replace(/\s/g, '').toUpperCase();

test('MP page, a fund record published: Wayanad shows the account under the portal\'s name, as the sitting member\'s, with its figures, works and the day it was read', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-KL&c=wayanad');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.key, seen.total], ['S11_4', 'record', fundPartKey('S11_4'), '7']);
  assert.equal(seen.label, 'Fund record of Smt MEMBER TEN(18th Lok Sabha), the sitting member.');
  assert.equal(seen.source, 'Source: eSAKSHI MPLADS portal ↗, read 3 Jan 2027');
  assert.deepEqual(seen.steps.map(squeezed),
    ['ALLOCATED LIMIT ₹9.80 Cr', 'RECOMMENDED 7 ₹0.35 Cr', 'SANCTIONED 4 ₹0.14 Cr', 'COMPLETED 2 ₹0.07 Cr', 'EXPENDITURE ₹2.45 Cr'].map(squeezed));
  assert.equal(seen.heading.toUpperCase(), 'WORKS · 7 RECOMMENDED');
  assert.deepEqual([seen.worksHidden, seen.rows.length, seen.accounts.length], [false, 5, 0], 'one account: no choice of accounts is drawn');
  assert.match(seen.caveat, /MPLADS \(eSAKSHI portal\)/);
});

test('MP page, a fund record published: an account in another name than the roster\'s says both names, and does not say whose the money is not', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-AS&c=nagaon');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.total], ['S03_9', 'record', '12']);
  assert.equal(seen.label, 'Fund record of MEMBER THIRTY-ONE, as the eSAKSHI MPLADS portal names the member. '
    + 'The sitting member, per the Lok Sabha’s member list, is Member Thirty.');
  assert.doesNotMatch(seen.label, /former|no record yet/i);
});

test('MP page, a fund record published: a seat nobody sits for shows the account the portal has, under its name, and says the seat has no sitting member', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-JK&c=srinagar');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.total], ['U08_2', 'record', '3']);
  assert.equal(seen.label, 'Fund record of MEMBER FOUR, as the eSAKSHI MPLADS portal names the member. '
    + 'The seat has no sitting member, per the Lok Sabha’s member list.');
});

test('MP page, a fund record published: a seat the portal has no account for in this term says so, and draws no figure and no works', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-ML&c=shillong');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.key, seen.total], ['S15_1', 'none', fundPartKey('S15_1'), '0']);
  assert.equal(seen.none, 'No fund record on the portal for this term.');
  assert.equal(seen.source, 'Source: eSAKSHI MPLADS portal ↗, read 3 Jan 2027');
  assert.deepEqual([seen.steps, seen.worksHidden, seen.label], [[], true, '']);
  assert.doesNotMatch(seen.caveat, /MPLADS/);
});

test('MP page, a fund record published: two accounts are kept apart, the page opens on the sitting member\'s, and the other is a click away under its own name', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-MH&c=nanded');
  assert.deepEqual([seen.seat, seen.state, seen.total], ['S13_16', 'record', '11']);
  assert.deepEqual(seen.accounts, [['Late MEMBER THIRTY-NINE', 'false'], ['Shri MEMBER FORTY', 'true']]);
  assert.equal(seen.label, 'Fund record of Shri MEMBER FORTY, the sitting member.');
  assert.equal(seen.heading.toUpperCase(), 'WORKS · 9 RECOMMENDED');
  assert.ok(seen.rows.length > 0 && seen.rows.every((row) => / of account 7040$/i.test(row)), 'no work of the other account is listed under this one');
  await page.click('#fund-accounts button:first-child');
  await page.waitForFunction(() => document.querySelector('#fund-accounts button')?.getAttribute('aria-pressed') === 'true');
  const other = await readFund(page);
  await page.close();
  assert.equal(other.label, 'Fund record of Late MEMBER THIRTY-NINE, as the eSAKSHI MPLADS portal names the member. '
    + 'The sitting member, per the Lok Sabha’s member list, is Member Forty.');
  assert.equal(other.heading.toUpperCase(), 'WORKS · 2 RECOMMENDED');
  assert.deepEqual(other.rows, ['Made-Up Work 1 Of Account 7039', 'Made-Up Work 2 Of Account 7039']);
  assert.equal(other.total, '11', 'the document is the same: both accounts');
});

test('MP page, a fund record published: a seat with no roster entry shows the account as the portal names it', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-PB&c=bathinda');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.total], ['S19_11', 'record', '6']);
  assert.equal(seen.label, 'Fund record of MEMBER SIXTY, as the eSAKSHI MPLADS portal names the member.');
});

test('MP page, a fund record published: a document the index names and the host does not hold is said to be unread, and no part of a record is drawn', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-WB&c=basirhat', fundPartKey('S25_18'));
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.key, seen.total], ['S25_18', 'unread', null, null]);
  assert.equal(seen.none, 'This seat’s MPLADS record could not be read right now. Reload the page to try again.');
  assert.deepEqual([seen.steps, seen.worksHidden], [[], true]);
});

test('MP page, a fund record published: a seat the index has no entry for says the record has not been added', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-MH&c=ahmednagar');
  await page.close();
  assert.deepEqual([seen.seat, seen.state, seen.key], ['S13_37', 'absent', null]);
  assert.equal(seen.none, NOT_ADDED.fund);
});

/* ── the committed record, where none is published for the seat ──────────
   data/mplads/ holds a record for some seats. A page shows it until this
   environment publishes a document for the seat, and again if that document
   cannot be read. */
/* The page at `path` with each request whose URL ends with a key of `answers` answered by that instead of the server. */
const fundAnswered = async (path, answers) => {
  const page = await browser.newPage();
  await page.setRequestInterception(true);
  page.on('request', (r) => {
    const end = Object.keys(answers).find((k) => r.url().endsWith(k));
    if (end) r.respond(answers[end]); else r.continue();
  });
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector('.page[data-loaded="seat"]', { timeout: 15000 });
  const seen = await readFund(page);
  await page.close();
  return seen;
};
const NOTHING_PUBLISHED = { [MP_MANIFEST]: { status: 204 } };

test('MP page: a seat the index has no entry for shows the record committed for it, with no label, date or account choice', async () => {
  const { page, seen } = await fundOf('/elections/india/mp/?s=IN-PB&c=gurdaspur');
  await page.close();
  assert.deepEqual([seen.state, seen.key, seen.total, seen.label, seen.none, seen.accounts.length], ['committed', null, null, '', '', 0]);
  assert.equal(seen.source, 'Source: eSAKSHI MPLADS portal ↗');
  assert.deepEqual([seen.steps.length, seen.worksHidden], [5, false]);
  assert.ok(seen.rows.length > 0);
  assert.match(seen.caveat, /MPLADS \(eSAKSHI portal\)/);
});

test('MP page: the switch: a seat with a committed record shows it while nothing is published, and the published one once it is', async () => {
  const path = '/elections/india/mp/?s=IN-PB&c=bathinda';
  const before = await fundAnswered(path, NOTHING_PUBLISHED);
  assert.deepEqual([before.state, before.label, before.steps.length], ['committed', '', 5]);
  const after = await fundAnswered(path, {});
  assert.deepEqual([after.state, after.key, after.total], ['record', fundPartKey('S19_11'), '6']);
  assert.equal(after.heading.toUpperCase(), 'WORKS · 6 RECOMMENDED');
  assert.notDeepEqual(after.steps, before.steps);
});

test('MP page: a published document that cannot be read leaves the committed record on the page', async () => {
  const path = '/elections/india/mp/?s=IN-PB&c=bathinda';
  for (const end of [fundPartKey('S19_11'), FUND_KEY]) {
    const seen = await fundAnswered(path, { [end]: { status: 500, body: 'broken' } });
    assert.deepEqual([seen.state, seen.none, seen.steps.length, seen.worksHidden], ['committed', '', 5, false], end);
  }
});

test('the MP documents: the fund index and a seat\'s document are served as JSON under the names that hold their hashes', async () => {
  const named = (await (await fetch(origin + MP_MANIFEST)).json()).documents.fund.key;
  assert.equal(named, FUND_KEY);
  const index = await fetch(`${origin}${ATLAS}${named}`);
  assert.equal(index.status, 200);
  assert.match(index.headers.get('content-type'), /^application\/json/);
  const entry = (await index.json()).data.seats.S11_4;
  const part = await fetch(`${origin}${ATLAS}${entry.key}`);
  assert.equal(part.status, 200);
  assert.deepEqual((await part.json()).data.accounts.map((a) => a.name), ['Smt MEMBER TEN(18th Lok Sabha)']);
  if (siteThemes) {
    assert.equal(index.headers.get('cache-control'), 'public, max-age=31536000, immutable');
    assert.equal(part.headers.get('cache-control'), 'public, max-age=31536000, immutable');
    for (const path of ['data/mp/v1/fund/S11_4.ffffffffffff.json', 'data/mp/v1/fund/', 'data/mp/v1/fund/notes.0123456789ab.json']) {
      assert.equal((await fetch(`${origin}${ATLAS}${path}`)).status, 404, path);
    }
  }
});

test('the MP documents: the manifest and the roster it names are served as JSON, and nothing else under data/mp/ is', async () => {
  const manifest = await fetch(origin + MP_MANIFEST);
  assert.equal(manifest.status, 200);
  assert.match(manifest.headers.get('content-type'), /^application\/json/);
  const named = (await manifest.json()).documents.roster.key;
  assert.equal(named, ROSTER_KEY);
  const roster = await fetch(`${origin}${ATLAS}${named}`);
  assert.equal(roster.status, 200);
  assert.deepEqual(await roster.json(), ROSTER);
  if (siteThemes) {
    // through the Worker: read from the bucket, cached as the Worker says, and named by its commit header's rule like every answer
    assert.equal(manifest.headers.get('cache-control'), 'public, max-age=300');
    assert.equal(roster.headers.get('cache-control'), 'public, max-age=31536000, immutable');
    for (const path of ['data/mp/v1/roster.ffffffffffff.json', 'data/mp/v1/manifests/20261230T212000Z.json', 'data/mp/v1/', 'data/mp/']) {
      assert.equal((await fetch(`${origin}${ATLAS}${path}`)).status, 404, path);
    }
  }
});

/* The MLA page's link to its MP page is joined on the seat number too: by name,
   the 17 assembly seats under these two Lok Sabha seats linked to no seat. */
test('MLA page: an assembly seat under Janjgir-Champa links to that seat\'s MP page, and the link opens it', async () => {
  const { page, problems } = await openPage('/elections/india/mla/?s=IN-CT&c=akaltara', '#pc-cross a');
  const link = await page.$eval('#pc-cross a', (a) => [a.textContent, a.getAttribute('href')]);
  assert.deepEqual(link, ['Janjgir-Champa →', '/elections/india/mp/?s=IN-CT&c=janjgirchampa']);
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.click('#pc-cross a')]);
  await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
  const seen = await readMp(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.deepEqual([seen.loaded, seen.seat, seen.title], ['seat', 'S26_3', 'Janjgir-Champa']);
  assert.ok(seen.assembly.includes('Akaltara'));
});

/* ── every legislature has its assembly map, and every seat its page ───────
   The record of the maps (geo/ac/coverage.json) says which legislatures are
   drawn, from whom, and which map each election was held on; these read it from
   the assembled site and hold the pages to it. */
const siteData = (rel) => JSON.parse(readFileSync(join(DIST, 'elections/india/data', rel), 'utf8'));
const coverageDoc = () => siteData('geo/ac/coverage.json');
const latestAdded = (state) => Object.entries(siteData('availability.json').ac[state].cycles)
  .filter(([, ok]) => ok).map(([y]) => Number(y)).pop();

/* What the assembly panel of a state page shows. */
const readAcPanel = (page) => page.evaluate(() => {
  const shapes = [...document.querySelectorAll('#map-ac path.ac')];
  // the text as written, not as CSS cases it
  const text = (sel) => (document.querySelector(sel)?.textContent ?? '').replace(/\s+/g, ' ').trim();
  return {
    shapes: shapes.length,
    drawn: shapes.filter((p) => (p.getAttribute('d') || '').length > 8).length,
    painted: shapes.filter((p) => !/^var\(/.test(p.style.getPropertyValue('--c'))).length,
    // seats drawn past the map's outline: the outline is the shown map's own, so there are none
    outside: (() => {
      const edge = document.querySelector('#map-ac path.edge')?.getBBox();
      if (!edge) return null;
      const past = (b) => b.x < edge.x - 1.5 || b.y < edge.y - 1.5
        || b.x + b.width > edge.x + edge.width + 1.5 || b.y + b.height > edge.y + edge.height + 1.5;
      return shapes.filter((p) => past(p.getBBox())).length;
    })(),
    caption: text('#cap-ac'), credit: text('#ac-credit'),
    noteLink: document.querySelector('#ac-credit .map-note a')?.getAttribute('href') ?? null,
    creditLink: document.querySelector('#ac-credit p:not(.map-note) a')?.getAttribute('href') ?? null,
    year: document.querySelector('#years-ac button[aria-pressed="true"]')?.textContent ?? null,
    years: [...document.querySelectorAll('#years-ac button')].map((b) => b.textContent),
    void: text('#ac-void'), panel: text('#panel-ac'),
  };
});
const acDrawn = (page, n) => page.waitForFunction(
  (want) => document.querySelectorAll('#map-ac path.ac').length === want && !document.querySelector('#years-ac button[disabled]'),
  { timeout: 15000 }, n);

const NEW_LEGISLATURES = ['IN-AP', 'IN-AR', 'IN-AS', 'IN-DL', 'IN-GA', 'IN-GJ', 'IN-HP', 'IN-JH', 'IN-JK', 'IN-KA', 'IN-KL',
  'IN-MP', 'IN-MH', 'IN-MN', 'IN-ML', 'IN-MZ', 'IN-NL', 'IN-PY', 'IN-RJ', 'IN-SK', 'IN-TG', 'IN-TR', 'IN-UT'];

test('the 23 legislatures added: each state page draws its assembly map, painted with its latest result, and credits it', async () => {
  const coverage = coverageDoc();
  assert.equal(Object.keys(coverage.checked).length, 31);
  const esri = coverage.sources['esri-india'];
  for (const state of NEW_LEGISLATURES) {
    const cover = coverage.checked[state];
    const map = cover.maps[cover.current];
    const onMap = map.acs - Object.keys(map.no_territory ?? {}).length;
    const year = latestAdded(state);
    const result = siteData(`results/ac/${state}/${year}.json`);
    const { page, problems } = await openPage(`/elections/india/state/?s=${state}`, '#map-ac path.ac');
    await acDrawn(page, onMap);
    await page.waitForFunction(() => /seat/.test(document.querySelector('#cap-ac')?.textContent ?? ''), { timeout: 15000 });
    const seen = await readAcPanel(page);
    await page.close();
    assert.deepEqual(problems, [], state);
    assert.equal(map.source, 'esri-india', state);
    assert.equal(seen.shapes, onMap, `${state}: one shape a seat that has territory`);
    assert.equal(seen.drawn, onMap, `${state}: every shape has an outline`);
    assert.equal(seen.outside, 0, `${state}: no seat is drawn past the map's outline`);
    assert.equal(seen.year, String(year), `${state}: the latest general election is the one shown`);
    const withResult = Object.keys(result.constituencies).filter((no) => !(no in (map.no_territory ?? {}))).length;
    assert.equal(seen.painted, withResult, `${state}: every seat with a result is filled with its party`);
    assert.equal(seen.painted + Object.keys(result.no_result ?? {}).length, onMap, `${state}: the rest are the seats the report has no result for`);
    assert.match(seen.caption, new RegExp(`^${Object.keys(result.constituencies).length} seats?$`), state);
    assert.match(seen.credit, /Assembly boundaries: Esri India, “India Legislative Assembly Boundaries”, fetched 2026-12-\d\d\./, state);
    assert.ok(seen.credit.endsWith(esri.basis), `${state}: ${seen.credit}`);
    assert.equal(esri.basis, 'Reused under a licence held by the owner (owner statements 2026-12-28).');
    assert.equal(seen.creditLink, esri.url, state);
    assert.equal(seen.void, '', `${state}: no "no map" sentence`);
    assert.doesNotMatch(seen.panel, /licensed for viewing|There is no map/, state);
  }
});

test('the 23 legislatures added: a Lok Sabha seat of each lists its assembly seats, and one opens its MLA page with the latest result', async () => {
  const coverage = coverageDoc();
  for (const state of NEW_LEGISLATURES) {
    const year = latestAdded(state);
    const pcs = siteData(`geo/ls/${state}.json`).objects.pcs.geometries.map((g) => g.properties)
      .sort((a, b) => Number(a.ls_seat_code) - Number(b.ls_seat_code));
    const acs = siteData(`geo/ac/${state}.json`).objects.acs.geometries.map((g) => g.properties);
    const pc = pcs[0];
    const under = acs.filter((a) => String(a.pcno) === String(pc.ls_seat_code)).sort((a, b) => a.no - b.no);
    const state_page = await openPage(`/elections/india/state/?s=${state}`, '#map-pc a[href*="/mp/"]');
    const mpHref = await state_page.page.$$eval('#map-pc a[href*="/mp/"]',
      (links, name) => links.find((a) => (a.getAttribute('aria-label') || '').startsWith(name + ','))?.getAttribute('href'), pc.ls_seat_name);
    await state_page.page.close();
    assert.ok(mpHref, `${state}: the state page links ${pc.ls_seat_name}`);
    const { page, problems } = await openPage(mpHref, '.page[data-loaded="seat"]');
    await page.waitForSelector('#ac-cross a', { timeout: 15000 });
    const listed = await page.$$eval('#ac-cross a', (links) => links.map((a) => a.textContent));
    assert.deepEqual(listed, under.map((a) => a.ac), `${state} ${pc.ls_seat_name}: its assembly seats, in seat order`);
    await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.click('#ac-cross a')]);
    await page.waitForFunction(() => !/^—?$/.test(document.querySelector('#p-name')?.textContent ?? ''), { timeout: 15000 });
    const mla = await page.evaluate(() => {
      const text = (sel) => (document.querySelector(sel)?.textContent ?? '').replace(/\s+/g, ' ').trim();
      return { address: location.pathname + location.search, seat: text('#p-const'), name: text('#p-name'), role: text('#p-role'),
        facts: text('#p-facts'), missing: text('#result-void'), parent: text('#pc-cross') };
    });
    await page.close();
    assert.deepEqual(problems, [], state);
    const first = under[0];
    const detail = siteData(`results/ac/${state}/${year}-detail.json`);
    const winner = [...detail.constituencies[String(first.no)].c].sort((a, b) => b.v - a.v)[0];
    assert.match(mla.address, new RegExp(`^/elections/india/mla/\\?s=${state}&c=`), state);
    assert.equal(mla.seat, first.ac, state);
    assert.equal(mla.name.toLowerCase(), winner.n.toLowerCase().replace(/\s+/g, ' ').trim(), `${state} ${first.ac}: the member the report returns`);
    assert.equal(mla.role, `MLA · ${year} assembly election`, state);
    assert.equal(mla.missing, '', state);
    assert.match(mla.facts, String(first.no) in (detail.uncontested ?? {}) ? /Unopposed/ : /Margin.*Votes.*Candidates/, state);
    assert.match(mla.parent, new RegExp(`this seat sits inside PC — ${pc.ls_seat_name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`), state);
    assert.ok(coverage.checked[state], state);
  }
});

test('Assam: the 2021 election is drawn on the map it was held on, and 2026 on the map since the 2023 redraw', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-AS', '#map-ac path.ac');
  await acDrawn(page, 126);
  const now = await readAcPanel(page);
  const outline2026 = await page.$eval('#map-ac path.ac[data-key="1"]', (p) => p.getAttribute('d'));
  await page.click('#years-ac button[data-year="2021"]');
  await page.waitForFunction(() => /before the 2023 redraw/.test(document.querySelector('#ac-credit')?.textContent ?? ''), { timeout: 15000 });
  await acDrawn(page, 126);
  const then = await readAcPanel(page);
  const outline2021 = await page.$eval('#map-ac path.ac[data-key="1"]', (p) => p.getAttribute('d'));
  await page.click('#years-ac button[data-year="2026"]');
  await page.waitForFunction(() => !/before the 2023 redraw/.test(document.querySelector('#ac-credit')?.textContent ?? ''), { timeout: 15000 });
  const back = await readAcPanel(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.deepEqual(now.years, ['2021', '2026']);
  assert.equal(now.year, '2026');
  assert.match(now.credit, /^Assembly boundaries: Esri India/);
  assert.equal(then.year, '2021');
  assert.equal(then.painted, 126, 'all 126 seats of the earlier map carry their 2021 result');
  assert.equal(then.outside, 0);
  assert.match(then.credit, /The 2021 election was held on the constituencies in force before the 2023 redraw: 126 seats, drawn here as they were then\./);
  assert.match(then.credit, /Assembly boundaries: DataMeet, “India_AC, assembly constituency boundaries”, fetched 2026-12-\d\d\. CC BY 2\.5 India$/);
  assert.notEqual(outline2021, outline2026, 'seat 1 before the redraw is another shape than seat 1 after it');
  assert.match(back.credit, /^Assembly boundaries: Esri India/);
  assert.equal(back.painted, 126);
});

test('Jammu and Kashmir: 2014 is drawn on its 87 seats and says its result is not available yet; 2024 on the 90 of today', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-JK', '#map-ac path.ac');
  await acDrawn(page, 90);
  const now = await readAcPanel(page);
  await page.click('#years-ac button[data-year="2014"]');
  await acDrawn(page, 87);
  const then = await readAcPanel(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.equal(now.year, '2024');
  assert.equal(now.painted, 90);
  assert.equal(then.painted, 0, 'no result has been added for 2014, so nothing is filled');
  assert.equal(then.outside, 0, 'the outline is the 87-seat map\'s own, Ladakh\'s four seats inside it');
  assert.equal(now.outside, 0);
  assert.match(then.panel, /Not available yet — Jammu and Kashmir 2014 assembly results have not been added/);
  assert.match(then.credit, /held on the constituencies in force before the 2022 redraw: 87 seats/);
  assert.match(then.credit, /DataMeet/);
});

test('Sikkim: Sangha, the seat with no territory, is named under the map and has its own page and result', async () => {
  const { page, problems } = await openPage('/elections/india/state/?s=IN-SK', '#map-ac path.ac');
  await acDrawn(page, 31);
  const seen = await readAcPanel(page);
  await page.close();
  assert.deepEqual(problems, []);
  assert.match(seen.caption, /^32 seats$/);
  assert.match(seen.credit, /Sangha \(seat 32\) has no territory, so it is not on the map; it is counted in the table below\. Sangha’s result is on its MLA page\./);
  assert.equal(seen.noteLink, '/elections/india/mla/?s=IN-SK&c=sangha');
  const mp = await openPage('/elections/india/mp/?s=IN-SK&c=sikkim', '#ac-cross a');
  const listed = await mp.page.$$eval('#ac-cross a', (links) => links.map((a) => a.textContent));
  await mp.page.close();
  assert.equal(listed.length, 32);
  assert.equal(listed[31], 'Sangha');
  const mla = await visit(seen.noteLink, '#p-role', /MLA · 2024 assembly election/);
  assert.deepEqual(mla.problems, []);
  assert.match(mla.text, /MLA · 2024 assembly election/i);
  assert.match(mla.text, /Sangha/i);
  assert.doesNotMatch(mla.text, /Result not available yet/i);
});

test('a member returned unopposed: the MLA page names them and says no poll was held (Mukto, Arunachal Pradesh)', async () => {
  const { problems, text } = await visit('/elections/india/mla/?s=IN-AR&c=mukto', '#p-facts .fact', /Unopposed/);
  assert.deepEqual(problems, []);
  assert.match(text, /Pema Khandu/i);
  assert.match(text, /Returned\s+Unopposed · no poll held/i);
  assert.doesNotMatch(text, /Margin/i);
});

test('two seats of one state with one name each open their own page (Mandvi, Gujarat)', async () => {
  const acs = siteData('geo/ac/IN-GJ.json').objects.acs.geometries.map((g) => g.properties).filter((p) => p.ac === 'Mandvi');
  assert.equal(acs.length, 2);
  const parents = [];
  for (const seat of acs) {
    const pc = siteData('geo/ls/IN-GJ.json').objects.pcs.geometries.map((g) => g.properties).find((p) => String(p.ls_seat_code) === String(seat.pcno));
    const mp = await openPage(`/elections/india/mp/?s=IN-GJ&c=${pc.ls_seat_name.toLowerCase().replace(/[^a-z0-9]/g, '')}`, '#ac-cross a');
    const href = await mp.page.$$eval('#ac-cross a', (links) => links.find((a) => a.textContent === 'Mandvi')?.getAttribute('href'));
    assert.equal(href, `/elections/india/mla/?s=IN-GJ&c=mandvi&n=${seat.no}`);
    await Promise.all([mp.page.waitForNavigation({ waitUntil: 'networkidle0' }), mp.page.click(`#ac-cross a[href$="n=${seat.no}"]`)]);
    await mp.page.waitForSelector('#pc-cross a', { timeout: 15000 });
    parents.push(await mp.page.$eval('#pc-cross a', (a) => a.textContent));
    assert.deepEqual(mp.problems, []);
    await mp.page.close();
    assert.equal(parents.at(-1), `${pc.ls_seat_name} →`);
  }
  assert.notEqual(parents[0], parents[1]);
});

test('the legislatures mapped first still draw, now with their credit; a union territory with no assembly says so', async () => {
  const coverage = coverageDoc();
  for (const [state, shapes] of [['IN-UP', 403], ['IN-HR', 90], ['IN-TN', 234]]) {
    const { page, problems } = await openPage(`/elections/india/state/?s=${state}`, '#map-ac path.ac');
    await acDrawn(page, shapes);
    await page.waitForFunction(() => /seat/.test(document.querySelector('#cap-ac')?.textContent ?? ''), { timeout: 15000 });
    const seen = await readAcPanel(page);
    await page.close();
    assert.deepEqual(problems, [], state);
    assert.equal(coverage.checked[state].maps['2008'].acs, shapes);
    assert.ok(seen.painted > shapes - 4, `${state}: ${seen.painted} of ${shapes} filled`);
    assert.equal(seen.outside, 0, state);
    assert.equal(seen.credit, 'Assembly boundaries: DataMeet, “India_AC, assembly constituency boundaries”. CC BY 2.5 India', state);
    assert.equal(seen.creditLink, 'https://github.com/datameet/maps/tree/master/assembly-constituencies');
  }
  for (const [state, name] of [['IN-CH', 'Chandigarh'], ['IN-LA', 'Ladakh']]) {
    const { page, problems } = await openPage(`/elections/india/state/?s=${state}`, '#ac-void');
    const seen = await readAcPanel(page);
    await page.close();
    assert.deepEqual(problems, [], state);
    assert.equal(seen.void, `${name} has no legislative assembly, so there is no assembly map here. The Lok Sabha map beside this is complete and can be read on its own.`);
    assert.equal(seen.shapes, 0);
    assert.doesNotMatch(seen.panel, /licensed for viewing/);
  }
});

/* ── every seat can be read and acted on ──────────────────────────────────
   No one view holds every seat of a state at a size a finger can land on: at
   360 px Uttar Pradesh's 403 seats share a frame 320 px wide. So the map zooms,
   and a territory lying in parts far apart is drawn as one inset a part. These
   measure the drawing in the browser, as built, not the map files:
   - shown whole, the seats cover at least FILL of the map's box: no map is a
     scatter of specks in an empty frame;
   - at the closest zoom the map's own buttons reach, a circle TAP px across
     fits inside every seat, on both maps of the state page of every mapped
     legislature, on a desktop screen and on the narrowest phone;
   - a visitor who taps where a state's smallest seat is, and again as the map
     zooms in on whatever the tap landed on, arrives at that seat at tap size,
     inside the frame, with its result open, and without leaving the page.
   TAP is lib/mapview.ts's: 24 CSS px, the minimum target size of WCAG 2.2
   (success criterion 2.5.8). FILL is a tenth. Measured on the site as built:
   the emptiest map drawn in one frame, Andhra Pradesh's, covers a quarter of
   its box; Puducherry in its insets covers 12% at the least (its Lok Sabha map
   on a phone); Puducherry in one frame, as it was first drawn, covered 0.04%. */
const FILL = 0.1;
const MAP_VIEWS = [
  ['a desktop screen, 1440 px', { width: 1440, height: 900 }],
  ['a phone, 360 px', { width: 360, height: 800, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }],
];
/* These pages are opened with reduced motion asked for, which the map honours:
   a zoom lands at once, so a test waits a moment, not the 280 ms of the glide.
   The glide itself is looked at by eye, not tested. */
const settle = () => new Promise((r) => setTimeout(r, 60));

async function openState(state, viewport) {
  const page = await browser.newPage();
  await page.setViewport(viewport);
  await page.emulateMediaFeatures([{ name: 'prefers-reduced-motion', value: 'reduce' }]);
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  await page.goto(`${origin}/elections/india/state/?s=${state}`, { waitUntil: 'networkidle0' });
  await page.waitForSelector('#map-ac path.ac', { timeout: 15000 });
  await page.waitForSelector('#map-pc path.pc', { timeout: 15000 });
  await page.waitForFunction(() => document.querySelector('#panels.ready'), { timeout: 15000 });
  await new Promise((r) => setTimeout(r, 250));
  return { page, problems };
}

/* The share of a map's box its seats cover, as drawn now. */
const filled = (page, id) => page.evaluate((id) => {
  const svg = document.getElementById(id);
  const pt = svg.createSVGPoint();
  const paths = [...svg.querySelectorAll('path[data-key]')];
  const boxes = paths.map((p) => p.getBBox());
  const { width, height } = svg.viewBox.baseVal;
  const N = 40;
  let hit = 0;
  for (let i = 0; i < N; i++) {
    for (let j = 0; j < N; j++) {
      pt.x = (width * (i + 0.5)) / N; pt.y = (height * (j + 0.5)) / N;
      if (paths.some((p, n) => {
        const b = boxes[n];
        return pt.x >= b.x && pt.x <= b.x + b.width && pt.y >= b.y && pt.y <= b.y + b.height && p.isPointInFill(pt);
      })) hit++;
    }
  }
  return hit / (N * N);
}, id);

/* The seats of a map inside which no circle `size` CSS px across fits, as drawn
   now: the circle's centre and 24 points round its rim must all lie in the
   seat's fill. The centre is looked for on a grid that halves down to 1 px.
   With `key`, only that seat is measured. */
const tooSmall = (page, id, size, key = null) => page.evaluate((id, size, key) => {
  const svg = document.getElementById(id);
  const pt = svg.createSVGPoint();
  const paths = [...svg.querySelectorAll('path[data-key]')].filter((p) => key === null || p.getAttribute('data-key') === key);
  const small = [];
  for (const p of paths) {
    const m = p.getScreenCTM();
    const k = Math.hypot(m.a, m.b);
    const b = p.getBBox();
    const rad = size / 2 / k;
    const inside = (x, y) => { pt.x = x; pt.y = y; return p.isPointInFill(pt); };
    let fits = false;
    for (let step = Math.max(b.width, b.height) / 4; !fits; step /= 2) {
      for (let y = b.y + rad; y <= b.y + b.height - rad && !fits; y += step) {
        for (let x = b.x + rad; x <= b.x + b.width - rad && !fits; x += step) {
          if (!inside(x, y)) continue;
          fits = true;
          for (let i = 0; i < 24 && fits; i++) fits = inside(x + rad * Math.cos((i * Math.PI) / 12), y + rad * Math.sin((i * Math.PI) / 12));
        }
      }
      if (step * k <= 1) break;
    }
    if (!fits) small.push(p.getAttribute('aria-label') ?? p.parentNode.getAttribute('aria-label'));
  }
  return { seats: paths.length, small };
}, id, size, key);

/* Press the map's own "zoom in" until it will go no closer. A map whose seats
   are all large has no zoom buttons, and is measured as it is. */
async function zoomClosest(page, id) {
  for (let presses = 0; presses < 12; presses++) {
    const button = await page.$(`#${id} + .zoom .zoom-in:not([disabled])`);
    if (!button) return presses;
    await button.click();
    await settle();
  }
  assert.fail(`${id}: still zooming in after 12 presses`);
}

for (const [where, viewport] of MAP_VIEWS) {
  test(`every mapped legislature on ${where}: shown whole each map fills its frame, and zoomed closest every seat holds a ${TAP} px circle`, async () => {
    const states = Object.keys(coverageDoc().checked).sort();
    assert.equal(states.length, 31);
    const wrong = [];
    let seats = 0;
    for (const state of states) {
      const { page, problems } = await openState(state, viewport);
      for (const id of ['map-ac', 'map-pc']) {
        const share = await filled(page, id);
        if (share < FILL) wrong.push(`${state} ${id}: shown whole, its seats cover ${(share * 100).toFixed(1)}% of the frame`);
        await zoomClosest(page, id);
        const seen = await tooSmall(page, id, TAP);
        seats += seen.seats;
        if (!seen.seats) wrong.push(`${state} ${id}: no seat drawn`);
        for (const name of seen.small) wrong.push(`${state} ${id}: ${name} is under ${TAP} px at the closest zoom`);
        // and the way back: one press shows the whole map again
        const whole = await page.$(`#${id} + .zoom .zoom-whole:not([disabled])`);
        if (whole) {
          await whole.click();
          await settle();
          const k = await page.$eval(`#${id} .view`, (g) => new DOMMatrix(getComputedStyle(g).transform).a);
          if (Math.abs(k - 1) > 1e-6) wrong.push(`${state} ${id}: "Whole map" left the map at ${k} times`);
        }
      }
      await page.close();
      if (problems.length) wrong.push(`${state}: ${problems.join('; ')}`);
    }
    assert.deepEqual(wrong, []);
    assert.ok(seats > 4000 + 543 - 10, `${seats} seats measured`);
  });
}

/* Where a seat is now, and what the page shows. `at` is where a finger aims: the
   point of the seat farthest from its edge, on a 24 by 24 grid over its box, in
   viewport coordinates (near an edge a tap lands on the neighbour as often). */
const seatNow = async (page, id, key, size) => ({
  fits: (await tooSmall(page, id, size, key)).small.length === 0,
  ...await page.evaluate((id, key) => {
    const svg = document.getElementById(id);
    const p = svg.querySelector(`path[data-key="${key}"]`);
    const m = p.getScreenCTM();
    const b = p.getBBox();
    const pt = svg.createSVGPoint();
    const inside = (x, y) => { pt.x = x; pt.y = y; return p.isPointInFill(pt); };
    const N = 24, unit = Math.min(b.width, b.height) / N;
    let at = null, deepest = -1;
    for (let i = 1; i < N; i++) {
      for (let j = 1; j < N; j++) {
        const x = b.x + (b.width * i) / N, y = b.y + (b.height * j) / N;
        if (!inside(x, y)) continue;
        let depth = 0;
        const ring = (r) => [0, 1, 2, 3, 4, 5, 6, 7].every((d) => inside(x + r * Math.cos((d * Math.PI) / 4), y + r * Math.sin((d * Math.PI) / 4)));
        while (depth < N && ring((depth + 1) * unit)) depth++;
        if (depth > deepest) { deepest = depth; pt.x = x; pt.y = y; const s = pt.matrixTransform(m); at = { x: s.x, y: s.y }; }
      }
    }
    const frame = svg.getBoundingClientRect();
    return {
      at, k: Math.hypot(m.a, m.b),
      inFrame: !!at && at.x >= frame.left && at.x <= frame.right && at.y >= frame.top && at.y <= frame.bottom,
      card: document.querySelector('#card.on h3')?.textContent ?? null,
      address: location.pathname + location.search,
    };
  }, id, key),
});

/* The seat of a map drawn smallest when the map is shown whole. */
const smallestSeat = (page, id) => page.evaluate((id) => {
  let best = null;
  for (const p of document.querySelectorAll(`#${id} path[data-key]`)) {
    const b = p.getBoundingClientRect();
    const side = Math.min(b.width, b.height);
    if (!best || side < best.side) {
      const link = p.closest('a');
      best = { side, key: p.getAttribute('data-key'), href: link?.getAttribute('href') ?? null,
        name: (p.getAttribute('aria-label') ?? link.getAttribute('aria-label')).replace(/, (assembly|Lok Sabha) constituency$/, '') };
    }
  }
  return best;
}, id);

/* Tap (a phone) or click (a desktop) where the seat is, until it is at tap size:
   each tap that lands on a seat too small to act on zooms in on that seat. */
async function homeIn(page, id, key, touch) {
  await page.$eval(`#${id}`, (svg) => svg.scrollIntoView({ block: 'center' }));
  const taps = [];
  for (let n = 0; n < 6; n++) {
    const now = await seatNow(page, id, key, TAP);
    taps.push(now);
    if (now.fits || !now.at) break;
    if (touch) await page.touchscreen.tap(now.at.x, now.at.y); else await page.mouse.click(now.at.x, now.at.y);
    await settle();
  }
  return taps;
}

test('a phone: tapping where the smallest assembly seat of each legislature is zooms in until that seat is at tap size, in the frame, with its result open', async () => {
  const [, viewport] = MAP_VIEWS[1];
  const wrong = [];
  for (const state of Object.keys(coverageDoc().checked).sort()) {
    const { page, problems } = await openState(state, viewport);
    const seat = await smallestSeat(page, 'map-ac');
    const taps = await homeIn(page, 'map-ac', seat.key, true);
    const last = taps.at(-1);
    const label = `${state}: ${seat.name}, drawn ${seat.side.toFixed(1)} px across`;
    if (!last.fits) wrong.push(`${label}: still under ${TAP} px after ${taps.length - 1} taps`);
    else if (!last.inFrame) wrong.push(`${label}: at tap size, but outside the frame`);
    else if (last.card !== seat.name) {
      // the last tap landed on a neighbour, whose result is open: at tap size a tap on the seat opens its own, and zooms no more
      await page.touchscreen.tap(last.at.x, last.at.y);
      await settle();
      const after = await seatNow(page, 'map-ac', seat.key, TAP);
      if (after.card !== seat.name) wrong.push(`${label}: tapped at tap size, the card open is ${after.card}`);
      if (Math.abs(after.k - last.k) > 1e-6) wrong.push(`${label}: a tap at tap size zoomed again`);
    }
    if (last.address !== `/elections/india/state/?s=${state}`) wrong.push(`${label}: the page left for ${last.address}`);
    await page.close();
    if (problems.length) wrong.push(`${state}: ${problems.join('; ')}`);
  }
  assert.deepEqual(wrong, []);
});

test('a small Lok Sabha seat: the first tap or click zooms in instead of opening a page, and at tap size it opens its MP page', async () => {
  for (const [state, [where, viewport]] of [['IN-MH', MAP_VIEWS[1]], ['IN-UP', MAP_VIEWS[1]], ['IN-TG', MAP_VIEWS[1]], ['IN-MH', MAP_VIEWS[0]]]) {
    const touch = !!viewport.hasTouch;
    const { page, problems } = await openState(state, viewport);
    const seat = await smallestSeat(page, 'map-pc');
    assert.ok(seat.side < TAP, `${state} on ${where}: ${seat.name} starts under tap size (${seat.side.toFixed(1)} px)`);
    const taps = await homeIn(page, 'map-pc', seat.key, touch);
    const last = taps.at(-1);
    assert.ok(taps.length > 1 && last.fits && last.inFrame, `${state} on ${where}: ${seat.name} is brought to tap size in the frame (${taps.length - 1} taps)`);
    assert.ok(taps.every((t) => t.address === `/elections/india/state/?s=${state}`), `${state} on ${where}: no page opened on the way`);
    await Promise.all([
      page.waitForNavigation({ waitUntil: 'networkidle0' }),
      touch ? page.touchscreen.tap(last.at.x, last.at.y) : page.mouse.click(last.at.x, last.at.y),
    ]);
    await page.waitForSelector('.page[data-loaded]', { timeout: 15000 });
    const opened = await page.evaluate(() => [location.pathname + location.search, document.querySelector('#p-const')?.textContent]);
    await page.close();
    assert.deepEqual(problems, [], `${state} on ${where}`);
    assert.equal(opened[0], seat.href, `${state} on ${where}: the seat's own MP page`);
    assert.equal(opened[1].toLowerCase(), seat.name.toLowerCase(), `${state} on ${where}`);
  }
});

test('a zoomed map is moved by a drag, which opens no page; "Whole map" brings it back', async () => {
  const { page, problems } = await openState('IN-MH', MAP_VIEWS[0][1]);
  await page.$eval('#map-pc', (svg) => svg.scrollIntoView({ block: 'center' }));
  await (await page.$('#map-pc + .zoom .zoom-in')).click();
  await settle();
  const read = () => page.$eval('#map-pc .view', (g) => { const m = new DOMMatrix(getComputedStyle(g).transform); return { k: m.a, x: m.e, y: m.f }; });
  const before = await read();
  const box = await (await page.$('#map-pc')).boundingBox();
  const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 60, from.y + 40, { steps: 6 });
  await page.mouse.up();
  await settle();
  const after = await read();
  assert.equal(before.k, 2);
  assert.deepEqual([after.k, Math.round(after.x - before.x), Math.round(after.y - before.y)], [2, 60, 40]);
  assert.equal(await page.evaluate(() => location.pathname), '/elections/india/state/', 'the drag ended over a seat and opened nothing');
  // a drag never shows past the map's own edge
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 30, from.y + 30, { steps: 5 });
  await page.mouse.move(from.x + 5000, from.y + 5000, { steps: 4 });
  await page.mouse.up();
  await settle();
  assert.deepEqual(await read(), { k: 2, x: 0, y: 0 });
  await (await page.$('#map-pc + .zoom .zoom-whole')).click();
  await settle();
  assert.deepEqual(await read(), { k: 1, x: 0, y: 0 });
  assert.equal(await page.$eval('#map-pc + .zoom .zoom-out', (b) => b.disabled), true);
  await page.close();
  assert.deepEqual(problems, []);
});

const viewOf = (page, id) => page.$eval(`#${id} .view`, (g) => {
  const m = new DOMMatrix(getComputedStyle(g).transform);
  return { k: m.a, x: m.e, y: m.f };
});
const zoomIn = async (page, id, presses) => {
  await page.$eval(`#${id}`, (svg) => svg.scrollIntoView({ block: 'center' }));
  for (let n = 0; n < presses; n++) {
    await (await page.$(`#${id} + .zoom .zoom-in`)).click();
    await settle();
  }
};

test('a zoomed Lok Sabha map is shown whole when a state-level year is picked, and its zoom is at rest on the next constituency year', async () => {
  const { page, problems } = await openState('IN-MH', MAP_VIEWS[0][1]);
  const pick = (year) => page.$eval(`section:has(#map-pc) button[data-year="${year}"]`, (b) => b.click());
  await zoomIn(page, 'map-pc', 2);
  assert.equal((await viewOf(page, 'map-pc')).k, 4);
  await pick(1996);
  await page.waitForSelector('#map-pc path.stf', { timeout: 15000 });
  await settle();
  assert.deepEqual(await viewOf(page, 'map-pc'), { k: 1, x: 0, y: 0 });
  assert.equal(await page.$('.map-box.zoomed'), null, 'a swipe over the map scrolls the page');
  await pick(2024);
  await page.waitForSelector('#map-pc path.pc', { timeout: 15000 });
  await settle();
  assert.deepEqual(await viewOf(page, 'map-pc'), { k: 1, x: 0, y: 0 });
  assert.deepEqual(await page.$$eval('#map-pc + .zoom button', (bs) => bs.map((b) => b.disabled)), [true, false, true]);
  await page.close();
  assert.deepEqual(problems, []);
});

test('a press let go outside a zoomed map ends there: the map does not follow the bare pointer back in', async () => {
  const { page, problems } = await openState('IN-MH', MAP_VIEWS[0][1]);
  await zoomIn(page, 'map-pc', 2);
  const before = await viewOf(page, 'map-pc');
  const box = await (await page.$('#map-pc')).boundingBox();
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + 3, y);
  await page.mouse.down();
  await page.mouse.move(box.x - 12, y);
  await page.mouse.up();
  await page.mouse.move(box.x + 40, y);
  await page.mouse.move(box.x + box.width / 2, y + 50, { steps: 5 });
  await settle();
  assert.deepEqual(await viewOf(page, 'map-pc'), before);
  assert.equal(await page.$('.map-box.dragging'), null);
  await page.close();
  assert.deepEqual(problems, []);
});

test('Enter on a Lok Sabha seat opens its MP page straight after a zoomed map was dragged by touch', async () => {
  const { page, problems } = await openState('IN-MH', MAP_VIEWS[1][1]);
  await zoomIn(page, 'map-pc', 2);
  const before = await viewOf(page, 'map-pc');
  const box = await (await page.$('#map-pc')).boundingBox();
  const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await page.touchscreen.touchStart(from.x, from.y);
  for (let n = 1; n <= 4; n++) await page.touchscreen.touchMove(from.x + 10 * n, from.y + 5 * n);
  await page.touchscreen.touchEnd();
  await settle();
  assert.notDeepEqual(await viewOf(page, 'map-pc'), before, 'the touch dragged the map');
  const href = await page.$eval('#map-pc a', (a) => { a.focus(); return a.getAttribute('href'); });
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0', timeout: 10000 }), page.keyboard.press('Enter')]);
  assert.equal(await page.evaluate(() => location.pathname + location.search), href);
  await page.close();
  assert.deepEqual(problems, []);
});

test('Tab on a zoomed map brings each seat into the frame at the same zoom, with its own result card beside it, also under a resting pointer', async () => {
  const { page, problems } = await openState('IN-UP', MAP_VIEWS[0][1]);
  await zoomIn(page, 'map-pc', 2);
  const { k } = await viewOf(page, 'map-pc');
  const box = await (await page.$('#map-pc')).boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.$eval('#map-pc a', (a) => a.focus({ preventScroll: true }));
  for (let n = 0; n < 8; n++) {
    await page.keyboard.press('Tab');
    await new Promise((r) => setTimeout(r, 250));
    const seat = await page.evaluate(() => {
      const a = document.activeElement;
      return { key: a.getAttribute('data-key'), name: a.getAttribute('aria-label').replace(/, Lok Sabha constituency$/, '') };
    });
    const now = await seatNow(page, 'map-pc', seat.key, TAP);
    assert.ok(now.inFrame, `${seat.name} is in the frame`);
    assert.equal((await viewOf(page, 'map-pc')).k, k, seat.name);
    assert.equal(now.card, seat.name);
    const seen = await page.evaluate(() => {
      const c = document.querySelector('#card').getBoundingClientRect();
      const s = document.activeElement.querySelector('path').getBoundingClientRect();
      const m = document.querySelector('#map-pc').getBoundingClientRect();
      return { mapInView: m.top >= -1 && m.bottom <= innerHeight + 1, beside: c.left < s.right + 30 && c.right > s.left - 30 && c.top < s.bottom + 30 && c.bottom > s.top - 30 };
    });
    assert.deepEqual(seen, { mapInView: true, beside: true }, seat.name);
  }
  // the pointer takes the card back as soon as it moves
  const map = await (await page.$('#map-pc')).boundingBox();
  const at = { x: map.x + map.width / 2 + 5, y: map.y + map.height / 2 + 5 };
  await page.mouse.move(at.x, at.y);
  await settle();
  const [under, card] = await page.evaluate(({ x, y }) => [
    document.elementFromPoint(x, y).closest('a')?.getAttribute('aria-label').replace(/, Lok Sabha constituency$/, ''),
    document.querySelector('#card.on h3')?.textContent], at);
  assert.ok(under);
  assert.equal(card, under);
  await page.close();
  assert.deepEqual(problems, []);
});

/* Puducherry lies in four parts hundreds of kilometres apart. Each is drawn in
   its own named frame; Mahe, which the Lok Sabha map holds no shape for, keeps
   its frame there, and the frame says so. */
for (const [where, viewport] of MAP_VIEWS) {
  test(`Puducherry on ${where}: four named insets, every seat inside its own, the result on hover or tap and the Lok Sabha seat's link in each`, async () => {
    const touch = !!viewport.hasTouch;
    const { page, problems } = await openState('IN-PY', viewport);
    const read = (id) => page.evaluate((id) => {
      const svg = document.getElementById(id);
      const frames = [...svg.querySelectorAll('rect.inset')].map((r) => r.getBoundingClientRect());
      const names = [...svg.querySelectorAll('.inset-name')].map((t) => t.textContent);
      const within = (b, f) => b.left >= f.left - 1 && b.right <= f.right + 1 && b.top >= f.top - 1 && b.bottom <= f.bottom + 1;
      const count = frames.map(() => 0);
      let astray = 0;
      const seats = [...svg.querySelectorAll('path.ac')];
      for (const p of seats) {
        const home = frames.findIndex((f) => within(p.getBoundingClientRect(), f));
        if (home < 0) astray++; else count[home]++;
      }
      const box = svg.getBoundingClientRect();
      return {
        names, count, astray, seats: seats.length,
        framesInBox: frames.every((f) => within(f, box)),
        apart: frames.every((a, i) => frames.slice(i + 1).every((b) => a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1)),
        namesInFrames: [...svg.querySelectorAll('.inset-name')].every((t, i) => within(t.getBoundingClientRect(), frames[i])),
        voids: [...svg.querySelectorAll('.inset-void')].map((t) => t.textContent),
        smallestText: Math.min(...[...svg.querySelectorAll('text')].map((t) => parseFloat(getComputedStyle(t).fontSize))),
      };
    }, id);
    const ac = await read('map-ac');
    assert.deepEqual(ac.names, ['Puducherry', 'Karaikal', 'Mahe', 'Yanam']);
    assert.deepEqual([ac.seats, ac.count, ac.astray], [30, [23, 5, 1, 1], 0], 'every seat inside its own inset');
    assert.ok(ac.framesInBox && ac.apart && ac.namesInFrames, 'the insets lie inside the map, apart, each under its name');
    assert.deepEqual(ac.voids, []);
    if (touch) assert.ok(ac.smallestText >= 12, `no text under 12 px on a phone (${ac.smallestText})`);
    assert.ok(await filled(page, 'map-ac') >= FILL);
    // the result of a seat in each inset: under the pointer on a desktop, on a tap on a phone
    for (const name of ['Yanam', 'Mahe', 'Karaikal South', 'Bahour']) {
      const key = await page.$eval(`#map-ac path[aria-label="${name}, assembly constituency"]`, (p) => p.getAttribute('data-key'));
      if (touch) {
        const taps = await homeIn(page, 'map-ac', key, true);
        assert.ok(taps.at(-1).fits && taps.at(-1).inFrame, `${name} is at tap size in the frame`);
        if (taps.length === 1) { await page.touchscreen.tap(taps[0].at.x, taps[0].at.y); await settle(); }
      } else {
        await page.$eval('#map-ac', (svg) => svg.scrollIntoView({ block: 'center' }));
        const at = (await seatNow(page, 'map-ac', key, TAP)).at;
        await page.mouse.move(at.x, at.y, { steps: 3 });
      }
      assert.equal(await page.evaluate(() => document.querySelector('#card.on h3')?.textContent), name, `${name}: its result card`);
      const whole = await page.$('#map-ac + .zoom .zoom-whole:not([disabled])');
      if (whole) { await whole.click(); await settle(); }
    }
    // the Lok Sabha map: the one seat is drawn in three insets, and Mahe's says it is not on this map
    const pc = await read('map-pc');
    assert.deepEqual(pc.names, ['Puducherry', 'Karaikal', 'Mahe', 'Yanam']);
    assert.deepEqual(pc.voids, ['Not onthis map']);
    assert.ok(pc.framesInBox && pc.apart && pc.namesInFrames);
    const href = await page.$eval('#map-pc a', (a) => a.getAttribute('href'));
    assert.match(href, /^\/elections\/india\/mp\/\?s=IN-PY&c=/);
    await page.close();
    assert.deepEqual(problems, []);
    // the seat's link works from each inset that holds a piece of it
    for (const inset of [0, 1, 3]) {
      const again = await openState('IN-PY', viewport);
      await again.page.$eval('#map-pc', (svg) => svg.scrollIntoView({ block: 'center' }));
      const at = await again.page.evaluate((inset) => {
        const svg = document.getElementById('map-pc');
        const f = svg.querySelectorAll('rect.inset')[inset].getBoundingClientRect();
        const path = svg.querySelector('path.pc');
        for (let i = 1; i < 40; i++) {
          for (let j = 1; j < 40; j++) {
            const x = f.left + (f.width * i) / 40, y = f.top + (f.height * j) / 40;
            if (document.elementFromPoint(x, y) === path) return { x, y };
          }
        }
        return null;
      }, inset);
      assert.ok(at, `inset ${pc.names[inset]} holds a piece of the Lok Sabha seat`);
      await Promise.all([
        again.page.waitForNavigation({ waitUntil: 'networkidle0' }),
        touch ? again.page.touchscreen.tap(at.x, at.y) : again.page.mouse.click(at.x, at.y),
      ]);
      assert.equal(await again.page.evaluate(() => location.pathname + location.search), href, `from the ${pc.names[inset]} inset`);
      await again.page.close();
      assert.deepEqual(again.problems, []);
    }
  });
}

/* The country list: India's card opens India's page; search, on the device over
   the small index, finds a country by an alias and jumps to its card; a page the
   list does not have leaves the address for page 1. */
test('country list: India\'s card, search by alias, and the page in the address', async () => {
  const page = await browser.newPage();
  await page.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('requestfailed', (r) => problems.push(`failed: ${r.url()} ${r.failure()?.errorText}`));
  await page.goto(`${origin}/elections/?page=999`, { waitUntil: 'networkidle0' });
  assert.equal(await page.evaluate(() => location.pathname + location.search), '/elections/', 'no page 999: the address is page 1\'s');
  // the pictures load lazily: bring the card into view first
  await page.$eval('#c-india', (el) => el.scrollIntoView());
  await page.waitForFunction(() => document.querySelector('#c-india img').complete, { timeout: 15000 });
  const india = await page.$eval('#c-india', (el) => ({
    name: el.querySelector('h2').textContent,
    open: el.querySelector('a.btn').getAttribute('href'),
    picture: el.querySelector('img').complete && el.querySelector('img').naturalWidth > 0,
  }));
  assert.deepEqual(india, { name: 'India', open: '/elections/india/', picture: true });
  await page.focus('#q');
  await page.keyboard.type('bhar');
  await page.waitForFunction(() => !document.querySelector('#qlist').hidden);
  assert.equal(await page.$eval('#qlist', (el) => el.innerText.replace(/\s+/g, ' ').trim()), 'India page 1');
  assert.equal(await page.$eval('.find output', (el) => el.textContent), '1 match');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => location.hash === '#c-india');
  assert.equal(await page.evaluate(() => document.activeElement?.closest('article')?.id), 'c-india');
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.click('#c-india a.btn')]);
  assert.equal(await page.evaluate(() => location.pathname), '/elections/india/');
  await page.close();
  assert.deepEqual(problems, []);
});

test('release notes: the link at the foot of the country list opens the page, and its own link leads back', themed, async () => {
  const { page, problems } = await openPage('/elections/', '.card');
  await Promise.all([page.waitForNavigation(), page.click('footer.foot a[href="/elections/release-notes/"]')]);
  assert.equal(new URL(page.url()).pathname, '/elections/release-notes/');
  assert.equal(await page.$eval('h1', (el) => el.textContent), 'Release notes');
  assert.equal(await page.$eval('[data-release-notes]', (el) => el.textContent), 'No release notes yet.');
  await Promise.all([page.waitForNavigation(), page.click('footer a[href="/elections/"]')]);
  assert.equal(new URL(page.url()).pathname, '/elections/');
  assert.deepEqual(problems, []);
  await page.close();
});

/* Without site-shell (the static export served as built: site-shell down, or
   unbound), no theme reaches the page. It must still draw in Classic Light from
   the :where(:root) fallback block, pin no theme, and leave the picker an empty
   element, with no error (the page tests above already cover errors). */
test('no site-shell: the page draws in Classic Light from the fallback block', { skip: !!siteThemes && 'site-shell composes this run' }, async () => {
  const page = await browser.newPage();
  await page.goto(`${origin}/elections/india/?y=2024`, { waitUntil: 'networkidle0' });
  await page.waitForSelector('#map path.pc', { timeout: 15000 });
  const seen = await page.evaluate(() => {
    const cs = getComputedStyle(document.documentElement);
    return {
      theme: document.documentElement.dataset.theme ?? null,
      surface: cs.getPropertyValue('--surface').trim(),
      accent: cs.getPropertyValue('--accent').trim(),
      scheme: cs.colorScheme,
      picker: !!customElements.get('site-theme-picker'),
      inHeader: !!document.querySelector('header site-theme-picker'),
    };
  });
  await page.close();
  assert.deepEqual(seen, { theme: null, surface: '#EEF1F8', accent: '#3A4BD8', scheme: 'light', picker: false, inHeader: true });
});

/* The shared site theme, which only site-shell supplies: run these through the
   Worker (SITE_THEMES_DIR). A stored choice must already be on <html> at the
   first frame (the composed head boot script runs before anything paints), and a
   choice made with the header picker on one page must hold on the next page,
   through the one `site-theme` localStorage key every app on the origin shares. */

test('theme: a stored choice is on the first frame of every page', themed, async () => {
  // its own profile, so the stored choice does not leak into the other tests
  const context = await browser.createBrowserContext();
  for (const [name, path, ready] of PAGES) {
    const page = await context.newPage();
    await page.evaluateOnNewDocument(() => {
      localStorage.setItem('site-theme', 'classic-dark');
      // the first animation frame runs before the first paint
      requestAnimationFrame(() => { window.__firstFrameTheme = document.documentElement.dataset.theme; });
    });
    await page.goto(origin + path, { waitUntil: 'networkidle0' });
    await page.waitForSelector(ready, { timeout: 15000 });
    assert.equal(await page.evaluate(() => window.__firstFrameTheme), 'classic-dark', name);
    await page.close();
  }
  await context.close();
});

test('theme: a choice made with the header picker carries over to the next page', themed, async () => {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  const pickerValue = () => page.evaluate(() =>
    document.querySelector('header site-theme-picker')?.shadowRoot?.querySelector('[role="option"][aria-selected="true"]')?.dataset.value);
  await page.goto(`${origin}/elections/india/?y=2024`, { waitUntil: 'networkidle0' });
  await page.waitForFunction(() => document.querySelector('header site-theme-picker')?.shadowRoot?.querySelector('[role="combobox"]'));
  assert.equal(await pickerValue(), 'system');
  const combobox = await page.evaluateHandle(() => document.querySelector('header site-theme-picker').shadowRoot.querySelector('[role="combobox"]'));
  // labelled for screen readers: the combobox is labelled by an element whose text is "Theme"
  assert.equal(await combobox.evaluate((c) => c.getRootNode().getElementById(c.getAttribute('aria-labelledby'))?.textContent), 'Theme');
  // the picker offers System, Classic Light and Classic Dark only
  assert.deepEqual(await combobox.evaluate((c) => [...c.getRootNode().querySelectorAll('[role="option"]')].map((o) => o.dataset.value)), ['system', 'classic-light', 'classic-dark']);
  // choose Classic Dark as a reader would: open the list, then click the option
  await combobox.click();
  await page.waitForFunction((c) => c.getAttribute('aria-expanded') === 'true', {}, combobox);
  const option = await combobox.evaluateHandle((c) => c.getRootNode().querySelector('[role="option"][data-value="classic-dark"]'));
  await option.click();
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'classic-dark');
  await page.goto(`${origin}/elections/india/state/?s=IN-UP&y=2024`, { waitUntil: 'networkidle0' });
  await page.waitForFunction(() => document.querySelector('header site-theme-picker')?.shadowRoot?.querySelector('[role="combobox"]'));
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'classic-dark');
  assert.equal(await pickerValue(), 'classic-dark');
  await context.close();
  assert.deepEqual(problems, []);
});

/* Slate Light and Slate Dark were removed from the shared themes. A reader who
   stored one of them lands on System (Classic Light or Classic Dark through
   prefers-color-scheme) from the first frame, with no error. */
for (const [stored, scheme, expected] of [['slate-light', 'light', 'classic-light'], ['slate-dark', 'dark', 'classic-dark']]) {
  test(`theme: a stored ${stored} falls back to System from the first frame`, themed, async () => {
    const context = await browser.createBrowserContext();
    const page = await context.newPage();
    const problems = [];
    page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
    page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
    await page.emulateMediaFeatures([{ name: 'prefers-color-scheme', value: scheme }]);
    await page.evaluateOnNewDocument((id) => {
      localStorage.setItem('site-theme', id);
      requestAnimationFrame(() => { window.__firstFrameTheme = document.documentElement.dataset.theme; });
    }, stored);
    await page.goto(`${origin}/elections/india/?y=2024`, { waitUntil: 'networkidle0' });
    await page.waitForFunction(() => document.querySelector('header site-theme-picker')?.shadowRoot?.querySelector('[role="combobox"]'));
    assert.equal(await page.evaluate(() => window.__firstFrameTheme), expected);
    assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), expected);
    assert.equal(await page.evaluate(() =>
      document.querySelector('header site-theme-picker').shadowRoot.querySelector('[role="option"][aria-selected="true"]')?.dataset.value), 'system');
    await context.close();
    assert.deepEqual(problems, []);
  });
}

/* The site path site-shell draws at the top of each page's masthead (the page
   places <site-slot name="site-path">): the row of the site's apps, one line,
   the atlas marked as the current app and linked to its root, /elections/; then,
   on a line of its own, the page's trail, led by the atlas. The page's own
   heading sits under both, never beside the row. On a portrait phone the row
   scrolls sideways with the atlas scrolled into view and a faded edge where more
   apps lie past it, and nothing opens a sheet. It must still be there once the
   page has hydrated: React must not replace it. */
const ATLAS_ROOT = '/elections/';
const TRAILS = {
  'country list': [],
  'national, 2024': ['Election Atlas', 'India'],
  'state, Uttar Pradesh 2024': ['Election Atlas', 'India', 'Uttar Pradesh'],
  'MP, Gorakhpur': ['Election Atlas', 'India', 'Uttar Pradesh', 'Gorakhpur'],
  'MLA, Agiaon': ['Election Atlas', 'India', 'Bihar', 'Agiaon (SC)'],
};
const pathPages = PAGES.filter(([name]) => name in TRAILS);
// The page's own heading: the masthead's eyebrow, or the country list's title.
const HEADING = 'header .lbl, main .top h1';

/* What the site path looks like on the page, once it has drawn. */
async function readPath(viewport, path, ready) {
  const page = await browser.newPage();
  await page.setViewport(viewport);
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector(ready, { timeout: 15000 });
  // site.js scrolls the current app into view once the row has drawn
  await page.waitForFunction(() => {
    const row = document.querySelector('header site-slot[name="site-path"] .sp-apps');
    const cur = row?.querySelector('[aria-current]');
    if (!cur) return true;
    const r = row.getBoundingClientRect(), c = cur.getBoundingClientRect();
    return c.left >= r.left - 1 && c.right <= r.right + 1;
  }, { timeout: 5000 }).catch(() => {});
  const seen = await page.evaluate((headingSel) => {
    const slot = document.querySelector('header site-slot[name="site-path"]');
    const nav = slot?.querySelector('nav.sp');
    if (!nav) return null;
    const row = nav.querySelector('.sp-apps');
    const trail = slot.querySelector('.sp-trail');
    const heading = document.querySelector(headingSel);
    const rr = row.getBoundingClientRect();
    const items = [...row.querySelectorAll(':scope > li')];
    const targets = [...row.querySelectorAll('a')].map((el) => {
      const r = el.getBoundingClientRect();
      return { text: el.textContent.trim(), w: r.width, h: r.height };
    });
    const cur = row.querySelector('[aria-current]');
    const cr = cur?.getBoundingClientRect();
    // the tap area of each app in view: what a press just inside each edge lands on
    const hits = [...row.querySelectorAll('a')].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.left >= rr.left && r.right <= rr.right;
    }).every((el) => {
      const r = el.getBoundingClientRect();
      return [[r.left + 1, r.top + r.height / 2], [r.right - 1, r.top + r.height / 2]]
        .every(([x, y]) => el.contains(document.elementFromPoint(x, y)));
    });
    return {
      oneLine: new Set(items.map((li) => Math.round(li.getBoundingClientRect().top))).size === 1,
      apps: items.map((li) => li.querySelector('a').textContent.replace(/\(.*\)/, '').trim()),
      current: [...row.querySelectorAll('[aria-current]')].map((el) => [el.querySelector('.sp-label')?.textContent, el.getAttribute('href'), el.getAttribute('aria-current')]),
      currentInView: !!cr && cr.left >= rr.left - 1 && cr.right <= rr.right + 1,
      scrolls: row.scrollWidth > row.clientWidth + 1,
      more: row.dataset.more ?? null,
      trail: trail ? [...trail.querySelectorAll('li')].map((li) => li.textContent.trim()) : [],
      here: trail?.querySelector('li:last-child [aria-current="page"]')?.textContent ?? null,
      // the trail is on its own line under the row, and the page's heading under both
      trailUnder: !trail || trail.getBoundingClientRect().top >= rr.bottom - 1,
      headingUnder: !!heading && heading.getBoundingClientRect().top >= (trail ?? row).getBoundingClientRect().bottom - 1,
      targets,
      hits,
      // no app-local site-path sheet: the only dialog a page owns is the country list's regime dialog
      sheet: !!document.querySelector('dialog:not(.regime-dlg), .sp-pill, .sp-sheet'),
      backLink: !!document.querySelector('header .back'),
    };
  }, HEADING);
  return { page, problems, seen };
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1280, height: 800 },
  { width: 844, height: 390, isMobile: true, hasTouch: true },
  { width: 390, height: 844, isMobile: true, hasTouch: true },
]) {
  const phone = viewport.width < 600;
  test(`site path at ${viewport.width}x${viewport.height}: one row of apps, the atlas current, the trail and then the heading under it`, themed, async () => {
    for (const [name, path, ready] of pathPages) {
      const { page, problems, seen } = await readPath(viewport, path, ready);
      await page.close();
      assert.ok(seen, `${name}: the site path is drawn and survives hydration`);
      assert.deepEqual(problems, [], name);
      assert.equal(seen.oneLine, true, `${name}: the apps are one line`);
      assert.ok(seen.apps.length >= 5 && seen.apps.includes('Election Atlas'), `${name}: every app is in the row: ${seen.apps}`);
      const root = TRAILS[name].length === 0;
      assert.deepEqual(seen.current, [['Election Atlas', ATLAS_ROOT, root ? 'page' : 'true']], `${name}: the atlas is the current app`);
      assert.equal(seen.currentInView, true, `${name}: the atlas is in view`);
      assert.deepEqual(seen.trail, TRAILS[name], `${name}: the page's trail`);
      assert.equal(seen.here, TRAILS[name].at(-1) ?? null, `${name}: the trail ends on the current page`);
      assert.equal(seen.trailUnder, true, `${name}: the trail is on its own line under the row`);
      assert.equal(seen.headingUnder, true, `${name}: the page's heading sits under the site path, not beside it`);
      assert.equal(seen.sheet, false, `${name}: no sheet`);
      assert.equal(seen.backLink, false, `${name}: the site path replaces the page's back link`);
      assert.equal(seen.hits, true, `${name}: every app in view takes a press across its width`);
      for (const t of seen.targets) assert.ok(t.h >= 44 && t.w >= 44, `${name}: "${t.text}" is ${t.w}x${t.h}, a 44 px target`);
      if (phone) {
        // reads as scrollable: wider than the screen, with a faded edge
        assert.equal(seen.scrolls, true, `${name}: the row scrolls sideways`);
        assert.ok(seen.more, `${name}: an edge with more apps past it fades`);
      } else {
        assert.equal(seen.scrolls, false, `${name}: the row fits inline`);
      }
    }
  });
}

test('site path: the trail leads back up the atlas to the country list', themed, async () => {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  await page.goto(`${origin}/elections/india/mp/?s=IN-UP&c=gorakhpur`, { waitUntil: 'networkidle0' });
  await Promise.all([page.waitForNavigation(), page.click('.sp-trail a[href*="state/"]')]);
  assert.equal(new URL(page.url()).pathname + new URL(page.url()).search, '/elections/india/state/?s=IN-UP');
  await page.waitForSelector('#map-pc path', { timeout: 15000 });
  await Promise.all([page.waitForNavigation(), page.click('.sp-trail a[href="/elections/india/"]')]);
  assert.equal(new URL(page.url()).pathname, '/elections/india/');
  await page.waitForSelector('#map path.pc', { timeout: 15000 });
  await Promise.all([page.waitForNavigation(), page.click(`.sp-trail a[href="${ATLAS_ROOT}"]`)]);
  assert.equal(new URL(page.url()).pathname, ATLAS_ROOT);
  await page.close();
});

/* Without site-shell the slot keeps the page's own back link: home from the
   country list, the country list from the national page, India from a state,
   and the seat's own state from an MP or MLA page. */
test('no site-shell: each page keeps its back link', { skip: !!siteThemes && 'site-shell composes this run' }, async () => {
  for (const [path, ready, text, href] of [
    ['/elections/', '.card', '← Akshay Prabhakant', '/'],
    ['/elections/india/?y=2024', '#map path.pc', '← Election Atlas', '/elections/'],
    ['/elections/india/state/?s=IN-UP&y=2024', '#map-pc path', '← India', '/elections/india/'],
    ['/elections/india/mp/?s=IN-PB&c=bathinda', '.page', '← State', '/elections/india/state/?s=IN-PB'],
    ['/elections/india/mp/?s=IN-WB&c=krishnagar', '#seat-links a', '← State', '/elections/india/state/?s=IN-WB'],
    ['/elections/india/mla/?s=IN-BR&c=agiaon', '.page', '← State', '/elections/india/state/?s=IN-BR'],
  ]) {
    const page = await browser.newPage();
    await page.goto(origin + path, { waitUntil: 'networkidle0' });
    await page.waitForSelector(ready, { timeout: 15000 });
    await page.waitForFunction((h) => document.querySelector('header site-slot .back')?.getAttribute('href') === h, { timeout: 15000 }, href)
      .catch(() => {});
    const back = await page.evaluate(() => {
      const a = document.querySelector('header site-slot[name="site-path"] > a.back');
      return a && [a.textContent, a.getAttribute('href')];
    });
    await page.close();
    assert.deepEqual(back, [text, href], path);
  }
});

/* On a phone every page lays out at exactly the screen's width: nothing pokes
   past the right edge, so the browser never zooms the whole page out to fit it
   (a 581 px year strip on a 390 px phone shrank every page's type by a third).
   A row that needs more room, like the year strip, scrolls inside its own box.
   Both themes, where site-shell supplies them. */
const PHONE_THEMES = siteThemes ? ['classic-light', 'classic-dark'] : [null];

/* The page's layout width and, when it is wider than the screen, the elements
   reaching furthest past the screen's right edge (none is the page's own box).
   A mobile browser widens its layout viewport to hold content wider than the
   screen and zooms out, so innerWidth alone grows with the overflow: both it
   and scrollWidth are compared with the screen's own width. */
async function readLayoutWidth(context, viewport, theme, path, ready) {
  const page = await context.newPage();
  await page.setViewport(viewport);
  if (theme) await page.evaluateOnNewDocument((id) => localStorage.setItem('site-theme', id), theme);
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector(ready, { timeout: 15000 });
  const seen = await page.evaluate((screenWidth) => {
    const root = document.documentElement;
    const past = [...document.body.querySelectorAll('*')]
      .map((el) => ({ el, right: Math.round(el.getBoundingClientRect().right) }))
      .filter(({ right }) => right > screenWidth)
      .sort((a, b) => b.right - a.right)
      .slice(0, 3)
      .map(({ el, right }) => `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ''}${el.classList.length ? `.${[...el.classList].join('.')}` : ''} → ${right}`);
    return { scrollWidth: root.scrollWidth, innerWidth, theme: root.dataset.theme ?? null, past };
  }, viewport.width);
  await page.close();
  return seen;
}

for (const width of [360, 390, 412]) {
  test(`phone at ${width} px: every page lays out at exactly the screen's width`, async () => {
    const viewport = { width, height: 800, isMobile: true, hasTouch: true, deviceScaleFactor: 3 };
    const wrong = [];
    for (const theme of PHONE_THEMES) {
      const context = await browser.createBrowserContext();
      for (const [name, path, ready] of PAGES) {
        const seen = await readLayoutWidth(context, viewport, theme, path, ready);
        const label = theme ? `${name} (${theme})` : name;
        if (seen.theme !== theme) wrong.push(`${label}: draws in ${seen.theme}`);
        if (seen.scrollWidth !== width || seen.innerWidth !== width) {
          wrong.push(`${label}: lays out at ${seen.scrollWidth} px (innerWidth ${seen.innerWidth}); past the edge: ${seen.past.join(', ')}`);
        }
      }
      await context.close();
    }
    assert.deepEqual(wrong, []);
  });
}

/* The footer credits come after everything above them: no row, list item,
   heading or control of the page is drawn under the footer. The national page
   is one screen on a desktop, and on a phone it flows, so the party table pushes
   the footer down rather than running on under it (at 390 px the table once
   overflowed a bounded region and the credits sat across its BJP and INC rows).
   Every atlas page, on each phone width, a tablet and a desktop one, in both themes. */
async function readFooterOverlaps(context, viewport, theme, path, ready) {
  const page = await context.newPage();
  await page.setViewport(viewport);
  if (theme) await page.evaluateOnNewDocument((id) => localStorage.setItem('site-theme', id), theme);
  await page.goto(origin + path, { waitUntil: 'networkidle0' });
  await page.waitForSelector(ready, { timeout: 15000 });
  const seen = await page.evaluate(() => {
    const footer = document.querySelector('footer.credits');
    if (!footer) return null;
    const fb = footer.getBoundingClientRect();
    return [...document.querySelectorAll('td,th,tr,li,p,h1,h2,h3,button,a')]
      .filter((el) => !footer.contains(el) && !el.contains(footer))
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'
          && r.bottom > fb.top + 1 && r.top < fb.bottom - 1 && r.right > fb.left && r.left < fb.right;
      })
      .map((el) => `${el.tagName.toLowerCase()} "${el.textContent.trim().replace(/\s+/g, ' ').slice(0, 24)}"`);
  });
  await page.close();
  return seen;
}

for (const viewport of [
  ...[360, 390, 412].map((width) => ({ width, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 3 })),
  { width: 800, height: 1000 },
  { width: 1280, height: 800 },
]) {
  test(`footer at ${viewport.width} px: nothing on any atlas page is drawn under the credits`, async () => {
    const wrong = [];
    for (const theme of PHONE_THEMES) {
      const context = await browser.createBrowserContext();
      for (const [name, path, ready] of PAGES.filter(([n]) => n !== 'country list' && n !== 'release notes')) {
        const hits = await readFooterOverlaps(context, viewport, theme, path, ready);
        const label = theme ? `${name} (${theme})` : name;
        if (hits === null) wrong.push(`${label}: no footer.credits`);
        else if (hits.length) wrong.push(`${label}: ${hits.length} under the credits: ${hits.slice(0, 4).join(', ')}`);
      }
      await context.close();
    }
    assert.deepEqual(wrong, []);
  });
}

/* The V-Dem regime pill on each country card of /elections (landing/render.mjs:
   regimePill, regimeDialog and the dialog wiring in CLIENT): "V-Dem · Electoral
   autocracy" on India's card, a button that opens the page's one native <dialog>
   explaining Regimes of the World with India's tier marked, and the slanted-arrow
   link to India's view on the data source in a new tab. Neither sits inside one
   of the card's links and neither opens the country page. The dialog closes on
   Escape, on the backdrop and with its close button, and focus returns to the
   pill each time. Both themes, where site-shell supplies them. The nation page
   shows none of it. */
async function openList(context, viewport, theme) {
  const page = await context.newPage();
  await page.setViewport(viewport);
  if (theme) await page.evaluateOnNewDocument((id) => localStorage.setItem('site-theme', id), theme);
  await page.goto(`${origin}/elections/`, { waitUntil: 'networkidle0' });
  await page.waitForSelector('#c-india .regime-btn', { timeout: 15000 });
  return page;
}
const PILL = '#c-india .regime-btn';
const dialogOpen = (page) => page.evaluate(() => document.querySelector('dialog.regime-dlg')?.open ?? null);
const focusedIsPill = (page) => page.evaluate(() => document.activeElement?.classList.contains('regime-btn') && !!document.activeElement.closest('#c-india'));
const here = (page) => page.evaluate(() => location.pathname + location.search);

test('regime pill on India\'s card: reads as V-Dem rates it, sits outside the card\'s links, and its dialog opens, closes three ways and gives focus back', async () => {
  const context = await browser.createBrowserContext();
  const page = await openList(context, { width: 1440, height: 900 }, PHONE_THEMES[0]);
  const problems = [];
  page.on('console', (m) => { if (isProblem(m)) problems.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  const pill = await page.evaluate(() => {
    const btn = document.querySelector('#c-india .regime-btn');
    const link = document.querySelector('#c-india .regime-link');
    return {
      text: btn?.textContent, haspopup: btn?.getAttribute('aria-haspopup'),
      controls: !!document.getElementById(btn?.getAttribute('aria-controls') ?? ''),
      inLink: !!btn?.closest('a') || !!link?.parentElement?.closest('a'),
      onCard: !!btn?.closest('article.card') && !!link?.closest('article.card'),
      href: link?.getAttribute('href'), target: link?.getAttribute('target'), rel: link?.getAttribute('rel'),
      name: link?.getAttribute('aria-label'),
      dialogs: document.querySelectorAll('dialog').length,
      tabbable: [btn, link].every((el) => el && el.tabIndex >= 0),
    };
  });
  assert.deepEqual(pill, {
    text: 'V-Dem · Electoral autocracy', haspopup: 'dialog', controls: true, inLink: false, onCard: true,
    href: 'https://ourworldindata.org/grapher/political-regime?country=~IND', target: '_blank', rel: 'noopener',
    name: 'India’s V-Dem rating on Our World in Data (opens in a new tab)', dialogs: 1, tabbable: true,
  });
  assert.equal(await dialogOpen(page), false);

  // keyboard: the pill is a tab stop; Enter opens, Escape closes, focus returns
  await page.focus(PILL);
  await page.keyboard.press('Enter');
  await page.waitForSelector('dialog.regime-dlg[open]');
  assert.equal(await here(page), '/elections/', 'the pill opens the dialog, not the country page');
  const shown = await page.evaluate(() => {
    const d = document.querySelector('dialog.regime-dlg');
    const own = d.querySelector('.regime-tiers li[aria-current="true"]');
    return {
      tier: d.dataset.tier,
      title: d.querySelector('h2').textContent,
      asof: d.querySelector('.regime-asof').textContent,
      tiers: [...d.querySelectorAll('.regime-tiers .regime-name')].map((el) => el.textContent),
      own: own?.dataset.tier, ownTag: own?.querySelector('.regime-tag')?.textContent,
      otherTags: [...d.querySelectorAll('.regime-tiers li:not([aria-current]) .regime-tag')].filter((t) => !t.hidden).length,
      who: [...d.querySelectorAll('.regime-who')].map((el) => el.textContent),
      headingInk: getComputedStyle(d.querySelector('.regime-own')).color,
      ownRowInk: own ? getComputedStyle(own.querySelector('h3')).color : null,
      rowInks: new Set([...d.querySelectorAll('.regime-tiers h3')].map((h) => getComputedStyle(h).color)).size,
      criteria: [...d.querySelectorAll('.regime-tiers li > p:first-of-type')].map((p) => p.textContent),
      sources: [...d.querySelectorAll('.regime-dlg-foot a')].map((a) => a.href),
      labelled: d.getAttribute('aria-labelledby') === d.querySelector('h2').id,
    };
  });
  assert.equal(shown.tier, 'electoral-autocracy');
  assert.equal(shown.title, 'India is rated an electoral autocracy');
  assert.equal(shown.asof, 'V-Dem v16 (2026), data year 2025');
  assert.deepEqual(shown.tiers, ['Closed autocracy', 'Electoral autocracy', 'Electoral democracy', 'Liberal democracy']);
  assert.equal(shown.own, 'electoral-autocracy');
  assert.equal(shown.ownTag, 'India, 2025');
  assert.equal(shown.otherTags, 0, 'only the country\'s own tier is tagged');
  assert.deepEqual(shown.who, ['India', 'India'], 'the title and the sources name the country');
  assert.equal(shown.rowInks, 4, 'each tier row draws its heading in its own tier ink');
  assert.equal(shown.headingInk, shown.ownRowInk, 'the title names the tier in that tier\'s ink, as its row does');
  assert.ok(shown.labelled);
  // the criteria V-Dem uses, each named somewhere in the four tiers
  for (const term of ['multi-party', 'free and fair', 'suffrage', 'freedom of expression', 'freedom of association', 'rule of law', 'judicial and legislative constraints']) {
    assert.ok(shown.criteria.some((c) => c.includes(term)), term);
  }
  assert.ok(shown.sources.some((u) => u.includes('codebook_v16.pdf')), 'codebook');
  assert.ok(shown.sources.some((u) => u.includes('10.17645/pag.v6i1.1214')), '2018 article');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('dialog.regime-dlg').open);
  assert.ok(await focusedIsPill(page), 'focus returns to the pill after Escape');

  // mouse: click opens, the close button closes
  await page.click(PILL);
  await page.waitForSelector('dialog.regime-dlg[open]');
  await page.click('dialog.regime-dlg .regime-close');
  await page.waitForFunction(() => !document.querySelector('dialog.regime-dlg').open);
  assert.ok(await focusedIsPill(page), 'focus returns to the pill after the close button');

  // a click on the backdrop closes; one inside the dialog does not
  await page.click(PILL);
  await page.waitForSelector('dialog.regime-dlg[open]');
  await page.click('dialog.regime-dlg .regime-intro');
  assert.equal(await dialogOpen(page), true, 'a click on the dialog\'s own text keeps it open');
  // a drag that starts on the dialog's text and ends on the backdrop is a selection, not a dismissal
  const intro = await page.$eval('dialog.regime-dlg .regime-intro', (el) => { const r = el.getBoundingClientRect(); return { x: r.left + 20, y: r.top + 8 }; });
  await page.mouse.move(intro.x, intro.y);
  await page.mouse.down();
  await page.mouse.move(8, 8, { steps: 4 });
  await page.mouse.up();
  assert.equal(await dialogOpen(page), true, 'a selection dragged out onto the backdrop keeps it open');
  // a click on the dialog's own box edge (where a scrollbar sits) is inside the box
  const edge = await page.$eval('dialog.regime-dlg', (el) => { const r = el.getBoundingClientRect(); return { x: r.right - 2, y: r.top + r.height / 2 }; });
  await page.mouse.click(edge.x, edge.y);
  assert.equal(await dialogOpen(page), true, 'a click on the dialog\'s own edge keeps it open');
  // a right-click on the backdrop is not a dismissal, and leaves nothing behind: a
  // keyboard activation inside the dialog afterwards (a click at 0,0) keeps it open
  await page.mouse.click(8, 8, { button: 'right' });
  assert.equal(await dialogOpen(page), true, 'a right-click on the backdrop keeps it open');
  await page.evaluate(() => {
    const a = document.querySelector('dialog.regime-dlg .regime-dlg-foot a');
    a.addEventListener('click', (e) => e.preventDefault(), { once: true });
    a.focus();
  });
  await page.keyboard.press('Enter');
  assert.equal(await dialogOpen(page), true, 'activating a link inside by keyboard keeps it open');
  await page.mouse.click(8, 8);
  await page.waitForFunction(() => !document.querySelector('dialog.regime-dlg').open);
  assert.ok(await focusedIsPill(page), 'focus returns to the pill after a backdrop click');
  assert.equal(await here(page), '/elections/', 'nothing so far has left the list');

  // The pills come and go with their cards (the pager swaps cards in from
  // /elections/cards/N.json), so the list listens, not each pill: a card swapped
  // in just now opens the dialog the same way.
  await page.evaluate(async () => {
    const ol = document.querySelector('.list');
    ol.innerHTML = (await (await fetch('/elections/cards/1.json')).json()).html;
  });
  await page.click(PILL);
  await page.waitForSelector('dialog.regime-dlg[open]');
  assert.equal(await page.evaluate(() => document.querySelector('dialog.regime-dlg h2').textContent), 'India is rated an electoral autocracy');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('dialog.regime-dlg').open);
  assert.ok(await focusedIsPill(page), 'focus returns to the swapped-in pill');
  await context.close();
  assert.deepEqual(problems, []);
});

/* On a desktop the card grows by the pill's own row and nothing else on it moves:
   the picture, the title and the meta line stay where they were, what is above
   the pill stays put, and what follows it moves down by exactly the pill's row.
   (At 1440 the card is one column with the pill under the meta line; at 1280 the
   cards are narrow enough for the two-column layout, where the pill takes its
   own row under the result lines.) */
for (const width of [1440, 1280]) {
  test(`regime pill at ${width} px: the card grows by the pill's row alone`, async () => {
    const context = await browser.createBrowserContext();
    const page = await openList(context, { width, height: 900 }, PHONE_THEMES[0]);
    const read = () => page.evaluate(() => {
      const card = document.querySelector('#c-india');
      const r = (sel) => { const b = card.querySelector(sel).getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
      const c = card.getBoundingClientRect();
      return {
        card: [Math.round(c.width), Math.round(c.height)], fig: r('.fig'), h2: r('h2'), meta: r('.meta'), seatbar: r('.seatbar'), res: r('.res'), st: r('.st'), go: r('.go'),
        pill: card.querySelector('.regime') ? r('.regime') : null, scrollWidth: document.documentElement.scrollWidth,
        text: card.querySelector('.regime-btn')?.textContent, clipped: (() => { const b = card.querySelector('.regime-btn'); return b && b.scrollWidth > b.clientWidth; })(),
      };
    });
    const withPill = await read();
    await page.addStyleTag({ content: '.regime{display:none!important}' });
    const without = await read();
    await context.close();
    assert.ok(withPill.pill, 'the pill is on the card');
    assert.equal(withPill.clipped, false, `the pill shows its whole text, "${withPill.text}"`);
    assert.equal(withPill.scrollWidth, width, 'the page lays out at the window\'s width');
    for (const k of ['fig', 'h2', 'meta']) assert.deepEqual(withPill[k], without[k], `the ${k} does not move for the pill`);
    assert.equal(withPill.card[0], without.card[0], 'the card is no wider for the pill');
    const grew = withPill.card[1] - without.card[1];
    assert.ok(grew > 0 && grew <= withPill.pill[3] + 13, `the card grows by the pill's row: ${grew} px for a ${withPill.pill[3]} px pill`);
    for (const k of ['seatbar', 'res', 'st', 'go']) {
      const below = withPill[k][1] >= withPill.pill[1] + withPill.pill[3] - 1;
      const moved = withPill[k][1] - without[k][1];
      // rounded rects: a sub-pixel row height may land a pixel either way
      assert.ok(Math.abs(moved - (below ? grew : 0)) <= 1, `${k}, ${below ? 'under' : 'above'} the pill, ${below ? `moves down by the pill's row (${moved} for ${grew})` : `does not move (${moved})`}`);
    }
    assert.ok(withPill.pill[1] >= withPill.meta[1] + withPill.meta[3] - 1, 'the pill sits under the meta line');
    assert.ok(withPill.pill[1] + withPill.pill[3] <= withPill.go[1] + 1, 'and above the buttons');
    assert.ok(withPill.pill[0] >= withPill.fig[0] + withPill.fig[2] - 1 || withPill.pill[1] >= withPill.fig[1] + withPill.fig[3] - 1, 'and clear of the picture');
  });
}

/* The pill is painted in V-Dem's exact colour: in a light theme the tier's hex
   as the Democracy Report 2026 prints it in Figure 4's legend, flat, with the
   ink lib/regime.ts chose for it; in Classic Dark the dark set derived from it
   (regime.ts: colourDark, inkDark). Each tier's fill and ink are read back from
   the page for India's pill switched through all four tiers, as drawn, and WCAG
   AA holds on the pill's text and on each tier's heading in the dialog, in both
   themes (the dialog's headings are mixed from the theme's own tokens, so each
   theme is measured as drawn). */
const contrastScript = `(() => {
  const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  // color-mix() resolves to color(srgb …) or oklab(…), so read every colour back through a canvas pixel
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgb = (s) => { ctx.fillStyle = s; ctx.fillRect(0, 0, 1, 1); return [...ctx.getImageData(0, 0, 1, 1).data.slice(0, 3)]; };
  const lum = ([r, g, b]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  const ratio = (a, b) => { const x = lum(rgb(a)), y = lum(rgb(b)); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') return c; } return getComputedStyle(document.documentElement).backgroundColor; };
  const out = {};
  const pill = document.querySelector('#c-india .regime'), btn = pill.querySelector('.regime-btn'), link = pill.querySelector('.regime-link');
  const html = document.documentElement, rated = pill.dataset.tier, opened = html.dataset.theme;
  const readPills = () => {
    const pills = {};
    for (const tier of ${JSON.stringify(REGIME_TIERS.map((t) => t.id))}) {
      pill.dataset.tier = tier;
      const b = getComputedStyle(btn), l = getComputedStyle(link);
      pills[tier] = { fill: rgb(b.backgroundColor).join(','), ink: rgb(b.color).join(','), border: rgb(b.borderTopColor).join(','),
        linkFill: rgb(l.backgroundColor).join(','), linkBorder: rgb(l.borderTopColor).join(','), ratio: ratio(b.color, b.backgroundColor) };
    }
    pill.dataset.tier = rated;
    return pills;
  };
  // as the page opened, then under each theme attribute site-shell resolves to
  out.pills = readPills();
  out.pillsBy = {};
  for (const theme of ['classic-light', 'classic-dark']) { html.dataset.theme = theme; out.pillsBy[theme] = readPills(); }
  if (opened === undefined) delete html.dataset.theme; else html.dataset.theme = opened;
  out.pill = out.pills[rated].ratio;
  for (const li of document.querySelectorAll('.regime-tiers li')) {
    const h = li.querySelector('h3');
    out[li.dataset.tier] = ratio(getComputedStyle(h).color, bgOf(h));
  }
  const own = document.querySelector('.regime-tiers li[aria-current="true"] .regime-tag');
  out.tag = ratio(getComputedStyle(own).color, getComputedStyle(own).backgroundColor);
  const title = document.querySelector('.regime-own');
  out.title = ratio(getComputedStyle(title).color, bgOf(title));
  return out;
})()`;

const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(',');
for (const theme of PHONE_THEMES) {
  test(`regime pill${theme ? ` (${theme})` : ''}: V-Dem's exact colour per tier, and AA contrast on the pill and on every tier in the dialog`, async () => {
    const context = await browser.createBrowserContext();
    const page = await openList(context, { width: 1280, height: 800 }, theme);
    await page.click(PILL);
    await page.waitForSelector('dialog.regime-dlg[open]');
    const { pills, pillsBy, ...ratios } = await page.evaluate(contrastScript);
    await context.close();
    const expected = (dark) => Object.fromEntries(REGIME_TIERS.map((t) => {
      const fill = channels(dark ? t.colourDark : t.colour), ink = channels(dark ? t.inkDark : t.ink);
      return [t.id, { fill, ink, border: fill, linkFill: fill, linkBorder: fill }];
    }));
    const painted = (set) => Object.fromEntries(Object.entries(set).map(([id, { ratio, ...p }]) => [id, p]));
    assert.deepEqual(painted(pills), expected(theme === 'classic-dark'), 'the pill is the tier\'s own colour, flat, with its ink');
    // the theme attribute alone selects the set: either set from a page opened in either theme
    assert.deepEqual(painted(pillsBy['classic-light']), expected(false), 'the light set under data-theme=classic-light');
    assert.deepEqual(painted(pillsBy['classic-dark']), expected(true), 'the dark set under data-theme=classic-dark');
    for (const [id, { ratio }] of Object.entries(pills)) ratios[`pill:${id}`] = ratio;
    const low = Object.entries(ratios).filter(([, r]) => r < 4.5).map(([k, r]) => `${k}: ${r.toFixed(2)}`);
    assert.deepEqual(low, [], JSON.stringify(ratios));
  });
}

/* On a phone the card is two columns, the picture beside the text: the pill
   takes a row of its own under the result lines, inside the card, clear of the
   picture and the title, its whole text showing in 12 px type or more. A tap on it opens
   the dialog, which fits the screen's width, scrolls inside itself for the rest
   and sets no text under 12 px; a tap on the backdrop above it closes it and
   nothing else: the tap's click must not fall through to the page beneath (the
   card's links). Both themes. */
for (const width of [360, 390, 412]) {
  test(`regime pill at ${width} px: on its own row, clear of the picture and the title, whole; its dialog fits, scrolls and closes on a backdrop tap`, async () => {
    const wrong = [];
    for (const theme of PHONE_THEMES) {
      const context = await browser.createBrowserContext();
      const page = await openList(context, { width, height: 800, isMobile: true, hasTouch: true, deviceScaleFactor: 3 }, theme);
      const label = theme ?? 'static';
      await page.$eval('#c-india', (el) => el.scrollIntoView({ block: 'start' }));
      const card = await page.evaluate(() => {
        const card = document.querySelector('#c-india');
        const box = (el) => { const b = el.getBoundingClientRect(); return { l: b.left, t: b.top, r: b.right, b: b.bottom }; };
        const overlaps = (a, b) => a.l < b.r - 1 && b.l < a.r - 1 && a.t < b.b - 1 && b.t < a.b - 1;
        const pill = box(card.querySelector('.regime')), fig = box(card.querySelector('.fig')), h2 = box(card.querySelector('h2')), c = box(card);
        const btn = card.querySelector('.regime-btn');
        const small = [card.querySelector('.regime'), ...card.querySelectorAll('.regime *')]
          .filter((el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))
          .map((el) => [el.className, parseFloat(getComputedStyle(el).fontSize)])
          .filter(([, fs]) => fs < 12).map(([c, fs]) => `${c}:${fs}`);
        return {
          twoColumn: getComputedStyle(card).gridTemplateColumns.split(' ').length === 2,
          onPicture: overlaps(pill, fig), onTitle: overlaps(pill, h2), underPicture: pill.t >= fig.b - 1,
          inside: pill.l >= c.l && pill.r <= c.r && pill.t >= c.t && pill.b <= c.b,
          underResults: pill.t >= box(card.querySelector('.st')).b - 1, aboveButtons: pill.b <= box(card.querySelector('.go')).t + 1,
          clipped: btn.scrollWidth > btn.clientWidth, text: btn.textContent,
          small,
        };
      });
      if (!card.twoColumn) wrong.push(`${label}: the card is not in its two-column layout`);
      if (card.onPicture) wrong.push(`${label}: the pill overlaps the picture`);
      if (card.onTitle) wrong.push(`${label}: the pill overlaps the title`);
      if (!card.underPicture) wrong.push(`${label}: the pill is not under the picture`);
      if (!card.inside) wrong.push(`${label}: the pill pokes out of the card`);
      if (!card.underResults || !card.aboveButtons) wrong.push(`${label}: the pill is not between the result lines and the buttons`);
      if (card.clipped) wrong.push(`${label}: the pill truncates its text, "${card.text}"`);
      if (card.small.length) wrong.push(`${label}: pill text under 12 px: ${card.small.join(', ')}`);

      await page.tap(PILL);
      await page.waitForSelector('dialog.regime-dlg[open]');
      const seen = await page.evaluate(() => {
        const d = document.querySelector('dialog.regime-dlg');
        const b = d.getBoundingClientRect();
        const texts = [d.querySelector('.regime-dlg-body'), ...d.querySelectorAll('.regime-dlg-body *')]
          .filter((el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))
          .map((el) => [el.className, parseFloat(getComputedStyle(el).fontSize)]);
        return {
          top: b.top, right: Math.round(b.right), bottom: Math.round(b.bottom), innerWidth, innerHeight,
          scrolls: d.scrollHeight > d.clientHeight + 1, sideways: d.scrollWidth > d.clientWidth + 1,
          small: texts.filter(([, fs]) => fs < 12).map(([c, fs]) => `${c}:${fs}`),
          title: d.querySelector('h2').textContent,
        };
      });
      const before = await here(page);
      await page.touchscreen.tap(width / 2, Math.max(2, seen.top / 2));
      await page.waitForFunction(() => !document.querySelector('dialog.regime-dlg').open);
      await new Promise((r) => setTimeout(r, 300));
      const after = await page.evaluate(() => ({
        url: location.pathname + location.search, open: document.querySelector('dialog.regime-dlg')?.open ?? null,
        focusOnPill: document.activeElement?.classList.contains('regime-btn') ?? false,
      }));
      await context.close();
      if (seen.title !== 'India is rated an electoral autocracy') wrong.push(`${label}: the dialog says "${seen.title}"`);
      if (seen.top < 4) wrong.push(`${label}: no backdrop above the dialog to tap (top ${seen.top})`);
      if (after.url !== before || before !== '/elections/') wrong.push(`${label}: the page moved from ${before} to ${after.url}`);
      if (after.open !== false) wrong.push(`${label}: the dialog is ${after.open === null ? 'gone' : 'open again'} after the backdrop tap`);
      if (!after.focusOnPill) wrong.push(`${label}: focus did not return to the pill`);
      if (seen.right > width || seen.innerWidth !== width) wrong.push(`${label}: dialog right edge ${seen.right} (innerWidth ${seen.innerWidth})`);
      if (seen.bottom > seen.innerHeight) wrong.push(`${label}: dialog runs under the screen bottom`);
      if (!seen.scrolls) wrong.push(`${label}: the dialog does not scroll inside itself`);
      if (seen.sideways) wrong.push(`${label}: the dialog scrolls sideways`);
      if (seen.small.length) wrong.push(`${label}: under 12 px: ${seen.small.join(', ')}`);
    }
    assert.deepEqual(wrong, []);
  });
}

/* The nation page shows none of it: no pill, arrow or dialog in its masthead, and
   the hairline under the tools is back to a rule on its own. */
test('national masthead: no regime pill, arrow or dialog; the pill lives on the country list', async () => {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  await page.goto(`${origin}/elections/india/?y=2024`, { waitUntil: 'networkidle0' });
  await page.waitForSelector('#map path.pc', { timeout: 15000 });
  const seen = await page.evaluate(() => ({
    pill: document.querySelectorAll('.regime, .regime-btn, .regime-link, .mh-rule').length,
    dialogs: document.querySelectorAll('dialog').length,
    vdem: /V-Dem/.test(document.body.innerText),
    rule: !!document.querySelector('header.masthead > hr.hair, .masthead hr.hair'),
  }));
  await page.close();
  assert.deepEqual(seen, { pill: 0, dialogs: 0, vdem: false, rule: true });
});
