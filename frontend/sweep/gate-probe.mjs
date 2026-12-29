#!/usr/bin/env node
// Which clients reach a host's sign-in gate from here, asked with no token?
//
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com --more 1000 --summary "$GITHUB_STEP_SUMMARY"
//
// (node --experimental-strip-types sweep/gate-probe.mjs …)
//
//   <base>             the gated host's origin
//   --summary <file>   append the result, as Markdown, to this file
//   --more <n>         then ask the same page <n> more times as the plain client, as
//                      fast as a sweep asks (8 requests at a time), and count the answers
//   CHROME_PATH        a Chrome or Chromium binary (default: the usual install paths)
//
// It needs no service token and is given none, so a pull request's job can run it:
// it asks one page of the atlas (the first state page, the address the sweep opens
// first) once as each of three clients and reads only the host's first answer.
//
//   1. the sweep's plain client (plain-client.py: Python's urllib, as backend/smoke.py
//      and tools/check_provenance.py ask), which asks the host for every page of a
//      deploy's sweep;
//   2. the contrast: a plain request by Node's fetch under the same name, which was
//      challenged from a GitHub runner on 2026-12-29 (README, "The MP page sweep");
//   3. the browser asking the host itself, as the sweep does with --direct.
//
// A host behind Cloudflare Access redirects a request with no token to its sign-in
// page, so a client that gets the redirect reached the gate. A 401 or 403 that is not
// Access's own, or a challenge page, was given before it. For each client it prints
// the verdict and the answer's status and headers, and what the body says unless the
// client reached the gate; then what the plain client's answer means for a deploy's
// sweep (CLOSING below).
//
// One request let through says little about the eleven thousand of a whole sweep.
// With --more the plain client asks again that many times at a sweep's pace, still
// with no token, so each request ends at the gate's redirect and none reaches the
// Worker; the probe prints how many reached the gate and the first answer that did
// not. The verdict is then "refused" if any was.
//
// It is informational: it exits 0 whatever the answers were, and 2 when it could not
// run (bad arguments, no browser, no Python). It cannot show what the gate makes of
// the service token, nor what the host answers the pages a sweep asks for behind
// the gate: only a pre-prod deploy has the token.
// It sends GET requests to the base URL's own origin only: the redirect to the
// sign-in page is read and not followed.
import { appendFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ATLAS, CannotRun, REFUSED, USER_AGENT, answerLines, answerOf, cannotRunText, expectedStates, fenced, launch, leadsTo, prepare } from './mp-pages.mjs';
import { AT_ONCE, PlainClient, answerFrom } from './plain-client.mjs';

const VERDICTS = {
  gate: 'reached the sign-in gate, which asked for a sign-in',
  refused: 'refused before the sign-in gate',
  open: 'answered with no sign-in asked',
  unclear: 'no answer that says either way',
};

/** What an answer to a request with no token means for the client that got it: gate, refused, open or unclear. */
export function passage({ status, headers }) {
  const refused = REFUSED.includes(status);
  if (status >= 300 && status < 400 && /\/cdn-cgi\/access\/login(\/|$)/.test(leadsTo(headers.location))) return 'gate';
  if (refused && Object.keys(headers).some((k) => k.startsWith('cf-access-'))) return 'gate';
  if (headers['x-site-shell'] !== undefined) return 'open';
  if (refused || headers['cf-mitigated'] === 'challenge') return 'refused';
  return status >= 200 && status < 300 ? 'open' : 'unclear';
}

/*
 * One GET of `url` by the sweep's plain client: the answer, or status 0 and why
 * there was none. Then `more` further GETs of it, as many at a time as the client
 * asks at once: { asked, ms, verdicts: { gate: n, … }, first }, `first` being the
 * first answer that did not reach the gate; null when `more` is 0.
 */
