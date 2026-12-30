# 11. The MP page names the sitting member from a daily check of the Lok Sabha's member list, published to pre-prod only

Status: Accepted when this change merges. Supersedes what three records say of the whole
repository, which stay as they were written:
[ADR 0007](0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md)
(decision 5) and
[ADR 0008](0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md),
that the release's tag job is the only one that may write the repository's contents, and that two
jobs may write anything on GitHub (decision 7 here makes a third, `record`); and ADR 0007 and
[ADR 0009](0009-the-tool-moves-to-v9-0-0-before-the-first-versioned-release.md) (decision 1 of
each), that the tool's `uses:` lines are ten in four workflow files (decision 7 adds the eleventh).
Date: 2026-12-30

## Context

The MP page's header named the winner of the 2024 general election. That is not always who sits.
The Lok Sabha's member list on sansad.in, read on 2026-12-29, has a sitting member other than the
2024 winner for Wayanad, Nanded and Nagaon, and none for Shillong, Basirhat, Tamluk and Srinagar.
Surat, returned unopposed, has no 2024 result row at all and so named nobody. 72 pages showed a
party as a bare code.

A plan was written and accepted (the MP-jobs plan of 2026-12-28, kept outside this repository):
scheduled Harvesters read sansad.in and the fund portal and publish documents the pages read. Its
step 1 is live. This is its step 2, the roster.

The owner's answer of 2026-12-29 changed the plan's shape: the jobs are a feature. They land in
pre-prod, run there for real, and are promoted to the live site on the owner's word. One
codebase, one instance per environment, and until promotion only the pre-prod instance exists.

What was known when this was built:

- One probe run from a GitHub runner (`harvest-probe.yml`, 2026-12-29) got all twelve of its
  answers from the two hosts. Two more runs on later days are still to come. From a laptop in
  India both requests of this change answer; that says nothing about a runner.
- The member list answers in one page: one row per member, with a status (Sitting, Died,
  Resigned), a state, a seat, a party short name and full name. It covers every one of the 543
  seats: a seat nobody sits for still has its former member's row. Each row also holds things
  about the person that have nothing to do with the seat: an address, telephone numbers, a date of
  birth, family details.
- The list spells two states and three seats differently from the atlas map ("NCT of Delhi",
  "Keralam"; "Andaman and Nicobar Islands", "Guwahati", "Puducherry").
- GitHub runs a scheduled workflow from the default branch's file, on the default branch's latest
  commit, and from the moment the file is there.

## Decision

1. **A daily check, two requests.** `harvest/parliament.py` asks sansad.in for the list of
   sessions and for the member list of the highest Lok Sabha listed, through
   `harvest/politefetch.py`: one request at a time, 1.5 s apart, as
   `Election Atlas (+https://akshayprabhakant.com/elections/)` (a config value, no email), a
   request retried after 30, 60 and 120 s when it got no complete answer or 408, 429 or 5xx, and
   not retried when the host refused it. It builds three documents, `seats`, `sessions` and
   `roster`, or stops and builds none, with one exception. The roster takes only the Lok Sabha's
   number from the session list. When that number is there and the sessions document cannot be
   built (a sitting date that is not dd/mm/yyyy, a missing period, two sessions with one number),
   `seats` and `roster` are still built and published. `sessions` is not published in that run: the
   manifest keeps the sessions document it already names, or names none if it never had one. The
   publish job then fails, and the alert says that the sessions document could not be built and
   that the roster was published. An answer that does not give the number stops the run with
   nothing built.

