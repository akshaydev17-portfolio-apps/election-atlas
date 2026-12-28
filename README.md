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
shared pre-prod host, where a change is seen before it reaches the live site. One Cloudflare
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

The names are the live ones plus `-preprod`, and every workflow first runs `portfolio-app
check-env` (`akshaydev17-portfolio-apps/my-skills-package`), which refuses the config if the twin
could reach anything live: a route off the pre-prod host or on a path the live Worker does not
have, a public address, a cron, or the live database, bucket or site-shell. The workflows read
each environment's database and bucket names from the config (`backend/worker_config.py`) and
never write one in a step. `docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md` records the decisions, what
the tests show and what only the first real runs can.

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

## Workflows (GitHub Actions, environments `preprod` and `production`)

| workflow | trigger | does |
|---|---|---|
| `ci.yml` | pull request, push | gate tests, Worker tests, `check-env` over the Worker config and the config as wrangler resolves it for each environment, the deploy helpers' tests (the smoke check against a stand-in deployment, which files the site publishes, and what the workflows may do to each database), the full JSON → D1 → JSON round trip in a local SQLite, migration 0003 and every later one over a copy of the import as D1 held it before (India's export, byte for byte, before and after), India's card from that import against its pinned figures, the frontend (type-checked build, library tests, export contract, the country list built from that D1 and its tests, browser smoke over the assembled site), the Worker with `akshaydev17-portfolio-apps/site-themes` `main`'s site-shell in local `wrangler dev` (the contract, the pre-prod twin with the pre-prod site-shell, then the browser smoke again through it), and a dry-run bundle of both environments; the tests need no Cloudflare access, and a push to main that passes them calls `deploy.yml` below for `preprod` and, when that is green, for `production` |
| `r2-upload.yml` | manual, `environment` = `preprod` or `production` | uploads every manifest-listed PDF of the pinned commit to that environment's bucket, verifying sha256 before and after |
| `d1-import.yml` | manual, `environment` = `preprod` or `production`, `day` = 1 or 2 | writes that environment's database, and is the only workflow that writes the live one: prints the Time Travel bookmark to restore to, applies outstanding migrations (the tool's `migrate` step; for `preprod`, on a fresh copy of the live database when one is pending), then imports one day (1: assembly, cabinets, by-elections; 2: Lok Sabha), printing D1's rows written, and has D1 check its own foreign keys. With every document already in D1 it applies the migrations and imports nothing. `preprod` runs from main only, and what it imports is lost at the next pre-prod deploy |
| `deploy.yml` | manual (`environment` = `preprod` or `production`), and automatically after a passing push to main, for `preprod` and then `production` | for `preprod` only, first replaces `election-atlas-preprod` with a copy of the live database (the tool's `seed` step), then applies the migrations that copy does not have (`migrate`). Then, for either: exports the environment's database, diffs it against the committed JSON, builds the frontend, derives the country list from that database, runs the gate, deploys the Worker with the commit as its version tag, has Cloudflare confirm the Worker runs that commit, runs the smoke check at the deployment's address (`backend/smoke.py`: the pages, the old address's redirect, the country list, that the right site-shell composed every page, one bill PDF from R2 byte for byte), and prints the rows it read from the environment's database in D1's own numbers (`backend/d1/rows_read.py`; the copy's read of the live database is not in them). It reads the live database and never writes it. `preprod` runs from main only, and refuses to start without the Access service token its smoke check needs |

Both manual inputs default to `preprod`. The jobs of `d1-import.yml` and `r2-upload.yml` run in
the GitHub environment `production` whichever target they write: it holds the same deploy token,
and only `deploy.yml`'s job may run in `preprod` (the tool's release gate reads that
environment's deployment records).

A migration reaches the live D1 through `d1-import.yml` with `production`, after the merge that
carries it. The order is:

1. Merge. The pre-prod job rehearses the migration on a copy of the live database.
2. When that job is green, run `d1-import.yml` from main with `production`.
3. Re-run the live deploy job if it failed for want of the migration.

A data bump that also needs a migration goes in as two merges, the migration first. Nothing
enforces this order: a `production` import run from the branch applies its migration to the live
database unrehearsed.

Re-run a failed or cancelled deploy only if no newer merge has deployed since. The newer deploy
already contains its commit, and a re-run would put the older commit back over it.

The live deploy does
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

# the Worker with the real site-shell, in local workerd (no account), over dist/
SITE_THEMES_DIR=<site-themes checkout> npm --prefix frontend run test:shell
SITE_THEMES_DIR=<site-themes checkout> CHROME_PATH=<chrome binary> npm --prefix frontend run test:smoke
```

Changes reach `main` through pull requests.
