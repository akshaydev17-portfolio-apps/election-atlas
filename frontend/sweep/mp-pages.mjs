#!/usr/bin/env node
// Sweep every state page and every MP page of a deployed atlas, in a real browser.
//
//   npm --prefix frontend run sweep -- https://preprod.akshayprabhakant.com --out sweep.json
//   npm --prefix frontend run sweep -- https://akshayprabhakant.com --expect named=542,fund=82,record=2,assembly=256,news=0
//   npm --prefix frontend run sweep -- http://127.0.0.1:8788 --states IN-WB,IN-PB
//
//   <base>             the deployment's origin; the atlas is read at <base>/elections/india/
//   --out <file>       write the full result as JSON (a relative path is taken from
//                      the directory the command was typed in)
//   --expect a=n,...   totals the sweep must find, any of: named, fund, record, assembly, news
//   --states a,b       sweep these states only (totals and --expect then cover them alone)
//   --concurrency <n>  pages open at once (default 4)
//   CHROME_PATH        a Chrome or Chromium binary (default: the usual install paths)
//   CF_ACCESS_CLIENT_ID, CF_ACCESS_CLIENT_SECRET
//                      the Access service token "preprod-checks", for the pre-prod host
//
// What it does, in order:
//
//  1. The seats to expect come from this checkout's Lok Sabha maps (data/regions.json
//     and data/geo/ls/{state}.json: 36 states and territories, 543 seats), never from
//     the deployment under test.
//  2. Each state page is opened and its Lok Sabha map's links are read. The links must
//     be exactly that state's seats: one per seat, none missing, none extra.
//  3. Each link is opened at the address the state page gives it. The page must draw
//     that seat (it says which seat it drew, by the map's id) and fetch nothing of the
//     atlas's that fails. What each section shows is recorded, one record per seat, in
//     the shape of the hand-run sweep of 2026-12-28: S, c, uid, name, ready, head,
//     hero, fund, rec, ac, news, mlaLinks, len; and beside those what the record's
//     text amounts to: named, hasFund, hasRec, hasNews.
//  4. For each state one address that names no seat is opened (and, for West Bengal,
//     ?c=krishnagar, which the map spells Krishnanagar). The page must say there is no
//     such seat in that state, list the state's seats as the same links the state page
//     gives, and draw no member and no other section.
//
// It prints one row per state and the totals, then every failure. It exits 0 when
// there is none, 1 when there is any, and 2 when it could not run (bad arguments, no
// browser, or the sign-in gate refused it).
//
// The pre-prod host is behind one Cloudflare Access app. With both token values set,
// every request the browser makes to the base URL's own origin carries them as the
// CF-Access-Client-Id and CF-Access-Client-Secret headers, as backend/smoke.py sends
// them. They are set per request and taken off any request to another origin, a
// redirect's next hop included, so they cannot leave the host. Without them a gated
// host redirects to its sign-in page, which the sweep reports as such and stops on.
// It only reads pages: no form, no click that changes anything, no POST.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

export const ATLAS = '/elections/india/';
const DATA_DIR = fileURLToPath(new URL('../../data/', import.meta.url));
const ACCESS_HEADERS = { CF_ACCESS_CLIENT_ID: 'cf-access-client-id', CF_ACCESS_CLIENT_SECRET: 'cf-access-client-secret' };
const CHROME_PATHS = ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'];
const TOTALS = ['named', 'fund', 'record', 'assembly', 'news'];
// An address no seat is called, in any state.
export const NO_SUCH_SEAT = 'zz-no-such-seat';
// The owner's own example of a name the map spells another way (Krishnanagar).
const NAMED_PROBES = [{ S: 'IN-WB', c: 'krishnagar' }];
const CLIP = 90;

/** Thrown when the sweep cannot be run at all: bad arguments, no browser, the gate. */
export class CannotRun extends Error {}

/** The service token's two headers, or {} unless both values are set. */
export function accessHeaders(env) {
  const values = Object.fromEntries(Object.entries(ACCESS_HEADERS).map(([name, header]) => [header, (env[name] ?? '').trim()]));
  return Object.values(values).every(Boolean) ? values : {};
}

/** `headers` as a request to `url` may carry them: the gate's headers on the base origin, and nowhere else. */
export function headersFor(url, headers, origin, gate) {
  const out = Object.fromEntries(Object.entries(headers).filter(([k]) => !Object.values(ACCESS_HEADERS).includes(k.toLowerCase())));
  let same = false;
  try { same = new URL(url).origin === origin; } catch { /* not a URL the gate could be meant for */ }
  return same ? { ...out, ...gate } : out;
}

