# 5. The Worker names its commit in every answer, and a deploy checks no page before it does

Status: Accepted when this change merges
Date: 2026-12-29

## Context

The merge that added `/elections/release-notes/` (ADR 0004) was deployed to pre-prod by CI run
52544794878. The deploy succeeded, and its smoke check failed on one line,
`FAIL 404 /elections/release-notes/ — expected 200`, with every other line ok.

What the run's log shows, in UTC: the Worker uploaded at 15:04:47.9; the routes deployed at
15:04:50.5; the tool's `verify-deploy` read from Cloudflare's API at 15:04:51.2 that the Worker
"is running" the commit; `backend/smoke.py` started 0.06 s later and had made all of its about
twenty requests, each on a new connection, by 15:04:54.4.

The page was there. Read from pre-prod about 35 minutes later, five times a second apart with
the service token, it answered 200 each time, composed by site-shell-preprod, saying "No release
notes yet." The switch store had still never been written, so that was not the cause either; in
local workerd the merged commit answers 200 with an empty store and with no store bound.

What answers 404 on that path is the version before the deploy: it has no such file and no rule
for it. In local workerd the Worker of the commit before the merge answers the path with an empty
404 and every other request of the check as the check expects, and with that version answering
only that one request, the unchanged check prints the run's lines.

Cloudflare documents the window ("Version skew and static assets", read 2026-12-29): "Deployment
changes take up to a few seconds to reach every location on Cloudflare's network. Until the change
reaches every location, locations can use different deployment configurations", each request's
assets are "the files from the selected version", and "waiting a fixed time or testing one
location does not prove that every location has the change". This repository had met it before:
in run 52370744122 the smoke check got 200 for a data file and the next step 404 for the same
file, which is why the provenance gate asks again for a file answered 404.

Two things hid it. `verify-deploy` asks the API, which says a version is deployed before every
machine answers with it. And the check waited only for the atlas root to answer 200, which every
version does. No test could have caught it: each ran one version at a time, and a pull request
deploys nothing.

**Which version answered, from Cloudflare's log of the run**, read after the run's own log. The
version before the deploy (`d9416f3e`, commit `04543f3`) answered the 404, at 15:04:53.751. The
new version (`bcda2bac`, commit `61dfef9`) had answered `/elections/`, with the link to the page,
0.3 seconds earlier. For 3 seconds the two took turns answering the check, in one data centre. So
the 404 was not the new version's, and one answer from the new version, even in the same data
centre, does not mean that the next will be its too.

