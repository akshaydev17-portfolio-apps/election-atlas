// node --experimental-strip-types --test backend/src/flags.test.mjs
//
// The atlas's switch reader (flags.js) and its release-notes page
// (release-notes.js, and the route in index.js), against a stand-in for the
// switch store. The store in Cloudflare is never touched: these tests run with
// no account.
//
// flags.json declares no switch yet. So every switch here is a test's own,
// declared in PROOF below and handed to the reader and the Worker in place of
// flags.json; none of them ships. The file is named *.test.mjs so the tool's
// merge check, which takes a read of a switch from the text of the source
// files, does not take these for reads the Worker makes.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import shipped from "../../flags.json" with { type: "json" };
import V1 from "../../frontend/shell-contract/fixtures/release-notes-v1.0.0.json" with { type: "json" };
import { releaseNotesPage } from "../../frontend/landing/release-notes.mjs";
import { switches } from "./flags.js";
import worker, { atlasWorker } from "./index.js";
import { NOTES_PATH, NO_NOTES, notesHtml, withNotes } from "./release-notes.js";

// The switches of these tests. "proof-chart" needs "proof-figures"; the rest stand alone.
const flag = (description, release_note, depends_on = []) =>
  ({ description, release_note, default: "off", depends_on, added: "2026-12-29", pr: "https://github.com/akshaydev17-portfolio-apps/election-atlas/pull/1" });
const PROOF = {
  version: 1,
  flags: {
    "proof-figures": flag("Proof only: attendance figures on each page.", "Pages now show attendance figures."),
    "proof-chart": flag("Proof only: those figures drawn as a chart.", "Attendance is also drawn as a chart.", ["proof-figures"]),
    "proof-search": flag("Proof only: a search box over the bill list.", "The bill list can now be searched."),
    "proof-banner": flag("Proof only: a banner over the country list.", "A banner now tops the country list."),
  },
  retired: [],
};
const NAMES = Object.keys(PROOF.flags);
const on = (...names) => ({ version: 1, flags: Object.fromEntries(names.map((n) => [n, { on: true, since: "2027-01-20T12:00:00Z", entry: "x" }])), updated: "2027-01-20T12:00:00Z" });

/** The switch store: `values` by key, read as KV reads them. `down` makes every read fail. It refuses a write. */
function fakeStore(values = {}) {
  const store = {
    values,
    down: false,
    calls: [],
    async get(key, options) {
      store.calls.push([key, options]);
      if (store.down) throw new Error("KV GET failed: 503 Service Unavailable");
      const value = store.values[key];
      if (value === undefined) return null;
      const text = typeof value === "string" ? value : JSON.stringify(value);
      return options?.type === "json" ? JSON.parse(text) : text;
    },
  };
  for (const write of ["put", "delete", "list", "getWithMetadata"]) {
    store[write] = () => { throw new Error(`the Worker called ${write}() on the switch store; it only ever reads two keys`); };
  }
  return store;
}

const quiet = (t) => t.mock.method(console, "error", () => {});

test("flags.json declares none of these tests' switches", () => {
  for (const name of NAMES) assert.equal(name in shipped.flags, false, name);
});

test("the provider is the portfolio-app tool's file at v9.0.0, byte for byte", () => {
  // skills/portfolio-app/reader/flags-provider.mjs of packages/portfolio-app in
  // akshaydev17-portfolio-apps/my-skills-package at the tag v9.0.0, the version every
  // `uses:` of the tool names (the file is the one v7.0.0 brought: v8.0.0 and v9.0.0 did
  // not change it). A version of the tool that changes the file brings a new hash here, in one
  // change; an edit made in this repository fails.
  const bytes = readFileSync(new URL("./flags-provider.mjs", import.meta.url));
  assert.equal(createHash("sha256").update(bytes).digest("hex"), "d58e350f3d79e58859c1abcdcc8a45b81d98eacf06aa92e32be0b062c25f9d0a");
});

// ── the reader, through OpenFeature ─────────────────────────────────────

