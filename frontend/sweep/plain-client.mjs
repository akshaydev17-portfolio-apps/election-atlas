// The Node end of the sweep's plain HTTP client (plain-client.py), and the way a
// browser page is made to ask a host through it.
//
// The pre-prod deploy's sweep was challenged by Cloudflare twice from a GitHub
// runner, while the same job's two plain-request checks (backend/smoke.py and
// tools/check_provenance.py: Python's urllib, named, with the service token) read
// the same host unchallenged (README, "The MP page sweep"). So the sweep's browser
// no longer asks the host anything itself. Every request a page makes to the host
// is stopped before it leaves the browser (Chrome's Fetch domain, the request
// interception puppeteer is built on), asked by that same kind of plain client, and
// answered to the page with what the host said: its status, its headers and its
// body, a redirect as a redirect, an error as an error, no answer as no answer. The
// browser still parses, runs and draws every page.
//
// The plain client only reads. A request with any method but GET or HEAD is refused
// in the browser and never sent (`withheld`): the pages make none of their own, and
// the ones Cloudflare's scripts make from inside a page are a report on the browser
// that the plain client must not hand in as its own (README, same section).
import { spawn } from 'node:child_process';
import { STATUS_CODES } from 'node:http';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const SCRIPT = fileURLToPath(new URL('./plain-client.py', import.meta.url));
/** The methods the plain client asks with. */
export const READS = ['GET', 'HEAD'];
/** How many requests the plain client has on the way at once; the rest wait their turn. */
export const AT_ONCE = 8;
/* Why a request got no answer, in plain-client.py's words, as Chrome names a failed request (Network.ErrorReason). */
const ERROR_REASONS = { refused: 'ConnectionRefused', reset: 'ConnectionReset', closed: 'ConnectionClosed', timeout: 'TimedOut', name: 'NameNotResolved', failed: 'Failed' };
const STDERR_KEPT = 2000;

const originOf = (url) => {
  try { return new URL(url).origin; } catch { return null; }
};

/** plain-client.py, started for one origin. */
export class PlainClient {
  #child;
  #waiting = new Map();
  #next = 0;
  #stderr = '';
  /** How many requests it has been given. */
  asked = 0;
  /** Why it is no longer running, or null while it is. */
  ended = null;

  /**
   * Start the client for `origin`. `headers` are sent with every request, and it
   * sends no other; `timeout` (milliseconds) is how long one request may take.
   * Rejects when Python cannot be started.
   */
  static async start({ origin, headers, timeout = 30000, python = 'python3' }) {
    const client = new PlainClient();
    const child = spawn(python, [SCRIPT], { stdio: ['pipe', 'pipe', 'pipe'] });
    client.#child = child;
    await new Promise((started, failed) => {
      child.once('spawn', started);
      child.once('error', (e) => failed(new Error(`${python} did not start (${e.message})`)));
    });
    child.stderr.setEncoding('utf8').on('data', (text) => { client.#stderr = (client.#stderr + text).slice(-STDERR_KEPT); });
    createInterface({ input: child.stdout }).on('line', (line) => {
      const { id, ...answer } = JSON.parse(line);
      client.#waiting.get(id)?.(answer);
      client.#waiting.delete(id);
    });
    child.once('close', (code) => {
      client.ended = `the plain client ended (exit ${code})${client.#stderr.trim() ? `: ${client.#stderr.trim().split('\n').at(-1)}` : ''}`;
      for (const answer of client.#waiting.values()) answer({ failed: 'failed', why: client.ended });
      client.#waiting.clear();
    });
    child.stdin.on('error', () => {}); // a client that has ended says so through `ended`
    child.stdin.write(`${JSON.stringify({ origin, headers, timeout: timeout / 1000, workers: AT_ONCE })}\n`);
    return client;
  }

  /**
   * Ask `url` with `method`. Resolves, and never rejects, with the host's answer,
   * { status, reason, headers: [[name, value]], body } (the body in base64), or with
   * { failed, why } when there was none.
   */
  ask(method, url) {
    this.asked++;
    if (this.ended) return Promise.resolve({ failed: 'failed', why: this.ended });
    return new Promise((answer) => {
      const id = ++this.#next;
      this.#waiting.set(id, answer);
      this.#child.stdin.write(`${JSON.stringify({ id, method, url })}\n`);
    });
  }

  /** End the client; what it was still asked is answered as failed. */
  async close() {
    if (this.ended) return;
    const closed = new Promise((done) => { this.#child.once('close', done); });
    this.#child.stdin.end();
    await closed;
  }
}

/** An answer of the plain client's, as the sweep prints and reads one: { status, headers, body } with the headers by lower-case name. */
export function answerFrom(answer) {
  if (answer.failed) return { status: 0, headers: {}, body: answer.why };
  const headers = {};
  for (const [name, value] of answer.headers) headers[name] = name in headers ? `${headers[name]}\n${value}` : value;
  return { status: answer.status, headers, body: Buffer.from(answer.body, 'base64').toString('utf8') };
}

/**
 * Have every request `page` makes to `origin` asked by `client` in the browser's
 * place. Requests to any other origin are not stopped at all.
 *
 *   answered({ method, url, id }, answer)  each request the client was given and what came of it;
 *                                          `id` is the browser's own id for the request
 *   withheld({ method, url })              each request that was not a read, and so was not sent
 */
export async function askThrough(page, { origin, client, answered = () => {}, withheld = () => {} }) {
  const cdp = await page.createCDPSession();
  // the page may be gone by the time its answer arrives: there is then nobody to tell
  const tell = (method, params) => cdp.send(method, params).catch(() => {});
  cdp.on('Fetch.requestPaused', async ({ requestId, networkId, request }) => {
    const { method, url } = request;
    if (originOf(url) !== origin) { await tell('Fetch.continueRequest', { requestId }); return; }
    if (!READS.includes(method)) {
      withheld({ method, url });
      await tell('Fetch.failRequest', { requestId, errorReason: 'BlockedByClient' });
      return;
    }
    const answer = await client.ask(method, url);
    answered({ method, url, id: networkId }, answer);
    if (answer.failed) { await tell('Fetch.failRequest', { requestId, errorReason: ERROR_REASONS[answer.failed] ?? 'Failed' }); return; }
    await cdp.send('Fetch.fulfillRequest', {
      requestId,
      responseCode: answer.status,
      responsePhrase: answer.reason || STATUS_CODES[answer.status] || 'Unknown',
      responseHeaders: answer.headers.map(([name, value]) => ({ name, value })),
      body: answer.body,
    }).catch(() => tell('Fetch.failRequest', { requestId, errorReason: 'Failed' })); // an answer Chrome will not take is no answer
  });
  await cdp.send('Fetch.enable', { patterns: [{ urlPattern: `${origin.replace(/[*?\\]/g, '\\$&')}/*` }] });
}
