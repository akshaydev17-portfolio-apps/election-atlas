#!/usr/bin/env node
// Does the sweep's plain client reach a host's sign-in gate from here, asked with no token?
//
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com
//   npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com --more 1000 --summary "$GITHUB_STEP_SUMMARY"
//
// (node --experimental-strip-types sweep/gate-probe.mjs …)
//
//   <base>             the gated host's origin
//   --summary <file>   append the result, as Markdown, to this file
//   --more <n>         then ask the same page <n> more times, as fast as a sweep asks
//                      (8 requests at a time), and count the answers
//
// It needs no service token and is given none, so a pull request's job can run it, and
// it needs no browser. It asks one page of the atlas (the first state page, the
// address the sweep opens first) once, as the plain client that asks the host for
// every page of a deploy's sweep (plain-client.py: Python's urllib, as
// backend/smoke.py and tools/check_provenance.py ask).
//
// A host behind Cloudflare Access redirects a request with no token to its sign-in
// page, so a client that gets the redirect reached the gate. A 401 or 403 that is not
// Access's own, or a challenge page, was given before it. It prints the verdict and
// the answer's status and headers, and what the body says unless the client reached
// the gate; then what that means for a deploy's sweep (CLOSING below).
//
// One request let through says little about the eleven thousand of a whole sweep.
// With --more the client asks again that many times at a sweep's pace, still with no
// token, so each request ends at the gate's redirect and none reaches the Worker; the
// probe prints how many reached the gate and the first answer that did not. The
// verdict is then "refused" if any was.
//
// It is informational: it exits 0 whatever the answers were, and 2 when it could not
// run (bad arguments, no Python). It cannot show what the gate makes of the service
// token, nor what the host answers the pages a sweep asks for behind the gate: only a
// pre-prod deploy has the token.
// It sends GET requests to the base URL's own origin only: the redirect to the
// sign-in page is read and not followed.
import { appendFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ATLAS, CannotRun, REFUSED, USER_AGENT, answerLines, cannotRunText, expectedStates, fenced, leadsTo } from './mp-pages.mjs';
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

/**
 * Ask the first state page of the atlas at `base` as the sweep's plain client, with
 * no token, and then `more` times again.
 * Returns { url, agent, answer, verdict, again, found }: `again` is what the further
 * requests were answered (askedByPlainClient), and `found` the verdict over all of
 * them: "refused" when any was refused before the gate.
 */
export async function probe({ base, timeout = 30000, more = 0, dataDir }) {
  const url = `${new URL(base).origin}${ATLAS}state/?${new URLSearchParams({ s: expectedStates(dataDir)[0].S })}`;
  const { answer, again } = await askedByPlainClient(url, timeout, more);
  const verdict = passage(answer);
  return { url, agent: USER_AGENT, answer, verdict, again, found: again?.verdicts.refused ? 'refused' : verdict };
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
  [
    `the sweep's plain client (Python's urllib) (user-agent "${result.agent}")`,
    `  ${'verdict'.padEnd(14)} ${VERDICTS[result.verdict]}`,
    ...answerLines(result.answer).filter((l) => result.verdict !== 'gate' || l.startsWith('answered')).map((l) => `  ${l}`),
  ],
  ...(result.again ? [againLines(result.again)] : []),
];

/** The printed result: the verdict and the answer, what the further requests were answered, then what it means. */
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
  const result = await probe({ base: opts.base, more: opts.more });
  // under `npm --prefix frontend run`, the directory the command was typed in is INIT_CWD
  if (opts.summary) appendFileSync(resolve(env.INIT_CWD ?? process.cwd(), opts.summary), summary(result));
  console.log(report(result));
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
