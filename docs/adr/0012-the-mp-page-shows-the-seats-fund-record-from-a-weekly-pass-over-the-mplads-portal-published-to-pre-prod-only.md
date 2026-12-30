# 12. The MP page shows the seat's fund record from a weekly pass over the MPLADS portal, published to pre-prod only

Status: Accepted when this change merges. Supersedes what
[ADR 0011](0011-the-mp-page-names-the-sitting-member-from-a-daily-check-published-to-pre-prod-only.md)
says of the whole repository, which stays as it was written: that the tool's `uses:` lines are
eleven in five workflow files (decision 9 here adds the twelfth, in a sixth file), that three jobs
of any workflow may write anything on GitHub (decision 9 makes a fourth, the fund's `record`),
that `harvest-parliament.yml` is the only scheduled workflow (there are now two), and its
consequence that the fund section comes from committed files (decision 14: only where no document
is published).
Date: 2026-12-30

## Context

The MP page's fund section read a file committed under `data/mplads/`, fetched by hand with
`countries/IN/harvest/fetch-mplads.py`. 82 seats had one: Uttar Pradesh's 80, fetched on
2026-09-13, and Bathinda and Gurdaspur. The other 461 pages said the record had not been added.
A file was joined to its seat by the spelling of the seat's name, held one member's figures with
nothing saying which member's, carried no source block and passed no gate. The page called it
"this member's MPLADS record" whoever sat for the seat by then.

This is step 4 of the accepted MP-jobs plan (2026-12-28, kept outside this repository): a
scheduled Harvester reads the eSAKSHI MPLADS portal and publishes a fund document for every seat.
It is built on the path ADR 0011 made for the roster: the same polite fetcher, publish, check
record, alert, key and guard. The plan's step 3, the Parliament record, was being built at the
same time by other hands from the same base.

What was known when this was built:

- The portal answers POST requests only, at `https://mplads.mospi.gov.in/rest/PreLoginDashboardData/`,
  each kind of request at one address, differing in its body. An answer is JSON sent as
  `text/plain;charset=ISO-8859-1`. The header is wrong about the text, which is UTF-8 around lone
  Latin-1 bytes (the no-break space before an amount): the Harvester and the probe read an answer
  as UTF-8, and as Latin-1 only where the bytes are not UTF-8. The committed `data/mplads` files
  were read as Latin-1 and keep their garbled characters; a seat's page shows them until the
  weekly pass has published that seat.
- A sample of the portal was read once for this change, on 2026-12-30: 87 requests ("Requests to
  government hosts" below). It read the three lists, all 36 states' seat lists, and six seats in
  full: Nagaon, Surat, Wayanad, Nanded, Bathinda and Basirhat.
- In that sample every state's seats paired one to one with the map's: 543 of 543, 517 by name
  and 26 by a spelling that differs (the portal writes Nagaon as NOWGONG and Bathinda as
  BHATINDA).
- The six seats had 7 member rows. Nanded had two, one with nothing in the current term. Nagaon
  had one, in a name that is not the name the Lok Sabha's member list has for the seat's sitting
  member. Basirhat, which the plan gave as its example of a seat with no record, had one with 23
  works: the portal had moved since the plan was written.
- A member row's works carry their own member name and term dates. In all seven rows the tile's
  count of works recommended was the number of works its report listed.
- One probe from a GitHub runner (`harvest-probe.yml`, 2026-12-29) got its six answers from the
  portal. That is 6 requests, not 3,850.

## Decision

1. **A weekly pass, every seat, one request at a time.** `harvest/fund.py` asks the portal for
   its states, its terms and its chart names (3 requests); each state's seats (36); each seat's
   member rows (543); and for each member row the tiles, each chart and the works recommended (6
   with the portal's four charts). About 3,850 requests, through `harvest/politefetch.py` under
   ADR 0011's rules: one at a time, 1.5 s apart, one client string, a request retried after 30,
   60 and 120 s when it got no complete answer or 408, 429 or 5xx and not when the host refused
   it, and nothing more sent to the host after five failed requests in a row. Nothing is kept by
   hand: the states, seats, member rows, term and chart names are the portal's lists of that run.

2. **One document a seat, named by the map's seat id.** A seat's document holds every member row
   that has anything in the term as an *account*: the name the portal gives the row, the name and
   term dates its works carry, its five figures, its charts and its works. Rows with nothing in
   the term are listed by id and name. A seat with no account still has a document, because that
   the portal has no record for the seat is a fact the page states. Accounts are never added
   together, and **nothing in a document says who sits for the seat**: that is the roster's.

3. **The term is the portal's own.** The highest "Nth Lok Sabha" in the portal's list of terms.
   The plan matched it to the Lok Sabha number sansad.in gives; that would make every fund run
   ask a second government host, or depend on the other Harvester's document, to learn a number
   the portal lists itself. The term asked for is checked against each answer: tiles that are
   about another term fail the seat.

4. **The gate learns what a POST source is.** A source block may carry
   `request: {method: "POST", body}`. `harvest/common.py` keys the fetch cache by address, method
   and body, and `harvest/validate.py` checks the answer under that key and refuses a `request`
   that is malformed. A document with no `request` is checked as before. Every fund document
   names each answer it was built from this way and passes the gate before it leaves the
   harvest job.

5. **One seat does not stop another.** A seat is not built, and is recorded with its reason,
   when a request for it failed, an answer is not the JSON expected or lacks a field the document
   is built from, the works listed are not as many as the tile says, an answer is about another
   seat, term or chart than the one asked for, or the gate refuses the document. So is every seat
   of a state whose seat list could not be read or does not pair one to one with the map's. The
   whole run stops, with nothing built, only when the three lists cannot be read, a state that
   was read cannot be placed on the map, or no seat at all could be built.

6. **The record is a set: an index the manifest names, and a part for each seat.** 543 entries
   of one kind in the manifest would be read by every MP page for every section. So the manifest
   names one fund document, the *index* (`fund.<12 hex>.json`), which names each seat's *part*
   (`fund/<seat id>.<12 hex>.json`) with its content hash and its number of works
   (`harvest/sets.py`). A part, like every document, is named by its own bytes and never written
   over. The harvest job cannot read the bucket, so the publish job composes the index.

7. **What is published, seat by seat.** A seat whose part says what the published one says keeps
   its entry: a run that finds nothing new writes nothing. A seat that failed keeps its entry. A
   seat whose record shrank as a fund record does not by itself (from works to none, or by more
   than one work in ten) is *held* and keeps its entry until the same count has been seen on
   three different days. When more than 11 seats (2% of 543) failed or are held in one run,
   nothing of that run is published. Any failed or held seat fails the run and alerts. An index
   older than 15 days while runs pass alerts too.

8. **Two Harvesters, one manifest.** A publish changes only the entries of the kinds its own
   Harvester builds and keeps every other entry and held note. It reads the manifest again just
   before writing it and takes the other kinds as they then are. A rollback of the fund
   (`harvest/publish.py --rollback-to … --only fund`) puts back the fund entry of a kept manifest
   and leaves the rest of the current one alone, so it does not undo a roster published since.
   A kept manifest from before the fund was first published names no fund document, and going
   back to it takes the fund entry out. A rollback of `harvest-parliament.yml` likewise takes
   only its own kinds: the roster's (`--only roster --only seats --only sessions`, the default) or
   the Parliament record's (`--only bills --only question-total --only attendance --only
   questions`), so neither undoes a fund record published since. Like a publish, a rollback reads
   the manifest just before writing it and takes the other kinds as they then are.
   A held document of another Harvester no longer fails this one's run.

9. **`harvest-fund.yml` is `harvest-parliament.yml` but for what is the fund's.** The same four
   jobs, the GitHub environment `preprod` with `deployment: false` on the two jobs that use the
   key, the same two secrets, the same guard that refuses any bucket but pre-prod's, no
   production secret, no database. Its own: the name, the schedule (Saturday 20:43 UTC), the
   concurrency group, the Harvester it runs, the time limits (240 minutes for the harvest job,
   which stops itself at 225; 30 for the publish), `--only fund` on the rollback and
   `--harvester fund` on the record. It also lacks what only the first Harvester has: the `full`
   and `rollback_of` inputs and the hand-over of the published manifest to the harvest job.
   `backend/test_workflow_fund.py` runs the rules of the first workflow over it, leaving out or
   rewriting those that do not apply, and compares the two files job for job and step for step.
   Its tool line is `check-env@v9.0.0`, the twelfth.

10. **The public log says what happened, not how much, and not where.** The scripts print each
    kind of request with its status and attempts, each check by name, and whether the set was
    published, kept, held or refused. No count, size or seat is printed: a failing seat is in
    the report, which reaches the `record` job as an artifact, and a person reads it in the
    alert issue "Harvester: Fund record is failing (pre-prod)" and in the check record on
    `harvest-log`. Those hold counts, seat ids and the portal's names of states and seats, and
    never the name on a member row.

11. **The Worker serves a seat's part.** `GET /elections/india/data/mp/v1/fund/<seat id>.<12 hex>.json`
    from the bucket, cached for a year as immutable; nothing else under `fund/`.

12. **The page shows each account under the portal's name, and the roster only chooses the
    words around it.** The page reads the manifest, the index it names and the one part the index
    names for the seat. With the roster's sitting member and the account's name the same words
    (titles and anything in brackets aside, in any order): "Fund record of *name*, the sitting
    member." Otherwise both names are printed: "Fund record of *name*, as the eSAKSHI MPLADS
    portal names the member. The sitting member, per the Lok Sabha's member list, is *name*."
    A seat nobody sits for, a seat with no roster entry, a document with no account, a seat the
    index has no entry for and a document that could not be read each have their own sentence
    (the README, "The fund record"). Two accounts are shown one at a time. Names are compared
    word for word, never by likeness, and one name holding every word of the other is not the
    same name.

13. **The sweep holds each page to the published index**, as it holds the header to the roster:
    the document the entry names, as many works, a record or the portal's having none; "not
    added" where the index has no entry; a page that could not read what the index names is a
    failure. It asks the portal nothing.

14. **The committed record stays, as the fallback.** A page shows the published document for its
    seat when its environment has one. When it has none, or the manifest's index or the seat's
    document cannot be read, it shows the record committed under `data/mplads/`, as it did before
    this change, for the seats that have one. No release takes a record off a page that shows one
    today. **Removing `data/mplads/`, `countries/IN/harvest/fetch-mplads.py` and the `mplads` lists
    is a follow-up, done only after the job's documents are on live.** The step as planned removed
    them here.

15. **Only the workflow's job asks the portal.** `harvest/fund.py` refuses any host that is not this
    machine unless GitHub's own values say it is `harvest-fund.yml`'s job on a GitHub-hosted runner.
    A tool that runs the command while checking a change sends nothing. The shared guard
    in `harvest/politefetch.py` (ADR 0011) refuses the same, by the workflow's name, before a connection is made; the
    entry-point check also asks for a GitHub-hosted runner and ends the run before anything is read.

### Requests to government hosts

| | sansad.in | MPLADS portal |
|---|---|---|
| the fund's pre-prod instance, a week | 0 | about 3,850, in one pass |
| with a live instance too | 0 | about 7,700 |
| a manual run | 0 | one more pass |
| a rollback | 0 | 0 |
| any test, the CI run, the validation of this change | 0 | 0 |

A failed request costs up to three more attempts; after five failed requests in a row the run
sends nothing more.

**Sent while building this change:** 87 requests to `mplads.mospi.gov.in`, on 2026-12-30 between
05:23:45 and 05:26:35 UTC, from a laptop in India, one at a time with 1.5 s after each answer,
under the atlas's client string: the 3 lists, 36 states' seat lists, 6 seats' member rows, and
for each of their 7 rows the tiles, 4 charts and works. Every one was answered 200; none was
refused, redirected or retried. Before them, two TLS handshakes with the host at 05:23:22 and
05:23:40 that sent no request (a certificate bundle that did not verify, and the check of it).
No request was sent to sansad.in. The answers are kept outside this repository; the tests use
made-up answers in the portal's envelopes (`tools/fund_standin.py`).

### The first scheduled run, and how it is stopped

The workflow starts at the first Saturday 20:43 UTC after it is on `main`. Without the key
(ADR 0011, "The credential") it fails in its first job and asks the portal nothing. With it, the
first run writes one object for each seat it built, the index, a kept manifest and
`manifest.json`: by the sample's 517 bytes a work, tens of megabytes, each object written and
read back. `gh workflow disable harvest-fund.yml` stops it.

**If the first publish is wrong**, it is taken back without touching the roster: disable the
workflow, then run it by hand with `rollback_to` set to a manifest kept from before the fund was
first published (any the roster's publishes kept). That manifest names no fund document, so the
fund entry is taken out of the current manifest and every other entry is left as it is; the
pages then show the committed record, or say the seat's has not been added. Nothing is deleted, and the next pass publishes
the fund again. If the fund was published before any roster, there is no such manifest: deleting
the one object `data/mp/v1/manifest.json` then takes every MP document off the pages, and the
next daily roster run publishes the roster again.

## Consequences

- **The live site keeps the fund record it shows today, with its faults.** It has no fund index, so
  it goes on showing the committed files, which name no member, carry no date and may be an earlier
  member's. Those faults end where the job has published, and on live only when it is promoted.
- **A published document can say less than the committed file.** Where the portal has no account
  for a seat in this term, the page says so and does not show the older figures.
- Every MP page view with a fund record published costs two more requests after the manifest:
  the index (the browser keeps it for a year) and the seat's part.
- The fund section no longer says "this member's". It says the name the portal gives, and what
  the roster says of the seat.
- The date on the fund section is when the seat's published document was read. A seat that did
  not change keeps its date, so dates differ from seat to seat.
- A seat's document can be large (Bathinda's, in the sample, is 228 kB for 483 works). It is
  read only by that seat's page.
- Nothing deletes old parts. A week in which most seats change writes most parts anew, so the
  bucket grows by up to the whole set each week: by the plan's figure about 63 MB, against the
  10 GB the plan gives as R2's free storage. No delete is built before a run has been watched;
  this needs a decision within months, not years.
- The two Harvesters' publishes can still collide: see what is not shown, below.

## Where this differs from the plan, and why

| the plan says | built | why |
|---|---|---|
| the term is found by matching the Lok Sabha number sansad.in gives | the highest "Nth Lok Sabha" in the portal's own list | decision 3 |
| "Fund record of {name}; the portal has no record yet for the sitting member" | both names, and no statement that the portal lacks the sitting member's record | two publishers spell one member two ways; when they do, the plan's sentence is false. The built sentence is true either way |
| "same person: shown as the member's fund record", decided by comparing names | the same words only, in any order, titles and brackets aside | a looser rule first written here took a name holding every word of another for the same person; a member who follows a parent into a seat can carry the parent's whole name |
| `data/mplads/`, `fetch-mplads.py` and the two lists removed | all kept | decision 14: the live site has no fund job yet, and removing them would take 82 seats' records off it |
| the fund job's timeout is 3 h | 240 minutes, and the Harvester stops itself at 225 | the sample's 87 requests took 170 s, about 2 s each with the gap, which puts the pass a little over 2 h before any retry, and each failed request can add three and a half minutes of waits; a run cut off by the timeout would publish nothing |
| `fund/{seat id}` entries in the manifest, about 40 kB | one index document the manifest names | decision 6 |
| check C: after a publish, totals are compared with the portal's again for a sample of 30 seats | every seat's works are counted against its tile inside the harvest; the publish reads each object back from the bucket | the count is checked for all seats from answers already fetched, and the sample would be 60 more requests a run for what the harvest has just read |
| the sweep compares the fund section with portal tiles fetched for a sample | the sweep compares every page with the published index | ADR 0011's reason: a sweep runs after every pre-prod deploy and must not tie a deploy to a government host |
| objects that no kept manifest names are deleted | nothing is deleted | as ADR 0011; and see Consequences |
| a section that cannot be read says "not available right now" | "This seat's MPLADS record could not be read right now. Reload the page to try again." | the same meaning, with what to do |

## Files this change shares with the other steps

The Parliament-record step (ADR 0013) was built from the same base and merged first; this change
was then rebased onto it. Beyond its own new files, this change touched: `harvest/common.py`,
`harvest/validate.py`, `harvest/seatmatch.py`, `harvest/publish.py`, `harvest/record.py`,
`tools/test_harvest_publish.py` (one count), `backend/src/mpdocs.js`, `backend/src/test_index.mjs`,
`backend/test_workflows.py`, `frontend/lib/mp.ts`, `frontend/lib/mp.test.ts`,
`frontend/components/MpView.tsx`,
`frontend/smoke.test.mjs`, `frontend/sweep/mp-pages.mjs`, `frontend/sweep/mp-pages.test.mjs`,
and `README.md`.

## What the tests show, and what only pre-prod can show

**Run for this change, on one machine, with no request to a government host and no Cloudflare or
GitHub write:**

- The gate's `request` field: a POST source checked against the answer cached under its address,
  method and body; a malformed `request`, another method, another body or another host refused.
- The pass against a stand-in portal (`tools/fund_standin.py`: made-up rows, works and amounts in
  the portal's real envelopes, for the map's seats under the portal's real spellings): the
  requests, their order, gap and client string; a seat with one account, with two, with a row
  that has nothing in the term, with no row; and each way a seat fails alone: a request refused
  or failing after its retries, HTML where JSON is expected, a missing field, works that do not
  match the tile, an answer about another seat, term or chart, a document the gate refuses, a
  state that cannot be read or paired. And each way the run stops with nothing built.
- The publish against a bucket in memory: a first publish, nothing changed, one seat changed,
  a failed seat keeping its part, a shrunken seat held and released on the third day, more than
  11 seats failing and nothing published, the stale index, the manifest of another Harvester
  kept and re-read, a rollback of the fund alone.
- The logs of the scripts over those runs: no measured value and no seat in them, and the
  report, the record and the alert issue have them; no member row's name in any of the three.
- The workflow file, parsed, under every rule of the roster's workflow, and compared with it
  step for step, by its parsed commands.
- The Worker's route for a part in its unit tests.
- In a browser (`frontend/smoke.test.mjs`, over the assembled site and a made-up published set):
  each wording, two accounts kept apart and switched, a document the host does not hold, a seat
  with no entry. The fallback and the switch: a seat with a committed record shows it while
  nothing is published or the published document cannot be read, and the published one once it
  is. And the sweep's tests: every page held to the index, and each way a page can
  disagree with it.
- Once, offline: the 87 saved answers replayed through the finished Harvester from a local
  server. The six seats built and passed the gate and the publish job's own load; the other 537
  failed for want of their answers, as they should.

**Not shown until the first runs on pre-prod:**

- **that a runner is answered for a whole pass.** The probe is 6 requests to the portal; the
  pass is about 3,850 over two hours, from a datacentre address. A block shows as refused
  requests, five in a row stop the run, nothing is published and the issue opens;
- how long the pass takes, and so whether 225 minutes is enough. The estimate rests on 87
  requests from a laptop;
- how many seats fail on the portal's real answers. Six seats were read in full. A field the
  other 537 hold differently fails those seats alone, and more than 11 of them publish nothing:
  the first run may publish nothing and say why. That would be the code being strict on a shape
  it has not seen, to be read in the alert issue and fixed, and not an emergency;
- how many seats the roster and the portal name in different words, and so how often the page
  prints both names for one person. The wording is true in either case; the count is unknown
  because this change sent sansad.in nothing;
- how many seats have no account, a former member's alone, or two;
- the publish of some 545 objects with a key limited to one bucket, inside 30 minutes;
- `deployment: false` and the branch rule for a second scheduled workflow (ADR 0011's check
  applies to this one's runs as well);
- **two publishes in the same instant.** By their schedules the fund's publish falls more than
  an hour after the roster's on a Saturday, but a manual run or a schedule GitHub starts late
  can bring them together. Each reads the manifest again just before writing it, which leaves
  the moment between that read and the write. A roster published in that moment is dropped from the manifest until
  the next daily run publishes it again; the reverse drops a week's fund publish until the next
  pass. R2 offers a conditional write that would close this, and one concurrency group shared by
  the two publish jobs would too. Neither is built: the second edits the roster's workflow,
  which is another change's file.

**Not checked by anything:** that the portal's figures are right, or that a published record is
this week's. A run that fails is loud; a portal that is wrong at its source is not.

## Alternatives considered

- **Remove `data/mplads/` now,** as the step was planned. Rejected: the live site has no fund job,
  so the next release would take 82 seats' records off it.
- **The portal's state-wide report in place of per-member requests.** Rejected by the plan
  (its section 14).
- **543 fund entries in the manifest.** Rejected in decision 6.
- **Stop the whole run on any seat's failure,** as the roster stops on any failure. Rejected: one
  malformed row would withhold every seat's record for a week.
- **Match a member across the two publishers by likeness of name.** Rejected: the page does not
  need to know, and a wrong match would put one person's money under another's name.
