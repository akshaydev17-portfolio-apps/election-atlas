# 8. The pre-prod database is copied only when needed, and a guard on rows written stops a copy near what the plan includes

Status: Accepted when this change merges. Supersedes, in
[ADR 0001](0001-pre-prod-twin-on-the-shared-pre-prod-host.md): that `seed` replaces the pre-prod
database "on every run" (decision 5), and the consequences that follow from it (the cost "on
every pre-prod deploy, so on every merge", two copies whenever a migration is pending, and
"Every pre-prod deploy replaces it"). Supersedes, in
[ADR 0006](0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md):
"The copy on every pre-prod deploy is ADR 0001's decision and is not changed here", and the
consequence "Until a bump is released, every pre-prod deploy imports it again". Supersedes, in
[ADR 0007](0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md):
that the release's tag job is the only job of any workflow that may write (decision 5). The
alert job here may write issues; the one other job that may write contents is the `record` job of
[ADR 0009](0009-the-mp-page-names-the-sitting-member-from-a-daily-check-published-to-pre-prod-only.md).
Date: 2026-12-30

## Context

Every pre-prod deploy replaced `election-atlas-preprod` with a copy of the live database, and a
copy writes every row of it. Rows written are the one D1 figure this account can run out of.

**Measured before this change** (ADR 0006, "Rows written", from this repository's public run
logs; one more deploy read on 2026-12-30 agrees):

| what | rows written | how it is known |
|---|---|---|
| one copy of the live database into the twin | 120,532 | D1's own analytics for the twin, read before and after the copy by ten deploys of 2026-12-28 and 29, and again by the deploy of the merge of pull request 47 (CI run 52628147549, 2026-12-29 22:47 UTC): 1,205,320 before, 1,325,852 after. That run's migrations step found none pending and its import said `none needed`, so the copy is all it wrote |
| the nine pre-prod deploys of 2026-12-29 | about 1,085,000 | nine times the above |
| a month at that pace | about 32 million | 270 copies |
| a copy once the assemblies data that is waiting is live | about 165,000 | `backend/d1/ingest.py`'s estimate for the whole database with it (ADR 0006) |
| a month at that pace then | about 45 million | 270 copies |

