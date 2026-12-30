# 4. Feature switches are read through OpenFeature from a store per environment; the release notes are a public page

Status: Accepted. How the page is built and drawn is superseded by
[ADR 0014](0014-site-shell-draws-the-release-notes-page.md) (2026-12-30).
Date: 2026-12-29

## Context

The owner approved feature switches for every portfolio app on 2026-12-29, so that a feature
found not good enough on pre-prod can be tuned, or scratched and rebuilt, without holding up
everything merged after it, and so that a feature that depends on another cannot go live
without it. The approved design, in short:

- each app has one Cloudflare key-value store per environment, holding whether each switch is on;
- app code reads a switch through the OpenFeature interface and never reads the store itself,
  so another provider can take its place later without a change to the app;
- one `flags.json` per app declares each switch, the switches it depends on and the line a
  visitor reads once it is on;
- a switch whose dependency is off reads as off;
- turning a switch on in live needs the owner's recorded word;
- every app has a public release-notes page under its own path, showing released features and
  approved notes only, and never a switch that is off in live.

Separately, since 2026-12-29 a release to the live site runs only on the owner's explicit word
for that release, and a broken live release is rolled back at once and reported after.

The shared part is built and released: version 2.0.0 of the `portfolio-app` tool's actions
(`akshaydev17-portfolio-apps/my-skills-package`). It has the declaration and its merge check
(`flags check`), the stores and the commands that turn a switch and record a release, a rule in
`check-env` for the store binding, and the reader, an OpenFeature provider in one file with no
imports. Its README ("Feature switches") is the contract an app follows. The atlas is the first
app to follow it. The workflows here already took the tool at `@v2.0.0`.

The two stores exist: `election-atlas-flags` (id `d3a0c4ff3fd446e48734f2c4ca9c4e10`) and
`election-atlas-flags-preprod` (id `d18f40c4d9ea434f888633ecaeb598c5`). They were created on
the owner's side, not by this change. An id is not a secret.

## Decision

1. **`flags.json` declares no switch.** Nothing in the atlas is behind a switch yet, and a
   switch invented to have something to show would be a declared feature with no feature. The
   file is `{"version": 1, "flags": {}, "retired": []}`, at the repository's root, where the
   tool reads it. The reader, the binding and the page are proved with switches that exist only
   in tests (decision 8) and are never in `flags.json`.

2. **Each Worker binds its own store as `FLAGS`.** `backend/wrangler.jsonc` binds the live
   store at the top level and the pre-prod store in `env.preprod`. Wrangler does not inherit a
   binding into an environment, so each is written out.
   `frontend/shell-contract/config.test.mjs` holds both ids as wrangler resolves them, and that
   neither Worker is given the other's. `check-env` refuses a config whose twin has the live
   store.

3. **The Worker asks OpenFeature; the provider is the tool's file, copied and never edited.**
   `backend/src/flags-provider.mjs` is `reader/flags-provider.mjs` of the tool at `v2.0.0`,
   byte for byte, which is how the tool's README says to take it (it publishes no package).
   `backend/src/flags.test.mjs` holds the copy to its sha256, so an edit here fails a test. A
   later version of the tool is taken by copying its file and changing the hash in the same
   pull request. `backend/src/flags.js` is the atlas's only code around it: one provider and
   one OpenFeature client for the life of a running copy of the Worker, so the provider keeps
   the last state it read. The read-time rules are the provider's and are not restated in code
   here: a switch is on only when this build declares it, the store holds it as on and all it
   depends on is on; a store that cannot be reached gives the last state that copy read, and
   all off when it has read none; the caller's default never decides.

4. **The SDK is `@openfeature/server-sdk` 1.23.0 with `@openfeature/core` 1.12.0**, exact
   versions, the pair the tool was probed with. They are the Worker's first dependencies, so
   `backend/` now has a `package-lock.json`, and the workflows run `npm ci --ignore-scripts`
   there before anything loads or bundles the Worker (neither package has an install script).

5. **`nodejs_compat` is not set.** The SDK imports `node:events` and `async_hooks`.
   Cloudflare's documentation (the Node.js compatibility page, read 2026-12-29) says that from
   the compatibility date 2026-08-04 Workers turns `nodejs_compat` on by default; the atlas's
   date is 2026-10-10. The tool's README, which tells a Worker to set the flag, records the same
   of its own probe: at 2026-10-10 it ran with and without it. Here the Worker runs in local
   workerd with no flag and bundles with no warning. `config.test.mjs` holds the date at or
   after 2026-08-04 with no flag, so a change to either is seen. If the first pre-prod deploy
   refuses the upload for those two imports, the correction is one line,
   `"compatibility_flags": ["nodejs_compat"]`.