test("a switch reads as on only when it is declared, stored as on, and everything it depends on is on", async () => {
  const { client } = switches({ FLAGS: fakeStore({ state: on("proof-figures", "proof-chart") }) }, PROOF);
  assert.equal(await client.getBooleanValue("proof-figures", false), true);
  assert.equal(await client.getBooleanValue("proof-chart", false), true);
  assert.equal(await client.getBooleanValue("proof-search", false), false, "declared, not stored");
  assert.equal(await client.getBooleanValue("proof-search", true), false, "the caller's default never turns a switch on");
  const details = await client.getBooleanDetails("proof-figures", false);
  assert.deepEqual([details.value, details.variant, details.errorCode], [true, "on", undefined]);
});

test("a switch whose dependency is off reads as off, whatever the store holds for it", async () => {
  const { client } = switches({ FLAGS: fakeStore({ state: on("proof-chart") }) }, PROOF);
  assert.equal(await client.getBooleanValue("proof-chart", true), false);
  const details = await client.getBooleanDetails("proof-chart", false);
  assert.deepEqual([details.value, details.flagMetadata.cause, details.flagMetadata.heldBy], [false, "dependency", "proof-figures"]);
  // the two that do not depend on each other are read each on its own
  const both = switches({ FLAGS: fakeStore({ state: on("proof-chart", "proof-search") }) }, PROOF).client;
  assert.equal(await both.getBooleanValue("proof-search", false), true);
  assert.equal(await both.getBooleanValue("proof-chart", false), false);
});

test("a switch stored as off, and a name this build does not declare, read as off", async () => {
  const state = { version: 1, flags: { "proof-figures": { on: false }, "proof-search": { on: "yes" }, "not-in-this-build": { on: true } } };
  const { client } = switches({ FLAGS: fakeStore({ state }) }, PROOF);
  assert.equal(await client.getBooleanValue("proof-figures", true), false);
  assert.equal(await client.getBooleanValue("proof-search", true), false, "only the value true is on");
  assert.equal(await client.getBooleanValue("not-in-this-build", true), false, "the store is ahead of the code");
  // with the shipped flags.json, which declares none of these, none the store holds is on
  const none = switches({ FLAGS: fakeStore({ state: on(...NAMES) }) }).client;
  for (const name of NAMES) assert.equal(await none.getBooleanValue(name, true), false, name);
});

test("no store bound, and nothing stored yet: every switch is off", async (t) => {
  const errors = quiet(t);
  const unbound = switches({}, PROOF).client;
  for (const name of NAMES) assert.equal(await unbound.getBooleanValue(name, true), false, name);
  assert.equal((await unbound.getBooleanDetails("proof-figures", true)).reason, "DEFAULT");
  assert.match(String(errors.mock.calls[0].arguments[0]), /no store is bound as FLAGS/);
  const empty = switches({ FLAGS: fakeStore() }, PROOF).client;
  for (const name of NAMES) assert.equal(await empty.getBooleanValue(name, true), false, name);
});

test("a store that cannot be reached: all off when this copy has read none, else the last state it read", async (t) => {
  const errors = quiet(t);
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2027-01-20T12:00:00Z") });
  const never = fakeStore({ state: on("proof-figures") });
  never.down = true;
  const cold = switches({ FLAGS: never }, PROOF).client;
  assert.equal(await cold.getBooleanValue("proof-figures", true), false, "never read: off, not the caller's default");

  const store = fakeStore({ state: on("proof-figures") });
  const { client } = switches({ FLAGS: store }, PROOF);
  assert.equal(await client.getBooleanValue("proof-figures", false), true);
  assert.equal(await client.getBooleanValue("proof-search", false), false);
  // the store goes away, and what it would say changes behind the outage
  store.down = true;
  store.values.state = on("proof-search");
  t.mock.timers.tick(60_000);
  const stale = await client.getBooleanDetails("proof-figures", false);
  assert.deepEqual([stale.value, stale.reason], [true, "STALE"], "the last state read is kept");
  assert.equal(await client.getBooleanValue("proof-search", true), false, "nothing this copy saw as off comes on");
  // and it is read again once the store answers
  store.down = false;
  t.mock.timers.tick(60_000);
  assert.equal(await client.getBooleanValue("proof-figures", true), false);
  assert.equal(await client.getBooleanValue("proof-search", false), true);
  assert.match(String(errors.mock.calls.at(-1).arguments[0]), /the store could not be read/);
});