2. **Only the public role is kept.** Of a member's row the check reads eight fields: member
   number, first and last name, party short and full name, state, seat and status. Nothing else
   of a row is stored, logged, put in the artifact or in a report. The answers themselves stay in
   a directory that is removed when the run ends.

   **The scripts print no measured figure.** One rule covers every public workflow log of this site,
   so that nobody has to judge case by case, and it covers this job although its data is public:
   a log says what passed, not how many. The scripts of the four jobs print which check passed
   or failed, by its name, whether each document was published, left as it was, held or released,
   and each answer's host, status and attempt. A threshold written in the code (the floor of 500,
   the three days) may be printed. A count measured from an answer or a document, a size, the time
   an answer took, and the seats that changed or could not be paired may not;
   `tools/test_harvest_log.py` holds the scripts to it. The figures and seats are in
   `index.json`, in the manifest's `held` and in the report each job writes, and a person reads
   them in the check record and the alert issue. The reports reach the `record` job as artifacts,
   not through a job output or an `env:` value, because GitHub prints a step's environment in its
   log. No report, record or issue has a member's name, and no script prints one.

   What an action prints by itself is outside this. `actions/upload-artifact` prints the size of
   the zip it uploads: the compressed size of a whole bundle, not a count from the data and not
   the size of one answer or document. (Not yet seen in a run of this workflow.) That is known and
   accepted, because the other way to hand the reports on, job outputs read through `env:`, prints
   the reports themselves.

3. **Seats are paired with the map on every run, one to one, or the run stops.**
   `harvest/seatmatch.py` pairs states by name, or by the set of their seats when the name
   differs; and seats by name, or by a spelling that is clearly the closest on both sides. Nothing
   is paired by being the last one left: a state or seat name it does not recognise stops the run
   with nothing built and raises the alert. The pairing is not remembered between runs. A list
   that does not pair with exactly the map's 543
   seats stops the run. Who sits is decided by the list's status and member number, never by
   comparing a name with the 2024 winner's.

4. **Documents are objects in the environment's bucket, named by their own bytes.**
   `data/mp/v1/<kind>.<first 12 hex of the sha256 of its bytes>.json`. An object is never written
   over. `data/mp/v1/manifest.json` names the current set and is the only name that is written
   over; it is written last, after every object it names has been written and read back from the
   bucket. A copy of each manifest is kept at `data/mp/v1/manifests/<UTC time>.json`. Each
   document carries the atlas's source block and passes `harvest/validate.py` against the answer
   it was built from before it leaves the harvest job.

5. **A run that finds nothing new writes nothing.** The publish job compares each document's
   content hash (over its data, not its fetch time) with the manifest's. Nothing changed: no
   object, no manifest, no record.

6. **A shrunken roster is held, not published.** Fewer than 500 sitting members: the roster is
   built, the publish job holds it, the run fails and the alert opens. The same roster, seat for
   seat (the same content hash), built on three different days is then published without a
   person. A roster with the same count and other seats empty is another roster, and starts the
   count again.

7. **Four jobs, and the key is in one step of each of two.** `ready` checks, before anything is
   asked of sansad.in, that the job's key is there and reads pre-prod's bucket. `harvest` has no
   secret and no write permission and hands on only the documents and its report. `publish` writes. Both
   `ready` and `publish` run in the GitHub environment `preprod` with `deployment: false` and give
   the key to the one step that uses it. `record` has the job token with `contents: write` and
   `issues: write` and nothing else. With the release's tag job (contents) and `deploy.yml`'s
   alert job (issues) that makes three jobs of any workflow here whose token may write;
   `backend/test_workflows.py` names all three. `publish` also runs the tool's `check-env`, at the
   version every other line names (ADR 0003): eleven lines over eight actions, in five workflow
   files. The credential is its own section, below.

8. **A record and an alert.** A run that published leaves one small file on the branch
   `harvest-log`: the manifest's time and hash, each document's hash before and after, the ids of
   the seats whose entry changed, what was held or could not be built, and the run's address. A
   run that fails, holds a document or could not build the sessions document opens the issue
   "Harvester: Parliament record is failing (pre-prod)", or comments on the open
   one; the first run that passes closes it.

