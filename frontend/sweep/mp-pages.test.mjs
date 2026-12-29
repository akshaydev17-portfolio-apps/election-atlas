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
// The rest hold the sweep to its own word: it must fail on each thing broken, the
// Access service token must reach the base URL's origin and no other, the browser
// must name itself, and a refusal must be printed with what tells who refused it
// and with no value of the token. Last, the gate probe (gate-probe.mjs), against
// the same stand-ins.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { parseArgs as probeArgs, passage, probe, report as probeReport, summary as probeSummary } from './gate-probe.mjs';
import {
  CannotRun, NO_SUCH_SEAT, USER_AGENT, accessHeaders, answerLines, cannotRunSummary, cannotRunText, expectedStates, headersFor, parseArgs,
  report, said, summary, sweep, unmet, whoAnswered,
} from './mp-pages.mjs';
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
  // every one of them named the sweep, and none was refused
  assert.deepEqual([...new Set(site.seen.map((r) => r.headers['user-agent']))], ['election-atlas-sweep/1']);
  assert.equal(USER_AGENT, 'election-atlas-sweep/1');
  assert.equal(result.refused, null);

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

/* ── a host that refuses: Cloudflare in front of the gate ─────────────── */

/*
 * Stand-ins for a refusal Cloudflare gives before the sign-in gate is asked. The
 * first pre-prod deploy's sweep was answered 403 at its first page from a GitHub
 * runner (run 52411564350) and printed nothing of the answer, so its headers and
 * body are not known: these are the shapes Cloudflare documents, not a recording.
 */
const RAY = '8f00aa11bb22cc33';
const challengePage = (more = '') => ({
  status: 403,
  headers: { server: 'cloudflare', 'cf-ray': `${RAY}-IAD`, 'cf-mitigated': 'challenge' },
  body: '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title><style>body{margin:0}</style></head>'
    + `<body><script>window._cf_chl_opt={cRay:'${RAY}'};</script><noscript>Enable JavaScript and cookies to continue</noscript>${more}</body></html>`,
});
/* Chrome sends this header with a page's own address and with nothing else; a plain request never sends it. */
const isPageRequest = (headers) => headers['upgrade-insecure-requests'] !== undefined;
const gated = async () => {
  const login = await serving(otherHost());
  return { login, gate: { headers: GATE, login: `${login.origin}/cdn-cgi/access/login` } };
};

