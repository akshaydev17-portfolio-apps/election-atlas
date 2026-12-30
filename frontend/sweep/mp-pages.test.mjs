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
// MP page sweep") checks the pages as served there. The plain client asks the host
// for the browser, as in a deploy. The second sweeps five states that way and again
// with the browser asking the host itself (--direct): the two must find the same
// and ask the host the same.
// The rest hold the sweep to its own word, each both ways (MODES): it must fail on
// each thing broken, the Access service token must reach the base URL's origin and
// no other, the sweep must name itself, a refusal or a challenge must stop it and
// be printed with its status, headers and body and with no value of the token,
// nothing more may be sent once it has stopped, and what the plain client hands a
// page must be what the host answered. Last, the gate
// probe (gate-probe.mjs), against the same stand-ins.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import puppeteer from 'puppeteer-core';
import { parseArgs as probeArgs, passage, probe, report as probeReport, summary as probeSummary } from './gate-probe.mjs';
import {
  CannotRun, NO_SITTING_MEMBER, NO_SUCH_SEAT, USER_AGENT, accessHeaders, againstFund, againstRecord, againstRoster, answerLines, cannotRunSummary, cannotRunText, expectedStates,
  headersFor, parseArgs, prepare, report, summary, sweep, unmet,
} from './mp-pages.mjs';
import { MPLADS_MISSING, NO_FUND_RECORD, NO_SITTING_MEMBER as PAGE_SAYS, vacantLine } from '../lib/mp.ts';
import { AT_ONCE, PlainClient } from './plain-client.mjs';
import { MP_MANIFEST, otherHost, standIn } from './stand-in.mjs';

const DIST = process.env.SMOKE_DIST ?? fileURLToPath(new URL('../../dist/', import.meta.url));
const CHROME = process.env.CHROME_PATH
  ?? ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(existsSync);
const TOKEN = { CF_ACCESS_CLIENT_ID: 'id.access', CF_ACCESS_CLIENT_SECRET: 'the-secret' };
const GATE = { 'cf-access-client-id': 'id.access', 'cf-access-client-secret': 'the-secret' };
/* The two ways the sweep asks the host: the plain client for the browser (what a deploy runs), and the browser itself (--direct). */
const MODES = [{ how: 'through the plain client', direct: false }, { how: 'the browser asking the host itself', direct: true }];
/* What a request of the plain client's carries: its name, what urllib adds, and nothing of a browser's. */
const PLAIN_HEADERS = 'accept-encoding,connection,host,user-agent';
const headerNames = (r) => Object.keys(r.headers).filter((k) => !(k in GATE)).sort().join(',');
/* What a sweep found, without when and how it ran. */
const found = ({ base, at, run, ...rest }) => rest;
/* The same without the length of a page that draws the fund's two dials: each counts its percentage up from "0.0%"
   ("16.8%", "100.0%") once the page is ready, so that length is the one of the frame it was read in. */
const settled = ({ seats, ...rest }) => ({ ...rest, seats: seats.map(({ len, ...seat }) => (seat.hasFund ? seat : { ...seat, len })) });
/* A section's text as a record keeps it: its first 90 characters (mp-pages.mjs CLIP). */
const kept = (text) => text.slice(0, 90);
/* How far the two dials can move it: two characters each. */
const DIALS_DRIFT = 4;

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
  // the assembly seats each is made of, by the seat's number: every seat of the 31 legislatures, and no seat of the
  // five union territories that have no assembly (six Lok Sabha seats between them)
  const seats = states.flatMap((s) => s.seats.map((x) => ({ ...x, S: s.S })));
  assert.equal(seats.filter((x) => x.acs > 0).length, 537);
  assert.equal(seats.reduce((n, x) => n + x.acs, 0), 4123);
  assert.deepEqual([...new Set(seats.filter((x) => x.acs === 0).map((x) => x.S))].sort(), ['IN-AN', 'IN-CH', 'IN-DH', 'IN-LA', 'IN-LD']);
  assert.equal(new Set(seats.filter((x) => x.acs > 0).map((x) => x.S)).size, 31);
  // Surat's seven, which the Commission's 2024 table of segments leaves out
  assert.equal(seats.find((x) => x.S === 'IN-GJ' && x.name === 'Surat').acs, 7);
  assert.equal(seats.find((x) => x.name === 'Janjgir-Champa').acs, 8);
  assert.equal(seats.find((x) => x.name === 'Fatehgarh Sahib').acs, 9);
});