9. **The Worker serves the manifest and the documents, and says 204 when there is no manifest.**
   `backend/src/mpdocs.js`, under `/elections/india/data/mp/`. The manifest is cached for five
   minutes, a document for a year. Anything else under that path is a 404 without the bucket
   being asked.

10. **The page reads the roster, and falls back to what it showed before.** With a roster: the
    sitting member's name as the list spells it, the party's full name as the list gives it, "per
    the Lok Sabha's member list, read <date>", and the 2024 result one line below, labelled as
    that. When the list gives only the party's short name, that is shown; a sitting member whose
    party it leaves blank altogether is still named, with no party row. A
    seat nobody sits for: "No sitting member", who last held it and why, no monogram, no
    party. With no manifest, an unreadable one, or a roster with no entry for the seat: exactly
    the page of before. The party's colour and symbol are the atlas's only when the list's short
    name is an atlas party code letter for letter and the two full names agree; that holds for 11
    of the list's 42 parties, which between them seat 453 of the 539 sitting members.

11. **The sweep holds each page to the published roster.** A seat page that names a roster must
    show that roster's entry for its seat; once any page names one, every page must.

12. **Only the pre-prod instance exists.** `harvest-parliament.yml` runs daily at 21:17 UTC from
    `main` and writes `election-atlas-docs-preprod`. The bucket's name is read from the Worker
    config by the literal command `python3 backend/worker_config.py preprod`. The workflow has no
    input, matrix or variable that names an environment, and names neither the `production`
    environment nor any secret of it. `harvest/instances.py` knows one instance and the one
    bucket it may write. `backend/test_workflows.py` fails the build if any of that changes.

### The credential

The decision was two instances, each writing only its own data. That holds by the key, and by a
guard in the code as well.

**What Cloudflare offers**, from its documentation, read 2026-12-30:

- R2 API tokens come in four permissions: Admin Read & Write, Admin Read only, Object Read &
  Write ("Allows the ability to read, write, and list objects in specific buckets.") and Object
  Read only. The two Object permissions can be limited to chosen buckets: "If you select the
  Object Read and Write or Object Read permissions, you can scope your token to a set of
  buckets." (R2, "Authentication", https://developers.cloudflare.com/r2/api/tokens/)
- Such a token works through R2's S3 API and not otherwise. The same page: "The Object Read &
  Write and Object Read only permissions are only supported by the S3-compatible API", not the
  Cloudflare REST API. wrangler's `r2 object` commands use the REST API. So a bucket-limited
  token cannot be used through wrangler. The page does not mention wrangler by name; that is
  my reading of those two facts, and it is why the publish does not depend on it.