test("a store holding something that is not the state document turns nothing on", async (t) => {
  quiet(t);
  for (const state of ["not json at all", [], { on: ["proof-figures"] }, "true"]) {
    const { client } = switches({ FLAGS: fakeStore({ state }) }, PROOF);
    assert.equal(await client.getBooleanValue("proof-figures", true), false, JSON.stringify(state));
  }
});

test("a switch is on or off: asked for as anything else, the caller's default comes back with OpenFeature's type error", async () => {
  const { client } = switches({ FLAGS: fakeStore({ state: on("proof-figures") }) }, PROOF);
  const details = await client.getStringDetails("proof-figures", "fallback");
  assert.deepEqual([details.value, details.reason, details.errorCode], ["fallback", "ERROR", "TYPE_MISMATCH"]);
  assert.equal(await client.getNumberValue("proof-figures", 7), 7);
});

test("the reader asks the store for the one key, cached for KV's shortest time, and one reading serves a burst of reads", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2027-01-20T12:00:00Z") });
  const store = fakeStore({ state: on("proof-figures") });
  const { client } = switches({ FLAGS: store }, PROOF);
  for (const name of NAMES) await client.getBooleanValue(name, false);
  assert.deepEqual(store.calls, [["state", { type: "json", cacheTtl: 30 }]]);
  t.mock.timers.tick(5_000);
  await client.getBooleanValue("proof-figures", false);
  assert.equal(store.calls.length, 2, "read again once the five seconds have passed");
});

test("one provider serves an environment for the life of the running copy", () => {
  const env = { FLAGS: fakeStore() };
  const first = switches(env, PROOF);
  assert.equal(switches(env, PROOF), first);
  assert.equal(switches({ ...env }, PROOF), first, "another env object over the same store");
  assert.notEqual(switches({ FLAGS: fakeStore() }, PROOF), first, "another store");
  assert.equal(first.provider.metadata.name, "portfolio-app-flags");
});

// ── the release-notes page ──────────────────────────────────────────────

const BUILT = releaseNotesPage({ fallbackCss: "" });
const built = (headers = {}) => new Response(BUILT, { headers: { "content-type": "text/html; charset=utf-8", ...headers } });

/** ASSETS holding the built page at its address; 404 for anything else. */
function assets(headers) {
  const calls = [];
  return {
    calls,
    fetch: async (input) => {
      const path = new URL(input instanceof Request ? input.url : input).pathname;
      calls.push(path);
      return path === NOTES_PATH ? built(headers) : new Response("Not Found", { status: 404, headers: { "content-type": "text/html" } });
    },
  };
}

const page = (env, file = PROOF, query = "") => atlasWorker(file).fetch(new Request(`https://x${NOTES_PATH}${query}`), env);

// What the tool writes under "release-notes" while the environment has recorded no
// version: a release's approved lines, and a line for each feature whose switch it saw on,
// each with the day it was recorded. `notesFor` writes a feature line for every name
// given, whatever its switch is: a store someone changed by hand, or one that is behind.
const CHANGE = { date: "2027-01-12", kind: "change", note: "MP pages open for every seat." };
const feature = (name, date = "2027-01-20") => ({ date, kind: "feature", flag: name, note: PROOF.flags[name].release_note });
const notesFor = (...names) => ({ entries: [...names.map((n) => feature(n)), CHANGE], updated: "2027-01-20T12:00:00Z" });

test("before any version is recorded, the page shows a release's approved lines and the line of each feature whose switch is on, under their days, newest first", async () => {
  const env = { ASSETS: assets(), FLAGS: fakeStore({ state: on("proof-figures", "proof-search"), "release-notes": notesFor("proof-figures", "proof-search") }) };
  const res = await page(env);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "text/html; charset=utf-8");
  const html = await res.text();
  assert.equal(html, BUILT.replace(NO_NOTES,
    '<ol class="notes" data-release-notes>\n' +
    '<li><h3>20 January 2027</h3><ul><li>Pages now show attendance figures.</li><li>The bill list can now be searched.</li></ul></li>\n' +
    '<li><h3>12 January 2027</h3><ul><li>MP pages open for every seat.</li></ul></li>\n' +
    '</ol>\n<p class="asof">Last updated <time datetime="2027-01-20">20 January 2027</time>.</p>'),
  "the built page with the notes in place of its one line, and nothing else changed");
  assert.doesNotMatch(html, /No release notes yet/);
  assert.deepEqual(env.FLAGS.calls.map(([key]) => key).sort(), ["release-notes", "state"], "the two keys, each read once");
});

