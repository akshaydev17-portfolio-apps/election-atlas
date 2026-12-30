// node --experimental-strip-types --test backend/src/test_index.mjs
import assert from "node:assert/strict";
import test from "node:test";
import worker, * as main from "./index.js";
import { byteSpan, listPageNumber, movedTo, notOurs, parseRange, r2Key } from "./index.js";
import { COMMIT_HEADER } from "./version.js";
import { mpKey } from "./mpdocs.js";
import { tailFiles, tailFor, tailQuery, withTail } from "./sitepath.js";

const PDF = "/elections/india/data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf";

test("a PDF URL maps to its key relative to the atlas root", () => {
  assert.equal(r2Key(PDF), "data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf");
});

test("dot segments and broken escapes never reach R2", () => {
  assert.equal(r2Key("/elections/india/data/state-legislation/%2e%2e/x.pdf"), null);
  assert.equal(r2Key("/elections/india/data/state-legislation//x.pdf"), null);
  assert.equal(r2Key("/elections/india/data/state-legislation/%E0%A4.pdf"), null);
});

test("byteSpan covers offset, open-ended and suffix ranges", () => {
  assert.deepEqual(byteSpan({ offset: 0, length: 100 }, 1000), { offset: 0, length: 100 });
  assert.deepEqual(byteSpan({ offset: 900 }, 1000), { offset: 900, length: 100 });
  assert.deepEqual(byteSpan({ suffix: 50 }, 1000), { offset: 950, length: 50 });
  assert.deepEqual(byteSpan({ suffix: 5000 }, 1000), { offset: 0, length: 1000 });
});

test("parseRange reads one byte range and refuses the rest", () => {
  assert.deepEqual(parseRange("bytes=0-99"), { offset: 0, length: 100 });
  assert.deepEqual(parseRange("bytes=100-"), { offset: 100 });
  assert.deepEqual(parseRange("bytes=-500"), { suffix: 500 });
  assert.equal(parseRange("bytes=0-1,5-6"), null);
  assert.equal(parseRange("bytes=9-3"), null);
  assert.equal(parseRange("items=0-1"), null);
  assert.equal(parseRange(null), null);
});

function fakeR2(objects) {
  const meta = (key, body) => ({
    size: body.length, httpEtag: `"${key}"`, writeHttpMetadata: () => {},
  });
  return {
    async head(key) { return key in objects ? meta(key, objects[key]) : null; },
    async get(key, opts = {}) {
      if (!(key in objects)) return null;
      const body = objects[key];
      const r = opts.range;
      if (!r) return { ...meta(key, body), body };
      const { offset, length } = byteSpan(r, body.length);
      if (offset >= body.length) throw new Error("range not satisfiable");
      return { ...meta(key, body), body: body.slice(offset, offset + length) };
    },
  };
}

const env = (objects) => ({
  DOCS: fakeR2(objects),
  ASSETS: { fetch: async (req) => new Response(`asset ${new URL(req.url).pathname}`) },
});
const KEY = "data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf";
const BYTES = new TextEncoder().encode("%PDF-1.7 0123456789");

test("a PDF streams whole, with its length", async () => {
  const res = await worker.fetch(new Request(`https://x${PDF}`), env({ [KEY]: BYTES }));
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "application/pdf");
  assert.equal(res.headers.get("accept-ranges"), "bytes");
  assert.equal(res.headers.get("content-length"), String(BYTES.length));
});

test("a Range request gets 206 with Content-Range", async () => {
  const req = new Request(`https://x${PDF}`, { headers: { range: "bytes=0-7" } });
  const res = await worker.fetch(req, env({ [KEY]: BYTES }));
  assert.equal(res.status, 206);
  assert.equal(res.headers.get("content-range"), `bytes 0-7/${BYTES.length}`);
  assert.equal(await res.text(), "%PDF-1.7");
});

test("a suffix range gets the last bytes", async () => {
  const req = new Request(`https://x${PDF}`, { headers: { range: "bytes=-4" } });
  const res = await worker.fetch(req, env({ [KEY]: BYTES }));
  assert.equal(res.status, 206);
  assert.equal(res.headers.get("content-range"), `bytes ${BYTES.length - 4}-${BYTES.length - 1}/${BYTES.length}`);
  assert.equal(await res.text(), "6789");
});

test("a range past the end is 416", async () => {
  const req = new Request(`https://x${PDF}`, { headers: { range: "bytes=999-" } });
  const res = await worker.fetch(req, env({ [KEY]: BYTES }));
  assert.equal(res.status, 416);
  assert.equal(res.headers.get("content-range"), `bytes */${BYTES.length}`);
});

test("a PDF missing from R2 is 404", async () => {
  const res = await worker.fetch(new Request(`https://x${PDF}`), env({}));
  assert.equal(res.status, 404);
});

test("the bill index JSON and every page fall through to the static assets", async () => {
  for (const path of ["/elections/india/data/state-legislation/IN-AP/bills/index.json", "/elections/india/state/"]) {
    const res = await worker.fetch(new Request(`https://x${path}`), env({}));
    assert.equal(await res.text(), `asset ${path}`);
  }
});

const call = (url, init) => worker.fetch(new Request(url, init), env({ [KEY]: BYTES }));

test("the old address answers 308 to the same path under /elections/india/, query kept", async () => {
  const cases = [
    ["https://x/work/election-atlas", "https://x/elections/india/"],
    ["https://x/work/election-atlas/", "https://x/elections/india/"],
    ["https://x/work/election-atlas/state/?s=IN-UP&y=2024&t=stands", "https://x/elections/india/state/?s=IN-UP&y=2024&t=stands"],
    ["https://x/work/election-atlas/mp?s=IN-PB&c=bhatinda", "https://x/elections/india/mp?s=IN-PB&c=bhatinda"],
    ["https://x/work/election-atlas/data/manifest.json", "https://x/elections/india/data/manifest.json"],
    ["https://x/work/election-atlas/data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf",
     `https://x${PDF}`],
  ];
  for (const [from, to] of cases) {
    const res = await call(from);
    assert.equal(res.status, 308, from);
    assert.equal(res.headers.get("location"), to, from);
  }
});