- The token gives an Access Key ID and a Secret Access Key, which an S3 client signs with. The
  endpoint is `https://<ACCOUNT_ID>.r2.cloudflarestorage.com` and "the region for an R2 bucket is
  `auto`". GetObject and PutObject are implemented, and PutObject honours `If-None-Match`,
  "evaluated atomically". (R2, "S3 API compatibility",
  https://developers.cloudflare.com/r2/api/s3/api/)
- The narrowest permission is therefore: read, write and list the objects of one bucket. There
  is no narrower one (write without read, or one key prefix of a bucket) on those pages.

**What is built on it.**

- The job publishes through R2's S3 API with its own small client, `harvest/r2s3.py`: two
  requests, GET and PUT of an object, each signed with AWS Signature Version 4. It does not run
  wrangler and reads nothing of wrangler's.
- The key is read from two secrets of the GitHub environment `preprod` that only this workflow
  names: `MP_HARVEST_R2_ACCESS_KEY_ID` and `MP_HARVEST_R2_SECRET_ACCESS_KEY`. The account's id
  comes from `CLOUDFLARE_ACCOUNT_ID` of the same environment; it is an id, in every R2 address,
  and not a key. The job reads no other credential: not `CLOUDFLARE_API_TOKEN`, which is the one
  deploy token in both environments and can write either bucket, and not the token that passes
  pre-prod's sign-in gate.
- With a secret missing the run fails in its first job, naming the secret and the environment.
  It does not fall back to another credential, asks sansad.in nothing and publishes nothing.
  The same job fails a key the bucket refuses.
- The guard: `harvest/publish.py` refuses to do anything unless the bucket it is given is the
  one `harvest/instances.py` writes down for the instance (`election-atlas-docs-preprod`), the
  Worker config binds that bucket for pre-prod, and the Worker config binds another for the
  live site. A key made for the wrong bucket, or a workflow edited to pass another name, each
  meets the other lock.
- A write to any name but the manifest's carries `If-None-Match: *`, so the bucket itself
  refuses to write over a document or a kept manifest.

**The one step that is the owner's** (nothing here creates a token or a secret):

1. In the Cloudflare dashboard, R2 object storage, "Manage" beside API Tokens, create an
   **Account API token** with the permission **Object Read & Write**, applied to the bucket
   **`election-atlas-docs-preprod`** only.
2. Put the Access Key ID and the Secret Access Key it shows into the GitHub environment
   `preprod` as the secrets **`MP_HARVEST_R2_ACCESS_KEY_ID`** and
   **`MP_HARVEST_R2_SECRET_ACCESS_KEY`**.

**D1.** The job touches no D1 database. It reads no database and writes none, so no database
permission is needed and none was looked for.

**What stays wider than one would like, and why.** The GitHub environment `preprod` also holds
the deploy token and the sign-in token, and a job that names an environment could be edited to
read any secret in it. The workflow reads only its own three, a test fails the build if it
names another, and a change to the file goes through review like any other. An environment of
the job's own, holding only its key, would close that; GitHub's settings are not this change's
to make.

### How the live instance is added at promotion (not built)

GitHub runs a schedule from the default branch's file, so "the released version" cannot be chosen
by where the workflow file lives. It is chosen inside the run:

- On the owner's word, a second file, `harvest-parliament-production.yml`, is added to `main` by
  a pull request, with a second instance in `harvest/instances.py` and a second key: an Object
  Read & Write token limited to `election-atlas-docs`, in secrets of the `production`
  environment under names of their own. Until the file, the instance and the key exist there is
  nothing to switch on, and the pre-prod key cannot write the live bucket.
- Its first step asks the live site which commit it is running: the `x-atlas-commit` header the
  live Worker puts on every answer (ADR 0005). It checks out exactly that commit and runs that
  commit's `harvest/parliament.py`, `harvest/publish.py` and `harvest/record.py`, with the
  bucket from that commit's `backend/worker_config.py production`.
- It refuses, and alerts, when the header is missing or is not a full commit id, when the commit
  is not on `main`, or when the commit has no Harvester.
- So a change to the Harvester reaches the live data only when the commit that holds it is
  released. The workflow file is still `main`'s: the three command lines it runs are the
  interface between `main` and the released commit and must not change without both instances
  in mind.
- Its schedule is staggered from pre-prod's, so the two never ask sansad.in at the same minute.
  The two instances never hold each other's key.

### Where rollback, the check record and the release of a held roster come from

The plan is an accepted document kept outside this repository, so a reader here cannot see that
it asks for these three. Each is required by it:

- **Rollback by one manual run, with kept manifests**: the plan's section 7.3.
- **The check record on the branch `harvest-log`**: the plan's section 5.6, and its step 2's
  done-when, "the first record is on harvest-log".
- **A real shrink of the roster clearing by itself after three runs on three different days**: the
  plan's section 6.3.

### Requests to government hosts

| | sansad.in | MPLADS portal |
|---|---|---|
| the pre-prod instance, a day | 2 | 0 |
| with a live instance too | 4 | 0 |

A day on which the host fails costs more attempts, never more than 5 for an instance: the first
request and its three retries, or the first request and then the second with its three. A manual
run adds 2. A rollback asks nothing.

### The first scheduled run, what it needs, and how it is stopped

The workflow starts running at the first 21:17 UTC after it is on `main`.

**If the key does not exist yet**, that run and every run until it does: fails in its first job
within a minute, saying `MP_HARVEST_R2_ACCESS_KEY_ID and MP_HARVEST_R2_SECRET_ACCESS_KEY are not
set` and where they are read from; asks sansad.in nothing; publishes nothing; and opens the
issue "Harvester: Parliament record is failing (pre-prod)", adding a comment each day after.
Disabling the workflow until the key is made avoids the daily comment.

**With the key in place**, the first run:

1. reads pre-prod's bucket once with the key and finds no manifest;
2. asks sansad.in its two questions from a GitHub runner and builds the three documents;
3. writes the three documents, the kept manifest and then `manifest.json`: five objects, about
   125 kB;
4. creates the branch `harvest-log` with the first record. No issue is opened, and one opened
   while the key was missing is closed.

Within five minutes pre-prod's MP pages name the sitting members, provided the merge's own
pre-prod deploy has gone through (it carries the Worker's new route and the page). If the deploy
has not gone through, the documents sit in the bucket unread and the pages are unchanged.

What it needs:

| | today |
|---|---|
| the bucket `election-atlas-docs-preprod` | exists |
| the secret `CLOUDFLARE_ACCOUNT_ID` in the GitHub environment `preprod` | exists (read from GitHub's API on 2026-12-30) |
| the secrets `MP_HARVEST_R2_ACCESS_KEY_ID` and `MP_HARVEST_R2_SECRET_ACCESS_KEY` in the same environment | **do not exist: the owner's one step, above** |
| a job token that may be granted `contents: write` and `issues: write` | granted in the file; a repository rule could still refuse |
| the branch `harvest-log` | does not exist; the job makes it |

It is stopped by `gh workflow disable harvest-parliament.yml`, or by reverting the merge. Either
leaves the last published roster in place. Deleting `data/mp/v1/manifest.json` from the pre-prod
bucket puts pre-prod's pages back to the 2024 winner.

### Who may ask the real host

The real host, sansad.in or the MPLADS portal, is asked by the scheduled job on a GitHub runner
(and by the probe workflow on a runner) and by nothing else; a laptop, a test or a validation
step gets a refusal. So does a request to any other host, with one named exception, below.

- The refusal is in `harvest/politefetch.py`, so every Harvester that uses it has it. A request to
  a host that is not this machine (127.0.0.0/8, ::1, localhost) is refused before any connection is
  made, and is not tried again, unless `GITHUB_ACTIONS` is `true` and `GITHUB_WORKFLOW_REF` names
  the workflow file that the calling script writes down as its own. No flag, argument or other
  variable turns it off or adds a host. The message says why and names the stand-in,
  `tools/mp_standin.py`; the script exits 1 having built nothing.
- GitHub documents both among its default environment variables ("Variables reference",
  https://docs.github.com/en/actions/reference/workflows-and-actions/variables, read 2026-12-30):
  `GITHUB_ACTIONS` is "Always set to `true` when GitHub Actions is running the workflow", and
  `GITHUB_WORKFLOW_REF` is "The ref path to the workflow. For example,
  `octocat/hello-world/.github/workflows/my-workflow.yml@refs/heads/my_branch`". The page says they
  "are available to every step in a workflow" and ties neither to what started the run, so a
  scheduled run and one started by hand have both. It also says a workflow cannot overwrite them.
- The older fetch scripts in `countries/IN/harvest/` do not go through `politefetch.py`, so this
  guard does not reach them. No workflow runs them, and this change leaves them as they are.
- `countries/IN/harvest/harvest-ac-boundaries.py` (ADR 0010) does go through it, for the
  current assembly maps, and is run by hand with no workflow of its own. The one host it asks that
  way, the map layer's, is therefore exempt: its name is written in `politefetch.py`
  (`ASKED_BY_HAND`) and matched exactly, so no subdomain and no look-alike passes. The harvester
  runs by hand as ADR 0010 describes, under the same gap, retries and client string.

## Consequences

- Pre-prod's MP pages name who sits, and say whose word that is and when it was read. The live
  site is unchanged until promotion: its bucket has no manifest, so its Worker answers 204 and
  its pages fall back.
- Every MP page view costs one more Worker request and one bucket read (the manifest), and with
  a roster one more of each for the roster, which the browser then keeps for a year.
- The date in the header is when the published roster was read. A day on which the list was
  checked and was the same publishes nothing, so the date does not move. It reads as "this is
  the list as of", which is true, and not as "last checked", which the page does not say.
- The job cannot write the live bucket: its key is not good for it, and its code refuses it.
  It needs a key made by the owner before its first useful run ("The credential").
- The job's `ready` and `publish` jobs name the GitHub environment `preprod`, which until now
  only `deploy.yml`'s job did, because the release gate reads that environment's newest
  deployment record. They say `deployment: false`, which GitHub documents as the way "to use an
  environment's secrets and variables without creating a deployment object". If that did not
  hold, a daily run would add a record the gate could read as a deploy. It is the first thing to
  look at after the first run (below).
- If the last write of a publish, the manifest's, gets no answer or cannot be read back, the run
  says it cannot tell which set is published, fails, and still records the publish, marked
  unconfirmed. After a daily publish the next run settles it either way. After a rollback it does
  not: the next scheduled run does not retry the rollback, and publishes what sansad.in says then,
  which undoes a rollback that did take effect. The alert says so, and that `rolled_back_to` in
  the manifest tells whether it did.
- Nothing deletes old objects. They are small, and a rollback needs them.
- The record on `harvest-log` is written only by a run that published, and the roster changes
  a few times a year. GitHub disables schedules in a public repository after 60 days without
  activity, and does not say whether a commit to a side branch counts. A merge to `main` resets
  the clock; if the schedule is ever disabled, `gh workflow enable` restores it, and the date in
  the header shows the gap.
- The sections below the header (the Parliament record, the fund) still come from the committed
  files and are still joined to the seat, not to the member. On a seat with a new member, or
  none, a committed record is the 2024 winner's. Two seats have a committed Parliament record
  today (Bathinda, Gorakhpur) and none of the seven seats above has a Parliament or a fund file,
  so no page shows such a mismatch now. The plan's steps 3 and 4 replace those files.
- `data/members/ls/2024.json` is still read, for the fallback only. With a roster the member's age
  comes from the seat's committed Parliament record, and only when that record has the same member
  number as the roster's sitting member.

## Where this differs from the plan, and why

| the plan says | built | why |
|---|---|---|
| two pull requests, readers then job | one | the brief for this step |
| `publish-preprod` then `publish-production` in one run; new Harvester code soaks one run | one instance, pre-prod's | the owner's answer of 2026-12-29 |
| the daily check makes 4 requests | 2 | the bills list and the question total feed step 3's documents; asking for them now would fetch what nothing reads |
| the publish job checks its publish through the pre-prod host with the service token | it reads each object back from the bucket | the job holds one key that does one thing; the token that passes pre-prod's sign-in would let it read all of pre-prod. The bytes read back are the bytes the Worker serves, and the Worker's side is covered by its own tests and by the sweep after each deploy |
| the job runs in a pre-prod environment | the GitHub environment `preprod`, with `deployment: false` | so that a daily run makes no pre-prod deployment record for the release gate to read |
| the publish uses the deploy token through wrangler | a key of its own, limited to pre-prod's bucket, through R2's S3 API | "The credential" |
| "nothing changed" is decided before publishing | in the publish job | the harvest job has no secret and cannot read the bucket |
| objects under `mp/v1/` | under `data/mp/v1/` | the bucket's keys are atlas-relative paths, as the bill PDFs' are, and the Worker serves a key at its own path |
| an object's name ends in its content hash | in the hash of its bytes; the content hash decides whether anything changed | two runs that fetch the same list at different times make different bytes; a name made from the bytes can never be written over with other bytes |
| a missing manifest is a failed request the page ignores | the Worker answers 204 | the sweep and the smoke check fail a page on any answer of 400 or above |
| the seat directory is kept and reused | recomputed each run, one to one or stop | a remembered pairing would hide a renamed seat; recomputing costs nothing |
| manifests kept 14 days, unnamed objects deleted | every manifest kept, nothing deleted | no delete is built before a run has been watched; the set is about 125 kB |
| more than 2% of seats failing publishes nothing | not applicable yet | step 2 has no per-seat document: the roster is one document, published whole or held |
| check B: the sweep fetches the member list itself and compares all 543 headers with it | the sweep compares each header with the published roster; the Harvester's tests cover list to roster | a sweep runs after every pre-prod deploy, so a request to sansad.in inside it would tie a deploy to a government host and add requests nobody budgeted. What this does not check is said below |
| a stale-data alert when sansad.in's question total runs ahead for 3 days | not built | the question total is step 3's |
| `data/members/ls/2024.json` is no longer read by the MP page | still read | the brief asks for today's behaviour as the fallback |
| kept manifests are served | not served | only the job reads them |

## What the tests show, and what only pre-prod can show

**Run for this change, on one machine, with no Cloudflare or GitHub write:**

- The daily check against a stand-in sansad.in (`tools/mp_standin.py`: made-up members for the
  map's real seats, with the list's real spellings and personal-kind fields to catch a leak):
  the two requests, their gap and client string, the three documents, a by-election, a vacancy;
  a sessions document that cannot be built beside a roster that is; and each way a run must stop
  with nothing built: a refused request, a failing one after its
  retries, HTML where JSON is expected, a list cut short, a missing field, a seat that cannot be
  paired, two sitting members, a document the gate refuses.
- The guard on the real host: refused with no runner variables, with another workflow's ref and with
  `GITHUB_ACTIONS` unset, nothing sent and nothing retried; allowed with both right, through an
  opener that sends nothing; this machine always allowed; the one exempt host allowed with no runner
  variables, through the same opener, and names that only look like it refused; both scripts, run
  with no runner variables, exit 1 with the message and try no connection.
- The publish job against a bucket in memory: a first publish, nothing changed, one document
  changed, the manifest last, a read-back that differs, an object already there with other
  bytes, a held roster and its release on the third day, the same count with other seats empty
  starting the count again, a roster published with the sessions unbuildable and the manifest's
  sessions entry left as it was, a manifest sent and not confirmed, a rollback and its refusals.
- The guard and the key: every other bucket name refused for all three commands before any
  request; a Worker config that binds another bucket for pre-prod, or the same one for live,
  refused; each missing secret named, with the deploy token present and unused.
- The S3 client (`harvest/r2s3.py`): its signatures against the two worked examples in AWS's
  Signature Version 4 documentation, which it reproduces to the digit; and against a stand-in
  for R2's S3 API whose key is limited to one bucket (`tools/r2_standin.py`), which works each
  signature out again: a whole publish through the real client, another bucket refused, a wrong
  secret refused, a missing object told from every other 404, a failure or an answer that is
  malformed or cut short retried, a write the
  bucket did and reported as failed.
- The logs of the three scripts over a normal day, a held and a released roster, a stopped run and
  an unpaired seat: none of the run's measured values is in them, and the record and the alert
  issue have them.
- The record job against a stand-in GitHub: the branch made, the record, the issue opened,
  commented on and closed, and that an issue somebody else opened is left alone.
- The workflow file, parsed: its triggers, that it is the only scheduled workflow, that the
  literal `preprod` reaches `worker_config.py`, that only the two steps that use the key hold
  it, that nothing names the `production` environment, the deploy token or the live bucket, and
  that `deploy.yml`'s job is still the only one that can make a pre-prod deployment record. The
  key-check step, run for real with no key, fails naming the secrets. `actionlint` 1.7.12
  accepts the file.
- The Worker's route in unit tests, and in local workerd with wrangler 4.152.0: pre-prod's
  Worker serves a manifest and a roster put in pre-prod's local bucket, and the live Worker over
  its own empty bucket answers 204.
- In a browser: the header from a made-up roster for a sitting member, a by-election, a seat with
  one former member and with two, Surat; a seat the roster lacks unchanged; the click from a
  state page; phone widths. And the sweep with a roster that agrees, one that names another
  member, one that lacks a seat, and one the host then refuses.
- Once, by hand, before the guard on the real host was built (a hand run is now refused), with two
  polite requests on 2026-12-29: the real session list and member list
  through the same code. 543 of 543 seats paired, 540 by name, 3 by spelling and none by being
  the last one left; 539 sitting
  members and 4 seats with none; three documents that pass the gate, of 71,889, 50,732 and 3,116
  bytes; no field of a row beyond the eight in any of them. The answers were not kept in the
  repository.

**Not shown until the first runs on pre-prod:**

- that a runner reaches sansad.in on this schedule. If a later probe or a run is refused, the
  run stops, publishes nothing and opens the issue; the pages keep what they have. Nothing in
  the job tries another route. The decision then is the owner's (the plan's Q4);
- that `environment: preprod` with `deployment: false` gives a scheduled job the secrets under
  that environment's branch rule, and adds no deployment record. GitHub's documentation says
  the secrets are given and no record is made; it does not say how the branch rule applies.
  Each job also checks that it is on `main`. **To look, after the first run:**
  `gh api 'repos/akshaydev17-portfolio-apps/election-atlas/deployments?environment=preprod&per_page=5'`
  must show no record made at the time of the harvest run. If it shows one, disable the
  workflow: the release gate must not read a harvest run as a deploy;
- that Cloudflare accepts a token limited to one bucket for these two requests, signed as this
  client signs them, and answers a missing object with 404 and the code NoSuchKey, as its S3
  API is documented to. The run's first job shows it before sansad.in is asked anything. Any
  other answer stops the run with nothing written, so a wrong reading of the documentation is
  loud and harmless;
- what R2 answers a bucket-limited token asked about another bucket. The stand-in says 403; the
  job never asks;
- that the job token may create `harvest-log` and open an issue under this repository's rules;
- the Worker reading a real bucket, and how soon after a publish a page shows it;
- how long the run takes on a runner, and what a year of it looks like.

**Not checked by anything:** that the published roster is today's member list. The Harvester's
tests show the code turns a list into the right roster, and the sweep shows the pages show the
roster; a run that fails is loud. A list that is wrong at its source, or a roster that has gone
stale behind a disabled schedule, is caught only by the date in the header.

## Alternatives considered

- **Commit the roster to the repository.** Rejected by the plan: a data change would be a merge
  and a deploy, and the ruleset on `main` blocks a job from committing there.
- **One workflow with an `environment` input, or a flag for the live instance.** Rejected: the
  owner asked for the live instance to be absent, not switched off.
- **The deploy token, through wrangler, in the `production` environment.** Built first, and
  replaced: it left the job holding a token that can write the live bucket, with only code
  between it and the live data.
- **The AWS CLI or an SDK for the S3 requests.** Rejected: two requests do not need a dependency
  whose defaults change under the job, and a status code is a firmer way to tell a missing
  object than a tool's wording.
- **An environment of the job's own for its key.** Better isolation from the other secrets of
  `preprod`. It is a GitHub setting, and so the owner's; noted in "The credential".
- **The sweep asking sansad.in.** Rejected above.
- **Serving the manifest as a static asset written at deploy.** Rejected: the data would change
  only with a deploy, which is what the plan set out to end.
