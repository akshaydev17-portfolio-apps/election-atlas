// The MP documents: what the scheduled Harvesters publish to this environment's
// R2 bucket (harvest/publish.py), served to the MP page.
//
//   /elections/india/data/mp/v1/manifest.json
//     The current set: which document of each kind is the published one. It is
//     the one name that is written over, so it is cached for five minutes.
//     While the bucket holds none (no Harvester has published to this
//     environment yet) the answer is 204, No Content: that is a state the page
//     expects and falls back from, not a failure, and the page sweep and the
//     smoke checks count any answer from 400 up as one.
//
//   /elections/india/data/mp/v1/<kind>.<12 hex>.json
//     A document. Its name ends in the hash of its bytes and is never written
//     over, so it is cached for a year. One the bucket does not hold is 404.
//     A kind is a name (`roster`, `bills`), a name and a part
//     (`attendance.open`), or, for a document there is one of for each seat, a
//     name, the seat's id on the map and a part (`questions/S19_11.past`):
//     harvest/mpdocs.py, KIND.
//
//   /elections/india/data/mp/v1/fund/<seat id>.<12 hex>.json
//     One seat's part of a record that is kept seat by seat (harvest/sets.py):
//     the fund record. The document of the kind `fund` that the manifest names
//     is the index of these. Named and cached as a document is.
//
// The key in the bucket is the path relative to the atlas root, the rule the
// bill PDFs follow (index.js, r2Key). Nothing else under data/mp/ is served:
// any other path is 404 without the bucket being asked, the manifests kept for
// a rollback included, which only the job reads.

export const MP_PREFIX = "/elections/india/data/mp/";
const ROOT = "/elections/india/";
const MANIFEST = "data/mp/v1/manifest.json";
const DOCUMENT = /^data\/mp\/v1\/[a-z][a-z0-9-]*(?:\/[A-Z][0-9]{2}_[0-9]+)?(?:\.[a-z]+)?\.[0-9a-f]{12}\.json$/;

/** The bucket key for a path under MP_PREFIX, or null when it is not one this Worker serves. */
export function mpKey(pathname) {
  if (!pathname.startsWith(MP_PREFIX)) return null;
  const key = pathname.slice(ROOT.length);
  return key === MANIFEST || DOCUMENT.test(key) ? key : null;
}

export async function serveMpDoc(request, env, url) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response("Method Not Allowed", { status: 405, headers: { allow: "GET, HEAD" } });
  }
  const key = mpKey(url.pathname);
  if (key === null) return new Response("Not Found", { status: 404 });
  const current = key === MANIFEST;
  const object = request.method === "HEAD" ? await env.DOCS.head(key) : await env.DOCS.get(key);
  if (object === null) {
    return current
      ? new Response(null, { status: 204, headers: { "cache-control": "public, max-age=300" } })
      : new Response("Not Found", { status: 404 });
  }
  const headers = new Headers({
    "content-type": "application/json; charset=utf-8",
    "content-length": String(object.size),
    etag: object.httpEtag,
    "cache-control": current ? "public, max-age=300" : "public, max-age=31536000, immutable",
    "x-content-type-options": "nosniff",
  });
  return new Response(request.method === "HEAD" ? null : object.body, { status: 200, headers });
}
