#!/usr/bin/env node
// Which clients reach a host's sign-in gate from here, asked with no token?
//
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com --summary "$GITHUB_STEP_SUMMARY"
//
// (node --experimental-strip-types sweep/gate-probe.mjs …)
//
//   <base>             the gated host's origin
//   --summary <file>   append the result, as Markdown, to this file
//   CHROME_PATH        a Chrome or Chromium binary (default: the usual install paths)
//
// It needs no service token and is given none, so a pull request's job can run it:
// it asks one page of the atlas (the first state page, the address the sweep opens
// first) once as each of three clients and reads only the host's first answer.
//
//   1. a plain request, named as the sweep names itself, as backend/smoke.py and
//      tools/check_provenance.py ask;
//   2. the contrast: the browser with Chrome's own user agent, which in headless mode
//      says "HeadlessChrome", as the sweep asked until it named itself;
//   3. the browser as the sweep opens every page (mp-pages.mjs `prepare`).
//
// A host behind Cloudflare Access redirects a request with no token to its sign-in
// page, so a client that gets the redirect reached the gate. A 401 or 403 that is not
// Access's own, or a challenge page, was given before it. For each client it prints
// the verdict and the answer's status and headers, and what the body says unless the
// client reached the gate; then which case the three answers make (CLOSING below).
// Only the contrast refused while the sweep's browser reaches the gate confirms that
// the user agent is what was refused.
//
// It is informational: it exits 0 whatever the answers were, and 2 when it could not
// run (bad arguments, no browser). It cannot show what the gate makes of the service
// token: only a pre-prod deploy has it.
// It sends GET requests to the base URL's own origin only: the redirect to the
// sign-in page is read and not followed.
import { appendFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ATLAS, CannotRun, REFUSED, USER_AGENT, answerLines, answerOf, cannotRunText, expectedStates, fenced, launch, leadsTo, prepare } from './mp-pages.mjs';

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

/** Which case the clients' verdicts, { plain, contrast, sweep }, make: a key of CLOSING. */
export function caseOf({ plain, contrast, sweep }) {
  if (sweep === 'refused') return 'refused';
  if (sweep === 'gate' && contrast === 'refused') return 'confirmed';
  const all = [plain, contrast, sweep];
  if (all.every((v) => v === 'gate')) return 'undecided';
  return all.includes('open') ? 'open' : 'unclear';
}

/* One GET of `url` with no browser, following no redirect: the answer, or status 0 and why there was none. */
async function plainRequest(url, timeout) {
  try {
    const res = await fetch(url, { headers: { 'user-agent': USER_AGENT }, redirect: 'manual', signal: AbortSignal.timeout(timeout) });
    return { status: res.status, headers: Object.fromEntries(res.headers), body: await res.text() };
  } catch (e) {
    return { status: 0, headers: {}, body: String(e?.cause?.message ?? e?.message ?? e) };
  }
}

/*
 * The host's first answer to `url` asked by a page of `browser` that `dress` has
 * made ready, and the user agent the page asked with. A request to any other origin,
 * the sign-in page a redirect leads to included, is not sent.
 */
async function askedByBrowser(browser, url, dress, timeout) {
  const origin = new URL(url).origin;
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    await dress(page);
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
 * Ask the first state page of the atlas at `base` as each client, with no token.
 * Returns { url, clients: [{ key, name, agent, answer, verdict }], found }: `found`
 * is the case the three verdicts make (caseOf).
 */
export async function probe({ base, browser, timeout = 30000, dataDir }) {
  const origin = new URL(base).origin;
  const url = `${origin}${ATLAS}state/?${new URLSearchParams({ s: expectedStates(dataDir)[0].S })}`;
  const clients = [
    { key: 'plain', name: 'a plain request, named as the sweep is', agent: USER_AGENT, answer: await plainRequest(url, timeout) },
    { key: 'contrast', name: 'the browser, with Chrome\'s own user agent', ...await askedByBrowser(browser, url, async () => {}, timeout) },
    { key: 'sweep', name: 'the browser, as the sweep opens every page', ...await askedByBrowser(browser, url, (page) => prepare(page, { origin }), timeout) },
  ].map((c) => ({ ...c, verdict: passage(c.answer) }));
  return { url, clients, found: caseOf(Object.fromEntries(clients.map((c) => [c.key, c.verdict]))) };
}

const CLOSING = {
  confirmed: 'Under Chrome\'s own user agent the browser was refused before the sign-in gate, and as the sweep opens pages it reached the gate: '
    + 'the user-agent explanation is confirmed at the edge from here.',
  undecided: 'All three clients reached the sign-in gate: nothing refused a headless browser with no token from here, '
    + 'so the user-agent explanation is neither confirmed nor ruled out.',
  refused: 'The sweep\'s browser was refused before the sign-in gate from here, under the user agent the sweep sends.',
  open: 'No sign-in was asked of at least one client: it was answered as if this address were behind no gate.',
  unclear: 'No readable result: the answers do not show whether the user agent decides who reaches the sign-in gate from here.',
};

const blocks = (result) => result.clients.map((c) => [
  `${c.name} (user-agent "${c.agent}")`,
  `  ${'verdict'.padEnd(14)} ${VERDICTS[c.verdict]}`,
  ...answerLines(c.answer).filter((l) => c.verdict !== 'gate' || l.startsWith('answered')).map((l) => `  ${l}`),
]);

/** The printed result: each client's verdict and answer, then which case they make. */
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
  const opts = { base: null, summary: null };
  const args = [...argv];
  while (args.length) {
    const a = args.shift();
    if (a === '--summary') {
      if (!args.length) throw new CannotRun('--summary needs a value');
      opts.summary = args.shift();
    } else if (a.startsWith('--')) throw new CannotRun(`unknown option ${a}`);
    else if (opts.base) throw new CannotRun(`one base URL, not "${opts.base}" and "${a}"`);
    else opts.base = a;
  }
  let url = null;
  try { url = new URL(opts.base ?? ''); } catch { /* reported below */ }
  if (!url || !/^https?:$/.test(url.protocol)) throw new CannotRun('usage: gate-probe.mjs <base URL> [--summary file]');
  return opts;
}

async function main(argv, env) {
  const opts = parseArgs(argv);
  const browser = await launch(env);
  try {
    const result = await probe({ base: opts.base, browser });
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