test("a HEAD or ranged request to the old address is redirected too, never served", async () => {
  const res = await call("https://x/work/election-atlas/data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf",
    { method: "HEAD", headers: { range: "bytes=0-7" } });
  assert.equal(res.status, 308);
});

test("/elections answers 308 to the country list at /elections/, query kept", async () => {
  const cases = [
    ["https://x/elections", "https://x/elections/"],
    ["https://x/elections?page=2", "https://x/elections/?page=2"],
  ];
  for (const [from, to] of cases) {
    const res = await call(from);
    assert.equal(res.status, 308, from);
    assert.equal(res.headers.get("location"), to, from);
  }
});

test("a prerendered list page's own path answers 308 to /elections/?page=N", async () => {
  const cases = [
    ["https://x/elections/page/2/", "https://x/elections/?page=2"],
    ["https://x/elections/page/12", "https://x/elections/?page=12"],
    ["https://x/elections/page/3/?q=x", "https://x/elections/?q=x&page=3"],
    ["https://x/elections/page/1/", "https://x/elections/"],
    ["https://x/elections/page/0/", "https://x/elections/"],
    ["https://x/elections/page/abc/", "https://x/elections/"],
    ["https://x/elections/page/2/index.html", "https://x/elections/"],
    ["https://x/elections/page/", "https://x/elections/"],
    ["https://x/elections/page", "https://x/elections/"],
  ];
  for (const [from, to] of cases) {
    const res = await call(from);
    assert.equal(res.status, 308, from);
    assert.equal(res.headers.get("location"), to, from);
  }
});

test("other /elections paths are not redirected", () => {
  for (const u of ["https://x/elections/", "https://x/elections/?page=2", "https://x/elections/usa/",
    "https://x/elections/india", "https://x/electionsx", "https://x/elections//", "https://x/elections/pages/2/",
    "https://x/elections/cards/1.json", "https://x/elections/index.json"]) {
    assert.equal(movedTo(new URL(u)), null, u);
  }
});

test("listPageNumber reads ?page=N for a whole N from 2 up, and 1 for anything else", () => {
  const cases = [["", 1], ["?page=1", 1], ["?page=2", 2], ["?page=41", 41], ["?page=0", 1], ["?page=-2", 1],
    ["?page=2.5", 1], ["?page=02", 1], ["?page=abc", 1], ["?page=", 1], ["?y=2024", 1], ["?page=3&page=4", 3]];
  for (const [search, n] of cases) assert.equal(listPageNumber(search), n, search);
});

/** ASSETS for the list: `built` holds the pages that exist; anything else is a 404. */
function listAssets(built) {
  const calls = [];
  return {
    calls,
    fetch: async (req) => {
      const path = new URL(req.url).pathname;
      calls.push(path);
      return path in built
        ? new Response(built[path], { headers: { "content-type": "text/html" } })
        : new Response("Not Found", { status: 404, headers: { "content-type": "text/html" } });
    },
  };
}

test("/elections/?page=N serves page N's prerendered page, and page 1 for no page or a page not built", async () => {
  const built = { "/elections/": "page 1", "/elections/page/2/": "page 2", "/elections/page/3/": "page 3" };
  const cases = [
    ["/elections/", "page 1", ["/elections/"]],
    ["/elections/?page=1", "page 1", ["/elections/"]],
    ["/elections/?page=2", "page 2", ["/elections/page/2/"]],
    ["/elections/?page=3#c-x", "page 3", ["/elections/page/3/"]],
    ["/elections/?page=9", "page 1", ["/elections/page/9/", "/elections/"]],
    ["/elections/?page=abc", "page 1", ["/elections/"]],
    ["/elections/?page=0", "page 1", ["/elections/"]],
  ];
  for (const [path, body, fetched] of cases) {
    const e = { ASSETS: listAssets(built) };
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.status, 200, path);
    assert.equal(await res.text(), body, path);
    assert.deepEqual(e.ASSETS.calls, fetched, path);
  }
});

test("the list's cards, search index, pictures and font are plain static assets", async () => {
  for (const path of ["/elections/cards/1.json", "/elections/index.json", "/elections/img/india-map-2024-360.webp", "/elections/fonts/newsreader.woff2"]) {
    const res = await call(`https://x${path}`);
    assert.equal(await res.text(), `asset ${path}`, path);
  }
});

test("only the old atlas prefix moves", () => {
  assert.equal(movedTo(new URL("https://x/work/election-atlasx/")), null);
  assert.equal(movedTo(new URL("https://x/work/")), null);
  assert.equal(movedTo(new URL("https://x/elections/india/")), null);
});

test("pages and data under /elections/india/ are the static assets", async () => {
  const res = await call("https://x/elections/india/state/?s=IN-UP");
  assert.equal(await res.text(), "asset /elections/india/state/");
});

// The site-shell hook, with stand-in bindings. The real compose() runs only in
// workerd; that pairing is covered by frontend/shell-contract/contract.test.mjs.
const HTML = '<!DOCTYPE html><html lang="en"><head><meta charSet="utf-8"/></head><body>atlas</body></html>';

/** ASSETS: answers every path with `respond(path)` and records what was asked. */
function assets(respond = () => new Response(HTML, { headers: { "content-type": "text/html" } })) {
  const calls = [];
  return {
    calls,
    fetch: async (input) => {
      const path = new URL(input instanceof Request ? input.url : input).pathname;
      calls.push(path);
      return respond(path);
    },
  };
}

/** SHELL: compose() marks the page (reading its body, as the RPC transfer does). */
function shell({ fail } = {}) {
  const calls = { compose: [] };
  return {
    calls,
    compose: async (res, opts) => {
      calls.compose.push(opts);
      const body = await res.text();
      if (fail) throw new Error(fail);
      return new Response(body.replace('<meta charSet="utf-8"/>', "$&<script data-site-shell></script>"), {
        headers: { "content-type": "text/html", "x-site-shell": `test; app=${opts.app}` },
      });
    },
  };
}

const PAGES = ["/elections/india/", "/elections/india/state/", "/elections/india/mp/", "/elections/india/mla/"];

