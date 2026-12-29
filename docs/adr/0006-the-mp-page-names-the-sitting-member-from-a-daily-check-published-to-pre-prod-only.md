# 6. The MP page names the sitting member from a daily check of the Lok Sabha's member list, published to pre-prod only

Status: Accepted when this change merges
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
   `roster`, or stops and builds none. Nothing is built from part of an answer.

2. **Only the public role is kept.** Of a member's row the check reads eight fields: member
   number, first and last name, party short and full name, state, seat and status. Nothing else
   of a row is stored, logged, put in the artifact or in a report. The answers themselves stay in
   a directory that is removed when the run ends. The run's log holds counts and seat ids, never
   a name.

3. **Seats are paired with the map on every run, one to one, or the run stops.**
   `harvest/seatmatch.py` pairs states by name, or by the set of their seats when the name
   differs; and seats by name, or by a spelling that is clearly the closest on both sides. The
   pairing is not remembered between runs. A list that does not pair with exactly the map's 543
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
   built, the publish job holds it, the run fails and the alert opens. The same roster seen on
   three different days is then published without a person.

7. **Three jobs, and the secret is in one step of one of them.** `harvest` has no secret and no
   write permission and hands on only the documents. `publish` runs in the GitHub environment
   `production` with `deployment: false` and gives the Cloudflare token to the one step that
   writes. `record` has the job token with `contents: write` and `issues: write` and nothing
   else.

8. **A record and an alert.** A run that published leaves one small file on the branch
   `harvest-log`: the manifest's time and hash, each document's hash before and after, the ids of
   the seats whose entry changed, and the run's address. A run that fails, or holds a document,
   opens the issue "Harvester: Parliament record is failing (pre-prod)", or comments on the open
   one; the first run that passes closes it.

9. **The Worker serves the manifest and the documents, and says 204 when there is no manifest.**
   `backend/src/mpdocs.js`, under `/elections/india/data/mp/`. The manifest is cached for five
   minutes, a document for a year. Anything else under that path is a 404 without the bucket
   being asked.

10. **The page reads the roster, and falls back to what it showed before.** With a roster: the
    sitting member's name as the list spells it, the party's full name as the list gives it, "per
    the Lok Sabha's member list, read <date>", and the 2024 result one line below, labelled as
    that. A seat nobody sits for: "No sitting member", who last held it and why, no monogram, no
    party. With no manifest, an unreadable one, or a roster with no entry for the seat: exactly
    the page of before. The party's colour and symbol are the atlas's only when the list's short
    name is an atlas party code letter for letter and the two full names agree; that holds for 11
    of the list's 42 parties, which between them seat 453 of the 539 sitting members.

11. **The sweep holds each page to the published roster.** A seat page that names a roster must
    show that roster's entry for its seat; once any page names one, every page must.

12. **Only the pre-prod instance exists.** `harvest-parliament.yml` runs daily at 21:17 UTC from
    `main` and writes `election-atlas-docs-preprod`. The bucket's name is read from the Worker
    config by the literal command `python3 backend/worker_config.py preprod`. The workflow has no
    input, matrix or variable that names an environment, `harvest/publish.py` names no bucket, and
    `harvest/record.py` knows one instance. `backend/test_workflows.py` fails the build if any of
    that changes.

### How the live instance is added at promotion (not built)

GitHub runs a schedule from the default branch's file, so "the released version" cannot be chosen
by where the workflow file lives. It is chosen inside the run:

- On the owner's word, a second file, `harvest-parliament-production.yml`, is added to `main` by
  a pull request. Until that file exists there is nothing to switch on.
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
  `harvest/record.py` gains the instance `production` in the same pull request.

### Requests to government hosts

| | sansad.in | MPLADS portal |
|---|---|---|
| the pre-prod instance, a day | 2 | 0 |
| with a live instance too | 4 | 0 |

A day on which the host fails costs more attempts, never more than 5 for an instance: the first
request and its three retries, or the first request and then the second with its three. A manual
run adds 2. A rollback asks nothing.

### The first scheduled run, what it needs, and how it is stopped

The workflow starts running at the first 21:17 UTC after it is on `main`. That run:

1. asks sansad.in its two questions from a GitHub runner and builds the three documents;
2. finds no manifest in `election-atlas-docs-preprod`, writes the three documents, the kept
   manifest and then `manifest.json`: five objects, about 125 kB;
3. creates the branch `harvest-log` with the first record. No issue is opened.

