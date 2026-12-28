// The sweep itself, against stand-in deployments: node --test sweep/mp-pages.test.mjs   (npm run test:sweep)
//
//   SMOKE_DIST   the assembled static assets (backend/build_site.py --out), default ../dist
//   CHROME_PATH  a Chrome or Chromium binary (CI: /usr/bin/google-chrome)
//
// The first test is the sweep whole, over the assembled site: all 36 state pages,
// every seat link they give, and an address that names no seat in each state. It
// is the acceptance check for "every seat opens its MP page", run on the pages as
// built from this commit; the same command against a deployed host (README, "The
// MP page sweep") checks the pages as served there.
// The rest hold the sweep to its own word: it must fail on each thing broken, and
// the Access service token must reach the base URL's origin and no other.
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { CannotRun, NO_SUCH_SEAT, accessHeaders, expectedStates, headersFor, parseArgs, report, sweep, unmet } from './mp-pages.mjs';
import { otherHost, standIn } from './stand-in.mjs';

const DIST = process.env.SMOKE_DIST ?? fileURLToPath(new URL('../../dist/', import.meta.url));
const CHROME = process.env.CHROME_PATH
  ?? ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(existsSync);
const TOKEN = { CF_ACCESS_CLIENT_ID: 'id.access', CF_ACCESS_CLIENT_SECRET: 'the-secret' };
const GATE = { 'cf-access-client-id': 'id.access', 'cf-access-client-secret': 'the-secret' };

let browser;
const open = [];
/* A stand-in that is closed when the tests end. */
const serving = async (make) => { const s = await make; open.push(s); return s; };

before(async () => {
  assert.ok(existsSync(join(DIST, 'elections/india/index.html')), `no assembled site at ${DIST}`);
  assert.ok(CHROME, 'set CHROME_PATH to a Chrome binary');
  browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] });
});

after(async () => {
  await browser?.close();
  await Promise.all(open.map((s) => s.close()));
});

test('the seats to expect are the committed maps\': 36 states and territories, 543 seats', () => {
  const states = expectedStates();
  assert.equal(states.length, 36);
  assert.equal(states.reduce((n, s) => n + s.seats.length, 0), 543);
  assert.equal(new Set(states.flatMap((s) => s.seats.map((x) => x.uid))).size, 543);
  assert.deepEqual(states.find((s) => s.S === 'IN-WB').seats.find((x) => x.uid === 'S25_12'), { uid: 'S25_12', code: '12', name: 'Krishnanagar' });
});

