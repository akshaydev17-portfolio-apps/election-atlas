# 3. The tool's actions are pinned to one exact version; Dependabot proposes the next

Status: Accepted
Date: 2026-12-29

## Context

The workflows run the `portfolio-app` tool as actions from
`akshaydev17-portfolio-apps/my-skills-package`: `release-gate`, `check-env`, `check-access`,
`seed`, `migrate` and `verify-deploy`, on eleven `uses:` lines in `ci.yml`, `d1-import.yml`,
`deploy.yml` and `r2-upload.yml`. Since ADR 0001 they named the tag `v1`, which that repository
could move. A moved tag would have changed the code that copies and migrates the databases and
gates a release, with no change in this repository, so without a pre-prod deploy of it and
without the owner's word.

The owner approved fixed versions for every portfolio app on 2026-12-29:

- the tool's release workflow cuts an immutable `vX.Y.Z` tag for the actions, and nobody tags by
  hand;
- every app names the exact version and no app uses a moving tag; a moving `vN` may exist for
  convenience;
- Dependabot, in each app's repository, opens the pull request for a new version, and each
  upgrade goes through that app's pre-prod and the owner's release word.

The tool's side is done. Its `RELEASING.md` ("Versions of the portfolio-app actions") gives the
rules and the Dependabot file each app carries. Read from GitHub on 2026-12-29: the tag `v1.0.0`
names commit `39c475ecc4457c8918d89682534ec841cdb868ed`, the commit the moving `v1` names;
`v2.0.0` exists.

## Decision

1. **Every `uses:` line of the tool names `@v1.0.0`.** All eleven, and all the same version. It
   is the commit the workflows ran before, so no step behaves differently.

2. **`.github/dependabot.yml` turns on the `github-actions` updater**, daily, on the repository
   root, as the tool's `RELEASING.md` gives it, with two additions (decisions 3 and 4). The file is the
   whole change: no repository setting was changed by hand.

3. **Dependabot stays on for every action, and the others share one pull request.** The block
   has one group, `other-actions`: every action except those of
   `akshaydev17-portfolio-apps/my-skills-package`. What the file does, exactly:
   - the tool's actions are outside the group, so a new version of the tool gets a pull request
     of its own, looked for daily;
   - an upgrade of any other action (`actions/checkout`, `actions/setup-node`,
     `actions/setup-python` today) goes into the group's one pull request, whatever the size of
     the step, major included;
   - **the group is looked at daily too, not weekly.** What was asked for is the group at most
     once a week and the tool daily. One file cannot say both: a schedule belongs to a block,
     a group has none of its own, and GitHub's options reference asks that blocks for one
     ecosystem and branch do not overlap in directory, while for workflows the directory "must
     be set to `/`". So there is one block and one schedule, and the tool's daily check was
     kept. Dependabot holds one open pull request for a group and adds to it, so the others
     still arrive as one pull request at a time; after that one is merged or closed, the next
     can open on any later day, not only a week on.

