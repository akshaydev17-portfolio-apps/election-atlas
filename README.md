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
country, house or electoral system is named in it. Today that is
India. Each card's picture is
the country's result map where the atlas publishes seat boundaries (India), and otherwise its
outline (Natural Earth, public domain) filled with its flag (flag-icons, MIT), both generated
at build time as WebP (`frontend/landing/`). The page self-hosts one Newsreader subset that
covers Latin Extended-A, so an accented name never pulls a second font file.

The shared site theme comes from site-shell (`akshaydev17-portfolio-apps/site-themes`, `shell/`). The Worker binds
it as `SHELL` and passes each of the five pages' HTML (the four atlas pages and the country list)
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
| `frontend/sweep/` | the MP page sweep: every state page and every seat link of a deployment, opened in a browser, and the gate probe: whether a host's sign-in gate lets that browser through, asked with no token (below, "The MP page sweep") |
| `frontend/landing/` | the `/elections` country list: its renderer, card pictures, outlines (`outlines.json`, keyed by ISO code), search aliases and font; `backend/build_site.py --db` runs it over the countries `backend/d1/countries.py` derives from D1 |
| `data/` | data the pages read that is not in D1: geometry, regions, parties, MPLADS, Sansad records, member directory, bill indexes, `manifest.json`, `availability.json` |
| `countries/IN/` | everything India-specific: `sources.json` (the publisher registry and each election's source and cross-check), `harvest/` (the harvesters, `countries/IN/harvest/README.md`), `inputs/` (import inputs) and `tests/` |
| `harvest/` | country-neutral harvest code: fetch-and-hash plumbing, the registry reader and the per-record gate `harvest/validate.py` |
| `tools/` | the repo-wide gates and builders: the provenance gate and its negative tests, `build-availability.py` (`tools/README.md`) |
| `backend/` | the Cloudflare Worker, its D1 schema, import and export, and the deploy checks |
| `docs/` | decision records (not published) |
| `.design/` | design notes (not published) |

## Where the data lives

- **D1 `election-atlas` is the system of record for results and councils of ministers.** `backend/migrations/` is the schema, applied in file order. Every fact row is `provenance = 'published'` by a CHECK constraint and names a `source` row: a publisher in the `publisher` table (the mirror of the registry below), an https URL, the sha256 of the fetched file and when it was fetched.
- **The schema carries many countries; the data is India's.** Migration 0003 added `country` and `publisher`, a country on every region and party, a name, electoral system and `national` flag on every house, and the tables a list or two-round election needs (`allocation`, `contest_round`, `round_tally`, `party_line`, `party_link`, `list_member`, `cross_check`). India keeps the ids it had (`ls`, `vs:IN-UP`, party codes as the Election Commission prints them), so two conventions stand side by side: India's unprefixed ids, and `<CC>:<id>` (`GB:commons`, `GB:Lab`) for any other country. `backend/d1/migration_proof.py`, which CI runs, proves that it and every later migration change no row, no id and no byte of India's exported files.
- **A local copy of D1 is built with `backend/d1/migrations.py`,** which applies each migration file in one transaction with foreign keys on, as D1 does. Run statement by statement, a migration that rebuilds a table other rows name fails.
- **The JSON under `data/results/` and `data/cabinet/` is a build artifact.** The deploy exports it from D1 (`backend/d1/export.py`) at the same paths and in the same shape the pages have always read.
- **Import inputs.** The import reads the data of the pinned github.io commit, except where `countries/IN/inputs/` holds a file at the same path. That covers the Lok Sabha 1980–2004 state files, rebuilt from the ECI reports after the move (`countries/IN/inputs/README.md`).
- **A nation's V-Dem regime tier is frontend config, not data the pages fetch.** `frontend/lib/regime.ts` holds each nation's Regimes of the World tier (V-Dem v16, 2026; data year 2025, as Our World in Data publishes it) and V-Dem's four tier definitions, for the pill on each country's card on `/elections` and the dialog behind it (the country list's renderer reads that module by the card's ISO code, so `build_site.py` runs it under node's type stripping; the nation page itself shows no pill). It is neither in D1 nor under `data/`: the provenance gate is for government-published election facts, and a V-Dem rating is a research classification with its own source, cited in that file.
- **`data/members/ls/2024.json` stays committed and is not in D1.** Its source block names the Sansad directory without a sha256, so it passes `check_provenance.py` but not `harvest/validate.py` until it is re-harvested.
- **The state bill PDFs live in the R2 bucket `election-atlas-docs`.** They are stored under their atlas-relative path, and the Worker streams them with Range support at their old URLs. Each bill manifest (`data/state-legislation/IN-XX/bills/manifest.json`) records the source URL, sha256, size and fetch time of every PDF.

## The provenance gate

Nothing but published data reaches D1, the exported files or the site:

1. `harvest/validate.py` runs over every record inside `backend/d1/ingest.py` before any SQL is written.
2. D1's constraints refuse any other provenance, a missing source, a publisher that is not in its `publisher` table, a URL that is not https, or a missing sha256.
3. `tools/check_provenance.py <data> --db <D1 copy>` runs over the export and over D1 before every deploy, and fails if D1's `publisher` table differs from the registry in any publisher or any mirrored field.
4. CI runs the negative tests on every pull request: planted synthetic or dummy data must fail each check.

The publisher allow-list lives in one place, `countries/<CC>/sources.json` (today `countries/IN/sources.json`), which both gates read; its fields and how each gate matches a host are in `tools/README.md`. Adding a publisher is an edit there plus a migration, never an edit to a gate.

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
| D1 database | `election-atlas` | `election-atlas-preprod`, replaced by a copy of the live one on every pre-prod deploy |
| R2 bucket | `election-atlas-docs` | `election-atlas-docs-preprod` |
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
have, a public address, a cron, or the live database, bucket or site-shell. The workflows read
each environment's database and bucket names from the config (`backend/worker_config.py`) and
never write one in a step. `docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md` records the decisions, what
the tests show and what only the first real runs can;
`docs/adr/0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md` does the same for the release path.

Every pre-prod deploy first replaces `election-atlas-preprod` with a copy of the live database
(the tool's `seed` step), then applies the migrations the live one does not have yet. So pre-prod
shows the live data as of its last deploy, and a merge that bumps `backend/atlas-source.json`
and carries no migration needs one import: run `d1-import.yml` with `production` from the branch, then merge. The merge's
pre-prod job copies the new documents into the twin. A merge that carries a migration is merged
before the import instead (see the workflows section below). Each copy reads the whole live database once
and rewrites the twin; the ADR gives the figures.

To check a deployment by hand, from a checkout: `python3 backend/smoke.py <base URL>`. The
pre-prod host needs the Access service token in `CF_ACCESS_CLIENT_ID` and
`CF_ACCESS_CLIENT_SECRET`; the script sends it to that host only.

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

A page one of whose atlas requests fails (an answer of 400 or above, or no answer) is opened once
more, and the failure is reported only if the second visit has one too. A page whose request fails
on both visits still fails the pre-prod job and blocks the release until the pre-prod deploy is
run again.

It prints one row per state and the totals, counted over the whole run: seats, seat links found,
pages opened, and how many pages show a member's name, a party, the development fund, the
Parliament record, assembly seats and news; then how long the run took and how many requests
reached the host; then every failure. A section with nothing collected yet (no fund record, no
Parliament record, no news) is counted and fails nothing. It exits 0 only when nothing failed
and every `--expect` total holds. `--out` writes one record per seat, `--summary` appends the
counts as a Markdown table, `--states IN-WB,IN-PB` keeps it to some states.

**It runs after every pre-prod deploy**, as the last step of `deploy.yml`'s job, with the
service token of the `preprod` environment (the token never leaves GitHub), held to
`states=36,links=543,opened=543`, and writes the counts to the job summary. When it fails, the
job fails, so GitHub's `preprod` deployment record of the commit ends in `failure` and the
release gate, which passes only on a newest record that ended in `success`, refuses the commit.
A commit is released only after a pre-prod deploy of it whose sweep passed. Both halves were
read, not assumed: the gate's rule in the tool at the commit `v1` names
(`githubGate` in `portfolio-app`'s `lib/deploys.mjs`), and GitHub's record of a pre-prod job
that failed in a step after the Worker was deployed (run 52370744122, first attempt: record
8912615936 ended in `failure`; the second attempt's record ended in `success`). A re-run of the
pre-prod deploy that passes makes a newer record and opens the gate again. A commit older than
this step was deployed without a sweep, and the gate does not know the difference.

It needs a browser. The pages are a static export: every MP address is answered with the same
HTML and the page's script then reads the address, fetches the data and draws. A plain request
gets a 200 and the same empty frame for a real seat, a seat with nothing collected and a seat
that does not exist, and no seat link at all from a state page, whose map is drawn in script.

What a run costs our own host: 617 pages, at most 4 open at a time, in one browser profile,
reading only (no form, no POST). Run through the Worker and site-shell in local workerd it took about
25 s and made about 12,000 requests, about 19 a page. Only the 617 page requests run the Worker; the
chunks and data files are answered as static assets (`backend/wrangler.jsonc`,
`run_worker_first`). Over the network the time is the network's: 40 MP pages of the live site,
4 at a time from a laptop in India, took 22 s, with 666 of their 876 answers a `304` for a file
already held; at that rate the whole sweep is about 6 minutes. The whole sweep of pre-prod from a
laptop in India, with the service token, took 169 s for its 617 pages and 11,794 requests
(2026-12-29, the commit of run 52411564350, no failure). On a GitHub runner it has not been timed
yet: the first pre-prod deploy's sweep was refused at its first page (below), so the first deploy
whose sweep runs will say in its job summary. The step is stopped at 20 minutes.

**The browser names itself.** Every request of the sweep carries the user agent
`election-atlas-sweep/1` (`USER_AGENT` in `mp-pages.mjs`), as the deploy's two plain-request
checks name themselves (`election-atlas-smoke/1`, `check_provenance/1`). The page is still drawn
by Chrome, script and all; only the name it gives is its own. Why: the first pre-prod deploy that
ran the sweep (run 52411564350, 2026-12-29) was answered `403` at the first page it opened, half a
second in, from a GitHub runner. What is known of that refusal:

- The same job's smoke check and provenance gate had just read the same host with the same
  service token, about 300 requests, none refused. Both are plain requests that name themselves.
- The same sweep, commit and token from a laptop in India passed whole: 617 pages, no failure.
- The runner's Chrome does send the token on a page's own address: the sweep's tests against a
  stand-in gate passed on the same runner image minutes earlier in that run (`test:sweep`, "behind
  the gate, with the token").
- Cloudflare Access answers a wrong token `401` with its own `cf-access-*` headers, and no token
  with a redirect to its sign-in page (both asked of pre-prod on 2026-12-29). The sweep was
  answered neither.
- The only request header in which headless Chrome differs from Chrome is the user agent, which
  says `HeadlessChrome/…` (read from Chrome 159's requests; its `sec-ch-ua` says "Google Chrome").
- Cloudflare tells the two names apart on this zone. Asked of the live site from India on
  2026-12-29, the same Chrome was given a hidden `nofollow` link (`/cdn-cgi/content?id=…`,
  `aria-hidden`) in every page under its own headless user agent, and never under
  `election-atlas-sweep/1`: two runs of two each way. It matches Cloudflare's AI Labyrinth, whose
  invisible links "are only seen by bots". A plain request is given the link under any user agent,
  and plain requests were let through from the runner, so being taken for a bot there is not by
  itself what refused the sweep.

So the refusal was most likely Cloudflare's, given before the sign-in gate to a client that called
itself a headless browser from a data-centre address. That is an inference: the run printed nothing
of the answer but its status, so which Cloudflare feature gave it is not known. Cloudflare's own
remedy for an automated client its Browser Integrity Check refuses is "a descriptive `User-Agent`
header that identifies your application. You do not need to impersonate a browser"
([Browser Integrity Check](https://developers.cloudflare.com/waf/tools/browser-integrity-check/),
read 2026-12-29), which is what the sweep now sends, and what the two checks that were let through
already sent. Under it the page is also the one a visitor is given, without the hidden link.
Nothing on Cloudflare was changed, and the gate still asks every request for the token. Whether
it is enough only a GitHub runner can show: the gate probe below asks from one on
every pull request, and the first pre-prod deploy after this change shows the rest.

**When the host refuses a page** (`401` or `403`), the sweep stops, exits 2 and prints, in the
step's log and in the job summary, what tells who refused it. No value of the service token is
printed, and an IP address in the answer's body is left out.

| line | what it holds |
|---|---|
| `the request` | the method and address, whether it was the page's own address or a file the page asked for, which visit of the page, and how many answers the host had given the run by then |
| `sent with` | the user agent sent, and whether the service token's two headers were on the request |
| `answered` | the status; the `server`, `cf-ray`, `cf-mitigated` and `content-type` headers; whether `x-site-shell` (the Worker's) or any `cf-access-*` header (Cloudflare Access's) was on the answer |
| `body` | the first 300 characters of what the body says, without markup |
| `reading` | what those amount to (next table) |
| `look up` | for a refusal that is not the gate's: the Ray ID to filter the zone's Security > Analytics > Events by. The entry names the service that acted; on the Free plan that log is sampled, so the entry may be missing |
| `plain request` | what the same address answers one request with no browser, the same user agent and the same token. `200` here beside a refused browser means it is the browser that is refused, not the token or the runner's address |

| the answer | who gave it, and what to do |
|---|---|
| any `cf-access-*` header | Cloudflare Access itself. The request passed Cloudflare's edge; the gate did not accept the service token (not set, wrong, expired, or admitted by no Service Auth policy). `portfolio-app bootstrap --env preprod` sets the two secrets |
| `cf-mitigated: challenge` | a Cloudflare challenge page, before the gate: the zone challenged the client instead of answering it. Bot Fight Mode gives these, and Cloudflare says "You cannot bypass or skip Bot Fight Mode using WAF custom rules or Page Rules"; a rule whose action is a challenge gives them too. The zone's owner decides (Security > Settings, Bot traffic) |
| body `error code: 1010`, or "Error 1010" | Browser Integrity Check, before the gate: "access to the website is denied based on your browser's signature". The sweep already sends what Cloudflare advises; the setting is the zone's (Security > Settings, Browser integrity check) |
| body "Error 1020" | "a Cloudflare security feature configured by the website owner blocked the request" (not a WAF custom or managed rule: those give no 1020) |
| `x-site-shell` set | the Worker's own answer: the request passed Cloudflare and the gate |
| none of these | a refusal before the gate that does not say what gave it: the `look up` line is the way to find out |

A file a page asks for that is answered `401` or `403` does not stop the sweep: it is a failure of
that page like any failed request, and the first such file of a run is described once, in the same
lines, after the failures. A change to a Cloudflare setting is the zone owner's call, never this
repository's: no workflow here can make one.

**The gate probe** (`frontend/sweep/gate-probe.mjs`, `npm --prefix frontend run probe:gate -- <base URL>`)
asks, from wherever it is run and with no token, whether the sweep's browser is let through
Cloudflare to a host's sign-in gate. It asks the first state page once as each of three clients
and reads only the host's first answer: a plain request named as the sweep is, the browser with
Chrome's own user agent (the contrast: how the sweep asked on run 52411564350), and the browser as
the sweep opens every page. Access's redirect to its sign-in page is the answer wanted, because
only a request that passed everything in front of the gate gets it; the redirect is read and not
followed. A `401` or `403` that is not Access's own, or a challenge page, is a refusal before the
gate, printed with the lines above. `ci.yml` runs it against pre-prod on every pull request, so a
GitHub runner answers the question before a merge and with no secret: it fails the pull request
when the sweep's browser is refused before the gate or is answered with no sign-in asked, and fails
nothing when the host gives no answer. Two limits: it cannot show what the gate makes of the
service token (only a pre-prod deploy has it), and if what refuses a client sits behind the gate,
all three clients reach the gate and the probe shows nothing. From a network in India on
2026-12-29 all three reached the gate.

By hand, from a checkout of the commit that is deployed:

```sh
npm --prefix frontend ci
# pre-prod, with the service token "preprod-checks", as the deploy runs it
CF_ACCESS_CLIENT_ID=<id> CF_ACCESS_CLIENT_SECRET=<secret> npm --prefix frontend run sweep -- \
  https://preprod.akshayprabhakant.com --expect states=36,links=543,opened=543 --out /tmp/sweep-preprod.json
# the live site, after a release
npm --prefix frontend run sweep -- https://akshayprabhakant.com \
  --expect states=36,links=543,opened=543 --out /tmp/sweep-live.json
```

Add `named=542,party=542,fund=82,record=2,assembly=256,news=0` to `--expect` to hold a run to
what the data gives today: every seat but Surat names a member, 82 seats have a fund record and
2 a Parliament record, and the 256 seats of the 8 states with an assembly map list their
assembly seats. Those numbers move as data is collected, which is why the deploy does not ask
for them. The service token goes to the base URL's own host only, as with `smoke.py`; its two
values are held by the `preprod` GitHub environment.

`npm --prefix frontend run test:sweep` runs the same sweep over the assembled site in `dist/`,
then against broken stand-ins, a stand-in sign-in gate and stand-ins for a refusal before the
gate (one that refuses Chrome's headless user agent, as the sweep is thought to have been refused;
the real answer was not recorded, so they are the shapes Cloudflare documents), and the gate probe
against the same; CI runs it on every pull request.

## Workflows (GitHub Actions, environments `preprod` and `production`)

| workflow | trigger | does |
|---|---|---|
| `ci.yml` | pull request, push | gate tests, Worker tests, `check-env` over the Worker config and the config as wrangler resolves it for each environment, the deploy helpers' tests (the smoke check against a stand-in deployment, which files the site publishes, and what the workflows may do to each database), the full JSON → D1 → JSON round trip in a local SQLite, migration 0003 and every later one over a copy of the import as D1 held it before (India's export, byte for byte, before and after), India's card from that import against its pinned figures, the frontend (type-checked build, library tests, export contract, the country list built from that D1 and its tests, browser smoke over the assembled site, the MP page sweep over it: every state page and all 543 seat links, and on a pull request the gate probe: whether pre-prod's sign-in gate lets the sweep's browser through from the runner, asked with no token), the Worker with `akshaydev17-portfolio-apps/site-themes` `main`'s site-shell in local `wrangler dev` (the contract, the pre-prod twin with the pre-prod site-shell, then the browser smoke again through it), and a dry-run bundle of both environments; the tests need no Cloudflare access, and a push to main that passes them calls `deploy.yml` below for `preprod`, with the merge commit, and for nothing else |
| `r2-upload.yml` | manual, `environment` = `preprod` or `production` | uploads every manifest-listed PDF of the pinned commit to that environment's bucket, verifying sha256 before and after |
| `d1-import.yml` | manual, `environment` = `preprod` or `production`, `day` = 1 or 2 | writes that environment's database, and is the only workflow that writes the live one: prints the Time Travel bookmark to restore to, applies outstanding migrations (the tool's `migrate` step; for `preprod`, on a fresh copy of the live database when one is pending), then imports one day (1: assembly, cabinets, by-elections; 2: Lok Sabha), printing D1's rows written, and has D1 check its own foreign keys. With every document already in D1 it applies the migrations and imports nothing. `preprod` runs from main only, and what it imports is lost at the next pre-prod deploy. With `production`, a run that would apply a migration must first pass the release gate (below), so it is refused from a branch and from main until pre-prod is running the commit |
| `deploy.yml` | for `preprod`: automatically after a passing push to main, and by hand on main (the only environment a manual run offers). For `production`: only when `release.yml` calls it | checks out the one commit it was given. For `production` only, first asks the release gate, before any file of that commit is run. For `preprod` only, replaces `election-atlas-preprod` with a copy of the live database (the tool's `seed` step), then applies the migrations that copy does not have (`migrate`). Then, for either: exports the environment's database, diffs it against the committed JSON, builds the frontend, derives the country list from that database, runs the gate, deploys the Worker with the commit as its version tag, has Cloudflare confirm the Worker runs that commit, runs the smoke check at the deployment's address (`backend/smoke.py`: the pages, the old address's redirect, the country list, that the right site-shell composed every page, one bill PDF from R2 byte for byte), and prints the rows it read from the environment's database in D1's own numbers (`backend/d1/rows_read.py`; the copy's read of the live database is not in them). For `preprod` only, it then sweeps every state page and every MP page of the deployment in a browser (`frontend/sweep/mp-pages.mjs`, above) and writes what the pages show to the job summary; a failed sweep fails the job, and the release gate then refuses the commit. It reads the live database and never writes it. Both run from main only; `preprod` takes only the commit the run was started on, and refuses to start without the Access service token its smoke check and sweep need |
| `release.yml` | manual, `sha` = the full commit pre-prod is running | calls `deploy.yml` with `production` and that commit: the release gate, then the live deploy of exactly that commit. See [Releases](#releases) |

The manual inputs of `d1-import.yml` and `r2-upload.yml` default to `preprod`. Their jobs run in
the GitHub environment `production` whichever target they write: it holds the same deploy token,
and only `deploy.yml`'s job may run in `preprod` (the tool's release gate reads that
environment's deployment records).

A migration reaches the live D1 through `d1-import.yml` with `production`, after the merge that
carries it. The order is:

1. Merge. The pre-prod job rehearses the migration on a copy of the live database.
2. When that job is green, run `d1-import.yml` from main with `production`.
3. Release that commit, or a later one ([Releases](#releases)).

Step 2 cannot come before step 1. A `production` import first asks the live database which
migrations it has; if the commit it runs on holds one the database lacks, the run must pass the
release gate before it writes anything: the commit is on `main`, GitHub's newest `preprod`
deployment of it succeeded (that deploy applied the migration to a copy of the live database
before it built), and Cloudflare says `election-atlas-preprod` is running it now. So a migration
cannot reach the live database from a branch, or from main before pre-prod has rehearsed it and
is still running that commit. If the question cannot be answered the run stops.

What stays a documented order, which nothing enforces:

- A data bump with no migration is imported with `production` from its branch before the merge
  (no migration is pending, so the gate is not asked). Until that commit is released, the live
  database holds documents the live site's commit does not pin: a pre-prod deploy or a release of
  any commit with the older pin then fails at the export's diff, with nothing uploaded.
- A data bump that also needs a migration goes in as two merges, the migration first.
- The import comes before the release (step 3 after step 2).

Re-run a failed or cancelled pre-prod deploy only if no newer merge has deployed since. The newer
deploy already contains its commit, and a re-run would put the older commit back on pre-prod.

A release does
not check which migrations D1 has applied; against a D1 without 0003 it fails with nothing
uploaded, when it reads the `country` table to build the country list. To undo a migration,
restore D1 to the bookmark the run printed (`npx wrangler d1 time-travel restore election-atlas
--bookmark=<bookmark>`, or `--timestamp=<a moment before the run>`); Cloudflare keeps 7 days of
history on the free plan and 30 on the paid one, and a restore overwrites the database in place.
The pre-prod database is disposable: the next pre-prod deploy replaces it with a copy of the
live one, so an import made only into pre-prod is lost then.

The Worker config (`backend/wrangler.jsonc`) carries **no routes at its top level**, and CI and
every workflow refuse one that does (`portfolio-app check-env`, given the two live prefixes). The
owner's approved live routes (`akshayprabhakant.com/elections*` and `/work/election-atlas*`) are
attached outside this config, in a step of their own. They end in a bare `*` because a route
matches the whole URL, query included, and cannot contain a query, so only that form matches
`/elections?x`; the Worker passes every other path they catch (`/electionsfoo`,
`/work/election-atlasfoo`) to the origin untouched. On the pre-prod host that origin is
`site-shell-preprod`, which answers such a path 404.

`backend/check_urls.py` replays the URL inventory (`.atlas-cutover/url-inventory.tsv` in the github.io repository) against any host: every old URL must redirect to its `/elections/india/` twin, which must then serve what it served before.

## Releases

The live site moves only by a release. A release promotes one commit, the one pre-prod is
running, to the live Worker:

```sh
gh workflow run release.yml --repo akshaydev17-portfolio-apps/election-atlas --ref main -f sha=<full 40-character commit sha>
```

The commit to give is the one the merge's pre-prod job ended on: its step "Cloudflare must say
the Worker is running this commit" prints `preprod is running <sha>`, and
`portfolio-app status --env preprod`, run in a checkout of this repository, reads it from
Cloudflare. Releases are cut when that pre-prod job is green and, for a change a visitor can see,
after the change has been looked at on `https://preprod.akshayprabhakant.com/elections/`, signed
in. No workflow checks that someone looked.

What the run checks, in this order, stopping at the first that fails:

1. **Guard.** The run is on `main`, `sha` is a full commit sha, and the deploy secrets are set.
2. **The release gate** (`portfolio-app release-gate`, the tool's action at `v1`), before
   any file of the commit is run. All three must hold, each read at that moment: the commit is on `main`;
   GitHub's newest `preprod` deployment of that commit succeeded; Cloudflare says
   `election-atlas-preprod` is running that commit now. A commit pre-prod is not running is
   refused, and so is one whose pre-prod deploy failed, which includes one whose MP page sweep
   failed: the sweep is the last step of that job.
3. **The config** (`check-env`), then the build from that commit over the live database, which
   is read and never written: the export must match the pinned data, every results and cabinet
   file must be present, and the provenance gate must pass over the export and over D1.
4. **The deploy**, tagged with the commit, and Cloudflare must read the tag back.
5. **The live Worker's answers:** the smoke check (`backend/smoke.py`) and the provenance gate
   over every file it serves.

Until step 4 a failed or cancelled run (`gh run cancel <run id>`) leaves the live site as it
was. From step 4 on the new version is live even if step 5 then fails: the run goes red, and
the way back is the rollback below. A release does not migrate and does not import (see the
order above for a commit that carries a migration).

**Rollback.** The live Worker goes back to the version a past release deployed from a commit.
Run it in a checkout of this repository, first without `--apply`, which prints the plan and
changes nothing:

```sh
portfolio-app rollback --env production --to <full sha of the commit to go back to>
portfolio-app rollback --env production --to <the same sha> --apply
```

`portfolio-app` is the tool in `akshaydev17-portfolio-apps/my-skills-package`; it is not on npm,
so from a checkout of that repository at `v1` it is
`node <that checkout>/packages/portfolio-app/skills/portfolio-app/scripts/portfolio-app.mjs`, with
`--clone <this checkout>` when run from elsewhere. It uses the narrow deploy token, from
`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` or the owner's keychain.

What the rollback checks: that Cloudflare still holds a version of `election-atlas` tagged with
that commit among the Worker's 100 newest. If it does not, it changes nothing and exits 2; if the
Worker is already running that version, it says so. It does not ask the release gate, runs no
smoke check and looks at no database. So afterwards:

```sh
portfolio-app verify-deploy --env production --sha <the same sha>     # exits 0 only if Cloudflare says the live Worker runs it
python3 backend/smoke.py https://election-atlas.<account subdomain>.workers.dev --site https://akshayprabhakant.com --shell live
```

A version carries its pages and its data files, so the site goes back whole, as it was built
for that release. D1 and R2 are not rolled back: the bill PDFs are served from the bucket as it
is now, and a migration is undone separately (the workflows section above). Only releases since `a379796` are tagged
with their commit, so that is the oldest commit the command can reach. After a rollback, revert
the bad commit on `main`, so that pre-prod and the next release agree. `--env preprod` rolls the
twin back the same way.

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
node --experimental-strip-types --test backend/src/test_index.mjs
python3 tools/check_provenance.py data

# the frontend (Node 22)
npm --prefix frontend ci
npm --prefix frontend run test:config      # the Worker config as wrangler resolves it, live and pre-prod
npm --prefix frontend run build            # type-checks; static export in frontend/out
npm --prefix frontend run test:export
python3 backend/build_site.py --out dist --data-from <exported data dir> --db <D1 copy>
npm --prefix frontend run test:landing     # the /elections country list, then the built one in dist/
cp -R <exported data dir>/. data/           # the library tests read the exported results
npm --prefix frontend run test:lib
CHROME_PATH=<chrome binary> npm --prefix frontend run test:smoke   # serves dist/
CHROME_PATH=<chrome binary> npm --prefix frontend run test:sweep   # every state page and seat link of dist/, and the sweep's own tests
CHROME_PATH=<chrome binary> npm --prefix frontend run probe:gate -- https://preprod.akshayprabhakant.com   # no token: is the sweep's browser let through to the sign-in gate from here?

# the Worker with the real site-shell, in local workerd (no account), over dist/
SITE_THEMES_DIR=<site-themes checkout> npm --prefix frontend run test:shell
SITE_THEMES_DIR=<site-themes checkout> CHROME_PATH=<chrome binary> npm --prefix frontend run test:smoke
```

Changes reach `main` through pull requests.