test('the whole sweep over the assembled site: 36 state pages, 543 seat links, each opening its seat\'s page', async () => {
  const site = await serving(standIn(DIST));
  const result = await sweep({ base: site.origin, browser });
  assert.deepEqual(result.failures, []);
  assert.deepEqual(result.totals, {
    states: 36, stateSeats: 543, links: 543, opened: 543,
    // every seat but Surat, whose 2024 result (returned unopposed) the data does not hold yet
    named: 542,
    // the fund and Lok Sabha records collected by hand so far: Uttar Pradesh's 80 seats and
    // Gurdaspur and Bathinda in Punjab; Gorakhpur and Bathinda
    fund: 82, record: 2,
    // every seat of the 8 states with an assembly map
    assembly: 256,
    news: 0,
  });
  assert.ok(result.states.every((s) => s.ready && s.links === s.seats && s.opened === s.seats && s.shapes === s.seats));
  assert.deepEqual(unmet(result.totals, { named: 542, fund: 82, record: 2, assembly: 256, news: 0 }), []);
  assert.deepEqual(unmet(result.totals, { fund: 543, assembly: 256 }), ['total: fund is 82, expected 543']);

  // one record per seat, in the shape of the hand-run sweep's
  assert.equal(result.seats.length, 543);
  const seat = (S, c) => result.seats.find((r) => r.S === S && r.c === c);
  assert.deepEqual(Object.keys(seat('IN-WB', 'krishnanagar')),
    ['S', 'c', 'uid', 'name', 'ready', 'opened', 'head', 'hero', 'fund', 'rec', 'ac', 'news', 'mlaLinks', 'len', 'named', 'hasFund', 'hasRec', 'hasNews']);
  assert.equal(seat('IN-WB', 'krishnanagar').hero,
    'MM | View official photo on sansad.in ↗ | ALL INDIA TRINAMOOL CONGRESS | Mahua Moitra | WON THE SEAT · 2024 GENERAL ELECTION');
  // a seat with nothing collected says so in both sections
  const ahmednagar = seat('IN-MH', 'ahmednagar');
  assert.match(ahmednagar.hero, /Nilesh Dnyandev Lanke/);
  assert.match(ahmednagar.fund, /^Not available yet — this member’s MPLADS record has not been added from/);
  assert.match(ahmednagar.rec, /^Not available yet — this member’s Sansad record has not been added from/);
  assert.deepEqual([ahmednagar.named, ahmednagar.hasFund, ahmednagar.hasRec, ahmednagar.mlaLinks], [true, false, false, 0]);
  // Bathinda's fund and Lok Sabha record, under the map's spelling
  assert.deepEqual([seat('IN-PB', 'bathinda').hasFund, seat('IN-PB', 'bathinda').hasRec], [true, true]);
  // the two seats whose assembly seats a join on the name lost
  assert.equal(seat('IN-CT', 'janjgirchampa').mlaLinks, 8);
  assert.equal(seat('IN-PB', 'fatehgarhsahib').mlaLinks, 9);
  // Surat names nobody yet
  assert.deepEqual(result.seats.filter((r) => !r.named).map((r) => r.name), ['Surat']);

  // an address that names no seat, in every state, and the owner's own example
  assert.equal(result.unknown.length, 37);
  assert.ok(result.unknown.every((u) => u.ready && /^There is no Lok Sabha seat called “/.test(u.message)));
  assert.deepEqual(result.unknown.find((u) => u.c === 'krishnagar'),
    { S: 'IN-WB', c: 'krishnagar', ready: true, message: 'There is no Lok Sabha seat called “krishnagar” in West Bengal.', links: 42 });
  assert.equal(result.unknown.filter((u) => u.c === NO_SUCH_SEAT).reduce((n, u) => n + u.links, 0), 543);

  const printed = report(result);
  assert.match(printed, /^West Bengal +42 +42 +42 +42 +0 +0 +42 +0$/m);
  assert.match(printed, /^All +543 +543 +543 +542 +82 +2 +256 +0$/m);
  assert.match(printed, /^36 state pages, 543 seat links of 543 seats, 543 opening their seat's page$/m);
  assert.match(printed, /^no failures$/m);
});

/* ── it fails on each thing broken ────────────────────────────────────── */

const GOA = ['IN-GA'];
const goaMap = () => JSON.parse(JSON.stringify(expectedStates().find((s) => s.S === 'IN-GA')));

test('a seat the state page does not link is a failure, and so is the list that then lacks it', async () => {
  // Goa's map as served holds one of its two seats; the checkout's still holds both
  const site = await serving(standIn(DIST, {
    replace: (path) => (path !== '/elections/india/data/geo/ls/IN-GA.json' ? null : {
      status: 200,
      body: JSON.stringify({
        type: 'Topology', arcs: [], objects: { pcs: { type: 'GeometryCollection', geometries: [
          { type: 'Polygon', arcs: [], properties: { ls_seat_name: 'North Goa', ls_seat_code: '1', unique_id: 'S05_1' } },
        ] } },
      }),
    }),
  }));
  assert.deepEqual(goaMap().seats.map((s) => s.name).sort(), ['North Goa', 'South Goa']);
  const result = await sweep({ base: site.origin, browser, states: GOA, timeout: 8000 });
  assert.equal(result.totals.links, 1);
  assert.ok(result.failures.includes('state IN-GA: 1 of 2 seats not linked: South Goa'), result.failures.join('\n'));
  assert.ok(result.failures.some((f) => f.startsWith(`no such seat IN-GA ${NO_SUCH_SEAT}: 1 seat links, not the state's 2`)), result.failures.join('\n'));
  assert.match(report(result), /^2 failures:$/m);
});

test('a link that does not open its seat is a failure: the page says there is no such seat', async () => {
  // the MP page is served a map that spells South Goa another way than the state page's link
  let mapReads = 0;
  const real = expectedStates().find((s) => s.S === 'IN-GA');
  const map = (names) => JSON.stringify({ type: 'Topology', arcs: [], objects: { pcs: { type: 'GeometryCollection',
    geometries: real.seats.map((s, i) => ({ type: 'Polygon', arcs: [], properties: { ls_seat_name: names[i], ls_seat_code: s.code, unique_id: s.uid } })) } } });
  const site = await serving(standIn(DIST, {
    // the state page reads the map first; every later read is an MP page's
    replace: (path) => (path !== '/elections/india/data/geo/ls/IN-GA.json' ? null
      : { status: 200, body: map(mapReads++ ? real.seats.map((s) => `${s.name} (renamed)`) : real.seats.map((s) => s.name)) }),
  }));
  const result = await sweep({ base: site.origin, browser, states: GOA, concurrency: 1, timeout: 8000 });
  assert.equal(result.totals.links, 2);
  assert.equal(result.totals.opened, 0);
  assert.ok(result.failures.some((f) => /^seat IN-GA North Goa \(\/elections\/india\/mp\/\?s=IN-GA&c=northgoa\): the page drew no seat: There is no Lok Sabha seat called “northgoa” in Goa\.$/.test(f)),
    result.failures.join('\n'));
});

test('a page that asks for a file the deployment does not have is a failure', async () => {
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === '/elections/india/data/parties.json' ? { status: 404, type: 'text/plain', body: 'Not Found' } : null),
  }));
  const result = await sweep({ base: site.origin, browser, states: GOA, timeout: 8000 });
  assert.ok(result.failures.some((f) => f.includes('request failed: 404 /elections/india/data/parties.json')), result.failures.join('\n'));
});