6. **The release notes are one page, `/elections/release-notes/`, served by this Worker.**
   - It is under the atlas's own path. No route was added: the live Worker's routes and the
     twin's already cover `/elections*`. No other app and no site-wide path is touched.
   - The page is built like the country list, by `frontend/landing/` (it is part of the app's
     root, not of a country's pages), and says "No release notes yet." The path is in the
     config's `run_worker_first` list, so the Worker answers it: for each request it asks the
     provider for `releaseNotes()` and writes what comes back in place of that line
     (`backend/src/release-notes.js`), as text, then passes the page through site-shell like the
     other five. The trail reads Election Atlas › Release notes.
   - **It shows what the provider returns and nothing else.** The provider drops a feature's
     line unless its switch reads as on in that running copy (or this build lists the switch as
     retired with the feature kept), and returns a date and a line for each, never a switch's
     name. The Worker adds nothing from `flags.json` to the page. So a switch that is off
     appears nowhere on the page or in its data, by name, description or note.
   - With no binding, a store that cannot be read, an unreadable document or nothing recorded,
     the page is served as built. A failure to read never fails the page.
   - The response carries no `etag` or `last-modified`: the page changes with the store and
     not with a deploy, so a browser must not revalidate it against the file.
   - `flags.json` is at the repository's root, which `backend/build_site.py` publishes from.
     It is added to the files that are not published. The file is public in the repository
     anyway; the point is that the site serves no list of switches.

7. **The page is linked from the foot of the country list, `/elections/`.** The owner's words
   were that release notes "should be visible on the app page", for every app. The design
   names no place more exactly. The country list is the atlas's root, the page the site path's
   "Election Atlas" leads to, and its footer is where a visitor looks for such a link. The four
   atlas pages under `/elections/india/` do not carry it. This placement is this change's
   reading and is cheap to move.

8. **Proved with switches that exist only in tests.**
   - `backend/src/flags.test.mjs`: the Worker, the real SDK, the tool's provider and a stand-in
     store, under Node. On, off, held off by a dependency, not declared, no binding, a store
     that fails, a type mismatch; and the page with every one of those, where a switch that is
     off is searched for in the body and the headers by its name, its description and its note.
   - `frontend/shell-contract/flags.test.mjs`: local workerd (`wrangler dev`), the deployed
     config's bindings, a local key-value store the test fills, and the real site-shell. First
     the Worker as deployed, which declares no switch. Then the same Worker handed a
     declaration of the test's own (`frontend/shell-contract/fixtures/`, a directory the tool's
     merge check does not search), so that the SDK and the provider run in workerd against a
     real KV binding: a dependency held off, then on; the pre-prod twin reading its own store
     and not the live one; an unreadable store.

9. **CI runs the tool's `flags check` at `@v2.0.0`** in the test job, on every pull request. It
   reads tracked files and needs no token. Every `uses:` line of the tool is still one version;
   there are twelve lines and seven actions now, and `backend/test_workflows.py` holds the
   count, the one version, that no workflow reads or writes a store, and that the Worker's
   dependencies are installed before each step that loads it.

10. **The smoke check of every deploy asks for the page** (`backend/smoke.py`): the country
    list links it, it answers 200 composed by the right site-shell, and it has exactly one
    place for its notes. It does not judge which notes: that is the store's to say.

## Consequences

- **The Worker's upload grows from 12.86 KiB (gzip 4.19 KiB) to 67.26 KiB (gzip 15.56 KiB)**,
  by wrangler 4.151.1's `Total Upload` line for the same dry run before and after. Nearly all
  of it is the SDK. Only the release-notes page uses it today; the first switch read in the
  Worker uses it on that route too.
- **Only the release-notes page reads the store.** A request for it reads the notes, and the
  state at most once every 5 seconds per running copy; KV may cache each for 30 and 60 seconds.
  The other pages, the data files and the bill PDFs make no read, which a test holds. A switch
  read added to a route later adds the state read to that route.
- A flip shows on the page within a minute or two, by the tool's reading of Cloudflare's
  documentation. Not measured.
- A visitor sees one new link, "Release notes", at the foot of `/elections/`, and one new page.
  **Until a release is recorded with a note, the live page says "No release notes yet."**
  Notes reach a store through the tool's `flags release`, run by hand after a release with the
  lines the owner approved.
- The deploy token must be allowed to deploy a Worker that binds a KV namespace. If it is not,
  the first pre-prod deploy fails at `wrangler deploy`, with the live site untouched.
- A release of a commit from before this change still works: the deploy's install step does
  nothing when the commit has no `backend/package-lock.json`.
- Dependabot here watches the workflows' actions only (ADR 0003), so the SDK's version moves
  by hand, as the frontend's packages do.
