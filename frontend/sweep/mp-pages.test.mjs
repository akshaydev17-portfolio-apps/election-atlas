// The sweep itself, against stand-in deployments: npm run test:sweep
// (node --experimental-strip-types --test sweep/mp-pages.test.mjs)
//
//   SMOKE_DIST   the assembled static assets (backend/build_site.py --out), default ../dist
//   CHROME_PATH  a Chrome or Chromium binary (CI: /usr/bin/google-chrome)
//
// The first test is the sweep whole, over the assembled site: all 36 state pages,
// every seat link they give, an address that names no seat in each state, and each
// renamed address. It
// is the acceptance check for "every seat opens its MP page", run on the pages as
// built from this commit; the same command against a deployed host (README, "The
// MP page sweep") checks the pages as served there.
// The rest hold the sweep to its own word: it must fail on each thing broken, and
// the Access service token must reach the base URL's origin and no other.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { CannotRun, NO_SUCH_SEAT, accessHeaders, expectedStates, headersFor, parseArgs, report, summary, sweep, unmet } from './mp-pages.mjs';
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
  assert.deepEqual(states.find((s) => s.S === 'IN-WB').seats.find((x) => x.uid === 'S25_12'), { uid: 'S25_12', code: '12', name: 'Krishnanagar', acs: 7 });
  // the assembly seats each is made of, by the seat's number: every seat of the 8 states with an assembly map, and no other
  const seats = states.flatMap((s) => s.seats.map((x) => ({ ...x, S: s.S })));
  assert.equal(seats.filter((x) => x.acs > 0).length, 256);
  assert.equal(seats.reduce((n, x) => n + x.acs, 0), 1618);
  assert.deepEqual([...new Set(seats.filter((x) => x.acs > 0).map((x) => x.S))].sort(), ['IN-BR', 'IN-CT', 'IN-HR', 'IN-OD', 'IN-PB', 'IN-TN', 'IN-UP', 'IN-WB']);
  assert.equal(seats.find((x) => x.name === 'Janjgir-Champa').acs, 8);
  assert.equal(seats.find((x) => x.name === 'Fatehgarh Sahib').acs, 9);
});