/** Every state and its Lok Sabha seats, from the committed maps: [{ S, state, seats: [{ uid, code, name }] }]. */
export function expectedStates(dataDir = DATA_DIR) {
  const read = (rel) => JSON.parse(readFileSync(`${dataDir}/${rel}`, 'utf8'));
  return read('regions.json').regions.map((r) => ({
    S: r.code,
    state: r.name,
    seats: read(`geo/ls/${r.code}.json`).objects.pcs.geometries.map((g) => ({
      uid: g.properties.unique_id, code: String(g.properties.ls_seat_code), name: g.properties.ls_seat_name,
    })),
  }));
}

/* ── what a page shows, read inside the page ──────────────────────────── */

/* The state page's Lok Sabha map: its shapes, and the links drawn around them. */
const readStatePage = () => ({
  shapes: document.querySelectorAll('#map-pc path.pc').length,
  links: [...document.querySelectorAll('#map-pc a[href]')].map((a) => ({
    code: a.getAttribute('data-key'),
    label: a.getAttribute('aria-label'),
    href: new URL(a.getAttribute('href'), location.href).href,
  })),
});

/* The MP page, section by section. */
const readSeatPage = (clip) => {
  const root = document.querySelector('.page');
  const el = (sel) => document.querySelector(sel);
  const flat = (node) => (node?.innerText ?? '').replace(/\s+/g, ' ').trim();
  const rows = (node) => (node?.innerText ?? '').split('\n').map((s) => s.trim()).filter(Boolean);
  const profile = rows(el('#p-src'));
  const hero = rows(el('.hero')).filter((r) => !profile.includes(r));
  const news = [...document.querySelectorAll('.page section.block')].find((s) => /in the news/i.test(s.querySelector('h3')?.textContent ?? ''));
  return {
    loaded: root?.getAttribute('data-loaded') ?? null,
    seat: root?.getAttribute('data-seat') ?? null,
    title: flat(el('#p-const')),
    head: [flat(el('#p-const')), flat(el('#p-sub')), ...hero, ...profile].filter(Boolean).join(' | '),
    hero: hero.join(' | '),
    fund: flat(el('#mplads-body')).slice(0, clip),
    rec: flat(el('#ls-body')).slice(0, clip),
    ac: flat(el('#ac-cross')).slice(0, clip),
    news: flat(news?.querySelector('h3')?.nextElementSibling).slice(0, clip),
    mlaLinks: document.querySelectorAll('#ac-cross a').length,
    len: document.body.innerText.length,
    named: !!el('#p-face')?.firstElementChild,
    hasFund: document.querySelectorAll('#fund .fstep').length > 0,
    hasRec: document.querySelectorAll('#ls-stats .ls-stat').length > 0,
    hasNews: !!news && !news.querySelector('.void'),
    // the page for an address that names no seat
    message: flat(el('#no-seat')),
    seatLinks: [...document.querySelectorAll('#seat-links a[href]')].map((a) => new URL(a.getAttribute('href'), location.href).href),
    sections: document.querySelectorAll('.page section.block').length,
    hasHero: !!el('.hero'),
  };
};

/* ── the browser ──────────────────────────────────────────────────────── */

/**
 * Open `url`, wait for `ready` (a selector), and return `read()` run in the page
 * with what went wrong on the way. One more try when the page did not get ready.
 */
async function visit(run, url, ready, read, arg) {
  let last;
  for (let attempt = 0; attempt < 2; attempt++) {
    const page = await run.context.newPage();
    const failed = [];
    try {
      await page.setViewport({ width: 1440, height: 900 });
      if (Object.keys(run.gate).length) {
        await page.setRequestInterception(true);
        page.on('request', (req) => {
          req.continue({ headers: headersFor(req.url(), req.headers(), run.origin, run.gate) }).catch(() => {});
        });
      }
      page.on('response', (r) => {
        if (r.status() >= 400 && r.url().startsWith(run.origin + ATLAS)) failed.push(`${r.status()} ${r.url().slice(run.origin.length)}`);
      });
      const res = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: run.timeout });
      const landed = new URL(page.url());
      if (landed.origin !== run.origin) {
        throw new CannotRun(`${url} was redirected to ${landed.origin}: the sign-in gate did not let the request through `
          + '(the service token is not set, is wrong, or is not admitted by the app\'s Service Auth policy)');
      }
      if (res && [401, 403].includes(res.status())) {
        throw new CannotRun(`${url} answered ${res.status()}: the host refused this client or its service token`);
      }
      const isReady = await page.waitForSelector(ready, { timeout: run.timeout }).then(() => true, () => false);
      last = { ready: isReady, status: res?.status() ?? 0, failed, ...(await page.evaluate(read, arg)) };
      if (isReady) return last;
    } catch (e) {
      if (e instanceof CannotRun) throw e;
      last = { ready: false, status: 0, failed, error: String(e?.message ?? e).split('\n')[0] };
    } finally {
      await page.close().catch(() => {});
    }
  }
  return last;
}

