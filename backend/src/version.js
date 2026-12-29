// Which version of the Worker gave an answer.
//
// deploy.yml tags each version it deploys with its commit (`wrangler deploy
// --tag`), and the version metadata binding, VERSION in wrangler.jsonc, hands
// the running version that tag. named() writes it into the x-atlas-commit
// header of every answer the Worker gives.
//
// Why: a deploy takes a few seconds to reach every machine of Cloudflare's, and
// until it has, a request can still be answered by the version before it. The
// deploy's smoke check (backend/smoke.py --commit) reads this header to know
// that the version it deployed is the one answering before it checks a page,
// and to take no answer another version gave.
//
// The name lives here and not in index.js: the Workers runtime takes every
// export of a Worker's main module for a handler and refuses to start one
// that exports a string.

/** The header in which every answer of the Worker names the commit it was deployed from. */
export const COMMIT_HEADER = "x-atlas-commit";

/**
 * `res` naming the commit this running version was deployed from. Every answer
 * is named, a 404 and a redirect too, so a check can tell which version gave
 * it. A version with no tag (local workerd, a deploy made by hand without one)
 * names nothing, and a tag that cannot be a header's value never costs the
 * answer.
 */
export function named(res, env) {
  const commit = env.VERSION?.tag;
  if (typeof commit !== "string" || commit === "") return res;
  try {
    const headers = new Headers(res.headers);
    headers.set(COMMIT_HEADER, commit);
    return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
  } catch (err) {
    console.error("the version's tag could not be written as a header, answering without it:", String(err));
    return res;
  }
}
