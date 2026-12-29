// election-atlas Worker.
//
// The atlas is a static export (frontend/, Next.js) under /elections/india/,
// served by Cloudflare's asset layer without invoking this script. The script runs
// for the paths listed in wrangler.jsonc `assets.run_worker_first`, and for any
// routed path the assets do not have:
//
//   /elections<anything>, /work/election-atlas<anything> that is not the prefix
//   or under it (/electionsfoo, /elections.html, /work/election-atlasfoo)
//     Passed to the origin untouched (fetch(request)). The zone routes are
//     elections* and work/election-atlas*, the only patterns that also match
//     /elections?x (a route matches the whole URL, query included, and cannot
//     contain a query), so they catch these unrelated paths too. Most are not
//     in run_worker_first: the assets lookup runs first, finds nothing, and the
//     Worker runs. The few the assets would answer with the country list
//     (/elections.html, /elections%2F…) are listed there.
//
//   /elections/india/data/state-legislation/*
//     The state bill PDFs there live in the R2 bucket election-atlas-docs under the
//     same path relative to the atlas root (data/state-legislation/IN-XX/bills/
//     documents/<hash>-bills.pdf); they are streamed from R2 with Range support.
//     Every other file under that prefix (the bill index and manifest JSON) is a
//     static asset and falls through to it.
//
//   /elections/india/data/mp/*
//     The MP documents the scheduled Harvesters publish to this environment's
//     bucket (mpdocs.js): the manifest that names the current set, and each
//     document under a name that holds its hash. With no manifest published yet
//     the manifest's address answers 204 and the MP page shows what it showed
//     before there was a roster.
//
//   /work/election-atlas, /work/election-atlas/*
//     The atlas's old address. Every URL there answers a permanent redirect (308)
//     to the same path under /elections/india/, query kept, so old links, deep
//     links and bill PDF URLs keep working.
//
//   /elections/, /elections, /elections/page/*
//     The country list (frontend/landing/, written by backend/build_site.py):
//     /elections/?page=N serves page N's prerendered HTML (the asset
//     /elections/page/N/), and page 1 for no page or one the list does not have
//     (the page's script then drops it from the address). /elections answers a
//     permanent redirect (308) to /elections/, and /elections/page/N/ to
//     /elections/?page=N, query kept, so the list has one address per page.
//     The cards, search index, pictures and font under /elections/ stay plain
//     static assets.
//
//   /elections/release-notes/
//     The atlas's release notes, for visitors. The page as built says there are
//     none yet; the notes the switch store holds for visitors are written into
//     it here (release-notes.js), read through the tool's provider (flags.js).
//     They are the approved lines of each release and the line of each feature
//     whose switch is on in this environment: a switch that is off never
//     appears, and no switch is named. They are drawn as the provider's blocks:
//     each version under its heading, then what came before versions. A store
//     that cannot be read gives the page as built.
//
//   /elections/india/, state/, mp/, mla/ (the four pages), /elections/ and
//   /elections/release-notes/
//     Served from the assets, then passed through site-shell's compose() (the
//     SHELL service binding, akshaydev17-portfolio-apps/site-themes shell/), which adds the
//     shared site theme to the page's <head> as it streams out and fills a
//     page's <site-slot name="site-path"> with the site path. The state, MP and
//     MLA pages first get their crumbs for the request's query written into
//     that slot (sitepath.js). It fails open: with site-shell missing,
//     unreachable or throwing, the page is served exactly as built. The shared
//     files the composed page links live at /_site/*, which is routed to
//     site-shell itself, not to this Worker.
//
// Every answer this script gives carries the commit it was deployed from, in the
// x-atlas-commit header (version.js): the tag `wrangler deploy --tag` gave
// the version, read from the VERSION binding. A deploy takes a few seconds to
// reach every machine of Cloudflare's, and until it has, a request can still be
// answered by the version before it, which may hold neither a new page nor a
// new rule. So the deploy's smoke check (backend/smoke.py --commit) checks no
// page before this header names the commit it deployed, and takes no answer
// that names another. A path handed to the origin is not this script's answer
// and carries no such header; nor does a file the assets serve without running
// the script.

import { switches } from "./flags.js";
import { MP_PREFIX, serveMpDoc } from "./mpdocs.js";
import { NOTES_PATH, withNotes } from "./release-notes.js";
import { tailFiles, tailFor, tailQuery, withTail } from "./sitepath.js";
import { named } from "./version.js";

const ATLAS_ROOT = "/elections/india/";
const OLD_ROOT = "/work/election-atlas";
const LIST_ROOT = "/elections/";
const LIST_PAGES = `${LIST_ROOT}page/`;
const DOCS_PREFIX = `${ATLAS_ROOT}data/state-legislation/`;
const PREFIXES = [LIST_ROOT.slice(0, -1), OLD_ROOT];

/**
 * The Worker, reading the switches `file` declares. The deployed Worker is
 * given none and reads this build's flags.json (flags.js); a test hands it a
 * declaration of its own, so a switch that exists only for a test never ships.
 */
