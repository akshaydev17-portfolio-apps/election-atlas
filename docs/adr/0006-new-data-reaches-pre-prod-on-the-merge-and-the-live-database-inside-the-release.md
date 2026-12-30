# 6. New data reaches pre-prod on the merge and the live database inside the release

Status: Accepted. Supersedes the rule of
[ADR 0002](0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md) that a release
never writes the live database, for both data and schema: a release now writes the commit's new
documents and applies its pending migrations to the live database. Also supersedes, in
[ADR 0001](0001-pre-prod-twin-on-the-shared-pre-prod-host.md):
the `environment` input of `d1-import.yml` (decision 7), and the consequences that a data bump is
imported by hand before its merge and that a migration reaches the live database by hand. In
ADR 0002: decision 4 (that rule), decision 5 (the gate on a `production` import), the
table "Which job touches which database", and every "documented order" about the import.
[ADR 0007](0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md)
adds a fourth rule to the release gate, the release's version, and moves the tool to `v8.0.0`,
whose `migrate` no longer prints the rows per table that decision 5 names.
Superseded by
[ADR 0008](0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md)
(2026-12-30): "The copy on every pre-prod deploy is ADR 0001's decision and is not changed
here", and the consequence "Until a bump is released, every pre-prod deploy imports it again",
and, in the table "Which job can write which database", that `seed` runs on every pre-prod deploy.
A pre-prod deploy now copies only when it has to, a bump is imported into the twin once, and
the deploy no longer prints the rows-written readings the table under "Rows written" was read
from.
Date: 2026-12-30

## Context

The owner's rule for every app on the site, in the owner's words of 2026-12-29: "i guess the
preprod to prod wont be automatic, i.e. i will tell u because isnt that why preprod to prod
exists in the first place." A merge reaches pre-prod only; the live site changes only on the
owner's word for that release.

ADR 0002 applied that to the code and left the data outside it. The election data is in a D1
database that a separate workflow, started by hand, filled (`d1-import.yml`). The order it
documented for new data was: import into the live database from the change's branch, then merge.
That is backwards under the rule. New data is a feature like code: it was in the live database
before the change that lists it was merged, before anyone saw it on pre-prod, and without a
release.

It could also no longer be run. Both GitHub environments take jobs from `main` only (read from
GitHub on 2026-12-30: each has one branch rule, `main`; ADR 0002 recorded none on 2026-12-29),
and the import's job ran in `production`, so a run from a branch does not start. Run from `main`
after the merge instead, the order has a red job as a normal step: a pre-prod deploy copies the
live database, so between the merge and the import the copy lacks the new documents and the
deploy fails at a check that every data file the commit expects is there (for a document of the
pinned data, `build_site.py --complete-against`), and the release gate refuses that commit and
every later one until the import has run and the job is run again.

Four facts shape the change. Each was checked against `main` at `9c7b1a6`:

- **The Worker reads no database when it answers.** Nothing under `backend/src/` uses the `DB`
  binding. A deployed version serves the data files it was built with, so writing a database
  changes no page until a version built from it is deployed.
- **The import reads what the checkout lists**: the data of the commit `backend/atlas-source.json`
  pins, with `countries/IN/inputs/` of the checkout laid over it.
- **`backend/d1/ingest.py --skip-present` leaves out every document whose path the database
  holds**, with all its rows.
- **The comparison after the export is strict both ways for what the database holds**
  (`backend/d1/export.py --compare`): a document whose export differs from the commit's file, or
  that the commit does not list, fails the deploy before anything is built.

## Decision

1. **`deploy.yml` imports, in both environments, by one step.** After the migrations and before
   the export, the step "Import the documents this commit lists and the database lacks":
   - asks the database for the paths of the documents it holds (one `SELECT`);
   - has `ingest.py` validate and write the SQL of every document the commit lists that is not
     among them (`--day all --skip-present`), or refuse;
   - with nothing to write, says `documents imported: none needed` and ends;
   - otherwise prints the database's Time Travel bookmark and runs one
     `wrangler d1 execute --file`, then says `documents imported: yes`.

   The step has no condition and is handed nothing of its own: it runs under the database name
   and wrangler environment the job's names step read from the Worker config, like every other
   D1 command. For `preprod` that is the copy of the live database the job has just made; for
   `production` it is the live database.

2. **The migrations are one step for both environments too.** The tool's `migrate` now takes
   `env` from the workflow's input instead of `preprod` written out. A release therefore applies
   the commit's pending migrations to the live database, before the import. This follows from
   decision 3: with no other writer, a migration has no other way to the live database.