test('the whole sweep over the assembled site, through the plain client: 36 state pages, 543 seat links, each opening its seat\'s page', async () => {
  const site = await serving(standIn(DIST));
  const result = await sweep({ base: site.origin, browser });
  assert.deepEqual(result.failures, []);
  assert.deepEqual(result.totals, {
    states: 36, stateSeats: 543, links: 543, opened: 543,
    // every seat but Surat, whose 2024 result (returned unopposed) the data does not hold yet
    named: 542, party: 542,
    // the fund records collected by hand so far: Uttar Pradesh's 80 seats and Gurdaspur and Bathinda in Punjab; and the two
    // Parliament records collected by hand (Gorakhpur, Bathinda). The stand-in publishes neither (below, "a fund record published")
    fund: 82, record: 2,
    // every seat of the 31 legislatures: all but the six seats of the union territories with no assembly
    assembly: 537,
    news: 0,
  });
  assert.ok(result.states.every((s) => s.ready && s.links === s.seats && s.opened === s.seats && s.shapes === s.seats));
  assert.deepEqual(unmet(result.totals, { states: 36, links: 543, opened: 543, named: 542, party: 542, fund: 82, record: 2, assembly: 537, news: 0 }), []);
  assert.deepEqual(unmet(result.totals, { fund: 543, assembly: 537 }), ['total: fund is 82, expected 543']);

  // one record per seat, in the shape of the hand-run sweep's
  assert.equal(result.seats.length, 543);
  const seat = (S, c) => result.seats.find((r) => r.S === S && r.c === c);
  assert.deepEqual(Object.keys(seat('IN-WB', 'krishnanagar')),
    ['S', 'c', 'uid', 'name', 'ready', 'opened', 'head', 'hero', 'fund', 'rec', 'ac', 'news', 'mlaLinks', 'len', 'named', 'hasParty', 'hasFund', 'hasRec', 'hasNews', 'roster', 'record', 'fundIndex']);
  // the stand-in publishes no roster, as an environment no Harvester has published to: every page names the 2024 winner, and nothing failed
  assert.deepEqual(result.roster, { published: [] });
  assert.ok(result.seats.every((r) => r.roster === null));
  assert.match(report(result), /\nno roster is published at this host: each seat page names the 2024 winner, and says so\n/);
  assert.ok(site.seen.some((r) => r.path === MP_MANIFEST), 'each page asks which roster is published');
  // nor a fund record: every page shows the committed one or says the seat's has not been added, and that is no failure
  assert.deepEqual(result.fund, { published: [] });
  assert.ok(result.seats.every((r) => r.fundIndex === null && (r.hasFund || r.fund === kept(MPLADS_MISSING))));
  assert.match(report(result), /\nno fund record is published at this host: each seat page shows the committed record or says its record has not been added\n/);
  assert.equal(seat('IN-WB', 'krishnanagar').hero,
    'MM | View official photo on sansad.in ↗ | ALL INDIA TRINAMOOL CONGRESS | Mahua Moitra | WON THE SEAT · 2024 GENERAL ELECTION');
  // a seat with nothing collected says so in both sections
  const ahmednagar = seat('IN-MH', 'ahmednagar');
  assert.match(ahmednagar.hero, /Nilesh Dnyandev Lanke/);
  assert.match(ahmednagar.fund, /^Not available yet — this seat’s MPLADS record has not been added from/);
  assert.match(ahmednagar.rec, /^Not available yet — this member’s Sansad record has not been added from/);
  // and still lists its six assembly seats, which Maharashtra's assembly map gives it
  assert.deepEqual([ahmednagar.named, ahmednagar.hasParty, ahmednagar.hasFund, ahmednagar.hasRec, ahmednagar.mlaLinks], [true, true, false, false, 6]);
  // Bathinda's fund record, and its Parliament record collected by hand, under the map's spelling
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
  // every one of them named the sweep
  assert.deepEqual([...new Set(site.seen.map((r) => r.headers['user-agent']))], ['election-atlas-sweep/1']);
  assert.equal(USER_AGENT, 'election-atlas-sweep/1');
  // and every one was the plain client's: a read, with nothing of a browser's on it
  assert.deepEqual([...new Set(site.seen.map((r) => `${r.method} ${headerNames(r)}`))], [`GET ${PLAIN_HEADERS}`]);
  assert.deepEqual([result.run.asked, result.run.withheld], ['plain client', []]);

  const printed = report(result);
  assert.match(printed, /^State or territory +Seats +Seat links +Pages opened +Member name +Party +Development fund +Parliament record +Assembly seats +News$/m);
  assert.match(printed, /^West Bengal +42 +42 +42 +42 +42 +0 +0 +42 +0$/m);
  assert.match(printed, /^Punjab +13 +13 +13 +13 +13 +2 +1 +13 +0$/m);
  assert.match(printed, /^All +543 +543 +543 +542 +542 +82 +2 +537 +0$/m);
  assert.match(printed, /^36 state pages, 543 seat links of 543 seats, 543 opening their seat's page$/m);
  assert.match(printed, /^37 of 37 addresses that name no seat say so and list the state's seats$/m);
  assert.match(printed, /^1 of 1 renamed addresses open the seat they were renamed to$/m);
  assert.match(printed, /^617 pages in \d+\.\d s, at most 4 at a time; \d+ requests reached the host and \d+ more were answered from the browser's cache$/m);
  assert.match(printed, /^every request to the host was asked by the plain client, none by the browser; 0 requests that were not a read were withheld and never sent$/m);
  assert.match(printed, /^no failures$/m);

  // the same counts as the job summary's table: a header, one row per state, the totals
  const table = summary(result).split('\n').filter((l) => l.startsWith('|')).map((l) => l.split('|').slice(1, -1).map((c) => c.trim()));
  assert.equal(table.length, 2 + 36 + 1);
  assert.deepEqual(table[0], ['State or territory', 'Seats', 'Seat links', 'Pages opened', 'Member name', 'Party', 'Development fund', 'Parliament record', 'Assembly seats', 'News']);
  assert.deepEqual(table.find((r) => r[0] === 'Gujarat'), ['Gujarat', '26', '26', '26', '25', '25', '0', '0', '26', '0']);
  assert.deepEqual(table.at(-1), ['**All**', '**543**', '**543**', '**543**', '**542**', '**542**', '**82**', '**2**', '**537**', '**0**']);
  assert.match(summary(result), /: no failures\.$/m);
  assert.match(summary(result, ['state IN-GA: 1 of 2 seats not linked: South Goa']), /\*\*1 failure\*\*[\s\S]*^- state IN-GA: 1 of 2 seats not linked: South Goa$/m);
  assert.match(summary(result), /^- every request to the host was asked by the plain client, none by the browser; 0 requests /m);
});

test('five states swept through the plain client and again by the browser itself: the same record for record, and the same asked of the host', async () => {
  // the largest state, the state of the named probe, the state of the renamed address, the smallest state, a territory
  const states = ['IN-UP', 'IN-WB', 'IN-PB', 'IN-GA', 'IN-DL'];
  const site = await serving(standIn(DIST));
  const result = await sweep({ base: site.origin, browser, states });
  assert.deepEqual(result.failures, []);
  assert.deepEqual([result.totals.states, result.totals.links, result.totals.opened, result.unknown.length, result.renamed.length], [5, 144, 144, 6, 1]);

  const hand = await serving(standIn(DIST));
  const direct = await sweep({ base: hand.origin, browser, direct: true, states });
  assert.deepEqual(settled(found(direct)), settled(found(result)));
  for (const [i, seat] of result.seats.entries()) {
    assert.ok(Math.abs(seat.len - direct.seats[i].len) <= DIALS_DRIFT, `${seat.S} ${seat.c}: ${seat.len} characters, then ${direct.seats[i].len}`);
  }
  assert.deepEqual(hand.seen.map((r) => r.path).sort(), site.seen.map((r) => r.path).sort());
  assert.ok(hand.seen.every((r) => r.method === 'GET' && r.headers['sec-fetch-mode'] && r.headers['user-agent'] === USER_AGENT), 'every one of these was the browser\'s own');
  assert.deepEqual([direct.run.asked, direct.run.withheld, direct.run.requests.sent], ['browser', [], hand.seen.length]);
  assert.match(report(direct), /^every request to the host was the browser's own \(--direct\): nothing was withheld$/m);
});

/* ── it fails on each thing broken ────────────────────────────────────── */

const GOA = ['IN-GA'];
/* Where the parties' symbols are: North Goa's page shows the BJP's, South Goa's the INC's. */
const SYMBOLS = '/elections/india/data/photos/parties/';
const goaMap = () => JSON.parse(JSON.stringify(expectedStates().find((s) => s.S === 'IN-GA')));

/* ── a fund record published at the host ──────────────────────────────────
   The stand-in then answers the manifest's address, the fund index's and each
   seat's document's as the Worker answers them from the bucket
   (backend/src/mpdocs.js), in the shape the fund Harvester publishes
   (harvest/fund.py, harvest/sets.py). The accounts, works and amounts are made up. */
const FUND = 'data/mp/v1/fund.0123456789ab.json';
const FUND_PATH = `/elections/india/${FUND}`;
const FUND_READ = '2027-01-02T20:43:10Z';
const partKey = (uid, mark = 'a') => `data/mp/v1/fund/${uid}.${mark.repeat(12)}.json`;
const partPath = (uid, mark) => `/elections/india/${partKey(uid, mark)}`;
const account = (id, name, works) => ({
  id, name, name_on_works: name, tenure: { start: '2024-06-04', end: '2029-06-03' },
  tiles: { allocated: 98000000, expenditure: 24500000, recommended: { works, rupees: works * 500000 }, sanctioned: { works, rupees: works * 200000 },
    completed: { works: 0, rupees: 0 }, calamity: { count: 0, rupees: 0 } },
  charts: { 'Location wise Development Work Recommendation': { Rural: works * 500000, Urban: 0 } },
  works: Array.from({ length: works }, (_, i) => ({
    id: id * 100 + i, category: 'Normal/Others', activity: 'made-up activity', description: `made-up work ${i + 1}`, agency: 'MADE UP AGENCY', letter_no: `LN/${i + 1}`,
    stage: 'Pending for Sanction', recommended_amount: 500000, recommended_date: '02-Dec-2025', sanctioned_amount: null, sanctioned_date: null,
  })),
});
const FUND_SOURCE = { publisher: 'mospi-mplads', url: 'https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getMpAndConstCombo', sha256: 'a'.repeat(64),
  fetched_at: FUND_READ, request: { method: 'POST', body: '{}' } };
/* The document of the seat `uid`: one account of `works` works, or none (`works` null: the portal has no account for the seat). */
const partBody = (uid, works) => JSON.stringify({
  schema: 'mp/v1', kind: 'fund-seat', provenance: 'published', source: FUND_SOURCE, sources: [],
  data: { seat: uid, state: 'IN-XX', loksabha: 18, term: '18th Lok Sabha', portal: {}, accounts: works === null ? [] : [account(7000, `MEMBER OF ${uid}`, works)], empty: [] },
});
/* The index over `seats`, { uid: works } (null: no account), each named under `mark`. */
const indexBody = (seats, mark) => JSON.stringify({
  schema: 'mp/v1', kind: 'fund', provenance: 'published', source: FUND_SOURCE, sources: [],
  data: { loksabha: 18, term: '18th Lok Sabha',
    seats: Object.fromEntries(Object.entries(seats).map(([uid, works]) => [uid, { key: partKey(uid, mark), content: 'e'.repeat(64), works: works ?? 0 }])) },
});
const FUND_MANIFEST = { status: 200, body: JSON.stringify({ schema: 'mp/v1', published_at: '2027-01-02T22:43:00Z', held: {},
  documents: { fund: { key: FUND, fetched_at: FUND_READ } } }) };
/* `index(n)` is the answer to the n-th read of the fund index (from 1): a page's own read, or the sweep's. `parts` are the
   seats' documents by path, and `manifest(n)` the answer to the n-th read of the manifest (null: nothing is published). */
const fundPublishing = (index, parts = {}, manifest = () => FUND_MANIFEST) => {
  let reads = 0, asked = 0;
  return (path) => (path === MP_MANIFEST ? manifest(++asked) : path === FUND_PATH ? index(++reads) : Object.hasOwn(parts, path) ? parts[path] : null);
};

/* Punjab with a fund record published for Gurdaspur alone, whose document only
   Gurdaspur's page reads, and that document broken on that page's visits up to
   `visits`: with one page open at a time, the page last asked for is the one
   asking for the file. */
async function gurdaspurBroken(answer, visits, direct) {
  const file = partPath('S19_1');
  const published = fundPublishing(() => ({ status: 200, body: indexBody({ S19_1: 3 }) }), { [file]: { status: 200, body: partBody('S19_1', 3) } });
  let opened = 0;
  const site = await serving(standIn(DIST, {
    replace: (path) => {
      if (path === '/elections/india/mp/') opened = site.seen.filter((r) => r.path === '/elections/india/mp/?s=IN-PB&c=gurdaspur').length;
      return path === file && opened <= visits ? answer : published(path);
    },
  }));
  const result = await sweep({ base: site.origin, browser, direct, states: ['IN-PB'], concurrency: 1, timeout: 8000 });
  return { result, opened };
}

/* No answer is no answer either way; the error is named by whoever asked (a connection the host closes or resets, as the plain client met it). */
const BROKEN = [
  { how: 'answers 503', answer: { status: 503, type: 'text/plain', body: 'Unavailable' }, said: () => /^503$/ },
  { how: 'gets no answer', answer: { drop: true }, said: (direct) => (direct ? /^net::ERR_\w+$/ : /^net::ERR_CONNECTION_(CLOSED|RESET)$/) },
];

for (const { how: mode, direct } of MODES) {
  test(`a seat the state page does not link is a failure, and so is the list that then lacks it (${mode})`, async () => {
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
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.equal(result.totals.links, 1);
    assert.ok(result.failures.includes('state IN-GA: 1 of 2 seats not linked: South Goa'), result.failures.join('\n'));
    assert.ok(result.failures.some((f) => f.startsWith(`no such seat IN-GA ${NO_SUCH_SEAT}: 1 seat links, not the state's 2`)), result.failures.join('\n'));
    assert.match(report(result), /^2 failures:$/m);
  });

  test(`a link that does not open its seat is a failure: the page says there is no such seat (${mode})`, async () => {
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
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, concurrency: 1, timeout: 8000 });
    assert.equal(result.totals.links, 2);
    assert.equal(result.totals.opened, 0);
    assert.ok(result.failures.some((f) => /^seat IN-GA North Goa \(\/elections\/india\/mp\/\?s=IN-GA&c=northgoa\): the page drew no seat: There is no Lok Sabha seat called “northgoa” in Goa\.$/.test(f)),
      result.failures.join('\n'));
  });

  test(`a seat page that lists other assembly seats than the map gives the seat is a failure (${mode})`, async () => {
    // Chhattisgarh's assembly map as served has lost the seat numbers, so no page can list its seats
    const acs = JSON.parse(readFileSync(join(DIST, 'elections/india/data/geo/ac/IN-CT.json'), 'utf8'));
    for (const g of acs.objects.acs.geometries) delete g.properties.pcno;
    const site = await serving(standIn(DIST, {
      replace: (path) => (path === '/elections/india/data/geo/ac/IN-CT.json' ? { status: 200, body: JSON.stringify(acs) } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-CT'], timeout: 8000 });
    assert.deepEqual([result.totals.links, result.totals.opened, result.totals.assembly], [11, 11, 0]);
    assert.equal(result.failures.length, 11, result.failures.join('\n'));
    assert.ok(result.failures.includes('seat IN-CT Janjgir-Champa (/elections/india/mp/?s=IN-CT&c=janjgirchampa): '
      + 'the page lists 0 assembly seats; the assembly map puts 8 in this seat'), result.failures.join('\n'));
  });

  test(`a renamed address that no longer opens its seat is a failure (${mode})`, async () => {
    // Punjab's map as the MP page reads it spells Bathinda another way, so neither the seat's own link nor its old address opens it
    let mapReads = 0;
    const real = JSON.parse(readFileSync(join(DIST, 'elections/india/data/geo/ls/IN-PB.json'), 'utf8'));
    const respelt = JSON.parse(JSON.stringify(real));
    for (const g of respelt.objects.pcs.geometries) if (g.properties.ls_seat_name === 'Bathinda') g.properties.ls_seat_name = 'Bhatinda';
    const site = await serving(standIn(DIST, {
      replace: (path) => (path !== '/elections/india/data/geo/ls/IN-PB.json' ? null : { status: 200, body: JSON.stringify(mapReads++ ? respelt : real) }),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-PB'], concurrency: 1, timeout: 8000 });
    assert.deepEqual(result.renamed, [{ S: 'IN-PB', from: 'bhatinda', to: 'bathinda', uid: 'S19_11', name: 'Bathinda', ready: true, opened: false }]);
    assert.ok(result.failures.includes('renamed address IN-PB bhatinda: the page drew no seat: There is no Lok Sabha seat called “bhatinda” in Punjab.'),
      result.failures.join('\n'));
    assert.match(report(result), /^0 of 1 renamed addresses open the seat they were renamed to$/m);
  });

  test(`a page that asks for a file the deployment does not have is a failure (${mode})`, async () => {
    const site = await serving(standIn(DIST, {
      replace: (path) => (path === '/elections/india/data/parties.json' ? { status: 404, type: 'text/plain', body: 'Not Found' } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.ok(result.failures.some((f) => f.includes('request failed: 404 /elections/india/data/parties.json')), result.failures.join('\n'));
  });

  /* An MP page asks for its party's symbol in the step that marks it ready: held back, its answer is still on the way then. */
  test(`a party's symbol that is answered late is waited for: the page is closed with nothing unanswered, and every answer of the host is counted (${mode})`, async () => {
    const site = await serving(standIn(DIST, {
      replace: (path) => (path.startsWith(SYMBOLS) ? { status: 200, type: 'image/png', body: readFileSync(join(DIST, path)), after: 300 } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.deepEqual(result.failures, []);
    // each of Goa's two seats asked for its member's party's symbol, once
    assert.deepEqual(site.seen.filter((r) => r.path.startsWith(SYMBOLS)).map((r) => r.path).sort(), [`${SYMBOLS}BJP.png`, `${SYMBOLS}INC.png`]);
    assert.equal(result.run.requests.sent, site.seen.length, 'the requests counted are the ones the host answered');
    assert.equal(site.seen.some((r) => r.headers['sec-fetch-mode']), direct, 'and each was asked by whoever asks in this mode');
  });

  test(`a party's symbol the deployment does not have is a failure of the seat that shows it, also when the answer is late (${mode})`, async () => {
    const site = await serving(standIn(DIST, {
      replace: (path) => (path === `${SYMBOLS}BJP.png` ? { status: 404, type: 'text/plain', body: 'Not Found', after: 300 } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.deepEqual(result.failures, [`seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa): request failed: 404 ${SYMBOLS}BJP.png`]);
    assert.equal(site.seen.filter((r) => r.path === '/elections/india/mp/?s=IN-GA&c=northgoa').length, 2, 'the page is opened once more');
    assert.equal(result.totals.opened, 2, 'the seat is drawn all the same');
  });

  test(`a party's symbol that is not answered in time is a failure of the seat that shows it (${mode})`, async () => {
    const site = await serving(standIn(DIST, {
      replace: (path) => (path === `${SYMBOLS}BJP.png` ? { status: 200, type: 'image/png', body: readFileSync(join(DIST, path)), after: 9000 } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 4000 });
    // the browser waits as long as the page may take, and the plain client gives a request that long too: whichever says so first
    const said = direct ? /^no answer in 4 s$/ : /^(no answer in 4 s|net::ERR_TIMED_OUT)$/;
    const about = result.failures.map((f) => f.match(/^seat IN-GA North Goa \(\/elections\/india\/mp\/\?s=IN-GA&c=northgoa\): request failed: (.+?) \/elections\/india\/data\/photos\/parties\/BJP\.png/)?.[1]);
    assert.ok(about.length > 0 && about.every((why) => said.test(why ?? '')), result.failures.join('\n'));
    assert.equal(site.seen.filter((r) => r.path === '/elections/india/mp/?s=IN-GA&c=northgoa').length, 2, 'the page is opened once more, and no third time');
  });

  for (const { how, answer, said } of BROKEN) {
    test(`a file that ${how} once and then arrives is no failure: the page is opened once more (${mode})`, async () => {
      const { result, opened } = await gurdaspurBroken(answer, 1, direct);
      assert.deepEqual(result.failures, []);
      assert.equal(opened, 2);
      assert.equal(result.totals.opened, 13);
      assert.equal(result.seats.find((r) => r.c === 'gurdaspur').hasFund, true, 'what is recorded is the second visit');
      // Gurdaspur's published record, and Bathinda's committed one, which no published document replaces here
      assert.deepEqual([result.fund, result.totals.fund], [{ published: [FUND] }, 2]);
    });

    test(`a file that ${how} on both visits is a failure, and the page is not opened a third time (${mode})`, async () => {
      const { result, opened } = await gurdaspurBroken(answer, 2, direct);
      assert.equal(opened, 2);
      // the request that failed, and what the page then could not show
      assert.equal(result.failures.length, 2, result.failures.join('\n'));
      const [, error] = result.failures[0].match(
        /^seat IN-PB Gurdaspur \(\/elections\/india\/mp\/\?s=IN-PB&c=gurdaspur\): request failed: (\S+) \/elections\/india\/data\/mp\/v1\/fund\/S19_1\.a{12}\.json$/) ?? [];
      assert.match(error ?? '', said(direct), result.failures[0]);
      assert.equal(result.failures[1], 'seat IN-PB Gurdaspur (/elections/india/mp/?s=IN-PB&c=gurdaspur): '
        + `the page shows the committed fund record in place of the one the fund index names for this seat: ${partKey('S19_1')}`);
    });
  }

  test(`a file answered compressed, which a browser asks for and the plain client does not, is the plain client's failure and it says why (${mode})`, async () => {
    const file = '/elections/india/data/results/ac/IN-HR/2024-detail.json';
    const body = gzipSync(readFileSync(join(DIST, file)));
    const site = await serving(standIn(DIST, {
      edge: ({ path }) => (path === file ? { status: 200, headers: { 'content-type': 'application/json', 'content-encoding': 'gzip' }, body } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-HR'], timeout: 8000 });
    assert.deepEqual(result.failures, direct ? [] : [`state IN-HR: request failed: net::ERR_FAILED ${file} (the plain client: the answer is compressed (gzip), which was not asked for)`]);
  });

  test(`a file the state page fetches after its map is drawn, failing on both visits, is a failure of that state (${mode})`, async () => {
    const file = '/elections/india/data/results/ac/IN-HR/2024-detail.json';
    const site = await serving(standIn(DIST, {
      replace: (path) => (path === file ? { status: 503, type: 'text/plain', body: 'Unavailable', after: 1000 } : null),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-HR'], timeout: 8000 });
    assert.deepEqual(result.failures, [`state IN-HR: request failed: 503 ${file}`]);
    assert.equal(site.seen.filter((r) => r.path === '/elections/india/state/?s=IN-HR').length, 2);
    assert.deepEqual([result.totals.links, result.totals.opened], [10, 10]);
  });
}

/* ── what the plain client hands a page is what the host answered ─────── */

/*
 * One page, made ready as the sweep makes one, asks the host for each address
 * itself (fetch, in the page) and says what it was given. Asked through the plain
 * client and asked by the browser, the page must be given the same.
 */
/* ── a roster published at the host ───────────────────────────────────────
   The stand-in then answers the manifest's address and the roster's as the Worker
   answers them from the bucket (backend/src/mpdocs.js). The rosters are made up,
   for the map's own seats: "Member S05_1" sits for S05_1. */
const ROSTER = 'data/mp/v1/roster.0123456789ab.json';
const ROSTER_PATH = `/elections/india/${ROSTER}`;
const sitting = (uid) => ({ sitting: { mpsno: 9000, name: `Member ${uid}`, party: { short: 'MUP', name: 'Made Up Party' } }, others: [] });
/* A sitting member for every seat of `states`, but for the seats `change` gives another entry (null: no entry at all). */
const rosterFor = (states, change = {}) => Object.fromEntries(expectedStates().filter((s) => states.includes(s.S)).flatMap((s) => s.seats)
  .filter((x) => change[x.uid] !== null).map((x) => [x.uid, change[x.uid] ?? sitting(x.uid)]));
const rosterBody = (seats) => JSON.stringify({
  schema: 'mp/v1', kind: 'roster', provenance: 'published',
  source: { publisher: 'sansad', url: 'https://sansad.in/api_ls/member', sha256: 'a'.repeat(64), fetched_at: '2026-12-30T21:17:05Z' },
  data: { loksabha: 18, seats },
});
const MANIFEST = { status: 200, body: JSON.stringify({ schema: 'mp/v1', published_at: '2026-12-30T21:20:00Z', held: {},
  documents: { roster: { key: ROSTER, fetched_at: '2026-12-30T21:17:05Z' } } }) };
/* `roster(n)` is the answer to the n-th read of the roster (from 1): a page's own read, or the sweep's. */
const publishing = (roster) => {
  let reads = 0;
  return (path) => (path === MP_MANIFEST ? MANIFEST : path === ROSTER_PATH ? roster(++reads) : null);
};
const VACANT = { sitting: null, others: [{ mpsno: 9002, name: 'Member Two', status: 'Died' }] };

test('a page against the roster\'s entry for its seat: the name letter for letter, the party\'s full name, or that nobody sits', () => {
  const entry = sitting('S05_1');
  const shown = { name: 'Member S05_1', role: 'SITTING MEMBER · LOK SABHA', party: 'MADE UP PARTY', monogram: true };
  assert.deepEqual(againstRoster(entry, shown), []);
  assert.deepEqual(againstRoster(entry, { ...shown, name: 'Member S05_2' }), ['the header names "Member S05_2"; the roster\'s sitting member is "Member S05_1"']);
  assert.deepEqual(againstRoster(entry, { ...shown, name: 'MEMBER S05_1' }), ['the header names "MEMBER S05_1"; the roster\'s sitting member is "Member S05_1"']);
  assert.deepEqual(againstRoster(entry, { ...shown, party: 'MUP' }), ['the header\'s party is "MUP"; the roster\'s is "Made Up Party"']);
  assert.deepEqual(againstRoster(entry, { ...shown, monogram: false }), ['the roster has a sitting member and the page draws no monogram']);
  // the list gives the member no party: no party shown is right, and any shown is wrong
  const noParty = { ...entry, sitting: { ...entry.sitting, party: { short: '', name: '' } } };
  assert.deepEqual(againstRoster(noParty, { ...shown, party: '' }), []);
  assert.deepEqual(againstRoster(noParty, shown), ['the header\'s party is "MADE UP PARTY"; the roster\'s is ""']);
  // the list gives only a short name: the page must show it, and one that hides it is wrong
  const shortOnly = { ...entry, sitting: { ...entry.sitting, party: { short: 'MUP', name: '' } } };
  assert.deepEqual(againstRoster(shortOnly, { ...shown, party: 'MUP' }), []);
  assert.deepEqual(againstRoster(shortOnly, { ...shown, party: '' }), ['the header\'s party is ""; the roster\'s is "MUP"']);
  // nobody sits: the page's own sentence (lib/mp.ts) passes, and a page that still draws a member does not
  assert.equal(NO_SITTING_MEMBER, PAGE_SAYS);
  const empty = { name: PAGE_SAYS, role: vacantLine(VACANT.others), party: '', monogram: false };
  assert.deepEqual(againstRoster(VACANT, empty), []);
  assert.deepEqual(againstRoster({ sitting: null, others: [...VACANT.others, { mpsno: 9003, name: 'Member Three', status: 'Resigned' }] },
    { ...empty, role: vacantLine([...VACANT.others, { mpsno: 9003, name: 'Member Three', status: 'Resigned' }]) }), []);
  assert.deepEqual(againstRoster(VACANT, { ...empty, name: 'Member Two' }), ['the roster has no sitting member for this seat and the header says "Member Two"']);
  assert.deepEqual(againstRoster(VACANT, { ...empty, role: 'Last member: Somebody Else (died)' }),
    ['the header does not say "Member Two (died)", whom the roster still has for this seat']);
  assert.deepEqual(againstRoster(VACANT, { ...empty, monogram: true }), ['the roster has no sitting member for this seat and the page draws a member or a party']);
  for (const none of [undefined, null, 'x', {}]) assert.deepEqual(againstRoster(none, shown), ['the roster it names has no entry for this seat']);
});

/* ── a Parliament record published at the host ────────────────────────────
   The documents of harvest/parliament.py, with made-up figures: the house's
   bills and one register, and a questions document for each seat given. Every
   seat's sitting member is 9000 in these rosters (`sitting` above). */
const recordKey = (kind) => `data/mp/v1/${kind}.0123456789ab.json`;
const recordDoc = (kind, data) => ({ schema: 'mp/v1', kind, provenance: 'published', source: {}, data });
const askedOf = (uid, numbers) => recordDoc(`questions/${uid}.open`, { loksabha: 18, seat: uid, mpsno: 9000, sessions: [9],
  questions: numbers.map((number) => ({ session: 9, date: '2026-12-22', type: 'UNSTARRED', number, subject: `Subject ${number}`, ministry: 'MADE-UP AFFAIRS', pdf: null })) });
const recordFor = (uids) => ({
  bills: recordDoc('bills', { loksabha: 18, bills: [{ number: '7', year: 2026, title: 'The Made-Up Bill, 2026', introduced: '2026-12-24', status: 'Pending', text: null, by: 'x', mpsno: 9000 }] }),
  'attendance.open': recordDoc('attendance.open', { loksabha: 18, marks: ['S', 'S*', 'S#', 'NS', 'NS@', 'NR'], pending: [],
    sessions: [{ number: 9, dates: ['2026-12-21', '2026-12-22', '2026-12-23'] }], members: { 9000: '031' } }),
  ...Object.fromEntries(uids.map((uid) => [`questions/${uid}.open`, askedOf(uid, [1, 2])])),
});
/* The roster and `docs` ({ kind: document }) published; `later[kind]` is what a read of that document after the first is answered with. */
const publishingRecord = (roster, docs, later = {}) => {
  const manifest = { status: 200, body: JSON.stringify({ schema: 'mp/v1', published_at: '2026-12-30T21:20:00Z', held: {},
    documents: { roster: { key: ROSTER, fetched_at: '2026-12-30T21:17:05Z' },
      ...Object.fromEntries(Object.keys(docs).map((kind) => [kind, { key: recordKey(kind), fetched_at: '2026-12-30T21:17:05Z' }])) } }) };
  const reads = {};
  return (path) => {
    if (path === MP_MANIFEST) return manifest;
    if (path === ROSTER_PATH) return { status: 200, body: roster };
    const kind = Object.keys(docs).find((k) => path === `/elections/india/${recordKey(k)}`);
    if (!kind) return null;
    reads[kind] = (reads[kind] ?? 0) + 1;
    return { status: 200, body: JSON.stringify(reads[kind] > 1 && later[kind] ? later[kind] : docs[kind]) };
  };
};

test('a page against the record documents it names: each figure counted again for the member the roster says sits', () => {
  const docs = recordFor(['S05_1']);
  const named = Object.entries(docs).map(([kind, doc]) => ({ key: recordKey(kind), doc }));
  const entry = sitting('S05_1');
  const figures = { questions: '2', bills: '1', signed: '2', days: '3' };
  assert.deepEqual(againstRecord(entry, named, figures, 18), []);
  assert.deepEqual(againstRecord(entry, [], { questions: null, bills: null, signed: null, days: null }, 18), [], 'a page that names no document shows no record to hold');
  assert.deepEqual(againstRecord(entry, named, { ...figures, questions: '3' }, 18),
    ['the page shows 3 for questions asked; the documents it names give 2 for member 9000']);
  assert.deepEqual(againstRecord(entry, named, { ...figures, signed: '3', days: '3' }, 18),
    ['the page shows 3 for sitting dates signed; the documents it names give 2 for member 9000']);
  assert.deepEqual(againstRecord(entry, named, { ...figures, bills: null }, 18),
    ['the page shows none for private members\' bills; the documents it names give 1 for member 9000']);
  // the documents are another member's: nothing of them is this member's to show
  const other = { sitting: { ...entry.sitting, mpsno: 9001 }, others: [] };
  assert.deepEqual(againstRecord(other, named, figures, 18), [
    'the page shows 2 for questions asked; the documents it names give none for member 9001',
    'the page shows 1 for private members\' bills; the documents it names give 0 for member 9001',
    'the page shows 2 for sitting dates signed; the documents it names give 0 for member 9001',
    'the page shows 3 for sitting dates the register asked for; the documents it names give 0 for member 9001',
  ]);
  assert.deepEqual(againstRecord(VACANT, named, figures, 18), ['the page shows a Parliament record, and the roster has no sitting member for this seat']);
  assert.deepEqual(againstRecord(undefined, named, figures, 18), ['the page shows a Parliament record, and the roster has no sitting member for this seat']);
  assert.deepEqual(againstRecord(entry, [{ key: recordKey('bills'), doc: null }, named[1]], figures, 18),
    ['a record document the page names could not be read from the host: data/mp/v1/bills.0123456789ab.json']);
});

for (const { how: mode, direct } of MODES) {
  test(`a record published: every seat page with a sitting member shows it, counted again from the documents it names; a seat with no questions document still shows the rest (${mode})`, async () => {
    const states = ['IN-GA', 'IN-ML'];
    const roster = rosterBody(rosterFor(states, { S15_1: VACANT }));
    // Goa's two seats and Tura have questions; Shillong has no sitting member
    const site = await serving(standIn(DIST, { replace: publishingRecord(roster, recordFor(['S05_1', 'S15_2'])) }));
    const result = await sweep({ base: site.origin, browser, direct, states });
    assert.deepEqual(result.failures, []);
    assert.deepEqual(result.record, { pages: 3, documents: ['attendance.open', 'bills'].map(recordKey) });
    assert.equal(result.totals.record, 3);
    const seat = (uid) => result.seats.find((r) => r.uid === uid);
    assert.deepEqual(seat('S05_1').record.sort(), ['attendance.open', 'bills', 'questions/S05_1.open'].map(recordKey).sort());
    // a label's letters are capitals on screen (CSS), so the lines are compared without case
    assert.equal(seat('S05_1').rec.toLowerCase(), ('Signed the register on 2 of 3 sitting days | Private members’ bills introduced: 1 · 1 pending | '
      + 'Questions asked: 2 · 2 unstarred · 0 starred · session 9').toLowerCase());
    assert.deepEqual(seat('S05_2').record.sort(), ['attendance.open', 'bills'].map(recordKey), 'no questions document for this seat');
    assert.match(seat('S05_2').rec, / \| This member’s questions are not available right now\.$/);
    assert.deepEqual([seat('S15_1').record, seat('S15_1').hasRec], [[], false]);
    assert.match(seat('S15_1').rec, /^This seat has no sitting member, so there is no Parliament record to show\.$/);
    assert.match(report(result), /\nParliament record: 3 seat pages show one, each counted again from the documents it names\n/);
    // the house's documents are read by the sweep a few times, a seat's own once
    const reads = (kind) => site.seen.filter((r) => r.path === `/elections/india/${recordKey(kind)}`).length;
    assert.ok(reads('bills') >= 3 + 1 && reads('bills') <= 3 + 4, `${reads('bills')} reads of the bills for 3 pages that show them`);
    assert.equal(reads('questions/S05_1.open'), 2, 'the page\'s own read, and the sweep\'s');
  });

  test(`a seat that still shows the record collected by hand, beside pages that show the published one, is no failure (${mode})`, async () => {
    // Bathinda's member is the file's, and no questions of theirs are published
    const bathinda = { sitting: { mpsno: 4433, name: 'Member S19_11', party: { short: 'MUP', name: 'Made Up Party' } }, others: [] };
    const site = await serving(standIn(DIST, { replace: publishingRecord(rosterBody(rosterFor(['IN-PB'], { S19_11: bathinda })), recordFor([])) }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-PB'] });
    assert.deepEqual(result.failures, []);
    assert.deepEqual([result.record.pages, result.totals.record], [12, 13]);
    const seat = result.seats.find((r) => r.uid === 'S19_11');
    assert.deepEqual([seat.record, seat.hasRec], [[], true]);
    assert.match(seat.rec, /Attendance · 107 of 156 days/i);
  });

  test(`a seat page that shows another count than the documents it names is a failure (${mode})`, async () => {
    // one page at a time: what the page read of North Goa's questions has two, and what the host gives the sweep has three
    const site = await serving(standIn(DIST, { replace: publishingRecord(rosterBody(rosterFor(GOA)), recordFor(['S05_1', 'S05_2']),
      { 'questions/S05_1.open': askedOf('S05_1', [1, 2, 3]) }) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, concurrency: 1 });
    assert.deepEqual(result.failures, [
      'seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa): the page shows 2 for questions asked; the documents it names give 3 for member 9000']);
    assert.match(report(result), /\nParliament record: 2 seat pages show one, and not every one shows what its documents give \(the failures below say which\)\n/);
  });

  test(`no record published beside a roster is no failure, and the run says so (${mode})`, async () => {
    const site = await serving(standIn(DIST, { replace: publishing(() => ({ status: 200, body: rosterBody(rosterFor(GOA)) })) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA });
    assert.deepEqual(result.failures, []);
    assert.deepEqual(result.record, { pages: 0, documents: [] });
    assert.ok(result.seats.every((r) => !r.hasRec && /^Not available yet — this member’s Sansad record has not been added from/.test(r.rec)),
      'a sitting member, and nothing published of the record');
    assert.match(report(result), /\nno Parliament record is published at this host: /);
  });
}

for (const { how: mode, direct } of MODES) {
  test(`a roster published: every seat page shows its own entry, a seat with no sitting member says so, a member with no party is named without one, and the roster is read a few times, not once a page (${mode})`, async () => {
    const states = ['IN-GA', 'IN-ML', 'IN-KL'];
    const body = rosterBody(rosterFor(states, { S15_1: VACANT, S05_2: { sitting: { mpsno: 9000, name: 'Member S05_2', party: { short: '', name: '' } }, others: [] } }));
    const site = await serving(standIn(DIST, { replace: publishing(() => ({ status: 200, body })) }));
    const result = await sweep({ base: site.origin, browser, direct, states });
    assert.deepEqual(result.failures, []);
    assert.deepEqual(result.roster, { published: [ROSTER] });
    assert.equal(result.seats.length, 24);
    assert.ok(result.seats.every((r) => r.roster === ROSTER));
    const seat = (uid) => result.seats.find((r) => r.uid === uid);
    assert.match(seat('S05_1').hero, /^MS \| View official photo on sansad\.in ↗ \| MADE UP PARTY \| Member S05_1 \| SITTING MEMBER · LOK SABHA \| 2024 general election: won by /);
    assert.match(seat('S15_1').hero, /^No sitting member \| Last member: Member Two \(died\), per the Lok Sabha’s member list\. \| 2024 general election: won by /);
    assert.deepEqual([seat('S15_1').named, seat('S15_1').hasParty], [false, false]);
    assert.match(seat('S05_2').hero, /^MS \| View official photo on sansad\.in ↗ \| Member S05_2 \| SITTING MEMBER · LOK SABHA/);
    assert.deepEqual([seat('S05_2').named, seat('S05_2').hasParty], [true, false]);
    assert.deepEqual([result.totals.named, result.totals.party], [23, 22], 'every seat but the one nobody sits for, and of those all but the one with no party');
    assert.match(report(result), /\nroster data\/mp\/v1\/roster\.0123456789ab\.json: every seat page shows its entry, the sitting member and party or that the seat has none\n/);
    assert.match(summary(result), /\n- roster data\/mp\/v1\/roster\.0123456789ab\.json: every seat page shows its entry/);
    // the sweep's own reads of the roster: at most one for each page open when the first was read, never one a page
    const reads = site.seen.filter((r) => r.path === ROSTER_PATH).length;
    assert.ok(reads >= 1 && reads <= 24 + 4, `${reads} reads of the roster for 24 pages`);
  });

  test(`a seat page that names another member than the published roster's is a failure (${mode})`, async () => {
    // one page at a time: the first page reads a roster, and what the host publishes when the sweep reads it is another
    const before = rosterBody(rosterFor(GOA, { S05_1: { sitting: { mpsno: 9001, name: 'Member Before', party: { short: 'OLD', name: 'Old Party' } }, others: [] } }));
    const now = rosterBody(rosterFor(GOA));
    const site = await serving(standIn(DIST, { replace: publishing((n) => ({ status: 200, body: n === 1 ? before : now })) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, concurrency: 1, timeout: 8000 });
    const where = 'seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa)';
    assert.deepEqual(result.failures, [
      `${where}: the header names "Member Before"; the roster's sitting member is "Member S05_1"`,
      `${where}: the header's party is "OLD PARTY"; the roster's is "Made Up Party"`,
    ]);
    assert.match(report(result), /\nroster data\/mp\/v1\/roster\.0123456789ab\.json: not every seat page shows its entry \(the failures below say which\)\n/);
  });

  test(`a page that shows a party's short name when the roster has no full one passes, and one that hides it is a failure (${mode})`, async () => {
    const goa = (short) => rosterBody(rosterFor(GOA, { S05_1: { sitting: { mpsno: 9000, name: 'Member S05_1', party: { short, name: '' } }, others: [] } }));
    const shows = await serving(standIn(DIST, { replace: publishing(() => ({ status: 200, body: goa('MUP') })) }));
    const good = await sweep({ base: shows.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.deepEqual(good.failures, []);
    assert.match(good.seats.find((r) => r.uid === 'S05_1').hero, / \| MUP \| Member S05_1 \| /);
    // the first page reads a roster with no party at all, and so hides the row; what the sweep then reads has the short name
    const hides = await serving(standIn(DIST, { replace: publishing((n) => ({ status: 200, body: goa(n === 1 ? '' : 'MUP') })) }));
    const bad = await sweep({ base: hides.origin, browser, direct, states: GOA, concurrency: 1, timeout: 8000 });
    assert.deepEqual(bad.failures, ['seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa): the header\'s party is ""; the roster\'s is "MUP"']);
  });

  test(`a seat page that falls back to the 2024 winner beside pages that read the roster is a failure (${mode})`, async () => {
    // the roster has no entry for South Goa: its page shows what it showed before there was a roster
    const body = rosterBody(rosterFor(GOA, { S05_2: null }));
    const site = await serving(standIn(DIST, { replace: publishing(() => ({ status: 200, body })) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.deepEqual(result.failures, [`roster: 1 seat page names no roster though the host publishes ${ROSTER}: IN-GA South Goa`]);
    assert.deepEqual(result.seats.map((r) => r.roster), [ROSTER, null]);
    assert.match(result.seats[1].hero, /WON THE SEAT · 2024 GENERAL ELECTION$/);
  });

  test(`a roster a page names that the host then does not give the sweep is a failure (${mode})`, async () => {
    const body = rosterBody(rosterFor(['IN-SK']));
    // each page's own read is answered; the sweep's, which follows the first page's, is not
    const site = await serving(standIn(DIST, { replace: publishing((n) => (n % 2 ? { status: 200, body } : { status: 404, body: 'Not Found' })) }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-SK'], concurrency: 1, timeout: 8000 });
    assert.ok(result.failures.includes(`seat IN-SK Sikkim (/elections/india/mp/?s=IN-SK&c=sikkim): the roster the page names could not be read from the host: ${ROSTER}`),
      result.failures.join('\n'));
    assert.ok(result.failures.some((f) => f.includes(`request failed: 404 ${ROSTER_PATH}`)), result.failures.join('\n'));
  });
}

/* ── a fund record published at the host: each page against the index ─── */

test('a page against the fund index\'s entry for its seat: the document the entry names, as many works, and a record, none on the portal, or none added', () => {
  const entry = { key: partKey('S05_1'), content: 'e'.repeat(64), works: 3 };
  const record = { state: 'record', key: partKey('S05_1'), works: '3', label: 'Fund record of MEMBER OF S05_1, as the eSAKSHI MPLADS portal names the member.', none: '', steps: 5 };
  assert.deepEqual(againstFund(entry, record), []);
  assert.deepEqual(againstFund(entry, { ...record, key: partKey('S05_1', 'b') }),
    [`the page shows the fund record ${partKey('S05_1', 'b')}; the fund index names ${partKey('S05_1')}`]);
  assert.deepEqual(againstFund(entry, { ...record, works: '4' }), ['the page\'s fund record holds 4 works; the fund index says 3']);
  assert.deepEqual(againstFund(entry, { ...record, steps: 0 }), ['the page has a fund record and draws none of its figures']);
  assert.deepEqual(againstFund(entry, { ...record, label: '' }), ['the page has a fund record and does not say whose it is']);
  // the portal has no account for the seat: the page says so, and draws no figure
  const empty = { key: partKey('S05_2'), content: 'e'.repeat(64), works: 0 };
  const none = { state: 'none', key: partKey('S05_2'), works: '0', label: '', none: NO_FUND_RECORD, steps: 0 };
  assert.deepEqual(againstFund(empty, none), []);
  assert.deepEqual(againstFund(empty, { ...none, none: MPLADS_MISSING }), ['the fund record has no account for this seat and the page does not say the portal has none for this term']);
  // an entry the page shows nothing of, or could not read
  const absent = { state: 'absent', key: null, works: null, label: '', none: MPLADS_MISSING, steps: 0 };
  assert.deepEqual(againstFund(entry, absent), [`the fund index names ${partKey('S05_1')} for this seat and the page shows no record of it`]);
  assert.deepEqual(againstFund(entry, { ...absent, state: 'unread' }), [`the page could not read the fund record the index names for this seat: ${partKey('S05_1')}`]);
  // the committed record in place of a published one is a failure; where there is no entry it is right
  const committed = { state: 'committed', key: null, works: null, label: '', none: '', steps: 5 };
  assert.deepEqual(againstFund(entry, committed), [`the page shows the committed fund record in place of the one the fund index names for this seat: ${partKey('S05_1')}`]);
  assert.deepEqual(againstFund(undefined, committed), []);
  assert.deepEqual(againstFund(undefined, { ...committed, steps: 0 }), ['the page has a committed fund record and draws none of its figures']);
  // no entry and nothing committed: the page says the record has not been added, and nothing else
  assert.deepEqual(againstFund(undefined, absent), []);
  assert.deepEqual(againstFund(undefined, record), [
    'the fund index has no entry for this seat and the page\'s fund section is in the state "record"',
    'the fund index has no entry for this seat and the page does not say its record has not been added']);
  assert.deepEqual(againstFund(undefined, { ...absent, state: 'unread' }), ['the page could not read this seat\'s entry in the fund index']);
  for (const broken of [null, 'x', {}]) assert.deepEqual(againstFund(broken, record), ['the fund index\'s entry for this seat names no document']);
});

for (const { how: mode, direct } of MODES) {
  test(`a fund record published: a seat with an account shows it, a seat the portal has none for says so, a seat with no entry says none has been added, and the index is read a few times, not once a page (${mode})`, async () => {
    const states = ['IN-GA', 'IN-SK', 'IN-ML'];
    const parts = { [partPath('S05_1')]: { status: 200, body: partBody('S05_1', 3) }, [partPath('S05_2')]: { status: 200, body: partBody('S05_2', null) } };
    const site = await serving(standIn(DIST, { replace: fundPublishing(() => ({ status: 200, body: indexBody({ S05_1: 3, S05_2: null }) }), parts) }));
    const result = await sweep({ base: site.origin, browser, direct, states });
    assert.deepEqual(result.failures, []);
    assert.deepEqual(result.fund, { published: [FUND] });
    assert.equal(result.seats.length, 5);
    assert.ok(result.seats.every((r) => r.fundIndex === FUND && r.roster === null));
    const seat = (uid) => result.seats.find((r) => r.uid === uid);
    assert.equal(seat('S05_1').fund, kept('Fund record of MEMBER OF S05_1, as the eSAKSHI MPLADS portal names the member. Source: eSAKSHI MPLADS portal ↗, read 3 Jan 2027'));
    assert.equal(seat('S05_2').fund, kept(`${NO_FUND_RECORD} Source: eSAKSHI MPLADS portal ↗, read 3 Jan 2027`));
    assert.ok(result.seats.filter((r) => !r.uid.startsWith('S05_')).every((r) => r.fund === kept(MPLADS_MISSING)));
    assert.deepEqual([result.seats.map((r) => r.hasFund).filter(Boolean).length, seat('S05_1').hasFund, result.totals.fund], [1, true, 1]);
    assert.match(report(result),
      /\nfund index data\/mp\/v1\/fund\.0123456789ab\.json: every seat page shows what it has for the seat, a record or that the portal has none, and where it has no entry the committed record or that none has been added\n/);
    assert.match(summary(result), /\n- fund index data\/mp\/v1\/fund\.0123456789ab\.json: every seat page shows what it has for the seat/);
    // each page reads the index itself; the sweep's own reads are at most one for each page open when the first was read
    const reads = site.seen.filter((r) => r.path === FUND_PATH).length;
    assert.ok(reads >= 5 + 1 && reads <= 5 + 4, `${reads} reads of the fund index for 5 pages`);
    // a seat's document is asked for by that seat's page alone
    assert.deepEqual(site.seen.map((r) => r.path).filter((path) => path.startsWith('/elections/india/data/mp/v1/fund/')).sort(), [partPath('S05_1'), partPath('S05_2')]);
  });

  test(`a seat page that shows another fund record than the published index names is a failure (${mode})`, async () => {
    // one page at a time: the first page reads an index, and what the host publishes when the sweep reads it is another
    const parts = { [partPath('S05_1')]: { status: 200, body: partBody('S05_1', 3) }, [partPath('S05_1', 'b')]: { status: 200, body: partBody('S05_1', 5) } };
    const index = (n) => ({ status: 200, body: n === 1 ? indexBody({ S05_1: 3 }) : indexBody({ S05_1: 5 }, 'b') });
    const site = await serving(standIn(DIST, { replace: fundPublishing(index, parts) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, concurrency: 1, timeout: 8000 });
    const where = 'seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa)';
    assert.deepEqual(result.failures, [
      `${where}: the page shows the fund record ${partKey('S05_1')}; the fund index names ${partKey('S05_1', 'b')}`,
      `${where}: the page's fund record holds 3 works; the fund index says 5`,
    ]);
    assert.match(report(result), /\nfund index data\/mp\/v1\/fund\.0123456789ab\.json: not every seat page shows what it has for the seat \(the failures below say which\)\n/);
  });

  test(`a document the fund index names that is not that seat's fund record is a failure: the page says it could not read it, and draws none of it (${mode})`, async () => {
    // South Goa's document under North Goa's name
    const parts = { [partPath('S05_1')]: { status: 200, body: partBody('S05_2', 3) } };
    const site = await serving(standIn(DIST, { replace: fundPublishing(() => ({ status: 200, body: indexBody({ S05_1: 3 }) }), parts) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.deepEqual(result.failures, ['seat IN-GA North Goa (/elections/india/mp/?s=IN-GA&c=northgoa): '
      + `the page could not read the fund record the index names for this seat: ${partKey('S05_1')}`]);
    const north = result.seats.find((r) => r.uid === 'S05_1');
    assert.deepEqual([north.hasFund, north.fund], [false, 'This seat’s MPLADS record could not be read right now. Reload the page to try again.']);
  });

  test(`a seat page that names no fund index beside pages that read one is a failure (${mode})`, async () => {
    // one page at a time: the manifest the first page reads names no fund record, and the one the next page reads does
    const nothing = { status: 200, body: JSON.stringify({ schema: 'mp/v1', published_at: '2027-01-02T22:43:00Z', held: {}, documents: {} }) };
    const parts = { [partPath('S05_2')]: { status: 200, body: partBody('S05_2', 3) } };
    const site = await serving(standIn(DIST, {
      replace: fundPublishing(() => ({ status: 200, body: indexBody({ S05_2: 3 }) }), parts, (n) => (n === 1 ? nothing : FUND_MANIFEST)),
    }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, concurrency: 1, timeout: 8000 });
    assert.deepEqual(result.failures, [`fund: 1 seat page names no fund index though the host publishes ${FUND}: IN-GA North Goa`]);
    assert.deepEqual(result.seats.map((r) => [r.fundIndex, r.hasFund]), [[null, false], [FUND, true]]);
  });

  test(`a fund index a page names that the host then does not give the sweep is a failure (${mode})`, async () => {
    // each page's own read is answered; the sweep's, which follows the first page's, is not
    const index = (n) => (n % 2 ? { status: 200, body: indexBody({}) } : { status: 404, body: 'Not Found' });
    const site = await serving(standIn(DIST, { replace: fundPublishing(index) }));
    const result = await sweep({ base: site.origin, browser, direct, states: ['IN-SK'], concurrency: 1, timeout: 8000 });
    assert.ok(result.failures.includes(`seat IN-SK Sikkim (/elections/india/mp/?s=IN-SK&c=sikkim): the fund index the page names could not be read from the host: ${FUND}`),
      result.failures.join('\n'));
    assert.ok(result.failures.some((f) => f.includes(`request failed: 404 ${FUND_PATH}`)), result.failures.join('\n'));
  });
}

test('a page is given what the host answered, through the plain client as from the host itself: status, content type, body, a redirect, an error, no answer', async () => {
  const data = '/elections/india/data/';
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64');
  const answers = {
    [`${data}gone.json`]: { status: 404, type: 'text/plain', body: 'Not Found' },
    [`${data}down.json`]: { status: 503, type: 'text/plain', body: 'Unavailable' },
    // a status Chrome has no name for, as Cloudflare's own 52x errors are
    [`${data}edge.json`]: { status: 520, type: 'text/html; charset=UTF-8', body: '<title>error code: 520</title>' },
    [`${data}cut.json`]: { drop: true },
    [`${data}dot.png`]: { status: 200, type: 'image/png', body: png },
    [`${data}empty.json`]: { status: 200, type: 'application/json', body: '' },
    [`${data}mistyped.json`]: { status: 200, type: 'text/html; charset=utf-8', body: '{"a":"é"}' },
    // the page that asks: one that fetches nothing by itself
    '/blank': { status: 200, type: 'text/html; charset=utf-8', body: '<!doctype html><title>blank</title>' },
  };
  const asks = [
    ['GET', `${data}parties.json`], ['GET', `${data}gone.json`], ['GET', `${data}down.json`], ['GET', `${data}edge.json`], ['GET', `${data}cut.json`],
    ['GET', `${data}dot.png`], ['GET', `${data}empty.json`], ['GET', `${data}mistyped.json`], ['HEAD', `${data}parties.json`],
    // a redirect within the host
    ['GET', `${data}moved.json`],
  ];
  const given = {};
  for (const { how, direct } of MODES) {
    const site = await serving(standIn(DIST, {
      replace: (path) => answers[path] ?? null,
      edge: ({ path }) => (path === `${data}moved.json` ? { status: 307, headers: { location: `${data}parties.json?moved=1` }, body: '' } : null),
    }));
    const client = direct ? null : await PlainClient.start({ origin: site.origin, headers: { 'user-agent': USER_AGENT } });
    const context = await browser.createBrowserContext();
    try {
      const page = await context.newPage();
      await prepare(page, { origin: site.origin, through: client && { client } });
      await page.goto(`${site.origin}/blank`, { waitUntil: 'load' });
      given[how] = await page.evaluate(async (list, origin) => {
        const out = [];
        for (const [method, path] of list) {
          try {
            const res = await fetch(path, { method });
            const bytes = new Uint8Array(await res.arrayBuffer());
            out.push({
              ask: `${method} ${path}`, status: res.status, statusText: res.statusText, ok: res.ok, type: res.headers.get('content-type'), redirected: res.redirected,
              // where it ended, without the stand-in's port
              url: res.url.startsWith(origin) ? res.url.slice(origin.length) : 'another host', length: bytes.length, bytes: [...bytes.slice(0, 64)].join(' '),
            });
          } catch (e) {
            out.push({ ask: `${method} ${path}`, error: `${e.name}: ${e.message}` });
          }
        }
        return out;
      }, asks, site.origin);
      // the plain client asks each address once. Chrome asks one again by itself when the connection closes with no answer
      const reached = site.seen.filter((r) => r.path.startsWith(data)).map((r) => `${r.method} ${r.path}`);
      assert.deepEqual(direct ? reached.filter((ask, i) => ask !== reached[i - 1]) : reached, [...asks.map(([m, p]) => `${m} ${p}`), `GET ${data}parties.json?moved=1`], how);
      if (!direct) assert.deepEqual([...new Set(site.seen.map(headerNames))], [PLAIN_HEADERS], 'nothing reached the host but through the plain client');
    } finally {
      await context.close();
      await client?.close();
    }
  }
  const [plain, direct] = MODES.map((m) => given[m.how]);
  assert.deepEqual(plain, direct);
  // and it is the host's answer that both were given, not two equal mistakes
  const by = Object.fromEntries(plain.map((g) => [g.ask.replace(data, ''), g]));
  assert.deepEqual([by['GET parties.json'].status, by['GET parties.json'].type, by['GET parties.json'].length],
    [200, 'application/json', readFileSync(join(DIST, 'elections/india/data/parties.json')).length]);
  assert.deepEqual([by['GET gone.json'].status, by['GET down.json'].status, by['GET down.json'].ok, by['GET edge.json'].status], [404, 503, false, 520]);
  assert.match(by['GET cut.json'].error, /^TypeError: /);
  assert.deepEqual([by['GET dot.png'].type, by['GET dot.png'].length, by['GET dot.png'].bytes], ['image/png', png.length, [...png.subarray(0, 64)].join(' ')]);
  assert.deepEqual([by['GET empty.json'].status, by['GET empty.json'].length, by['GET mistyped.json'].type], [200, 0, 'text/html; charset=utf-8']);
  assert.deepEqual([by['HEAD parties.json'].status, by['HEAD parties.json'].length], [200, 0]);
  assert.deepEqual([by['GET moved.json'].status, by['GET moved.json'].redirected, by['GET moved.json'].url], [200, true, `${data}parties.json?moved=1`]);
});

test('the plain client only reads, asks its own host and no other, follows no redirect, and says so when it cannot be started', async () => {
  const other = await serving(otherHost());
  const site = await serving(standIn(DIST, { edge: ({ path }) => (path === '/away' ? { status: 302, headers: { location: `${other.origin}/elsewhere` }, body: '' } : null) }));
  const client = await PlainClient.start({ origin: site.origin, headers: { 'user-agent': USER_AGENT, ...GATE } });
  try {
    for (const method of ['POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS']) {
      assert.deepEqual(await client.ask(method, `${site.origin}/elections/india/`), { failed: 'failed', why: `this client only reads: no ${method}` });
    }
    for (const url of [`${other.origin}/elections/india/`, site.origin.replace('http:', 'https:'), `${site.origin.replace('127.0.0.1', 'localhost')}/`]) {
      assert.deepEqual(await client.ask('GET', url), { failed: 'failed', why: `this client asks ${site.origin} and no other host` }, url);
    }
    const away = await client.ask('GET', `${site.origin}/away`);
    assert.deepEqual([away.status, away.headers.find(([k]) => k === 'location')[1]], [302, `${other.origin}/elsewhere`]);
    assert.deepEqual(site.seen.map((r) => `${r.method} ${r.path}`), ['GET /away'], 'what it refused was never sent');
    assert.deepEqual(other.seen, [], 'and the gate\'s headers went to no other host');
    assert.equal(client.asked, 9);
  } finally {
    await client.close();
  }
  assert.equal(client.ended, 'the plain client was closed');
  assert.deepEqual(await client.ask('GET', `${site.origin}/elections/india/`), { failed: 'failed', why: 'the plain client was closed' });
  // one that ends by itself says how, to whoever was waiting
  const dying = await PlainClient.start({ origin: site.origin, headers: {}, python: 'false' });
  assert.deepEqual(await dying.ask('GET', `${site.origin}/elections/india/`), { failed: 'failed', why: 'the plain client ended (exit 1)' });
  await assert.rejects(PlainClient.start({ origin: site.origin, headers: {}, python: '/no/such/python3' }), /^Error: \/no\/such\/python3 did not start \(/);
});

/*
 * A page that asks the host for more than files: the state page as served carries
 * a script that posts twice to the host, as the two scripts Cloudflare adds to a
 * page of the deployed site do (its browser-detection report, and its analytics
 * beacon).
 */
const POSTS = '<script>fetch("/cdn-cgi/rum?", { method: "POST", body: "{}" }).catch(() => {});'
  + 'fetch("/cdn-cgi/challenge-platform/h/g/jsd/oneshot/17ee31ac63b7/0.1559571894683:1798506636:PgtQlMQ0", { method: "POST", body: "x" }).catch(() => {});</script>';
const postingStatePage = () => {
  const html = readFileSync(join(DIST, 'elections/india/state/index.html'), 'utf8');
  return (path) => (path === '/elections/india/state/' ? { status: 200, type: 'text/html; charset=utf-8', body: html.replace('</body>', `${POSTS}</body>`) } : null);
};

test('a request that is not a read is withheld by the plain client, never sent, counted and printed; the browser itself sends it', async () => {
  const posted = (site) => site.seen.filter((r) => r.method !== 'GET').map((r) => `${r.method} ${r.path.split('?')[0].split('/').slice(0, 3).join('/')}`).sort();
  const site = await serving(standIn(DIST, { replace: postingStatePage() }));
  const result = await sweep({ base: site.origin, browser, states: ['IN-GA', 'IN-SK'] });
  assert.deepEqual(posted(site), [], 'no POST reached the host');
  assert.deepEqual(result.run.withheld, [{ request: 'POST /cdn-cgi/rum', count: 2 }, { request: 'POST /cdn-cgi/challenge-platform/h/g/jsd/oneshot/…', count: 2 }]);
  assert.match(report(result), /^every request to the host was asked by the plain client, none by the browser; 4 requests that were not a read were withheld and never sent: 2 POST \/cdn-cgi\/rum, 2 POST \/cdn-cgi\/challenge-platform\/h\/g\/jsd\/oneshot\/…$/m);
  assert.match(summary(result), /^- every request to the host was asked by the plain client, none by the browser; 4 requests that were not a read were withheld and never sent: 2 POST /m);
  assert.deepEqual(result.failures, []);

  const hand = await serving(standIn(DIST, { replace: postingStatePage() }));
  const direct = await sweep({ base: hand.origin, browser, direct: true, states: ['IN-GA', 'IN-SK'] });
  assert.deepEqual(posted(hand), ['POST /cdn-cgi/challenge-platform', 'POST /cdn-cgi/challenge-platform', 'POST /cdn-cgi/rum', 'POST /cdn-cgi/rum']);
  assert.deepEqual(direct.run.withheld, []);
  // what the pages show is the same either way
  assert.deepEqual(found(direct), found(result));

  // a sweep that is stopped says what it had withheld by then
  const file = '/elections/india/data/geo/ls/IN-GA.json';
  const refusing = await serving(standIn(DIST, { replace: postingStatePage(), edge: ({ path }) => (path === file ? challengePage() : null) }));
  let stopped;
  await assert.rejects(sweep({ base: refusing.origin, browser, states: GOA, timeout: 8000 }), (e) => { stopped = e; return e instanceof CannotRun; });
  assert.match(stopped.details.at(-1), /^withheld +2 requests that were not a read were withheld and never sent: 1 POST \/cdn-cgi\/rum, 1 POST \/cdn-cgi\/challenge-platform\/h\/g\/jsd\/oneshot\/…$/);
  assert.match(cannotRunSummary(refusing.origin, stopped), /^withheld +2 requests /m);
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

/*
 * Stand-ins for a refusal Cloudflare gives before the sign-in gate is asked: the
 * challenge page as the pre-prod deploy's sweep was given it from a GitHub runner
 * (run 52424127376: 403, `cf-mitigated: challenge`, "Just a moment..."), and the
 * other shapes Cloudflare documents.
 */
const RAY = '8f00aa11bb22cc33';
const challengePage = (more = '') => ({
  status: 403,
  headers: { server: 'cloudflare', 'cf-ray': `${RAY}-IAD`, 'cf-mitigated': 'challenge' },
  body: '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title><style>body{margin:0}</style></head>'
    + `<body><script>window._cf_chl_opt={cRay:'${RAY}'};</script><noscript>Enable JavaScript and cookies to continue</noscript>${more}</body></html>`,
});
const gated = async () => {
  const login = await serving(otherHost());
  return { login, gate: { headers: GATE, login: `${login.origin}/cdn-cgi/access/login` } };
};
const ANSWERED_CHALLENGE = new RegExp(`^answered +403; server: cloudflare; cf-ray: ${RAY}-IAD; cf-mitigated: challenge; content-type: text/html; charset=UTF-8; x-site-shell: \\(none\\); cf-access-\\*: \\(none\\)$`, 'm');

for (const { how: mode, direct } of MODES) {
  const asker = direct ? 'the browser itself' : 'the plain client';

  test(`behind the gate, with the token: the sweep runs, and every request to the host carries it (${mode})`, async () => {
    const { login, gate } = await gated();
    const site = await serving(standIn(DIST, { gate }));
    const result = await sweep({ base: site.origin, browser, direct, gate: accessHeaders(TOKEN), states: GOA });
    assert.deepEqual(result.failures, []);
    assert.deepEqual([result.totals.links, result.totals.opened], [2, 2]);
    assert.ok(site.seen.length > 20);
    assert.ok(site.seen.every((r) => r.headers['cf-access-client-id'] === 'id.access' && r.headers['cf-access-client-secret'] === 'the-secret'));
    assert.deepEqual(login.seen, [], 'nothing was sent to the sign-in page');
    // through the plain client the browser is never given the token: nothing of a browser's reached the host at all
    assert.equal(site.seen.some((r) => r.headers['sec-fetch-mode']), direct);
  });

  test(`behind the gate, without the token: the sweep stops and says the gate refused it (${mode})`, async () => {
    const { gate } = await gated();
    const site = await serving(standIn(DIST, { gate }));
    await assert.rejects(sweep({ base: site.origin, browser, direct, states: GOA }),
      (e) => e instanceof CannotRun && /the sign-in gate did not let the request through/.test(e.message));
  });

  test(`a wrong token is redirected to the sign-in page, and never arrives there (${mode})`, async () => {
    const { login, gate } = await gated();
    const site = await serving(standIn(DIST, { gate }));
    const wrong = accessHeaders({ CF_ACCESS_CLIENT_ID: 'id.access', CF_ACCESS_CLIENT_SECRET: 'not-the-secret' });
    await assert.rejects(sweep({ base: site.origin, browser, direct, gate: wrong, states: GOA }), CannotRun);
    assert.ok(login.seen.length > 0, 'the browser followed the redirect to the sign-in page');
    for (const r of login.seen) {
      assert.equal(r.headers['cf-access-client-id'], undefined, 'the token\'s id reached another host');
      assert.equal(r.headers['cf-access-client-secret'], undefined, 'the token\'s secret reached another host');
    }
  });

  /* ── a host that refuses: Cloudflare in front of the gate ───────────── */

  test(`a page answered 403 stops the sweep, which prints the request and the answer, and no value of the token (${mode})`, async () => {
    const { login, gate } = await gated();
    // the page says more than 300 characters, and repeats the secret and the visitor's address back
    const more = `<p>Ray ID: ${RAY}</p><p>Your IP address: 20.42.11.5 or 2603:1030:20e:3::2a2</p><p>You sent the-secret.</p><p>${'Why have I been blocked? '.repeat(20)}</p>`;
    const site = await serving(standIn(DIST, { gate, edge: ({ path }) => (path === '/elections/india/state/?s=IN-GA' ? challengePage(more) : null) }));
    let stopped;
    await assert.rejects(sweep({ base: site.origin, browser, direct, gate: accessHeaders(TOKEN), states: GOA, concurrency: 1 }), (e) => { stopped = e; return e instanceof CannotRun; });
    assert.equal(stopped.message, `${site.origin}/elections/india/state/?s=IN-GA answered 403: the host refused this client or its service token`);
    const lines = stopped.details;
    const text = lines.join('\n');
    assert.match(text, /^the request +GET \/elections\/india\/state\/\?s=IN-GA: the page's own address$/m);
    assert.match(text, new RegExp(`^sent with +user-agent "election-atlas-sweep/1"; the service token's two headers; asked by ${asker}$`, 'm'));
    assert.match(text, ANSWERED_CHALLENGE);
    const body = text.match(/^body +"(.*)" \(the first 300 of (\d+) characters\)$/m);
    assert.ok(body, text);
    assert.equal(body[1].length, 300);
    assert.ok(Number(body[2]) > 300);
    assert.match(body[1], /^Just a moment\.\.\. Enable JavaScript and cookies to continue Ray ID: 8f00aa11bb22cc33 Your IP address: \(an IP address\) or \(an IP address\) You sent \*\*\*\. Why have I been blocked\? /);
    // a sweep the plain client asked for says what it withheld, also when it is stopped
    assert.deepEqual(lines.slice(4), direct ? [] : ['withheld       0 requests that were not a read were withheld and never sent']);
    // the refusal names no icon, so Chrome may ask for the default one before the page is closed: that is the browser's, not the sweep's
    assert.deepEqual(site.seen.map((r) => r.path).filter((path) => path !== '/favicon.ico'), ['/elections/india/state/?s=IN-GA'],
      'the refused page is not asked for again, and no other page or file of the atlas is asked');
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

  test(`a file answered with a Cloudflare challenge stops the sweep too, and its page is not opened again to see whether it passes (${mode})`, async () => {
    const { gate } = await gated();
    const file = '/elections/india/data/parties.json';
    const site = await serving(standIn(DIST, { gate, edge: ({ path }) => (path === file ? challengePage() : null) }));
    let stopped;
    await assert.rejects(sweep({ base: site.origin, browser, direct, gate: accessHeaders(TOKEN), states: GOA, concurrency: 1, timeout: 8000 }), (e) => { stopped = e; return e instanceof CannotRun; });
    assert.equal(stopped.message, `${site.origin}${file} answered 403 with a Cloudflare challenge: the host challenged this client instead of answering it`);
    const text = stopped.details.join('\n');
    assert.match(text, /^the request +GET \/elections\/india\/data\/parties\.json: a file a page asked for$/m);
    assert.match(text, new RegExp(`^sent with +user-agent "election-atlas-sweep/1"; the service token's two headers; asked by ${asker}$`, 'm'));
    assert.match(text, ANSWERED_CHALLENGE);
    assert.match(text, /^body +"Just a moment\.\.\. Enable JavaScript and cookies to continue"$/m);
    assert.equal(stopped.details.length, direct ? 4 : 5);
    assert.equal(site.seen.filter((r) => r.path === '/elections/india/state/?s=IN-GA').length, 1, 'the page is opened once');
    assert.equal(site.seen.filter((r) => r.path === file).length, 1, 'and the challenged file asked for once');
    assert.doesNotMatch(cannotRunText('sweep', stopped), /the-secret|id\.access/);
  });

  test(`a file a page asks for that is answered 403 with no challenge is a failure of that page, and does not stop the sweep (${mode})`, async () => {
    const file = '/elections/india/data/parties.json';
    const site = await serving(standIn(DIST, { edge: ({ path }) => (path === file ? { status: 403, body: 'error code: 1010' } : null) }));
    const result = await sweep({ base: site.origin, browser, direct, states: GOA, timeout: 8000 });
    assert.ok(result.failures.some((f) => f.includes(`request failed: 403 ${file}`)), result.failures.join('\n'));
  });
}

test('an edge that refuses Chrome\'s headless user agent lets the browser through when it asks the host itself: it names itself', async () => {
  assert.match(await browser.userAgent(), /HeadlessChrome\//, 'what the browser would say of itself, and the stand-in refuses');
  const { gate } = await gated();
  const site = await serving(standIn(DIST, { gate, edge: ({ headers }) => (/HeadlessChrome/.test(headers['user-agent'] ?? '') ? challengePage() : null) }));
  const result = await sweep({ base: site.origin, browser, direct: true, gate: accessHeaders(TOKEN), states: GOA });
  assert.deepEqual(result.failures, []);
  assert.deepEqual([result.totals.links, result.totals.opened], [2, 2]);
  assert.ok(site.seen.length > 20);
  assert.ok(site.seen.every((r) => r.headers['user-agent'] === USER_AGENT));
});

/*
 * What stopped the pre-prod deploy's sweep on a GitHub runner, as far as it is
 * known: an edge that answers a browser's requests with its challenge and a plain
 * client's with the page. Here the stand-in tells them apart by a header only a
 * browser sends.
 */
test('an edge that challenges a browser and answers a plain client: the sweep runs through the plain client, and stops when the browser asks the host itself', async () => {
  const { gate } = await gated();
  const edge = ({ headers }) => (headers['sec-fetch-mode'] ? challengePage() : null);
  const site = await serving(standIn(DIST, { gate, edge }));
  const result = await sweep({ base: site.origin, browser, gate: accessHeaders(TOKEN), states: GOA });
  assert.deepEqual(result.failures, []);
  assert.deepEqual([result.totals.links, result.totals.opened], [2, 2]);

  const hand = await serving(standIn(DIST, { gate, edge }));
  await assert.rejects(sweep({ base: hand.origin, browser, direct: true, gate: accessHeaders(TOKEN), states: GOA }),
    (e) => e instanceof CannotRun && / answered 403: the host refused this client or its service token$/.test(e.message)
      && /asked by the browser itself$/m.test(e.details.join('\n')) && /cf-mitigated: challenge/.test(e.details.join('\n')));
});

test('an answer is printed with the names of the gate\'s headers and not their values, a redirect without its query, and the text of its body', () => {
  const refused = answerLines({ status: 401, headers: { 'cf-access-domain': 'preprod.example.com', 'cf-access-aud': 'abc' }, body: '<p>a &amp; b&nbsp;&lt;c&gt;</p><!-- x --><script>var s = "<p>no</p>";</script>\n<style>p{}</style> d' });
  assert.match(refused[0], /; cf-access-\*: cf-access-aud, cf-access-domain \(set\)$/);
  assert.doesNotMatch(refused.join('\n'), /preprod\.example\.com|abc/);
  assert.match(refused[1], /^body +"a & b <c> d"$/);
  const redirect = answerLines({ status: 302, headers: { location: 'https://team.cloudflareaccess.com/cdn-cgi/access/login/h?kid=abc&meta=eyJ0eXAi' }, body: '' });
  assert.match(redirect[0], /^answered +302; location: https:\/\/team\.cloudflareaccess\.com\/cdn-cgi\/access\/login\/h; /);
  assert.match(answerLines({ status: 0, headers: {}, body: 'fetch failed' }).join('\n'), /^answered +no answer: fetch failed$/);
});

test('a connection the host closes with no answer is named closed, and one it resets is named reset', async () => {
  for (const [name, hangUp] of [['closed', (socket) => socket.end()], ['reset', (socket) => socket.resetAndDestroy()]]) {
    let requests = 0;
    const server = createServer((socket) => {
      socket.on('error', () => {});
      // the request is read whole first, so that ending the connection is a clean close
      let request = '';
      socket.on('data', (data) => {
        request += data;
        if (request.endsWith('\r\n\r\n')) { requests++; hangUp(socket); }
      });
    });
    await new Promise((listening) => { server.listen(0, '127.0.0.1', listening); });
    const origin = `http://127.0.0.1:${server.address().port}`;
    const client = await PlainClient.start({ origin, headers: { 'user-agent': USER_AGENT } });
    try {
      assert.equal((await client.ask('GET', `${origin}/`)).failed, name);
      assert.equal(requests, 1, 'asked once');
    } finally {
      await client.close();
      await new Promise((closed) => { server.close(closed); });
    }
  }
});

/* ── nothing is sent once the sweep has stopped ───────────────────────── */

const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

test('a plain client closed on an answer sends nothing more: what waited its turn is answered as failed, at once, and never reaches the host', async () => {
  // the first address is challenged at once, and every other answer is held back
  const site = await serving(standIn(DIST, {
    edge: ({ path }) => (path === '/0' ? challengePage() : null),
    replace: () => ({ status: 200, body: '{}', after: 1500 }),
  }));
  const client = await PlainClient.start({ origin: site.origin, headers: { 'user-agent': USER_AGENT, ...GATE } });
  const answers = Array.from({ length: 40 }, (_, i) => client.ask('GET', `${site.origin}/${i}`));
  assert.equal((await answers[0]).status, 403);
  const from = Date.now();
  const closed = client.close();
  const rest = await Promise.all(answers.slice(1));
  await closed;
  assert.ok(Date.now() - from < 1000, 'it does not wait for the answers held back');
  assert.ok(rest.every((a) => a.failed === 'failed' && a.why === 'the plain client was closed'));
  await wait(2000);
  assert.ok(site.seen.length <= AT_ONCE, `${site.seen.length} requests reached the host, of which at most ${AT_ONCE} were on the way`);
  assert.equal(site.seen.filter((r) => r.path === '/0').length, 1);
});

test('what a page asked and had not been sent is called off with the page, and the next page\'s requests take the slots', async () => {
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === '/blank' ? { status: 200, type: 'text/html; charset=utf-8', body: '<!doctype html><title>blank</title>' } : { status: 200, body: '{}', after: path.startsWith('/held') ? 1000 : 0 }),
  }));
  const client = await PlainClient.start({ origin: site.origin, headers: { 'user-agent': USER_AGENT } });
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    const letGo = await prepare(page, { origin: site.origin, through: { client } });
    await page.goto(`${site.origin}/blank`, { waitUntil: 'load' });
    await page.evaluate((n) => { for (let i = 0; i < n; i++) fetch(`/held/${i}`).catch(() => {}); }, 40);
    const held = () => site.seen.filter((r) => r.path.startsWith('/held')).length;
    while (held() < AT_ONCE) await wait(10);
    await letGo();
    await page.close();
    const answer = await client.ask('GET', `${site.origin}/next`);
    assert.equal(answer.status, 200);
    await wait(1500);
    assert.equal(held(), AT_ONCE, 'only what was already on the way when the page was closed');
  } finally {
    await context.close();
    await client.close();
  }
});

test('a page closed while a file is on the way: the browser asks the host for none of it itself, and it is counted when it is answered', async () => {
  // The sweep closes no page that is ready with a request unanswered. A page that did not get ready, or one open when the sweep is
  // stopped, is still closed that way: here South Goa's page, closed by hand once it is drawn, its party's symbol held back.
  const held = `${SYMBOLS}INC.png`;
  const site = await serving(standIn(DIST, {
    replace: (path) => (path === held ? { status: 200, type: 'image/png', body: readFileSync(join(DIST, path)), after: 800 } : null),
  }));
  const client = await PlainClient.start({ origin: site.origin, headers: { 'user-agent': USER_AGENT } });
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    let closed = false;
    const counted = [];
    const letGo = await prepare(page, {
      origin: site.origin,
      through: { client, answered: ({ url }, answer) => { if (!answer.failed) counted.push({ path: url.slice(site.origin.length), status: answer.status, closed }); } },
    });
    await page.goto(`${site.origin}/elections/india/mp/?s=IN-GA&c=southgoa`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('.page[data-loaded="seat"]');
    while (!site.seen.some((r) => r.path === held)) await wait(10);
    await letGo();
    await page.close();
    closed = true;
    await client.idle();
    // long enough for a request Chrome sent itself when the page closed to arrive
    await wait(300);
    assert.equal(site.seen.filter((r) => r.path === held).length, 1, 'the file was asked for once');
    assert.deepEqual(site.seen.filter((r) => headerNames(r) !== PLAIN_HEADERS).map((r) => r.path), [], 'every request was the plain client\'s');
    assert.deepEqual(counted.at(-1), { path: held, status: 200, closed: true }, 'its answer came after the page was closed');
    assert.equal(counted.length, site.seen.length, 'and every answer of the host was counted');
  } finally {
    await context.close();
    await client.close();
  }
});

for (const { how, refuses, says } of [
  { how: 'a file is challenged', refuses: (path) => !path.includes('/state/?'), says: / answered 403 with a Cloudflare challenge: / },
  { how: 'a page\'s own address is challenged', refuses: (path) => path === '/elections/india/state/?s=IN-GA', says: / answered 403: the host refused this client or its service token$/ },
]) {
  test(`once ${how} the sweep asks the host for nothing more, with four pages open`, async () => {
    const { gate } = await gated();
    let refused = null;
    const site = await serving(standIn(DIST, {
      gate,
      // the first address of its kind is challenged, that one and no other
      edge: ({ path }) => {
        if (!refused && refuses(path)) refused = path;
        return path === refused ? challengePage() : null;
      },
      // every file is held back, so the pages' other requests wait their turn when the challenge comes
      replace: (path) => (path === '/elections/india/state/' ? null : { status: 200, type: 'text/plain', body: '', after: 2500 }),
    }));
    await assert.rejects(sweep({ base: site.origin, browser, gate: accessHeaders(TOKEN), states: ['IN-GA', 'IN-DL', 'IN-PB', 'IN-WB'], timeout: 4000 }),
      (e) => e instanceof CannotRun && says.test(e.message));
    await wait(500);
    const pages = site.seen.filter((r) => r.path.includes('/state/?')).map((r) => r.path);
    const files = site.seen.filter((r) => !r.path.includes('/state/?')).map((r) => r.path);
    assert.equal(new Set(pages).size, pages.length, 'no page is opened again');
    assert.ok(files.length <= AT_ONCE, `${files.length} files were asked for, of which at most ${AT_ONCE} were on the way`);
  });
}

/* ── the gate probe ───────────────────────────────────────────────────── */

const FIRST = '/elections/india/state/?s=IN-AP';

test('the gate probe: with no token, a client the gate redirects has reached it, and the sign-in page is never asked', async () => {
  const { login, gate } = await gated();
  const site = await serving(standIn(DIST, { gate }));
  const result = await probe({ base: site.origin });
  assert.deepEqual([result.url, result.agent, result.verdict, result.found, result.again], [site.origin + FIRST, USER_AGENT, 'gate', 'gate', null]);
  // asked once, as the sweep's plain client asks, with no token to send
  assert.deepEqual(site.seen.map((r) => [r.method, r.path, r.headers['user-agent'], Object.keys(r.headers).sort().join(',')]), [['GET', FIRST, USER_AGENT, PLAIN_HEADERS]]);
  assert.deepEqual(login.seen, [], 'the redirect is read, not followed');
  const printed = probeReport(result);
  assert.match(printed, new RegExp(`^gate probe: ${site.origin}${FIRST.replace(/[?]/g, '\\?')}, asked with no service token$`, 'm'));
  assert.match(printed, /^the sweep's plain client \(Python's urllib\) \(user-agent "election-atlas-sweep\/1"\)\n {2}verdict +reached the sign-in gate, which asked for a sign-in\n {2}answered +302; location: http:\/\/127\.0\.0\.1:\d+\/cdn-cgi\/access\/login; /m);
  assert.doesNotMatch(printed, /^ {2}body /m);
  assert.match(printed, /^The sweep's plain client reached the sign-in gate from here: /m);
  assert.match(probeSummary(result), /^### Sign-in gate probe\n\n`http[^`]+`, asked with no service token: The sweep's plain client reached[^\n]+\n\n```text\nthe sweep's plain client /);
});

test('the gate probe: refused before the gate, and the answer it was given', async () => {
  const { gate } = await gated();
  const site = await serving(standIn(DIST, { gate, edge: () => challengePage() }));
  const result = await probe({ base: site.origin });
  assert.deepEqual([result.verdict, result.found], ['refused', 'refused']);
  const printed = probeReport(result);
  assert.match(printed, /^the sweep's plain client \(Python's urllib\) \(user-agent "election-atlas-sweep\/1"\)\n {2}verdict +refused before the sign-in gate\n {2}answered +403; server: cloudflare; /m);
  assert.match(printed, /^ {2}body +"Just a moment\.\.\. Enable JavaScript and cookies to continue"$/m);
  assert.match(printed, /^The sweep's plain client was refused before the sign-in gate from here, asked with no token\. /m);
});

test('the gate probe: asked many more times, it counts the answers and prints the first that did not reach the gate', async () => {
  const { login, gate } = await gated();
  const through = await serving(standIn(DIST, { gate }));
  const all = await probe({ base: through.origin, more: 40 });
  assert.deepEqual([all.again.asked, all.again.verdicts, all.again.first, all.found], [40, { gate: 40 }, null, 'gate']);
  assert.equal(through.seen.length, 41);
  assert.ok(through.seen.every((r) => r.path === FIRST && Object.keys(r.headers).sort().join(',') === PLAIN_HEADERS), 'the further requests are the same, with no token');
  assert.deepEqual(login.seen, []);
  assert.match(probeReport(all), /^the sweep's plain client, asked 40 more times, at most 8 at a time, in \d+\.\d s\n {2}verdicts +40 reached the sign-in gate, which asked for a sign-in\n\nThe sweep's plain client reached the sign-in gate from here: /m);

  // an edge that lets the first ten requests through and challenges the rest
  let requests = 0;
  const tiring = await serving(standIn(DIST, { gate, edge: () => (++requests > 10 ? challengePage() : null) }));
  const some = await probe({ base: tiring.origin, more: 40 });
  assert.deepEqual([some.verdict, some.again.verdicts, some.found], ['gate', { gate: 9, refused: 31 }, 'refused']);
  const printed = probeReport(some);
  assert.match(printed, /^ {2}verdicts +9 reached the sign-in gate, which asked for a sign-in; 31 refused before the sign-in gate\n {2}the first that did not reach the gate:\n {2}answered +403; server: cloudflare; [^\n]*cf-mitigated: challenge; [^\n]+\n {2}body +"Just a moment\.\.\. Enable JavaScript and cookies to continue"\n\nThe sweep's plain client was refused before the sign-in gate from here/m);
  assert.match(probeSummary(some), /^the sweep's plain client, asked 40 more times, /m);
});

test('the gate probe: answered with no gate at all, or not answered', async () => {
  const open = await probe({ base: (await serving(standIn(DIST))).origin });
  assert.deepEqual([open.verdict, open.found], ['open', 'open']);
  assert.match(probeReport(open), /^No sign-in was asked of the sweep's plain client: /m);

  const none = await probe({ base: 'http://127.0.0.1:9', timeout: 5000 });
  assert.deepEqual([none.verdict, none.found], ['unclear', 'unclear']);
  assert.match(probeReport(none), /^No readable result: /m);
});

test('the gate probe: what an answer to a request with no token means, and its arguments', () => {
  assert.equal(passage({ status: 302, headers: { location: 'https://team.cloudflareaccess.com/cdn-cgi/access/login/h?kid=1' } }), 'gate');
  assert.equal(passage({ status: 401, headers: { 'cf-access-domain': 'h' } }), 'gate');
  assert.equal(passage({ status: 403, headers: { 'cf-mitigated': 'challenge' } }), 'refused');
  assert.equal(passage({ status: 200, headers: { 'cf-mitigated': 'challenge' } }), 'refused');
  assert.equal(passage({ status: 403, headers: {}, body: 'error code: 1010' }), 'refused');
  assert.equal(passage({ status: 403, headers: {} }), 'refused');
  for (const status of [200, 403, 500]) assert.equal(passage({ status, headers: { 'x-site-shell': 'abc' } }), 'open', 'the Worker is behind the gate');
  assert.equal(passage({ status: 200, headers: {} }), 'open');
  assert.equal(passage({ status: 503, headers: {} }), 'unclear');
  assert.equal(passage({ status: 0, headers: {}, body: 'fetch failed' }), 'unclear');
  assert.deepEqual(probeArgs(['https://preprod.example.com', '--summary', '/tmp/summary.md']), { base: 'https://preprod.example.com', summary: '/tmp/summary.md', more: 0 });
  assert.deepEqual(probeArgs(['https://preprod.example.com', '--more', '1000']), { base: 'https://preprod.example.com', summary: null, more: 1000 });
  for (const bad of [[], ['preprod.example.com'], ['https://a', 'https://b'], ['https://a', '--summary'], ['https://a', '--more'], ['https://a', '--more', 'many'], ['https://a', '--expect', 'states=36']]) {
    assert.throws(() => probeArgs(bad), CannotRun, JSON.stringify(bad));
  }
});

/* ── the command line ─────────────────────────────────────────────────── */

test('arguments: one base URL, the totals to expect, and the states to keep to', () => {
  assert.deepEqual(parseArgs(['https://preprod.example.com', '--expect', 'named=542,fund=82', '--expect', 'assembly=256', '--states', 'in-wb, IN-PB', '--out', 'sweep.json', '--concurrency', '2']),
    { base: 'https://preprod.example.com', out: 'sweep.json', summary: null, expect: { named: 542, fund: 82, assembly: 256 }, states: ['IN-WB', 'IN-PB'], concurrency: 2, direct: false });
  assert.deepEqual(parseArgs(['http://127.0.0.1:8788']), { base: 'http://127.0.0.1:8788', out: null, summary: null, expect: {}, states: null, concurrency: 4, direct: false });
  // by hand, the browser asking the host itself
  assert.deepEqual(parseArgs(['https://akshayprabhakant.com', '--direct', '--states', 'IN-GA']),
    { base: 'https://akshayprabhakant.com', out: null, summary: null, expect: {}, states: ['IN-GA'], concurrency: 4, direct: true });
  // what a deploy asks for: every state page, every seat's link and every seat's page, and the counts in the job summary
  assert.deepEqual(parseArgs(['https://preprod.example.com', '--expect', 'states=36,links=543,opened=543', '--summary', '/tmp/summary.md']),
    { base: 'https://preprod.example.com', out: null, summary: '/tmp/summary.md', expect: { states: 36, links: 543, opened: 543 }, states: null, concurrency: 4, direct: false });
  for (const bad of [[], ['preprod.example.com'], ['ftp://x'], ['https://a', 'https://b'], ['https://a', '--expect', 'seats=543'], ['https://a', '--expect', 'fund=many'],
    ['https://a', '--concurrency', '0'], ['https://a', '--out'], ['https://a', '--summary'], ['https://a', '--yes']]) {
    assert.throws(() => parseArgs(bad), CannotRun, JSON.stringify(bad));
  }
});

test('a state the maps do not have cannot be swept', async () => {
  await assert.rejects(sweep({ base: 'http://127.0.0.1:9', browser, states: ['IN-XX'] }), /no such state in data\/regions.json: IN-XX/);
});