export function atlasWorker(file) {
  return {
    async fetch(request, env) {
      const url = new URL(request.url);
      if (notOurs(url.pathname)) return fetch(request);
      return named(await answer(request, env, url, file), env);
    },
  };
}

export default atlasWorker();

/** This Worker's answer to a request for one of its own paths. */
async function answer(request, env, url, file) {
  const moved = movedTo(url);
  if (moved) return Response.redirect(moved, 308);
  if (url.pathname.startsWith(DOCS_PREFIX) && url.pathname.endsWith(".pdf")) {
    return servePdf(request, env, url);
  }
  if (url.pathname.startsWith(MP_PREFIX)) return serveMpDoc(request, env, url);
  if (url.pathname === LIST_ROOT) {
    const [res, refetch] = await listPage(request, env, url);
    return withShell(res, env, refetch, "atlas", (page) => page);
  }
  if (url.pathname === NOTES_PATH) {
    const page = () => notesPage(request, env, file);
    return withShell(await page(), env, page, "atlas", (res) => res);
  }
  const page = () => env.ASSETS.fetch(request);
  return withShell(await page(), env, page, "atlas", (res) => withCrumbs(res, env, url));
}

/**
 * Whether a path only shares the text of a prefix (/electionsfoo,
 * /work/election-atlas.html) without being the prefix or under it: such a path
 * belongs to the origin.
 */
export function notOurs(pathname) {
  return PREFIXES.some((p) => pathname.startsWith(p) && pathname !== p && !pathname.startsWith(`${p}/`));
}

/**
 * The page of the country list a query asks for: N for ?page=N, a whole number
 * from 2 up; 1 for anything else. Whether page N exists is the assets' answer.
 */
export function listPageNumber(search) {
  const raw = new URLSearchParams(search).get("page");
  return raw !== null && /^[1-9]\d*$/.test(raw) ? Number(raw) : 1;
}

/** The asset behind /elections/?page=N, and its fetch (page 1 when page N is not built). */
async function listPage(request, env, url) {
  const n = listPageNumber(url.search);
  const asset = (path) => () => env.ASSETS.fetch(new Request(new URL(path, url), request));
  if (n > 1) {
    const fetchN = asset(`${LIST_PAGES}${n}/`);
    const res = await fetchN();
    if (res.status !== 404) return [res, fetchN];
  }
  const fetch1 = asset(LIST_ROOT);
  return [await fetch1(), fetch1];
}

/**
 * The release-notes page with this environment's notes written into it. The
 * page is one file and the notes change without a deploy, so the answer carries
 * no validator: a browser must never revalidate it into a 304 on the file's
 * own etag. When the notes cannot be read the page is served as built, which
 * says there are none.
 */
async function notesPage(request, env, file) {
  const res = await env.ASSETS.fetch(request);
  const type = res.headers.get("content-type") || "";
  if (res.status !== 200 || !type.startsWith("text/html")) return res;
  let notes = null;
  try {
    notes = await switches(env, file).provider.releaseNotes();
  } catch (err) {
    console.error("release notes: could not be read, serving the page as built:", String(err));
  }
  const headers = new Headers(res.headers);
  for (const name of ["content-length", "etag", "last-modified"]) headers.delete(name);
  return new Response(withNotes(await res.text(), notes), { status: res.status, statusText: res.statusText, headers });
}

/**
 * Passes an HTML page, readied by `prepare`, through site-shell's compose(),
 * failing open: with no binding, or when site-shell is missing, unreachable or
 * throws, the visitor gets the page exactly as built. The page's body went to
 * site-shell with the call, so the fallback fetches the page again (a static
 * asset, so free); returning `res` there would answer 500 ("Body has already
 * been used").
 * That copy carries no validator, like a composed page, so the browser never
 * revalidates it into a 304 once site-shell is back.
 */
async function withShell(res, env, refetch, app, prepare) {
  const type = res.headers.get("content-type") || "";
  if (!env.SHELL || res.status !== 200 || !type.startsWith("text/html")) return res;
  try {
    return await env.SHELL.compose(await prepare(res), { app });
  } catch (err) {
    console.error("site-shell: compose failed, serving the page as built:", String(err));
    const page = await refetch();
    const headers = new Headers(page.headers);
    headers.delete("etag");
    headers.delete("last-modified");
    return new Response(page.body, { status: page.status, statusText: page.statusText, headers });
  }
}

/**
 * The page with its site path crumbs for this request written into its slot
 * (sitepath.js), read from the same data files the page reads. The national
 * page, whose crumb is fixed, is returned untouched.
 */
async function withCrumbs(res, env, url) {
  const query = tailQuery(url);
  if (!query) return res;
  const files = tailFiles(query);
  const docs = Object.fromEntries(await Promise.all(files.map(async (f) => [f, await readData(env, url, f)])));
  const headers = new Headers(res.headers);
  headers.delete("content-length");
  const html = withTail(await res.text(), tailFor(query, docs));
  return new Response(html, { status: res.status, statusText: res.statusText, headers });
}

