# 2. A merge deploys to pre-prod only; a release promotes the commit to the live site

Status: Accepted
Date: 2026-12-29

## Context

ADR 0001 put the atlas on the shared pre-prod host and left one thing as it was: a merge still
reached the live site, after its pre-prod job. That was step 3 of the rollout. This is step 4,
from the design the owner approved on 2026-12-28:

- a merge deploys to pre-prod only;
- a release promotes the exact commit pre-prod is running to the live site;
- a release is run only on the owner's explicit word for that release, given once the gate is
  green and, for a change a visitor can see, after the change has been looked at on pre-prod.
  (Corrected on 2026-12-29. This line first read "releases are cut when the gate is green and,
  for a change a visitor can see, after the change has been looked at on pre-prod; the owner can
  stop any release", which let a release go ahead with no word from the owner. The owner's rule
  since 2026-12-29: a release to the live site runs only on the owner's explicit word for that
  release, and a broken live release is rolled back at once and reported after.)

Four facts shape the change:

- The `portfolio-app` tool has the gate, as the action `release-gate`. It passes only when
  all three hold, each read at that moment: the commit is on the default branch; GitHub's newest
  `preprod` deployment record for that commit ended in success; Cloudflare says every pre-prod
  Worker of the app is running that commit. It needs `deployments: read` on the job's token.
- `site-themes` did this first (its ADR 0001). There the gate is a step of the job that deploys,
  not a job in front of it, so nothing that calls the deploy workflow reaches the live Worker
  around it.
- The live database has one writer, "Import into D1" run by hand with `production`, which also
  applies migrations. ADR 0001 recorded that nothing stopped that run from applying a migration
  pre-prod had never seen, and left the gate for it to this step.
- On the first real merge (CI run 52370744122, 2026-12-28) the pre-prod job failed once. The
  provenance gate over what the deployment serves started 5 seconds after `wrangler deploy`
  returned and got `404` for 2 of 274 files, `data/availability.json` and
  `data/cabinet/union/2024-sworn-in.json`. The first was its first request and the second was
  among its first 57 (the list is sorted, and the cabinet files follow that one). The smoke
  check had been answered `200` for the first of them within the five seconds before, and every
  other request of the gate's, over the next minute, was answered. The re-run deployed again
  five minutes later, started the same check 4 seconds after that deploy, and was answered for
  all 274. Why the two requests got `404` is not established. It was the twin's first deploy, so
  its two routes were seconds old, and the second deploy, onto routes minutes old, did not
  repeat it; that points at the new routes, on one observation. Whether a later deploy can do
  the same for a new file is not shown.

## Decision

1. **A merge deploys to pre-prod and nowhere else.** `ci.yml` calls `deploy.yml` once, with
   `preprod` and the merge commit. The job that deployed the live site after it is gone.

2. **`release.yml` is the only way to the live Worker.** It is started by hand with `sha`, a
   required input with no default, and has one job, which calls `deploy.yml` with `production`
   and that commit. It has no step of its own.

3. **`deploy.yml` takes the commit and holds the gate.**
   - A `sha` input, required of a caller. The job checks out that commit, tags the Worker
     version with it and asks Cloudflare to read it back. A manual run has no `sha` and deploys
     the commit it was started on.
   - The Guard, the first step, refuses a run that is not on `main`, a `sha` that is not 40
     hexadecimal characters, and for pre-prod any commit but the run's own.
   - For `production`, `release-gate` runs directly after the Guard and the checkout of the
     commit, before any step that runs a file of that commit: the job holds the live deploy
     token, so a commit the gate would refuse must not get to run anything. Its condition reads
     the workflow's input, which no step can change. The action needs only the checkout and the
     Node, `git` and `gh` the runner image comes with; if one were missing the step would fail
     and the release with it.
   - A manual run offers `preprod` only. ADR 0001 kept a manual `production` run "that does not
     wait for pre-prod"; that way around pre-prod is closed.