Against that, from [Cloudflare's D1 pricing page](https://developers.cloudflare.com/d1/platform/pricing/)
(read 2026-12-30): Workers Paid, rows written, "First 50 million / month included + $1.00 /
million rows", for the account. Nearly all of those rows rewrote data that had not changed: no
merge of 2026-12-28 or 29 moved the data pin, changed a file under `countries/IN/inputs/` or
added a migration (`git log` over those paths).

The instruction for this change, of 2026-12-30: copy only when something changed, landed before
the assemblies data merges; and a guard on the month's rows, "so pre-prod copies can never push
D1 writes past the included 50M without me hearing first", where hearing first means the job
stops and raises something a person sees before the included amount can be passed, not after.

## Decision

1. **A pre-prod deploy copies the live database only when the twin is not already what a copy,
   the commit's migrations and the commit's import would give.** A step in front of the copy
   decides, with `SELECT`s alone, and prints one line: the reason, or that no copy was needed.
   The reasons, in the order they are tried:

   | reason | when |
   |---|---|
   | empty | the twin has none of the atlas's tables |
   | no record | the twin has tables and no complete record of a green deploy (decision 2) |
   | a migration is pending | a migration file of the commit is not applied to the twin (decision 3) |
   | asked | the run was started by hand with the new `copy_live` input |
   | the twin changed | its state is not the one the record names |
   | the live database changed | its state is not the one the record names |
   | the data pin | `backend/atlas-source.json`'s repository, commit or path, or any file under `countries/IN/inputs/`, differs from the record |
   | the migrations | the migration files differ from the record with none pending (one was edited or removed) |
   | the recipe | `deploy.yml`, `backend/d1/ingest.py` and the modules it loads, `backend/d1/preprod_copy.py`, a `countries/*/sources.json`, `preprod/contact-columns.json` (the columns whose email addresses the tool replaces in the copy), or the tool's `preprod/after-seed.sql` if there is ever one, differ from the record |

   Anything the step cannot read is not a reason and not a pass: the job stops with nothing
   written.

2. **The record of a green deploy is a table inside the twin**, `atlas_preprod_copy`, written by
   the last step of a pre-prod deploy that copied. It holds a digest of each of the three pins
   above, the state of the live database as read before the copy, the state of the twin at the
   end of the job, and, for a reader, the commit and the time. A *state* is a digest of three
   lists one `SELECT` returns: the database's tables, views and indexes with their SQL (SQLite's
   own, Cloudflare's and the record left out), the migrations it has applied, and the paths of
   the documents it holds. Everything in this repository that writes a database changes one of
   the three: a migration, an import of documents, a copy.

   The record is in the database it describes so that it cannot outlive it. The tool's copy
   drops every table first, the record with them, and a copy that fails leaves the twin empty.
   A deploy that copied and then failed at any later step has no record, and the next one
   copies.

3. **A pending migration is left to the tool.** At the pinned version the tool's `migrate`, for
   pre-prod, lists the migration files the twin has not applied and, if there is one, copies
   the live database itself before applying them. That is the tool deciding a copy is needed,
   by its own rule, so the workflow does not decide it a second time: with a record in place the
   copy step does not run, `migrate` makes the one copy, and the last step fails the job if the
   record is then still there, which would mean `migrate` did not copy. One copy where there
   were two. Without a record the copy step runs as before and `migrate` copies again when a
   migration is pending on the fresh copy; the guard is told of both.

   The tool has no copy-when-needed for `seed` itself at this version. A general one belongs in
   the tool, where every app would get it; it is not built here, and the tool's actions stay at
   the version `main` pins.

4. **A guard on rows written runs before any step that can write a database.** It asks
   Cloudflare's GraphQL analytics for the rows written by every D1 database of the account over
   the trailing 31 days, adds what the run plans to write, and compares the sum with one
   constant, `MONTHLY_ROWS_WRITTEN_THRESHOLD` in `backend/d1/rows_guard.py`: 40 million, four
   fifths of what is included. The reasoning is written next to it.
   - A pre-prod run that plans a copy is **refused** when the sum passes the threshold, and
     also when the figure or the plan cannot be read. The job is red by design; nothing has
     been written or deployed; pre-prod stays on the commit it was running, which can still be
     released. The owner decides what happens next.
   - A pre-prod run that copies nothing writes nothing, so it is never refused: it deploys,
     with a warning when the answer is not "yes".
   - A release is never refused. It reports the same check as a warning. What a release writes
     is tens of thousands of rows, on the owner's word for that release.

   The plan is `ingest.py`'s estimate for everything the commit lists, which is what a copy and
   the import after it write together, once for each copy the run may make.

5. **A refused copy raises one issue**, from a second job of `deploy.yml` that runs only then
   and may write issues and nothing else: no checkout, no secret, no GitHub environment. It
   adds a comment to the open issue of that title when there is one, and opens it otherwise.

6. **This is a public repository, and the rule for its workflow logs is that they print no figure
   measured from a database or its usage.** Everything this change adds keeps to it: the copy
   decision, the guard, the record and the alert issue print no figure. The guard's log says
   `under the monthly threshold: yes`, `no` or `not known` and names the constant. The issue is
   a public surface too: it says that the threshold was reached, or that the figure could not be
   read, and no number. The rows-written figures the deploy used to print in its end-of-job
   report (`backend/d1/rows_read.py`) are removed, and that removal was required by this rule,
   not incidental to the change. The step "Provenance gate, asked of D1 directly" prints the
   gate's result alone, where it printed wrangler's whole answer, the database's size included.

   Not yet held to the rule: the end-of-job report (the step "D1 rows read by this deploy")
   still prints rows read, per query and from D1's 24-hour analytics. A separate change, already
   queued, removes those; this one does not. The step that compares the export with the
   committed files still prints how many files it wrote and compared. What the tool's own
   actions print is outside this repository's control and is set by the version pinned; at
   `v8.0.0`, `seed` and `migrate` print no figure about the data (ADR 0007).

   So that the saving can still be seen without a figure, the report says in words, yes or no
   each, in the log and in the job summary, whether the deploy copied the live database into
   the pre-prod database (the copy step ran, or the copy was left to `migrate`; always no for a
   release) and whether it imported documents (the import step wrote). The measured figure is
   read privately, on Cloudflare's dashboard.

## Why a skipped copy proves no less

Two things were true of every pre-prod deploy and have to stay true.

**What pre-prod serves is the commit's data.** This never rested on the copy. Every deploy, with
or without one, exports the twin, compares the export with the commit's data files in both
directions (a document the files lack, a document the twin lacks and a document that differs
each fail the job), builds the site from the export with every results file required, and runs
the provenance gate over the export and over the database. Those steps are unchanged and still
run against the twin on every deploy. A release runs the same steps over the live database
before the live deploy. So pre-prod and the live site each serve exactly the data files of the
commit they run, and a skipped copy cannot leave pre-prod serving data the live site will not
have after the release of that commit.

**The twin is what the release's steps would make of the live database.** That is what the copy
was for: the migrations and the import are tried on the live data as it is now, before the
release runs them on the real thing. With no copy this holds as long as nothing has moved since
a deploy that did copy: the same live database (its state), the same migrations, the same data,
the same steps (the three pins), and a twin nobody has touched since (its state). All five are
checked on every deploy and any difference is a reason to copy. The live state is read *before*
the copy, so a release that writes the live database while a pre-prod deploy is copying it
leaves a record that no longer matches, and the next deploy copies again.

The twin being ahead of the live database by a bump or a migration no release has taken live
is intended, and is not a difference: the record names the live state the twin was built
*from*, not a state the two share. After a release that writes the live database, the next
pre-prod deploy copies once (the live state moved), and finds nothing to import.

**The limit of the digest.** A state does not cover the rows inside a document. A write made by
hand that changes such rows and neither the schema, the migrations nor the list of documents is
not seen. Nothing in this repository writes that way: the import never rewrites a document it
finds (ADR 0006), and only a release writes the live database. If someone did: in the twin, the
comparison fails on every deploy until a manual run with `copy_live`; in the live database, the
twin would not show it, and the release's own comparison over the live database would fail
before the live deploy. Loud in both cases, and nothing wrong reaches the live site, but the
second is found at the release and not on pre-prod.

## Expected after this change

| deploy | before | after |
|---|---|---|
| a merge of code alone, the ordinary case | 120,532 rows written (about 165,000 with the assemblies data live) | **0**: no copy, no migration, no import, and the record is left as it is |
| the merge of a data bump | a copy and the import | the same, once, and seven rows for the record |
| each merge after a bump, until its release | a copy and the import again | 0 |
| the first pre-prod deploy after a release that wrote the live database | a copy | a copy, once |
| a merge with a migration | two copies | one, when the twin has a record |
| a merge that changes `deploy.yml`, the import or the tool's version | a copy | a copy |
| a month of nine merges a day | about 32 million (45 million with the assemblies data) | a copy for each bump, migration, release and recipe change: at twenty of those, about 3.3 million |

The first pre-prod deploy after this change merges copies, because the twin has no record yet.

## Consequences

- Pre-prod's data is the live data as of the last copy plus what `main` has added. Every
  deploy checks that the live database has not moved since.
- The twin has one table the live database never has. It is not a document, `export.py` does
  not read it, and the provenance gate ignores it (checked by hand: the export of a database is
  the same with and without it, and the gate passes).
- A deploy that copied and went red is copied again by the next one. A pull request that breaks
  the deploy after the copy therefore costs a copy a run; the guard bounds what that can add up
  to.
- When the guard refuses, every later merge that needs the same copy is refused too, and
  pre-prod falls behind `main` until the owner decides. Merges that need no copy still deploy.
  This is the design: stopping is how the owner hears before the included amount is passed.
- The window is the trailing 31 days and not the calendar month. The instruction said "this
  calendar month"; Cloudflare's page says "Monthly included usage resets based on your monthly
  subscription renewal date", and the deploy token cannot read that date. The trailing 31 days
  hold every day of the billing month whichever day it began, so the guard's total is never
  less than the billed one and is usually more. It is also all D1's analytics keep ("Metrics
  can be queried (and are retained) for the past 31 days"). The guard therefore refuses earlier
  than a calendar-month count would, never later.
- The guard counts the account, not this app: another app's D1 writes use the same allowance
  and can make this app's copy be refused.
- Analytics trail the writes. A run cannot see the rows of the copies made minutes before it;
  the distance between the threshold and 50 million is there for that, among other things.
- The two jobs that call `deploy.yml` now grant `issues: write`, because a called workflow
  gets no more than its caller grants. Only the alert job asks for it.
- A release of a commit from before this change still works: the workflow is `main`'s, the
  guard step skips its check when the released commit has no `backend/d1/rows_guard.py`, and
  the copy decision and the record are pre-prod only, where only `main`'s commit is deployed.
- Anything that changes `deploy.yml` costs one copy, a Dependabot bump of the tool among them.
  That is on purpose: a new version of `seed` or `migrate` may build the twin differently.

## What the tests show, and what only real runs can show

Writing this change dispatched no workflow, deployed nothing, wrote no database and asked
Cloudflare's API nothing.

**Shown by tests that run in CI.** `backend/test_workflows_copy.py` runs the job's own steps
(`bash -e`, the real scripts, the real import over a real excerpt of published data) against
local SQLite files behind a stand-in for wrangler, with the tool's `seed` and `migrate` stood in
for by what their source says they do:

- each reason in decision 1 gives a copy and prints its line, and with none of them no copy is
  made and no command that writes a database is run, three deploys in a row;
- a twin that was not copied equals, row for row, one copied, migrated and imported afresh,
  for the same data, for an unreleased bump and for an unreleased migration;
- a pending migration is copied once, by `migrate`; `migrate` making no copy fails the job;
- a release that wrote the live database makes the next deploy copy, and one that wrote
  nothing does not;
- a deploy that copied and failed leaves no record; a twin changed during a run that made no
  copy fails the job, and so does a document imported in one;
- the end-of-job report says in words whether the deploy copied and whether it imported, for
  each combination of the two, and that a release did not copy;
- the decision asks three `SELECT`s, two of the twin and one of the live database, and an
  unreadable answer to any of them, in seven shapes, stops the job with nothing written;
- the guard says yes, no or not known and no digit; it refuses a planned copy when over or
  unreadable and leaves both databases and the record as they were; it lets through a run
  that copies nothing and every release; it sends one request, to Cloudflare, with the deploy
  token in a header and never in the log;
- the alert opens the issue the first time and comments on it after, takes no issue of the
  same title by anyone else, and puts no figure in either.

`backend/test_workflows.py` holds the shape: the copy step runs only on the decision's word,
the one command that names the live database from a pre-prod job is a single `SELECT`, the
record is the last step and pre-prod only, the guard precedes every writing step, and the only
three tokens that may write anything on GitHub are the alert job's, for issues, the release's
tag job's, for contents (ADR 0007), and the harvest's `record` job's, for both (ADR 0009).
`backend/d1/test_preprod_copy.py` and `test_rows_guard.py` hold the pieces, among them that the
window covers the billing month for every renewal day of two years.

Whether these tests notice a broken change was tried once, by hand, on a scratch copy: the
change was broken in 29 ways, one at a time (the copy step unconditional again, each reason
ignored in turn, a failed statement read as an empty answer, the guard never refusing, a release
refused, a merge of code alone refused, the total printed, the alert opening a new issue each
time, and so on), and the suites went red for all 29. That was before the direct check for a
missing document (see "Alternatives considered") was dropped, and has not been repeated since.

**The stand-ins are not the real thing.** They repeat what wrangler, the tool and the two APIs
say of themselves.

**Only the first real merges can show:**

- on the merge of this change: that the twin, having no record, is copied; that D1 answers the
  three `SELECT`s, `sqlite_master` and a three- and four-part `UNION ALL` among them, in the
  shape the step requires; that the deploy token may read the live database from the pre-prod
  job with a `SELECT` (the tool's copy already reads it there); that the record's file is
  written by `wrangler d1 execute --file`;
- on the same merge: that the analytics request is accepted as written, over a 31-day range and
  with no database named, and that the deploy token is authorised for it. The token reads the
  same data set for one database through `wrangler d1 info` today, which wrangler's
  documentation says needs Account Analytics Read; that the account-wide form is allowed by
  the same permission is inferred, not tested. **If it is not, that first deploy is refused**
  ("not known") and the alert is raised, which is the guard working and also means the token's
  permission has to be looked at before pre-prod moves again;
- on the next merge of code alone: that the decision says `not needed`, that the tool's
  `migrate` with nothing pending and the import with nothing missing write no row (the import
  says so itself; `migrate` is the tool's), and that Cloudflare's dashboard shows no rows
  written for the twin for that deploy. That is the figure this change is for, and only the
  dashboard has it (decision 6); the end-of-job report says `no` to both of its questions;
- on the first merge with a migration after this: that the tool's `migrate` copies as its
  source says, and that the last step finds no record after it;
- on the first refusal, if there ever is one: that a failed job's outputs reach the alert job,
  that the callers' grant of `issues: write` is enough for it, and that the issue is found
  again by its title and its author on the next refusal.

## Alternatives considered

- **Use the live database's Time Travel bookmark as the sign that it changed.** One read and
  no digest. Cloudflare's documentation: "Bookmarks can advance due to Cloudflare internal
  maintenance events, such as instance restarts or storage checkpointing, without any SQL writes
  from your application." It would copy for no reason at a rate nobody here can state. It could
  be added beside the digest later to close the limit above, at that cost.
- **Keep the record outside the database**: an Actions cache entry, an artifact, a repository
  variable, a key in the switch store. Each can say "copied" about a database that has since
  been emptied or replaced, each can vanish by itself, and two of them need a token that can
  write more than it can today.
- **Decide from git alone**: copy when the merge touches the data pin or a migration. It knows
  nothing of a release that wrote the live database, a failed copy, or a twin changed by hand.
- **Compare the two databases directly** (row counts, or a digest of every row). Every table of
  both read on every deploy, a second query built from the answer to a first, and no use for
  the intended case: the twin ahead of the live database.
- **Copy whenever the previous pre-prod deploy was not green.** A red smoke check or sweep
  would then cost a copy and prove nothing new: the twin is checked directly.
- **Check directly for a document the commit lists and the twin lacks.** Dropped: with the record,
  both states and all three pins matching, a listed document cannot be missing, and if one ever
  were the import would write it and the record step would then fail the job.
- **Always let the tool's `migrate` do the copying, and drop the `seed` step.** `migrate` copies
  only when a migration is pending; a data bump, a release and an emptied twin would go
  uncopied.
- **Count the calendar month.** See Consequences: the allowance does not reset then.
- **Stop a release too.** The release is the owner's word already given, its writes are small,
  and a refused release would leave the live site behind a commit the owner approved.
- **Print the figure in the issue.** The repository is public, and so are its issues.
- **Only fail the job, with no issue.** A red job on a merge is seen by whoever looks at the
  run; the issue stays until someone closes it.