// ── versions: the blocks are the tool's ─────────────────────────────────

// V1 is the document the tool wrote under "release-notes" at v9.0.0 when these two were run, in
// this order, against the stores of its own test suite (nothing on Cloudflare). It is the
// document v7.0.0 and v8.0.0 wrote, plus the two fields v9.0.0 adds to every document it writes:
// "entry", the id of the log entry of the write, and "after", the entry it was written from.
//   flags before-notes --env preprod --note "<each of the six lines>"
//   flags release --env preprod --sha <commit> --version v1.0.0 --note "Added a release notes page."
// The same file is what the browser test puts in a local store (frontend/shell-contract/notes-page.test.mjs).
const ADDED = "Added a release notes page.";
const BEFORE_V1 = [
  "The atlas covers India.",
  "The country list shows each country's latest national result and its V-Dem rating, and has a search.",
  "India has a national page, a page for each state, MP pages and MLA pages.",
  "India: every Lok Sabha seat on a state page opens its MP page, and an MP address that names no seat says so and lists the state's seats.",
  "Every page follows the theme chosen for the site and has the row of the site's apps at the top.",
  "Pages are laid out to a phone's width.",
];
/** The page's blocks as `[heading, lines]` pairs, top to bottom, read from its markup; none when it says there are none. */
const blocksOf = (html) => [...(html.match(/<ol class="notes" data-release-notes>[\s\S]*?<\/ol>/)?.[0] ?? "").matchAll(/<li><h3>([^<]*)<\/h3><ul>([\s\S]*?)<\/ul><\/li>/g)]
  .map((m) => [m[1], [...m[2].matchAll(/<li>([^<]*)<\/li>/g)].map((li) => li[1])]);
const text = (s) => s.replaceAll("&#39;", "'").replaceAll("&amp;", "&");

test("a store holding v1.0.0 and the lines from before versions: the version's block under its heading, then \"Before v1.0.0\", each line as approved", async () => {
  // the deployed Worker, which reads flags.json
  const res = await worker.fetch(new Request(`https://x${NOTES_PATH}`), { ASSETS: assets(), FLAGS: fakeStore({ "release-notes": V1 }) });
  assert.equal(res.status, 200);
  const html = await res.text();
  const blocks = blocksOf(html).map(([heading, lines]) => [text(heading), lines.map(text)]);
  assert.deepEqual(blocks, [["v1.0.0 \u00b7 30 December 2026", [ADDED]], ["Before v1.0.0", BEFORE_V1]]);
  assert.doesNotMatch(html, /No release notes yet/);
  assert.match(html, /<p class="asof">Last updated <time datetime="2026-12-30">30 December 2026<\/time>\.<\/p>/);
  // the two fields the tool's v9.0.0 writes into the document name log entries: the page shows neither
  assert.deepEqual([typeof V1.entry, typeof V1.after], ["string", "string"], "the fixture is a document v9.0.0 wrote");
  for (const id of [V1.entry, V1.after]) assert.equal(html.includes(id), false, "a log entry's id on the page");
  // the built page with the notes in place of its one line, and nothing else changed
  assert.equal(html.replace(/<ol class="notes"[\s\S]*?<p class="asof">[\s\S]*?<\/p>/, NO_NOTES), BUILT);
});

test("the lines from before versions, recorded while no version is: nothing of them is shown, and the page says there are no notes", async () => {
  // what the tool leaves in the store after `flags before-notes` alone: the lines wait in its
  // release record, and the document the page reads has none of them
  const waiting = { version: 1, updated: "2026-12-30T09:00:00Z", entries: [] };
  assert.equal(await (await page({ ASSETS: assets(), FLAGS: fakeStore({ "release-notes": waiting }) })).text(), BUILT);
  // and lines someone put under "before" by hand, with no version of the tool's form to head them
  for (const version of [undefined, "", "1.0.0", "v1.0", "v1.0.0-rc.1", "<b>v1.0.0</b>"]) {
    const doc = { ...waiting, before: { version, notes: BEFORE_V1 } };
    const html = await (await page({ ASSETS: assets(), FLAGS: fakeStore({ "release-notes": doc }) })).text();
    assert.equal(html, BUILT, JSON.stringify(version));
  }
});