Within five minutes pre-prod's MP pages name the sitting members, provided the merge's own
pre-prod deploy has gone through (it carries the Worker's new route and the page). If the deploy
has not gone through, the documents sit in the bucket unread and the pages are unchanged.

It needs, and all of it exists today (read from GitHub's API on 2026-12-29, not created here):
the bucket `election-atlas-docs-preprod`; the secrets `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` in the environment `production`; and a job token that may be granted
`contents: write` and `issues: write`. The branch `harvest-log` does not exist and the job makes
it.

It is stopped by `gh workflow disable harvest-parliament.yml`, or by reverting the merge. Either
leaves the last published roster in place. Deleting `data/mp/v1/manifest.json` from the pre-prod
bucket puts pre-prod's pages back to the 2024 winner.

## Consequences

- Pre-prod's MP pages name who sits, and say whose word that is and when it was read. The live
  site is unchanged until promotion: its bucket has no manifest, so its Worker answers 204 and
  its pages fall back.
- Every MP page view costs one more Worker request and one bucket read (the manifest), and with
  a roster one more of each for the roster, which the browser then keeps for a year.
- The date in the header is when the published roster was read. A day on which the list was
  checked and was the same publishes nothing, so the date does not move. It reads as "this is
  the list as of", which is true, and not as "last checked", which the page does not say.
- The publish job holds the repository's one Cloudflare token, the same that `r2-upload.yml` and
  `d1-import.yml` hold, and that token can write the live bucket. What keeps the job to pre-prod
  is that nothing in it names the live bucket, and tests that fail if something does; it is not
  the credential. A token that can write only the pre-prod bucket, in an environment of its own,
  would make it the credential too. That is the owner's to create, and nothing here needs it.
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
- `data/members/ls/2024.json` is still read: for the fallback, and for the member's age when its
  row has the same member number as the roster's sitting member.

## Where this differs from the plan, and why

| the plan says | built | why |
|---|---|---|
| two pull requests, readers then job | one | the brief for this step |
| `publish-preprod` then `publish-production` in one run; new Harvester code soaks one run | one instance, pre-prod's | the owner's answer of 2026-12-29 |
| the daily check makes 4 requests | 2 | the bills list and the question total feed step 3's documents; asking for them now would fetch what nothing reads |
| the publish job checks its publish through the pre-prod host with the service token | it reads each object back from the bucket | the service token is in the `preprod` environment, which only `deploy.yml`'s job may use (the release gate reads that environment's deployment records). The Worker's side is covered by its own tests and by the sweep after each deploy |
| the job runs in a pre-prod environment | the GitHub environment `production`, `deployment: false` | the same reason, and the way `r2-upload.yml` and `d1-import.yml` already write pre-prod |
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
  and each way a run must stop with nothing built: a refused request, a failing one after its
  retries, HTML where JSON is expected, a list cut short, a missing field, a seat that cannot be
  paired, two sitting members, a document the gate refuses.
- The publish job against a stand-in bucket: a first publish, nothing changed, one document
  changed, the manifest last, a read-back that differs, an object already there with other
  bytes, a held roster and its release on the third day, a rollback and its refusals.
- The record job against a stand-in GitHub: the branch made, the record, the issue opened,
  commented on and closed, and that an issue somebody else opened is left alone.
- The workflow file, parsed: its triggers, that it is the only scheduled workflow, that the
  literal `preprod` reaches `worker_config.py`, that secrets reach one step, that nothing names
  the live bucket. `actionlint` 1.7.12 accepts the file.
- The Worker's route in unit tests, and in local workerd with wrangler 4.152.0: pre-prod's
  Worker serves a manifest and a roster put in pre-prod's local bucket, and the live Worker over
  its own empty bucket answers 204.
- In a browser: the header from a made-up roster for a sitting member, a by-election, a seat with
  one former member and with two, Surat; a seat the roster lacks unchanged; the click from a
  state page; phone widths. And the sweep with a roster that agrees, one that names another
  member, one that lacks a seat, and one the host then refuses.
- Once, by hand, with two polite requests on 2026-12-29: the real session list and member list
  through the same code. 543 of 543 seats paired, 540 by name and 3 by spelling; 539 sitting
  members and 4 seats with none; three documents that pass the gate, of 71,889, 50,732 and 3,116
  bytes; no field of a row beyond the eight in any of them. The answers were not kept in the
  repository.

**Not shown until the first runs on pre-prod:**

- that a runner reaches sansad.in on this schedule. If a later probe or a run is refused, the
  run stops, publishes nothing and opens the issue; the pages keep what they have. Nothing in
  the job tries another route. The decision then is the owner's (the plan's Q4);
- that `environment: production` with `deployment: false` gives a scheduled job the two secrets
  under that environment's branch rule, and adds no deployment record. GitHub's documentation
  says the secrets are given and no record is made; it does not say how the branch rule applies.
  Each job also checks that it is on `main`;
- that the token may read and write objects in the pre-prod bucket through `wrangler r2 object`,
  and that wrangler 4.151.1 words a missing object as 4.152.0 does. Any other wording stops the
  run with nothing written, so a wrong guess is loud and harmless;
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
- **A token for the pre-prod bucket only.** Better, and not ours to create. Noted above.
- **The sweep asking sansad.in.** Rejected above.
- **Serving the manifest as a static asset written at deploy.** Rejected: the data would change
  only with a deploy, which is what the plan set out to end.