/** Run `task` over `items`, `n` at a time, keeping their order. The first error stops the rest. */
async function pool(items, n, task) {
  const out = new Array(items.length);
  let next = 0, stop = null;
  await Promise.all(Array.from({ length: Math.max(1, Math.min(n, items.length)) }, async () => {
    while (!stop && next < items.length) {
      const i = next++;
      try { out[i] = await task(items[i], i); } catch (e) { stop = e; }
    }
  }));
  if (stop) throw stop;
  return out;
}

/* ── the sweep ────────────────────────────────────────────────────────── */

/**
 * Sweep the atlas at `base`. Returns { base, at, states, seats, unknown, totals,
 * failures }; throws CannotRun when the gate refuses the browser.
 */
export async function sweep({ base, browser, gate = {}, states = null, concurrency = 4, timeout = 30000, dataDir = DATA_DIR, log = () => {} }) {
  const origin = new URL(base).origin;
  const pageURL = (page, params) => `${origin}${ATLAS}${page}/?${new URLSearchParams(params)}`;
  const failures = [];
  const fail = (where, what) => failures.push(`${where}: ${what}`);

  let expected = expectedStates(dataDir);
  if (states) {
    const unknown = states.filter((s) => !expected.some((e) => e.S === s));
    if (unknown.length) throw new CannotRun(`no such state in data/regions.json: ${unknown.join(', ')}`);
    expected = expected.filter((e) => states.includes(e.S));
  }

  const context = await browser.createBrowserContext();
  const run = { origin, context, gate, timeout };
  try {
    // 2. the state pages, and the seat links each gives
    log(`state pages: ${expected.length}`);
    const statePages = await pool(expected, concurrency, async (e) => {
      const seen = await visit(run, pageURL('state', { s: e.S }), '#map-pc path.pc', readStatePage);
      const links = seen.links ?? [];
      const byCode = new Map(links.map((l) => [l.code, l]));
      const missing = e.seats.filter((s) => !byCode.has(s.code)).map((s) => s.name);
      const extra = links.filter((l) => !e.seats.some((s) => s.code === l.code)).map((l) => l.label ?? l.href);
      const where = `state ${e.S}`;
      if (!seen.ready) fail(where, `the Lok Sabha map did not draw${seen.error ? ` (${seen.error})` : ''}`);
      if (links.length !== byCode.size) fail(where, `${links.length - byCode.size} seat linked more than once`);
      if (missing.length) fail(where, `${missing.length} of ${e.seats.length} seats not linked: ${missing.slice(0, 5).join(', ')}${missing.length > 5 ? ', …' : ''}`);
      if (extra.length) fail(where, `${extra.length} links that are no seat of the map: ${extra.slice(0, 5).join(', ')}`);
      for (const f of seen.failed ?? []) fail(where, `request failed: ${f}`);
      return { S: e.S, state: e.state, ready: seen.ready, seats: e.seats.length, shapes: seen.shapes ?? 0, links: links.length, byCode };
    });

    // 3. every link, opened at the address the state page gives it
    const linked = expected.flatMap((e, i) => e.seats.flatMap((s) => {
      const link = statePages[i].byCode.get(s.code);
      return link ? [{ e, s, href: link.href }] : [];
    }));
    log(`seat links: ${linked.length}`);
    let done = 0;
    const seats = await pool(linked, concurrency, async ({ e, s, href }) => {
      const seen = await visit(run, href, '.page[data-loaded]', readSeatPage, CLIP);
      const c = new URL(href).searchParams.get('c') ?? '';
      const where = `seat ${e.S} ${s.name} (${href.slice(origin.length)})`;
      const opened = seen.ready && seen.loaded === 'seat' && seen.seat === s.uid;
      if (!seen.ready) fail(where, `the page did not draw${seen.error ? ` (${seen.error})` : ''}`);
      else if (seen.loaded !== 'seat') fail(where, `the page drew no seat: ${seen.message || seen.title}`);
      else if (seen.seat !== s.uid) fail(where, `the page drew seat ${seen.seat}, not ${s.uid}`);
      for (const f of seen.failed ?? []) fail(where, `request failed: ${f}`);
      if (++done % 50 === 0) log(`  ${done} of ${linked.length}`);
      return {
        S: e.S, c, uid: s.uid, name: s.name, ready: !!seen.ready, opened,
        head: seen.head ?? '', hero: seen.hero ?? '', fund: seen.fund ?? '', rec: seen.rec ?? '', ac: seen.ac ?? '', news: seen.news ?? '',
        mlaLinks: seen.mlaLinks ?? 0, len: seen.len ?? 0,
        named: !!seen.named, hasFund: !!seen.hasFund, hasRec: !!seen.hasRec, hasNews: !!seen.hasNews,
      };
    });

    // 4. an address that names no seat, in each state
    const probes = [
      ...expected.map((e) => ({ S: e.S, c: NO_SUCH_SEAT })),
      ...NAMED_PROBES.filter((p) => expected.some((e) => e.S === p.S)),
    ];
    log(`addresses that name no seat: ${probes.length}`);
    const unknown = await pool(probes, concurrency, async ({ S, c }) => {
      const i = expected.findIndex((x) => x.S === S);
      const e = expected[i];
      const seen = await visit(run, pageURL('mp', { s: S, c }), '.page[data-loaded]', readSeatPage, CLIP);
      const where = `no such seat ${S} ${c}`;
      const said = `no Lok Sabha seat called “${c}” in ${e.state}`;
      const given = [...statePages[i].byCode.values()].map((l) => l.href).sort();
      if (!seen.ready) fail(where, `the page did not draw${seen.error ? ` (${seen.error})` : ''}`);
      else {
        if (seen.loaded !== 'none') fail(where, `the page drew a seat (${seen.title})`);
        if (!seen.message.includes(said)) fail(where, `the page does not say "${said}": ${seen.message || seen.title}`);
        if (seen.seatLinks.length !== e.seats.length) fail(where, `${seen.seatLinks.length} seat links, not the state's ${e.seats.length}`);
        else if (JSON.stringify([...seen.seatLinks].sort()) !== JSON.stringify(given)) fail(where, 'its seat links are not the ones the state page gives');
        if (seen.hasHero) fail(where, 'the page draws a member block');
        if (seen.sections !== 1) fail(where, `${seen.sections} sections, not the list of seats alone`);
      }
      for (const f of seen.failed ?? []) fail(where, `request failed: ${f}`);
      return { S, c, ready: !!seen.ready, message: seen.message ?? '', links: seen.seatLinks?.length ?? 0 };
    });

    const count = (rows, key) => rows.filter((r) => r[key]).length;
    const tally = (rows) => ({
      opened: count(rows, 'opened'), named: count(rows, 'named'), fund: count(rows, 'hasFund'), record: count(rows, 'hasRec'),
      assembly: rows.filter((r) => r.mlaLinks > 0).length, news: count(rows, 'hasNews'),
    });
    const stateRows = statePages.map(({ byCode, ...st }) => ({ ...st, ...tally(seats.filter((r) => r.S === st.S)) }));
    const totals = {
      states: stateRows.length, stateSeats: stateRows.reduce((n, st) => n + st.seats, 0), links: stateRows.reduce((n, st) => n + st.links, 0),
      ...tally(seats),
    };
    return { base: origin, at: new Date().toISOString(), states: stateRows, seats, unknown, totals, failures };
  } finally {
    await context.close().catch(() => {});
  }
}

