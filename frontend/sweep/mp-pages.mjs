#!/usr/bin/env node
// Sweep every state page and every MP page of a deployed atlas, in a real browser.
//
//   npm --prefix frontend run sweep -- https://preprod.akshayprabhakant.com --out sweep.json
//   npm --prefix frontend run sweep -- https://akshayprabhakant.com --expect states=36,links=543,opened=543
//   npm --prefix frontend run sweep -- http://127.0.0.1:8788 --states IN-WB,IN-PB
//   npm --prefix frontend run sweep -- https://akshayprabhakant.com --direct
//
// (node --experimental-strip-types sweep/mp-pages.mjs …: it reads the renamed
// addresses from lib/mp.ts.)
//
//   <base>             the deployment's origin; the atlas is read at <base>/elections/india/
//   --out <file>       write the full result as JSON (a relative path is taken from
//                      the directory the command was typed in)
//   --summary <file>   append the counts, as a Markdown table, to this file (a
//                      workflow gives $GITHUB_STEP_SUMMARY)
//   --expect a=n,...   totals the sweep must find, any of: states, links, opened,
//                      named, party, fund, record, assembly, news
//   --states a,b       sweep these states only (totals and --expect then cover them alone)
//   --concurrency <n>  pages open at once (default 4)
//   --direct           the browser asks the host itself; without it the plain client
//                      asks the host for the browser (below), which needs python3
//   CHROME_PATH        a Chrome or Chromium binary (default: the usual install paths)
//   CF_ACCESS_CLIENT_ID, CF_ACCESS_CLIENT_SECRET
//                      the Access service token "preprod-checks", for the pre-prod host
//
// What it does, in order:
//
//  1. The seats to expect come from this checkout's Lok Sabha maps (data/regions.json
//     and data/geo/ls/{state}.json: 36 states and territories, 543 seats), and the
//     assembly seats each is made of from its assembly maps (data/geo/ac), never
//     from the deployment under test.
//  2. Each state page is opened and its Lok Sabha map's links are read. The links must
//     be exactly that state's seats: one per seat, none missing, none extra. The page
//     fetches the year's results after its map is drawn, so it is read once its network
//     is idle.
//  3. Each link is opened at the address the state page gives it. The page must draw
//     that seat (it says which seat it drew, by the map's id) and fetch nothing of the
//     atlas's that fails (a page with a failed request, here and in every other step,
//     is opened once more, and fails only if the second visit has one too), and list as
//     many assembly seats as the assembly map gives the seat. A page is read, and closed,
//     when everything it has asked the host for is answered: its party's symbol is asked
//     for in the step that draws the seat. What each section shows is recorded, one
//     record per seat, in the shape of the hand-run sweep of 2026-12-28: S, c, uid,
//     name, ready, head, hero, fund, rec, ac, news, mlaLinks, len (`rec` is the one
//     section that says there is no record, or the leading line of each of the
//     three record sections); and beside those
//     what the record's text amounts to: named, hasParty, hasFund, hasRec, hasNews,
//     and `roster`: the roster the page says its member and party are from, if any.
//     A page that names a roster (the one the Parliament-record Harvester published
//     to this host: backend/src/mpdocs.js) is held to it. The roster is read from
//     the host by the pages that name it, a few times in a run and not once a page,
//     and each such page must show the roster's entry for its own seat: the sitting
//     member's name, letter for letter, with a monogram and the party as the page names it
//     (lib/mp.ts partyLabelOf: its full name, or its short name when there is no full one);
//     or "No sitting member" and every member the roster still has for the seat,
//     with no monogram and no party. When any page names a roster, every page must:
//     a page that fell back to the 2024 result beside pages that did not is a
//     failure. A host with no roster published is no failure: every page then names
//     the 2024 winner, and the run says that is what it found.
//     A page that names the documents of a Parliament record (the same Harvester's:
//     the registers, the bills, the seat's questions) is held to those too. The
//     sweep reads them from the host, the house's a few times in a run and a
//     seat's own once, and counts from them what the page must show for the member
//     the roster says sits: the questions asked, the sitting dates signed of those
//     asked for, the private members' bills. A page that shows a record for a
//     seat nobody sits for fails, and so does a seat with a sitting member whose
//     page shows no record at all when other pages name their documents (a page
//     that still shows the record collected by hand names none and is no failure).
//     A page that names a fund index (the one the fund Harvester published to this
//     host: harvest/sets.py) is held to it the same way: the index is read from the
//     host a few times in a run, and each such page must show what the index has for
//     its own seat. A seat with an entry shows the document the entry names, with as
//     many works as the entry says, as a record under a name or as the portal having
//     no record for the term; a seat with no entry shows the record committed for it
//     or says its record has not been added. A page that could not read what the index names is a failure, and so is
//     a page that names no index beside pages that do. A host with no fund record
//     published is no failure, and the run says that is what it found.
//  4. For each state one address that names no seat is opened (and, for West Bengal,
//     ?c=krishnagar, which the map spells Krishnanagar). The page must say there is no
//     such seat in that state, list the state's seats as the same links the state page
//     gives, and draw no member and no other section.
//  5. Each address that was renamed (lib/mp.ts RENAMED_SEATS: ?s=IN-PB&c=bhatinda) is
//     opened. The page must draw the seat it was renamed to.
//
// It prints one row per state and the totals, counted over the whole run: seat links
// found, pages opened, and how many pages show a member's name, a party, the
// development fund, the Parliament record, assembly seats and news. Then how long
// the run took and how many requests reached the host, who asked them and how many
// requests were withheld (below), then every failure. A seat
// with no fund record, Parliament record or news is counted and is no failure:
// those sections are empty until their data is collected. It exits 0 when nothing
// failed, 1 when anything did, and 2 when it could not run (bad arguments, no
// browser, no Python for the plain client, or the host refused or challenged it).
//
// It needs a browser. The pages are a static export: every MP address is answered
// with the same HTML, and the page's script then reads the address, fetches the
// data and draws. A plain request would get a 200 and that same empty frame for a
// real seat, for a seat with nothing collected and for a seat that does not exist,
// and it would see no seat link at all, since the state page draws its map in
// script too.
//
// The browser draws every page, and asks the host for nothing. Each request a page
// makes to the base URL's origin is stopped before it leaves the browser and asked
// by a plain HTTP client (plain-client.mjs and plain-client.py: Python's urllib, as
// backend/smoke.py and tools/check_provenance.py ask), and the page is given what
// the host answered: status, headers, body, a redirect as a redirect, an error as
// an error. Why: from a GitHub runner Cloudflare challenged the browser twice and
// those two plain-request checks never (README, "The MP page sweep"). The plain
// client only reads: a request that is not a GET or a HEAD is refused in the browser
// and never sent. The pages make none of their own; the two that the scripts
// Cloudflare adds to every page make, its browser-detection report and its analytics
// beacon, are therefore not sent, and every run prints how many were withheld and
// where they were going. Requests to any other host are the browser's own, as ever.
// With --direct the browser asks the host itself, as a person's browser does: the
// way to compare the two, and to see what only a browser is answered.
//
// It reads our own host, at most --concurrency pages at a time (4 unless told
// otherwise), in one browser profile. The plain client makes a connection for every
// request and keeps no cache, so every file a page asks for is fetched whole; with
// --direct a file many pages share is downloaded once and after that revalidated (a
// 304) where the host allows it. The README's "The MP page sweep" gives what a run
// was measured to cost.
//
// The pre-prod host is behind one Cloudflare Access app. With both token values set,
// every request to the base URL's own origin carries them as the
// CF-Access-Client-Id and CF-Access-Client-Secret headers, as backend/smoke.py sends
// them. The plain client carries them, asks that origin and no other and follows no
// redirect, and the browser is never given them. With --direct the browser carries
// them: set per request and taken off any request to another origin, a redirect's
// next hop included. Either way they cannot leave the host. Without them a gated
// host redirects to its sign-in page, which the sweep reports as such and stops on.
// It only reads pages: no form, no click that changes anything, no POST.
//
// The sweep names itself: every request carries the user agent
// "election-atlas-sweep/1" (USER_AGENT below), as the deploy's two plain-request
// checks name themselves. Chrome's own, in the headless mode the sweep runs it in,
// says "HeadlessChrome".
//
// When the host answers a page 401 or 403, or answers any request with a Cloudflare
// challenge (`cf-mitigated: challenge`), the sweep stops and prints the request, what
// it carried and who asked it, the answer's status and the headers that tell who
// gave it, and the first 300 characters of what its body says. From then on the plain
// client sends nothing more, and what the pages still open ask for fails in the
// browser. A challenged page is not opened again to see whether it passes. No value of the service token is ever
// printed. The README's "The MP page sweep" says how to read them.
import { appendFileSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { MPLADS_MISSING, NO_FUND_RECORD, RENAMED_SEATS, attendanceModel, billsModel, partyLabelOf, questionsModel } from '../lib/mp.ts';
import { PlainClient, answerFrom, askThrough } from './plain-client.mjs';

export const ATLAS = '/elections/india/';
const DATA_DIR = fileURLToPath(new URL('../../data/', import.meta.url));
const ACCESS_HEADERS = { CF_ACCESS_CLIENT_ID: 'cf-access-client-id', CF_ACCESS_CLIENT_SECRET: 'cf-access-client-secret' };
const CHROME_PATHS = ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'];
const TOTALS = ['states', 'links', 'opened', 'named', 'party', 'fund', 'record', 'assembly', 'news'];
// An address no seat is called, in any state.
export const NO_SUCH_SEAT = 'zz-no-such-seat';
// The owner's own example of a name the map spells another way (Krishnanagar).
const NAMED_PROBES = [{ S: 'IN-WB', c: 'krishnagar' }];
const CLIP = 90;
// How the sweep names itself to the host, in the plain client's requests and in the
// browser's, in place of Chrome's own user agent. Cloudflare's advice for an
// automated client its Browser Integrity Check refuses is
// "a descriptive User-Agent header that identifies your application. You do not need
// to impersonate a browser" (developers.cloudflare.com/waf/tools/browser-integrity-check/).
export const USER_AGENT = 'election-atlas-sweep/1';
// The answers that mean "you may not have this".
export const REFUSED = [401, 403];
// How much of a refusal's body is printed.
const BODY_CLIP = 300;

/** Thrown when the sweep cannot be run at all: bad arguments, no browser, the gate. `details` are lines to print under the message. */
export class CannotRun extends Error {
  constructor(message, details = []) {
    super(message);
    this.details = details;
  }
}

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

/**
 * Every state and its Lok Sabha seats, from the committed maps:
 * [{ S, state, seats: [{ uid, code, name, acs }] }]. `acs` is how many assembly
 * seats the state's assembly map puts in the seat, by the seat's number; 0 in a
 * state with no assembly map (geo/ac/coverage.json lists the states that have one).
 */
export function expectedStates(dataDir = DATA_DIR) {
  const read = (rel) => JSON.parse(readFileSync(`${dataDir}/${rel}`, 'utf8'));
  const mapped = read('geo/ac/coverage.json').checked ?? {};
  return read('regions.json').regions.map((r) => {
    const within = new Map();
    if (mapped[r.code]) {
      for (const g of read(`geo/ac/${r.code}.json`).objects.acs.geometries) {
        const code = String(g.properties.pcno);
        within.set(code, (within.get(code) ?? 0) + 1);
      }
    }
    return {
      S: r.code,
      state: r.name,
      seats: read(`geo/ls/${r.code}.json`).objects.pcs.geometries.map((g) => ({
        uid: g.properties.unique_id, code: String(g.properties.ls_seat_code), name: g.properties.ls_seat_name,
        acs: within.get(String(g.properties.ls_seat_code)) ?? 0,
      })),
    };
  });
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

/* The MP page, section by section. `have` is the documents and fund indexes the sweep has read already (the roster, the
   house's registers and bills): a page that names another reads it from the host, as the page itself did, and hands it
   back. A seat's own questions are in nobody else's reach, so its page always reads them. With no `have` nothing more is
   read: the page is not held to anything. */
const readSeatPage = async ({ clip, have, atlas }) => {
  const root = document.querySelector('.page');
  const read = (key) => (key && have && !have.includes(key)
    ? fetch(new URL(key, new URL(atlas, location.href))).then((r) => (r.ok ? r.json() : null)).catch(() => null) : null);
  const roster = root?.getAttribute('data-roster') ?? null;
  const fundIndex = root?.getAttribute('data-fund-index') ?? null;
  const record = (root?.getAttribute('data-record') ?? '').split(' ').filter(Boolean);
  const docs = {};
  for (const key of have ? [roster, ...record].filter((k) => k && !have.includes(k)) : []) {
    docs[key] = await fetch(new URL(key, new URL(atlas, location.href))).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  }
  const rosterDoc = roster ? docs[roster] ?? null : null;
  const fundIndexDoc = await read(fundIndex);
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
    // the one section that says there is no record to show, or the line each of the three sections leads with
    rec: el('#ls-body') ? flat(el('#ls-body')).slice(0, clip)
      : [['#att-line', '#att-body'], ['#bills-label', '#bills-body'], ['#q-label', '#q-body']]
        .map(([line, body]) => (flat(el(line)) || flat(el(body))).slice(0, clip)).filter(Boolean).join(' | '),
    ac: flat(el('#ac-cross')).slice(0, clip),
    news: flat(news?.querySelector('h3')?.nextElementSibling).slice(0, clip),
    mlaLinks: document.querySelectorAll('#ac-cross a').length,
    len: document.body.innerText.length,
    named: !!el('#p-face')?.firstElementChild,
    hasParty: !!flat(el('#p-party')),
    hasFund: document.querySelectorAll('#fund .fstep').length > 0,
    // a published record, or the one collected by hand in the section as it was
    hasRec: record.length > 0 || document.querySelectorAll('#ls-stats .ls-stat').length > 0,
    hasNews: !!news && !news.querySelector('.void'),
    // who the header says holds the seat, and the roster it says that is from
    roster, rosterDoc, shown: { name: flat(el('#p-name')), role: flat(el('#p-role')), party: flat(el('#p-party')), monogram: !!el('#p-face')?.firstElementChild },
    // the documents its Parliament record is from, those of them read just now, and the figures it shows
    record, docs,
    figures: {
      questions: el('#q-body')?.getAttribute('data-count') ?? null, bills: el('#bills-body')?.getAttribute('data-count') ?? null,
      signed: el('#att-body')?.getAttribute('data-signed') ?? null, days: el('#att-body')?.getAttribute('data-days') ?? null,
    },
    // what the fund section says it shows, and the fund index it says that is from
    fundIndex, fundIndexDoc,
    fundShown: {
      state: root?.getAttribute('data-fund-state') ?? null, key: root?.getAttribute('data-fund') ?? null, works: root?.getAttribute('data-fund-works') ?? null,
      label: flat(el('#fund-label')), none: flat(el('#fund-none')), steps: document.querySelectorAll('#fund .fstep').length,
    },
    // the page for an address that names no seat
    message: flat(el('#no-seat')),
    seatLinks: [...document.querySelectorAll('#seat-links a[href]')].map((a) => new URL(a.getAttribute('href'), location.href).href),
    sections: document.querySelectorAll('.page section.block').length,
    hasHero: !!el('.hero'),
  };
};

/* ── a page against the roster it names ───────────────────────────────── */

/** What the page says of a seat nobody sits for (frontend/lib/mp.ts NO_SITTING_MEMBER). */
export const NO_SITTING_MEMBER = 'No sitting member';

/**
 * What is wrong with what a seat's page shows, given the roster's entry for that seat: [] when nothing is.
 * `shown` is { name, role, party, monogram } as drawn: a party label is drawn in capitals, so it is compared without case;
 * the member's name is compared letter for letter.
 */
export function againstRoster(entry, shown) {
  if (!entry || typeof entry !== 'object' || !Array.isArray(entry.others)) return ['the roster it names has no entry for this seat'];
  const wrong = [];
  if (entry.sitting) {
    if (shown.name !== entry.sitting.name) wrong.push(`the header names "${shown.name}"; the roster's sitting member is "${entry.sitting.name}"`);
    const party = String(partyLabelOf(entry.sitting.party ?? {}) ?? '');
    if (shown.party.toUpperCase() !== party.toUpperCase()) {
      wrong.push(`the header's party is "${shown.party}"; the roster's is "${party}"`);
    }
    if (!shown.monogram) wrong.push('the roster has a sitting member and the page draws no monogram');
    return wrong;
  }
  if (shown.name !== NO_SITTING_MEMBER) wrong.push(`the roster has no sitting member for this seat and the header says "${shown.name}"`);
  for (const other of entry.others) {
    const said = `${other.name} (${String(other.status).toLowerCase()})`;
    if (!shown.role.includes(said)) wrong.push(`the header does not say "${said}", whom the roster still has for this seat`);
  }
  if (shown.monogram || shown.party) wrong.push('the roster has no sitting member for this seat and the page draws a member or a party');
  return wrong;
}

/* ── a page against the record documents it names ─────────────────────── */

const RECORD_KEY = /^data\/mp\/v1\/([a-z][a-z0-9-]*(?:\/[A-Z][0-9]{2}_[0-9]+)?(?:\.[a-z]+)?)\.[0-9a-f]{12}\.json$/;
/** The kind a document's key says it is (frontend/lib/mp.ts docRef), or ''. */
export const kindOfKey = (key) => RECORD_KEY.exec(key)?.[1] ?? '';
/** Whether a key is of a document there is one of for each seat, which only that seat's page names. */
export const isSeatsOwn = (key) => kindOfKey(key).includes('/');

/**
 * What is wrong with the Parliament record a seat's page shows: [] when nothing is. `entry` is the roster's entry for the
 * seat, `loksabha` the roster's, `named` the documents the page names as [{ key, doc }] (doc null when the host did not give it), and `figures`
 * what the page shows: { questions, bills, signed, days }, each the number as text, or null when its section shows none.
 * The figures are counted again here, from the documents, with the page's own rules (frontend/lib/mp.ts).
 */
export function againstRecord(entry, named, figures, loksabha) {
  if (!named.length) return [];
  if (!entry?.sitting) return ['the page shows a Parliament record, and the roster has no sitting member for this seat'];
  const wrong = named.filter((d) => !d.doc).map((d) => `a record document the page names could not be read from the host: ${d.key}`);
  if (wrong.length) return wrong;
  const mpsno = entry.sitting.mpsno;
  const of = (start) => named.filter((d) => kindOfKey(d.key).startsWith(start)).map((d) => ({ doc: d.doc, kind: kindOfKey(d.key) }));
  const questions = questionsModel(of('questions/'), mpsno, loksabha);
  const attendance = attendanceModel(of('attendance.'), mpsno, loksabha);
  const bills = of('bills').length ? billsModel(of('bills')[0].doc, mpsno, loksabha) : null;
  const text = (n) => (n === null || n === undefined ? null : String(n));
  const said = (v) => (v === null ? 'none' : v);
  const hold = (what, shown, counted) => {
    if (shown !== text(counted)) wrong.push(`the page shows ${said(shown)} for ${what}; the documents it names give ${said(text(counted))} for member ${mpsno}`);
  };
  hold('questions asked', figures.questions, questions?.rows.length);
  hold('private members\' bills', figures.bills, bills?.rows.length);
  hold('sitting dates signed', figures.signed, attendance?.signed);
  hold('sitting dates the register asked for', figures.days, attendance?.days);
  return wrong;
}

/* ── a page against the fund index it names ───────────────────────────── */

/**
 * What is wrong with a seat page's fund section, given the fund index's entry for that seat (undefined: the index has
 * none): [] when nothing is. `shown` is { state, key, works, label, none, steps } as the page gives them: the state it is
 * in, the document it drew and how many works that holds (the page's own attributes), the line that says whose record it
 * is, what it says when it draws no record, and how many figures it draws.
 */
export function againstFund(entry, shown) {
  if (shown.state === 'unread') return [`the page could not read ${entry?.key ? `the fund record the index names for this seat: ${entry.key}` : 'this seat\'s entry in the fund index'}`];
  if (entry === undefined) {
    // the record committed to the repository, shown until one is published for the seat
    if (shown.state === 'committed') return shown.steps ? [] : ['the page has a committed fund record and draws none of its figures'];
    const wrong = [];
    if (shown.state !== 'absent') wrong.push(`the fund index has no entry for this seat and the page's fund section is in the state "${shown.state}"`);
    if (shown.none !== MPLADS_MISSING || shown.steps) wrong.push('the fund index has no entry for this seat and the page does not say its record has not been added');
    return wrong;
  }
  if (!entry || typeof entry !== 'object' || typeof entry.key !== 'string') return ['the fund index\'s entry for this seat names no document'];
  if (shown.state === 'committed') return [`the page shows the committed fund record in place of the one the fund index names for this seat: ${entry.key}`];
  if (shown.state !== 'record' && shown.state !== 'none') return [`the fund index names ${entry.key} for this seat and the page shows no record of it`];
  const wrong = [];
  if (shown.key !== entry.key) wrong.push(`the page shows the fund record ${shown.key}; the fund index names ${entry.key}`);
  if (shown.works !== String(entry.works)) wrong.push(`the page's fund record holds ${shown.works} works; the fund index says ${entry.works}`);
  if (shown.state === 'record') {
    if (!shown.steps) wrong.push('the page has a fund record and draws none of its figures');
    if (!/^Fund record of \S/.test(shown.label)) wrong.push('the page has a fund record and does not say whose it is');
  } else if (shown.none !== NO_FUND_RECORD || shown.steps) {
    wrong.push('the fund record has no account for this seat and the page does not say the portal has none for this term');
  }
  return wrong;
}

/* ── an answer that refuses ───────────────────────────────────────────── */

const strike = (text, secrets) => secrets.filter(Boolean).reduce((t, s) => t.split(s).join('***'), String(text));

/** What an HTML or text body says: its text without markup, scripts or styles, on one line. */
function said(body) {
  return String(body ?? '')
    .replace(/<(script|style)\b[\s\S]*?<\/\1\s*>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&nbsp;|&#160;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#0?39;/g, "'").replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Where a redirect leads, without its query: the Access login's carries a signed state nobody needs to read. */
export function leadsTo(location) {
  try {
    const u = new URL(location);
    return u.origin + u.pathname;
  } catch {
    return String(location ?? '').split('?')[0];
  }
}

/*
 * A refusal page tells its reader their own address ("Your IP address: …"). The
 * sweep's output is a public run's log, or is pasted from a laptop, so the address
 * is left out.
 */
const IPV4 = /(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])/g;
const IPV6 = /(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])/gi;
const withoutAddresses = (text) => text.replace(IPV4, '(an IP address)')
  .replace(IPV6, (m) => (/^\d{1,2}:\d{2}(:\d{2})?$/.test(m) || !/[0-9a-f]/i.test(m) ? m : '(an IP address)'));

const SHOWN = ['server', 'cf-ray', 'cf-mitigated', 'content-type', 'x-site-shell'];
const row = (label, text) => `${label.padEnd(14)} ${text}`;

/**
 * An answer, { status, headers, body } with the headers by lower-case name, as lines
 * to print: its status and the headers that tell who gave it, and the first 300
 * characters of what its body says. Status 0 is no answer at all, its body the
 * reason. Every value in `secrets` is struck out, and an IP address out of the body.
 */
export function answerLines({ status, headers, body }, secrets = []) {
  const text = withoutAddresses(strike(said(body), secrets));
  if (!status) return [row('answered', `no answer: ${text || 'the request did not complete'}`)];
  const access = Object.keys(headers).filter((k) => k.startsWith('cf-access-')).sort();
  const answered = [
    String(status),
    ...(headers.location ? [`location: ${leadsTo(headers.location)}`] : []),
    ...SHOWN.map((name) => `${name}: ${headers[name] ?? '(none)'}`),
    `cf-access-*: ${access.length ? `${access.join(', ')} (set)` : '(none)'}`,
  ].join('; ');
  const clipped = text.length > BODY_CLIP ? ` (the first ${BODY_CLIP} of ${text.length} characters)` : '';
  return [
    row('answered', strike(answered, secrets)),
    row('body', body == null ? '(not read)' : text ? `"${text.slice(0, BODY_CLIP)}"${clipped}` : '(empty)'),
  ];
}

/** A browser's response as an answer. `page`, when the response is a page's own document, is that page, whose text stands in for a body that cannot be read. */
async function answerOf(res, page = null) {
  const body = await res.text().catch(() => (page ? page.content().catch(() => null) : null));
  return { status: res.status(), headers: res.headers(), body };
}

/*
 * A refused request as lines to print: the request, what it carried and who asked
 * it, and the answer. `own` says the address is the page's own, not a file's.
 */
function refusal(run, { method, url, agent, own }, answer) {
  const secrets = Object.values(run.gate);
  return [
    row('the request', strike(`${method} ${url.slice(run.origin.length)}: ${own ? 'the page\'s own address' : 'a file a page asked for'}`, secrets)),
    row('sent with', strike(`user-agent "${agent ?? '(none)'}"; ${secrets.length ? 'the service token\'s two headers' : 'no service token (its two values are not both set)'}; `
      + `asked by ${run.client ? 'the plain client' : 'the browser itself'}`, secrets)),
    ...answerLines(answer, secrets),
  ];
}

/* The same for an answer the browser was given, read from the browser. */
const refusalOf = async (run, res, page, own) => {
  const req = res.request();
  return refusal(run, { method: req.method(), url: res.url(), agent: req.headers()['user-agent'], own }, await answerOf(res, own ? page : null));
};

/* Cloudflare says so itself when its answer is a challenge and not the host's. */
const isChallenge = (headers) => headers['cf-mitigated'] === 'challenge';

/* Stop the sweep: nothing more is asked of the host, and every visit ends in this error. `details` may be a promise of them. Only the first is kept. */
function stop(run, message, details = []) {
  run.client?.close();
  run.stopped ??= Promise.resolve(details).then((lines) => new CannotRun(message, lines));
}

/* Stop the sweep on an answer that refuses it: a page's own address answered 401 or 403, or any request answered with a challenge. */
function stopRefused(run, { url, status, own }, lines) {
  stop(run, own && REFUSED.includes(status)
    ? `${url} answered ${status}: the host refused this client or its service token`
    : `${url} answered ${status} with a Cloudflare challenge: the host challenged this client instead of answering it`, lines);
}

/* A request the plain client does not send, by its method and where it was going, without what is generated in the address. */
const withheldAs = ({ method, url }) => {
  const segments = new URL(url).pathname.split('/');
  const generated = segments.findIndex((s) => s.length >= 12 && /\d/.test(s));
  return `${method} ${generated < 0 ? segments.join('/') : [...segments.slice(0, generated), '…'].join('/')}`;
};

/* ── the browser ──────────────────────────────────────────────────────── */

/**
 * Make `page` a page as the sweep opens every one: its viewport and the user agent
 * it names itself by. With `through` ({ client, answered, withheld }: plain-client.mjs,
 * `askThrough`), every request it makes to `origin` is asked by that plain client
 * and the browser is given no header of the gate's. Without, the browser asks the
 * host itself, with the gate's headers on requests to `origin` and to no other, and
 * on none once `stopped()`: what the page asks for then is not sent.
 * Returns the function to call, and wait for, before the page is closed.
 */
export async function prepare(page, { origin, gate = {}, through = null, stopped = () => false }) {
  await page.setViewport({ width: 1440, height: 900 });
  await page.setUserAgent(USER_AGENT);
  if (through) return askThrough(page, { origin, ...through });
  if (Object.keys(gate).length) {
    await page.setRequestInterception(true);
    page.on('request', (req) => {
      if (stopped()) req.abort().catch(() => {});
      else req.continue({ headers: headersFor(req.url(), req.headers(), origin, gate) }).catch(() => {});
    });
  }
  return async () => {};
}

/*
 * Run in the page: resolves when every image the page has begun to fetch has arrived
 * or failed, or `ms` have passed. One that waits to be scrolled to (loading="lazy")
 * has asked for nothing yet.
 */
const imagesArrived = (ms) => Promise.race([
  Promise.all([...document.images].filter((img) => !img.complete && img.loading !== 'lazy').map((img) => new Promise((arrived) => {
    img.addEventListener('load', () => arrived(), { once: true });
    img.addEventListener('error', () => arrived(), { once: true });
  }))),
  new Promise((late) => { setTimeout(late, ms); }),
]).then(() => {});

/** The requests a page has made to the host and has no whole answer to yet: `asked` and `answered` keep it, `left` waits on it. */
function unanswered() {
  const requests = new Set();
  let wake = () => {};
  return {
    asked: (request) => { requests.add(request); },
    answered: (request) => { if (requests.delete(request) && !requests.size) wake(); },
    /** Resolves with the requests still unanswered: none, or the ones left once `ms` have passed. */
    async left(ms) {
      const until = Date.now() + ms;
      // a redirect is answered and asked again in one step, so "none" is looked at again after every wake
      while (requests.size && Date.now() < until) {
        let timer;
        await new Promise((woken) => { wake = woken; timer = setTimeout(woken, until - Date.now()); });
        clearTimeout(timer);
      }
      return [...requests];
    },
  };
}

/**
 * Open `url`, wait for `ready` (a selector), and return `read()` run in the page
 * with what went wrong on the way. The page is opened once more when it did not get
 * ready or a request of the atlas's failed (an answer of 400 or above, or no whole
 * answer), and what the second visit found is what is returned. `arg` is handed to
 * `read`; with `idle`, the page is read only when its network has gone idle, or the
 * timeout has passed: for a page that goes on fetching once it is ready.
 *
 * A page that is ready is read, and then closed, only when everything it has asked
 * the host for is answered. An MP page asks for its party's symbol in the same step
 * that marks it ready, so that request is on the way at that moment. Closed then,
 * the page would never say what the symbol was answered with: a missing symbol
 * would pass, the browser's own count of the host's answers would lack one, and
 * the plain client would not send a request still waiting its turn. A request of
 * the atlas's with no answer when the timeout has passed is a failed request.
 */
async function visit(run, url, ready, read, { arg, idle = false } = {}) {
  let last;
  for (let attempt = 0; attempt < 2; attempt++) {
    const page = await run.context.newPage();
    const failed = [];
    const waiting = unanswered();
    // the browser's ids of the requests the plain client asked for this page, and why it
    // had no answer for one when the browser's name for the failure does not say
    const asked = new Set();
    const whys = new Map();
    let letGo = null;
    const through = run.client && {
      client: run.client,
      answered: ({ method, url: address, id }, answer) => {
        asked.add(id);
        if (answer.failed === 'failed') whys.set(id, answer.why);
        // counted here, where the host's answer arrives: the page that asked may be closed by now, and would not say
        if (!answer.failed) run.requests.sent++;
        const given = answerFrom(answer);
        const own = address === url;
        if (isChallenge(given.headers)) stopRefused(run, { url: address, status: given.status, own }, refusal(run, { method, url: address, agent: USER_AGENT, own }, given));
      },
      withheld: (request) => {
        const what = withheldAs(request);
        run.withheld.set(what, (run.withheld.get(what) ?? 0) + 1);
      },
    };
    try {
      letGo = await prepare(page, { origin: run.origin, gate: run.gate, through, stopped: () => !!run.stopped });
      page.on('request', (r) => { if (r.url().startsWith(`${run.origin}/`)) waiting.asked(r); });
      page.on('requestfinished', (r) => waiting.answered(r));
      page.on('response', (r) => {
        const ours = r.url().startsWith(`${run.origin}/`);
        if (ours && r.fromCache()) run.requests.cached++;
        else if (ours && !run.client) run.requests.sent++;
        if (r.status() >= 400 && r.url().startsWith(run.origin + ATLAS)) failed.push(`${r.status()} ${r.url().slice(run.origin.length)}`);
        const own = r.url() === url;
        if (ours && !run.client && isChallenge(r.headers())) stopRefused(run, { url: r.url(), status: r.status(), own }, refusalOf(run, r, page, own));
        // nothing of the host's may reach a page but through the plain client
        if (ours && run.client && !r.fromCache() && !asked.has(r.request().id)) failed.push(`asked by the browser itself, not the plain client: ${r.url().slice(run.origin.length)}`);
      });
      page.on('requestfailed', (r) => {
        waiting.answered(r);
        if (!r.url().startsWith(run.origin + ATLAS)) return;
        const why = whys.has(r.id) ? ` (the plain client: ${strike(whys.get(r.id), Object.values(run.gate))})` : '';
        failed.push(`${r.failure()?.errorText} ${r.url().slice(run.origin.length)}${why}`);
      });
      const res = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: run.timeout });
      const landed = new URL(page.url());
      if (landed.origin !== run.origin) {
        stop(run, `${url} was redirected to ${landed.origin}: the sign-in gate did not let the request through `
          + '(the service token is not set, is wrong, or is not admitted by the app\'s Service Auth policy)');
      }
      if (res && REFUSED.includes(res.status())) stopRefused(run, { url, status: res.status(), own: true }, refusalOf(run, res, page, true));
      if (run.stopped) throw await run.stopped;
      const isReady = await page.waitForSelector(ready, { timeout: run.timeout }).then(() => true, () => false);
      if (isReady && idle) await page.waitForNetworkIdle({ timeout: run.timeout }).catch(() => {});
      if (isReady) {
        // The page's own word first: an image it is still fetching is a request it has made, whether or not the browser has
        // said so here yet. With the gate's headers to add, the browser tells of a request only once it has stopped it.
        const from = Date.now();
        await page.evaluate(imagesArrived, run.timeout);
        for (const r of await waiting.left(Math.max(0, run.timeout - (Date.now() - from)))) {
          if (r.url().startsWith(run.origin + ATLAS)) failed.push(`no answer in ${run.timeout / 1000} s ${r.url().slice(run.origin.length)}`);
        }
      }
      const shown = await page.evaluate(read, arg);
      last = { ready: isReady, status: res?.status() ?? 0, ...shown, failed: [...failed] };
    } catch (e) {
      if (e instanceof CannotRun) throw e;
      last = { ready: false, status: 0, failed: [...failed], error: String(e?.message ?? e).split('\n')[0] };
    } finally {
      await letGo?.();
      await page.close().catch(() => {});
    }
    // a challenge is the host refusing this client, whichever request met it: no page is opened again to see whether it passes
    if (run.stopped) throw await run.stopped;
    if (run.client?.ended) throw new CannotRun(run.client.ended);
    if (last.ready && !last.failed.length) return last;
  }
  return last;
}