test('the whole sweep over the assembled site: 36 state pages, 543 seat links, each opening its seat\'s page', async () => {
  const site = await serving(standIn(DIST));
  const result = await sweep({ base: site.origin, browser });
  assert.deepEqual(result.failures, []);
  assert.deepEqual(result.totals, {
    states: 36, stateSeats: 543, links: 543, opened: 543,
    // every seat but Surat, whose 2024 result (returned unopposed) the data does not hold yet
    named: 542, party: 542,
    // the fund and Lok Sabha records collected by hand so far: Uttar Pradesh's 80 seats and
    // Gurdaspur and Bathinda in Punjab; Gorakhpur and Bathinda
    fund: 82, record: 2,
    // every seat of the 8 states with an assembly map
    assembly: 256,
    news: 0,
  });
  assert.ok(result.states.every((s) => s.ready && s.links === s.seats && s.opened === s.seats && s.shapes === s.seats));
  assert.deepEqual(unmet(result.totals, { states: 36, links: 543, opened: 543, named: 542, party: 542, fund: 82, record: 2, assembly: 256, news: 0 }), []);
  assert.deepEqual(unmet(result.totals, { fund: 543, assembly: 256 }), ['total: fund is 82, expected 543']);

  // one record per seat, in the shape of the hand-run sweep's
  assert.equal(result.seats.length, 543);
  const seat = (S, c) => result.seats.find((r) => r.S === S && r.c === c);
  assert.deepEqual(Object.keys(seat('IN-WB', 'krishnanagar')),
    ['S', 'c', 'uid', 'name', 'ready', 'opened', 'head', 'hero', 'fund', 'rec', 'ac', 'news', 'mlaLinks', 'len', 'named', 'hasParty', 'hasFund', 'hasRec', 'hasNews']);
  assert.equal(seat('IN-WB', 'krishnanagar').hero,
    'MM | View official photo on sansad.in ↗ | ALL INDIA TRINAMOOL CONGRESS | Mahua Moitra | WON THE SEAT · 2024 GENERAL ELECTION');
  // a seat with nothing collected says so in both sections
  const ahmednagar = seat('IN-MH', 'ahmednagar');
  assert.match(ahmednagar.hero, /Nilesh Dnyandev Lanke/);
  assert.match(ahmednagar.fund, /^Not available yet — this member’s MPLADS record has not been added from/);
  assert.match(ahmednagar.rec, /^Not available yet — this member’s Sansad record has not been added from/);
  assert.deepEqual([ahmednagar.named, ahmednagar.hasParty, ahmednagar.hasFund, ahmednagar.hasRec, ahmednagar.mlaLinks], [true, true, false, false, 0]);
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

  // the address Bathinda's page had before its files were renamed
  assert.deepEqual(result.renamed, [{ S: 'IN-PB', from: 'bhatinda', to: 'bathinda', uid: 'S19_11', name: 'Bathinda', ready: true, opened: true }]);

  // what the run cost: every page opened once, each answer of the host counted
  assert.deepEqual([result.run.pages, result.run.concurrency], [36 + 543 + 37 + 1, 4]);
  assert.ok(result.run.ms > 0);
  assert.equal(result.run.requests.sent, site.seen.length, 'the requests counted are the ones the host answered');

  const printed = report(result);
  assert.match(printed, /^State or territory +Seats +Seat links +Pages opened +Member name +Party +Development fund +Parliament record +Assembly seats +News$/m);
  assert.match(printed, /^West Bengal +42 +42 +42 +42 +42 +0 +0 +42 +0$/m);
  assert.match(printed, /^Punjab +13 +13 +13 +13 +13 +2 +1 +13 +0$/m);
  assert.match(printed, /^All +543 +543 +543 +542 +542 +82 +2 +256 +0$/m);
  assert.match(printed, /^36 state pages, 543 seat links of 543 seats, 543 opening their seat's page$/m);
  assert.match(printed, /^37 of 37 addresses that name no seat say so and list the state's seats$/m);
  assert.match(printed, /^1 of 1 renamed addresses open the seat they were renamed to$/m);
  assert.match(printed, /^617 pages in \d+\.\d s, at most 4 at a time; \d+ requests reached the host and \d+ more were answered from the browser's cache$/m);
  assert.match(printed, /^no failures$/m);

  // the same counts as the job summary's table: a header, one row per state, the totals
  const table = summary(result).split('\n').filter((l) => l.startsWith('|')).map((l) => l.split('|').slice(1, -1).map((c) => c.trim()));
  assert.equal(table.length, 2 + 36 + 1);
  assert.deepEqual(table[0], ['State or territory', 'Seats', 'Seat links', 'Pages opened', 'Member name', 'Party', 'Development fund', 'Parliament record', 'Assembly seats', 'News']);
  assert.deepEqual(table.find((r) => r[0] === 'Gujarat'), ['Gujarat', '26', '26', '26', '25', '25', '0', '0', '0', '0']);
  assert.deepEqual(table.at(-1), ['**All**', '**543**', '**543**', '**543**', '**542**', '**542**', '**82**', '**2**', '**256**', '**0**']);
  assert.match(summary(result), /: no failures\.$/m);
  assert.match(summary(result, ['state IN-GA: 1 of 2 seats not linked: South Goa']), /\*\*1 failure\*\*[\s\S]*^- state IN-GA: 1 of 2 seats not linked: South Goa$/m);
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

test('a seat page that lists other assembly seats than the map gives the seat is a failure', async () => {
  // Chhattisgarh's assembly map as served has lost the seat numbers, so no page can list its seats
  const acs = JSON.parse(readFileSync(join(DIST, 'elections/india/data/geo/ac/IN-CT.json'), 'utf8'));
  for (const g of acs.objects.acs.geometries) delete g.properties.pcno;
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === '/elections/india/data/geo/ac/IN-CT.json' ? { status: 200, body: JSON.stringify(acs) } : null),
  }));
  const result = await sweep({ base: site.origin, browser, states: ['IN-CT'], timeout: 8000 });
  assert.deepEqual([result.totals.links, result.totals.opened, result.totals.assembly], [11, 11, 0]);
  assert.equal(result.failures.length, 11, result.failures.join('\n'));
  assert.ok(result.failures.includes('seat IN-CT Janjgir-Champa (/elections/india/mp/?s=IN-CT&c=janjgirchampa): '
    + 'the page lists 0 assembly seats; the assembly map puts 8 in this seat'), result.failures.join('\n'));
});

test('a renamed address that no longer opens its seat is a failure', async () => {
  // Punjab's map as the MP page reads it spells Bathinda another way, so neither the seat's own link nor its old address opens it
  let mapReads = 0;
  const real = JSON.parse(readFileSync(join(DIST, 'elections/india/data/geo/ls/IN-PB.json'), 'utf8'));
  const respelt = JSON.parse(JSON.stringify(real));
  for (const g of respelt.objects.pcs.geometries) if (g.properties.ls_seat_name === 'Bathinda') g.properties.ls_seat_name = 'Bhatinda';
  const site = await serving(standIn(DIST, {
    replace: (path) => (path !== '/elections/india/data/geo/ls/IN-PB.json' ? null : { status: 200, body: JSON.stringify(mapReads++ ? respelt : real) }),
  }));
  const result = await sweep({ base: site.origin, browser, states: ['IN-PB'], concurrency: 1, timeout: 8000 });
  assert.deepEqual(result.renamed, [{ S: 'IN-PB', from: 'bhatinda', to: 'bathinda', uid: 'S19_11', name: 'Bathinda', ready: true, opened: false }]);
  assert.ok(result.failures.includes('renamed address IN-PB bhatinda: the page drew no seat: There is no Lok Sabha seat called “bhatinda” in Punjab.'),
    result.failures.join('\n'));
  assert.match(report(result), /^0 of 1 renamed addresses open the seat they were renamed to$/m);
});

test('a page that asks for a file the deployment does not have is a failure', async () => {
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === '/elections/india/data/parties.json' ? { status: 404, type: 'text/plain', body: 'Not Found' } : null),
  }));
  const result = await sweep({ base: site.origin, browser, states: GOA, timeout: 8000 });
  assert.ok(result.failures.some((f) => f.includes('request failed: 404 /elections/india/data/parties.json')), result.failures.join('\n'));
});