test("with SHELL bound, the four pages are composed with the app name", async () => {
  const e = { ASSETS: assets(), SHELL: shell() };
  for (const path of [...PAGES, "/elections/india/state/?s=IN-UP&y=2024"]) {
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.status, 200, path);
    assert.equal(res.headers.get("x-site-shell"), "test; app=atlas", path);
    assert.match(await res.text(), /<meta charSet="utf-8"\/><script data-site-shell><\/script>/, path);
  }
  assert.equal(e.SHELL.calls.compose.length, 5);
  for (const opts of e.SHELL.calls.compose) assert.deepEqual(opts, { app: "atlas" });
  // one fetch per page, plus the data files the state, MP and MLA crumbs are named from
  const data = (f) => `/elections/india/data/${f}`;
  assert.deepEqual(e.ASSETS.calls, [
    "/elections/india/",
    "/elections/india/state/", data("regions.json"),
    "/elections/india/mp/", data("regions.json"), data("geo/ls/IN-UP.json"), data("parliament/IN-UP/gorakhpur.json"),
    "/elections/india/mla/", data("regions.json"), data("geo/ac/coverage.json"), data("geo/ac/IN-UP.json"),
    "/elections/india/state/", data("regions.json"),
  ]);
});

test("with SHELL bound, the country list is composed, page N too", async () => {
  const e = { ASSETS: assets(), SHELL: shell() };
  for (const path of ["/elections/", "/elections/?page=2"]) {
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.status, 200, path);
    assert.equal(res.headers.get("x-site-shell"), "test; app=atlas", path);
    assert.match(await res.text(), /<meta charSet="utf-8"\/><script data-site-shell><\/script>/, path);
  }
  assert.deepEqual(e.ASSETS.calls, ["/elections/", "/elections/page/2/"]);
});

test("fail open: the country list's page N is fetched again as built, not page 1", async (t) => {
  t.mock.method(console, "error", () => {});
  const e = { ASSETS: assets(), SHELL: shell({ fail: "fault: compose threw" }) };
  const res = await worker.fetch(new Request("https://x/elections/?page=2"), e);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-site-shell"), null);
  assert.equal(await res.text(), HTML);
  assert.deepEqual(e.ASSETS.calls, ["/elections/page/2/", "/elections/page/2/"]);
});

test("unbound: with no SHELL binding a page is served exactly as built", async () => {
  const e = { ASSETS: assets() };
  const res = await worker.fetch(new Request("https://x/elections/india/"), e);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-site-shell"), null);
  assert.equal(await res.text(), HTML);
});

test("fail open: compose() rejecting (site-shell missing, unreachable or throwing) re-fetches the page as built", async (t) => {
  const errors = t.mock.method(console, "error", () => {});
  for (const fail of ['Worker "site-shell" not found.', "fault: compose threw"]) {
    const built = () => new Response(HTML, {
      headers: { "content-type": "text/html", etag: '"built"', "last-modified": "Tue, 03 Nov 2026 08:00:00 GMT" },
    });
    const e = { ASSETS: assets(built), SHELL: shell({ fail }) };
    const res = await worker.fetch(new Request("https://x/elections/india/mp/?s=IN-UP&c=gorakhpur"), e);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("x-site-shell"), null);
    assert.equal(res.headers.get("content-type"), "text/html");
    assert.equal(res.headers.get("etag"), null, "no validator, so a later visit is never a 304 onto this copy");
    assert.equal(res.headers.get("last-modified"), null);
    assert.equal(await res.text(), HTML, "the page as built, not a 500 from the spent body");
    assert.deepEqual(e.ASSETS.calls, [
      "/elections/india/mp/", "/elections/india/data/regions.json", "/elections/india/data/geo/ls/IN-UP.json",
      "/elections/india/data/parliament/IN-UP/gorakhpur.json", "/elections/india/mp/",
    ], "the same page fetched again");
  }
  assert.equal(errors.mock.callCount(), 2);
  assert.match(String(errors.mock.calls[0].arguments[0]), /site-shell: compose failed/);
});

test("non-HTML and non-200 responses never reach compose()", async () => {
  const responses = {
    "/elections/india/data/state-legislation/IN-AP/bills/index.json": () =>
      new Response("{}", { headers: { "content-type": "application/json", etag: 'W/"1"' } }),
    "/elections/india/missing/": () => new Response("nope", { status: 404, headers: { "content-type": "text/html" } }),
    "/elections/india/cached/": () => new Response(null, { status: 304, headers: { "content-type": "text/html" } }),
  };
  const e = { ASSETS: assets((path) => responses[path]()), SHELL: shell() };
  for (const path of Object.keys(responses)) {
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.headers.get("x-site-shell"), null, path);
  }
  assert.equal(e.SHELL.calls.compose.length, 0);
  const json = await worker.fetch(new Request("https://x/elections/india/data/state-legislation/IN-AP/bills/index.json"), e);
  assert.equal(json.headers.get("etag"), 'W/"1"', "validators kept");
});

test("redirects and bill PDFs never touch site-shell", async () => {
  const e = { ...env({ [KEY]: BYTES }), SHELL: shell() };
  for (const path of ["/elections", "/elections/page/2/", "/work/election-atlas/state/?s=IN-UP&y=2024"]) {
    assert.equal((await worker.fetch(new Request(`https://x${path}`), e)).status, 308, path);
  }
  const pdf = await worker.fetch(new Request(`https://x${PDF}`), e);
  assert.equal(pdf.headers.get("content-type"), "application/pdf");
  assert.deepEqual(e.SHELL.calls, { compose: [] });
});

// The site path's crumbs (sitepath.js): each page's slot as React renders it,
// with the placeholder tail the page ships.
const slotted = (tail) =>
  '<!DOCTYPE html><html lang="en"><head><meta charSet="utf-8"/></head><body><header>' +
  `<site-slot name="site-path" data-tail="${tail}"><a class="back" href="/">← Akshay Prabhakant</a></site-slot>` +
  "</header></body></html>";
