# 1. The atlas gets a pre-prod twin on the shared pre-prod host; a merge deploys there first, then to the live site

Status: Accepted. Decision 6, the manual `production` run of `deploy.yml`, and the table "Which
job touches which database" are superseded by [ADR 0002](0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md)
(2026-12-29): a merge now deploys to pre-prod only, and a release promotes the commit. The tool's
actions are no longer taken at the moving tag `v1`: [ADR 0003](0003-the-tools-actions-are-pinned-to-one-exact-version.md)
(2026-12-29) pins them to one exact version. Everything here about `d1-import.yml` (its
`environment` input in decision 7, the import of a data bump by hand before its merge, a
migration reaching the live database by hand) is superseded by
[ADR 0006](0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md)
(2026-12-30): that workflow is gone, a pre-prod deploy imports into the twin, and only a release
writes the live database. That `seed` copies the live database "on every run" (decision 5), and
what follows from it below (the copy's cost on every merge, two copies whenever a migration is
pending, "Every pre-prod deploy replaces it"), is superseded by
[ADR 0008](0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md)
(2026-12-30): a pre-prod deploy copies only when it has to, and not at all once the account's
rows written are near what its plan includes.
Date: 2026-12-28

## Context

Every app on `akshayprabhakant.com` deployed to the live site straight from `main`, with no
hosted place to look at a change first. The owner approved one pre-prod pattern for all of them
on 2026-12-28:

- one hostname, `preprod.akshayprabhakant.com`, with the same paths as the live site;
- one Cloudflare Access app covering that whole hostname ("preprod (all apps)", owner-only), so
  nothing deployed there is public, and one service token, "preprod-checks", for automated
  checks;
- each app's pre-prod Worker, database and bucket are the live names plus `-preprod`;
- the shared parts (the names, the config check, the access check, the migration step) live in
  the `portfolio-app` tool in `akshaydev17-portfolio-apps/my-skills-package` and reach a workflow
  as actions. They were taken at the moving tag `v1` when this was written; ADR 0003
  replaced that with one exact version.

`site-themes` went first (its ADR 0001): the Worker `site-shell-preprod` holds the pre-prod
hostname as a Custom Domain and composes every app's pre-prod pages, with a PRE-PROD ribbon.
The atlas is the first app to join it. It is also the first with data: a D1 database
(`election-atlas`) and an R2 bucket (`election-atlas-docs`), so this record also settles which
job may touch which database.

This is step 3 of the rollout. Step 4, a later change, makes a merge deploy to pre-prod only
and a release promote the commit to the live site. Until then a merge still reaches the live
site, as it did.

Three facts shape the change:

- Wrangler copies `routes`, `workers_dev`, `preview_urls` and `triggers` from the top level into
  an environment that does not state them, and copies no binding.
- The live Worker's two routes, `akshayprabhakant.com/elections*` and
  `akshayprabhakant.com/work/election-atlas*`, are attached outside the config, which states no
  route.
- Given a database name its config does not hold, `wrangler d1` looks the name up in the
  account (read in wrangler 4.152.0, `getDatabaseByNameOrBinding`). So a step that names the
  live database while `--env preprod` is selected would run against the live database.

## Decision

1. **The twin is `env.preprod` of `backend/wrangler.jsonc`**, deployed with
   `wrangler deploy --env preprod` as the Worker `election-atlas-preprod`. It states everything
   wrangler would otherwise copy or leave out:
   - `routes`: `preprod.akshayprabhakant.com/elections*` and
     `preprod.akshayprabhakant.com/work/election-atlas*`, in zone `akshayprabhakant.com`. These
     are the live Worker's two paths on the pre-prod host, and nothing else. The second is the
     atlas's old address, which the live Worker redirects; pre-prod mirrors it so the redirect
     is checked there too.
   - `workers_dev: false`, `preview_urls: false`, `triggers.crons: []`: no public address and no
     schedule.
   - `SHELL` → `site-shell-preprod`, `DOCS` → `election-atlas-docs-preprod`, `DB` →
     `election-atlas-preprod`.

   The top level, the live Worker, is unchanged.