test("versions are shown highest first, each under the day it was recorded, and \"Before\" is last, whatever order the store holds them in", async () => {
  const line = (version, released, note, date = released) => ({ date, kind: "change", note, version, released });
  const doc = { version: 1, updated: "2027-03-02T09:00:00Z", before: V1.before, entries: [
    line("v1.2.0", "2027-01-14", "A line of v1.2.0."),
    V1.entries[0],
    line("v1.10.0", "2027-03-02", "A line of v1.10.0."),
    // added to v1.2.0 a day after it was recorded: under the version, not under a day of its own
    line("v1.2.0", "2027-01-14", "A second line of v1.2.0.", "2027-01-15"),
    // a release from before versions: no version, so it is with the lines from before, after the recorded ones
    { date: "2026-12-20", kind: "change", note: "MP pages open for every seat." },
  ] };
  const html = await (await page({ ASSETS: assets(), FLAGS: fakeStore({ "release-notes": doc }) })).text();
  assert.deepEqual(blocksOf(html).map(([heading, lines]) => [text(heading), lines.map(text)]), [
    ["v1.10.0 \u00b7 2 March 2027", ["A line of v1.10.0."]],
    ["v1.2.0 \u00b7 14 January 2027", ["A line of v1.2.0.", "A second line of v1.2.0."]],
    ["v1.0.0 \u00b7 30 December 2026", [ADDED]],
    ["Before v1.0.0", [...BEFORE_V1, "MP pages open for every seat."]],
  ]);
});

test("a feature's line under a version follows its switch like any other: shown while it is on, and gone with it", async () => {
  const doc = { ...V1, entries: [{ date: "2027-01-20", kind: "feature", flag: "proof-figures", note: PROOF.flags["proof-figures"].release_note, version: "v1.0.0", released: "2026-12-30" }, ...V1.entries] };
  const shown = async (state) => blocksOf(await (await page({ ASSETS: assets(), FLAGS: fakeStore({ state, "release-notes": doc }) })).text()).map(([heading, lines]) => [text(heading), lines.length]);
  assert.deepEqual(await shown(on("proof-figures")), [["v1.0.0 \u00b7 30 December 2026", 2], ["Before v1.0.0", 6]]);
  assert.deepEqual(await shown(on()), [["v1.0.0 \u00b7 30 December 2026", 1], ["Before v1.0.0", 6]]);
  // the deployed Worker declares no switch, so the feature's line cannot show there
  const live = await (await worker.fetch(new Request(`https://x${NOTES_PATH}`), { ASSETS: assets(), FLAGS: fakeStore({ state: on("proof-figures"), "release-notes": doc }) })).text();
  assert.equal(live.includes(PROOF.flags["proof-figures"].release_note), false);
});

test("each environment's page shows its own store's notes and nothing of the other's", async () => {
  // pre-prod has recorded the preview of v1.0.0; live has recorded nothing yet
  const preprod = { ASSETS: assets(), FLAGS: fakeStore({ "release-notes": V1 }) };
  const live = { ASSETS: assets(), FLAGS: fakeStore() };
  const at = async (env) => (await worker.fetch(new Request(`https://x${NOTES_PATH}`), env)).text();
  assert.equal(await at(live), BUILT, "live's store holds no notes: the page as built");
  assert.equal(blocksOf(await at(preprod)).length, 2);
  assert.deepEqual(live.FLAGS.calls.map(([key]) => key), ["release-notes"], "one read, of its own store");
  // and once live has its own record, with its own day and its own line (as the tool writes a
  // first version that has no line from before it: "before" names the version and holds none)
  live.FLAGS.values["release-notes"] = { version: 1, updated: "2027-01-02T10:00:00Z", before: { version: "v1.0.0", notes: [] },
    entries: [{ ...V1.entries[0], date: "2027-01-02", released: "2027-01-02", note: "Only live has this line." }] };
  assert.deepEqual(blocksOf(await at(live)), [["v1.0.0 \u00b7 2 January 2027", ["Only live has this line."]]]);
  assert.deepEqual(blocksOf(await at(preprod)).map(([heading]) => heading), ["v1.0.0 \u00b7 30 December 2026", "Before v1.0.0"]);
});

