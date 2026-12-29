# 7. A release has a version, its notes are drawn as the tool's blocks, and its commit is tagged

Status: Accepted
Date: 2026-12-30

## Context

The release-notes page (ADR 0004) is on pre-prod and not yet released. Nothing has been recorded
in either store, so it reads "No release notes yet.". The owner decided how it is to read, for
every portfolio app:

- every release gets a version, `vX.Y.Z`, and the release workflow tags the released commit with
  it on the app's repository;
- the page heads each release's block with the version and its date, as in
  `v1.0.0 · 30 December 2026`;
- everything from before versioning is one block, headed `Before v1.0.0`, shown last.

For the atlas the coming release is `v1.0.0`, with the one line "Added a release notes page.",
and six lines the owner approved, as written, for the block from before versions. The README
("The first versioned release: v1.0.0") holds them.

The shared part is built: the `portfolio-app` tool's actions, at `v8.0.0`
(`akshaydev17-portfolio-apps/my-skills-package`). The workflows here named `@v2.0.0`. Between the
two are six major versions, a minor and a patch, each with a step an app takes when it moves (the
tool's README, "Moving an app from version …"). The move to `v4.0.0` was waiting as pull request
43; this change takes its content and replaces it.

This change was first built on `v7.0.0`, which had the versions, the blocks and the tag but no
way to ask, before a deploy, whether the version a release is started with is the one the owner
read on pre-prod. That was found here, the tool's release gate was given the rule in `v8.0.0`,
and this change takes it before it merges ("What `v7.0.0` could not be asked", below).

## Decision

1. **Every `uses:` line of the tool names `@v8.0.0`.** Fourteen lines and nine actions now, in
   five workflow files, all one version (ADR 0003). The steps each version asks for, and what
   each changed here:

   | version | what it brought | what changed here |
   |---|---|---|
   | 3.0.0 | a switch goes on in live only with a check recorded on pre-prod; `rollback --broken` | Nothing in the workflows: the atlas declares no switch, so no turn-on can be refused. The README now says a recorded check is made by hand, and gives the `--broken` form of a rollback |
   | 4.0.0 | `check-env`, `seed` and `migrate` refuse a database with no declaration of the columns that hold a person's email address | `preprod/contact-columns.json`, new: `{ "election-atlas": [] }`. The atlas stores no personal data, so the list is empty, and no `preprod-owner-email` input or secret is needed. The file is pull request 43's, byte for byte |
   | 5.0.0 | every seed and pre-prod migrate scans every column that is not a declared contact column for a value shaped like an email address, and fails, emptying the twin, if one holds such a value | Nothing added: no file, input or secret. With an empty declaration the scan covers every column of the copy, on every pre-prod deploy and every pre-prod import. It costs one more read of every row for each copy |
   | 5.0.1 | `seed` and `migrate` print no figure about the data | No step changed: the atlas read none of those lines. Its logs lose the tool's counts: the tables and rows of a copy, the rows of each table before and after a migration, and how many migrations. The comments in `deploy.yml` and `d1-import.yml` that said the tool prints them now say what it prints: `counts match: yes` or `no`, and the names of the tables whose row count changed |
   | 6.0.0 | `check-workers`: a deploy is refused unless Cloudflare reports the Worker it deploys | One step in `deploy.yml`, for both environments, after the config and Access checks and before `seed`, `migrate` and this repository's first D1 command. Both Workers exist, so it reads and changes nothing. `d1-import.yml` and `r2-upload.yml` deploy no Worker and do not have it |
   | 7.0.0 | a release's version, the block from before versions, `releaseNoteBlocks`, `release-tag` | Decisions 2, 3, 5 and 6 |
   | 7.1.0 | a third kind of entry in `preprod/contact-columns.json`, `notAddress`, for a column whose values hold an `@` and are not addresses | Nothing: the scan stops at no column of the atlas, so its list stays empty |
   | 8.0.0 | `release-gate` takes the version a release is started with and refuses, before the deploy, unless pre-prod's release record holds the commit under exactly that version. Asked with no version, it refuses once live's record holds one | Decision 4: `version` reaches the gate in `deploy.yml` and in `d1-import.yml` |

   **Not changed, and said here because the repository is public:** other steps of these
   workflows print counts of their own, which are this repository's and not the tool's: D1's
   rows read and written, and the import's "What D1 now holds". They are left for their own
   change.

2. **The provider file is the tool's**, the one `v7.0.0` brought, which `v8.0.0` did not
   change. It is copied over the old one and not edited.
   `backend/src/flags.test.mjs` holds its sha256,
   `d58e350f3d79e58859c1abcdcc8a45b81d98eacf06aa92e32be0b062c25f9d0a`.

3. **The page is drawn from the tool's blocks.** `backend/src/release-notes.js` asks the provider
   file's `releaseNoteBlocks` for the blocks and writes each one's `heading`, then its `notes`,
   in the order given. The atlas no longer groups lines by day and words no heading: the months,
   the "·" and the word "Before" are the tool's. What the atlas adds is markup and one line it
   had already, "Last updated <day>.", from the same document.
   - A block is `<li><h3>heading</h3><ul><li>line</li>…</ul></li>` inside the list the page had,
     `<ol class="notes" data-release-notes>`, which the deploy's smoke check looks for. The
     heading was a `<time>`; a version's heading is not a time, so it is a heading of the page,
     below "Changes".
   - On a wide screen a heading stands beside its lines. Its column went from 11 to 15 rem, which
     holds `v10.20.30 · 30 September 2027` on one line; on a phone it stands above them.
   - Before any version is recorded the tool gives one block for each day, headed with the day,
     which is what the page drew before. The atlas has recorded nothing, so no reader has seen
     either form.
   - Nothing else of ADR 0004's decision 6 changes: the page shows what the provider returns and
     nothing more, a failure to read serves the page as built, and a switch that is off appears
     nowhere.

4. **A release names its version, and the release gate refuses, before anything is deployed, a
   version the owner did not read on pre-prod for that commit.** `release.yml` has a second
   required input, `version`, and hands it to `deploy.yml`, which hands it to the tool's
   `release-gate` step. That step already ran first in the deploy job, for `production` only,
   before any file of the commit is run (ADR 0002). Its fourth rule now:
   - pre-prod's release record must hold the commit under exactly that version, and live's record
     must hold it under that version or be able to take it;
   - refused, with nothing deployed: a version never recorded on pre-prod for the commit; a
     commit recorded there under another number; a version live's record cannot take; a version
     that is not `vX.Y.Z` (exit 2, before any request); a record that cannot be read. For a
     version pre-prod does not hold, the step prints the command that records it there first;
   - it reads the key `releases` of the two stores, with the deploy token the step already has,
     and writes nothing.

   Three things follow in the workflows:
   - **The Guard of `deploy.yml` refuses a production deploy given no version.** Asked with
     none, the gate passes for as long as live's record holds no version, which is the case at
     the first versioned release. The Guard asks only that one is given; whether it is a version,
     and the right one, is the gate's to say.
   - **The atlas has no check of the version's form of its own.** The first build of this change
     had a job for it, with the tool's pattern copied into a script. The gate refuses a malformed
     version before any request, so the copy is gone and the rule is in one place.
   - **`d1-import.yml` takes an optional `version` for its gate step.** A `production` import that
     would apply a migration asks the same gate (ADR 0002). Asked with no version, the gate
     refuses a commit once live's record holds a version. So from the first versioned release on,
     such an import is given the version pre-prod's record holds the commit under, which is
     recorded there before a release in any case. Until then it passes with none.

5. **After a deploy that succeeded, a second job tags the commit.** `tag` needs `production`, so
   it runs only when the whole deploy job passed, its smoke check and provenance gate over the
   live Worker included. Its steps are a checkout of the released commit with all history and
   tags, Node, and the tool's `release-tag` action with the release's own `sha` and `version`.
   - **Its permission is `contents: write`, and it is the only job of any workflow here that may
     write.** GitHub has no narrower permission for pushing a tag. That permission would also
     allow a push to a branch no rule protects; the step does not do that. `main` has its
     ruleset.
   - **The step can create a tag and can never move one.** It reads the remote's tags first and
     refuses a tag of that name on another commit; it creates an annotated tag and pushes that
     one ref without force, which git refuses if the tag has appeared meanwhile; it deletes
     nothing. A tag that already names the commit passes, so the job can be run again.
   - It also refuses unless Cloudflare says live runs the commit, the commit is on `main`,
     pre-prod's release record holds the commit under that version now, and live's record holds
     it so or could take it. It reads both stores' release records and writes neither. The rule
     about the records is the gate's, asked a second time: the gate read them before the deploy.
   - It is its own job, not a step of `deploy.yml`, for three reasons. `deploy.yml` is also the
     pre-prod deploy, and its one step that is for `production` only is the gate, which a test
     holds. The token that may write then never meets a step that runs a file of the commit:
     the build, the tests and the deploy all run in a job whose token only reads. And the tag
     waits for the whole deploy job, where the tool's sample has it as the last step of one.
   - The job runs in the GitHub environment `production`: the deploy token is a secret of that
     environment, and the step needs it to ask Cloudflare.

6. **The notes are recorded by hand, on pre-prod first.** No workflow writes a store (ADR 0004),
   and that stays. The README gives the commands in order: the six lines and `v1.0.0` on
   pre-prod, for the owner to read there; the release, on the owner's word; then the same on
   live, with the owner's words. This change runs none of them.

## Consequences

- Right after this change's merge deploys, pre-prod's page still reads "No release notes yet.":
  the change draws blocks, and no block exists until the commands are run. The live page is not
  touched until the release.
- A release now takes two inputs. A run started without `version` is refused by GitHub, one
  given an empty version by the deploy's Guard, and one with a version of the wrong form by the
  gate, each with nothing deployed.
- **The owner releases what he read.** A release given `v1.0.1` when pre-prod holds the commit as
  `v1.0.0`, or a release of a commit never recorded on pre-prod, stops at the gate with the live
  site untouched and the command to run. On `v7.0.0` it would have deployed and then failed at
  the tag.
- What the tag step can still refuse after a deploy is a record that changed in the minutes
  between the gate and the tag: a version moved to another commit on pre-prod, or another release
  recorded on live. The README says what to do then.
- **A `production` import that applies a migration needs `version` once live has recorded one.**
  Without it the gate refuses, naming the command that records the commit's version on pre-prod.
  This is new with `v8.0.0` and is the one place the upgrade changes how a workflow other than
  the release is run.
- The gate makes more reads than before: the list of the account's key-value stores and the key
  `releases` of the two stores. The tool's README says the deploy token's key-value permission
  covers them, and that no release has run them; nothing was added for them here, and only the
  first release shows it (below).
- The tag job's token can write to the repository. `backend/test_workflows.py` holds that it is
  the only one, that its steps are exactly the three, that none is a script of this
  repository's, and that no workflow script runs `git tag` or `git push`.
- A re-run of a pre-prod deploy still must not follow a newer merge (README); nothing here
  changes that.
- The next version of the tool comes as Dependabot's pull request, fourteen lines in one.

## What the tests show, and what only pre-prod and the first release can show

**Run for this change, on one machine, with no Cloudflare access and no write to GitHub:**

- The tool's `check-env` at `v8.0.0` over the config and `preprod/contact-columns.json`, and its
  `flags check`: both pass.
- The tool's own email-shaped condition, taken from its code at `v7.0.0`, over every column of a
  local SQLite copy of the import built from the pinned data: no column holds such a value. The
  same condition was shown to fire on a planted address and not on the forms the data does hold
  (a name with `@` and spaces, a handle in a URL).
- The fixture: the tool's `flags before-notes` and `flags release --version v1.0.0`, run against
  the stand-in stores of the tool's own test suite, wrote the document in
  `frontend/shell-contract/fixtures/release-notes-v1.0.0.json`. With `before-notes` alone the
  document held no line and the page nothing. The same two commands with `--env production` and
  a word were accepted after them.
- `backend/src/flags.test.mjs`, the Worker under Node with that document in a stand-in store:
  the two blocks, versions in order, a feature's line under a version following its switch,
  each environment's page showing its own store.
- `frontend/shell-contract/notes-page.test.mjs`, Chrome through local workerd and the real
  site-shell: the two blocks, their headings and every line as read from the screen, wide and at
  360, 390 and 412 px; a store with nothing; the live Worker showing nothing of pre-prod's. It
  was seen to fail with the blocks reversed and with the heading column too narrow.
- The tool's `release-gate` at `v8.0.0`, against the same stand-in stores and stubbed answers
  from GitHub, for the atlas's cases. With nothing recorded on pre-prod, `v1.0.0` was refused
  with the command to record it. Once pre-prod held the commit as `v1.0.0`: `v1.0.0` passed,
  `v1.0.1` was refused, `1.0.0` exited 2, and no version passed (live held none). After live
  recorded `v1.0.0`, a later commit with no version was refused, and passed as `v1.1.0` once
  pre-prod held it so. No run made a write request or changed a store.
- `backend/test_workflows.py`: the deploy's Guard run with and without a version; that the
  version a release is started with is the text the gate and the tag step are given; that the
  gate comes before every other step that reaches Cloudflare; the jobs, their order and
  permissions; the Worker guard's place in the deploy.
- `actionlint` over the workflow files.

**Shown first by this change's pull request and its merge's pre-prod deploy:**

- the actions resolving at `@v8.0.0` on a runner;
- `check-workers` with the deploy token: that the token may ask the three endpoints, and that
  the step passes for a Worker that exists. It has not run on a runner for the atlas;
- the scan over a real copy of the live database, and `seed` and `migrate` printing no figure;
- the page still reading "No release notes yet." behind pre-prod's sign-in, which the deploy's
  smoke check asks.

**Shown first by the recording on pre-prod:** the commands against a real store; the deployed
Worker drawing the blocks from it; how long the page takes to change (the reader lets Cloudflare
cache the document for 60 seconds).

**Shown only by the first release:**

- the gate's version rule on a runner: that the `production` environment's deploy token may list
  the account's key-value stores and read the `releases` key of both, pre-prod's from a job that
  declares `production`. The tool's README says so from how the token is set up, and that no
  release has run it;
- that the version typed into the run reaches the gate through `release.yml` and `deploy.yml`
  as given;
- that `check-workers` passes for the live Worker;
- that a job in the environment `production` whose token has `contents: write` can push a tag,
  with the tag ruleset the repository then has;
- that `actions/checkout` with the released commit as `ref` and `fetch-depth: 0` leaves
  `origin/main` and every tag for the step to read. This is read from the action's documented
  behaviour and not run;
- the tag step's own reads of both stores' release records, after the deploy;
- the tag itself, and the public page with live's own day in its heading.

## Alternatives considered

- **The tag step as the last step of `deploy.yml`'s job**, as the tool's sample has it. One job
  fewer. Rejected by decision 5: a second `production`-only step in the shared deploy, and
  `contents: write` on a job that builds and tests the commit.
- **A check of the version against pre-prod's record written in this repository.** Rejected
  while the tool had none: it would read a store with code of this repository's, which ADR 0004
  rules out, and every app would need its own. It was asked of the tool instead and came in
  `v8.0.0`.
- **Keeping the job that checked the version's form.** It refused a malformed version a few
  seconds earlier, before the job that holds the secrets starts. Rejected: the gate refuses the
  same before any request, and a second copy of the pattern has to be kept equal to the tool's.
- **Leaving `d1-import.yml` without a version.** Nothing changes until live records a version;
  from then on no import that applies a migration could pass the gate. Rejected.
- **Keeping the atlas's own grouping and adding versions to it.** Rejected: the headings are the
  same for every app only if every app takes them from the tool.
- **Calling the provider object's `releaseNoteBlocks()`.** It returns the same blocks. Not used
  because the page also shows when the notes were last changed, and the provider file says such
  a page calls `releaseNotes()` and the exported function itself.
- **Recording the notes from a workflow after the tag.** Rejected: the lines and the owner's
  words are given by a person, and no workflow writes a store.
- **Moving one major version at a time, in six pull requests.** Each would deploy to pre-prod
  and none could be released alone before the next. Rejected: the steps between `v2.0.0` and
  `v8.0.0` are small here and the table above says what each one changed.

## What `v7.0.0` could not be asked

Kept as the record of why the gate has its fourth rule. On `v7.0.0` a well-formed version that
pre-prod's record did not hold was refused only by the tag step, after the live deploy. Tried
then against the stand-in stores of the tool's own tests, with pre-prod holding a commit as
`v1.0.0` and live still on the release before:

- `release-tag` without `--apply` was the one command that asked the question and wrote nothing.
  It answered "live is not running <commit>" and exit 1, the same for `v1.0.0` and for `v1.0.1`:
  it asks what live runs first, and never reached the records before a deploy.
- `flags release --env production` asked it too, and is a write with no plan mode.
- `flags notes` prints the page's document, which names no commit. `flags log` prints each past
  recording, which is the history and not what the record holds now.
- No action read a release record.

None was built here. The rule went into the tool's `release-gate`, which a release already asked
before any file of the commit is run, and `v8.0.0` carries it.