2. **How the routes attach.** The pre-prod hostname is a Custom Domain on `site-shell-preprod`.
   The atlas adds two zone routes on that hostname and no Custom Domain. Cloudflare's Routes
   page (dated 2026-10-18, read 2026-12-28) says: "Routes can `fetch()` Custom Domains and take
   precedence if configured on the same hostname." Its Custom Domains page (dated 2026-12-22)
   says the same from the other side: "Any Workers running on routes before your Custom Domain
   can optionally call the Worker registered on your Custom Domain" with `fetch(request)`. So a
   request for `/elections…` or `/work/election-atlas…` on the pre-prod host reaches the twin,
   and every other path stays with `site-shell-preprod`. The patterns end in a bare `*`, like
   the live ones, so they also catch lookalike paths such as `/electionsfoo`; the Worker passes
   those on with `fetch(request)`, which on this host lands on `site-shell-preprod`, and that
   Worker answers any path it does not own with `404`. No site-wide route is added and no other
   app's route is touched. `check-env` enforces this from the file (rule C2): it refuses a
   pre-prod route off the pre-prod host, on a path the live Worker does not have, a missing
   live path, and a Custom Domain.

3. **`portfolio-app check-env` replaces `backend/check_no_routes.py`.** It runs in CI and first
   in every workflow that reaches Cloudflare, given the two live prefixes (`path: /elections`,
   `/work/election-atlas`). Given them it also refuses a config that states top-level routes,
   which is what the deleted script did.

4. **The workflows never name a database or a bucket.** `backend/worker_config.py <environment>`
   reads the database name, the bucket name and the wrangler `--env` flag for one environment
   from the config, and each workflow puts them in the job's environment before any Cloudflare
   step. Every `wrangler d1` command is written
   `"$D1_DATABASE" $WRANGLER_ENV`. The name and the environment therefore always come from the
   same block of the same file, which `check-env` has already checked.

5. **`deploy.yml` takes an `environment`** (`preprod` or `production`) and its job runs in the
   GitHub environment of that name. The steps are the same for both, with three more for
   pre-prod, before anything is built:
   - `check-access`: one Access app must guard the whole pre-prod hostname with a sign-in
     policy and no Bypass;
   - `seed`: replaces `election-atlas-preprod` with a copy of the live database, on every
     run. The action has no environment input; it can write only the twin;
   - `migrate`, with `env: preprod` written out: applies the migrations the copy does not have,
     copying the live database once more first when one is pending.

   The job's first step refuses to start pre-prod without the service token's two secrets, so a
   pre-prod job cannot end green without having checked the pages it deployed.

   Both environments then deploy with the commit as the version's tag, have `verify-deploy`
   confirm with Cloudflare that the Worker runs that commit, and run the smoke check.

6. **A merge deploys to pre-prod, then to the live site.** `ci.yml` calls `deploy.yml` for
   `preprod` after the tests pass on a push to main, and for `production` only when that job is
   green.

7. **`d1-import.yml` and `r2-upload.yml` take an `environment` input**, defaulting to
   `preprod`, which selects the database or bucket. `d1-import.yml` uses the tool's `migrate`
   in place of its own `migrations apply`.

8. **The smoke check is `backend/smoke.py <base URL>`**, one script for both environments. It
   follows no redirect, and it checks: the four pages and three data files; the old address's
   `308` and the country list's; that the list offers India; that site-shell composed all five
   pages, and with `--shell preprod|live` that the right one did (the PRE-PROD ribbon is there,
   or is not); the theme picker's script; and one bill PDF from R2, byte for byte against the
   manifest's sha256. Before this change the deploy checked pages on `workers.dev` only and no
   PDF.

### Which job touches which database

Local SQLite files in CI are left out; they are not D1.