/* ── the sign-in gate ─────────────────────────────────────────────────── */

test('the service token: both values or none, and on the base URL\'s origin only', () => {
  assert.deepEqual(accessHeaders(TOKEN), GATE);
  assert.deepEqual(accessHeaders({ CF_ACCESS_CLIENT_ID: 'id.access' }), {});
  assert.deepEqual(accessHeaders({ CF_ACCESS_CLIENT_ID: ' ', CF_ACCESS_CLIENT_SECRET: 'x' }), {});
  assert.deepEqual(accessHeaders({}), {});
  const origin = 'https://preprod.example.com';
  assert.deepEqual(headersFor(`${origin}/elections/india/mp/?s=IN-WB&c=x`, { accept: '*/*' }, origin, GATE), { accept: '*/*', ...GATE });
  // another host, another port or scheme, and a redirect's next hop that still carries them
  for (const url of ['https://team.cloudflareaccess.com/cdn-cgi/access/login', 'https://example.com/', 'http://preprod.example.com/', 'https://preprod.example.com:8443/', 'data:text/plain,x']) {
    assert.deepEqual(headersFor(url, { accept: '*/*', 'CF-Access-Client-Id': 'id.access', 'cf-access-client-secret': 'the-secret' }, origin, GATE), { accept: '*/*' }, url);
  }
});

test('behind the gate, with the token: the sweep runs, and every request to the host carries it', async () => {
  const login = await serving(otherHost());
  const site = await serving(standIn(DIST, { gate: { headers: GATE, login: `${login.origin}/cdn-cgi/access/login` } }));
  const result = await sweep({ base: site.origin, browser, gate: accessHeaders(TOKEN), states: GOA });
  assert.deepEqual(result.failures, []);
  assert.deepEqual([result.totals.links, result.totals.opened], [2, 2]);
  assert.ok(site.seen.length > 20);
  assert.ok(site.seen.every((r) => r.headers['cf-access-client-id'] === 'id.access' && r.headers['cf-access-client-secret'] === 'the-secret'));
  assert.deepEqual(login.seen, [], 'nothing was sent to the sign-in page');
});

test('behind the gate, without the token: the sweep stops and says the gate refused it', async () => {
  const login = await serving(otherHost());
  const site = await serving(standIn(DIST, { gate: { headers: GATE, login: `${login.origin}/cdn-cgi/access/login` } }));
  await assert.rejects(sweep({ base: site.origin, browser, states: GOA }),
    (e) => e instanceof CannotRun && /the sign-in gate did not let the request through/.test(e.message));
});

test('a wrong token is redirected to the sign-in page, and never arrives there', async () => {
  const login = await serving(otherHost());
  const site = await serving(standIn(DIST, { gate: { headers: GATE, login: `${login.origin}/cdn-cgi/access/login` } }));
  const wrong = accessHeaders({ CF_ACCESS_CLIENT_ID: 'id.access', CF_ACCESS_CLIENT_SECRET: 'not-the-secret' });
  await assert.rejects(sweep({ base: site.origin, browser, gate: wrong, states: GOA }), CannotRun);
  assert.ok(login.seen.length > 0, 'the browser followed the redirect to the sign-in page');
  for (const r of login.seen) {
    assert.equal(r.headers['cf-access-client-id'], undefined, 'the token\'s id reached another host');
    assert.equal(r.headers['cf-access-client-secret'], undefined, 'the token\'s secret reached another host');
  }
});

/* ── the command line ─────────────────────────────────────────────────── */

test('arguments: one base URL, the totals to expect, and the states to keep to', () => {
  assert.deepEqual(parseArgs(['https://preprod.example.com', '--expect', 'named=542,fund=82', '--expect', 'assembly=256', '--states', 'in-wb, IN-PB', '--out', 'sweep.json', '--concurrency', '2']),
    { base: 'https://preprod.example.com', out: 'sweep.json', expect: { named: 542, fund: 82, assembly: 256 }, states: ['IN-WB', 'IN-PB'], concurrency: 2 });
  assert.deepEqual(parseArgs(['http://127.0.0.1:8788']), { base: 'http://127.0.0.1:8788', out: null, expect: {}, states: null, concurrency: 4 });
  for (const bad of [[], ['preprod.example.com'], ['ftp://x'], ['https://a', 'https://b'], ['https://a', '--expect', 'seats=543'], ['https://a', '--expect', 'fund=many'],
    ['https://a', '--concurrency', '0'], ['https://a', '--out'], ['https://a', '--yes']]) {
    assert.throws(() => parseArgs(bad), CannotRun, JSON.stringify(bad));
  }
});

test('a state the maps do not have cannot be swept', async () => {
  await assert.rejects(sweep({ base: 'http://127.0.0.1:9', browser, states: ['IN-XX'] }), /no such state in data\/regions.json: IN-XX/);
});