4. **A new version of the tool is offered without Dependabot's wait; other actions keep it.**
   With no `cooldown` block Dependabot holds any new version back until it is 3 days old
   (GitHub's options reference: "even when `cooldown` is not configured"). That is why the
   tool's `v2.0.0`, minutes old, was found and not offered. The block has a `cooldown` with
   `exclude` naming `akshaydev17-portfolio-apps/my-skills-package`, so the tool's next version
   is offered by the first daily check after it is cut, and `default-days: 3`, so every other
   action waits as before. The `3` has to be written: in `site-themes`, a `cooldown` with
   `exclude` alone made GitHub give the job `"default-days":0`, and `actions/checkout` was
   checked with "cooldown days 0" (Dependabot run 52488442383 there, 2026-12-29).

5. **An upgrade is a pull request in this repository.** Merged, it deploys to pre-prod like any
   other change (ADR 0002), and the live site gets it only by a release.

6. **This change does not move to version 2.** `v2.0.0` is a major version: the tool's README
   ("Moving an app from version 1 to version 2") says what an app needs first. That move is its
   own later change here, with the feature-switch step.

**Added 2026-12-30.** ADR 0007 has the lines name `@v8.0.0`, ten of them over eight
actions. ADR 0004 made the move to version 2, and ADR 0007 the move from 2 to 8, with what each
version's step changed here.

**Added 2026-12-30.** ADR 0009 moves them to `@v9.0.0` and adds one rule to the test below: no
line names a version of the tool before `v9.0.0`. It still holds no number above that.

**Added 2026-12-30.** ADR 0010 adds an eleventh line, `check-env` in `harvest-parliament.yml`, at
the same version. The actions are still eight.

## Consequences

- The code of the tool that runs here changes only when a line in this repository changes.
- **Dependabot's first pull request will propose `v2.0.0`**, since that tag already exists. It
  is not to be merged as an ordinary bump: decision 6 applies. It can be closed, or left open
  until the version 2 change replaces it.
- The updater covers every action the workflows use, not the tool's alone. `actions/checkout`,
  `actions/setup-node` and `actions/setup-python` are named at a major tag (`@v4`, `@v5`), so
  Dependabot will propose their next major versions as well, together, in the group's pull
  request. Those are GitHub's own actions and this decision does not pin them further.
- A pull request opened by Dependabot runs `ci.yml` without the repository's Actions secrets
  and with a read-only token. `ci.yml` asks for no secret on a pull request (its deploy job runs
  only on a push to `main`), so its tests can run there.
- `backend/test_workflows.py` holds the rule and not the number: every `uses:` line of the
  tool, in every workflow file, must be one of the six actions at a `vX.Y.Z` tag, all eleven at
  the same one, and a workflow file the test does not read fails it. A moving tag, a branch or
  a mix of versions fails; a Dependabot pull request that raises every line passes without an
  edit to the test. It does not stop a major version: that is read by a person, on the pull
  request and on pre-prod.
- The same file holds the Dependabot file to decisions 3 and 4: one daily block, a group that
  takes every action the workflows use except the tool's six, and a cooldown of 3 days that
  excludes the tool and nothing else. It applies the documented rule for a pattern to the
  names; it does not run Dependabot.

## What was checked, and what was not

- Read from GitHub's API: `v1.0.0` is an annotated tag whose commit is `39c475e…`, the commit of
  the lightweight tag `v1`.
- The workflow tests pass with the new lines.
- **Observed elsewhere, not here:** the cooldown exclusion. In `site-themes`, with the same
  `cooldown` lines, Dependabot opened the tool's upgrade from 1.0.0 to 2.0.0 (run 52488442383).
  Before this file had the block, the updater run locally against it found `v2.0.0` and said
  "All versions are in cooldown period".
- **Not observed:** any Dependabot run against this repository. Whether it opens the pull
  request, groups the eleven lines into one, and offers `v2.0.0` rather than a moving tag is
  what the tool's `RELEASING.md` reads from Dependabot's source; the first pull request here is
  the proof.
- **Not confirmed:** the name a group's pattern is matched against for an action. GitHub's
  documentation does not say; the tool's `RELEASING.md` reads in Dependabot's source that it is
  the repository, `owner/repo`. The exclude-pattern ends in `*`, so it also matches a name that
  carries the action's directory. If neither holds, the tool's upgrade would land in the
  group's pull request, which the first pull requests will show.
- **Not observed:** a workflow run of this repository at `@v1.0.0`. The first run of `ci.yml`
  on this change's pull request resolves `check-env@v1.0.0`; the other five actions are first
  resolved by the pre-prod deploy after the merge, and `release-gate` and a `production`
  `migrate` by the next release and import.

## Alternatives considered

- **Staying on the moving `v1`.** No change here, and new tool code would reach the live
  database's migrations unseen. Rejected by the decision above.
- **Pinning the commit sha.** As fixed as a tag can be, and it survives a tag being moved by
  hand, which nothing in the tool's repository prevents today (no tag ruleset is set). Not
  chosen: the approved decision names `@vX.Y.Z`, the same for every app, and a sha says nothing
  to a reader about which version runs.
- **One weekly block.** The others would come at most once a week, and so would the tool,
  whose upgrades are the reason for the file. Not chosen.
- **Two blocks, one weekly and one daily.** They would need different directories, and the only
  documented directory for workflow files is `/`. A second block on `/.github/workflows` is not
  described anywhere read; it was not tried.
- **No group.** Each of GitHub's actions would get its own pull request.