test('an edge that refuses Chrome\'s headless user agent lets the sweep through: the browser names itself', async () => {
  assert.match(await browser.userAgent(), /HeadlessChrome\//, 'what the browser would say of itself, and the stand-in refuses');
  const { gate } = await gated();
  const site = await serving(standIn(DIST, { gate, edge: ({ headers }) => (/HeadlessChrome/.test(headers['user-agent'] ?? '') ? challengePage() : null) }));
  const result = await sweep({ base: site.origin, browser, gate: accessHeaders(TOKEN), states: GOA });
  assert.deepEqual(result.failures, []);
  assert.deepEqual([result.totals.links, result.totals.opened], [2, 2]);
  assert.ok(site.seen.length > 20);
  assert.ok(site.seen.every((r) => r.headers['user-agent'] === USER_AGENT));
});

test('a page answered 403 stops the sweep, which prints the request, the answer and a plain request\'s answer, and no value of the token', async () => {
  const { login, gate } = await gated();
  // the page says more than 300 characters, and repeats the secret and the visitor's address back
  const more = `<p>Ray ID: ${RAY}</p><p>Your IP address: 20.42.11.5 or 2603:1030:20e:3::2a2</p><p>You sent the-secret.</p><p>${'Why have I been blocked? '.repeat(20)}</p>`;
  const site = await serving(standIn(DIST, { gate, edge: ({ headers }) => (isPageRequest(headers) ? challengePage(more) : null) }));
  let stopped;
  await assert.rejects(sweep({ base: site.origin, browser, gate: accessHeaders(TOKEN), states: GOA, concurrency: 1 }), (e) => { stopped = e; return e instanceof CannotRun; });
  assert.equal(stopped.message, `${site.origin}/elections/india/state/?s=IN-GA answered 403: the host refused this client or its service token`);
  const lines = stopped.details;
  const text = lines.join('\n');
  assert.match(text, /^the request +GET \/elections\/india\/state\/\?s=IN-GA: the page's own address, visit 1 of the page; answer 1 of this run from the host$/m);
  assert.match(text, /^sent with +user-agent "election-atlas-sweep\/1"; the service token's two headers$/m);
  assert.match(text, new RegExp(`^answered +403; server: cloudflare; cf-ray: ${RAY}-IAD; cf-mitigated: challenge; content-type: text/html; charset=UTF-8; x-site-shell: \\(none\\); cf-access-\\*: \\(none\\)$`, 'm'));
  const body = text.match(/^body +"(.*)" \(the first 300 of (\d+) characters\)$/m);
  assert.ok(body, text);
  assert.equal(body[1].length, 300);
  assert.ok(Number(body[2]) > 300);
  assert.match(body[1], /^Just a moment\.\.\. Enable JavaScript and cookies to continue Ray ID: 8f00aa11bb22cc33 Your IP address: \(an IP address\) or \(an IP address\) You sent \*\*\*\. Why have I been blocked\? /);
  assert.match(text, /^reading +a Cloudflare challenge page, given in front of the sign-in gate \(cf-mitigated: challenge\)/m);
  assert.match(text, new RegExp(`^look up +the zone's Security > Analytics > Events, filtered by Ray ID ${RAY}:`, 'm'));
  // the same address by a plain request with the same token: let through, so it is the browser that is refused
  assert.match(text, /^plain request +the same address, asked once with no browser, the same user agent and the same token: 200; /m);
  const plain = site.seen.at(-1);
  assert.deepEqual([plain.path, isPageRequest(plain.headers), plain.headers['user-agent'], plain.headers['cf-access-client-id'], plain.headers['cf-access-client-secret']],
    ['/elections/india/state/?s=IN-GA', false, USER_AGENT, 'id.access', 'the-secret']);
  assert.equal(site.seen.filter((r) => r.path === plain.path).length, 2, 'the browser asked for the page once, and was not sent back for a second visit');
  assert.deepEqual(login.seen, []);
  // no value of the token, and no address, in anything printed
  const printed = [cannotRunText('sweep', stopped), cannotRunSummary(site.origin, stopped)];
  for (const out of printed) {
    assert.doesNotMatch(out, /the-secret|id\.access|20\.42\.11\.5|2603:1030/);
    for (const line of lines) assert.ok(out.includes(line), line);
  }
  assert.match(printed[0], /^sweep: http:\/\/127\.0\.0\.1:\d+\/elections\/india\/state\/\?s=IN-GA answered 403: [^\n]+\n {2}the request /);
  assert.match(printed[1], /^### MP page sweep\n\n`http:\/\/127\.0\.0\.1:\d+\/elections\/india\/` was \*\*not swept\*\*: [^\n]+ answered 403: [^\n]+\n\n```text\nthe request /);
});

test('a file a page asks for that is answered 403 is a failure of that page, and the first is described once', async () => {
  const file = '/elections/india/data/parties.json';
  const site = await serving(standIn(DIST, {
    edge: ({ path }) => (path === file ? { status: 403, headers: { server: 'cloudflare', 'cf-ray': `${RAY}-IAD`, 'content-type': 'text/plain; charset=UTF-8' }, body: 'error code: 1010' } : null),
  }));
  const result = await sweep({ base: site.origin, browser, states: GOA, timeout: 8000 });
  assert.ok(result.failures.some((f) => f.includes(`request failed: 403 ${file}`)), result.failures.join('\n'));
  const text = result.refused.join('\n');
  assert.match(text, /^the request +GET \/elections\/india\/data\/parties\.json: a file the page asked for \((fetch|xhr)\), visit 1 of the page; answer \d+ of this run from the host$/m);
  assert.match(text, /^sent with +user-agent "election-atlas-sweep\/1"; no service token \(its two values are not both set\)$/m);
  assert.match(text, /^answered +403; server: cloudflare; /m);
  assert.match(text, /^body +"error code: 1010"$/m);
  assert.match(text, /^reading +Cloudflare error 1010, given in front of the sign-in gate: access denied "based on your browser's signature"/m);
  assert.match(text, /^plain request +the same address, asked once with no browser, the same user agent and no token: 403; /m);
  for (const out of [report(result), summary(result)]) {
    assert.match(out, /^the first file a page asked for that the host answered 401 or 403:$/mi);
    for (const line of result.refused) assert.ok(out.includes(line), line);
  }
});

test('who gave an answer is read from the answer: the gate, the Worker, a challenge, a Cloudflare error, or nobody named', () => {
  const login = 'https://team.cloudflareaccess.com/cdn-cgi/access/login/preprod.example.com?kid=abc&meta=eyJ0eXAi';
  const cases = [
    [{ status: 302, headers: { location: login } }, 'gate'],
    [{ status: 401, headers: { 'cf-access-domain': 'preprod.example.com', 'cf-access-aud': 'abc' }, body: '<title>Error ・ Cloudflare Access</title>' }, 'gate'],
    [{ status: 403, headers: { 'cf-access-domain': 'preprod.example.com' } }, 'gate'],
    [{ status: 403, headers: { 'x-site-shell': '104f10818cb9; app=atlas' } }, 'worker'],
    [{ status: 200, headers: { 'x-site-shell': '104f10818cb9; app=atlas' } }, 'worker'],
    [{ status: 403, headers: { 'cf-mitigated': 'challenge' }, body: '<title>Just a moment...</title>' }, 'challenge'],
    [{ status: 403, headers: {}, body: 'error code: 1010' }, 'error'],
    [{ status: 403, headers: {}, body: '<h1><span>Error</span> <span>1020</span></h1><p>Ray ID: abc</p><h2>Access denied</h2>' }, 'error'],
    [{ status: 403, headers: {}, body: 'error code: 1006' }, 'error'],
    [{ status: 403, headers: { server: 'cloudflare' }, body: '' }, 'unnamed'],
    [{ status: 401, headers: {} }, 'unnamed'],
    [{ status: 0, headers: {}, body: 'fetch failed' }, 'none'],
    [{ status: 503, headers: {}, body: 'Unavailable' }, 'other'],
    [{ status: 200, headers: {}, body: 'ok' }, 'other'],
    [{ status: 308, headers: { location: 'https://preprod.example.com/elections/' } }, 'other'],
  ];
  for (const [answer, by] of cases) assert.equal(whoAnswered(answer).by, by, JSON.stringify(answer));
  assert.match(whoAnswered(cases[6][0]).reading, /^Cloudflare error 1010, .*Browser Integrity Check/);
  assert.match(whoAnswered(cases[7][0]).reading, /^Cloudflare error 1020, /);
  assert.match(whoAnswered(cases[8][0]).reading, /^Cloudflare error 1006, given in front of the sign-in gate$/);
  assert.equal(whoAnswered(cases[11][0]).reading, 'no answer: fetch failed');
  // a redirect is printed without its query, and the gate's own answers send nobody to the zone's events
  const lines = answerLines(cases[0][0]).join('\n');
  assert.match(lines, /^answered +302; location: https:\/\/team\.cloudflareaccess\.com\/cdn-cgi\/access\/login\/preprod\.example\.com; /);
  assert.doesNotMatch(lines, /kid=|meta=|look up/);
  assert.doesNotMatch(answerLines({ ...cases[1][0], headers: { ...cases[1][0].headers, 'cf-ray': `${RAY}-IAD` } }).join('\n'), /look up|preprod\.example\.com|abc/);
  assert.equal(said('<p>a &amp; b&nbsp;&lt;c&gt;</p><!-- x --><script>var s = "<p>no</p>";</script>\n<style>p{}</style> d'), 'a & b <c> d');
});

/* ── the gate probe ───────────────────────────────────────────────────── */

const FIRST = '/elections/india/state/?s=IN-AP';
const asked = (site) => site.seen.filter((r) => r.path === FIRST);

test('the gate probe: with no token, every client the gate redirects has reached it, and the sign-in page is never asked', async () => {
  const { login, gate } = await gated();
  const site = await serving(standIn(DIST, { gate }));
  const result = await probe({ base: site.origin, browser });
  assert.equal(result.url, site.origin + FIRST);
  assert.deepEqual(result.clients.map((c) => [c.name, c.sweeps, c.verdict]), [
    ['a plain request, named as the sweep is', false, 'gate'],
    ['the browser, with Chrome\'s own user agent', false, 'gate'],
    ['the browser, as the sweep opens every page', true, 'gate'],
  ]);
  assert.equal(result.verdict, 'gate');
  assert.deepEqual(result.clients.map((c) => c.agent.replace(/^Mozilla.*HeadlessChrome\/[\d.]+ Safari\/[\d.]+$/, 'Chrome\'s own')), [USER_AGENT, 'Chrome\'s own', USER_AGENT]);
  assert.deepEqual(asked(site).map((r) => r.headers['user-agent']), result.clients.map((c) => c.agent), 'each asked the page once, under the name printed');
  assert.ok(site.seen.every((r) => r.headers['cf-access-client-id'] === undefined && r.headers['cf-access-client-secret'] === undefined), 'it has no token to send');
  assert.deepEqual(login.seen, [], 'the redirect is read, not followed');
  const printed = probeReport(result);
  assert.match(printed, new RegExp(`^gate probe: ${site.origin}${FIRST.replace(/[?]/g, '\\?')}, asked with no service token$`, 'm'));
  assert.equal(printed.match(/^ {2}verdict +let through to the sign-in gate, which asked for a sign-in$/gm).length, 3);
  assert.match(printed, /^ {2}answered +302; location: http:\/\/127\.0\.0\.1:\d+\/cdn-cgi\/access\/login; /m);
  assert.doesNotMatch(printed, /^ {2}(body|reading|look up) /m, 'a redirect to the sign-in page needs no reading');
  assert.match(printed, /^The sweep's browser is let through to the sign-in gate from here\. What the gate makes of the service token only a pre-prod deploy shows\.$/m);
  assert.match(probeSummary(result), /^### Sign-in gate probe\n\n`http[^`]+`, asked with no service token: The sweep's browser is let through[^\n]+\n\n```text\na plain request, named as the sweep is /);
});

test('the gate probe: an edge that refuses Chrome\'s headless user agent refuses the contrast and lets the sweep\'s browser through', async () => {
  const { gate } = await gated();
  const site = await serving(standIn(DIST, { gate, edge: ({ headers }) => (/HeadlessChrome/.test(headers['user-agent'] ?? '') ? challengePage() : null) }));
  const result = await probe({ base: site.origin, browser });
  assert.deepEqual(result.clients.map((c) => c.verdict), ['gate', 'refused', 'gate']);
  assert.equal(result.verdict, 'gate');
  const printed = probeReport(result);
  assert.match(printed, /^the browser, with Chrome's own user agent \(user-agent "Mozilla[^"]+HeadlessChrome[^"]+"\)\n {2}verdict +REFUSED before the sign-in gate\n {2}answered +403; server: cloudflare; /m);
  assert.match(printed, /^ {2}body +"Just a moment\.\.\. Enable JavaScript and cookies to continue"$/m);
  assert.match(printed, /^ {2}reading +a Cloudflare challenge page/m);
});

test('the gate probe: the sweep\'s browser refused before the gate, answered with no gate at all, or not answered', async () => {
  const { gate } = await gated();
  const refusing = await serving(standIn(DIST, { gate, edge: ({ headers }) => (isPageRequest(headers) ? { status: 403, headers: { server: 'cloudflare' }, body: 'error code: 1010' } : null) }));
  const refused = await probe({ base: refusing.origin, browser });
  assert.deepEqual([refused.clients.map((c) => c.verdict), refused.verdict], [['gate', 'refused', 'refused'], 'refused']);
  assert.match(probeReport(refused), /^The sweep's browser is refused before the sign-in gate from here: a pre-prod deploy's sweep, asked from a runner like this one, would be refused the same way whatever its token\.$/m);
  assert.match(probeSummary(refused), /asked with no service token: \*\*The sweep's browser is refused before the sign-in gate from here/);

  const open = await probe({ base: (await serving(standIn(DIST))).origin, browser });
  assert.deepEqual([open.clients.map((c) => c.verdict), open.verdict], [['open', 'open', 'open'], 'open']);
  assert.match(probeReport(open), /^ {2}verdict +ANSWERED WITH NO SIGN-IN: this address is not behind a gate$/m);

  const none = await probe({ base: 'http://127.0.0.1:9', browser, timeout: 5000 });
  assert.deepEqual([none.clients.map((c) => c.verdict), none.verdict], [['unclear', 'unclear', 'unclear'], 'unclear']);
  assert.match(probeReport(none), /^The host gave the sweep's browser no answer that says whether it would be let through: nothing is shown either way\.$/m);
});

test('the gate probe: what an answer to a request with no token means, and its arguments', () => {
  assert.equal(passage({ status: 302, headers: { location: 'https://team.cloudflareaccess.com/cdn-cgi/access/login/h?kid=1' } }), 'gate');
  assert.equal(passage({ status: 401, headers: { 'cf-access-domain': 'h' } }), 'gate');
  assert.equal(passage({ status: 403, headers: { 'cf-mitigated': 'challenge' } }), 'refused');
  assert.equal(passage({ status: 200, headers: { 'cf-mitigated': 'challenge' } }), 'refused');
  assert.equal(passage({ status: 403, headers: {}, body: 'error code: 1010' }), 'refused');
  assert.equal(passage({ status: 403, headers: {} }), 'refused');
  assert.equal(passage({ status: 200, headers: { 'x-site-shell': 'abc' } }), 'open');
  assert.equal(passage({ status: 200, headers: {} }), 'open');
  assert.equal(passage({ status: 503, headers: {} }), 'unclear');
  assert.equal(passage({ status: 0, headers: {}, body: 'fetch failed' }), 'unclear');
  assert.deepEqual(probeArgs(['https://preprod.example.com', '--summary', '/tmp/summary.md']), { base: 'https://preprod.example.com', summary: '/tmp/summary.md' });
  for (const bad of [[], ['preprod.example.com'], ['https://a', 'https://b'], ['https://a', '--summary'], ['https://a', '--expect', 'states=36']]) {
    assert.throws(() => probeArgs(bad), CannotRun, JSON.stringify(bad));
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