3. **The live database is written by a release and by nothing else.** This supersedes ADR 0002's
   "a release never writes the live database" for data (documents) and for schema (migrations)
   alike: a release writes both, and it is the only thing that writes either. `d1-import.yml` is
   removed, whole. Nothing else needed it: a pre-prod import is lost at the next pre-prod
   deploy and is now made by that deploy; the live database holds every document, so nothing is
   built from nothing in two days any more; and keeping it for pre-prod alone would keep a
   second copy of the import and a second writer of the twin. Its helper
   `backend/d1/pending_migrations.py` goes with it: the question it answered (is a migration
   pending on the live database, so that the gate must be asked) no longer arises, since every
   write to the live database is behind the gate. The steps of that workflow that printed counts
   from the database went with the workflow; the deploy's own were left as they are.

4. **Both writes come after the release gate.** The gate was already the first thing a
   `production` job does after the Guard and the checkout. A commit reaches the live database
   only when it is on `main`, GitHub's newest `preprod` deployment of it succeeded, and
   pre-prod is running it now; and that green pre-prod deploy ran the same two steps on a copy
   of the live database, so it is the rehearsal of both.

5. **The import prints nothing counted in a database.** The plan and wrangler's output are
   written to files in the runner's temporary directory. The log gets
   `documents imported: yes` or `none needed`, the bookmark, and on a failure wrangler's last
   lines without its rows read and written. The repository is public. The steps that printed
   counts before still do, unchanged. Two of them now say more than they did: the tool's
   `migrate` prints rows per table before and after a migration it applies, and so prints them
   in a release's log as it did in `d1-import.yml`'s; and the deploy's reading of D1's
   analytics, which prints the database's rows written over 24 hours, now includes an import's.

6. **Content changes stay unsupported.** A document is known by its path. A commit that changes
   the content of a document already imported is skipped by the import and fails the
   comparison, in every environment and every order. Nothing here re-imports or removes a
   document. That was so before; it is now written down and held by a test.

### Which job can write which database

This replaces the table in ADR 0002. Local SQLite files in CI are left out.