- Adding a switch is now two edits in one pull request, the declaration and the read, and the
  merge check refuses either alone. A call written inside a comment counts as a read, so
  `backend/src/flags.js` describes the call without writing one.

## Where this differs from the design report and the tool's README, and why

| they say | built | why |
|---|---|---|
| the tool's README: the Worker sets `nodejs_compat` | not set | decision 5: on by default at this compatibility date; the README's own probe says the same |
| the design: a page reads switches in the browser, and markup for a switched-off feature is removed | not built | the tool has no reader for pages. A switch that changes what a page shows is read in the Worker that serves the page or its data. The atlas has no switch yet |
| the design: a recorded check on pre-prod before a live turn-on; a per-request override; a `Flag:` line on a pull request | not built | not in the tool at 2.0.0 (its README, "What is not built yet") |
| the owner: release notes "visible on the app page" | a link at the foot of the country list, to a page of their own | decision 7 |

## What the tests show, and what only the first real runs can show

**Run for this change, on one machine, with no Cloudflare access:**

- `portfolio-app check-env` at 2.0.0 over the config, with GitHub asked (read only) for the two
  environments' branch rules: the twin shares nothing with the live Worker; both environments
  take jobs from `main` only.
- `portfolio-app flags check` at 2.0.0: 0 switches declared, every read declared.
- The Worker's unit tests, the workflow and deploy-helper tests, the country list's tests.
- In local workerd with wrangler 4.152.0 and `site-themes` `main`: the site-shell contract, the
  switch store and release-notes tests, and the browser smoke with and without site-shell.
- `wrangler@4.151.1 deploy --dry-run` for both environments: each prints its own `FLAGS` id.
- `actionlint` 1.7.12 over the workflow files.

**Not shown until the first pre-prod deploy:**

- that the deploy token may deploy a Worker bound to a KV namespace;
- that the two ids are the stores named `election-atlas-flags-preprod` and
  `election-atlas-flags`. They were given to this change and not read from the account here;
  the tool's `flags status --env preprod` finds a store by its name and refuses a config bound
  to another id;
- that the deployed Worker starts with the SDK and no `nodejs_compat` flag (decision 5);
- that `site-shell-preprod` composes the new page behind the sign-in gate, which the deploy's
  smoke check asks;
- the `flags-check` action on a runner, which this change's pull request shows first.

**Added 2026-12-29, after that deploy (CI run 52544794878).** The deploy went through with the
`FLAGS` binding, and the Worker started with the SDK and no flag. Its smoke check then failed:
`404 /elections/release-notes/`. The page was served: read from pre-prod afterwards with the
service token it answered 200, composed by site-shell-preprod, with the store never written.
The 404 was the version before the deploy answering in the deploy's first seconds. ADR 0005
records it and what the deploy's check does now. Still not shown: that the two ids are the
stores of those names, and how long a flip takes.

**Not shown until later:**

- the live store's binding and the public page: the first release;
- a page with notes on it from a real store: the first `flags release`, on pre-prod or live;
- how long a flip takes to show, and what KV's edge cache does: local KV models neither;
- a real switch: the first feature merged behind one.

**Added 2026-12-30.** ADR 0007 moves the tool to `v8.0.0` and changes three things recorded
above. The provider file is the tool's as of `v7.0.0`, which `v8.0.0` kept (decision 3 named
`v2.0.0`), with a new hash.
The page draws the provider's blocks, each under a version's heading or "Before v1.0.0", where
decision 6 had the Worker write a date and a line for each note. And two of the tool's steps now
read the stores' release records, the release gate before a deploy and the release's tag step
after it, where decision 9 said no workflow reads or writes one; still no workflow writes one. A page with notes on it from a real store is still not shown.

## Alternatives considered

- **Calling the provider directly, without the SDK.** The tool measured its own probe at 7.76
  KiB against 53.28 KiB. Rejected: the approved design has app code read through OpenFeature
  so that the provider can be swapped; calling this provider's functions would tie the Worker
  to it.
- **Building the notes into the page at deploy time.** No store read per request. Rejected: the
  notes change when a switch is flipped or a release is recorded, with no deploy, and an
  emergency switch-off must take a feature's line away at once.
- **A JSON address the page fetches in the browser.** Rejected: one more public address to keep
  free of switched-off features, and a page that is empty until a script runs. The Worker
  already rewrites pages on their way out.
- **A switch declared now, to prove the path with a real one.** Rejected by decision 1.
- **A copy of the provider edited for the atlas.** Rejected: the read-time rules are the
  tool's, the same for every app, and the hash test keeps it that way.
- **The link on every atlas page.** Four more footers, in the Next.js pages, for a page that
  will hold a handful of lines. Not chosen now; see decision 7.
