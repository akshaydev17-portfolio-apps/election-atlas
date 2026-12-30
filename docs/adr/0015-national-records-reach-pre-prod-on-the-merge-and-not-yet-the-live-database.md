# 15. National records reach pre-prod on the merge, and not yet the live database

Status: Accepted when this change merges. Adds, to
[ADR 0006](0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md),
a second import that only pre-prod runs, and therefore an exception to its decision 1 ("imports, in
both environments, by one step"). Adds, to
[ADR 0008](0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md),
the national manifests to the data pin, the national import's files to the recipe, and one case in
which a deploy that copied leaves no record. Numbers 11 to 14 are taken by changes not yet merged.
Date: 2026-12-30

## Context

A second country's result does not come from the pinned github.io commit. It is a *national record*:
one election of one country's national house, built by that country's harvester from official files,
never committed, kept in R2 under its sha256 and named by a committed manifest
(`countries/<CC>/inputs/manifest.json`). `backend/d1/ingest.py` does not read it. A new country
should be seen on pre-prod before anything of it is written to the live database.

## Decision

1. **`deploy.yml` has a step, run for pre-prod only, that imports every national record a manifest
   names and the twin does not hold**, after the migrations and the document import. A merge alone
   therefore shows the country on pre-prod.
2. **The same step puts the record in the pre-prod bucket when it is not there**, by running the
   harvester with `--reproduce`: the official files must be the very bytes the manifest names, or
   nothing is put. After that the record comes from R2 and no official host is asked.
3. **A release runs no national import.** It applies the commit's migrations, so the live database
   gets the country and publisher rows, and `/elections` there does not list the country. Taking a
   national record live needs a further change (removing the step's condition, and the pre-prod
   resource names it relies on are already the environment's own). That is left to whoever decides
   the country may go live.
4. **A record that cannot be brought is a warning.** A publisher's host that does not answer, or
   serves other bytes, must not stop pre-prod, and with it every release of unrelated changes.
   Nothing is imported, the deploy goes on, and the step that records the twin's state does not
   run, so the next deploy copies the live database and tries again. A record that fails its gates,
   or an import D1 does not complete, fails the job as a document's does.

## Consequences

- Until the record is first in the pre-prod bucket, a host that stays unreachable costs one copy of
  the live database on every pre-prod deploy (the guard on rows written still bounds it).
- The guard's plan of rows written does not count the national record (an estimated 8,534 rows for
  the United Kingdom's).
- A national record's content cannot change under the same path, as for a document (ADR 0006): a
  changed manifest is a reason to copy, and on a twin whose live database holds the old record the
  import would skip it.

## What the tests show, and what only real runs can show

`backend/test_workflows.py` runs the step over local SQLite and a stand-in for wrangler, with the
committed excerpt of a record and the harvester stood in for. `backend/d1/national_proof.py` shows
that an import adds rows and changes none. No test asks an official host, R2 or D1. Only real runs
can show that a GitHub runner can fetch the official files, that Python on the runner builds the
manifest's bytes from them, that the deploy token may write and read objects of the pre-prod
bucket, and that D1 accepts the file.