4. **A release reads the live database and never writes it.** It does not migrate and does not
   import. Migrations still reach the live database through the import, as ADR 0001 decided.

5. **A `production` import that would apply a migration must pass the same gate first.** The
   run lists the migrations the live database has (`SELECT name FROM d1_migrations`, a read),
   and `backend/d1/pending_migrations.py` compares the list with the commit's migration files.
   If one is pending, `release-gate` is asked about the commit the run is on, before the first
   step that writes. A pre-prod deploy replaces the twin with a copy of the live database and
   applies the pending migrations to the copy before it builds, so "GitHub's newest `preprod`
   deployment of this commit succeeded and pre-prod is running it" means the migration has run
   on a copy of the live data and the site built from the result was deployed and checked. The
   gate is asked unless the run positively found none pending; if the list cannot be read the
   run stops before the gate.

   With none pending the gate is not asked. That is deliberate: every pre-prod deploy copies
   the live database, so pre-prod can only show documents the live database already has, and
   the pre-prod job of a merge that bumps the data is red until the import has run. A gate that
   asked for a green pre-prod job would refuse the import that makes it green.
   (Corrected on 2026-12-29. This first said a data bump "is imported from its branch before
   the merge". An import starts from `main` only: its job runs in the GitHub environment
   `production`, both GitHub environments take jobs from `main` alone, and the import's Guard
   now refuses any other ref itself. A data bump is merged, then imported from `main`, then its
   pre-prod job is run again.)

6. **The hosted provenance check waits for a file that is not served yet.**
   `tools/check_provenance.py --remote` asks again for a file answered `404`, every 10 seconds,
   for up to 180 seconds after its first pass over every file. That bound is fixed in the script;
   no option changes it. A file still `404` then is a
   violation, as before, and its line says how often and how long it was asked. A file that
   answers late is stored and checked like every other, a late page's code is fetched and
   checked too, and each late file is named in the output. Any other answer than `200` (a
   redirect to the sign-in page, `403`, `5xx`, no answer) is a violation at once, as before.
   Both environments run the same step, so both get it.

### Which job touches which database

This replaces the table in ADR 0001. Local SQLite files in CI are left out.