async function askedByPlainClient(url, timeout, more) {
  const client = await PlainClient.start({ origin: new URL(url).origin, headers: { 'user-agent': USER_AGENT }, timeout }).catch((e) => {
    throw new CannotRun(`the plain client could not be started: ${e.message}`);
  });
  try {
    const answer = answerFrom(await client.ask('GET', url));
    if (!more) return { answer, again: null };
    const started = Date.now();
    const answers = (await Promise.all(Array.from({ length: more }, () => client.ask('GET', url)))).map(answerFrom);
    const verdicts = {};
    for (const a of answers) verdicts[passage(a)] = (verdicts[passage(a)] ?? 0) + 1;
    return { answer, again: { asked: more, ms: Date.now() - started, verdicts, first: answers.find((a) => passage(a) !== 'gate') ?? null } };
  } finally {
    await client.close();
  }
}

/* One GET of `url` by Node's fetch, following no redirect: the answer, or status 0 and why there was none. */
async function askedByFetch(url, timeout) {
  try {
    const res = await fetch(url, { headers: { 'user-agent': USER_AGENT }, redirect: 'manual', signal: AbortSignal.timeout(timeout) });
    return { status: res.status, headers: Object.fromEntries(res.headers), body: await res.text() };
  } catch (e) {
    return { status: 0, headers: {}, body: String(e?.cause?.message ?? e?.message ?? e) };
  }
}

/*
 * The host's first answer to `url` asked by a page of `browser`, made ready as the
 * sweep makes one with --direct, and the user agent the page asked with. A request
 * to any other origin, the sign-in page a redirect leads to included, is not sent.
 * The first answer is the host's because the page names itself: under Chrome's own
 * user agent Chrome can ask an address twice (an answer carrying `critical-ch`), and
 * the first thing reported is then Chrome's own restart, a 307, not the host's answer.
 */
async function askedByBrowser(browser, url, timeout) {
  const origin = new URL(url).origin;
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    await prepare(page, { origin });
    const agent = await page.evaluate(() => navigator.userAgent);
    await page.setRequestInterception(true);
    page.on('request', (req) => {
      let same = false;
      try { same = new URL(req.url()).origin === origin; } catch { /* not a URL of the host's */ }
      (same ? req.continue() : req.abort()).catch(() => {});
    });
    const answered = new Promise((done) => { page.on('response', (r) => { if (r.url() === url) done(r); }); });
    // the navigation ends in an error when the redirect's next hop is not sent: the answer wanted has arrived by then
    const went = page.goto(url, { waitUntil: 'domcontentloaded', timeout }).then(() => null, (e) => e);
    const res = await Promise.race([answered, went.then((e) => new Promise((done) => { setTimeout(() => done(e ?? new Error('no answer to the page\'s own address')), 500); }))]);
    if (res instanceof Error) return { agent, answer: { status: 0, headers: {}, body: String(res.message).split('\n')[0] } };
    const redirect = res.status() >= 300 && res.status() < 400;
    return { agent, answer: redirect ? { status: res.status(), headers: res.headers(), body: '' } : await answerOf(res, page) };
  } finally {
    await context.close().catch(() => {});
  }
}

/**
 * Ask the first state page of the atlas at `base` as each client, with no token,
 * and then `more` times again as the plain client.
 * Returns { url, clients: [{ key, name, agent, answer, verdict }], again, found }:
 * `again` is what the further requests were answered (askedByPlainClient), and
 * `found` the plain client's verdict, the one a deploy's sweep depends on:
 * "refused" when any of its requests was refused before the gate.
 */
export async function probe({ base, browser, timeout = 30000, more = 0, dataDir }) {
  const origin = new URL(base).origin;
  const url = `${origin}${ATLAS}state/?${new URLSearchParams({ s: expectedStates(dataDir)[0].S })}`;
  const { answer, again } = await askedByPlainClient(url, timeout, more);
  const clients = [
    { key: 'plain', name: 'the sweep\'s plain client (Python\'s urllib)', agent: USER_AGENT, answer },
    { key: 'fetch', name: 'a plain request by Node\'s fetch', agent: USER_AGENT, answer: await askedByFetch(url, timeout) },
    { key: 'browser', name: 'the browser asking the host itself (--direct)', ...await askedByBrowser(browser, url, timeout) },
  ].map((c) => ({ ...c, verdict: passage(c.answer) }));
  return { url, clients, again, found: again?.verdicts.refused ? 'refused' : clients[0].verdict };
}