/** The failures of --expect: a total that is not what was asked for. */
export function unmet(totals, expect) {
  return Object.entries(expect).filter(([k, v]) => totals[k] !== v).map(([k, v]) => `total: ${k} is ${totals[k]}, expected ${v}`);
}

/** The printed report: one row per state, the totals, then every failure. */
export function report(result, failures = result.failures) {
  const cols = [['State or territory', 'state'], ['Seats', 'seats'], ['Links', 'links'], ['Opened', 'opened'], ['Names a member', 'named'],
    ['Fund', 'fund'], ['Parliament record', 'record'], ['Assembly seats', 'assembly'], ['News', 'news']];
  const t = result.totals;
  const rows = [
    ...result.states,
    { state: 'All', seats: t.stateSeats, links: t.links, opened: t.opened, named: t.named, fund: t.fund, record: t.record, assembly: t.assembly, news: t.news },
  ];
  const widths = cols.map(([head, key]) => Math.max(head.length, ...rows.map((r) => String(r[key]).length)));
  const line = (cells) => cells.map((c, i) => (i ? String(c).padStart(widths[i]) : String(c).padEnd(widths[i]))).join('  ');
  const said = result.unknown.filter((u) => /no Lok Sabha seat called/.test(u.message)).length;
  return [
    `sweep of ${result.base}${ATLAS} at ${result.at}`,
    '',
    line(cols.map(([head]) => head)),
    ...rows.map((r) => line(cols.map(([, key]) => r[key]))),
    '',
    `${t.states} state pages, ${t.links} seat links of ${t.stateSeats} seats, ${t.opened} opening their seat's page`,
    `${said} of ${result.unknown.length} addresses that name no seat say so and list the state's seats`,
    '',
    failures.length ? `${failures.length} failure${failures.length === 1 ? '' : 's'}:` : 'no failures',
    ...failures.map((f) => `  ${f}`),
  ].join('\n');
}