test("a switch that is off appears nowhere in the page: not its name, its description or its note", async (t) => {
  quiet(t);
  // proof-figures and proof-chart, which needs it, are on. proof-search is stored as off
  // and proof-banner is not stored at all. The notes document still carries a line for
  // every one of the four, and one for a switch this build does not declare, as a store
  // changed outside the tool could; one of the lines is a description.
  const hidden = ["proof-search", "proof-banner"];
  const doc = notesFor(...NAMES);
  doc.entries.push({ date: "2027-01-20", kind: "feature", flag: "not-in-this-build", note: "A feature of some other build is here." },
    { date: "2027-01-20", kind: "feature", flag: "proof-search", note: PROOF.flags["proof-search"].description, description: PROOF.flags["proof-search"].description });
  const state = { ...on("proof-figures", "proof-chart"), flags: { ...on("proof-figures", "proof-chart").flags, "proof-search": { on: false, since: "2027-01-21T09:00:00Z" } } };
  const stores = {
    "the Worker alone": { ASSETS: assets(), FLAGS: fakeStore({ state, "release-notes": doc }) },
    "through site-shell": { ASSETS: assets(), FLAGS: fakeStore({ state, "release-notes": doc }), SHELL: shell() },
    "site-shell failing": { ASSETS: assets(), FLAGS: fakeStore({ state, "release-notes": doc }), SHELL: shell({ fail: "fault: compose threw" }) },
  };
  for (const [how, env] of Object.entries(stores)) {
    const res = await page(env);
    assert.equal(res.status, 200, how);
    const served = (await res.text()) + JSON.stringify([...res.headers]);
    assert.ok(served.includes("Pages now show attendance figures."), `${how}: the feature that is on has its line`);
    assert.ok(served.includes("Attendance is also drawn as a chart."), `${how}: and so has the one that depends on it`);
    assert.ok(served.includes(CHANGE.note), `${how}: and the release's approved line`);
    for (const name of hidden) {
      assert.equal(served.includes(name), false, `${how}: names ${name}`);
      assert.equal(served.includes(PROOF.flags[name].description), false, `${how}: describes ${name}`);
      assert.equal(served.includes(PROOF.flags[name].release_note), false, `${how}: carries the note of ${name}`);
    }
    assert.equal(served.includes("not-in-this-build"), false, how);
    assert.equal(served.includes("A feature of some other build is here."), false, how);
    // no switch is named, not even one that is on; a description is the owner's sentence, never a visitor's
    for (const name of NAMES) {
      assert.equal(served.includes(name), false, `${how}: names ${name}`);
      assert.equal(served.includes(PROOF.flags[name].description), false, `${how}: describes ${name}`);
    }
    const lines = [...served.match(/<ol class="notes"[\s\S]*?<\/ol>/)[0].matchAll(/<ul>([\s\S]*?)<\/ul>/g)]
      .flatMap((m) => [...m[1].matchAll(/<li>([^<]*)<\/li>/g)].map((li) => li[1]));
    assert.deepEqual(lines, ["Pages now show attendance figures.", "Attendance is also drawn as a chart.", CHANGE.note],
      `${how}: those three lines and no other`);
  }
});

test("a switch held off by its dependency has no line, and gets it back with the dependency", async () => {
  const doc = notesFor("proof-figures", "proof-chart");
  const store = fakeStore({ state: on("proof-chart"), "release-notes": doc });
  const held = await (await page({ ASSETS: assets(), FLAGS: store })).text();
  for (const name of ["proof-figures", "proof-chart"]) assert.equal(held.includes(PROOF.flags[name].release_note), false, name);
  assert.ok(held.includes(CHANGE.note));
  const back = await (await page({ ASSETS: assets(), FLAGS: fakeStore({ state: on("proof-chart", "proof-figures"), "release-notes": doc }) })).text();
  for (const name of ["proof-figures", "proof-chart"]) assert.ok(back.includes(PROOF.flags[name].release_note), name);
});