const CLOSING = {
  gate: 'The sweep\'s plain client reached the sign-in gate from here: nothing in front of the gate refused what it asked, with no token.',
  refused: 'The sweep\'s plain client was refused before the sign-in gate from here, asked with no token. Whether it is refused with the token only a pre-prod deploy shows.',
  open: 'No sign-in was asked of the sweep\'s plain client: it was answered as if this address were behind no gate.',
  unclear: 'No readable result: the answer does not show whether the sweep\'s plain client reaches the sign-in gate from here.',
};

/* What the plain client's further requests were answered, as lines: how many each way, and the first that did not reach the gate. */
const againLines = ({ asked, ms, verdicts, first }) => [
  `the sweep's plain client, asked ${asked} more times, at most ${AT_ONCE} at a time, in ${(ms / 1000).toFixed(1)} s`,
  `  ${'verdicts'.padEnd(14)} ${Object.entries(verdicts).map(([v, n]) => `${n} ${VERDICTS[v]}`).join('; ')}`,
  ...(first ? [`  the first that did not reach the gate:`, ...answerLines(first).map((l) => `  ${l}`)] : []),
];

const blocks = (result) => [
  ...result.clients.map((c) => [
    `${c.name} (user-agent "${c.agent}")`,
    `  ${'verdict'.padEnd(14)} ${VERDICTS[c.verdict]}`,
    ...answerLines(c.answer).filter((l) => c.verdict !== 'gate' || l.startsWith('answered')).map((l) => `  ${l}`),
  ]),
  ...(result.again ? [againLines(result.again)] : []),
];

/** The printed result: each client's verdict and answer, then what the plain client's means. */
export function report(result) {
  return [`gate probe: ${result.url}, asked with no service token`, '', ...blocks(result).flatMap((b) => [...b, '']), CLOSING[result.found]].join('\n');
}

/** The same, as Markdown for a workflow's job summary. */
export function summary(result) {
  return [
    '### Sign-in gate probe',
    '',
    `\`${result.url}\`, asked with no service token: ${CLOSING[result.found]}`,
    '',
    ...fenced(blocks(result).flatMap((b, i) => [...(i ? [''] : []), ...b])),
    '',
  ].join('\n');
}

export function parseArgs(argv) {
  const opts = { base: null, summary: null, more: 0 };
  const args = [...argv];
  while (args.length) {
    const a = args.shift();
    if (a === '--summary') {
      if (!args.length) throw new CannotRun('--summary needs a value');
      opts.summary = args.shift();
    } else if (a === '--more') {
      opts.more = Number(args.shift());
      if (!Number.isInteger(opts.more) || opts.more < 0) throw new CannotRun('--more needs a whole number');
    } else if (a.startsWith('--')) throw new CannotRun(`unknown option ${a}`);
    else if (opts.base) throw new CannotRun(`one base URL, not "${opts.base}" and "${a}"`);
    else opts.base = a;
  }
  let url = null;
  try { url = new URL(opts.base ?? ''); } catch { /* reported below */ }
  if (!url || !/^https?:$/.test(url.protocol)) throw new CannotRun('usage: gate-probe.mjs <base URL> [--summary file] [--more n]');
  return opts;
}

async function main(argv, env) {
  const opts = parseArgs(argv);
  const browser = await launch(env);
  try {
    const result = await probe({ base: opts.base, browser, more: opts.more });
    // under `npm --prefix frontend run`, the directory the command was typed in is INIT_CWD
    if (opts.summary) appendFileSync(resolve(env.INIT_CWD ?? process.cwd(), opts.summary), summary(result));
    console.log(report(result));
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv.slice(2), process.env).then(
    () => process.exit(0),
    (e) => {
      console.error(e instanceof CannotRun ? cannotRunText('gate probe', e) : e);
      process.exit(2);
    },
  );
}