| workflow, trigger | job | `election-atlas` (live) | `election-atlas-preprod` |
|---|---|---|---|
| `ci.yml`, pull request or push | `test` | not touched | not touched |
| `ci.yml`, push to main | `deploy-preprod` | read on every run (`seed`'s export; a second one by `migrate` when a migration is pending) | replaced on every run by `seed`; written by `migrate` when a migration is pending; then read |
| `deploy.yml`, manual (pre-prod only) | `deploy` | as `deploy-preprod` | as `deploy-preprod` |
| `release.yml`, manual | `production` | read | not touched |
| `d1-import.yml`, manual, `preprod` | `import` | read, only when a migration is pending | written (`migrate`, then the day's import) |
| `d1-import.yml`, manual, `production` | `import` | read (the migrations list), then **written** (`migrate`, then the day's import); when a migration is pending, only after the release gate | not touched |
| `r2-upload.yml`, manual | `upload` | not touched | not touched |

The live Worker has one deployer, `release.yml`. The live database still has one writer.

### What is enforced, and what stays a documented order

Enforced, by a step that fails the run:

- A merge cannot deploy the live Worker: no workflow a push or a pull request starts calls the
  deploy for `production`.
- A release deploys only a commit that is on `main`, whose newest pre-prod deployment
  succeeded, and that pre-prod is running at that moment. So a commit pre-prod is not running is
  refused, and so is a re-run of an old release once pre-prod has moved on.
- A migration reaches the live database only from such a commit (decision 5).

A documented order, which nothing enforces:

- That the owner gave the word for this release, and that a visible change was looked at on
  pre-prod before it.
- That a data bump's `production` import runs from `main` after the merge, and that the merge's
  failed pre-prod job is run again after it. Between the merge and the import no site runs the
  bump's commit: its pre-prod job fails with nothing uploaded, pre-prod and the live site serve
  the commits they had with the data files those were built with, and the gate refuses a
  release of the bump's commit or a later one. Between that
  import and the bump's release the live database holds documents the older pin does not list,
  so a pre-prod deploy or a release of any commit with the older pin fails at the export's diff,
  with nothing uploaded. (Corrected on 2026-12-29; see decision 5.)
- That a data bump which needs a migration goes in as two merges, the migration first.
- That the import comes before the release of a commit that carries a migration. Released
  first, the run fails with nothing uploaded when the build reads what the migration adds; a
  migration the build does not read would not stop it.
- That a failed or cancelled pre-prod deploy of an older merge is not re-run once a newer merge
  has deployed. A re-run puts the older commit back on pre-prod, and the gate then accepts that
  commit for release.

## Consequences

- Merging is no longer releasing. `main` is what pre-prod runs; what is live is the last
  released commit, which Cloudflare holds as the version's tag (`portfolio-app status --env
  production`).
- A red pre-prod job blocks every release until it is fixed or reverted. That now includes a
  fault only pre-prod can have (the service token refused, the twin's bucket empty, a runner
  unable to reach the gated host): there is no way to the live Worker that does not ask the
  gate.
- A live deploy with data files pending is no longer offered. `pending_ok` stays on the manual
  pre-prod run; the release always passes `false`. It existed for the first two-day import, and
  the live database holds every document now. A commit that pre-prod only passes with files
  pending cannot be released until the import has run.
- The workflow file a release runs is `main`'s; the code it builds is the released commit's.
  For the commit pre-prod has just deployed these are the same commit or close to it. A release
  of an older commit runs today's steps over that commit's scripts.
- GitHub's deployment record for a release names the commit the run was started on, `main`'s
  head, not the `sha` it released. The tag on the Worker version is the record of what is live.
- The gate does not put commits in order. If pre-prod is rolled back, or an older pre-prod job
  is re-run, the older commit passes all three rules and can be released over a newer one.
- The gate is in the workflow file, and a manual run started on a branch uses that branch's
  workflow files. The Guard in the file as merged refuses any ref but `main`; a branch that
  changes the file can remove the Guard and the gate, and the `production` environment hands
  its secrets to it. Neither GitHub environment has a branch rule (read on 2026-12-29:
  `deployment_branch_policy` null, no protection rules). Adding one is a change to GitHub
  settings and is not part of this change; the design calls it a welcome second lock.
- A merge now reads the live database once (the copy), not twice. A release reads it once, as
  a live deploy did.
- The smoke check, which runs just before the provenance gate, makes some twenty requests in
  the same seconds after a deploy and waits only for the atlas root. It is exposed to the same
  early `404` and was not changed here; in the run above it happened to be answered. If it
  fails that way, the job goes red and is run again: for pre-prod by re-running the job, for a
  release by a second release, since the new version is live by then.
- A wait cannot tell which version answered a `200`. While a deployment is still going out, a
  file that existed before may be answered by the previous version, which passed the same gate
  when it was deployed. That was so before this change.
- **What this changes on the live site.** Merging it changes nothing there: after this merge no
  job a merge starts deploys the live Worker. The first release afterwards changes three files
  the site already serves as text and that no page links to, `tools/README.md`,
  `tools/check_provenance.py` and `tools/test_check_provenance.py`, because `backend/build_site.py` publishes tracked files
  under `tools/`. No page, page chunk, data file or line of Worker code changes: nothing under
  `frontend/`, `backend/src/`, `data/`, `countries/` or `harvest/` is touched, and every other
  changed file is one the site does not publish (`.github/`, `backend/`, `docs/`, `README.md`).
  This is established from the list of changed files and the publishing rule, not by building
  both commits and comparing them.

## Where this differs from the design report, and why

| the report | this change | why |
|---|---|---|
| 5.4: `release.yml`'s `sha` defaults to the commit pre-prod is running | `sha` is required and has no default | A workflow input cannot default to something read from Cloudflare. `site-themes` falls back to the commit the run is on; here the releaser names the commit, so a release never means "whatever `main` is now". |
| 5.4: the gate is the Guard's rule for `production` | a step of the deploy job, right after the Guard and the checkout of the commit | The tool's action reads the Worker names from the checkout. The effect is the same: no file of the commit is run, and nothing is built or deployed, before it. |
| 5.4, 7.4: the release migrates the live database, by the same step as pre-prod | the release never writes D1; the import does, behind the gate | ADR 0001: the live database has one writer, run by hand. This step keeps that and gates it. |
| 5.4: a content workflow refuses `production` unless the same workflow succeeded at the same commit with `preprod` | the import asks the release gate, and only when a migration is pending; the upload is unchanged | The tool has no check for a content run, and here a pre-prod import proves little: the next pre-prod deploy replaces the twin. What must not reach the live database unrehearsed is a migration, and a green pre-prod deploy is its rehearsal. |
| 5.4: `check-access` on the live paths before a live deploy | not built | The atlas is public: there is no sign-in layout to check (ADR 0001). |
| 6.5, 14.1: the rollback command is rehearsed once on pre-prod | documented in the README, not run yet | It changes Cloudflare, and it needs two tagged versions on pre-prod. The supervisor runs it once on pre-prod straight after this change merges, when pre-prod holds two (`a379796` and this change's merge commit), then rolls pre-prod forward again and records the result. It does not wait for the first release. |
| 6.4: a release is "migrate → Worker → frontend" | import (if a migration is pending), then release | As the third row. |

## What the tests show, and what only real runs can show

Writing this change deployed nothing, dispatched no workflow and wrote no database.

**Shown by tests that run in CI:**

- `backend/test_workflows.py`, over the workflow files as parsed, and by running the steps that
  decide as bash:
  - every call of the deploy workflow is `ci.yml`'s for `preprod` or `release.yml`'s for
    `production`; nothing a push, a pull request or a schedule starts calls it for anything but
    `preprod`; a manual run of the deploy offers `preprod` only;
  - the release has one required input and passes exactly it;
  - the deploy's Guard, run with a runner's variables: refuses any ref but `main`, a sha that is
    short, upper-case, empty, a branch name or two shas, and for pre-prod any commit but the
    run's;
  - the gate is in the deploy job, conditional on `production` alone, not allowed to fail,
    asked about the commit being deployed, and after nothing but the Guard and the
    checkout of that commit, so before every step that runs a file of it; no other step is
    conditional on `production`;
  - the one checkout, the Worker's tag and `verify-deploy` all take the commit given;
  - the import's deciding step, run over made-up lists: `pending=false` only when the list
    names every migration file of the repository, `pending=true` otherwise, and a failure with
    no output when the list is missing, empty, an error or a failed statement;
  - the import's gate is asked unless that output is `false`, sits before the two steps that
    write, and the table and directory the question names are the Worker config's;
  - every job that asks the gate may read deployment records, each caller grants the same, and
    no job has more than read access.

  73 ways of breaking these rules were tried on copies of the files (a live job put back in
  `ci.yml`, the gate removed, moved, made conditional or allowed to fail, the commit swapped for
  the run's, a Guard check removed, an unreadable list read as "none pending", and so on). Each
  failed at least one test. That was before the gate was moved ahead of every step that runs a
  file of the commit; six ways of undoing the move (the gate back in its old place, after the
  names step, behind another step, conditional on `env`, allowed to fail, removed) were tried
  after it, and each failed a test. It cannot evaluate a GitHub expression (`if:`, `${{ … }}`): those
  are compared as written.
- `backend/d1/test_pending_migrations.py`: the comparison itself, and ten kinds of unreadable
  answer, each an error with nothing printed.
- `tools/test_check_provenance.py`, against a local server that answers `404` for a path's first
  requests: a late file is asked again until it answers, and only that file; a file that never
  answers is a violation after exactly 180 seconds of waits; the wait is shared by all missing
  files; a late file that says "synthetic" still fails, and so does a late page's code; `403`,
  `500` and `503` are violations at once. The waits use the test's own clock and are not slept.
  11 ways of breaking the wait were tried on a copy, before the wait was made a fixed bound and
  these tests were changed to match, and not again since (asking again after any error, never asking
  again, letting a file still `404` through, not storing a late file, a wait that never ends);
  each failed a test, three of them only by the tests waiting in real time until stopped.
- The pull request's own CI run loads `ci.yml`, so it shows GitHub accepts the file, the call
  and the permissions each caller grants.

**Shown once, by hand, on 2026-12-29 (read-only):**

- `actionlint` 1.7.12 with `shellcheck` passes all five workflow files, including the inputs
  each caller passes to the deploy workflow. It is not a CI step.
- GitHub holds two `preprod` deployment records for the last merge (`a379796`), both with the
  merge commit as their sha: the records the gate's second rule reads exist in the shape it
  reads them in.
- The log of run 52370744122 shows `wrangler d1 execute --remote --json` at the workflows'
  wrangler version answering one statement as a list of one object with `results` and
  `"success": true`, which is what `pending_migrations.py` requires.
- The old tests, which ran the script as a subprocess, took 364 seconds against the local
  server: two files that are never served, 180 seconds each. Those two now run the command in
  the test's own process, on the test's own clock.

**Only real runs can show:**

- the four things the design asks of this step: (a) a merge changes pre-prod only and the live
  Worker's version stays what it was, which the merge of this change is the first chance to
  see; (b) a release of a commit pre-prod is not running is refused; (c) a release ends with
  the same commit tag on `election-atlas` and `election-atlas-preprod`; (d) the rollback
  command, run once on pre-prod, which is done straight after this change merges and does not
  wait for the first release;
- that `release-gate` works in this repository's jobs: that the job's token reads the
  deployment records, and that the deploy token reads the version of the pre-prod Worker (the
  second is likely: `verify-deploy` reads the same thing with the same token on every deploy);
- that a release run started on `main` may check out and build an older commit;
- the import's gate, at the first migration after this change: that the live database's
  migrations table is `d1_migrations` and lists file names (taken from wrangler's default and
  from the tool, which reads the same table and reported "all 3 migration(s) are applied" on
  the twin), and that the gate then passes from `main` once pre-prod runs the commit and
  refuses before that (a run from a branch never reaches the gate: corrected on 2026-12-29,
  see decision 5);
- whether 180 seconds is long enough: the cause of the early `404` is not established, so
  nothing here shows that it is. The one
  observation is that no request after the gate's first 57 got one.

## Alternatives considered

- **The gate as a job of `release.yml`, in front of the call.** Then `deploy.yml` could still be
  called, or run by hand, for `production` without it. In the deploy job it cannot be walked
  around.
- **Keeping the manual `production` run of `deploy.yml`, gated.** Two commands that move the
  live site, one of them deploying whatever commit it is started on.
- **Asking the gate on every `production` import.** A data bump is merged first, which leaves
  pre-prod red until the import has run, and the gate reads that red. It would need a manual
  pre-prod deploy with `pending_ok` in between, for no added safety: an import writes validated
  documents and no schema. (Corrected on 2026-12-29: this first had the bump imported from its
  branch before the merge; see decision 5.)
- **`migrate` for `production` in the release.** A release would then write the live database.
  ADR 0001 keeps that to one workflow run by hand; the gate on that run gives the rehearsal
  without moving the write.
- **A fixed pause before the hosted checks.** It delays every deploy and still guesses. Asking
  again only for what was missing costs nothing when everything answers.
- **Asking again after any failed request.** A redirect to the sign-in page or a `403` will not
  change by waiting, and the one thing seen was a `404`.
- **A rollback workflow.** The tool has the action; a job with `environment: production` could
  run it. Not built: the design names one pull request for this step, and the command runs from
  the owner's machine today.