/** Run `task` over `items`, `n` at a time, keeping their order. The first error stops the rest, and the plain client with them. */
async function pool(run, items, n, task) {
  const out = new Array(items.length);
  let next = 0, error = null;
  await Promise.all(Array.from({ length: Math.max(1, Math.min(n, items.length)) }, async () => {
    while (!error && next < items.length) {
      const i = next++;
      try { out[i] = await task(items[i], i); } catch (e) { error ??= e; run.client?.close(); }
    }
  }));
  if (error) throw error;
  return out;
}

/* ── the sweep ────────────────────────────────────────────────────────── */

/**
 * Sweep the atlas at `base`. Returns { base, at, states, seats, unknown, renamed,
 * roster, totals, run, failures }; throws CannotRun when the host refuses a page or
 * challenges any request, or the plain client cannot be started.
 * Every request a page makes to the host is asked by the plain client
 * (plain-client.mjs), which is given the gate's headers; with `direct`, the browser
 * asks the host itself and carries them.
 * `run` is what the sweep cost and how it asked: { ms, pages, concurrency,
 * requests: { sent, cached }, asked, withheld }. The requests are the answers the
 * host's own origin gave, to the plain client or to the browser, and the ones the
 * browser's cache gave in its place. A page that got ready is closed with none of
 * its requests unanswered, unless one outlasts the timeout, so each is counted. A
 * page closed with a request on the way (it did not get ready, or the timeout
 * passed) leaves that one to be counted when the plain client is answered, and
 * uncounted when the browser itself was asking. `asked` is 'plain client' or 'browser';
 * `withheld` is the requests that were not reads and so were never sent,
 * [{ request, count }].
 */
