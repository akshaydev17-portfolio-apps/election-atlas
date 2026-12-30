# Election Atlas

A data-driven map of India's elected representatives, from India to state to MP or MLA, built only from published government sources. It is served at
[akshayprabhakant.com/elections/india](https://akshayprabhakant.com/elections/india/)
by this repository's Worker.
The Worker answers the old address, `/work/election-atlas/*`, with a permanent redirect (308)
to the same path under `/elections/india/`, query kept.

The same Worker serves the country list at
[akshayprabhakant.com/elections](https://akshayprabhakant.com/elections/): one card per
country with its latest national result, A to Z, ten to a page with the page in the address
(`/elections/?page=3`), and a search that runs on the device over one small index of every
country. **Which countries it lists comes from D1, not from a hand-kept list**
(`backend/d1/countries.py`): a country whose published national result D1 holds, and whose
country page (`/elections/<slug>/`) the site has. One query shape reads every country's latest
seats (the members its national house returned, or the published allocation where seats go to
lists or to a state's electors), and its votes only where each voter casts one ballot; no
country, house or electoral system is named in it. The live site
lists India; pre-prod also lists the [national records](#national-records). Each card's picture is
the country's result map where the atlas publishes seat boundaries (India), and otherwise its
outline (Natural Earth, public domain) filled with its flag (flag-icons, MIT), both generated
at build time as WebP (`frontend/landing/`). The page self-hosts one Newsreader subset that
covers Latin Extended-A, so an accented name never pulls a second font file.

The shared site theme comes from site-shell (`akshaydev17-portfolio-apps/site-themes`, `shell/`). The Worker binds
it as `SHELL` and passes each page's HTML (the four atlas pages, the country list and each [country page](#national-records))
through its `compose()`, which adds the theme's boot script and tokens right after
`<meta charset>`, and fills the `<site-slot name="site-path">` at the top of each page's masthead
(`frontend/components/SitePath.tsx`, and the country list's header) with the site path: the row of
the site's apps, with Election Atlas current and linked to the country list, then on its own line
the page's trail (Election Atlas › India › state › seat; none on the country list, the atlas's
root). The page's own heading sits under both. A page's HTML is one file for every query, so the
Worker first writes the crumbs for the request's query into the slot, named from the same data
files the page reads (`backend/src/sitepath.js`). The page loads site-shell's own files (its picker
script) from `akshayprabhakant.com/_site/*`, which is routed to site-shell, not to this Worker. It
fails open: with site-shell missing, unreachable or throwing, the page is served exactly as built,
its slot showing the page's own back link, and the `:where(:root)` Classic Light block
(`frontend/app/site-fallback.css`) keeps every shared token defined. The frontend bundles no theme
code: each header renders a plain `<site-theme-picker hide-label>`, which site-shell's script
defines. So `next dev`, which has no Worker in front of it, shows Classic Light from the fallback
block and no picker. For theme work, use the harness in `frontend/shell-contract/` and the browser
smoke with `SITE_THEMES_DIR` (below): they serve `dist/` through this Worker and the real
site-shell, with `/_site/*` answered from site-shell's files as the zone route does. **Deploy
order:** site-shell must exist before this Worker is deployed with the binding, or
`wrangler deploy` refuses.

This repository started from a single commit of that site's `work/election-atlas` tree
(`backend/atlas-source.json` names the commit), carrying published data only: no
history, no bill PDFs and no stored portraits. `CONTEXT.md` defines the terms used here.

## Layout

| path | what |
|---|---|
| `frontend/` | the pages: Next.js 15 + React 19 + TypeScript, a static export with basePath `/elections/india` (national, `state/`, `mp/`, `mla/`), built the way the other apps on the site build theirs |
| `frontend/sweep/` | the MP page sweep: every state page and every seat link of a deployment, opened in a browser; the plain client that asks the host for that browser; and the gate probe: whether that client reaches a host's sign-in gate, asked with no token (below, "The MP page sweep") |
| `frontend/landing/` | the `/elections` country list: its renderer, card pictures, outlines (`outlines.json`, keyed by ISO code), search aliases and font; `backend/build_site.py --db` runs it over the countries `backend/d1/countries.py` derives from D1 |
| `data/` | data the pages read that is not in D1: geometry, regions, parties, MPLADS, Sansad records, member directory, bill indexes, `manifest.json`, `availability.json` |
| `countries/IN/` | everything India-specific: `sources.json` (the publisher registry and each election's source and cross-check), `harvest/` (the harvesters, `countries/IN/harvest/README.md`), `inputs/` (import inputs) and `tests/` |
| `countries/GB/` | the United Kingdom: `sources.json`, the harvester of the 2024 House of Commons result, the manifest of its national record and `tests/` |
| `frontend/country/` | the one national-result page, built for every country D1 holds a national record of |
| `harvest/` | country-neutral harvest code: fetch-and-hash plumbing, the registry reader and the per-record gate `harvest/validate.py`; `topology.py`, which builds the assembly maps from a publisher's polygons; `national.py` and `national_record.py`, the command line, record shape and shape gate every [national record](#national-records) shares; `politefetch.py`, the requests of the scheduled Harvesters (one at a time per host, 1.5 s apart, a request retried 3 times when it got no complete answer or 408, 429 or 5xx, which can pass, and not when the host refused it, as with 403 or 404, so as not to press a host that said no; a host left alone after five failed requests in a row, under the one client string of `config.json`); `probe.py`, which asks sansad.in and the MPLADS portal twelve things and says whether each answered as expected, had nothing published yet or failed; and the Parliament-record Harvester: `parliament.py` (the daily check), `seatmatch.py`, `mpdocs.py`, `publish.py` and `record.py`; and the fund Harvester: `fund.py` (the weekly pass over the MPLADS portal) and `sets.py` (a record kept seat by seat), which publishes and records through the same `publish.py` and `record.py` (below, "The MP documents") |
| `tools/` | the repo-wide gates and builders: the provenance gate and its negative tests, `build-availability.py` (`tools/README.md`) |
| `backend/` | the Cloudflare Worker, its D1 schema, import and export, and the deploy checks |
| `flags.json` | the feature switches the atlas declares (none yet); not published. See [Feature switches and the release notes](#feature-switches-and-the-release-notes) |
| `preprod/` | `contact-columns.json`, the declaration of the columns that hold a person's email address (none); not published. See [Pre-prod](#pre-prod) |
| `docs/` | decision records (not published) |
| `.design/` | design notes (not published) |

## Where the data lives

- **D1 `election-atlas` is the system of record for results and councils of ministers.** `backend/migrations/` is the schema, applied in file order. Every fact row is `provenance = 'published'` by a CHECK constraint and names a `source` row: a publisher in the `publisher` table (the mirror of the registry below), an https URL, the sha256 of the fetched file and when it was fetched.
- **The schema carries many countries.** India's results are documents of the pinned data; another country's election is a *national record* (below, [National records](#national-records)).
- **What the schema holds for them.** Migration 0003 added `country` and `publisher`, a country on every region and party, a name, electoral system and `national` flag on every house, and the tables a list or two-round election needs (`allocation`, `contest_round`, `round_tally`, `party_line`, `party_link`, `list_member`, `cross_check`). India keeps the ids it had (`ls`, `vs:IN-UP`, party codes as the Election Commission prints them), so two conventions stand side by side: India's unprefixed ids, and `<CC>:<id>` (`GB:commons`, `GB:Lab`) for any other country. `backend/d1/migration_proof.py`, which CI runs, proves that it and every later migration change no row, no id and no byte of India's exported files.
- **A local copy of D1 is built with `backend/d1/migrations.py`,** which applies each migration file in one transaction with foreign keys on, as D1 does. Run statement by statement, a migration that rebuilds a table other rows name fails.
- **The JSON under `data/results/` and `data/cabinet/` is a build artifact.** The deploy exports it from D1 (`backend/d1/export.py`) at the same paths and in the same shape the pages have always read.
- **Import inputs.** The import reads the data of the pinned github.io commit, except where `countries/IN/inputs/` holds a file at the same path. `countries/IN/inputs/README.md` lists what is there and why.
- **`data/geo/areas.json` lists the territories drawn as insets.** A state whose territory lies in parts far apart (today Puducherry: Puducherry, Karaikal, Mahe and Yanam) is drawn on its state page as one named inset a part, each to its own scale; the file names each part, gives one point inside it, and records where the names come from. A state absent from it is drawn in one frame. Every map of a state page also zooms: a click or tap on a seat drawn smaller than 24 CSS px zooms in on it instead of acting on it (`frontend/lib/mapview.ts`; `docs/adr/0010-assembly-maps-for-every-legislature.md`, "Seats too small to read").
- **A nation's V-Dem regime tier is frontend config, not data the pages fetch.** `frontend/lib/regime.ts` holds each nation's Regimes of the World tier (V-Dem v16, 2026; data year 2025, as Our World in Data publishes it) and V-Dem's four tier definitions, for the pill on each country's card on `/elections` and the dialog behind it (the country list's renderer reads that module by the card's ISO code, so `build_site.py` runs it under node's type stripping; the nation page itself shows no pill). It is neither in D1 nor under `data/`: the provenance gate is for government-published election facts, and a V-Dem rating is a research classification with its own source, cited in that file.
- **`data/members/ls/2024.json` stays committed and is not in D1.** Its source block names the Sansad directory without a sha256, so it passes `check_provenance.py` but not `harvest/validate.py` until it is re-harvested.
- **The MP documents live in the environment's R2 bucket, under `data/mp/v1/`, and only pre-prod's has any.** The scheduled Harvesters write them, not a deploy: see [The MP documents](#the-mp-documents). The fund record (MPLADS) is among them; the files under `data/mplads/` are shown only where no document is published.
- **The state bill PDFs live in the R2 bucket `election-atlas-docs`.** They are stored under their atlas-relative path, and the Worker streams them with Range support at their old URLs. Each bill manifest (`data/state-legislation/IN-XX/bills/manifest.json`) records the source URL, sha256, size and fetch time of every PDF.

## The provenance gate

Nothing but published data reaches D1, the exported files or the site:

1. `harvest/validate.py` runs over every record inside `backend/d1/ingest.py` and `backend/d1/ingest_national.py` before any SQL is written.
2. D1's constraints refuse any other provenance, a missing source, a publisher that is not in its `publisher` table, a URL that is not https, or a missing sha256.
3. `tools/check_provenance.py <data> --db <D1 copy>` runs over the export and over D1 before every deploy, and fails if D1's `publisher` table differs from the registry in any publisher or any mirrored field.
4. CI runs the negative tests on every pull request: planted synthetic or dummy data must fail each check.

The publisher allow-list lives in one place, `countries/<CC>/sources.json`, which both gates read; its fields and how each gate matches a host are in `tools/README.md`. Adding a publisher is an edit there plus a migration, never an edit to a gate.

## Pre-prod

The atlas has a private twin at `https://preprod.akshayprabhakant.com/elections/`, the site's
shared pre-prod host, where a change is seen before it reaches the live site. A merge to `main`
deploys there and nowhere else; the live site changes only by a [release](#releases). One Cloudflare
Access app covers that whole hostname, so nothing there is public. The twin is `env.preprod` of
`backend/wrangler.jsonc`, deployed with `wrangler deploy --env preprod`:

| | live | pre-prod |
|---|---|---|
| Worker | `election-atlas` | `election-atlas-preprod` |
| routes | `akshayprabhakant.com/elections*`, `/work/election-atlas*` (attached outside the config) | `preprod.akshayprabhakant.com/elections*`, `/work/election-atlas*` (in `env.preprod`) |
| other addresses | `workers.dev` | none |
| D1 database | `election-atlas`, written only by a release | `election-atlas-preprod`, a copy of the live one, given the migrations and documents `main` has that the live one lacks; a pre-prod deploy replaces it with a new copy only when it has to ([When the pre-prod database is copied](#when-the-pre-prod-database-is-copied)) |
| R2 bucket | `election-atlas-docs` | `election-atlas-docs-preprod` |
| switch store (Workers KV, bound as `FLAGS`) | `election-atlas-flags` | `election-atlas-flags-preprod` |
| site-shell | `site-shell` | `site-shell-preprod`, which marks every page with a PRE-PROD ribbon |
| GitHub environment | `production` | `preprod` |

`site-shell-preprod` holds the pre-prod hostname as a Custom Domain. A route on a hostname runs
in front of the Custom Domain on it, so the twin's two routes take the atlas's paths and every
other path stays with `site-shell-preprod`. The twin has no route on the live host, and the live
Worker none on the pre-prod host.

The names are the live ones plus `-preprod`, and before any workflow touches a database or
bucket, or deploys, it runs `portfolio-app check-env`
(`akshaydev17-portfolio-apps/my-skills-package`), which refuses the config if the twin
could reach anything live: a route off the pre-prod host or on a path the live Worker does not
have, a public address, a cron, or the live database, bucket, site-shell or switch store. It also
refuses a database with no entry in `preprod/contact-columns.json`, which declares the columns that
hold a person's email address, for the copy to replace with placeholders. The atlas stores none, so
its list is empty; a migration that adds such a column declares it there, and the `seed` and
`migrate` steps then need the tool's `preprod-owner-email` input too. The workflows read
each environment's database and bucket names from the config (`backend/worker_config.py`) and
never write one in a step. `docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md` records the decisions, what
the tests show and what only the first real runs can;
`docs/adr/0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md` does the same for the release path.

Every workflow takes the tool's actions at one exact version (`@vX.Y.Z`, the same on every `uses:` line), never at a moving tag,
and `.github/dependabot.yml` has Dependabot open a pull request when a newer version is cut.
That pull request is a change like any other: its merge deploys to pre-prod, and the live site
waits for a release. `docs/adr/0003-the-tools-actions-are-pinned-to-one-exact-version.md` records this.

`election-atlas-preprod` is a copy of the live database (the tool's `seed` step), with the
migrations the live one does not have yet applied to the copy (`migrate`) and the documents the
commit lists and the copy does not hold imported into it. So
pre-prod shows the live data plus what `main` has added and no release has taken live yet, and a
merge that adds documents needs nothing run by hand: its own pre-prod job is green and shows
them. The live database gets the same migrations and documents inside the release of that commit
and at no other time ([How new data and a migration reach each database](#how-new-data-and-a-migration-reach-each-database)).
A copy reads the whole live database once and rewrites the twin, so a pre-prod deploy makes one
only when the twin is not already what a copy would give ([When the pre-prod database is copied](#when-the-pre-prod-database-is-copied)),
and none once the account's D1 rows written are close to what its plan includes
([The guard on rows written](#the-guard-on-rows-written)). ADR 0001,
`docs/adr/0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md` and
`docs/adr/0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md`
give the figures.

Each copy is scanned, in every column, for a value shaped like an email address:
`preprod/contact-columns.json` says the atlas stores none, and a copy that holds one fails the
deploy and is emptied. `seed` and `migrate` print no figure about the data, since the repository
and its logs are public: no row count, no count of tables or of migrations. Whether the copy has
the export's tables and rows is one line, `counts match: yes` or `no`. What this
repository's own steps may print is under [The guard on rows written](#the-guard-on-rows-written).

To check a deployment by hand, from a checkout: `python3 backend/smoke.py <base URL>`. The
pre-prod host needs the Access service token in `CF_ACCESS_CLIENT_ID` and
`CF_ACCESS_CLIENT_SECRET`; the script sends it to that host only.

**Which version answered.** A deploy takes a few seconds to reach every machine of Cloudflare's.
Until it has, a request can be answered by the version before it, where a page the deploy adds is
a 404 and a page it changes is the old page; Cloudflare's API says the new version is deployed
before that is over. The first deploy of the release-notes page failed on this: its smoke check
began 0.8 seconds after the deploy, and the one request for the new page was answered 404 by the
version before (CI run 52544794878). So the Worker says which version it is. Every answer its
script gives names the commit it was deployed from, in the `x-atlas-commit` response header
(`backend/src/version.js`): the tag `wrangler deploy --tag` gave the version, read from the
`VERSION` binding (version metadata, in both environments of `backend/wrangler.jsonc`). A deploy
runs the smoke check with `--commit <the commit>`, and then:

- no page is checked before the atlas root has been answered by that commit three times in a row,
  each on a new connection. The wait is bounded (`--wait`, 120 s) and fails saying which commit
  answered instead;
- after that, an answer of the Worker's that names another commit, or none, is asked for again,
  every 5 seconds for up to `--wait` seconds more over the whole run, and then fails as "answered
  by …" whatever its status. An answer the deploy's own commit gave is judged at once and never
  asked twice, a 404 included, so no check passes by being repeated;
- a 5xx that names no commit is judged at once too, and fails as a server error: when the Worker's
  script throws, Cloudflare answers for it and names nothing, so it may be the deploy's own fault.
  Only the wait for the commit goes on through one, within its bound;
- a path that was answered late is named in a `late` line with who answered first.

What this does not cover: the data files and the search index are served by the assets without
running the Worker, so they name no commit, and neither the provenance gate nor the page sweep
reads the header. Both run after the smoke check has seen the new version answer. The header is
public, on the live site too; the commit it names is in this public repository. A version deployed
without a tag, and local workerd, name nothing.
`docs/adr/0005-the-worker-names-its-commit-and-a-deploy-checks-no-page-before-it-does.md` records
the evidence, the decision and what was rejected.

### The MP page sweep

Every Lok Sabha seat on a state page is a link to its MP page, made from the state's Lok Sabha map
(`data/geo/ls/{state}.json`), so a seat opens whether or not a fund or Lok Sabha record has been
added for it. An MP address that names no seat of that map (`?s=IN-WB&c=krishnagar`; the map
spells the seat Krishnanagar) says so and lists the state's seats. An address the atlas itself
gave a seat before the seat's files were renamed still opens that seat: the list is
`RENAMED_SEATS` in `frontend/lib/mp.ts`, today `?s=IN-PB&c=bhatinda` for Bathinda. It holds
renamed addresses only; nothing is matched by likeness.

`frontend/sweep/mp-pages.mjs` checks all of it on a deployment, in a browser. It takes the seats
to expect from the checkout's maps (36 states and territories, 543 seats), and then:

1. opens each state page and reads its seat links, which must be exactly the state's seats;
2. opens each link: the page must draw that seat, fetch nothing of the atlas's that fails, and
   list as many assembly seats as the assembly map (`data/geo/ac`) puts in the seat;
3. opens, in each state, one address that names no seat: the page must say so, list the state's
   seats, and draw no member and no section;
4. opens each renamed address: the page must draw the seat it was renamed to.

A seat page that names a roster (below, "The MP documents") is held to it: the sweep reads that
roster from the host and the page's header must be the roster's entry for its own seat, the
sitting member's name letter for letter with the party's full name (its short name when the list
gives no full one), or "No sitting member" and every former member the roster still lists for the seat. Once any page names a roster, a page
that names none is a failure. A host with no roster published fails nothing: the run prints that
each page names the 2024 winner. The run prints which of the two it found, as a sentence, and adds
no count for it. This compares the pages with what the Harvester published, not with sansad.in:
the sweep asks sansad.in nothing.

A seat page that names the documents of a Parliament record is held to those as well. The sweep
reads them from the host (the registers and the bills, which every such page names, a few times in
a run; a seat's own questions once) and counts again, for the member the roster says sits, what the
page must show: the questions asked, the sitting dates signed of those the register asked for, and
the private members' bills. A page that shows another figure fails, and so does a page that shows a
record for a seat nobody sits for, and a seat with a sitting member whose page shows no record at
all when other pages name their documents (a page still showing the record collected by hand is no
failure). With no record published the run says so and fails nothing.

A seat page that names a fund index (below, "The fund record") is held to it the same way: the
sweep reads that index from the host, and the page must show what the index has for its own seat.
A seat with an entry must show the document the entry names, with as many works as the entry
says, either as a record under a name or as the portal having no record for the term; a seat with
no entry must show its committed record or say that its record has not been added. A page that could not read the document
the index names is a failure, and so is a page that names no index beside pages that do. A host
with no fund record published fails nothing, and the run says that is what it found. The sweep
asks the MPLADS portal nothing.

A page one of whose atlas requests fails (an answer of 400 or above, or no answer) is opened once
more, and the failure is reported only if the second visit has one too. A page whose request fails
on both visits still fails the pre-prod job and blocks the release until the pre-prod deploy is
run again.

A page is read, and then closed, only when everything it has asked the host for is answered. An MP
page asks for its party's symbol in the same step that draws the seat, so the symbol's request is
on the way at the moment the page says it is drawn. Read and closed at that moment, the page never
said what the symbol was answered with: a symbol the deployment lacks passed, with `--direct` the
count of the host's answers was one short for each such page, and the plain client did not send a
symbol's request that was still waiting its turn. A request of the atlas's that has no answer 30 s
after the page is drawn is a failed request.

It prints one row per state and the totals, counted over the whole run: seats, seat links found,
pages opened, and how many pages show a member's name, a party, the development fund, the
Parliament record, assembly seats and news; then how long the run took and how many requests
reached the host, who asked them and how many requests were withheld (below); then every failure.
A section with nothing collected yet (no fund record, no Parliament record, no news) is counted
and fails nothing. It exits 0 only when nothing failed and every `--expect` total holds. `--out`
writes one record per seat, `--summary` appends the counts as a Markdown table,
`--states IN-WB,IN-PB` keeps it to some states, and `--direct` has the browser ask the host itself
(below).

**It runs after every pre-prod deploy**, as the last check of `deploy.yml`'s job, with the
service token of the `preprod` environment (the token never leaves GitHub), held to
`states=36,links=543,opened=543`, and writes the counts to the job summary. When it fails, the
job fails, so GitHub's `preprod` deployment record of the commit ends in `failure` and the
release gate, which passes only on a newest record that ended in `success`, refuses the commit.
A commit is released only after a pre-prod deploy of it whose sweep passed. Both halves were
read, not assumed: the gate's rule in the tool at the commit `v1.0.0` names
(`githubGate` in `portfolio-app`'s `lib/deploys.mjs`), and GitHub's record of a pre-prod job
that failed in a step after the Worker was deployed (run 52370744122, first attempt: record
8912615936 ended in `failure`; the second attempt's record ended in `success`). A re-run of the
pre-prod deploy that passes makes a newer record and opens the gate again. A commit older than
this step was deployed without a sweep, and the gate does not know the difference.

It needs a browser. The pages are a static export: every MP address is answered with the same
HTML and the page's script then reads the address, fetches the data and draws. A plain request
gets a 200 and the same empty frame for a real seat, a seat with nothing collected and a seat
that does not exist, and no seat link at all from a state page, whose map is drawn in script. It
also needs `python3`, for the plain client that asks the host for the browser (below), unless it
is run with `--direct`.

What a run costs our own host: 617 pages, at most 4 open at a time, in one browser profile,
reading only (no form, no POST), about 11,500 requests, about 19 a page. The page requests run the
Worker, and so does one more request of each MP page: which roster is published
(`data/mp/v1/manifest.json`, read from the bucket), and with one published the roster itself, which
a browser then keeps. The chunks and data files are answered as static assets
(`backend/wrangler.jsonc`, `run_worker_first`). The figures in this paragraph were measured before
the MP pages asked for the manifest, so a run now makes about 580 requests more than they say.
Where a Parliament record is published (pre-prod, once the Harvester has run), each MP page reads
up to five more documents and the sweep reads a seat's questions once more: about 4,000 requests
more, and, since the plain client keeps no cache and the manifest then names about 1,100 documents
(about 330 kB), several hundred megabytes more in a run (ADR 0013, "Consequences"; estimated from
the documents' sizes, not measured on a host). The plain client makes a connection for every request, at most 8 at a time,
asks for no compression and keeps no cache, so every file a page asks for is fetched whole each
time: over the assembled site on a laptop the whole sweep asked 11,474 times for 655 MB (249 MB of
script and style chunks, 399 MB of data files) in 28 s. With `--direct` the browser asked for the
same 11,474 addresses in 22 s, and over the network it has most of them compressed, or answered
`304` for a file it already holds (666 of 876 answers for 40 MP pages of the live site). The whole
sweep of pre-prod with `--direct` from a laptop in India, with the service token, took 169 s for
its 617 pages and 11,794 requests (2026-12-29, the commit of run 52411564350, no failure). On a
GitHub runner the whole sweep has not been timed yet: both pre-prod deploys that ran it were
challenged (below), so the first deploy whose sweep runs will say in its job summary. The step is
stopped at 20 minutes.

**The browser draws the pages and asks the host for nothing.** Every request a page makes to the
host (the base URL's own origin) is stopped before it leaves the browser and asked by the sweep's
plain client, `frontend/sweep/plain-client.py`: Python's `urllib`, a new connection for each
request, named `election-atlas-sweep/1` (`USER_AGENT` in `mp-pages.mjs`), carrying the service
token when there is one and no other header. It is the kind of client the deploy's two
plain-request checks are (`backend/smoke.py` as `election-atlas-smoke/1`, `tools/check_provenance.py`
as `check_provenance/1`). The page is handed what the host answered: the status, the headers, the
body, a redirect as a redirect for the browser to follow, an error status as that status, no
answer as a failed request, whose line in the report also says why when the browser's name for
the failure does not (`net::ERR_FAILED … (the plain client: …)`). Chrome still parses, runs and
draws every page, so the counts and the failure rules above are what they were. Before a page is
closed, the requests it is still waiting on are failed in the browser: Chrome sends a request that is
still stopped when its page closes to the host itself. Requests to any other host (fonts, Cloudflare's analytics
script) are the browser's own, as before. The service token is given to the plain client only: it
asks the one origin, follows no redirect, and the browser never holds the token.

Why: twice a pre-prod deploy's sweep was challenged by Cloudflare from a GitHub runner, in front
of the sign-in gate, while the same job's smoke check and provenance gate had just read the same
host with the same token, about 300 plain requests, none refused; and the same sweep, commit and
token passed whole from a laptop in India (617 pages, no failure).

- Run 52411564350 (2026-12-29): the browser under Chrome's own user agent, which says
  `HeadlessChrome`. Answered `403` at the first page, half a second in. Nothing of the answer but
  its status was printed.
- Run 52424127376 (2026-12-29): the browser named `election-atlas-sweep/1`, as Cloudflare advises
  an automated client ("a descriptive `User-Agent` header that identifies your application. You do
  not need to impersonate a browser",
  [Browser Integrity Check](https://developers.cloudflare.com/waf/tools/browser-integrity-check/)).
  Answered `403`, `server: cloudflare`, `cf-mitigated: challenge`, no `cf-access-*` header, body
  "Just a moment... Enable JavaScript and cookies to continue", 31.5 s in, with a 30 s page timeout:
  so a first page was answered, did not draw, and was challenged when it was opened again.

What changed between a page being answered and being challenged is not recorded. One thing fits,
and is an inference: Cloudflare adds two scripts of its own to every HTML page of this zone, for any
client (a plain request is given them too). In a browser they run, and each posts back to the same
host: `POST /cdn-cgi/challenge-platform/…/jsd/oneshot/…`, about 16 KB, Cloudflare's JavaScript
detections reporting on the browser that ran it, and `POST /cdn-cgi/rum`, the Web Analytics
beacon (both read from the live site's pages in headless Chrome, 2026-12-29). A headless browser
on a data-centre address that reports on itself and is then challenged would look like that run.
Nothing is challenged from India, so it could not be reproduced there.

**The plain client only reads.** A request that is not a `GET` or a `HEAD` is refused in the
browser and never sent. The atlas's pages make none. So the sweep does **not** send Cloudflare the
browser-detection report and does **not** send the analytics beacon:

- the report describes a browser, and the client that would hand it in is not one. Passing it on
  would be the plain client presenting a browser's fingerprint as its own;
- a test run should not add 617 page views to Web Analytics.

The two scripts themselves are fetched and run like any other file of the page. Every run prints
how many requests were withheld and where they were going, also when it is none, in its report,
in the job summary and in `--out` (`run.withheld`):

```text
every request to the host was asked by the plain client, none by the browser; 265 requests that were not a read were withheld and never sent: 153 POST /cdn-cgi/rum, 112 POST /cdn-cgi/challenge-platform/h/g/jsd/oneshot/…
```

(The live site's 74 pages, 2026-12-29: more than one of each a page, since a page that does not
draw is opened twice.)

Nothing on Cloudflare was changed for this, the gate still asks every request for the token, and
nothing imitates a browser to Cloudflare or answers a challenge: when the plain client is
challenged the sweep stops and says so (below).

**`--direct`** has the browser ask the host itself, with the token on its own requests to the
host and on no other: what a person's browser does, the way the sweep ran until 2026-12-29, and
the way to compare the two.

**The two ways find the same.** Measured on 2026-12-29 from a laptop in India:

- *The assembled site* (`dist/` behind a stand-in host on the laptop), the whole sweep both ways:
  36 state pages, 543 seat links, 543 opened, the same count in every column and no failure
  either way. The two records are identical but for `at` and `run`, and the host was asked for the
  same 11,474 addresses, each the same number of times. `test:sweep` holds every pull request to
  this over five states.
- *The live site*, the whole sweep both ways. Its pages are the last release's, whose state pages
  link no seat yet, so this compares 74 pages and no MP page: both found 36 state pages, 0 seat
  links, 37 no-such-seat addresses that do not draw and 1 renamed address that does not open, with
  `states`, `seats`, `unknown`, `renamed` and `totals` identical. The failures were the same 74
  but for two of the no-such-seat pages, where the `--direct` run also had the connection to the
  page's own address close (`net::ERR_CONNECTION_CLOSED`). Those two states swept again both ways
  gave identical records, so that was that run's network and not the way of asking (an
  inference: one repeat).
- *47 pages of the live site, each opened both ways*: the atlas's front page, 6 state pages, 40 MP
  pages by their own address, a no-such-seat address and an MLA page. Every page showed the same
  text and the same number of elements, map shapes and links, leaving out what Cloudflare adds;
  the host was asked for the same files, each with the same status and content type, a `304` to
  the browser counting as the plain client's `200`; and every body the browser was sent (121 of
  its 1,002 answers: 787 were `304`s with no body) was the plain client's, byte for byte.

A challenge could not be met from India in either way, so none of this shows what a GitHub runner
is answered. A pull request that changes the sweep shows part of it with no token (the gate probe,
below); a pre-prod deploy shows the rest.

**What the sweep does not see when the plain client asks**, and `--direct` does:

- *Caching.* The plain client keeps no cache and asks for no revalidation: every file is fetched
  whole for every page, so a wrong `cache-control`, a stale copy or a broken `304` goes unseen.
- *What the host varies by a browser's request.* The plain client sends its name and the token,
  and `urllib` adds `Accept-Encoding: identity`, `Host` and `Connection: close`. No `Accept`,
  `Accept-Language`, cookie, `Referer`, `Origin` or client hint reaches the host, so nothing
  chosen by those is exercised, and no compressed answer: a file that is broken only as Brotli
  or gzip goes unseen. A cookie the host sets is never sent back.
- *The connection.* HTTP/1.1 over Python's TLS, a connection per request; not the HTTP/2 or
  HTTP/3 a browser speaks to Cloudflare, and Python's certificate check, not Chrome's.
- *Whatever the edge does to a browser and not to a plain client.* That is the reason for it: the
  challenge is not met. So a sweep that passes says the pages are right as served to a plain
  client, and does not say a headless browser on that network would be let in. It also means the
  page is the one a plain request is given. On the live site, of 47 pages: the browser asking
  for itself was given Cloudflare's detection script on its first page only, reported once, was
  given a `cf_clearance` cookie, and from then on its pages carried a hidden `nofollow` link
  instead (`/cdn-cgi/content?id=…`). The plain client sends no cookie back, so every page it was
  given carried the detection script, which the browser fetched and ran 47 times with its report
  withheld each time, and none carried the hidden link. Whether Cloudflare reads anything into a
  script that is fetched and never reports is not known.
- *Requests that are not reads.* Withheld, as above. A page of the atlas that came to depend on a
  `POST` to its own host would fail under the plain client and be reported as a failed request.
- *A connection that closes with no answer.* Chrome asks again by itself before it reports a
  failed request; the plain client asks once. Either way the page is then opened once more, as
  above. The error is named by who asked: `net::ERR_CONNECTION_CLOSED` or `_RESET` for the plain
  client, Chrome's own (`net::ERR_EMPTY_RESPONSE`, …) with `--direct`.
- *Workers.* A request made by a service worker or a web worker is not stopped in the page; the
  atlas registers neither (0 registrations read from the live site). If a page's request ever did
  reach the host from the browser, the sweep reports it as a failed request of that page ("asked
  by the browser itself, not the plain client").
- *Another host on the machine itself.* Chrome does not know where a page that was handed to it
  came from, treats it as public, and refuses its requests to another host on the loopback or
  local network. No deployed page asks one; a stand-in on `127.0.0.1` that sent a page to a second
  local port would see the difference.

**When the host refuses or challenges the sweep**, it stops, exits 2 and prints the answer, in the
step's log and in the job summary. Two answers stop it: a page's own address answered `401` or
`403`, and any request, a page's or a file's, answered with a Cloudflare challenge
(`cf-mitigated: challenge`). A challenge is the host refusing the client, not a fault of a page, so
the page is not opened again to see whether it passes, and nothing is asked twice to get past it.
From the moment the sweep stops, for this or any other reason, the plain client sends nothing more:
at most 8 requests are on the way at that moment, and those are cut off; the rest had not been
sent and never are, and what the pages still open ask for fails in the browser. With `--direct`
and the token, the pages' further requests are failed the same way; without the token the browser's
requests are not stopped, and the pages still open finish asking.
No value of the service token is printed, and an IP address in the answer's body is left out.

| line | what it holds |
|---|---|
| `the request` | the method and address, and whether it is the page's own or a file a page asked for |
| `sent with` | the user agent sent, whether the service token's two headers were on the request, and who asked: the plain client or the browser itself |
| `answered` | the status; the `server`, `cf-ray`, `cf-mitigated`, `content-type` and `x-site-shell` headers; the names of any `cf-access-*` headers |
| `body` | the first 300 characters of what the body says, without markup |
| `withheld` | when the plain client asked: how many requests that were not reads it had withheld by then, and where they were going |

The sweep does not say who refused it. To read that from those lines:

| the answer | who gave it, and what to do |
|---|---|
| any `cf-access-*` header | Cloudflare Access itself. The request passed Cloudflare's edge; the gate did not accept the service token (not set, wrong, expired, or admitted by no Service Auth policy). `portfolio-app bootstrap --env preprod` sets the two secrets |
| `x-site-shell` set | the Worker's own answer: the request passed Cloudflare and the gate |
| `cf-mitigated: challenge`, asked by the plain client | a Cloudflare challenge page, before the gate: the zone challenged the plain client itself. There is nothing further for the sweep to do that keeps it honest: it does not answer a challenge, ask again until one passes, or dress the plain client as a browser. What is left is a setting of the zone, which its owner decides (Security > Settings, Bot traffic). Bot Fight Mode gives these, and Cloudflare says "You cannot bypass or skip Bot Fight Mode using WAF custom rules or Page Rules"; a rule whose action is a challenge gives them too |
| `cf-mitigated: challenge`, asked by the browser itself | the same page, given to the browser of a `--direct` run. From a GitHub runner that is what the sweep met twice; without `--direct` the plain client asks instead |
| body `error code: 1010`, or "Error 1010" | Browser Integrity Check, before the gate: "access to the website is denied based on your browser's signature". The sweep already sends what Cloudflare advises; the setting is the zone's (Security > Settings, Browser integrity check) |
| body "Error 1020" | "a Cloudflare security feature configured by the website owner blocked the request" (not a WAF custom or managed rule: those give no 1020) |
| another Cloudflare `1xxx` error | look the number up: they do not all come from in front of the gate. 1101 (the Worker threw) and 1102 (it went over its limits) are the Worker's own, behind the gate |
| none of these | the answer does not say. The zone's Security > Analytics > Events, filtered by the Ray ID (`cf-ray` up to its dash), names the service that acted; on the Free plan that log is sampled, so the entry may be missing |

A file a page asks for that is answered `401` or `403` with no challenge does not stop the sweep:
it is a failure of that page like any failed request. A change to a Cloudflare setting is the zone
owner's call, never this repository's: no workflow here can make one.

**The gate probe** (`frontend/sweep/gate-probe.mjs`, `npm --prefix frontend run probe:gate -- <base URL>`)
prints whether the sweep's plain client reaches a host's sign-in gate from wherever it is run, asked
with no token. It needs `python3` and no browser. It asks the first state page once, as the sweep's
plain client asks, and reads only the host's first answer. A client given Access's redirect to its sign-in page, or a refusal carrying `cf-access-*` headers, reached
the gate; the redirect is read and not followed. Any other `401` or `403`, or a challenge page, was
given before the gate, unless the Worker's `x-site-shell` is on it. With `--more <n>` it
then asks the same page `n` more times at a sweep's pace (8 requests at a time), and the
probe counts the answers and prints the first that did not reach the gate: one request let
through says little about the eleven thousand of a whole sweep. With no token every one of them
ends at the gate's redirect, so none reaches the Worker. It ends by saying what the
answers mean for a deploy's sweep, whose every request to the host that client asks:

| the plain client | what it shows |
|---|---|
| at the gate, every time | nothing in front of the gate refused what it asked from there, with no token |
| refused before the gate, once or more | Cloudflare refuses the plain client from there with no token. Whether it does with the token only a pre-prod deploy shows |
| answered with no sign-in asked | the address was answered as if behind no gate |
| anything else | no readable result |

It is information, not a check: it exits 0 whatever the answers were (2 when it could not run). It
cannot show what the gate makes of the service token: only a pre-prod deploy has it. On a pull
request that changes `frontend/sweep/` or a workflow, `ci.yml` runs it against pre-prod with
`--more 1000` as its last step, with no secret, and then sweeps four states of the live site,
which is public, twice: as a deploy sweeps, and with `--direct`. The step says in its own output,
before those two, that it now reads the live site. All three write to the job
summary and none can fail the pull request. The live site's pages are the last release's, so that
sweep may count failures of theirs; what it is read for is whether a runner is challenged each
way, and whether the two ways find the same.

By hand, from a checkout of the commit that is deployed:

```sh
npm --prefix frontend ci
# pre-prod, with the service token "preprod-checks", as the deploy runs it: the plain client asks the host
CF_ACCESS_CLIENT_ID=<id> CF_ACCESS_CLIENT_SECRET=<secret> npm --prefix frontend run sweep -- \
  https://preprod.akshayprabhakant.com --expect states=36,links=543,opened=543 --out /tmp/sweep-preprod.json
# the same with the browser asking the host itself, to compare the two records
CF_ACCESS_CLIENT_ID=<id> CF_ACCESS_CLIENT_SECRET=<secret> npm --prefix frontend run sweep -- \
  https://preprod.akshayprabhakant.com --direct --expect states=36,links=543,opened=543 --out /tmp/sweep-preprod-direct.json
# the live site, after a release
npm --prefix frontend run sweep -- https://akshayprabhakant.com \
  --expect states=36,links=543,opened=543 --out /tmp/sweep-live.json
```

The two `--out` files of one deployment must hold the same `states`, `seats`, `unknown`, `renamed`,
`totals` and `failures`; they differ in `at` and `run` (when and how it ran), and may differ by a
few characters in the `len` (the page's text length) of a seat with a fund record: the fund's two
dials count their percentages up from `0.0%` after the page is ready, and `len` is read as they do.

Add `named=542,party=542,fund=82,record=2,assembly=537,news=0` to `--expect` to hold a run to
what the data gives today on a host with no MP documents published: every seat but Surat names a
member, 82 seats have a fund record and 2 a Parliament record (the two collected by hand), and the
537 seats list their assembly seats: every seat but the six of the union territories that have no
assembly. A host with a fund index published can show another number. Those numbers move as
data is collected, and `record` with what the Harvester publishes, which is why the deploy does not ask
for them. The service token goes to the base URL's own host only, as with `smoke.py`; its two
values are held by the `preprod` GitHub environment.

`npm --prefix frontend run test:sweep` runs the same sweep over the assembled site in `dist/`,
whole, with the plain client asking, as a deploy runs it. The both-ways comparison is over five
states (`IN-UP`, `IN-WB`, `IN-PB`, `IN-GA`, `IN-DL`: the largest, the named probe's, the renamed
address's, the smallest, a territory): they are swept with the plain client asking and again with
`--direct`, and the two are held to the same requests and the same records, but for the few
characters of `len` above. Then, each both ways, it runs the sweep against broken stand-ins, a
stand-in sign-in gate and stand-ins for a refusal before the gate (the challenge page as run 52424127376
was given it, an edge that challenges a browser and answers a plain client, and the other shapes
Cloudflare documents); checks that a page is handed what the host answered, that a request
which is not a read is withheld and counted, and that nothing is sent once the sweep has stopped; and runs the gate probe against the same. CI runs it
on every pull request.

## The MP documents

Who sits for a Lok Sabha seat changes between elections: a member dies or resigns, a by-election
seats another. The MP page's header is therefore read from the Lok Sabha's own member list
(sansad.in), which a scheduled Harvester checks once a day, and not from the 2024 result. ADR
0011 records the decisions and what is still unproven. The same Harvester reads each sitting
member's Parliament record there: the questions asked, the attendance registers and the private
members' bills. ADR 0013 records what it asks for on which day, and what is unproven of that.

**Only pre-prod has this job.** `harvest-parliament.yml` writes pre-prod's bucket
(`election-atlas-docs-preprod`) and nothing else; no workflow, input or flag makes it write the
live one. The live site has no manifest, so its MP pages show what they showed before: the 2024
winner, and for Gorakhpur and Bathinda the record collected by hand (`data/parliament/`). Those two
files and `countries/IN/harvest/fetch-sansad-record.py` are removed in a follow-up, only after the
job's documents are on the live site. ADR 0011 says how the live instance is to be added when the
owner promotes the job.

**Two locks keep it to pre-prod: its key, and a guard in the code.**

- *The key.* The job publishes with an R2 API token of the kind "Object Read & Write", limited
  to the one bucket `election-atlas-docs-preprod`: it can read and write that bucket's objects and
  can do nothing else in the account, the live bucket included. It is kept in the GitHub
  environment `preprod`, in two secrets that only the two Harvesters' workflows name: `MP_HARVEST_R2_ACCESS_KEY_ID`
  and `MP_HARVEST_R2_SECRET_ACCESS_KEY` (with the account's id from `CLOUDFLARE_ACCOUNT_ID` of the
  same environment, which is an id and not a key). The job reads no other credential, and never
  the deploy token. Cloudflare supports such a token through R2's S3 API only, not through the
  REST API that wrangler uses, so the publish signs its own requests (`harvest/r2s3.py`) and does
  not run wrangler.
- *The guard.* `harvest/publish.py` refuses to do anything unless the bucket it is given is the
  one `harvest/instances.py` writes down for the `preprod` instance, the Worker config binds
  that bucket for pre-prod, and the Worker config binds another for the live site.

**The owner makes the key, once; nothing in this repository can.** Until it exists every run
fails in its first job, saying which secret is missing; sansad.in is asked nothing, nothing is
published, and the alert issue is opened. The step:

1. Cloudflare dashboard, R2 object storage, "Manage" beside API Tokens: create an **Account API
   token** with the permission **Object Read & Write**, applied to the one bucket
   **`election-atlas-docs-preprod`** and no other.
2. Cloudflare shows an Access Key ID and a Secret Access Key, once. Put them in the GitHub
   environment `preprod` of this repository as the secrets `MP_HARVEST_R2_ACCESS_KEY_ID` and
   `MP_HARVEST_R2_SECRET_ACCESS_KEY` (`gh secret set MP_HARVEST_R2_ACCESS_KEY_ID --env preprod`,
   and the same for the other).

The job touches no D1 database: it reads and writes objects in one bucket and nothing else on
Cloudflare.

**What is published**, as objects under `data/mp/v1/` in the bucket:

| object | what |
|---|---|
| `seats.<12 hex>.json` | the seat directory: each of the map's 543 seats paired with the state and seat names sansad.in uses, and how each was paired (the same name, or a spelling that differs) |
| `sessions.<12 hex>.json` | the current Lok Sabha's sessions, their periods and sitting dates, as sansad.in lists them |
| `roster.<12 hex>.json` | for each seat: the sitting member (member number, name, party short and full name), or none; and the members the list still shows for the seat who no longer sit, with the list's word for why (died, resigned) |
| `bills.<12 hex>.json` | every private member's bill of the current Lok Sabha: number, year, title, date introduced, status and the link to its text as sansad.in gives them, the name on the bill as printed, and the member number when that name is the name of exactly one member of the list (with or without the title the list keeps apart); otherwise none, and the bill is on no member's page |
| `attendance.open.<12 hex>.json`, `attendance.past.<12 hex>.json` | the attendance registers of the latest session, and of the earlier ones: the sitting dates, and for each member number one mark for each date (`S`, `S*`, `S#`, `NS`, `NS@`, `NR`, as the register prints them); a sitting date whose register is not out yet is listed as pending. No names |
| `questions/<seat id>.open.<12 hex>.json`, `questions/<seat id>.past.<12 hex>.json` | for one seat, the sitting member's questions of the latest session, and of the earlier ones: number, subject, ministry, type, date, session and the link to the official document. Never the text of a question or of an answer, and no other member's name |
| `question-total.<12 hex>.json` | how many questions the Lok Sabha had when every member's questions were last read whole: the mark the next day's check compares with. No page reads it |
| `manifest.json` | which of those is current: each document's object name, hashes, size and when its source was read; the commit and run that published it; and anything held back |
| `manifests/<UTC time>.json` | a copy of every manifest ever published, which a rollback reads. The Worker does not serve these |

Each document carries the atlas's source block (`provenance: published`, the publisher `sansad`,
the URL, the sha256 of the answer it was built from, the time it was read) and passes
`harvest/validate.py` against that answer before it leaves the harvest job. A document's object
name is the first 12 hex digits of the sha256 of its bytes, so an object is never written over; the
manifest is the only name that is, and it is written last, after every object it names has been
written and read back. Of the member list only the fields of the public role are kept (member
number, name, party, state, seat, status): the list's other fields about a person are never
stored, logged or put in an artifact.

**What the Worker serves** (`backend/src/mpdocs.js`): `GET /elections/india/data/mp/v1/manifest.json`
from the bucket, cached for five minutes, or **204 with no body when no manifest is published**;
and `GET /elections/india/data/mp/v1/<kind>.<12 hex>.json`, cached for a year as immutable, where
`<kind>` may be a seat's (`questions/S24_64.open`). Any other path under `data/mp/` is a 404
without the bucket being asked.

**What it asks sansad.in for, and on which day** (`harvest/parliament.py`; today is the date in
India):

| | when | requests |
|---|---|---|
| the daily check | every run | 4: the sessions, the member list, the bills (one more for each further 500), the question total |
| a session pass | the latest session is on, or ended within 3 days; or the question total is not the published one; or a seat has a new sitting member | one for each sitting member (that session's questions) and one for each sitting date of that session up to today |
| a full pass | every 28th day of the calendar; a run with `full` ticked; and for any seat whose published questions of earlier sessions are not that member's (the first run, a new session, a new member, a seat never published) | one or more for each such member (the whole list, 500 a page) and one for each sitting date of the Lok Sabha |

The harvest job holds no key, so it cannot read the bucket: the `ready` job, which holds it, hands
the published manifest on as an artifact, and each entry there says what it covers (which member,
which sessions, which total). A day that calls for no pass asks four things and, the lists being
the same, publishes nothing.

**What the page does** (`frontend/lib/mp.ts`, `frontend/components/MpView.tsx`): it asks for the
manifest, and with one, for the roster it names. The header then shows the sitting member's name
as the list spells it, the party's full name as the list gives it, and "Member and party, per the
Lok Sabha's member list, read <date>"; the 2024 result is one line below, labelled as the 2024
result. A sitting member whose party has only a short name in the list is shown with that; one
whose party the list leaves blank altogether is named with no party row. A seat nobody sits for
says "No sitting member", who last held it and why, and draws no monogram and no party. The party's colour and symbol are the atlas's only when the list's short
name is an atlas party code letter for letter and the two full names agree. With no manifest (204),
a manifest or roster that cannot be read, or a roster with no entry for the seat, the page shows
exactly what it showed before this change. The date is when the published roster was read from
sansad.in: a run that finds the list unchanged publishes nothing, so the date does not move on
days when the list was checked and was the same.

**What the page shows of the record** (`frontend/components/MpView.tsx`): three sections, each from
the documents the manifest names; the attendance section says when its registers were read. *Attendance*: "Signed
the register on N of M sitting days", counted from the marks; dates on which the register did not
ask the member to sign are in neither figure and are counted beside them. *Private members' bills*:
"Private members' bills introduced: N", a status line counted from the list, each bill linked to
its text; where no bill is matched to the member, no count and "No bill in the list could be matched to
this member by name."; and always the line "Government bills
are listed by ministry on sansad.in, not by member, so they are not shown here." *Questions*: the
count, starred and unstarred, each question linked to its official document on sansad.in, never
its text. A document that is missing, unreadable or another member's leaves its own section
saying "not available right now" and the other two as they are. Questions documents that give no
question say "No question on record in this Lok Sabha." only when every one the manifest names for
the seat was read; otherwise that section too says "not available right now". A member who has no row in the
registers that were read is told "No register with this member in it yet", with the count of
registers not out. A seat nobody sits for says so
and shows no record. Where nothing is published for a seat the one section shows the file collected
by hand, where there is one, and otherwise says the record has not been added. A seat with such a
file switches to the three sections only once its member's questions and attendance are both
published, for the latest session and the earlier ones (ADR 0013).

**When a part of the record cannot be read.** The parts that are sound are still published, the
publish job fails, and the alert says which part and why. Bills that cannot be read leave the
published bills as they were; so do the registers of a pass. A seat whose questions cannot be read
(an HTML page where JSON is expected, a row without a field, a question of another session than
the one asked for) is left out of that run and keeps what was published for it. **More than 11 seats** failing in one run is taken for a block or a changed
answer and not for the world: the job stops asking, and no seat's questions are published from
that run. A document with **fewer** of something than the version published before it (a member's
questions in a session, the rows of a register that was out) is held like a short roster: not
published, the run fails and alerts, and it is released once the same document has been built on
three different days. A seat's held entry is dropped once the roster shows it has no sitting
member. When more than 11 seats have a document held or not built, no seat's
document and no new question total is published. A run that does not hand on a moved question total
fails and alerts that same day; if a session is on, the total is then ahead of the published one, and
that one was last read or changed three or more days ago, the alert also says so.

**When a failed seat or register is asked for again.** A failure is not remembered; each run
decides its passes afresh from what is published. A session pass (a session on or ended within 3
days, a question total that is not the published one, a new sitting member) asks for every seat's
latest session and that session's registers, not the earlier ones. A seat's whole list, and the
register of the earlier sessions, are asked for when what is published of the earlier sessions is
not what is called for (never published, a new member, a new session), on a 28th day, or with
`full`. So a moved total that was not handed on brings a session pass every day until every seat is
read; but outside a session, with the total unchanged, a seat or register published before that
failed on a 28th-day or `full` run is **not** asked for again by the following days' runs, which
succeed and close the alert. It waits for the next 28th day, a session pass (its latest session
only) or a run with `full=true`, which reads it again at once.

**When a run stops.** Nothing is published, the pages keep the last good roster, the run fails,
and the `record` job opens the issue "Harvester: Parliament record is failing (pre-prod)" (or
comments on the open one), naming what stopped it; the first run that passes closes it. A run
stops when the request for the sessions or the member list fails after `politefetch.py`'s retries
or the host refuses it (403, 404: no retry, and the host is left alone for the rest of the run);
when one of those two answers is not the JSON expected, or the session list does not give the Lok
Sabha's number; when the member list does not pair one to one
with the map's 543 seats (by name, by a state's set of seats, or by a clearly closest spelling; a
name is never paired because it is the last one left); or when a seat has two sitting members. An
answer from R2 or GitHub that is malformed or cut short counts as no answer. A roster with fewer
than 500 sitting members is built but **held**: not published, the run fails and alerts, and it is published only once the same roster, seat for
seat, has been built on three different days; a roster that differs in any seat starts the count
again. If the very last write, of the manifest, gets no answer or cannot be read back, the run
says that it cannot tell which set is published, fails, and still records the publish, marked
unconfirmed.

**What the log says, and where the figures are.** Every job's log is public, and
the scripts print what happened without a figure measured from the data: which check passed or failed, by its name; whether each
document was published, left as it was, held or released; each answer's host, status and attempt;
and the fixed thresholds (the floor of 500, the three days). The measured counts, the sizes, the
ids of the seats that changed and the names of seats that could not be paired are in the report
each job writes, which reaches the `record` job as an artifact. A person reads them in the check
record on the branch `harvest-log` and in the alert issue. What an action prints by itself is
outside this: the artifact upload prints the size of the zip it uploads (ADR 0011, decision 2).

**When only the sessions document cannot be built.** The roster takes one thing from the session
list, the Lok Sabha's number. If that is there but the sessions are not what they were (a sitting
date that is not dd/mm/yyyy, a missing period, two sessions with one number), `roster` and `seats`
are still built and published. `sessions` is not published in that run: the manifest keeps the
sessions document it already names, or names none if it never had one. The publish job then fails,
and the alert says that the sessions document could not be built and that the roster was published.
A check record of such a run lists it under `unbuilt`.

**By hand** (each of these is the owner's to run; none is run by a pull request). `full` is the one
way to reread everything after a fix to a reader without waiting for the 28th day:

```sh
gh workflow disable harvest-parliament.yml          # stop the daily run; `enable` starts it again
gh workflow run harvest-parliament.yml              # a run now, on main, on a GitHub runner
gh workflow run harvest-parliament.yml -f full=true # a run now that reads every member's whole list and every register again
gh workflow run harvest-parliament.yml -f rollback_to=<UTC time of a kept manifest, as 20261230T212000Z>
gh workflow run harvest-parliament.yml -f rollback_to=<the same> -f rollback_of=record
```

A rollback takes from the kept manifest the roster's three documents (`rollback_of=roster`, the
default) or the Parliament record's (`rollback_of=record`), writes them into `manifest.json`
beside every other entry as it is now (after checking that every object it puts back is still in
the bucket and still has its hash), and asks sansad.in nothing. The fund record's entry is one of those left as they are, so a rollback here does not undo
a fund record published since. The next daily
run would publish the newer documents again, so disable the workflow right after the rollback if it
is to stay. No later run retries a rollback that failed; when the run could not tell whether it
took effect, `rolled_back_to` in `manifest.json` does. To make pre-prod's pages fall back to the 2024 winner altogether, delete the one object
`data/mp/v1/manifest.json` from `election-atlas-docs-preprod` with the workflow disabled (this takes the fund record off the pages too, until the next weekly pass): the
Worker then answers 204 within five minutes. Nothing deletes old objects, and a rollback needs
them. What they come to in the bucket is not measured yet: the first runs on pre-prod show it (ADR
0013 gives the estimate, tens of megabytes for the current set).

**Who may ask the real host.** The scheduled job on a GitHub runner (and the probe workflow, on a
runner), and nothing else: on a laptop, in a test or in a validation step `harvest/politefetch.py`
refuses before anything is sent, and the stand-in, `tools/mp_standin.py`, is asked instead. (Of
the fetch scripts in `countries/IN/harvest/`, which no workflow runs, only
`harvest-ac-boundaries.py` goes through it. The one host it asks that way, `ASKED_BY_HAND` in
`politefetch.py`, is the guard's single exception, so it still runs by hand.)

**Requests to government hosts:** to sansad.in, 4 on a day with no pass; about 550 on a day of a
session pass (the 4, one for each of about 540 sitting members, one for each sitting date of the
session so far); about 710 for a full pass today (the 4, the members, and the 166 sitting dates
this Lok Sabha has had), more as members' lists pass 500 questions. One at a time, 1.5 s apart, as
`Election Atlas (+https://akshayprabhakant.com/elections/)`; none to the MPLADS portal (the fund job's requests are counted below). A second
instance for the live site would double each figure. How long a pass takes on a GitHub runner is
not measured: the harvest job is cut off at 170 minutes and the fetcher stops asking at 150.

### The fund record

A Lok Sabha seat's MPLADS record (the allocated limit, the works recommended, sanctioned and
completed, the expenditure, and each work) is read from the eSAKSHI MPLADS portal by a second
scheduled Harvester, once a week, for every seat of the map. It uses the Parliament-record
Harvester's fetcher, publish, check record and alert, and the same key and guard: everything
under "The MP documents" above about pre-prod only, the two locks, the public log and the
hand-run commands holds for it, with `harvest-fund.yml` for `harvest-parliament.yml`. ADR 0012
records the decisions, where the build left the accepted plan, and what is still unproven.

**The committed files stay for now.** `data/mplads/` holds a record, fetched by hand, for 82
seats (Uttar Pradesh's 80, and Bathinda and Gurdaspur). An MP page shows the published document
for its seat when its environment has one, and the committed record when it has none or when the
published one cannot be read. So no page loses a record it shows today, and the live site, which
has no fund job, goes on showing the committed ones. Removing `data/mplads/`,
`countries/IN/harvest/fetch-mplads.py` and the `mplads` lists is a follow-up, to be done only after
the job's documents are on live. The committed record names no member on the page and carries no
date, as before.

**What is published**, beside the documents above, under `data/mp/v1/`:

| object | what |
|---|---|
| `fund/<seat id>.<12 hex>.json` | one seat's record: every member row the portal has for the seat with anything in the current term, as an account, each under the name the portal gives the row, with its five figures, its charts and its works; and the rows with nothing in the term, by id and name. A seat the portal has no account for still has its document, which says so |
| `fund.<12 hex>.json` | the fund index: for each seat with a published record, its document's object name, content hash and number of works. This is the one fund entry of `manifest.json` |

A seat's document names every answer it was built from as a source, each with the request that
was sent (the portal answers POST requests, so the gate's source block has a `request` field:
the method and the body), and passes `harvest/validate.py` against those answers before it leaves
the harvest job. No member's name is taken from anywhere but the portal's own row, and nothing in
a document says who sits for the seat today: that is the roster's to say.

**What the Worker serves** in addition: `GET /elections/india/data/mp/v1/fund/<seat id>.<12 hex>.json`,
cached for a year as immutable. The fund index is served like every other document.

**What the page does.** It asks for the manifest and, when that names a fund index, for the
index and then for the one document the index names for its seat. Each account is shown under
the name the portal gives it, and one line says whose it is, in words that are true whoever the
two publishers mean:

| what the page has | what it says |
|---|---|
| the roster's sitting member and the account's name are the same words (titles and anything in brackets aside, in any order) | "Fund record of *the portal's name*, the sitting member." |
| the two names are not the same words | "Fund record of *the portal's name*, as the eSAKSHI MPLADS portal names the member. The sitting member, per the Lok Sabha's member list, is *the roster's name*." |
| the roster has no sitting member for the seat | "… The seat has no sitting member, per the Lok Sabha's member list." |
| no roster entry for the seat | "Fund record of *the portal's name*, as the eSAKSHI MPLADS portal names the member." |
| the document has no account | "No fund record on the portal for this term." |
| the index has no entry for the seat, or nothing is published | the committed record; for a seat without one, "Not available yet — this seat's MPLADS record has not been added …" |
| the index or the document it names could not be read | the committed record; for a seat without one, "This seat's MPLADS record could not be read right now. Reload the page to try again." |

A seat with more than one account shows one at a time, the sitting member's first when the
names are the same words, with a button for each under the portal's own name. The figures and
works of two accounts are never added together. Names are compared word for word and never by
likeness, and one name holding every word of another is not the same name: a member who follows
a parent into a seat can carry the parent's whole name inside their own. Two publishers do spell
one member two ways, so the second row's wording says both names and does not say they are two
people. The section's source line says when the seat's document was read from the portal.

**One seat does not stop another.** A seat whose requests fail, whose answers are not what the
document is built from, or whose works and tile disagree on how many works there are is not
built: the page keeps the document it has, and the seat is named with its reason in the alert
issue. A seat whose record shrank in a way a fund record does not shrink by itself (from works to
none, or by more than one work in ten) is **held**: it is published only once the same count has
been seen on three different days. When more than 11 seats (2% of the 543) failed or are held in
one run, nothing of that run is published: that many at once is a block or a change in what the
portal sends. The run still fails and alerts when any seat failed or is held, and the alert issue
"Harvester: Fund record is failing (pre-prod)" lists them; it also opens when the published index
is more than 15 days old while runs pass. The check record on the branch `harvest-log` holds the
counts.

**Only that workflow's job asks the portal.** `harvest/fund.py` refuses any host that is not this
machine unless it runs as `harvest-fund.yml`'s job on a GitHub-hosted runner, so a test, a check of
a pull request or a person at a terminal sends the portal nothing.

**By hand**, as above:

```sh
gh workflow disable harvest-fund.yml
gh workflow run harvest-fund.yml
gh workflow run harvest-fund.yml -f rollback_to=<UTC time of a kept manifest, as 20270102T224300Z>
```

A rollback here puts back the fund entry of the kept manifest and leaves every other document of
the current manifest as it is (`harvest/publish.py --rollback-to … --only fund`), so it does not
undo a roster published since. A manifest kept from before the fund was first published names no
fund document: going back to it takes the fund entry out, and the pages show what they showed
before there was one until the next pass, so disable the workflow first if it is to stay out. The two Harvesters write one manifest: each reads it again just
before writing it and keeps the other's entries as they then are, saying in its log when they
changed while it was writing. That narrows the time in which one publish can undo the other's to
the moment between that read and the write; it does not close it (ADR 0012, what is still
unproven).

**Requests to government hosts:** one pass a week, Saturday 20:43 UTC, of about 3,850 requests to
`mplads.mospi.gov.in` (3 lists, one for each state, one for each seat, and 6 for each member
row), one at a time, 1.5 s apart, under the same client string, in about two hours by the
plan's estimate, which no run has measured yet; none to sansad.in. The job stops itself after 225 minutes. A second instance for
the live site would double it.

## Feature switches and the release notes

A feature can be merged and released switched off, looked at on pre-prod switched on, and turned
on for visitors later, by the owner's word. The pieces, all from the `portfolio-app` tool
(`akshaydev17-portfolio-apps/my-skills-package`, its README, "Feature switches"):

| piece | where | what |
|---|---|---|
| the declaration | `flags.json`, at the repository's root | every switch the atlas has: its description, the line a visitor reads once it is on (`release_note`), and the switches it depends on. **It declares none today**: nothing in the atlas is behind a switch yet |
| the stores | Workers KV, bound as `FLAGS` in `backend/wrangler.jsonc` | whether each switch is on. `election-atlas-flags` for the live Worker, `election-atlas-flags-preprod` for the twin; each Worker is bound to its own and never the other's. No switch state is kept in D1 or in a file |
| the reader | `backend/src/flags.js` and `backend/src/flags-provider.mjs` | the Worker asks OpenFeature (`@openfeature/server-sdk`); the provider behind it is the tool's, copied as the tool ships it and never edited (a test holds its bytes) |
| the page | `/elections/release-notes/`, linked from the foot of the country list | one block for each release that has a version, headed `vX.Y.Z · D Month YYYY`, the highest version first, with that release's approved notes and the line of each feature that is on; last, one block headed `Before vX.Y.Z` for everything from before the atlas had versions |

**Reading a switch.** In the Worker, with the name written out as a literal:

```js
import { switches } from "./flags.js";

if (await switches(env).client.getBooleanValue("a-declared-switch", false)) { /* the new side */ }
```

A switch reads as on only when this build's `flags.json` declares it, the store holds it as on,
and every switch it depends on reads as on too. In every other case it reads as off, whatever
default the call passes: not declared, not stored, stored as off, held off by a dependency, no
store bound. When the store cannot be reached, the answer is the last state that running copy of
the Worker read, and all off if it has read none. The provider's header lists every case.
A flip shows within a minute or two (the reader lets Cloudflare cache a read for 30 seconds and
reuses its own for 5); that delay has not been measured here.

**Adding a switch.** Declare it in `flags.json` and read it, in the same pull request. `ci.yml`
runs the tool's `flags check` on every pull request and refuses a malformed entry, a dependency
that is not declared or that makes a cycle, a switch the code reads but does not declare, and a
declared switch nothing reads. The check finds a read by its text, so a call written inside a
comment counts as one; it skips test files and `fixtures/` directories.

**Turning a switch** is the tool's `flags on` and `flags off`, run by hand against one
environment's store. No workflow here writes a store. Two of the tool's steps read the stores'
release records, both in a release: the release gate and the [tag step](#releases)
(`backend/test_workflows.py` holds both rules).
Turning a switch on in live needs the owner's recorded word, like a release, and a check
recorded on pre-prod with that switch on, for the commit live is running. No workflow here records
one: it is made by hand with `flags record-check` (the tool's README, "The recorded check before a
switch goes on in live").

**A command that writes a store waits until the store shows its write** (since the tool's
`v9.0.0`; its README, "A read of the store can be behind a write"). Workers KV can answer a read
with what a key held before its last write, for about a minute and with no limit stated. On
2026-12-29 that cost pre-prod's release record six lines
([the first versioned release](#the-first-versioned-release-v100)). So `flags on`, `off`,
`release`, `before-notes`, `withdraw-note`, `rolled-back` and `record-check` each read their write
back before they print their closing line. On a store that answers as pre-prod's did, that is
about a minute more for each command and three at most. A command whose write the store does not
show in that time ends with `written, but not confirmed` and exits 1, though the write was taken.

**Everything that works on a store is on `v9.0.0` or later, and moves together:** the tool on the
fleet's machine, which writes the stores, and the `uses:` lines here, whose release gate and tag
step decide from the release records. An older version reads a store's keys alone, so it can
still decide or write from an older answer; `backend/test_workflows.py` refuses a `uses:` line
below `v9.0.0`. The tool's notes for an app also name two actions that write a store and wait for
it, `flags-record-check` at the end of a pre-prod deploy job and `rollback` with `broken`. No
workflow here uses either, so no job of the atlas's waits for a write or fails for one that is not
shown. What the atlas's jobs do get is under [Releases](#releases): the gate and the tag step read
one more thing, and have two more reasons to refuse.

**The release-notes page** is public, like the rest of the atlas, and sits under the atlas's own
path: no route was added. No file of it is built, and the atlas has no markup or style for it:
for each request the Worker asks the provider for the notes and hands them to site-shell's
`releaseNotes()` (`backend/src/release-notes.js`), which draws the whole page, the same for every
app (the site-themes README, "Release notes"). A change to how it looks is made there and needs
no change here. The atlas passes no `live`, so no version is marked "Live". When site-shell is
unbound, has no such method or throws, the Worker answers a bare list of the headings and lines,
with no style. The address without its slash, and `/index.html`, redirect to the page. The blocks, their order and their
headings are the tool's (`releaseNoteBlocks` in the provider file): the atlas groups nothing and
words no heading itself, so the page reads as every other app's does. It shows only what the provider
returns: a release's approved notes, and a feature's line only while its switch reads as on in
that Worker. **A switch that is off appears nowhere on the page or in its data: not its name,
not its description, not its note.** No switch is named at all, on or off. With no store, a
store that cannot be read, or nothing recorded yet, the page says there are no notes. Pre-prod's page
shows pre-prod's notes, behind pre-prod's sign-in. `flags.json` itself is not published
(`backend/build_site.py`).

**Versions.** Every release has a version, `vX.Y.Z` (`v1.0.0`: `v`, three plain numbers, two
dots), and the released commit is tagged with it on this repository by the release workflow
([Releases](#releases)). The first is `v1.0.0`. The page heads a release's block with its version
and the day that environment recorded it, as in `v1.0.0 · 30 December 2026`. What the atlas did
before it had versions is one block, headed `Before v1.0.0` and shown last. Lines recorded with no
version, when no version has been recorded at all, are shown under their day; the atlas has
recorded none.

The notes reach a store through the tool's `flags release` and `flags before-notes`, run by hand
with the lines the owner approved: on pre-prod first, where the owner reads them, and on live after
the release, with the owner's words. [Releases](#releases) gives the commands, in order, for the
first one. Each environment's page shows its own store's record: recording on pre-prod changes
nothing on the live page. Until a release is recorded with a version in a store, that
environment's page says "No release notes yet."; lines from before versions that are recorded
earlier wait, unseen, for it.

**What the tests show.** `backend/src/flags.test.mjs` runs the Worker with the real OpenFeature
SDK and a stand-in store. `frontend/shell-contract/flags.test.mjs` runs it in local workerd with
the deployed config's bindings over a local key-value store and the real site-shell: once as
deployed, and once handed switches that exist only for the test
(`frontend/shell-contract/fixtures/`), since `flags.json` has none.
`frontend/shell-contract/notes-page.test.mjs` opens the page in Chrome through the same local
workerd and site-shell, with pre-prod's local store holding the document the tool wrote for
`v1.0.0` and the lines from before versions (`fixtures/release-notes-v1.0.0.json`, made by running
the tool's two commands against the stand-in stores of its own tests): the two blocks, their
headings and every line as the page says them, on a wide screen and at a phone's width, with no
sideways scroll (how it looks is site-shell's and tested there); a store
with nothing recorded; and the live Worker, which shows its own store's notes and nothing of
pre-prod's. None of them reaches Cloudflare.
`docs/adr/0004-feature-switches-read-through-openfeature-and-a-public-release-notes-page.md`
records the first decisions and what the first pre-prod deploy showed;
`docs/adr/0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md`
records versions, the tag, the move to the tool's version 8.0.0 and what is still not shown;
`docs/adr/0009-the-tool-moves-to-v9-0-0-before-the-first-versioned-release.md` records the move
to 9.0.0, what it changes for the atlas and what only the real stores can show;
`docs/adr/0014-site-shell-draws-the-release-notes-page.md` records that site-shell draws the page.

## Workflows (GitHub Actions, environments `preprod` and `production`)

| workflow | trigger | does |
|---|---|---|
| `ci.yml` | pull request, push | gate tests, Worker tests, the tool's `flags check` over `flags.json` and the code, `check-env` over the Worker config and the config as wrangler resolves it for each environment, the deploy helpers' tests (the smoke check against a stand-in deployment, which files the site publishes, and what the workflows may do to each database), the full JSON → D1 → JSON round trip in a local SQLite, each country's harvester tests, a national record's import over a copy of that database and the site built with its page (`backend/d1/national_proof.py`), migration 0003 and every later one over a copy of the import as D1 held it before (India's export, byte for byte, before and after), India's card from that import against its pinned figures, the frontend (type-checked build, library tests, export contract, the country list built from that D1 and its tests, browser smoke over the assembled site, the MP page sweep over it: every state page and all 543 seat links, with the plain client asking, and five states again with the browser asking, and, on a pull request that changes the sweep or a workflow, what the runner is answered with no token, which fails nothing: the gate probe of pre-prod, and four states of the live site swept both ways), the Worker with `akshaydev17-portfolio-apps/site-themes` `main`'s site-shell in local `wrangler dev` (the contract, the pre-prod twin with the pre-prod site-shell, the switch store and the release-notes page over a local key-value store, that page in Chrome with a version's notes in pre-prod's store, the deploy's smoke check against two versions of the Worker behind one address, then the browser smoke again through it), and a dry-run bundle of both environments; the tests need no Cloudflare access, and a push to main that passes them calls `deploy.yml` below for `preprod`, with the merge commit, and for nothing else |
| `r2-upload.yml` | manual, `environment` = `preprod` or `production` | uploads every manifest-listed PDF of the pinned commit to that environment's bucket, verifying sha256 before and after |
| `deploy.yml` | for `preprod`: automatically after a passing push to main, and by hand on main (the only environment a manual run offers; its `copy_live` input asks for the copy of the live database whatever the job would decide). For `production`: only when `release.yml` calls it | checks out the one commit it was given. For `production` only, first asks the release gate, with the release's version, before any file of that commit is run. For `preprod` only, decides, with reads alone, whether `election-atlas-preprod` needs a new copy of the live database, and says which reason applied or that none did, in one line ([When the pre-prod database is copied](#when-the-pre-prod-database-is-copied)). For either, asks Cloudflare's analytics whether the account's D1 rows written are under the monthly threshold and says `yes`, `no` or `not known`, with no figure: a pre-prod run that is about to copy stops there on anything but `yes`, and every other run, every release among them, goes on with a warning ([The guard on rows written](#the-guard-on-rows-written)). For `preprod` only, and only when the decision said so, replaces `election-atlas-preprod` with a copy of the live database (the tool's `seed` step); each copy is scanned for a value shaped like an email address, and neither `seed` nor `migrate` prints a figure about the data. Then, for either, two steps that write the environment's database: the migrations of the commit that the database does not have (the tool's `migrate`), and the documents the commit lists that the database does not hold (`backend/d1/ingest.py`, validated, written by one `wrangler d1 execute --file`; the step says `documents imported: yes` or `none needed` and prints no count), followed for `preprod` only by the import of the [national records](#national-records). For `preprod` they write the twin; for `production` they write the live database, after the release gate. Then, for either: exports the environment's database, diffs it against the committed JSON, builds the frontend, derives the country list from that database, runs the gate, deploys the Worker with the commit as its version tag, has Cloudflare confirm the Worker runs that commit, runs the smoke check at the deployment's address (`backend/smoke.py --commit`: first that the Worker itself names that commit in its answers, waited for within a bound, as the version before can answer for a few seconds after a deploy; then the pages, the old address's redirect, the country list, the release notes, that the right site-shell composed every page, one bill PDF from R2 byte for byte), and prints the rows it read from the environment's database in D1's own numbers (`backend/d1/rows_read.py`; the copy's read of the live database is not in them). For `preprod` only, it then sweeps every state page and every MP page of the deployment in a browser, whose requests to the host the sweep's plain client asks (`frontend/sweep/mp-pages.mjs`, above), and writes what the pages show to the job summary; a failed sweep fails the job, and the release gate then refuses the commit. Last, for `preprod` only, a run that copied writes into `election-atlas-preprod` the record the next deploy's decision reads. A pre-prod run reads the live database (one `SELECT` for the decision, and the copy when one is made) and never writes it; only a release writes it, and no other workflow runs a D1 command. A second job, `rows-guard-alert`, runs only when the guard stopped a copy: it opens one issue in this repository, or adds the run to the one already open. Both environments are deployed from main only; `preprod` takes only the commit the run was started on, and refuses to start without the Access service token its smoke check and sweep need |
| `release.yml` | manual, `sha` = the full commit pre-prod is running, `version` = the release's version, `vX.Y.Z` | calls `deploy.yml` with `production`, that commit and that version: the release gate, which refuses before anything is deployed unless pre-prod's release record holds the commit under exactly that version, then that commit's pending migrations and missing documents into the live database, then the live deploy of exactly that commit; then, only if that succeeded, tags the commit with the version (the tool's `release-tag` step, in a job whose token may write the repository's contents: `contents: write`, used to create that one tag). It is the only thing that writes the live database or deploys the live Worker. See [Releases](#releases) |
| `harvest-probe.yml` | manual, no inputs | runs `harvest/probe.py` on a GitHub runner: twelve requests to sansad.in and the MPLADS portal through `harvest/politefetch.py`, and one to Cloudflare's trace page for the country the runner's requests leave from. Prints each answer's status, size, time and whether its fields are there, then one table of the twelve; an empty list is "nothing published for this yet" and fails nothing. Fails when a request fails, lacks its fields or is not attempted because of a failure, naming the host and status. Ends itself, table printed, before the job's time limit. No secret, no GitHub environment; it writes nothing |
| `harvest-fund.yml` | every Saturday at 20:43 UTC, on `main`; manual, with `rollback_to` | the fund Harvester, **for pre-prod only**, in the same four jobs, environment and key as `harvest-parliament.yml` below. `harvest`, with no secret: one pass over the MPLADS portal through `harvest/politefetch.py`, a seat's document for each of the map's seats whose requests and answers held. `publish`: writes the seats' documents that changed and the fund index, then the manifest, keeping every entry of the manifest that is not the fund's; seats that failed or are held keep what is published. `record`: one check record on `harvest-log`, and the issue "Harvester: Fund record is failing (pre-prod)". A manual run with `rollback_to` asks the portal nothing and puts back the fund entry of an earlier manifest. See [The fund record](#the-fund-record) |
| `harvest-parliament.yml` | every day at 21:17 UTC, on `main`; manual, with `rollback_to` or `full` | the Parliament-record Harvester, **for pre-prod only**: there is no such job for the live site. Four jobs. `ready`: passes the bucket guard, finds the job's own key and reads pre-prod's bucket with it once; with no key the run ends here, naming the missing secret, and sansad.in is asked nothing. `harvest`, with no secret: the daily check of four requests to sansad.in through `harvest/politefetch.py` (the sessions, the members, the private members' bills, the question total), from which it builds the `seats`, `sessions`, `roster` and `bills` documents, or stops without building any when the roster cannot be built; and, on the days that call for it, a session pass or a full pass (each sitting member's questions and the attendance registers), decided from those answers and from the published manifest, which `ready` hands on as an artifact. A part that cannot be built is left out, and the publish job then fails after publishing the rest. `publish`: writes the documents that changed to pre-prod's bucket, each under a name made from its own bytes and read back after writing, and the manifest last; a run in which nothing changed writes nothing. `record`: commits one record of a publish to the branch `harvest-log` and opens, comments on or closes one issue when the check fails or passes again. A manual run with `rollback_to` asks sansad.in nothing and puts back, from a kept manifest, the roster's documents or the Parliament record's (`rollback_of`). See [The MP documents](#the-mp-documents) |

The manual input of `r2-upload.yml` defaults to `preprod`. Its job runs in the GitHub environment
`production` whichever bucket it fills: it holds the same deploy token, and only
`deploy.yml`'s job may make a deployment record in `preprod` (the tool's release gate
reads them). `harvest-parliament.yml` uses neither that token nor the environment `production`:
its `ready` and `publish` jobs name the environment `preprod` with
`deployment: false`, which gives a job the environment's secrets and makes no deployment record,
and they read only the job's own key and the account's id from it (above, "The MP documents").
`harvest-fund.yml` is the same file but for what is the fund's own (its name, schedule, time
limits, Harvester and rollback), and `backend/test_workflow_fund.py` holds it to that.

### How new data and a migration reach each database

New data is a change like new code: it reaches pre-prod with the merge and the live site with the
release, and nothing is run by hand in between ([national records](#national-records) reach pre-prod only). A *data bump* is a merge that adds documents to
what the import reads: a new commit in `backend/atlas-source.json`, or files under
`countries/IN/inputs/`. For a data bump, a migration, or both in one merge:

1. **Merge.** The pre-prod job copies the live database into the twin (a data bump and a
   migration are each a reason for a new copy: [When the pre-prod database is copied](#when-the-pre-prod-database-is-copied)), applies the commit's
   pending migrations to the copy, and imports into the copy every document the commit lists that
   it does not hold. It then exports the twin, compares the export with the commit's data files,
   builds and deploys. The job is green by itself, pre-prod serves the new data, and the live
   database and the live site are as they were.
2. **Look at it on pre-prod**, signed in.
3. **Release that commit**, on the owner's word ([Releases](#releases)). After the release gate,
   the same two steps run against the live database: the pending migrations, then the missing
   documents, from the released commit and the data files it pins. Then the export, the
   comparison, the build and the live deploy.

The two steps are `deploy.yml`'s, one of each for both environments, and the only way to the live
database (a third, for [national records](#national-records), writes pre-prod only): the workflow that imported by hand (`d1-import.yml`) is gone, and no other workflow
runs a D1 command (`backend/test_workflows.py` holds both). Each does nothing when there is
nothing to do, so a job that failed after them can be run again: `migrate` finds no migration
pending, and the import prints `documents imported: none needed`.

#### National records

A country other than India comes in as one *national record* an election: built from official files
by `countries/<CC>/harvest/`, checked there against a second official table, never committed, kept
in R2 under `national-records/<sha256>.json` and named by
`countries/<CC>/inputs/manifest.json`. A pre-prod deploy imports each record the manifests name and
the twin lacks, putting it in the pre-prod bucket first when it is not there
(`backend/national_store.py`, `backend/d1/ingest_national.py`), so a merge alone shows the country
on pre-prod. Its page, `/elections/<slug>/`, carries the shared theme and site path like every other
page, so the slug is added to `run_worker_first` in `backend/wrangler.jsonc`; the deploy's smoke check
asks for the page of each country the list names. A record that cannot be brought is a warning and the deploy goes on without it. **A
release imports no national record**: the live site lists the country only after a further change
(`docs/adr/0015-national-records-reach-pre-prod-on-the-merge-and-not-yet-the-live-database.md`).

What the import does and does not do:

- **A document is known by its path, and one the database holds is left as it is.** That is
  what makes a second run safe. It also means a commit that changes the *content* of a document
  already imported is not supported: the import skips it, and the comparison that follows fails
  (`DIFFERENT`), on pre-prod and in a release alike, with nothing uploaded. Nothing here
  re-imports a document.
- **Documents are added and never removed.** Once a release has imported a document, a commit
  that does not list it (a revert of the bump, or an older commit) fails the same comparison
  (`DIFFERENT (no committed file)`), on pre-prod too, since the pre-prod database is a copy of the
  live one. The way back is under [Releases](#releases), "Rollback".
- **A bump is imported into the pre-prod database once,** by the deploy of the merge that brings
  it. The merges that follow find it there and neither copy nor import. A later deploy that has a
  reason to copy before the bump is released starts from the live database, which does not have
  it yet, and imports it again.
- **Before it writes, the import prints the database's Time Travel bookmark**, and the tool's
  `migrate` prints one before a migration. To undo either on the live database, restore to it
  (`npx wrangler d1 time-travel restore election-atlas --bookmark=<bookmark>`, or
  `--timestamp=<a moment before the step>`); Cloudflare keeps 7 days of history on the free plan
  and 30 on the paid one, and a restore overwrites the database in place. That is a write to the
  live database outside a release, so it is the owner's call. The pre-prod database needs no
  restore: a deploy that copied and did not end green leaves no record in it, so the next deploy
  replaces it, and a manual run with `copy_live` replaces it at any time.
- **Nothing counted in a database is printed by the import**: not the documents held, and not the
  documents or rows written.

Re-run a failed or cancelled pre-prod deploy only if no newer merge has deployed since. The newer
deploy already contains its commit, and a re-run would put the older commit back on pre-prod.

The Worker config (`backend/wrangler.jsonc`) carries **no routes at its top level**, and CI and
every workflow refuse one that does (`portfolio-app check-env`, given the two live prefixes). The
owner's approved live routes (`akshayprabhakant.com/elections*` and `/work/election-atlas*`) are
attached outside this config, in a step of their own. They end in a bare `*` because a route
matches the whole URL, query included, and cannot contain a query, so only that form matches
`/elections?x`; the Worker passes every other path they catch (`/electionsfoo`,
`/work/election-atlasfoo`) to the origin untouched. On the pre-prod host that origin is
`site-shell-preprod`, which answers such a path 404.

`backend/check_urls.py` replays the URL inventory (`.atlas-cutover/url-inventory.tsv` in the github.io repository) against any host: every old URL must redirect to its `/elections/india/` twin, which must then serve what it served before.

### When the pre-prod database is copied

A copy of the live database into `election-atlas-preprod` writes every row of it. Until
2026-12-30 every pre-prod deploy made one. Now the deploy job first decides, with `SELECT`s
alone, whether the twin is already what a copy followed by the commit's migrations and import
would give, and prints one line (`backend/d1/preprod_copy.py`):

```
copy of the live database into the pre-prod database: not needed: it holds what a green deploy of this data pin left, and the live database has not changed since
```

| the line says | when |
|---|---|
| `needed, because the pre-prod database is empty` | it has none of the atlas's tables |
| `needed, because the pre-prod database carries no record of a green deploy, so it is not in the state one left it` | the last deploy that copied did not end green, or the record was removed, or the database is from before there was a record |
| `left to the migrations step, because a migration of this commit is pending on the pre-prod database …` | a migration file of the commit is not applied to the twin. The tool's `migrate` copies the live database itself before it applies one, so the copy step in front of it does not run, and one copy is made instead of two |
| `needed, because this run was started by hand with copy_live` | a person asked |
| `needed, because the pre-prod database is not in the state the last green deploy left it` | its tables, indexes, applied migrations or documents are not the ones recorded: something outside a deploy wrote it |
| `needed, because the live database has changed since the pre-prod database was copied from it` | a release has applied a migration or imported documents since, or the live database was restored |
| `needed, because this commit's data pin differs from the one the pre-prod database was built from` | the merge moved `backend/atlas-source.json`'s commit, or changed a file under `countries/IN/inputs/` or a `countries/<CC>/inputs/manifest.json` |
| `needed, because this commit's migrations are not the ones the pre-prod database was built with` | a migration file was edited or removed with none pending |
| `needed, because the steps that build the pre-prod database have changed since it was built …` | `deploy.yml`, `backend/d1/ingest.py`, `backend/d1/ingest_national.py`, `backend/national_store.py` or a file they load, `backend/d1/preprod_copy.py`, a `countries/*/sources.json`, or `preprod/contact-columns.json` changed. A new version of the tool's actions is a change to `deploy.yml`. The declaration in `preprod/` is there because the tool replaces the email addresses of the columns it names while it copies, so a change to it reaches pre-prod only through a copy |
| `not needed: …` | none of the above. No copy is made, the migrations step finds none pending, the import prints `none needed`, and the run writes no row to any database |

How it knows. The last step of a green pre-prod deploy that copied writes a small table into the
twin, `atlas_preprod_copy`: a digest of the commit's data pin, of its migration files and of the
files that build the database; a digest of the live database as it was read just before the
copy; a digest of the twin as the deploy left it; and, for a reader, the commit and the time. A
database's digest is over its tables and indexes with their SQL, the migrations it has applied
and the paths of the documents it holds, which one `SELECT` returns. The next deploy asks both
databases the same question and skips the copy only when every digest still matches. The record
is inside the database it describes, so it cannot outlive it: the tool's copy drops every table
first.

What a skipped copy does not change: the export of the twin, its comparison with the commit's
data files (`DIFFERENT` in either direction fails the job), the build and the provenance gate
all still run against the twin on every deploy. Pre-prod therefore serves exactly the commit's
data whether or not a copy was made. What the copy adds is that the twin was built from the
live database as it is now, and the record is how a deploy knows that is still so. The twin
being ahead of the live database by a bump or a migration no release has taken live yet is
intended; differing from it any other way is one of the reasons above.

If a pre-prod deploy fails at the comparison with no data change in its merge, the twin was
changed by hand in a way the digest does not see (rows inside a document it already held): run
the deploy by hand with `copy_live`.

The record is not part of the data: it is not a document, the export does not read it, and the
live database never has it. `backend/test_workflows_copy.py` runs the step for each line of
the table against local SQLite files; `docs/adr/0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md`
has the reasoning, the figures and what only real runs show.

### The guard on rows written

Cloudflare's Workers Paid plan includes 50 million D1 rows written a month for the account and
bills $1.00 for each million after. Before any step that can write a database, the deploy job
asks Cloudflare's analytics for the rows written by every D1 database of the account over the
trailing 31 days, adds what this run plans to write, and compares the sum with one constant,
`MONTHLY_ROWS_WRITTEN_THRESHOLD` in `backend/d1/rows_guard.py`, set well under the 50 million
(the number in force and the reasoning for it are written there). It prints one line
and no figure:

```
under the monthly threshold: yes (MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)
```

- **A pre-prod run that is about to copy, and the answer is `no` or `not known`:** the job stops
  there, red by design. Nothing was written to either database and nothing was deployed, so
  pre-prod stays on the commit it was running, and that commit can still be released. The
  `rows-guard-alert` job opens an issue titled "Pre-prod deploy stopped by the guard on D1 rows
  written", or adds the run to that issue while it is open: one issue, not one a run. Every
  later merge needs the same copy and stops the same way until the owner has decided.
- **A pre-prod run that copies nothing:** it writes nothing, so it deploys, with a warning when
  the answer is `no` or `not known`. Merges of code alone keep reaching pre-prod.
- **A release:** never stopped. It reports the same check as a warning. What a release writes
  to the live database is the owner's decision for that release, already made.

**Who decides when the guard stops a deploy: the owner.** The choices are to wait until the
trailing total has fallen, to raise the constant in a pull request (past 50 million the account
is billed), or to find what is writing. Then the stopped job is run again, if no newer merge has
deployed since; otherwise the next merge's deploy makes the copy.

The window is the trailing 31 days and not the calendar month, because Cloudflare resets the
included amount on the subscription's renewal date, which the deploy token cannot read. A
billing month is never longer than 31 days, so the trailing 31 days hold all of the current one
whichever day it began: the total the guard uses is never less than the billed one, and can be
more. It is also as far back as D1's analytics go.

What a run plans to write is `backend/d1/ingest.py`'s estimate for everything the commit lists
(a copy and the import after it write that together), once for each copy the run may make: the
tool copies a second time when a migration is still pending on the copy.

The question is one request to Cloudflare's GraphQL analytics API with the deploy token the job
already holds (`CLOUDFLARE_API_TOKEN`, which needs Account Analytics Read, and has been
reading the same data set for the rows-read report). If the token loses that permission the
answer is `not known`, and a copy is refused rather than made blind.

**This is a public repository, and the rule for its workflow logs is that they print no figure
measured from a database or its usage.** The copy decision, the guard, the record and the alert
issue keep to it: the guard's log says only `yes`, `no` or `not known` and names the constant,
and the issue says only that the threshold was reached or that the figure could not be read. The
rule is also why the end-of-job report (the step "D1 rows read by this deploy") no longer prints
rows written, a removal it required and not an incidental one, and why the step "Provenance gate,
asked of D1 directly" prints only the gate's result and not wrangler's whole answer, which
carries the database's size.

Not yet held to the rule: that end-of-job report (`backend/d1/rows_read.py`) still prints rows
read, for each query and from D1's 24-hour analytics. A separate change, already queued, removes
them. The step that compares the export with the committed files also still prints how many files
it wrote and compared. What the tool's own actions print is outside this repository's control and
is set by the version pinned; at `v9.0.0`, `seed` and `migrate` print no figure about the data.

So that the saving can still be seen, the same report says in words, in the log and in the job
summary, what the deploy did:

```
this deploy copied the live database into the pre-prod database: no
this deploy imported documents: no
```

The first is `yes` when the copy step ran or the copy was left to the migrations step, and `no`
otherwise, so always `no` for a release. The second is `yes` exactly when the import step wrote.
The measured figure is read privately, on Cloudflare's dashboard, under the account's D1 usage.

## Releases

The live site moves only by a release. A release promotes one commit, the one pre-prod is
running, to the live Worker, under a version, and tags that commit with the version:

```sh
gh workflow run release.yml --repo akshaydev17-portfolio-apps/election-atlas --ref main -f sha=<full 40-character commit sha> -f version=vX.Y.Z
```

The version is the next one: `v1.0.0` for the first release that has one, and higher than every
version live has recorded after that. It is the version the owner's word names, and pre-prod's
release record must already hold the commit under it, which is how the owner comes to read the
notes on pre-prod before giving the word
([the first versioned release](#the-first-versioned-release-v100) has the commands).

The commit to give is the one the merge's pre-prod job ended on: its step "Cloudflare must say
the Worker is running this commit" prints `preprod is running <sha>`, and
`portfolio-app status --env preprod`, run in a checkout of this repository, reads it from
Cloudflare. A release is run only on the owner's explicit word for that release. A green
pre-prod job is not that word, and neither is the word given for an earlier release. For a change
a visitor can see, the word comes after the change has been looked at on
`https://preprod.akshayprabhakant.com/elections/`, signed in. No workflow checks either: the
gate below asks GitHub and Cloudflare, never whether the word was given.

What the run checks, in this order, stopping at the first that fails:

1. **Guard.** The run is on `main`, `sha` is a full commit sha, a version is given, and the
   deploy secrets are set.
2. **The release gate** (`portfolio-app release-gate`, run as the tool's action), before
   any file of the commit is run and before anything is deployed. All four must hold, each read
   at that moment: the commit is on `main`; GitHub's newest `preprod` deployment of that commit
   succeeded; Cloudflare says `election-atlas-preprod` is running that commit now; and pre-prod's
   release record holds the commit under exactly the version the run was given, with live's record
   holding it under that version or able to take it. A commit pre-prod is not running is
   refused, and so is one whose pre-prod deploy failed, which includes one whose MP page sweep
   failed: the sweep is a step of that job.
   **The fourth rule is what makes the release the one the owner read.** Refused, with nothing
   deployed: a version that is not `v`, three plain numbers and two dots (`1.0.0`, `v1.0`,
   `v1.0.0-rc.1`); a version never recorded on pre-prod for this commit; a commit pre-prod holds
   under another number (`v1.0.1` given, `v1.0.0` recorded); a version live's record cannot take,
   because the commit is recorded there under another or the version is not higher than every one
   live recorded; and a record that cannot be read. For a version pre-prod does not hold, the
   step prints the command that records it there first: `portfolio-app flags release --env preprod
   --sha <sha> --version vX.Y.Z --by <name>`. The gate reads the two stores' release records and
   writes nothing.
3. **The config** (`check-env`).
4. **The live database.** The commit's migrations that it does not have (the tool's `migrate`,
   which prints the restore point and has D1 check its foreign keys), then the documents the
   commit lists that it does not hold (the import, which prints the Time Travel bookmark before
   it writes). These are the first steps that change anything live, and the same two the
   commit's pre-prod job ran on a copy of this database. With nothing new, neither writes.
5. **The build** from that commit over the live database: the export must match the commit's
   data files, every results and cabinet file must be present, and the provenance gate must pass
   over the export and over D1.
6. **The deploy**, tagged with the commit, and Cloudflare must read the tag back.
7. **The live Worker's answers:** the smoke check (`backend/smoke.py --commit <the commit>`, which
   checks no page before the Worker itself names that commit) and the provenance gate over every
   file it serves.
8. **The tag** (the job `tag`, only when everything above succeeded): the tool's `release-tag`
   step creates the annotated tag `vX.Y.Z` at the released commit and pushes that one ref. It
   refuses, and creates nothing, unless all of these hold: Cloudflare says the live Worker runs
   the commit; the commit is on `main`; pre-prod's release record holds the commit under that
   version now; live's record holds it under that version or could take it (not under another
   version, and the version is higher than every one live recorded); and the repository has no tag
   of that name on another commit. A tag that already names the commit is left as it is and the
   step passes, so the job can be run again. The rule about the records is the gate's own, asked
   again: the gate read them before the deploy.

Until step 4 a failed or cancelled run (`gh run cancel <run id>`) leaves everything live as it
was. **A run that stops in step 4 or 5 may have changed the live database and has not changed the
live site.** No page changes: the Worker reads no database when it answers, and each version
serves the data files it was built with (`backend/src/test_index.mjs` asks the Worker for each
kind of route with a database binding that throws on any use, and requires the normal answers).
Run the release again for the same commit: the gate decides again, the migrations and the import
do whatever is left to do, or nothing, and the run goes on to the build. If pre-prod has moved on
to a newer commit by then, the gate refuses the old one; release the newer commit, which lists
the same documents. From step 6 on the new version is live even if step 7 or 8 then fails: the run
goes red, and the way back is the rollback below. A release writes no release record: the notes
are recorded by hand, after it.

**What the tag job may do.** It is one of the four jobs of any workflow here whose token may
write. The others are `rows-guard-alert`, which may write issues only
([The guard on rows written](#the-guard-on-rows-written)), and the `record` jobs of
`harvest-parliament.yml` and `harvest-fund.yml`, each for the branch `harvest-log` and its own alert issue. The tag job
has `contents: write`, which GitHub requires for a push of a tag, and nothing else. That
permission is wider than the step: by itself it would allow a push to a branch that no rule
protects. The step uses it for one thing, creating one tag. **It can only create a tag, never move
one**: a tag of that name on another commit is refused before anything is pushed, the push names
that single ref and is not forced, and git refuses a plain push over an existing tag. It deletes no
tag. The job runs no file of the released commit: its steps are the checkout, Node and the tool's
action. `main` is protected by its ruleset (changes reach it through pull requests); a ruleset
for tags, which would stop anyone else from moving or deleting a release's tag, is set on the
repository separately and is not part of the workflows. `backend/test_workflows.py` holds which job
may write and its steps, that a release given no version is refused, and that the version the
run was given is the one the gate and the tag step are asked about, the gate before every other
step that reaches Cloudflare.

**When the gate refuses the version,** nothing has been deployed. Record the version on pre-prod
for the commit, with the command the step printed, and start the release again; or start it again
with the version pre-prod's record does hold, if the wrong one was typed.

**When the tag step refuses,** the release has run and the live site is on the new commit, with
no tag. A version pre-prod's record does not hold no longer gets this far: the gate refuses it
before the deploy. What is left is a refusal over a record's copies (the next paragraph), or a
record that changed between the gate and the tag, in the minutes the deploy takes: the version was
moved to another commit on pre-prod, or live recorded another release. For a record that changed:
while pre-prod still runs the commit, record it there again (`flags release --env preprod --sha
<sha> --version vX.Y.Z …`, below), then run the failed job again (`gh run rerun <run id>
--failed`), and record the release on live. If pre-prod has moved on to another commit, either
put it back on the released commit first (`portfolio-app rollback --env preprod --to <sha>
--apply`) and do the same, or leave that release without a version: it stays live with no tag and
no entry in live's record, and its notes go with the next release. No command records a version
on live that pre-prod does not hold.

**When the gate or the tag step refuses over a record's copies.** Since the tool's `v9.0.0` each
write of a release record also goes to a copy that is written once, and both steps read the names
of a record's copies as well as its key: one more request for each record. A record no command of
`v9.0.0` has written yet has no copy and is read from its key, as before. Two refusals are new.
Neither step writes anything; a refusal by the gate comes before anything is deployed, and one
by the tag step after the live deploy, as above.

- **The list of a record's copies is incomplete.** The step lists again for up to three minutes
  for each store before it says so, which is how much longer the step can take. Start the release
  again a few minutes later, or run the failed tag job again (`gh run rerun <run id> --failed`).
- **The record was written twice from copies that did not show each other,** so one of the two
  writes is not in it. The step names the log entry whose write is missing. A job has no input
  for the answer. From the fleet's machine, read that entry (`portfolio-app flags log --env
  <preprod or production> --entry <its id>`), run again the command that recorded what still
  holds, for that environment and with `--lost <its id>`, and then start the release, or the
  failed tag job, again. The same answers a list that stays incomplete.

Neither has been seen on a real store: the tool's tests make them happen in a stand-in.

### The first versioned release: v1.0.0

The atlas's first version is `v1.0.0`. Its release notes are one line, and everything the atlas
did before it had versions is six lines under "Before v1.0.0". The owner approved all seven as
written here; they are given to the commands byte for byte. The commands are the tool's, run by
hand in a checkout of this repository with the deploy token (how to run `portfolio-app` is under
Rollback, below; the checkout of the tool is at the tag the `uses:` lines name, `v9.0.0`, or a
later one, and never an earlier one). `<name>` is who runs them. No workflow runs any of them, and
none of them deploys.

**These commands were first run on pre-prod on 2026-12-29, with the tool at `v8.0.0`, and the
record lost the six lines.** Step 3 of part (a) was run seconds after step 2. It read the release
record as it was before step 2's write and wrote it back without the six lines. The log kept both
entries; the record and the page had the version's block alone. Running step 2 again put the
lines back. That is the account given of that day: the store was not read when this paragraph was
written.

**What a command does now, and what the operator sees.** Since `v9.0.0`, steps 2 and 3 work from
the last write whatever the key answers, and each reads its own write back before it prints its
closing line. So they are run one after the other, as written below, each when the one before has
returned. Between a command's `recorded as …` line and its closing line it prints:

```
  written. Waiting for the store to show it, up to 180 seconds: a read can answer with what a key held before the write, for about a minute
  the store shows it, after 60 seconds
```

The first of those lines can stand for up to three minutes with nothing after it. The command is
waiting, not stuck: leave it. The closing line is `done` for step 2 and `the release of <commit>
to pre-prod is recorded as v1.0.0` for step 3. The figures are the tool's, from its tests against
a stand-in store that answers a minute late; how long a real store takes has not been measured.

- **`written, but not confirmed`, exit 1.** The write was taken, and the store did not show it
  within three minutes or showed another write that did not see it. Run step 4 and
  `portfolio-app flags log --env preprod`. If they do not show the write, or the command named
  another entry, run the same command again: a line that is already recorded is not recorded
  twice (`= already recorded: …`, then `nothing to record; nothing was written`).
- **A refusal that names a log entry whose write is "not in" the record.** Read what it prints,
  and run again the command that recorded that entry, with `--lost <that entry's id>`. For the
  six lines that is step 2.
- **Lines lost before `v9.0.0` are not looked for.** Pre-prod's record was written by `v8.0.0`
  and has no copies until `v9.0.0` first writes it. No command of `v9.0.0` compares such a record
  with its log, and none refuses for a line it lacks: tried against the tool's stand-in, with the
  six lines taken out of a record `v8.0.0` wrote, step 3 recorded the version and the release
  gate passed the commit. **The check is the operator's.** Before step 3 is run with `v9.0.0`,
  run step 4 and `portfolio-app flags log --env preprod`: step 4 must print `before` with all six
  lines. If it does not, run step 2, wait for `done`, and run step 4 again. If step 2 itself
  refuses, it names an entry: answer it as in the point above. A refusal that names none is not
  one this section knows; stop, record nothing more, and report what it printed.

**(a) On pre-prod, for the owner to read, once the change that draws the blocks is merged and its
pre-prod deploy is green.** No word is needed: pre-prod's record is a preview. Right after that
deploy, before anything is recorded, `https://preprod.akshayprabhakant.com/elections/release-notes/`
still says "No release notes yet.".

```sh
# 1. the commit pre-prod runs now: <commit> in every command below
portfolio-app status --env preprod

# 2. the six lines from before versions. Recorded, and not shown yet: the page shows them with the first version
portfolio-app flags before-notes --env preprod --by <name> \
    --note "The atlas covers India." \
    --note "The country list shows each country's latest national result and its V-Dem rating, and has a search." \
    --note "India has a national page, a page for each state, MP pages and MLA pages." \
    --note "India: every Lok Sabha seat on a state page opens its MP page, and an MP address that names no seat says so and lists the state's seats." \
    --note "Every page follows the theme chosen for the site and has the row of the site's apps at the top." \
    --note "Pages are laid out to a phone's width."

# 3. v1.0.0, for that commit, with its one line. Both blocks appear on pre-prod's page with this write
portfolio-app flags release --env preprod --sha <commit> --version v1.0.0 --by <name> \
    --note "Added a release notes page."

# 4. what pre-prod's page now serves, as text
portfolio-app flags notes --env preprod
```

**Before the owner is asked to read, step 4 must print both the version's line and `before` with
all six lines, and no line that starts with `!`.** The owner then reads
`https://preprod.akshayprabhakant.com/elections/release-notes/`, signed in:
`v1.0.0 · <the day of step 3>` with its line, then `Before v1.0.0` with the six. The live page is
unchanged and still says there are no notes. Step 3 is refused unless pre-prod is running
`<commit>`. If another merge reaches pre-prod before the release, the commit to release is the new
one: run step 3 again for it, with the same version and the same line (the version is a label on
pre-prod and moves with it); step 2 is not run again while step 4 still prints the six lines.
Step 3 then says `moved from <the earlier commit>` and `no longer served: Added a release notes
page.` before it records the line again under the new commit; step 4 shows it.

**The merge that moves the atlas to `v9.0.0` is such a merge.** Pre-prod's record holds `v1.0.0`
for the commit pre-prod ran on 2026-12-29. After that merge's pre-prod deploy: step 1, step 4 and
the log (the check above), then step 3 for the new commit. That step 3 is the first write of
`v9.0.0` to a real store.

**(b) The live release, on the owner's word for it.** `<commit>` is the commit pre-prod runs and
holds as `v1.0.0`; `<the owner's words>` are the words of that go-ahead, as given. If pre-prod's
record does not hold `<commit>` as `v1.0.0` (part (a) was not run for it, or pre-prod has moved on
to another commit), step 1 stops at the release gate with nothing deployed.

```sh
# 1. the release: the gate, the live deploy of <commit>, and the tag v1.0.0 at <commit>
gh workflow run release.yml --repo akshaydev17-portfolio-apps/election-atlas --ref main -f sha=<commit> -f version=v1.0.0

# 2. when that run is green: the six lines, into live's record, with the owner's words
portfolio-app flags before-notes --env production --by <name> --word "<the owner's words>" \
    --note "The atlas covers India." \
    --note "The country list shows each country's latest national result and its V-Dem rating, and has a search." \
    --note "India has a national page, a page for each state, MP pages and MLA pages." \
    --note "India: every Lok Sabha seat on a state page opens its MP page, and an MP address that names no seat says so and lists the state's seats." \
    --note "Every page follows the theme chosen for the site and has the row of the site's apps at the top." \
    --note "Pages are laid out to a phone's width."

# 3. the release, into live's record. The public page shows both blocks with this write
portfolio-app flags release --env production --sha <commit> --version v1.0.0 --by <name> \
    --word "<the owner's words>" --note "Added a release notes page."

# 4. what the public page now serves, as text
portfolio-app flags notes --env production
```

Step 2 comes before step 3 so that the public page gets both blocks in one write. Between the
green run and step 3 the live site is on the new commit and its page still says "No release notes
yet.". Steps 2 and 3 wait for the store as on pre-prod, and are answered the same way when one
ends with `written, but not confirmed` or refuses (with `--env production` and the owner's
words). **Before the owner is told that the release notes are live, step 4 must print the
version's line and `before` with all six lines, and no line that starts with `!`.** The day in
live's heading is the day of step 3, so it can differ from pre-prod's. Every later release is the
pre-prod `flags release`, the workflow and the live `flags release`, with the next version;
`before-notes` is not run again.

**Rollback.** A live release that turns out broken is rolled back at once, without waiting for
anyone's word, and the owner is told after. The live Worker goes back to the version a past release deployed from a commit.
Run it in a checkout of this repository, first without `--apply`, which prints the plan and
changes nothing:

```sh
portfolio-app rollback --env production --to <full sha of the commit to go back to>
portfolio-app rollback --env production --to <the same sha> --apply
```

`portfolio-app` is the tool in `akshaydev17-portfolio-apps/my-skills-package`; it is not on npm,
so from a checkout of that repository at the tag the `uses:` lines in `.github/workflows/deploy.yml` name, it is
`node <that checkout>/packages/portfolio-app/skills/portfolio-app/scripts/portfolio-app.mjs`, with
`--clone <this checkout>` when run from elsewhere. It uses the narrow deploy token, from
`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` or the owner's keychain.

For a broken release, add `--broken "<what broke>" --seen <what showed it> --by <name>` to both commands.
Once the Worker is back, the command then also switches off, in live, every switch that was not on
when that version was last live, records the rollback, and prints the report the owner is owed.
Without them a rollback changes no switch. Since the tool's `v9.0.0` it then reads what it wrote
to the store back: the report is printed first, the wait is about a minute and three at most, and
if the store does not show the write by then the command ends with `written, but not confirmed`
and exits 1, with the Worker rolled back all the same (check `portfolio-app flags status --env
production` and `flags log --env production`). If the switch states were written twice from copies
that did not show each other, it rolls the Worker back, switches nothing off, exits 1 and prints
the same command with `--lost` added.

What the rollback checks: that Cloudflare still holds a version of `election-atlas` tagged with
that commit among the Worker's 100 newest. If it does not, it changes nothing and exits 2; if the
Worker is already running that version, it says so. It does not ask the release gate, runs no
smoke check and looks at no database. So afterwards:

```sh
portfolio-app verify-deploy --env production --sha <the same sha>     # exits 0 only if Cloudflare says the live Worker runs it
python3 backend/smoke.py https://election-atlas.<account subdomain>.workers.dev --site https://akshayprabhakant.com --shell live
```

Add `--commit <the same sha>` to the second command when that commit has `backend/src/version.js`:
for a few seconds after a rollback too, the version just replaced can still answer, and without
`--commit` the check takes its answers. An older commit's version names no commit, so with
`--commit` the check would wait for it in vain.

A version carries its pages and its data files, so the site goes back whole, as it was built
for that release. D1 and R2 are not rolled back: the bill PDFs are served from the bucket as it
is now, and the live database keeps the migrations and documents the bad release brought. That
changes no page, since the Worker reads no database. Only releases since `a379796` are tagged
with their commit, so that is the oldest commit the command can reach. `--env preprod` rolls the
twin back the same way.

After a rollback, revert the bad commit on `main`, so that pre-prod and the next release agree.
**One case needs more than the revert: the bad release added documents or a migration.** The
live database then holds what the reverted `main` no longer lists, and every deploy of such a
commit fails its comparison (`DIFFERENT (no committed file)`), on pre-prod and in a release, with
nothing uploaded. The live site is not affected; `main` cannot be deployed until one of these:

- fix forward, with the documents still listed. This is the usual case, since a fault is usually
  in code and the documents were compared byte for byte before they were served; or
- if the documents or the migration themselves must go, restore the live database to the Time
  Travel bookmark the release printed before it wrote (above, "How new data and a migration
  reach each database"), on the owner's word, and then revert.

**Rehearsal on pre-prod.** The rollback is run once on pre-prod straight after the change that
added `release.yml` merges, when pre-prod holds two tagged versions, `a379796` and that merge
commit. It does not wait for the first release. Two commands, in this order: back to `a379796`,
then forward again to the merge commit, which is the commit `main`'s head is at after the merge:

```sh
portfolio-app rollback --env preprod --to a379796bf8a5fb7bcc877c2ee05ee8fc8bfa5a5e --apply
portfolio-app rollback --env preprod --to <full sha of the merge commit, main's head after the merge> --apply
```

## Local checks

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
python3 -m unittest discover -s backend/d1 -p 'test_*.py'
python3 -m unittest discover -s backend -p 'test_*.py'   # the smoke check, environment names, published files, workflow rules (needs PyYAML, from requirements.txt)
npm --prefix backend ci                    # the Worker's dependencies: the OpenFeature SDK
node --experimental-strip-types --test backend/src/test_index.mjs backend/src/flags.test.mjs
python3 -m unittest discover -s countries/GB/tests -p 'test_*.py'
python3 tools/check_provenance.py data
python3 -m unittest discover -s tools -p 'test_*.py'     # the gates' own tests, politefetch, the probe, and the two Harvesters against a stand-in sansad.in, MPLADS portal, bucket and GitHub

# the frontend (Node 22)
npm --prefix frontend ci
npm --prefix frontend run test:config      # the Worker config as wrangler resolves it, live and pre-prod
npm --prefix frontend run build            # type-checks; static export in frontend/out
npm --prefix frontend run test:export
npm --prefix frontend run test:country     # the national-result page
python3 backend/build_site.py --out dist --data-from <exported data dir> --db <D1 copy>
npm --prefix frontend run test:landing     # the /elections country list, then the built one in dist/
cp -R <exported data dir>/. data/           # the library tests read the exported results
npm --prefix frontend run test:lib
CHROME_PATH=<chrome binary> npm --prefix frontend run test:smoke   # serves dist/
CHROME_PATH=<chrome binary> npm --prefix frontend run test:sweep   # every state page and seat link of dist/, and the sweep's own tests
npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com   # no token: does the sweep's plain client reach the sign-in gate from here?

# the Worker with the real site-shell, in local workerd (no account), over dist/
SITE_THEMES_DIR=<site-themes checkout> npm --prefix frontend run test:shell
SITE_THEMES_DIR=<site-themes checkout> npm --prefix frontend run test:flags   # the switch store and the release-notes page, over a local key-value store
SITE_THEMES_DIR=<site-themes checkout> CHROME_PATH=<chrome binary> npm --prefix frontend run test:notes   # that page in a browser, with v1.0.0 and the lines from before versions in pre-prod's local store
SITE_THEMES_DIR=<site-themes checkout> npm --prefix frontend run test:rollout # backend/smoke.py against two versions of the Worker behind one address: a deploy still arriving (needs python3)
SITE_THEMES_DIR=<site-themes checkout> CHROME_PATH=<chrome binary> npm --prefix frontend run test:smoke
```

Changes reach `main` through pull requests.