/** A data file from the assets, parsed; null when it is missing or not JSON. */
async function readData(env, url, file) {
  try {
    const res = await env.ASSETS.fetch(new URL(`${ATLAS_ROOT}data/${file}`, url));
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

/**
 * Where a redirected URL lives now: /work/election-atlas[/rest][?query] is
 * /elections/india/[rest][?query] on the same host; /elections is /elections/,
 * and a prerendered list page /elections/page/N/ is /elections/?page=N (any
 * other path under /elections/page/ is /elections/), query kept. null for any
 * other URL.
 */
export function movedTo(url) {
  const { pathname } = url;
  if (pathname === LIST_ROOT.slice(0, -1)) return `${url.origin}${LIST_ROOT}${url.search}`;
  if (pathname.startsWith(LIST_PAGES) || pathname === LIST_PAGES.slice(0, -1)) {
    const n = /^\/elections\/page\/([1-9]\d*)\/?$/.exec(pathname)?.[1];
    const query = new URLSearchParams(url.search);
    query.delete("page");
    if (n && n !== "1") query.set("page", n);
    const search = query.toString();
    return `${url.origin}${LIST_ROOT}${search ? `?${search}` : ""}`;
  }
  if (pathname !== OLD_ROOT && !pathname.startsWith(`${OLD_ROOT}/`)) return null;
  const rest = pathname.slice(OLD_ROOT.length).replace(/^\//, "");
  return `${url.origin}${ATLAS_ROOT}${rest}${url.search}`;
}

/** The R2 key for a PDF URL, or null when the path is not a plain relative key. */
export function r2Key(pathname) {
  let key;
  try {
    key = decodeURIComponent(pathname.slice(ATLAS_ROOT.length));
  } catch {
    return null;
  }
  if (key.split("/").some((seg) => seg === "" || seg === "." || seg === "..")) return null;
  return key;
}

/**
 * A single-range "Range: bytes=…" header as an R2 range: `{ offset, length }`,
 * `{ offset }` (to the end) or `{ suffix }` (the last N bytes); null for anything
 * else (no header, several ranges, a malformed one), which is served whole.
 */
export function parseRange(header) {
  const m = /^bytes=(\d*)-(\d*)$/.exec((header || "").trim());
  if (!m || (m[1] === "" && m[2] === "")) return null;
  if (m[1] === "") return { suffix: Number(m[2]) };
  const offset = Number(m[1]);
  if (m[2] === "") return { offset };
  const last = Number(m[2]);
  return last < offset ? null : { offset, length: last - offset + 1 };
}

/** Where an R2 range falls in an object of `size` bytes. */
export function byteSpan(range, size) {
  if (!range) return { offset: 0, length: size };
  if ("suffix" in range) {
    const length = Math.min(range.suffix, size);
    return { offset: size - length, length };
  }
  const offset = range.offset ?? 0;
  const length = Math.min(range.length ?? size - offset, size - offset);
  return { offset, length };
}

async function servePdf(request, env, url) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response("Method Not Allowed", { status: 405, headers: { allow: "GET, HEAD" } });
  }
  const key = r2Key(url.pathname);
  if (key === null) return new Response("Not Found", { status: 404 });

  let range = request.method === "GET" ? parseRange(request.headers.get("range")) : null;
  let object;
  try {
    object = request.method === "HEAD"
      ? await env.DOCS.head(key)
      : await env.DOCS.get(key, range ? { range } : {});
  } catch (err) {
    // R2 refuses a range that runs past the end: clamp it to the object, or
    // answer 416 when it starts past the end.
    if (!range) throw err;
    const head = await env.DOCS.head(key);
    if (head === null) return new Response("Not Found", { status: 404 });
    const span = byteSpan(range, head.size);
    if (span.length <= 0 || span.offset >= head.size) {
      return new Response("Range Not Satisfiable", {
        status: 416, headers: { "content-range": `bytes */${head.size}` },
      });
    }
    range = { offset: span.offset, length: span.length };
    object = await env.DOCS.get(key, { range });
  }
  if (object === null) return new Response("Not Found", { status: 404 });

  const headers = new Headers();
  object.writeHttpMetadata(headers);
  headers.set("content-type", "application/pdf");
  headers.set("etag", object.httpEtag);
  headers.set("accept-ranges", "bytes");
  headers.set("cache-control", "public, max-age=86400");

  if (request.method === "HEAD") {
    headers.set("content-length", String(object.size));
    return new Response(null, { status: 200, headers });
  }
  if (range) {
    const { offset, length } = byteSpan(range, object.size);
    if (length <= 0) {
      return new Response("Range Not Satisfiable", {
        status: 416, headers: { "content-range": `bytes */${object.size}` },
      });
    }
    headers.set("content-range", `bytes ${offset}-${offset + length - 1}/${object.size}`);
    headers.set("content-length", String(length));
    return new Response(object.body, { status: 206, headers });
  }
  headers.set("content-length", String(object.size));
  return new Response(object.body, { status: 200, headers });
}