The log (Workers Logs, read on 2026-12-29 with the account's token) holds every request of the
check that ran the Worker's script, nine in all, each with the version whose script handled it.
All nine were handled in one data centre (LAX). Times are UTC.

| time | status | version | path |
|---|---|---|---|
| 15:04:51.515 | 200 | `d9416f3e` | `/elections/india/` |
| 15:04:52.238 | 200 | `d9416f3e` | `/elections/india/state/` |
| 15:04:52.643 | 200 | `bcda2bac` | `/elections/india/mp/` |
| 15:04:52.894 | 200 | `d9416f3e` | `/elections/india/mla/` |
| 15:04:53.033 | 308 | `bcda2bac` | `/work/election-atlas/state/?s=IN-UP&y=2024` |
| 15:04:53.118 | 308 | `bcda2bac` | `/elections?page=1` |
| 15:04:53.459 | 200 | `bcda2bac` | `/elections/` |
| 15:04:53.751 | 404 | `d9416f3e` | `/elections/release-notes/` |
| 15:04:54.356 | 200 | `bcda2bac` | the bill PDF |

`bcda2bac-8ad5-417e-b67a-e779614ba28e` is the version this deploy made (the deploy log of run
52544794878, "Current Version ID"). `d9416f3e-84ae-4869-8037-c2509a2d4b27` is the version before
it (the deploy log of run 52526196854). Four of the nine answers were the old version's, the
atlas root among them, and the check took each as the new version's. The three data files and
the search index do not run the script and are not in this log.

The log names the data centre and the version, not the machine. That the two versions were on
different machines of that data centre is an inference from their taking turns.

Two other explanations were ruled out for this change. No single state of the Worker gives both
lines of the run: in local workerd all eight mixes of old and new script, `run_worker_first`
rules and files were run, and `/elections/` has the link exactly when the files are the new
ones, and `/elections/release-notes/` is a 404 exactly when they are the old ones. And no cache
answered: the `cf-cache-status` on these pages is written by Cloudflare's asset layer from how
long the read of a file's bytes took (`workers-sdk`, `asset-worker/src/worker.ts`), local workerd
with no Cloudflare in front sends the same header, and Cloudflare's cache of a Worker's own
answers is off unless the config sets `cache.enabled`, which neither this Worker nor site-shell
does. site-shell's `compose()` is handed the response the atlas already read and fetches nothing.

## Decision

1. **Every answer of the Worker's script names the commit it was deployed from**, in the
   `x-atlas-commit` response header (`backend/src/version.js`). The value is the version's tag,
   which `deploy.yml` already sets to the commit (`wrangler deploy --tag`) and `verify-deploy`
   already reads back from the API; the Worker reads it from the version metadata binding,
   `VERSION`, stated in both environments of `backend/wrangler.jsonc` because a binding is not
   copied into an environment. Every answer: a page, a composed page, a redirect, a bill PDF and
   a 404. A path handed to the origin is not named. A version with no tag names nothing, and
   neither does the 5xx Cloudflare answers with when the script throws.

2. **A deploy tells the smoke check its commit** (`backend/smoke.py --commit "$SHA"`), and the
   check then checks no page before the atlas root has been answered by that commit three times
   in a row, each on a new connection. It asks every 5 seconds for up to `--wait` seconds (120)
   and then fails, saying which commit answered and that no page was checked.
   Three in a row is where the check starts, not proof that the deploy has arrived: in the log
   above the new version answered three times in a row (15:04:53.033 to 53.459) and the old one
   answered after that. Point 3 is what holds each answer to the commit.

3. **After that, an answer that names another commit, or none, is not the deploy's**, but for
   the 5xx of point 4. The path is asked again every 5 seconds, for up to `--wait` seconds more
   over the whole run, and then fails as "answered by …", whatever its status: a 200 from the
   version before is no pass.

4. **An answer the deploy's own commit gave is judged at once and never asked twice**, a 404
   included. **So is a 5xx that names no commit**, which fails as a server error: it may be the
   deployed script throwing, and asking again would hide that. Only the wait of point 2 goes on
   through one, within its bound. Nothing passes by being repeated, and nothing is slept on that
   is not a wait for the named commit.

## Rejected

- **Re-running the job.** It would have gone green: the second deploy of the same commit finds a
  version before it that also has the page. The next page a merge adds would fail the same way.
- **Asking again on a 404, or on any failed check.** It needs no change to the Worker, but it
  cannot tell a deploy that is late from a page that fails sometimes, and it does nothing about
  the other half: an `ok` line may be the version before's answer too.
- **A fixed wait after the deploy.** Cloudflare's own words: it proves nothing.
- **A file in the assets that carries the commit, or a `_headers` rule.** It names the assets'
  version and not the script's, cannot name a 404 or a redirect, and the build would have to be
  told the commit.

## Consequences

- The header is public, on the live site too, once a release carries this change. The commit it
  names is in this public repository; site-shell already names its build the same way.
- **Not covered.** The three data files and the search index the check asks for are served by
  the assets without running the Worker and name no commit. The provenance gate and the page
  sweep do not read the header; they run after the check has seen the new version answer three
  times. An answer that named the new commit over the old assets would fail at once, naming
  that commit; Cloudflare's log shows that this is not what happened in run 52544794878.
- **A commit from before this change cannot pass a deploy's check.** Its `smoke.py` has no
  `--commit` and its Worker names nothing. The release gate only passes the commit pre-prod is
  running, so this arises only after a rollback of pre-prod to such a commit.
- A hand deploy without `--tag` names nothing and is not a deploy this check can pass.

## What the tests show, and what only a deploy can

- `backend/test_smoke.py` (`RolloutTest`): the check against one address answered by two
  versions, over HTTP, with time that passes only while it sleeps: the run's own case, the wait
  for three in a row, both bounds, the version before's 200, and that the deployed commit's own
  404 and a 5xx that names no commit are asked once.
- `frontend/shell-contract/rollout.test.mjs`, in local workerd: two versions of the Worker as
  deployed for pre-prod, with the real site-shell, behind one address, and `smoke.py` run as the
  deploy runs it. It also holds that each version names its commit through site-shell, and that
  the files the assets serve alone carry no such header.
- `backend/src/test_index.mjs`: every kind of answer is named; and the main module exports
  functions only, since the Workers runtime refuses to start a Worker that exports a string.

Local workerd's version binding has an empty tag, so the tests give `VERSION` as a value of the
binding's shape. **Only the next pre-prod deploy shows** that the deployed Worker's binding holds
the tag the deploy gave, and so that the check finds its commit on Cloudflare. If it does not,
that deploy fails within two minutes with "answered by a version that names no commit". That
deploy does not rehearse the wait itself: the version before it also has the release-notes page.