/* ── the command line ─────────────────────────────────────────────────── */

export function parseArgs(argv) {
  const opts = { base: null, out: null, expect: {}, states: null, concurrency: 4 };
  const args = [...argv];
  while (args.length) {
    const a = args.shift();
    const value = () => {
      if (!args.length) throw new CannotRun(`${a} needs a value`);
      return args.shift();
    };
    if (a === '--out') opts.out = value();
    else if (a === '--states') opts.states = value().split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
    else if (a === '--concurrency') {
      opts.concurrency = Number(value());
      if (!Number.isInteger(opts.concurrency) || opts.concurrency < 1) throw new CannotRun('--concurrency needs a whole number, 1 or more');
    } else if (a === '--expect') {
      for (const pair of value().split(',')) {
        const [k, v] = pair.split('=');
        if (!TOTALS.includes(k) || !/^\d+$/.test(v ?? '')) throw new CannotRun(`--expect takes ${TOTALS.join(', ')} as name=number, not "${pair}"`);
        opts.expect[k] = Number(v);
      }
    } else if (a.startsWith('--')) throw new CannotRun(`unknown option ${a}`);
    else if (opts.base) throw new CannotRun(`one base URL, not "${opts.base}" and "${a}"`);
    else opts.base = a;
  }
  let url = null;
  try { url = new URL(opts.base ?? ''); } catch { /* reported below */ }
  if (!url || !/^https?:$/.test(url.protocol)) throw new CannotRun('usage: mp-pages.mjs <base URL> [--out file] [--expect name=n,...] [--states a,b] [--concurrency n]');
  return opts;
}

async function main(argv, env) {
  const opts = parseArgs(argv);
  const chrome = env.CHROME_PATH ?? CHROME_PATHS.find(existsSync);
  if (!chrome) throw new CannotRun('set CHROME_PATH to a Chrome or Chromium binary');
  const gate = accessHeaders(env);
  console.log(`sweep: ${new URL(opts.base).origin} (${Object.keys(gate).length ? 'with' : 'without'} the Access service token)`);
  const browser = await puppeteer.launch({ executablePath: chrome, headless: true, args: ['--no-sandbox'] });
  try {
    const result = await sweep({ base: opts.base, browser, gate, states: opts.states, concurrency: opts.concurrency, log: (m) => console.log(m) });
    const failures = [...result.failures, ...unmet(result.totals, opts.expect)];
    // under `npm --prefix frontend run`, the directory the command was typed in is INIT_CWD
    if (opts.out) writeFileSync(resolve(env.INIT_CWD ?? process.cwd(), opts.out), JSON.stringify({ ...result, expect: opts.expect, failures }, null, 1) + '\n');
    console.log(`\n${report(result, failures)}`);
    return failures.length ? 1 : 0;
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv.slice(2), process.env).then(
    (code) => process.exit(code),
    (e) => {
      console.error(e instanceof CannotRun ? `sweep: ${e.message}` : e);
      process.exit(2);
    },
  );
}