const REGIONS = { regions: [{ code: "IN-UP", name: "Uttar Pradesh" }, { code: "IN-BR", name: "Bihar" }, { code: "IN-JK", name: "Jammu & Kashmir" }, { code: "IN-PB", name: "Punjab" }, { code: "IN-GA", name: "Goa" }] };
const DOCS = {
  "regions.json": REGIONS,
  "geo/ls/IN-UP.json": { objects: { pcs: { geometries: [{ properties: { ls_seat_name: "Bijnor" } }, { properties: { ls_seat_name: "Gorakhpur" } }] } } },
  "geo/ls/IN-JK.json": { objects: { pcs: { geometries: [{ properties: { ls_seat_name: "Anantnag-Rajouri" } }] } } },
  // the geometry spells the seat Bathinda, and its Lok Sabha record is filed under that key
  "geo/ls/IN-PB.json": { objects: { pcs: { geometries: [{ properties: { ls_seat_name: "Bathinda" } }] } } },
  "parliament/IN-PB/bathinda.json": { profile: { constituency: "Bathinda (as recorded)", state: "Punjab" } },
  "geo/ac/coverage.json": { checked: { "IN-BR": true } },
  "geo/ac/IN-BR.json": { objects: { acs: { geometries: [{ properties: { ac: "Agiaon (SC)" } }, { properties: { ac: "Valmiki Nagar" } },
    { properties: { ac: "Kalyanpur", no: 16 } }, { properties: { ac: "Kalyanpur (SC)", no: 131 } }] } } },
  // present, but not listed in coverage.json: the MLA page does not use it
  "geo/ac/IN-UP.json": { objects: { acs: { geometries: [{ properties: { ac: "Behat" } }] } } },
};
const PLACEHOLDER = "[{&quot;label&quot;:&quot;India&quot;,&quot;href&quot;:&quot;/elections/india/&quot;},{&quot;label&quot;:&quot;State&quot;}]";

/** ASSETS: the slotted page for a page path, the DOCS for data paths, 404 for the rest. */
function atlasAssets() {
  return assets((path) => {
    const file = path.replace("/elections/india/data/", "");
    if (file in DOCS) return Response.json(DOCS[file]);
    if (path.startsWith("/elections/india/data/")) return new Response("Not Found", { status: 404, headers: { "content-type": "text/html" } });
    return new Response(slotted(path === "/elections/india/" ? "[{&quot;label&quot;:&quot;India&quot;}]" : PLACEHOLDER), {
      headers: { "content-type": "text/html", "content-length": "999" },
    });
  });
}

/** The data-tail compose() is handed for `path`, decoded as compose() decodes it. */
async function tailSent(path) {
  let sent;
  const e = {
    ASSETS: atlasAssets(),
    SHELL: { compose: async (res) => { sent = await res.text(); return new Response(sent, { headers: { "content-type": "text/html" } }); } },
  };
  const res = await worker.fetch(new Request(`https://x${path}`), e);
  assert.equal(res.status, 200, path);
  const raw = sent.match(/<site-slot name="site-path" data-tail="([^"]*)">/)[1];
  return JSON.parse(raw.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&"));
}

const INDIA = { label: "India", href: "/elections/india/" };

test("each page hands compose() its crumbs, named from the data the page reads", async () => {
  assert.deepEqual(await tailSent("/elections/india/"), [{ label: "India" }], "the national page is left as built");
  assert.deepEqual(await tailSent("/elections/india/?y=2024&t=stands"), [{ label: "India" }]);
  assert.deepEqual(await tailSent("/elections/india/state/?s=IN-BR&y=2014"), [INDIA, { label: "Bihar" }]);
  assert.deepEqual(await tailSent("/elections/india/state/?s=in-up"), [INDIA, { label: "Uttar Pradesh" }]);
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-UP&c=gorakhpur"),
    [INDIA, { label: "Uttar Pradesh", href: "/elections/india/state/?s=IN-UP" }, { label: "Gorakhpur" }]);
  assert.deepEqual(await tailSent("/elections/india/mla/?s=IN-BR&c=agiaon"),
    [INDIA, { label: "Bihar", href: "/elections/india/state/?s=IN-BR" }, { label: "Agiaon (SC)" }]);
  // two seats share the name: the number in the address says which, as on the page
  for (const [no, label] of [[16, "Kalyanpur"], [131, "Kalyanpur (SC)"]]) {
    assert.deepEqual(await tailSent(`/elections/india/mla/?s=IN-BR&c=kalyanpur&n=${no}`),
      [INDIA, { label: "Bihar", href: "/elections/india/state/?s=IN-BR" }, { label }]);
  }
});

test("crumbs follow the pages' own defaults and fallbacks", async () => {
  // no state, or one regions.json does not know: the state page shows Uttar Pradesh
  assert.deepEqual(await tailSent("/elections/india/state/"), [INDIA, { label: "Uttar Pradesh" }]);
  assert.deepEqual(await tailSent("/elections/india/state/?s=IN-XX"), [INDIA, { label: "Uttar Pradesh" }]);
  // the MP page defaults to Gorakhpur, Uttar Pradesh
  assert.deepEqual(await tailSent("/elections/india/mp/"),
    [INDIA, { label: "Uttar Pradesh", href: "/elections/india/state/?s=IN-UP" }, { label: "Gorakhpur" }]);
  // a seat the state's map does not have is no seat, as on the page: not its key as a name
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-UP&c=nowhere"),
    [INDIA, { label: "Uttar Pradesh", href: "/elections/india/state/?s=IN-UP" }, { label: "No such seat" }]);
  // nor is a name the map spells another way, nor a state named with no seat
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-PB&c=batinda"),
    [INDIA, { label: "Punjab", href: "/elections/india/state/?s=IN-PB" }, { label: "No such seat" }]);
  // an address that was renamed is the seat it was renamed to, read from that seat's file
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-PB&c=bhatinda"),
    [INDIA, { label: "Punjab", href: "/elections/india/state/?s=IN-PB" }, { label: "Bathinda (as recorded)" }]);
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-PB"),
    [INDIA, { label: "Punjab", href: "/elections/india/state/?s=IN-PB" }, { label: "No such seat" }]);
  // a state regions.json does not know is no state, as on the page
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-XX&c=nowhere"), [INDIA, { label: "No such state" }]);
  // a map that could not be read decides nothing: the seat stands as its key
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-GA&c=northgoa"),
    [INDIA, { label: "Goa", href: "/elections/india/state/?s=IN-GA" }, { label: "northgoa" }]);
  // a Lok Sabha record names the seat ahead of the geometry, as on the page
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-PB&c=bathinda"),
    [INDIA, { label: "Punjab", href: "/elections/india/state/?s=IN-PB" }, { label: "Bathinda (as recorded)" }]);
  // the seat as the address spells it resolves through the same fold as on the page
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-JK&c=Anantnag-Rajouri"),
    [INDIA, { label: "Jammu & Kashmir", href: "/elections/india/state/?s=IN-JK" }, { label: "Anantnag-Rajouri" }]);
  // a state coverage.json does not list has no assembly lookup, so the key stands
  assert.deepEqual(await tailSent("/elections/india/mla/?s=IN-UP&c=behat"),
    [INDIA, { label: "Uttar Pradesh", href: "/elections/india/state/?s=IN-UP" }, { label: "behat" }]);
  assert.deepEqual(await tailSent("/elections/india/mla/?s=IN-BR"),
    [INDIA, { label: "Bihar", href: "/elections/india/state/?s=IN-BR" }, { label: "Assembly seat" }]);
  // a name with characters that need escaping survives the attribute
  assert.deepEqual(await tailSent("/elections/india/mp/?s=IN-JK&c=anantnagrajouri"),
    [INDIA, { label: "Jammu & Kashmir", href: "/elections/india/state/?s=IN-JK" }, { label: "Anantnag-Rajouri" }]);
});

