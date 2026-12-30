# 9. The tool moves to v9.0.0 before the first versioned release

Status: Accepted
Date: 2026-12-30

## Context

ADR 0007 put the workflows on the `portfolio-app` tool's actions at `v8.0.0` and gave the commands
that record `v1.0.0` and the six lines from before versions. On 2026-12-29 those commands were
run on pre-prod with `v8.0.0`. `flags release`, seconds after `flags before-notes`, read the
release record as it was before the first command's write and wrote it back without the six
lines. Workers KV can answer a read with what a key held before its last write. The lines were
put back by running `flags before-notes` again. (That is the account given to this change. The
store was not read for it.)

The tool's `v9.0.0` answers that class of fault (its README, "A read of the store can be behind a
write"): every write of a document also goes to a copy that is written once, a command reads the
newest copy when the key answers with an older document, and a command that writes reads its
write back before it says it is done. It is a major version because commands now refuse, with
exit 1, where `v8.0.0` went through. It asks that everything that writes a store be on it.

The atlas has released no version yet. `v1.0.0` waits for this move.

## Decision

1. **Every `uses:` line of the tool names `@v9.0.0`.** The same ten lines over the same eight
   actions. The tool's "Moving an app from version 8 to the next major version" asks for nothing
   else of an app, and that was checked against the two tags: between `v8.0.0` and `v9.0.0` no
   file under `actions/` changed, so no input was removed, renamed or added, and the provider
   file (`backend/src/flags-provider.mjs`) is byte for byte the same, so its hash in
   `backend/src/flags.test.mjs` stays.

2. **`backend/test_workflows.py` holds a floor: no `uses:` line of the tool below `v9.0.0`.** It
   still does not hold the number (ADR 0003), so Dependabot's next pull request passes without an
   edit. The floor is there because the release gate and the tag step decide from the release
   records, and an older version reads them from their keys alone.

3. **The fixture is the document `v9.0.0` writes.**
   `frontend/shell-contract/fixtures/release-notes-v1.0.0.json` was made again with the tool at
   `v9.0.0`, by the same two commands against the stand-in stores of the tool's own tests. It is
   the document `v8.0.0` wrote plus two fields, `entry` and `after`, which name log entries. The
   page tests read it, and one asserts that neither id reaches the page.

4. **The README's first-release steps say what a command does now.** The two recording commands
   are run one after the other, each when the one before has returned, which `v9.0.0` makes
   sound: each returns only after the store shows its write, and the second works from the first's
   write whatever the key answers. The README gives the lines an operator sees while a command
   waits, what to do after `written, but not confirmed` and after a refusal that names an entry,
   and the check below.

5. **The check for lines lost before `v9.0.0` is the operator's, by eye.** See the next section.

6. **The tool on the fleet's machine moves to `v9.0.0` with this merge**, since it is the writer
   of both stores. That is not a file of this repository; the README says which tag its checkout
   is at.

## One thing this change was told that is not so

This change was specified with the statement that `v9.0.0`'s first deciding command on pre-prod's
store checks its older record against its log and refuses if a line is missing. **`v9.0.0` does
not do that.** The tool's README at the tag says: "A store written by `v8.0.0` with two commands
run seconds apart may have lost lines, and this version does not look for them", and "Its release
record is not compared with its log." The tool change's own report says the audit was built and
then removed in review.

Tried here against the tool's stand-in, with a record written by `v8.0.0` and the six lines then
taken out of it: `v9.0.0`'s `flags release` recorded `v1.0.0` for the new commit without a word
about them, `flags notes` printed no `before`, and `release-gate` passed the commit. So a release
of `v1.0.0` whose page lacks the block from before versions is stopped by nothing but a person
reading `flags notes` and the page. The README therefore says: before the first `flags release`
with `v9.0.0`, `flags notes --env preprod` must print `before` with all six lines; if not, run
`flags before-notes` again (in the same stand-in that put the lines back, and a further run said
`already recorded` and wrote nothing).

## Consequences

- Each command that writes a store takes about a minute longer on a store that answers as
  pre-prod's did, three at most, and exits 1 with `written, but not confirmed` when the store
  does not show the write in time. These are commands run by hand.
- **No job of the atlas's waits for a write.** The tool's notes name the `flags-record-check`
  step of a pre-prod deploy and the `rollback` action with `broken`. No workflow here uses
  either, and `backend/test_workflows.py` already holds that no workflow writes a store. So the
  pre-prod deploy job is no slower and has no new way to fail.
- The release gate and the tag step make one more request for each release record, can take up
  to three minutes longer for each store while a list of copies is incomplete, and have two new
  refusals: an incomplete list, and a record written twice from copies that did not show each
  other. The answer to the second, `--lost`, is given from the fleet's machine, not in a job.
- Copies are never deleted: each write of a document adds one key to the store.
- Pull requests 45 and 46 were open against `v8.0.0` lines when this was written; where they
  touch a `uses:` line the version is reconciled at their merge. Pull request 48 (ADR 0008) merged
  first, and its lines are among the ten above.

## What was run, and what only the real stores can show

**Run for this change, on one machine, with no Cloudflare access and no write to GitHub:**

- `backend/src/flags.test.mjs` and the backend's Python tests, the workflow rules among them,
  with the new lines and the new fixture.
- The tool at `v9.0.0` against the stand-in stores of its own tests, with reads made a minute
  late: the two recording commands one after the other, the lines each prints while it waits, and
  the stored document.
- The same over a store first written by `v8.0.0`: `flags notes`, `flags log`, `flags release`
  for a new commit under the same version, and `release-gate` before and after it; and the case
  above, with the six lines missing.

**What the first pre-prod deploy on `v9.0.0` shows:** that the five actions of that job
(`check-env`, `check-access`, `seed`, `migrate`, `verify-deploy`) resolve at `@v9.0.0` on a
runner and do what they did at `v8.0.0` (`seed` only if that deploy makes a copy, ADR 0008); `ci.yml` shows the same for `check-env` and
`flags-check` on the pull request. **It shows nothing about a store.** No step of that job reads
or writes one, so a green pre-prod deploy is not evidence that `v9.0.0` works on pre-prod's
store.

**Shown first by the first `flags release` on pre-prod with `v9.0.0`**, run by hand after that
deploy: that Cloudflare takes and lists a copy's key name (it holds `~` and runs to about 120
characters); how long a real read stays behind a write, and whether 180 seconds is enough; that
the first write over a record `v8.0.0` wrote starts its copies; and the page drawn from a
document with the two new fields.

**Shown only by the first release:** what ADR 0007 lists, and in addition that the `production`
environment's deploy token may list the key names of both stores, which the gate and the tag
step now ask for. The tool's README says no permission is added; no release has run it.

**Not shown by anything here:** two writes from two machines inside one minute. The tool says it
finds that afterwards and refuses, and cannot prevent it.

## Alternatives considered

- **Staying on `v8.0.0` and leaving a minute between commands.** It would have avoided the fault
  seen, by a wait that nothing documents as long enough, and the gate would still read a record
  from its key alone. Rejected.
- **A test here that compares pre-prod's log with its record.** It would read a store with code
  of this repository's, which ADR 0004 rules out. The comparison is two commands and a reading.
- **Leaving the fixture as `v8.0.0` wrote it.** The page would then be tested against a document
  no command writes any more.
