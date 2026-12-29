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
   root, exactly as the tool's `RELEASING.md` gives it. The file is the whole change: no
   repository setting was changed by hand.

3. **An upgrade is a pull request in this repository.** Merged, it deploys to pre-prod like any
   other change (ADR 0002), and the live site gets it only by a release.

4. **This change does not move to version 2.** `v2.0.0` is a major version: the tool's README
   ("Moving an app from version 1 to version 2") says what an app needs first. That move is its
   own later change here, with the feature-switch step.

## Consequences

- The code of the tool that runs here changes only when a line in this repository changes.
- **Dependabot's first pull request will propose `v2.0.0`**, since that tag already exists. It
  is not to be merged as an ordinary bump: decision 4 applies. It can be closed, or left open
  until the version 2 change replaces it.
- The updater covers every action the workflows use, not the tool's alone. `actions/checkout`,
  `actions/setup-node` and `actions/setup-python` are named at a major tag (`@v4`, `@v5`), so
  Dependabot will propose their next major versions as well. Those are GitHub's own actions and
  this decision does not pin them further.
- A pull request opened by Dependabot runs `ci.yml` without the repository's Actions secrets
  and with a read-only token. `ci.yml` asks for no secret on a pull request (its deploy job runs
  only on a push to `main`), so its tests can run there.
- `backend/test_workflows.py` holds the rule and not the number: every `uses:` line of the
  tool, in every workflow file, must be one of the six actions at a `vX.Y.Z` tag, all eleven at
  the same one, and a workflow file the test does not read fails it. A moving tag, a branch or
  a mix of versions fails; a Dependabot pull request that raises every line passes without an
  edit to the test. The test also holds the Dependabot file to the text above. It does not
  stop a major version: that is read by a person, on the pull request and on pre-prod.

## What was checked, and what was not

- Read from GitHub's API: `v1.0.0` is an annotated tag whose commit is `39c475e…`, the commit of
  the lightweight tag `v1`.
- The workflow tests pass with the new lines.
- **Not observed:** any Dependabot run against this repository. Whether it opens the pull
  request, groups the eleven lines into one, and offers `v2.0.0` rather than a moving tag is
  what the tool's `RELEASING.md` reads from Dependabot's source; the first pull request here is
  the proof.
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
- **A weekly schedule, or grouping rules.** The tool gives one file for every app; this
  repository carries it unchanged.