test("a query that is not a state code reads no state file", () => {
  assert.deepEqual(tailFiles(tailQuery(new URL("https://x/elections/india/mp/?s=../../x&c=y"))), ["regions.json"]);
  assert.deepEqual(tailFiles(tailQuery(new URL("https://x/elections/india/mla/?s=IN-UP%2F..&c=y"))), ["regions.json"]);
  // the seat is folded into a key before it names a file: letters and digits only, never a path
  assert.deepEqual(tailFiles(tailQuery(new URL("https://x/elections/india/mp/?s=IN-UP&c=..%2F..%2Fx"))),
    ["regions.json", "geo/ls/IN-UP.json", "parliament/IN-UP/x.json"]);
  assert.deepEqual(tailFiles(tailQuery(new URL("https://x/elections/india/mp/?s=IN-UP&c=..%2F.."))),
    ["regions.json", "geo/ls/IN-UP.json"], "a seat no key can be made of reads no record");
  assert.deepEqual(tailFiles(tailQuery(new URL("https://x/elections/india/mp/?s=IN-UP"))),
    ["regions.json", "geo/ls/IN-UP.json"], "a state named with no seat reads no record");
  assert.equal(tailQuery(new URL("https://x/elections/india/")), null);
  assert.equal(tailQuery(new URL("https://x/elections/india/data/x.json")), null);
  // with no data at all, the crumbs still name the page by its query
  assert.deepEqual(tailFor(tailQuery(new URL("https://x/elections/india/mp/?s=../../x&c=y")), {}),
    [INDIA, { label: "../../X", href: "/elections/india/state/?s=..%2F..%2FX" }, { label: "y" }]);
});

test("withTail rewrites only the site path's data-tail, escaped for the attribute", () => {
  const page = slotted(PLACEHOLDER);
  const out = withTail(page, [{ label: `"Q" & A's <b>` }]);
  assert.equal(out, page.replace(PLACEHOLDER, "[{&quot;label&quot;:&quot;\\&quot;Q\\&quot; &amp; A&#39;s &lt;b&gt;&quot;}]"));
  assert.equal(withTail(HTML, [{ label: "x" }]), HTML, "a page with no slot is unchanged");
});

test("crumbs never cost the page: unreadable data falls back to the query, and the length header is dropped", async () => {
  const e = {
    ASSETS: assets((path) => path.includes("/data/")
      ? Promise.reject(new Error("asset fetch failed"))
      : new Response(slotted(PLACEHOLDER), { headers: { "content-type": "text/html", "content-length": "999" } })),
    SHELL: shell(),
  };
  const res = await worker.fetch(new Request("https://x/elections/india/state/?s=IN-BR"), e);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-site-shell"), "test; app=atlas");
  assert.match(await res.text(), /data-tail="\[\{&quot;label&quot;:&quot;India&quot;,&quot;href&quot;:&quot;\/elections\/india\/&quot;\},\{&quot;label&quot;:&quot;IN-BR&quot;\}\]"/);
});

// The routes elections* and work/election-atlas* also catch paths that only
// share the prefix's text; those belong to the origin and must reach it as sent.
const LOOKALIKES = ["/electionsfoo", "/electionsfoo?x=1", "/elections.html", "/elections-x/y?x=1", "/elections%2F", "/elections%2fcards%2f1.json",
  "/work/election-atlasfoo", "/work/election-atlasfoo?x=1", "/work/election-atlas.html", "/work/election-atlas-x/y"];

test("a path that only shares a prefix's text is not ours; the prefixes and their paths are", () => {
  for (const u of LOOKALIKES) assert.equal(notOurs(new URL(`https://x${u}`).pathname), true, u);
  for (const u of ["/elections", "/elections/", "/elections/india/state/", "/elections/page/2/",
    "/work/election-atlas", "/work/election-atlas/", "/work/election-atlas/mp", "/", "/work/", "/graphfoo", "/_site/x.css"]) {
    assert.equal(notOurs(u), false, u);
  }
});

test("a lookalike path goes to the origin as the very same Request, never to the assets, R2 or site-shell", async (t) => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async (req) => {
    seen.push(req);
    return new Response("origin 404", { status: 404, headers: { "x-github-request-id": "1" } });
  });
  const e = { ASSETS: assets(), SHELL: shell(), DOCS: fakeR2({}) };
  for (const path of LOOKALIKES) {
    const req = new Request(`https://x${path}`, { method: "POST", body: "b", headers: { "x-k": "v" } });
    const res = await worker.fetch(req, e);
    assert.equal(seen.at(-1), req, path);
    assert.equal(res.status, 404, path);
    assert.equal(res.headers.get("x-github-request-id"), "1", path);
    assert.equal(await res.text(), "origin 404", path);
  }
  assert.equal(seen.length, LOOKALIKES.length);
  assert.deepEqual(e.ASSETS.calls, []);
  assert.deepEqual(e.SHELL.calls, { compose: [] });
});

