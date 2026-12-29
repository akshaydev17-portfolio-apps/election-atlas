#!/usr/bin/env node
// Is the sweep's browser let through Cloudflare to a host's sign-in gate, from here?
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
//   1. a plain request, named as the sweep names itself: how backend/smoke.py and
//      tools/check_provenance.py ask, and they are let through from a GitHub runner;
//   2. the browser with Chrome's own user agent, which in headless mode says
//      "HeadlessChrome": how the sweep asked until it named itself. The contrast;
//   3. the browser as the sweep opens every page (mp-pages.mjs `prepare`).
//
// A host behind Cloudflare Access redirects a request with no token to its sign-in
// page. That redirect is the answer wanted here: it is Access's, so the request
// passed everything Cloudflare runs in front of Access. A 401 or 403 that is not
// Access's own, or a challenge page, is Cloudflare refusing the client before the
// gate, and no service token would have helped it. For each client it prints the
// verdict and the answer's status and headers; for a refusal also what its body
// says and how to read it (mp-pages.mjs `answerLines`).
//
// It cannot show what the gate makes of the service token: only a pre-prod deploy,
// which has the token, shows that. And if what refuses a client sits behind the
// gate, every client here reaches the gate and the probe says so.
//
// It exits 1 when the sweep's browser (client 3) is refused before the gate, or is
// answered with no sign-in asked at all (the address is not behind a gate); 0 when
// it reaches the gate, and 0 too when the host gave it no answer that can be read
// either way, which it says; 2 when it could not run (bad arguments, no browser).
// It sends GET requests to the base URL's own origin only: the redirect to the
// sign-in page is read and not followed.
import { appendFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ATLAS, CannotRun, USER_AGENT, answerLines, answerOf, cannotRunText, expectedStates, launch, plainRequest, prepare, whoAnswered } from './mp-pages.mjs';

const VERDICTS = {
  gate: 'let through to the sign-in gate, which asked for a sign-in',
  refused: 'REFUSED before the sign-in gate',
  open: 'ANSWERED WITH NO SIGN-IN: this address is not behind a gate',
  unclear: 'no answer that says either way',
};

/** What an answer to a request with no token means for the client that got it: gate, refused, open or unclear. */
export function passage(answer) {
  const { by } = whoAnswered(answer);
  if (by === 'gate') return 'gate';
  if (by === 'challenge' || by === 'error' || by === 'unnamed') return 'refused';
  if (answer.status >= 200 && answer.status < 300) return 'open';
  return 'unclear';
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
 * Returns { url, clients: [{ name, agent, sweeps, answer, verdict }], verdict }:
 * `verdict` is the sweep's own browser's.
 */
export async function probe({ base, browser, timeout = 30000, dataDir }) {
  const origin = new URL(base).origin;
  const url = `${origin}${ATLAS}state/?${new URLSearchParams({ s: expectedStates(dataDir)[0].S })}`;
  const clients = [];
  const plain = await plainRequest(url, {}, timeout);
  clients.push({ name: 'a plain request, named as the sweep is', agent: USER_AGENT, sweeps: false, answer: plain });
  for (const [name, sweeps, dress] of [
    ['the browser, with Chrome\'s own user agent', false, async () => {}],
    ['the browser, as the sweep opens every page', true, (page) => prepare(page, { origin })],
  ]) clients.push({ name, sweeps, ...await askedByBrowser(browser, url, dress, timeout) });
  for (const c of clients) c.verdict = passage(c.answer);
  return { url, clients, verdict: clients.find((c) => c.sweeps).verdict };
}

const CLOSING = {
  gate: 'The sweep\'s browser is let through to the sign-in gate from here. What the gate makes of the service token only a pre-prod deploy shows.',
  refused: 'The sweep\'s browser is refused before the sign-in gate from here: a pre-prod deploy\'s sweep, asked from a runner like this one, would be refused the same way whatever its token.',
  open: 'The sweep\'s browser was answered with no sign-in asked: this address is not behind a gate.',
  unclear: 'The host gave the sweep\'s browser no answer that says whether it would be let through: nothing is shown either way.',
};

const blocks = (result) => result.clients.map((c) => [
  `${c.name} (user-agent "${c.agent}")`,
  `  ${'verdict'.padEnd(14)} ${VERDICTS[c.verdict]}`,
  ...answerLines(c.answer).filter((l) => c.verdict !== 'gate' || l.startsWith('answered')).map((l) => `  ${l}`),
]);

/** The printed result: each client's verdict and answer, then what it means for the sweep. */
export function report(result) {
  return [`gate probe: ${result.url}, asked with no service token`, '', ...blocks(result).flatMap((b) => [...b, '']), CLOSING[result.verdict]].join('\n');
}

/** The same, as Markdown for a workflow's job summary. */
export function summary(result) {
  return [
    '### Sign-in gate probe',
    '',
    `\`${result.url}\`, asked with no service token: ${result.verdict === 'gate' ? CLOSING.gate : `**${CLOSING[result.verdict]}**`}`,
    '',
    '```text',
    ...blocks(result).flatMap((b, i) => [...(i ? [''] : []), ...b]).map((l) => l.replace(/```/g, '`\u200b``')),
    '```',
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
    return ['refused', 'open'].includes(result.verdict) ? 1 : 0;
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv.slice(2), process.env).then(
    (code) => process.exit(code),
    (e) => {
      console.error(e instanceof CannotRun ? cannotRunText('gate probe', e) : e);
      process.exit(2);
    },
  );
}
