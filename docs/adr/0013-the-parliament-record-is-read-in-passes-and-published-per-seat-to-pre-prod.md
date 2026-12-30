# 13. The Parliament record is read in passes, published per seat to pre-prod, and replaces a file collected by hand only when whole

Status: Accepted when this change merges. Extends
[ADR 0011](0011-the-mp-page-names-the-sitting-member-from-a-daily-check-published-to-pre-prod-only.md),
whose instance, key, guard, jobs, record and alert it keeps, and replaces its decision 1 (the
daily check is now four requests), its table of requests to government hosts, and what it lists
as not built for the question total.
Date: 2026-12-30

## Context

The MP page showed a Parliament record for two seats, from files collected by hand (Gorakhpur,
Bathinda). This is step 3 of the accepted MP-jobs plan (kept outside this repository): every
sitting member's questions, attendance and private members' bills, from sansad.in.

The plan measured, on 2026-12-28: the bills of a Lok Sabha come in one list; a sitting date's
attendance register comes in one request for all members; a member's questions come by member
number; and bills name their member in words only. It listed 166 sitting dates of the 18th Lok
Sabha and about 36,000 questions.

## Decision

1. **The daily check is four requests**: sessions, members, private members' bills, question
   total. It builds `seats`, `sessions`, `roster` and `bills`.

2. **Passes, decided from those answers and the published manifest.** A session pass while the
   latest session is on and for 3 days after, or when the question total moved, or a seat has a
   new member: each sitting member's questions of that session, and the session's registers. A
   full pass every 28th day of the calendar, with `full`, and for any seat whose published
   earlier sessions are not that member's: whole lists and every register. No Lok Sabha, session
   or date is written in the code. The harvest job holds no key, so `ready` hands it the
   published manifest, whose entries say what each document covers.
   A failed seat or register is not remembered, and no state is added for it. A session pass asks
   again for the latest session only. A whole list, or the earlier register, is asked for again
   when what is published of the earlier sessions is not what is called for, on a 28th day, or
   with `full=true`. So outside a session with the total unchanged, one published before that
   failed on a full pass is not retried by the following days' runs.

3. **Documents.** `attendance.open` and `.past`, `questions/<seat id>.open` and `.past`, `bills`
   and `question-total`, under ADR 0011's naming and publishing rules. A question is kept as
   number, subject, ministry, type, date, session and the official link: no text of a question
   or an answer, and no other member's name. A bill is attributed only when the name on it is
   exactly one member's, with or without the title.

4. **A part that fails stops that part only.** The sound parts are published, the publish job
   fails and the alert says why. More than 11 seats failing in one run hands on no seat's
   questions. A document with fewer questions in a session, or fewer rows on a sitting date,
   than the one published is held until it has been built on three different days. A seat's held
   entry is dropped once the roster shows it has no sitting member. When more
   than 11 seats have a document held or not built, no seat's document and no new question total
   is published. The accepted plan's rule "3 days behind, even if every run was green" is met
   differently: any run that fails to hand on a moved total fails its job and alerts that same
   day, and that includes a question total the publisher holds back (a held document makes the
   publish exit 1). In a run that does not hand on the new total, with a session on, the total
   ahead of the published one, and that one last read or changed 3 or more days ago, the alert also
   carries a line saying so.

5. **Only a runner asks the real host**, by ADR 0011's guard in `harvest/politefetch.py`, which
   the passes use unchanged.

6. **The page shows each section from its own document**, only for the member the roster says
   sits. A section whose document cannot be read says it is not available right now.
   Where no bill in the list is matched to the member, the page says that and gives no count.
   It says there is no question on record only when every questions document the manifest names for
   the seat was read.

7. **No release takes a record off a page.** The two files collected by hand stay in the
   repository, with their script (`data/parliament/`,
   `countries/IN/harvest/fetch-sansad-record.py`). A page shows a seat's file where this
   environment has no published record for the seat: the live site, until the job is promoted.
   With a roster the file is shown only when its member number is the sitting member's. Such a
   seat switches to the published record only once the member's questions and attendance are
   both published, earlier sessions and latest: a run that published only the bills must not
   replace 156 days of attendance and the questions with two sections saying "not available".
   **Removing the files and the script is a follow-up, done only after the job's documents are
   on the live site.** The plan's step 3 removes them in the same change; this differs.

8. **The sweep counts each page's figures again** from the documents the page names. Once any
   page names record documents, a seat with a sitting member whose page shows no record at all
   is a failure; a page still showing its file is not.

9. **A rollback puts back the roster or the record, not the whole manifest.** The manifest is
   shared: with another Harvester's entries in it (the fund record's, built beside this), putting
   back a whole kept manifest would undo them, and putting the roster back would undo the record.
   `harvest/publish.py --rollback-to … --only <name>` (repeatable) puts back the documents of
   those names and leaves every other entry as the current manifest has it; one of those names
   that the kept manifest does not have is taken out. The workflow passes the names from its
   input `rollback_of`: `roster` (the default: `seats`, `sessions`, `roster`) or `record`
   (`bills`, `question-total`, `attendance`, `questions`). This replaces what ADR 0011 says a
   rollback writes back. A run without `--only` still restores the whole manifest, and is run by
   no workflow.

## Consequences

- **Requests to sansad.in**, for the pre-prod instance: 4 on a day with no pass; about 550 with
  a session pass; about 710 with a full pass today. None to the MPLADS portal. A live instance
  would double each.
- **The bucket** holds about 1,100 current documents after the first full pass, tens of
  megabytes (the plan's estimate of 45 MB for the questions). Superseded ones are not deleted,
  so it grows through each session.
- **Each MP page** reads up to five more documents. The manifest, about 330 kB with that many
  entries, is read by every MP page view.
- **The sweep** after a pre-prod deploy asks about 4,000 more requests and, keeping no cache,
  several hundred megabytes more. Estimated from document sizes, not measured.
- A seat with a file and a failed member document keeps showing the file, with its older
  figures, until the next good run.

## What the tests show, and what only pre-prod can show

The tests run against a stand-in sansad.in with made-up members (`tools/mp_standin.py`), a
bucket in memory and a stand-in GitHub, in the shapes read on 2026-12-30: what a day calls for,
what each pass builds, what each fault stops, the publish and the alert, the Worker's route, the
page's three sections and its fallback in a browser, and the sweep's counting.

Only the first scheduled runs on pre-prod can show: that a runner gets about 550 and 710
answers without being refused; how long a pass and a first publish of about 1,100 objects take
(the job limits are 170 and 60 minutes); that the real lists keep the shapes the stand-in has,
for every member and not only those sampled; the real size of the documents and the manifest;
and that the counts match what sansad.in's own pages show for a member.