test("the bare prefixes with a query are redirected into the app, query kept byte for byte, never to the origin", async (t) => {
  const origin = t.mock.method(globalThis, "fetch", async () => new Response("origin"));
  const cases = [
    ["https://x/elections?x=1", "https://x/elections/?x=1"],
    ["https://x/elections?q=a%20b&page=3", "https://x/elections/?q=a%20b&page=3"],
    ["https://x/elections?", "https://x/elections/"],
    ["https://x/work/election-atlas?x=1", "https://x/elections/india/?x=1"],
    ["https://x/work/election-atlas?s=IN-UP&y=2024", "https://x/elections/india/?s=IN-UP&y=2024"],
  ];
  for (const [from, to] of cases) {
    const res = await call(from);
    assert.equal(res.status, 308, from);
    assert.equal(res.headers.get("location"), to, from);
  }
  assert.equal(origin.mock.callCount(), 0);
});

// What deploy.yml tags a version with (`wrangler deploy --tag`), as the VERSION binding hands it to the Worker.
const COMMIT = "61dfef9bbe2583725a0d4c55c6a14c168108938e";
const version = (tag) => ({ id: "bcda2bac-8ad5-417e-b67a-e779614ba28e", tag, timestamp: "2026-12-29T15:04:47Z" });

test("every answer names the commit the version was deployed from: a page, a redirect, a PDF, a 404 and a composed page alike", async () => {
  const html = (path) => new Response(`<html>${path}</html>`, { headers: { "content-type": "text/html; charset=utf-8", etag: '"a"' } });
  const assets = { fetch: async (req) => (new URL(req.url).pathname.endsWith("/nothing-here") ? new Response(null, { status: 404 }) : html(new URL(req.url).pathname)) };
  const composing = { compose: async (res, opts) => new Response(`composed ${await res.text()}`, { headers: { "content-type": "text/html", "x-site-shell": `b; app=${opts.app}` } }) };
  const bound = { ...env({ [KEY]: BYTES }), ASSETS: assets, VERSION: version(COMMIT) };
  const cases = [
    ["/elections/india/state/?s=IN-UP", 200], ["/elections/", 200], ["/elections/release-notes/", 200],
    ["/elections", 308], ["/work/election-atlas/state/", 308], ["/elections/page/2/", 308],
    [PDF, 200], [PDF.replace("f6d43f9459", "0000000000"), 404], ["/elections/release-notes/nothing-here", 404],
  ];
  for (const shell of [undefined, composing]) {
    for (const [path, status] of cases) {
      const res = await worker.fetch(new Request(`https://x${path}`), { ...bound, SHELL: shell });
      assert.equal(res.status, status, path);
      assert.equal(res.headers.get(COMMIT_HEADER), COMMIT, `${path}${shell ? ", composed" : ""}`);
    }
  }
  // the answer itself is untouched: body, status and the headers it had
  const page = await worker.fetch(new Request("https://x/elections/india/"), { ...bound, SHELL: composing });
  assert.equal(await page.text(), "composed <html>/elections/india/</html>");
  assert.equal(page.headers.get("x-site-shell"), "b; app=atlas");
  const moved = await worker.fetch(new Request("https://x/elections?page=2"), bound);
  assert.equal(moved.headers.get("location"), "https://x/elections/?page=2");
  const part = await worker.fetch(new Request(`https://x${PDF}`, { headers: { range: "bytes=0-7" } }), bound);
  assert.deepEqual([part.status, part.headers.get("content-range"), await part.text()], [206, `bytes 0-7/${BYTES.length}`, "%PDF-1.7"]);
});

test("a version with no tag names no commit, and a tag that is no header value never costs the answer", async (t) => {
  const errors = t.mock.method(console, "error", () => {});
  for (const VERSION of [undefined, version(""), version(undefined), { id: "x" }]) {
    const res = await worker.fetch(new Request("https://x/elections/india/"), { ...env({}), VERSION });
    assert.equal(res.headers.has(COMMIT_HEADER), false);
    assert.equal(await res.text(), "asset /elections/india/");
  }
  assert.equal(errors.mock.callCount(), 0);
  const res = await worker.fetch(new Request("https://x/elections/india/"), { ...env({}), VERSION: version("two\nlines") });
  assert.equal(res.status, 200);
  assert.equal(res.headers.has(COMMIT_HEADER), false);
  assert.equal(await res.text(), "asset /elections/india/");
  assert.match(String(errors.mock.calls[0].arguments[0]), /could not be written as a header/);
});

test("no answer reads the database: with a DB binding that throws on any use, every route answers as it does without one", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("the origin's"));
  const touched = [];
  const refuse = (_, name) => {
    touched.push(String(name));
    throw new Error(`the Worker used the database: ${String(name)}`);
  };
  const DB = new Proxy({}, { get: refuse, has: refuse, ownKeys: refuse, getOwnPropertyDescriptor: refuse });
  assert.throws(() => DB.prepare("SELECT 1"), /used the database/);
  assert.deepEqual(touched.splice(0), ["prepare"]);

  const FLAGS = { get: async () => null };
  const composing = { compose: async (res, { app }) => new Response(`${app}: ${await res.text()}`, res) };
  const cases = [
    ["/elections/", 200], ["/elections/?page=2", 200], ["/elections/release-notes/", 200],
    ["/elections/india/", 200], ["/elections/india/state/?s=IN-BR", 200],
    ["/elections/india/mp/?s=IN-UP&c=gorakhpur", 200], ["/elections/india/mla/?s=IN-BR", 200],
    ["/elections/india/data/availability.json", 200], [PDF, 200], [PDF.replace("f6d43f9459", "0000000000"), 404],
    ["/elections", 308], ["/elections/page/2/", 308], ["/work/election-atlas/state/?s=IN-BR", 308],
    ["/electionsfoo", 200],
  ];
  const answered = async (path, bound) => {
    const res = await worker.fetch(new Request(`https://x${path}`), bound);
    return [res.status, [...res.headers], await res.text()];
  };
  for (const SHELL of [undefined, composing]) {
    for (const [path, status] of cases) {
      const bound = () => ({ ...env({ [KEY]: BYTES }), ASSETS: assets(), FLAGS, SHELL, VERSION: version(COMMIT) });
      const normal = await answered(path, bound());
      assert.equal(normal[0], status, path);
      assert.deepEqual(await answered(path, { ...bound(), DB }), normal, path);
      assert.deepEqual(touched, [], path);
    }
  }
});