test("a feature whose switch was removed with the feature kept keeps its line; one that was scratched loses it", async () => {
  const retired = (settled) => ({ ...PROOF, flags: { "proof-search": PROOF.flags["proof-search"] },
    retired: [{ name: "proof-figures", settled, removed: "2027-02-01", pr: "https://github.com/akshaydev17-portfolio-apps/election-atlas/pull/2" }] });
  const env = () => ({ ASSETS: assets(), FLAGS: fakeStore({ state: on("proof-figures"), "release-notes": notesFor("proof-figures") }) });
  assert.ok((await (await page(env(), retired("on"))).text()).includes("Pages now show attendance figures."));
  assert.equal((await (await page(env(), retired("scratched"))).text()).includes("Pages now show attendance figures."), false);
});

test("the deployed Worker reads flags.json, which declares no switch: only a release's own lines can show", async () => {
  const env = { ASSETS: assets(), FLAGS: fakeStore({ state: on(...NAMES), "release-notes": notesFor(...NAMES) }) };
  const html = await (await worker.fetch(new Request(`https://x${NOTES_PATH}`), env)).text();
  assert.ok(html.includes(CHANGE.note));
  for (const name of NAMES) assert.equal(html.includes(PROOF.flags[name].release_note), false, name);
});

test("with no notes, no store, or a store that cannot be read, the page is served as built and says there are none", async (t) => {
  const errors = quiet(t);
  const down = fakeStore({ state: on("proof-figures"), "release-notes": notesFor("proof-figures") });
  down.down = true;
  const cases = {
    "nothing stored": { ASSETS: assets(), FLAGS: fakeStore() },
    "only a state": { ASSETS: assets(), FLAGS: fakeStore({ state: on("proof-figures") }) },
    "no notes left to show": { ASSETS: assets(), FLAGS: fakeStore({ state: on(), "release-notes": notesFor("proof-figures").entries.slice(0, 1) }) },
    "not a notes document": { ASSETS: assets(), FLAGS: fakeStore({ "release-notes": "not json" }) },
    "no store bound": { ASSETS: assets() },
    "the store is down": { ASSETS: assets(), FLAGS: down },
  };
  for (const [how, env] of Object.entries(cases)) {
    const res = await page(env);
    assert.equal(res.status, 200, how);
    assert.equal(await res.text(), BUILT, how);
  }
  assert.ok(errors.mock.callCount() >= 1, "an unreadable store is logged");
});

test("the answer carries no validator of the built file, so a browser never revalidates old notes into a 304", async () => {
  const headers = { etag: '"built"', "last-modified": "Tue, 03 Nov 2026 08:00:00 GMT", "content-length": String(BUILT.length), "cache-control": "public, max-age=0, must-revalidate" };
  for (const FLAGS of [fakeStore({ "release-notes": notesFor() }), fakeStore()]) {
    const res = await page({ ASSETS: assets(headers), FLAGS });
    assert.deepEqual([res.headers.get("etag"), res.headers.get("last-modified"), res.headers.get("content-length")], [null, null, null]);
    assert.equal(res.headers.get("cache-control"), "public, max-age=0, must-revalidate");
  }
});

/** SHELL: compose() marks the page (reading its body, as the RPC transfer does). */
function shell({ fail } = {}) {
  const calls = { compose: [], bodies: [] };
  return {
    calls,
    compose: async (res, opts) => {
      calls.compose.push(opts);
      const body = await res.text();
      calls.bodies.push(body);
      if (fail) throw new Error(fail);
      return new Response(body.replace('<meta charSet="utf-8"/>', "$&<script data-site-shell></script>"), {
        headers: { "content-type": "text/html", "x-site-shell": `test; app=${opts.app}` },
      });
    },
  };
}