/* Punjab with one file broken, that only Gurdaspur's page reads, on that page's
   visits up to `visits`: with one page open at a time, the page last asked for is
   the one asking for the file. */
async function gurdaspurBroken(answer, visits) {
  const file = '/elections/india/data/mplads/IN-PB/gurdaspur.json';
  let opened = 0;
  const site = await serving(standIn(DIST, {
    replace: (path) => {
      if (path === '/elections/india/mp/') opened = site.seen.filter((r) => r.path === '/elections/india/mp/?s=IN-PB&c=gurdaspur').length;
      return path === file && opened <= visits ? answer : null;
    },
  }));
  const result = await sweep({ base: site.origin, browser, states: ['IN-PB'], concurrency: 1, timeout: 8000 });
  return { result, opened };
}

const BROKEN = [
  { how: 'answers 503', answer: { status: 503, type: 'text/plain', body: 'Unavailable' }, said: /^503$/ },
  { how: 'gets no answer', answer: { drop: true }, said: /^net::ERR_\w+$/ },
];

for (const { how, answer, said } of BROKEN) {
  test(`a file that ${how} once and then arrives is no failure: the page is opened once more`, async () => {
    const { result, opened } = await gurdaspurBroken(answer, 1);
    assert.deepEqual(result.failures, []);
    assert.equal(opened, 2);
    assert.equal(result.totals.opened, 13);
    assert.equal(result.seats.find((r) => r.c === 'gurdaspur').hasFund, true, 'what is recorded is the second visit');
  });

  test(`a file that ${how} on both visits is a failure, and the page is not opened a third time`, async () => {
    const { result, opened } = await gurdaspurBroken(answer, 2);
    assert.equal(opened, 2);
    assert.equal(result.failures.length, 1, result.failures.join('\n'));
    const [, error] = result.failures[0].match(
      /^seat IN-PB Gurdaspur \(\/elections\/india\/mp\/\?s=IN-PB&c=gurdaspur\): request failed: (\S+) \/elections\/india\/data\/mplads\/IN-PB\/gurdaspur\.json$/) ?? [];
    assert.match(error ?? '', said, result.failures[0]);
  });
}

test('a file the state page fetches after its map is drawn, failing on both visits, is a failure of that state', async () => {
  const file = '/elections/india/data/results/ac/IN-HR/2024-detail.json';
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === file ? { status: 503, type: 'text/plain', body: 'Unavailable', after: 1000 } : null),
  }));
  const result = await sweep({ base: site.origin, browser, states: ['IN-HR'], timeout: 8000 });
  assert.deepEqual(result.failures, [`state IN-HR: request failed: 503 ${file}`]);
  assert.equal(site.seen.filter((r) => r.path === '/elections/india/state/?s=IN-HR').length, 2);
  assert.deepEqual([result.totals.links, result.totals.opened], [10, 10]);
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
    { base: 'https://preprod.example.com', out: 'sweep.json', summary: null, expect: { named: 542, fund: 82, assembly: 256 }, states: ['IN-WB', 'IN-PB'], concurrency: 2 });
  assert.deepEqual(parseArgs(['http://127.0.0.1:8788']), { base: 'http://127.0.0.1:8788', out: null, summary: null, expect: {}, states: null, concurrency: 4 });
  // what a deploy asks for: every state page, every seat's link and every seat's page, and the counts in the job summary
  assert.deepEqual(parseArgs(['https://preprod.example.com', '--expect', 'states=36,links=543,opened=543', '--summary', '/tmp/summary.md']),
    { base: 'https://preprod.example.com', out: null, summary: '/tmp/summary.md', expect: { states: 36, links: 543, opened: 543 }, states: null, concurrency: 4 });
  for (const bad of [[], ['preprod.example.com'], ['ftp://x'], ['https://a', 'https://b'], ['https://a', '--expect', 'seats=543'], ['https://a', '--expect', 'fund=many'],
    ['https://a', '--concurrency', '0'], ['https://a', '--out'], ['https://a', '--summary'], ['https://a', '--yes']]) {
    assert.throws(() => parseArgs(bad), CannotRun, JSON.stringify(bad));
  }
});

test('a state the maps do not have cannot be swept', async () => {
  await assert.rejects(sweep({ base: 'http://127.0.0.1:9', browser, states: ['IN-XX'] }), /no such state in data\/regions.json: IN-XX/);
});