test("a path handed to the origin is the origin's answer: it names no commit of this Worker", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("the origin's", { status: 404 }));
  const res = await worker.fetch(new Request("https://x/electionsfoo"), { ...env({}), VERSION: version(COMMIT) });
  assert.equal(await res.text(), "the origin's");
  assert.equal(res.headers.has(COMMIT_HEADER), false);
});

test("the main module exports handlers and functions only: the Workers runtime refuses to start a Worker that exports anything else", () => {
  // workerd: "Incorrect type for map entry 'COMMIT_HEADER': the provided value is not of type 'function or ExportedHandler'"
  for (const [name, value] of Object.entries(main)) {
    const handler = typeof value === "function" || (name === "default" && typeof value?.fetch === "function");
    assert.ok(handler, `index.js exports ${name}, a ${typeof value}: move it to another module`);
  }
});

// ---- the MP documents the scheduled Harvesters publish (mpdocs.js) ----

const MP = "/elections/india/data/mp/v1/";
const ROSTER_KEY = "data/mp/v1/roster.0123456789ab.json";
const MANIFEST_BYTES = new TextEncoder().encode(JSON.stringify({ schema: "mp/v1", documents: { roster: { key: ROSTER_KEY } } }));
const ROSTER_BYTES = new TextEncoder().encode(JSON.stringify({ schema: "mp/v1", kind: "roster", data: { seats: {} } }));
const published = () => ({ "data/mp/v1/manifest.json": MANIFEST_BYTES, [ROSTER_KEY]: ROSTER_BYTES });
// the kinds harvest/mpdocs.py names: a name, a name and a part, and a seat's own document
const KIND_KEYS = ["data/mp/v1/bills.0123456789ab.json", "data/mp/v1/question-total.0123456789ab.json", "data/mp/v1/attendance.open.0123456789ab.json",
  "data/mp/v1/attendance.past.0123456789ab.json", "data/mp/v1/questions/S19_11.open.0123456789ab.json", "data/mp/v1/questions/U08_2.past.0123456789ab.json"];
/** An env whose bucket records every key it is asked for. */
function mpEnv(objects) {
  const asked = [];
  const bucket = fakeR2(objects);
  return {
    asked,
    DOCS: { head: (key) => (asked.push(key), bucket.head(key)), get: (key, opts) => (asked.push(key), bucket.get(key, opts)) },
    ASSETS: { fetch: async (req) => new Response(`asset ${new URL(req.url).pathname}`) },
  };
}

test("the MP manifest is read from the bucket under its path relative to the atlas root, and cached for five minutes", async () => {
  const e = mpEnv(published());
  const res = await worker.fetch(new Request(`https://x${MP}manifest.json`), e);
  assert.equal(res.status, 200);
  assert.deepEqual(e.asked, ["data/mp/v1/manifest.json"]);
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "public, max-age=300");
  assert.equal(res.headers.get("x-content-type-options"), "nosniff");
  assert.equal(res.headers.get("content-length"), String(MANIFEST_BYTES.length));
  assert.deepEqual(await res.json(), { schema: "mp/v1", documents: { roster: { key: ROSTER_KEY } } });
});

test("with no manifest published the manifest's address answers 204, not an error", async () => {
  const e = mpEnv({});
  for (const method of ["GET", "HEAD"]) {
    const res = await worker.fetch(new Request(`https://x${MP}manifest.json`, { method }), e);
    assert.equal(res.status, 204, method);
    assert.equal(await res.text(), "");
    assert.equal(res.headers.get("cache-control"), "public, max-age=300");
  }
  assert.deepEqual(e.asked, ["data/mp/v1/manifest.json", "data/mp/v1/manifest.json"]);
});

test("a document is served under the name that holds its hash, and cached for a year", async () => {
  const e = mpEnv(published());
  const res = await worker.fetch(new Request(`https://x/elections/india/${ROSTER_KEY}`), e);
  assert.equal(res.status, 200);
  assert.deepEqual(e.asked, [ROSTER_KEY]);
  assert.equal(res.headers.get("cache-control"), "public, max-age=31536000, immutable");
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("etag"), `"${ROSTER_KEY}"`);
  assert.deepEqual(await res.json(), { schema: "mp/v1", kind: "roster", data: { seats: {} } });
});

test("a document of every kind the Harvester publishes is served: one for the house, a part of one, a seat's own", async () => {
  const objects = { ...published(), ...Object.fromEntries(KIND_KEYS.map((key) => [key, ROSTER_BYTES])) };
  for (const key of KIND_KEYS) {
    const e = mpEnv(objects);
    const res = await worker.fetch(new Request(`https://x/elections/india/${key}`), e);
    assert.equal(res.status, 200, key);
    assert.deepEqual(e.asked, [key]);
    assert.equal(res.headers.get("cache-control"), "public, max-age=31536000, immutable", key);
    assert.equal(mpKey(`/elections/india/${key}`), key);
  }
});

test("a document the bucket does not hold is 404", async () => {
  const res = await worker.fetch(new Request(`https://x${MP}roster.ffffffffffff.json`), mpEnv(published()));
  assert.equal(res.status, 404);
});

test("HEAD answers a document's headers without its bytes", async () => {
  const res = await worker.fetch(new Request(`https://x/elections/india/${ROSTER_KEY}`, { method: "HEAD" }), mpEnv(published()));
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-length"), String(ROSTER_BYTES.length));
  assert.equal(await res.text(), "");
});