| workflow, trigger | job | `election-atlas` (live) | `election-atlas-preprod` |
|---|---|---|---|
| `ci.yml`, pull request or push | `test` | not touched | not touched |
| `ci.yml`, push to main | `deploy-preprod` | read on every run (`seed`'s export; a second one by `migrate` when a migration is pending) | written: replaced by `seed`; `migrate`, when a migration is pending; the import, when the commit lists a document the copy lacks. Then read |
| `deploy.yml`, manual (pre-prod only) | `deploy` | as `deploy-preprod` | as `deploy-preprod` |
| `release.yml`, manual | `production` | **written**, after the release gate: `migrate`, when a migration is pending; the import, when the commit lists a document it lacks. Then read | not touched |
| `r2-upload.yml`, manual | `upload` | not touched | not touched |
| `harvest-probe.yml`, manual | `probe` | not touched | not touched |

The live Worker has one deployer and the live database one writer, and they are the same job.

### What is enforced, and what stays a documented order

Enforced, by a step that fails the run or by there being no step:

- Nothing a merge starts can write the live database: the only job that can is called for
  `production` by `release.yml` alone, which is started by hand.
- A migration or a document reaches the live database only from a commit the release gate
  accepts.
- New documents cannot be in the live database before the commit that lists them is on pre-prod.
- A database is never read as empty because the question went unanswered: the step stops unless
  wrangler's answer is one successful statement.

A documented order, which nothing enforces:

- That the owner gave the word for the release, and that the new data was looked at on pre-prod.
- That a failed or cancelled pre-prod deploy of an older merge is not re-run once a newer merge
  has deployed (ADR 0002).
- That the bill PDFs a commit lists are in the live bucket before its release. `r2-upload.yml`
  is still started by hand for `production`, and unlike the database the bucket is read by the
  live Worker when it answers. This change does not touch it.

## A release that fails in the middle, and the way back

The steps of a release, with what has changed when it stops after each:

| stops | live database | live site |
|---|---|---|
| at the Guard, the gate or `check-env` | as it was | as it was |
| in `migrate` | as it was, or with some or all of the pending migrations applied: the tool's message says which, and a foreign-key failure it finds after an apply is not rolled back | as it was |
| in the import | as it was, by wrangler's statement on a file import (below) | as it was |
| after the import: export, comparison, build, provenance gate | **ahead of the live Worker**: it has the commit's migrations and documents | as it was |
| after `wrangler deploy`: `verify-deploy`, smoke check, served files | at the commit | at the commit |

**No page changes while the database is ahead**, because of the first fact above. It is held by
a test in `backend/src/test_index.mjs`: it runs the Worker with a `DB` binding that throws on any
use, asks for each kind of route, and requires the same answers as without the binding. A change
that makes one of those answers read the database fails CI and has to revisit this record.

**Running the release again converges.** For the same commit: the gate is asked again, `migrate`
finds none pending, the import finds every document and says `none needed`, and the run goes on.
Run against local copies of the real data: the second run issued no write and the comparison
passed. The one stop a second run does not get past is a foreign-key failure after a migration:
the tool checks again on every run and fails again until the database is restored to the
bookmark it printed or a fix goes forward. The commit's pre-prod deploy applied the same
migration to a copy of the same database first, so that failure shows there, the job is red and
the gate refuses the commit, unless the live data changed in between, which only a release does.

**A later release of a different commit:**

- a later commit that still lists the documents: as above, and it adds whatever it lists on top;
- a commit that does not list a document the live database now holds (an older commit, or a
  revert of the bump): the import writes nothing and removes nothing, and the comparison fails,
  `DIFFERENT (no committed file)`, before anything is built. The same happens on pre-prod,
  which starts from a copy of the live database, so such a commit cannot get a green pre-prod
  deploy and the gate would refuse it anyway.

**Rollback.** `portfolio-app rollback --env production` puts the live Worker back to a stored
version. It builds nothing and reads no database, so it always works, and the site goes back
whole with the data files that version was built with. The database is not rolled back: it
keeps the migrations and documents. That changes no page.

**Can the data staying make a later deploy fail? Yes, in one case:** a commit that lists less
than the live database holds, as above. After a rollback, a plain revert of a bump is such a
commit: `main` then cannot be deployed to pre-prod, and so cannot be released, until either the
fix goes forward with the documents still listed, or the live database is restored to the Time
Travel bookmark the release printed before its import (a write to the live database outside a
release, so the owner's call) and the revert is deployed. A fault in code, with the documents
right, needs neither: fix or revert the code and keep the documents listed. The same holds for
a migration: its undoing is a restore, as before.

## Rows written

Everything here is read from this repository's own public run logs or computed from its files.
Nothing was written to a database and no token was read to establish it.

| what | rows written | how it is known |
|---|---|---|
| one copy of the live database into the twin | 120,532 | D1's own analytics for the twin, which a pre-prod deploy prints twice: in ten of the twelve deploys from 2026-12-28 19:52 to 2026-12-29 16:48 UTC the second reading is the first plus exactly this (for example CI run 52564814261). Of the other two, one printed one reading twice and one printed none |
| the import of a bump of the size prepared when this was written | about 45,000 | `ingest.py`'s estimate over that change's files and a local database holding what `main` lists |
| a pre-prod deploy of that bump, and every one until its release | about 165,500 | the two above |
| the release of that bump | about 45,000, into the live database | the same estimate |
| a copy once that bump is live | about 165,000 | `ingest.py`'s estimate for the whole database with it |

How far the estimate can be trusted: the three imports that wrote anything on 2026-11-02 and 03
were estimated at 62,044, 41,140 and 19,391 rows and D1 reported 62,044, 39,268 and 19,020
written. It was exact for an import into an empty database and a little over when rows shared
with earlier documents were already there, never under.

**The allowance.** [Cloudflare's D1 pricing page](https://developers.cloudflare.com/d1/platform/pricing/)
(dated 2026-10-30, read 2026-12-30): Workers Free, "100,000 / day" rows written, "Free daily
usage limits reset at 00:00 UTC", and "When your account hits the daily read and/or write
limits, you will not be able to run queries against D1"; Workers Paid, "First 50 million / month
included + $1.00 / million rows", with no daily limit stated.

**Which plan this account is on is still not confirmed by name** (ADR 0001), but the daily limit
plainly does not apply to it: at the end of the deploy of 2026-12-29 16:48 UTC the twin's
analytics showed 1,687,341 rows written in the last 24 hours, fourteen copies' worth, and nine
copies had been made on that one UTC day, about 1,085,000 rows, none refused (the readings of
successive deploys account for every one). One copy alone is more than the Free plan's whole
day.

**So a bump does not need its merge and its release on different days.** On this account the
two together write about 210,000 rows and there is no daily limit to meet. If the account were
on the Free plan, the question would not arise in that form: no pre-prod deploy could complete,
with or without this change, because the copy alone exceeds the day.

**How the job fails if an allowance is hit**, in the order the checks come:

1. D1 refusing queries (the Free plan's daily limit): in a pre-prod job the copy fails first, in
   the tool's `seed`, which empties the twin again and is run whole by the next deploy. In a
   release the first refused query is the import's own `SELECT` or the import itself; either
   way the step fails. Not tested: it cannot be provoked without writing.
2. An import that starts and does not complete. wrangler 4.151.1 prints, before a file import:
   "if the execution fails to complete, your DB will return to its original state and you can
   safely retry" (read in its source, and in the logs of this repository's past imports). On
   that statement the next run finds the documents missing and imports them. Cloudflare's
   import page does not state it, and it was not tested here.

If that statement were ever wrong, the damage would be loud and not silent: the import writes a
document's own row before the rows of its contests, so a half-written import would leave
documents that are "held" and incomplete, the next run would skip them, and the comparison would
fail on every run until the database is restored to the bookmark the step printed. That is a
state a second run cannot finish; the bookmark is why it is printed before the write.

**The monthly figure, which this change raises a little.** The paid plan includes 50 million
rows written a month, for the account. A copy of 120,532 rows fits about 410 times. Until a bump
of this size is released each pre-prod deploy writes about 165,500; once it is live each copy
is about 165,000, which fits about 300 times. On 2026-12-29 nine pre-prod deploys made their
copy in one day. At that pace for a month the copies would write about 45 million rows, close
to what is included; beyond it rows cost $1.00 a million. The copy on every pre-prod deploy is
ADR 0001's decision and is not changed here.

## Consequences

- A merge that adds documents needs nothing run by hand, and its pre-prod job is green by
  itself. No job is red as a matter of routine.
- A release now writes the live database. ADR 0002 kept that to one workflow run by hand and
  rejected `migrate` in the release for that reason; the rule that data goes live only with its
  release reverses it. The gate that ADR 0002 put in front of a migration is now in front of
  every write.
- A data bump and its migration can go in one merge: the migrations run before the import in
  both environments. ADR 0002's "two merges, the migration first" was a consequence of importing
  by hand. Not exercised yet.
- Until a bump is released, every pre-prod deploy imports it again, and pre-prod's database is
  ahead of the live one by exactly what `main` has added. That is what pre-prod is for.
- A pre-prod deploy and a release are in different concurrency groups, so a pre-prod copy can
  read the live database while a release is importing into it. The copy then holds the
  database from before or from after the import, and the pre-prod import fills the difference
  or finds none. wrangler warns that a database is unavailable to queries during a file
  import; a copy refused for that reason fails the pre-prod job, which is run again. Not
  observed.
- The live database is no longer built from nothing by a workflow. Its restore is Time Travel
  (30 days on the paid plan).
- **An import in parts can leave less in the database than one import of everything.**
  `ministry.term_id` stays empty (NULL) when a cabinet document and the results of that cycle
  arrive in different imports, whichever comes first: `ingest.py` fills it only when both are in
  the same run, and a ministry row already there is not rewritten. No error is raised. This
  predates this change. Nothing reads that column today, so no page, export or comparison is
  affected; a later change that joins ministries to terms has to deal with it first.
  `seat_holding.to_date` and `ended_by` have the same limit: a by-election imported after the
  general result of its seat does not close the holding that result opened. The country list
  reads that table, but only who won at the general election, which this does not change.
- `pending_ok` on a manual pre-prod deploy is left as it was. With the import in the deploy it
  has little left to do, and removing it touches the build and the smoke check; not here.
- A release of a commit from before this change still runs the step: the workflow file is
  `main`'s, and the step uses only what `backend/d1/ingest.py` has had since 2026-11-02
  (`--day all`, `--skip-present`), which is before `a379796`, the oldest commit a
  release or a rollback can reach.

## What the tests show, and what only real runs can show

Writing this change ran no import, dispatched no workflow, deployed nothing and wrote no
database.

**Shown by tests that run in CI** (`backend/test_workflows.py`, and the last one in
`backend/src/test_index.mjs`):

- Over the workflow files as parsed: the steps that can write a database are three, by name
  (the copy, the migrations, the import), all in the deploy job; the one wrangler command that
  writes is the import's, and every other D1 command only reads; no other workflow runs a D1
  command or the tool's `seed` or `migrate`. A table gives, for every job of every workflow by
  name, what starts it and which database it can write by which steps: a merge and a manual
  deploy the twin, by all three; the release the live database, by the migrations and the
  import; every other job nothing.
- The gate comes before every step that can write, cannot be skipped by a step and is not
  allowed to fail; the migrations and the import have no condition; the import directly follows
  the migrations and precedes the export and the comparison; the import reads the commit's own
  checkout and the data commit it pins, the whole of it and not one day. The step that reads the
  pin is run over a made-up `atlas-source.json` and hands on the repository and commit in it.
- The import step itself, run as a runner runs it, with the real `ingest.py` over a real
  excerpt of published data and a stand-in for wrangler over local SQLite: it imports the
  documents that are missing and no other, changes no row that was there, and, for the documents
  the test uses (one state's assembly results and one Lok Sabha file, in either order), leaves the
  database equal, table for table, to one built from nothing. It does not show that for cabinets
  or by-elections, where it does not always hold (Consequences). The comparison the deploy runs
  next passes; a second and a third run issue no write; the run for the live database differs
  from the run for the twin in the names it was given and in nothing else; it prints no number
  of its own, and not ingest's plan or wrangler's rows written; a record that fails validation
  and nine kinds of unreadable answer each stop it before the command that writes; a failed
  import fails the job, and the next run finishes it; a changed document and an
  unlisted document each fail the comparison.
- That the Worker, run with a `DB` binding that throws on any use, gives the same answers as
  without one: the country list, the release notes, the four pages, a data file, a bill PDF, the
  redirects, a 404 and a path handed to the origin, with and without `site-shell`.

39 ways of breaking these rules were tried on a copy, before review changed the tests of the
pin and of the Worker to run what they check (the import or the migrations made
conditional, moved, allowed to fail or handed a name; the gate removed or weakened; the answer
unchecked; a count printed; a second writer added; the Worker reading the database; and so on).
Each failed at least one test.

**Shown once, by hand, on 2026-12-30, on local copies:** the same step over the real data, with
`main`'s tree and the tree of the bump prepared at the time. The merge's run imported it into a
copy of the database (56 documents before, 104 after), the comparison passed on all 104 files
byte for byte, and the copy equalled a database built from nothing; a second run wrote nothing;
the live copy was untouched until the release's run, which did the same; and a commit without
the new documents then failed the comparison on 48 files.

**What the stand-in does not show.** It repeats what wrangler says of itself. It is not D1.

**Only the next real data bump can show:**

- on its merge: that the deploy token may read `document` and import a file into the twin from
  a job in the `preprod` environment (the same token has run `seed`'s import there on every
  deploy), that wrangler 4.151.1 answers the `SELECT` in the shape the step requires (it did
  for the deploy's gate query in every run read), and that the twin's export then matches;
- on its release: that `migrate` with `production` and the import work in the deploy job
  against the live database, which no deploy has written before (the same token wrote it from
  `d1-import.yml`'s job, in the same GitHub environment); that the bookmark is printed; what the
  import really wrote, against the estimate, which only Cloudflare's dashboard will say, since
  the step does not print it;
- that a release run again after a real failure says `none needed`;
- that a failed file import leaves a database as it was.

## Alternatives considered

- **Import from `main` after the merge, then re-run the red pre-prod job.** A red deploy for
  every bump, releases blocked in between, and the data still live before its release.
- **Give the import an input for the commit and import before the merge.** Runnable, but it is
  the old order: data in the live database before it is on pre-prod.
- **Keep `d1-import.yml` for pre-prod only.** Nothing needs it, and it would be a second copy of
  the import. Decision 3.
- **Keep a `production` run of it for migrations only.** Then something other than a release
  changes the live database, on a different word.
- **A separate job of `release.yml` that imports before the deploy job.** Outside the job that
  holds the gate, so a caller could reach the live database around it; ADR 0002 put the gate in
  the deploy job for that reason.
- **Two import steps, one per environment.** They would drift, and pre-prod would stop being
  the rehearsal of what the release runs.
- **Import into the twin only, and let the release copy the twin into the live database.** The
  copy drops every table of its target first.
- **Make the import replace a document whose content changed.** A different change: it needs
  deletes across eight tables and a rule for rows other documents share. Left out on purpose.
- **Order the SQL so a half-written import could be finished by a second run.** It would mean
  rewriting how `ingest.py` shares rows between documents, to guard against something wrangler
  says does not happen.