test("with SHELL bound the page is composed as the atlas's, with its notes; with site-shell failing it is served with them, as built", async (t) => {
  quiet(t);
  const FLAGS = () => fakeStore({ "release-notes": notesFor() });
  const filled = withNotes(BUILT, { entries: [CHANGE], updated: "2027-01-20T12:00:00Z" });

  const bound = { ASSETS: assets(), FLAGS: FLAGS(), SHELL: shell() };
  const composed = await page(bound, PROOF, "?x=1");
  assert.equal(composed.headers.get("x-site-shell"), "test; app=atlas");
  assert.deepEqual(bound.SHELL.calls, { compose: [{ app: "atlas" }], bodies: [filled] });
  assert.equal(await composed.text(), filled.replace('<meta charSet="utf-8"/>', "$&<script data-site-shell></script>"));

  const failing = { ASSETS: assets({ etag: '"built"' }), FLAGS: FLAGS(), SHELL: shell({ fail: 'Worker "site-shell" not found.' }) };
  const res = await page(failing);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-site-shell"), null);
  assert.equal(res.headers.get("etag"), null);
  assert.equal(await res.text(), filled, "the notes are not lost with site-shell");
  assert.deepEqual(failing.ASSETS.calls, [NOTES_PATH, NOTES_PATH], "the same page fetched again");
});

test("a note is written as text, whatever the store holds", () => {
  const html = notesHtml({ entries: [
    { date: "2027-01-20", note: `<script>alert("x")</script> & 'more'` },
    { date: "</time><script>x</script>", note: "A day that is not a day." },
    { date: "2027-13-40", note: "A month that is not a month." },
  ], updated: "<b>now</b>" });
  assert.doesNotMatch(html, /<script|<b>/);
  assert.match(html, /<li>&lt;script&gt;alert\(&quot;x&quot;\)&lt;\/script&gt; &amp; &#39;more&#39;<\/li>/);
  assert.match(html, /<li><h3>&lt;\/time&gt;&lt;script&gt;x&lt;\/script&gt;<\/h3><ul><li>A day that is not a day\.<\/li><\/ul><\/li>/);
  assert.match(html, /<li><h3>2027-13-40<\/h3>/);
  assert.doesNotMatch(html, /Last updated/, "a time that is not a time is left out");
  // under a version too: a line from before versions, and one of a version, are text
  const versioned = notesHtml({ entries: [{ version: "v1.0.0", date: "<i>today</i>", note: "<b>bold</b>" }], before: { version: "v1.0.0", notes: ["<img src=x onerror=alert(1)>"] }, updated: "2027-01-20T12:00:00Z" });
  assert.doesNotMatch(versioned, /<i>|<b>|<img/);
  assert.match(versioned, /<li><h3>v1\.0\.0 \u00b7 &lt;i&gt;today&lt;\/i&gt;<\/h3><ul><li>&lt;b&gt;bold&lt;\/b&gt;<\/li><\/ul><\/li>\n<li><h3>Before v1\.0\.0<\/h3><ul><li>&lt;img src=x onerror=alert\(1\)&gt;<\/li><\/ul><\/li>/);
  assert.match(versioned, /Last updated <time datetime="2027-01-20">20 January 2027<\/time>\./);
});

test("notes that are not a date and a sentence are left out; with none left the page keeps its line", () => {
  const junk = { entries: [null, "a note", { note: "No date." }, { date: "2027-01-20" }, { date: "2027-01-20", note: "" }, { date: 20270120, note: "x" }] };
  assert.equal(notesHtml(junk), "");
  assert.equal(notesHtml(null), "");
  assert.equal(notesHtml({ entries: "all of them" }), "");
  assert.equal(withNotes(BUILT, junk), BUILT);
  assert.equal(withNotes("<html>a page with no place for notes</html>", { entries: [CHANGE] }), "<html>a page with no place for notes</html>");
  // a note that holds a replacement pattern is still only text
  assert.ok(withNotes(BUILT, { entries: [{ date: "2027-01-20", note: "Costs $& and $1 now." }] }).includes("<li>Costs $&amp; and $1 now.</li>"));
});

test("no other page of the atlas reads the switch store", async () => {
  const FLAGS = fakeStore({ state: on(...NAMES), "release-notes": notesFor(...NAMES) });
  const ASSETS = { fetch: async () => new Response("<html></html>", { headers: { "content-type": "text/html" } }) };
  for (const path of ["/elections/", "/elections/?page=2", "/elections/india/", "/elections/india/state/?s=IN-UP", "/elections/india/mp/", "/elections/india/mla/",
    "/elections/india/data/manifest.json", "/elections/release-notes/index.html", "/elections/release-notes/x"]) {
    await atlasWorker(PROOF).fetch(new Request(`https://x${path}`), { ASSETS, FLAGS });
  }
  assert.deepEqual(FLAGS.calls, []);
});