test("nothing else under data/mp/ is served, and the bucket is not asked for it", async () => {
  const objects = {
    ...published(),
    "data/mp/v1/manifests/20261230T212000Z.json": MANIFEST_BYTES,
    "data/mp/v1/notes.json": MANIFEST_BYTES,
    "data/mp/v2/manifest.json": MANIFEST_BYTES,
    "data/mp/v1/roster.0123456789ab.txt": MANIFEST_BYTES,
    "data/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf": BYTES,
  };
  const paths = [
    `${MP}manifests/20261230T212000Z.json`,              // kept for a rollback: the job's to read
    `${MP}notes.json`, "/elections/india/data/mp/v2/manifest.json", `${MP}roster.0123456789ab.txt`,
    `${MP}roster.0123456789AB.json`, `${MP}roster.0123456789abc.json`, `${MP}.0123456789ab.json`,
    `${MP}`, "/elections/india/data/mp/", `${MP}manifest.json/`, `${MP}v1/manifest.json`,
    `${MP}questions/s19_11.open.0123456789ab.json`, `${MP}questions/S19_11/open.0123456789ab.json`, `${MP}questions/S19_11.0123456789ab.json/x`,
    `${MP}a/b/S19_11.open.0123456789ab.json`, `${MP}attendance.open.past.0123456789ab.json`,
    `${MP}attendance.OPEN.0123456789ab.json`, `${MP}questions/S19_11.open.0123456789ab.json.txt`,
    `${MP}%2e%2e/state-legislation/IN-AP/bills/documents/f6d43f9459-bills.pdf`,
    `${MP}..%2Fstate-legislation%2FIN-AP%2Fbills%2Fdocuments%2Ff6d43f9459-bills.pdf`,
    `${MP}manifest%2Ejson`,
  ];
  for (const path of paths) {
    const e = mpEnv(objects);
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.status, 404, path);
    assert.deepEqual(e.asked, [], path);
  }
});

test("a seat's part of the fund record is served under the seat's id and the hash of its bytes, and cached for a year", async () => {
  const key = "data/mp/v1/fund/S19_11.0123456789ab.json";
  const bytes = new TextEncoder().encode(JSON.stringify({ schema: "mp/v1", kind: "fund-seat", data: { seat: "S19_11", accounts: [] } }));
  const e = mpEnv({ ...published(), [key]: bytes });
  const res = await worker.fetch(new Request(`https://x/elections/india/${key}`), e);
  assert.equal(res.status, 200);
  assert.deepEqual(e.asked, [key]);
  assert.equal(res.headers.get("cache-control"), "public, max-age=31536000, immutable");
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal((await res.json()).data.seat, "S19_11");
  assert.equal(mpKey("/elections/india/data/mp/v1/fund/U05_1.ffffffffffff.json"), "data/mp/v1/fund/U05_1.ffffffffffff.json");
  const absent = await worker.fetch(new Request(`https://x${MP}fund/S19_12.0123456789ab.json`), e);
  assert.equal(absent.status, 404, "a part the bucket does not hold");
});

test("nothing else under data/mp/v1/fund/ or under any other folder is served, and the bucket is not asked for it", async () => {
  const bytes = new TextEncoder().encode("{}");
  const objects = {
    ...published(),
    "data/mp/v1/fund/S19_11.0123456789ab.json": bytes,
    "data/mp/v1/fund/notes.0123456789ab.json": bytes,
    "data/mp/v1/fund/sub/S19_11.0123456789ab.json": bytes,
    "data/mp/v1/manifests/20261230T212000Z.json": bytes,
  };
  const paths = [
    `${MP}fund/notes.0123456789ab.json`, `${MP}fund/S19_11.json`, `${MP}fund/S19_11.0123456789AB.json`, `${MP}fund/s19_11.0123456789ab.json`,
    `${MP}fund/S19_.0123456789ab.json`, `${MP}fund/`,
    `${MP}fund/sub/S19_11.0123456789ab.json`, `${MP}fund/S19_11.0123456789ab.json/`,
    `${MP}fund/..%2Fmanifests%2F20261230T212000Z.json`, `${MP}fund/%2e%2e/manifests/20261230T212000Z.json`, `${MP}fund%2FS19_11.0123456789ab.json`,
  ];
  for (const path of paths) {
    const e = mpEnv(objects);
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.status, 404, path);
    assert.deepEqual(e.asked, [], path);
  }
});

test("an MP document takes GET and HEAD only", async () => {
  for (const method of ["POST", "PUT", "DELETE", "PATCH"]) {
    const e = mpEnv(published());
    const res = await worker.fetch(new Request(`https://x${MP}manifest.json`, { method }), e);
    assert.equal(res.status, 405, method);
    assert.equal(res.headers.get("allow"), "GET, HEAD");
    assert.deepEqual(e.asked, []);
  }
});

test("an MP document names the commit the Worker was deployed from, like every other answer", async () => {
  const e = { ...mpEnv(published()), VERSION: version("0123456789abcdef0123456789abcdef01234567") };
  for (const path of [`${MP}manifest.json`, `/elections/india/${ROSTER_KEY}`, `${MP}nothing.json`]) {
    const res = await worker.fetch(new Request(`https://x${path}`), e);
    assert.equal(res.headers.get(COMMIT_HEADER), "0123456789abcdef0123456789abcdef01234567", path);
  }
  const none = await worker.fetch(new Request(`https://x${MP}manifest.json`), { ...mpEnv({}), VERSION: version("0123456789abcdef0123456789abcdef01234567") });
  assert.equal(none.status, 204);
  assert.equal(none.headers.get(COMMIT_HEADER), "0123456789abcdef0123456789abcdef01234567");
});

// That the Worker is run for this path in both environments is the resolved config's to show
// (frontend/shell-contract/config.test.mjs) and local workerd's (contract.test.mjs).
test("no file of the build sits under data/mp/, and only the MP documents' paths map to a bucket key", async () => {
  const { existsSync } = await import("node:fs");
  assert.equal(existsSync(new URL("../../data/mp", import.meta.url)), false, "a file there would never be served: the Worker answers the path");
  assert.equal(mpKey(`${MP}manifest.json`), "data/mp/v1/manifest.json");
  assert.equal(mpKey("/elections/india/data/members/ls/2024.json"), null);
});