| workflow, trigger | job | `election-atlas` (live) | `election-atlas-preprod` |
|---|---|---|---|
| `ci.yml`, pull request or push | `test` | not touched | not touched |
| `ci.yml`, push to main | `deploy-preprod` | read on every run (`seed`'s export; a second one by `migrate` when a migration is pending) | replaced on every run by `seed`; written by `migrate` when a migration is pending; then read |
| `ci.yml`, push to main | `deploy-production` | read | not touched |
| `deploy.yml`, manual, `preprod` | `deploy` | as `deploy-preprod` | as `deploy-preprod` |
| `deploy.yml`, manual, `production` | `deploy` | read | not touched |
| `d1-import.yml`, manual, `preprod` | `import` | read, only when a migration is pending | written (`migrate`, then the day's import) |
| `d1-import.yml`, manual, `production` | `import` | **written** (`migrate`, then the day's import) | not touched |
| `r2-upload.yml`, manual | `upload` | not touched | not touched |

The live database has one writer, `d1-import.yml` run by hand with `production`, as before this
change. Nothing a merge starts writes it. A deploy's own `wrangler d1` commands are `info`,
`export` and one `execute` with a `SELECT`.

### Secrets and variables

The workflows read four secrets and no variable.

| secret | GitHub environment | read by |
|---|---|---|
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | `preprod` and `production` (the same narrow deploy token) | every Cloudflare step: wrangler, `check-access`, `seed`, `migrate`, `verify-deploy` |
| `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET` | `preprod` only (the service token "preprod-checks") | `deploy.yml`'s pre-prod job only |

The service token is used in three steps of the pre-prod deploy: the Guard step, which refuses
to go on without both values; the smoke check; and the provenance gate over what the deployment
serves. The last two send it as `CF-Access-Client-Id` and `CF-Access-Client-Secret`, to the
pre-prod host only, and never to the sign-in host a refused request is redirected to. Each
expression is empty unless the input is `preprod`, so the production job, whose smoke check
asks `workers.dev` and the live site, holds no token. `portfolio-app bootstrap --env preprod --apply` creates the
`preprod` environment and sets all four.

### The Worker's own identity check

There is none. `backend/src/index.js` reads no Access token, no `Cf-Access-Jwt-Assertion` and no
email header; every atlas page is public on the live site. A request that passes the gate with
the service token is served exactly like a signed-in owner's. Whether an app that does check
identity accepts a service token (it has no email) is a question for the first app that has
such a check, not this one.

## Consequences

- A red pre-prod job stops that merge reaching the live site. That is the point, but it also
  means a pre-prod-only fault does: the service token refused, the twin's bucket empty, GitHub's
  runner unable to reach the gated host. A manual run of `deploy.yml` with `production` remains,
  and it does not wait for pre-prod.
- Pre-prod deploys and pre-prod imports share one concurrency group, in which GitHub runs one run
  at a time and keeps only one more pending, so a newer pending run can cancel a merge's pending
  pre-prod deploy (and with it that merge's live deploy) or a pending import; the cancelled run
  shows as cancelled. A cancelled import is simply run again.
- Re-run a cancelled or failed deploy only if no newer merge has deployed since. The newer deploy
  already contains its commit, and a re-run would put the older commit back over it, on pre-prod
  and then on the live site. No step refuses that.
- The twin's database, its bucket and the GitHub environment `preprod` were created by
  `portfolio-app bootstrap --env preprod --apply`, run on the owner's side from the first commit
  of this change, and the database's id is committed in `env.preprod`. With the tool's
  placeholder there instead, `check-env` refuses the config (rule C5) and so does CI.
- The first pre-prod deploy needs the bill PDFs in `election-atlas-docs-preprod` first: run
  `r2-upload.yml` with `preprod`, from main.
  (Corrected on 2026-12-29. This line first read "run `r2-upload.yml` with `preprod`, which is
  allowed from this change's branch before it merges". An `r2-upload.yml` run, for either bucket,
  starts from main only, because both GitHub environments, `preprod` and `production`, take jobs
  from main only.)
  Otherwise the merge's pre-prod job is red at the PDF check and the live deploy of that merge
  waits until the upload has run and the job is run again. The twin's database needs no such
  step: every pre-prod deploy copies the live database into it.
- Pre-prod's data is the live data as of the last pre-prod deploy. An import into the live
  database reaches pre-prod at the next one.
- The pre-prod database is disposable. Every pre-prod deploy replaces it, so an import made only
  into pre-prod is lost at the next one.
- A merge that bumps `backend/atlas-source.json` and carries no migration still needs one import,
  by hand, before the merge: `d1-import.yml` with `production`, from the branch. The merge's pre-prod job then copies
  the live database into the twin and passes, and the live deploy follows. The twin's database
  needs no step of its own.
- The copy has a cost on every pre-prod deploy, so on every merge:
  - Live database: one more export, about 106,000 rows read (estimated from one measurement: the
    last live deploy, CI run 52298920201 on 2026-12-28, reported 106,565 rows read in all for one
    export plus its 13,821-row gate query; the import holds 106,431 rows in 15 tables). A merge
    therefore reads the live database about twice what it did: once for the copy, once for the
    live deploy.
  - Twin: a full rewrite, about 121,000 rows written (estimated, not measured: CI's own estimate
    for the two import days, 62,044 + 59,040, rows x (1 + secondary indexes)). It is then read
    once for its own export.
  - When a migration is pending the database is copied twice in one run, about 242,000 rows
    written (the same estimate, doubled), on every pre-prod deploy until the live database has
    the migration. At `v1.0.0` the tool's `migrate`, for pre-prod, always copies the live database
    first when a migration is pending (`migrateConfig` in
    `packages/portfolio-app/skills/portfolio-app/scripts/lib/data.mjs`), and the action has no
    input to turn that off, so it cannot reuse the copy `seed` just made. Both steps stay.
- What that costs, from
  [Cloudflare's D1 pricing page](https://developers.cloudflare.com/d1/platform/pricing/) (dated
  2026-10-30, read 2026-12-28):
  - Workers Paid includes the first 25 billion rows read and the first 50 million rows written a
    month, then charges $0.001 per million rows read and $1.00 per million rows written. It
    lists no daily limit. An index adds a written row when a write includes the indexed column.
  - At the estimated 121,000 rows written per copy, 30 merges a month write about 3.6 million
    rows, 7% of the 50 million included; 100 merges write about 12.1 million, 24%. The included
    rows cover about 410 copies a month; beyond that a copy costs about $0.12. The last five
    merges to main took about a month.
  - The page does not say whether an export counts as rows read. The one measurement is the live
    deploy above: D1's own analytics showed about 106,000 rows read for one export plus its gate
    query.
- The account behaves as Workers Paid, but the plan name is not confirmed. This was checked on the
  owner's side, not by this change: on 2026-12-28 the restore-point (Time Travel) check for the
  live database accepted timestamps 29 and 31 days back and refused 38 days, and Cloudflare
  documents 7 days on Workers Free and 30 days on Workers Paid; an earlier read found 7 cron
  triggers and container apps on the account. On Workers Paid the limit of 100,000 rows written a
  day does not apply. The plan name itself was not readable with the deploy token, and the owner
  has been asked to confirm it.
- If that is ever wrong, merges stop at pre-prod. Workers Free allows 5 million rows read and
  100,000 rows written a day, and "When your account hits the daily read and/or write limits, you
  will not be able to run queries against D1". The pre-prod copy would fail on the daily write
  limit, the pre-prod job would go red, and the live deploy would be skipped for that merge. The
  live database would not be written. An import run by hand the same day could be refused too,
  because the limit is the account's; it resets at 00:00 UTC.
- This change alters nothing the live site serves except three files that were already served and
  that no page links to: `requirements.txt`, `tools/check_provenance.py` and
  `tools/test_check_provenance.py`. Established on the owner's side by building main (`036f760`)
  and this change's branch and comparing them: the Worker bundle was byte-identical, and so was
  every page, page chunk and data file. The comparison also found this record among the served
  files, because `backend/build_site.py` publishes every tracked file it is not told to leave
  out. `docs/` is now on that list, so it is kept off the site.
- A migration still reaches the live database by hand, through `d1-import.yml`. What is new is
  that a merge can rehearse it on a copy of the live data first, and that holds only in this
  order: merge; the pre-prod job rehearses the migration; run `d1-import.yml` from main with
  `production`; re-run the live job if it failed. A data bump that also needs a migration goes in
  as two merges, the migration first. Nothing enforces the order: a `production` import run from
  the branch applies its migration to the live database unrehearsed, and the merge then finds
  nothing pending. A gate for that belongs to step 4.
- The live deploy is now tagged with its commit and confirmed by Cloudflare, and checked for a
  bill PDF and the right site-shell. These are new ways for a live deploy to fail.
- The jobs of `d1-import.yml` and `r2-upload.yml` run in the GitHub environment `production`
  even when they write pre-prod. GitHub's deployments list for `production` therefore includes
  pre-prod content runs.
- `wrangler deploy` with no `--env` now prints a warning that the config has more than one
  environment. It deploys the top level, as before.

## Where this differs from the design report, and why

| the report | this change | why |
|---|---|---|
| 5.4: `migrate` runs in the deploy for both environments | pre-prod only | `migrate --env production` writes the live database. In step 3 a merge still deploys to the live site, so it would let a merge write the live database unattended. The live deploy stays read-only. |
| 5.4: `environment` on the job of each content workflow | an `environment` input; the job stays in `production` | The tool's rule: no job but the deploy's may run in `preprod`, because the release gate reads that environment's newest deployment record. The deploy token is the same in both. |
| 5.4: a content workflow refuses `production` unless `preprod` succeeded at the same commit | not built | It belongs with the release gate (step 4); the tool has no action for it yet. Both inputs default to `preprod`. |
| 5.4: a `refresh` input to re-copy the twin | not built | Every pre-prod deploy re-copies the twin with the tool's `seed` action, so there is nothing to ask for. |
| 14.1: a merge deploys to pre-prod and then to the live site | as written, and the live deploy now waits for a green pre-prod job | A pre-prod deploy that a live deploy ignores would not be a check. |
| the atlas's path is `/elections` | two prefixes, `/elections` and `/work/election-atlas` | The repo's live Worker has both routes; `check-env` requires pre-prod to have exactly the live paths. |
| `check-access` on the live paths before a live deploy | not built | Both live paths pass it today when run by hand (they are public, with no Access app). It becomes a step with the release workflow. |

## What the tests show, and what only the first real runs can show

Writing this change deployed nothing and wrote no database. The twins were created empty while
it was being written (see Consequences); nothing has been copied into them, migrated or
deployed.

**Shown by tests that run in CI:**

- `check-env` at `v1.0.0` accepts the config and refuses 18 variants of it, each with one thing
  wrong: a top-level route; pre-prod routes left out, on the live host, site-wide, on another
  app's path, as a Custom Domain, or missing the old address; `workers_dev`, `preview_urls` or
  `triggers` left out or on; the live database id, database name, bucket or site-shell; a
  missing binding; the placeholder id; an empty `env.preprod`. (Run by hand over copies; CI runs
  it on the real file.)
- `frontend/shell-contract/config.test.mjs`: wrangler's own config reader resolves `env.preprod`
  to the names, routes and bindings above, and the top level to what it was.
- `frontend/shell-contract/contract.test.mjs`: in local workerd, the twin from `--env preprod`
  bound to site-themes' real `site-shell-preprod` serves every page with the ribbon and nothing
  else changed, and answers the redirects; `backend/smoke.py --shell` agrees with each pair and
  refuses the other.
- `backend/test_smoke.py`: against stand-in servers, the smoke check passes a healthy
  deployment and fails on each fault it exists for; a signed-out gate fails at once with a
  message that names it; the service token goes to the base host only; no redirect is followed.
- `backend/test_workflows.py`: the rules in "Which job touches which database". It parses the
  workflow files into triggers, jobs, steps and each script's commands, and it runs the steps
  that decide (each Guard, the step that reads an environment's names, the step that picks the
  address to smoke-check) as bash with a runner's variables. 32 ways of breaking the rules were
  tried on copies; each failed a test. 12 more were tried when `seed` and the token's guard were
  added (the copy missing, in the production job, after `migrate` or after the export; a Guard
  that lets a missing token through; a hosted check made conditional), with the same result. It
  cannot evaluate a GitHub expression (`if:`,
  `${{ … }}`): those are compared as written.
- `backend/test_build_site.py`: of a repository's tracked files, the site publishes one under
  `tools/` and not one under `docs/`.
- `wrangler deploy --dry-run`, for both environments, bundles the Worker and lists the right
  bindings. Nothing is uploaded.

**Shown once, by hand, on 2026-12-28 (read-only):**

- `backend/smoke.py` against the live Worker's `workers.dev` address: every check passed,
  including a bill PDF from the live bucket.
- The same script against `https://preprod.akshayprabhakant.com` with no token: refused at once,
  naming the sign-in gate. `/elections/` and `/work/election-atlas/` there both answer `302` to
  the Access login, so the gate covers the atlas's paths before the atlas is there.
- `check-access --env preprod` passes: one app guards the whole host, sign-in policy, no Bypass,
  and a Service Auth policy admits one token.

**Only the first real runs can show:**

- that the deploy token may attach routes on the pre-prod host, and that they then run in front
  of `site-shell-preprod`'s Custom Domain as the documentation says;
- that a GitHub runner, with the service token, gets through the gate to the twin (the design's
  probe P3). Every probe so far left from a network in India;
- that the tool's `check-access`, `seed`, `migrate` and `verify-deploy` actions work in this
  repository's jobs, and that the `preprod` environment's secrets reach a job of a called
  workflow;
- what one copy really reads and writes, against the estimates above, and that D1 accepts it;
- that `seed`'s copy of the live database carries the migration history, so the copy is not
  migrated twice (probe P6), and that the 56 exported data files match from the twin;
- that `wrangler deploy --tag` and `verify-deploy` agree for this Worker, on both environments;
- that the committed id is the database named `election-atlas-preprod`: `seed` and `migrate` ask
  Cloudflare and refuse before any write if it is not;
- the first pre-prod import and upload.

## Alternatives considered

- **A second Worker config file for pre-prod.** Two files drift; `env.preprod` keeps the code,
  the assets and the compatibility date shared, and `check-env` reads environments.
- **Reaching the twin on `workers.dev` or a preview URL.** Those addresses are outside the
  sign-in app, so pre-prod would be public. `check-env` refuses them.
- **Writing the database names in the workflows, per environment.** One wrong line would pair
  `--env preprod` with the live name, and wrangler would follow the name.
- **`migrate` for production in the deploy.** See the table above: not while a merge deploys to
  the live site.
- **Letting the live deploy run beside the pre-prod one.** Faster, but pre-prod would then
  check nothing before the change is live.
- **Keeping `check_no_routes.py` beside `check-env`.** `check-env` with `path` refuses a
  top-level route too; two checks of one rule would disagree some day.