export async function sweep({ base, browser, gate = {}, direct = false, states = null, concurrency = 4, timeout = 30000, dataDir = DATA_DIR, log = () => {} }) {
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

  const client = direct ? null : await PlainClient.start({ origin, headers: { 'user-agent': USER_AGENT, ...gate }, timeout }).catch((e) => {
    throw new CannotRun(`the plain client, which asks the host for the browser, could not be started: ${e.message}. With --direct the browser asks the host itself`);
  });
  const context = await browser.createBrowserContext();
  const run = { origin, context, gate, client, timeout, requests: { sent: 0, cached: 0 }, withheld: new Map(), stopped: null };
  const started = Date.now();
  try {
    // 2. the state pages, and the seat links each gives
    log(`state pages: ${expected.length}`);
    const statePages = await pool(run, expected, concurrency, async (e) => {
      const seen = await visit(run, pageURL('state', { s: e.S }), '#map-pc path.pc', readStatePage, { idle: true });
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
    // the rosters and the fund indexes the pages name, by key, as read from the host; and what each page showed, to hold it to them once all are read
    const rosters = new Map();
    // the registers and the bills, which every page with a record names: read as the roster is, a few times in a run
    const house = new Map();
    const funds = new Map();
    const shownBy = new Map();
    const seats = await pool(run, linked, concurrency, async ({ e, s, href }) => {
      const seen = await visit(run, href, '.page[data-loaded]', readSeatPage, { arg: { clip: CLIP, have: [...rosters.keys(), ...house.keys(), ...funds.keys()], atlas: ATLAS } });
      const c = new URL(href).searchParams.get('c') ?? '';
      const where = `seat ${e.S} ${s.name} (${href.slice(origin.length)})`;
      if (seen.roster && seen.rosterDoc) rosters.set(seen.roster, seen.rosterDoc);
      if (seen.fundIndex && seen.fundIndexDoc) funds.set(seen.fundIndex, seen.fundIndexDoc);
      const own = {};
      for (const [key, doc] of Object.entries(seen.docs ?? {})) {
        if (key === seen.roster) continue;
        if (isSeatsOwn(key)) own[key] = doc;
        else if (doc) house.set(key, doc);
      }
      shownBy.set(s.uid, { where, shown: seen.shown, record: seen.record ?? [], own, figures: seen.figures, fundShown: seen.fundShown });
      const opened = seen.ready && seen.loaded === 'seat' && seen.seat === s.uid;
      if (!seen.ready) fail(where, `the page did not draw${seen.error ? ` (${seen.error})` : ''}`);
      else if (seen.loaded !== 'seat') fail(where, `the page drew no seat: ${seen.message || seen.title}`);
      else if (seen.seat !== s.uid) fail(where, `the page drew seat ${seen.seat}, not ${s.uid}`);
      else if (seen.mlaLinks !== s.acs) fail(where, `the page lists ${seen.mlaLinks} assembly seats; the assembly map puts ${s.acs} in this seat`);
      for (const f of seen.failed ?? []) fail(where, `request failed: ${f}`);
      if (++done % 50 === 0) log(`  ${done} of ${linked.length}`);
      return {
        S: e.S, c, uid: s.uid, name: s.name, ready: !!seen.ready, opened,
        head: seen.head ?? '', hero: seen.hero ?? '', fund: seen.fund ?? '', rec: seen.rec ?? '', ac: seen.ac ?? '', news: seen.news ?? '',
        mlaLinks: seen.mlaLinks ?? 0, len: seen.len ?? 0,
        named: !!seen.named, hasParty: !!seen.hasParty, hasFund: !!seen.hasFund, hasRec: !!seen.hasRec, hasNews: !!seen.hasNews,
        roster: seen.roster ?? null, record: seen.record ?? [], fundIndex: seen.fundIndex ?? null,
      };
    });
    // each page that names a roster against that roster's entry for its seat; and no page without one beside pages with one
    const drawn = seats.filter((r) => r.opened);
    const named = [...new Set(drawn.map((r) => r.roster).filter(Boolean))];
    for (const r of drawn.filter((x) => x.roster)) {
      const { where, shown } = shownBy.get(r.uid);
      const doc = rosters.get(r.roster);
      if (!doc) fail(where, `the roster the page names could not be read from the host: ${r.roster}`);
      else for (const wrong of againstRoster(doc?.data?.seats?.[r.uid], shown)) fail(where, wrong);
    }
    const without = named.length ? drawn.filter((r) => !r.roster) : [];
    if (without.length) {
      fail('roster', `${without.length} seat page${without.length === 1 ? ' names' : 's name'} no roster though the host publishes ${named.join(', ')}: `
        + `${without.slice(0, 5).map((r) => `${r.S} ${r.name}`).join(', ')}${without.length > 5 ? ', …' : ''}`);
    }
    const roster = { published: named };
    // each page that names record documents against what those documents give for the member the roster says sits
    const withRecord = drawn.filter((r) => r.record.length);
    for (const r of withRecord) {
      const { where, record: keys, own, figures } = shownBy.get(r.uid);
      const { loksabha, seats } = rosters.get(r.roster)?.data ?? {};
      const entry = seats?.[r.uid];
      for (const wrong of againstRecord(entry, keys.map((key) => ({ key, doc: own[key] ?? house.get(key) ?? null })), figures, loksabha)) fail(where, wrong);
    }
    const sits = (r) => !!rosters.get(r.roster)?.data?.seats?.[r.uid]?.sitting;
    const bare = withRecord.length ? drawn.filter((r) => !r.hasRec && sits(r)) : [];
    if (bare.length) {
      fail('record', `${bare.length} seat page${bare.length === 1 ? '' : 's'} with a sitting member ${bare.length === 1 ? 'names' : 'name'} no record document though `
        + `${withRecord.length} do: ${bare.slice(0, 5).map((r) => `${r.S} ${r.name}`).join(', ')}${bare.length > 5 ? ', …' : ''}`);
    }
    const record = { pages: withRecord.length, documents: [...house.keys()].sort() };
    // the same for the fund: each page that names a fund index against that index's entry for its seat
    const indexes = [...new Set(drawn.map((r) => r.fundIndex).filter(Boolean))];
    for (const r of drawn.filter((x) => x.fundIndex)) {
      const { where, fundShown } = shownBy.get(r.uid);
      const doc = funds.get(r.fundIndex);
      const entries = doc?.data?.seats;
      if (!entries || typeof entries !== 'object') fail(where, `the fund index the page names could not be read from the host: ${r.fundIndex}`);
      else for (const wrong of againstFund(Object.hasOwn(entries, r.uid) ? entries[r.uid] : undefined, fundShown)) fail(where, wrong);
    }
    const unindexed = indexes.length ? drawn.filter((r) => !r.fundIndex) : [];
    if (unindexed.length) {
      fail('fund', `${unindexed.length} seat page${unindexed.length === 1 ? ' names' : 's name'} no fund index though the host publishes ${indexes.join(', ')}: `
        + `${unindexed.slice(0, 5).map((r) => `${r.S} ${r.name}`).join(', ')}${unindexed.length > 5 ? ', …' : ''}`);
    }
    const fundRecord = { published: indexes };

    // 4. an address that names no seat, in each state
    const probes = [
      ...expected.map((e) => ({ S: e.S, c: NO_SUCH_SEAT })),
      ...NAMED_PROBES.filter((p) => expected.some((e) => e.S === p.S)),
    ];
    log(`addresses that name no seat: ${probes.length}`);
    const unknown = await pool(run, probes, concurrency, async ({ S, c }) => {
      const i = expected.findIndex((x) => x.S === S);
      const e = expected[i];
      const seen = await visit(run, pageURL('mp', { s: S, c }), '.page[data-loaded]', readSeatPage, { arg: { clip: CLIP, have: null, atlas: ATLAS } });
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

    // 5. each renamed address, which must open the seat it was renamed to
    const olds = RENAMED_SEATS.filter((r) => expected.some((e) => e.S === r.state));
    log(`renamed addresses: ${olds.length}`);
    const renamed = await pool(run, olds, concurrency, async ({ state: S, from, to }) => {
      const i = expected.findIndex((x) => x.S === S);
      const where = `renamed address ${S} ${from}`;
      const link = [...statePages[i].byCode.values()].find((l) => new URL(l.href).searchParams.get('c') === to);
      const seat = link && expected[i].seats.find((s) => s.code === link.code);
      const seen = await visit(run, pageURL('mp', { s: S, c: from }), '.page[data-loaded]', readSeatPage, { arg: { clip: CLIP, have: null, atlas: ATLAS } });
      const opened = !!seat && seen.ready && seen.loaded === 'seat' && seen.seat === seat.uid;
      if (!seat) fail(where, `the state page links no seat as "${to}", which this address was renamed to`);
      else if (!seen.ready) fail(where, `the page did not draw${seen.error ? ` (${seen.error})` : ''}`);
      else if (seen.loaded !== 'seat') fail(where, `the page drew no seat: ${seen.message || seen.title}`);
      else if (seen.seat !== seat.uid) fail(where, `the page drew seat ${seen.seat}, not ${seat.uid} (${seat.name})`);
      for (const f of seen.failed ?? []) fail(where, `request failed: ${f}`);
      return { S, from, to, uid: seat?.uid ?? null, name: seat?.name ?? null, ready: !!seen.ready, opened };
    });

    const count = (rows, key) => rows.filter((r) => r[key]).length;
    const tally = (rows) => ({
      opened: count(rows, 'opened'), named: count(rows, 'named'), party: count(rows, 'hasParty'), fund: count(rows, 'hasFund'),
      record: count(rows, 'hasRec'), assembly: rows.filter((r) => r.mlaLinks > 0).length, news: count(rows, 'hasNews'),
    });
    const stateRows = statePages.map(({ byCode, ...st }) => ({ ...st, ...tally(seats.filter((r) => r.S === st.S)) }));
    const totals = {
      states: stateRows.length, stateSeats: stateRows.reduce((n, st) => n + st.seats, 0), links: stateRows.reduce((n, st) => n + st.links, 0),
      ...tally(seats),
    };
    // what the last pages asked can still be on the way, and is counted when it is answered
    await client?.idle();
    const cost = {
      ms: Date.now() - started, pages: statePages.length + seats.length + unknown.length + renamed.length, concurrency,
      requests: { ...run.requests },
      asked: client ? 'plain client' : 'browser',
      withheld: [...run.withheld].map(([request, count]) => ({ request, count })),
    };
    return { base: origin, at: new Date().toISOString(), states: stateRows, seats, unknown, renamed, roster, record, fund: fundRecord, totals, run: cost, failures };
  } catch (e) {
    // a sweep that is stopped says what it withheld until then, as one that ends does
    if (e instanceof CannotRun && client) e.details.push(row('withheld', withheldText([...run.withheld].map(([request, count]) => ({ request, count })))));
    throw e;
  } finally {
    await context.close().catch(() => {});
    await client?.close();
  }
}

/** The failures of --expect: a total that is not what was asked for. */
export function unmet(totals, expect) {
  return Object.entries(expect).filter(([k, v]) => totals[k] !== v).map(([k, v]) => `total: ${k} is ${totals[k]}, expected ${v}`);
}

/* The counts' columns: seat links found per state, pages opened, and what the opened pages show. */
const COLUMNS = [['State or territory', 'state'], ['Seats', 'seats'], ['Seat links', 'links'], ['Pages opened', 'opened'],
  ['Member name', 'named'], ['Party', 'party'], ['Development fund', 'fund'], ['Parliament record', 'record'],
  ['Assembly seats', 'assembly'], ['News', 'news']];

const countRows = (result) => {
  const t = result.totals;
  return [...result.states, { ...t, state: 'All', seats: t.stateSeats }];
};

/* Whose word the pages' members are: the published roster's, held to it page by page, or the 2024 result's. */
function rosterLine(result) {
  const published = result.roster?.published ?? [];
  if (!published.length) return 'no roster is published at this host: each seat page names the 2024 winner, and says so';
  const wrong = result.failures.some((f) => /roster/.test(f));
  return wrong ? `roster ${published.join(', ')}: not every seat page shows its entry (the failures below say which)`
    : `roster ${published.join(', ')}: every seat page shows its entry, the sitting member and party or that the seat has none`;
}

/* Where the pages' Parliament records are from: the published documents, each page held to the ones it names, or nowhere yet. */
function recordLine(result) {
  const pages = result.record?.pages ?? 0;
  if (!pages) return 'no Parliament record is published at this host: each seat page says it has not been added, or that the seat has no sitting member';
  const wrong = result.failures.some((f) => /record document|documents it names|Parliament record/.test(f));
  return `Parliament record: ${pages} seat page${pages === 1 ? ' shows' : 's show'} one, `
    + (wrong ? 'and not every one shows what its documents give (the failures below say which)' : 'each counted again from the documents it names');
}

/* Whose word the pages' fund sections are: the published fund index's, held to it page by page, or nobody's yet. */
function fundLine(result) {
  const published = result.fund?.published ?? [];
  if (!published.length) return 'no fund record is published at this host: each seat page shows the committed record or says its record has not been added';
  const wrong = result.failures.some((f) => /fund/.test(f));
  return wrong ? `fund index ${published.join(', ')}: not every seat page shows what it has for the seat (the failures below say which)`
    : `fund index ${published.join(', ')}: every seat page shows what it has for the seat, a record or that the portal has none, and where it has no entry the committed record or that none has been added`;
}

/* What the whole run found and cost, a line each. */
function closing(result) {
  const t = result.totals, cost = result.run;
  const said = result.unknown.filter((u) => /no Lok Sabha seat called/.test(u.message)).length;
  const reopened = result.renamed.filter((r) => r.opened).length;
  return [
    `${t.states} state pages, ${t.links} seat links of ${t.stateSeats} seats, ${t.opened} opening their seat's page`,
    `${said} of ${result.unknown.length} addresses that name no seat say so and list the state's seats`,
    `${reopened} of ${result.renamed.length} renamed addresses open the seat they were renamed to`,
    rosterLine(result),
    recordLine(result),
    fundLine(result),
    `${cost.pages} pages in ${(cost.ms / 1000).toFixed(1)} s, at most ${cost.concurrency} at a time; `
      + `${cost.requests.sent} requests reached the host and ${cost.requests.cached} more were answered from the browser's cache`,
    asking(cost),
  ];
}

/* The requests the plain client did not send, [{ request, count }], in words: how many, and where they were going. */
function withheldText(withheld) {
  const count = withheld.reduce((n, w) => n + w.count, 0);
  return `${count} request${count === 1 ? '' : 's'} that ${count === 1 ? 'was' : 'were'} not a read ${count === 1 ? 'was' : 'were'} withheld and never sent`
    + (count ? `: ${withheld.map((w) => `${w.count} ${w.request}`).join(', ')}` : '');
}

/* Who asked the host, and what was not asked of it at all: said in every run, also when it is nothing. */
function asking({ asked, withheld }) {
  if (asked === 'browser') return 'every request to the host was the browser\'s own (--direct): nothing was withheld';
  return `every request to the host was asked by the plain client, none by the browser; ${withheldText(withheld)}`;
}

/** The printed report: one row per state, the totals, what the run cost, then every failure. */
export function report(result, failures = result.failures) {
  const rows = countRows(result);
  const widths = COLUMNS.map(([head, key]) => Math.max(head.length, ...rows.map((r) => String(r[key]).length)));
  const line = (cells) => cells.map((c, i) => (i ? String(c).padStart(widths[i]) : String(c).padEnd(widths[i]))).join('  ');
  return [
    `sweep of ${result.base}${ATLAS} at ${result.at}`,
    '',
    line(COLUMNS.map(([head]) => head)),
    ...rows.map((r) => line(COLUMNS.map(([, key]) => r[key]))),
    '',
    ...closing(result),
    '',
    failures.length ? `${failures.length} failure${failures.length === 1 ? '' : 's'}:` : 'no failures',
    ...failures.map((f) => `  ${f}`),
  ].join('\n');
}

/* Lines as a Markdown code block, which keeps their columns and renders nothing in them. */
export const fenced = (lines) => ['```text', ...lines.map((l) => l.replace(/```/g, '`\u200b``')), '```'];

/** The same, as Markdown for a workflow's job summary. */
export function summary(result, failures = result.failures) {
  const cell = (v) => String(v).replace(/\|/g, '\\|');
  const row = (cells) => `| ${cells.map(cell).join(' | ')} |`;
  const rows = countRows(result);
  return [
    '### MP page sweep',
    '',
    `\`${result.base}${ATLAS}\` at ${result.at}: ${failures.length ? `**${failures.length} failure${failures.length === 1 ? '' : 's'}**` : 'no failures'}.`,
    '',
    ...closing(result).map((l) => `- ${l}`),
    '',
    'Counted over every page of the run. The last six columns are how many of a state\'s MP pages show that section; '
      + 'a section with nothing collected yet is counted here and is not a failure.',
    '',
    row(COLUMNS.map(([head]) => head)),
    `|${COLUMNS.map((_, i) => (i ? ' ---: ' : ' --- ')).join('|')}|`,
    ...rows.map((r) => row(COLUMNS.map(([, key]) => (r.state === 'All' ? `**${r[key]}**` : r[key])))),
    ...(failures.length ? ['', 'Failures:', '', ...failures.map((f) => `- ${cell(f)}`)] : []),
    '',
  ].join('\n');
}

/** A sweep that could not run, as Markdown for a workflow's job summary: why, and the refusal's lines. */
export function cannotRunSummary(base, error) {
  return [
    '### MP page sweep',
    '',
    `\`${new URL(base).origin}${ATLAS}\` was **not swept**: ${error.message}`,
    ...(error.details?.length ? ['', ...fenced(error.details)] : []),
    '',
  ].join('\n');
}

/* ── the command line ─────────────────────────────────────────────────── */

export function parseArgs(argv) {
  const opts = { base: null, out: null, summary: null, expect: {}, states: null, concurrency: 4, direct: false };
  const args = [...argv];
  while (args.length) {
    const a = args.shift();
    const value = () => {
      if (!args.length) throw new CannotRun(`${a} needs a value`);
      return args.shift();
    };
    if (a === '--out') opts.out = value();
    else if (a === '--summary') opts.summary = value();
    else if (a === '--direct') opts.direct = true;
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
  if (!url || !/^https?:$/.test(url.protocol)) throw new CannotRun('usage: mp-pages.mjs <base URL> [--out file] [--summary file] [--expect name=n,...] [--states a,b] [--concurrency n] [--direct]');
  return opts;
}

/** The headless Chrome the sweep drives. */
async function launch(env) {
  const chrome = env.CHROME_PATH ?? CHROME_PATHS.find(existsSync);
  if (!chrome) throw new CannotRun('set CHROME_PATH to a Chrome or Chromium binary');
  return puppeteer.launch({ executablePath: chrome, headless: true, args: ['--no-sandbox'] });
}

/** What a command prints when it could not run: the reason, then its details, indented. */
export const cannotRunText = (name, error) => [`${name}: ${error.message}`, ...(error.details ?? []).map((l) => `  ${l}`)].join('\n');

async function main(argv, env) {
  const opts = parseArgs(argv);
  // under `npm --prefix frontend run`, the directory the command was typed in is INIT_CWD
  const at = (file) => resolve(env.INIT_CWD ?? process.cwd(), file);
  const gate = accessHeaders(env);
  const browser = await launch(env);
  console.log(`sweep: ${new URL(opts.base).origin} (${Object.keys(gate).length ? 'with' : 'without'} the Access service token), as "${USER_AGENT}", `
    + `${opts.direct ? 'the browser asking the host itself (--direct)' : 'the plain client asking the host for the browser'}`);
  try {
    const result = await sweep({ base: opts.base, browser, gate, direct: opts.direct, states: opts.states, concurrency: opts.concurrency, log: (m) => console.log(m) });
    const failures = [...result.failures, ...unmet(result.totals, opts.expect)];
    if (opts.out) writeFileSync(at(opts.out), JSON.stringify({ ...result, expect: opts.expect, failures }, null, 1) + '\n');
    if (opts.summary) appendFileSync(at(opts.summary), summary(result, failures));
    console.log(`\n${report(result, failures)}`);
    return failures.length ? 1 : 0;
  } catch (e) {
    // a refused sweep says why on the run's summary page too, not only in the step's log
    if (e instanceof CannotRun && opts.summary) appendFileSync(at(opts.summary), cannotRunSummary(opts.base, e));
    throw e;
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv.slice(2), process.env).then(
    (code) => process.exit(code),
    (e) => {
      console.error(e instanceof CannotRun ? cannotRunText('sweep', e) : e);
      process.exit(2);
    },
  );
}
