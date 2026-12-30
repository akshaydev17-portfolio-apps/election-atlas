#!/usr/bin/env python3
"""After a Harvester's run: write the check record of what it published, and open, add to or close its alert issue.

    python3 harvest/record.py --harvester parliament --instance preprod \\
        --ready-result success --harvest-result success --publish-result success \\
        [--ready-report <file>] [--harvest-report <file>] [--publish-report <file>] [--rollback-to <time>]

The three results are GitHub's words for how the jobs before this one ended
(success, failure, cancelled, skipped); the reports are what
`harvest/publish.py --check`, the Harvester (harvest/parliament.py or
harvest/fund.py) and harvest/publish.py wrote with --report, when they got that
far. --rollback-to is what the run was started with: empty for a scheduled run.

The check record. A run that wrote a manifest leaves one small JSON file on the
branch `harvest-log`, at <harvester>/<instance>/<year>/<manifest time>.json:
the manifest's time and hash, each document's content hash before and after,
the seat ids whose entry changed, what is held, what could not be built, the
commit of the Harvester and the run's address. Of the documents there is one of
for each seat (a member's questions), it lists the seats whose document was
published, by kind, and not a pair of hashes for each: the manifest it names
has those. It is the public, permanent log
of what was published and when; the bucket keeps the manifests themselves. The branch is made on the
first record, with no parent: it shares no history with main, and main's rules
do not cover it. A run that published nothing leaves no record. A run whose
manifest was sent and could not be confirmed leaves its record too, marked
`"confirmed": false`: without it a publish that did go through would be in no
record, since the next run finds nothing new. A publish whose report did not
reach this job (its upload or its download failed, or the job died) leaves no
record: nothing here says what it wrote.

The alert issue. One per Harvester and instance, by its title:

  * a job failed, or a document is held: the open issue gets a comment, or is
    opened, saying which request or document, with what status, and the run;
    a run with no usable publish key says which secret is missing, and a run
    that could not build the sessions document says so, and whether the roster
    was published all the same; the seats whose questions could not be read are
    listed with why;
  * a session is on, the question total is ahead of the published one, and that
    one was last read or changed three or more days ago, in a run that does not
    hand on the new total either: the same, with a line saying so;
  * the publish job failed or was cancelled (a job that runs out of time is
    one or the other) and there is no report of it: the same, and the issue
    says that it is not known whether the manifest was written, and that the
    next run settles it;
  * the run was a rollback that failed: the issue says whether it is known to
    have changed nothing, or is not known to have taken effect or not. No
    later run retries it or settles it: the next scheduled run publishes what
    the source says then, which undoes a rollback that did take effect;
  * a record kept seat by seat (the fund): the seats whose record could not
    be built, by id and grouped by the reason, the seats held back and why,
    and whether nothing of the run was published because too many failed;
  * such a record's published index is older than its limit while the runs
    pass: the same, though no job failed. It is the one alert that a run whose
    three jobs all succeeded raises;
  * the three jobs all succeeded, and nothing is stale: the open issue, if
    there is one, gets a comment and is closed;
  * anything else (a run cancelled before the publish, a rollback that
    succeeded) leaves the issue as it is.

Only an issue this job's own token opened is touched: one opened by
github-actions[bot] with exactly that title. What a host or a tool said is put
in a code block, so nothing in it is read as a mention or a link.

The record and the issue are where the measured counts and the seat ids are for
a person to read. What this prints is a public workflow log and holds neither.
A report that is not there is read as none, and the workflow runs this also
when the download of the reports failed.

It talks to GitHub's REST API with the job's own token (GITHUB_TOKEN; the job
grants it `contents: write` for the branch and `issues: write` for the issue)
and reads GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID
and GITHUB_SHA. It reads no bucket and holds no other secret. Standard library
only.
"""
import argparse
import base64
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import instances, mpdocs  # noqa: E402

BRANCH = 'harvest-log'
BOT = 'github-actions[bot]'
HARVESTERS = {'parliament': 'Parliament record', 'fund': 'Fund record'}
SOURCES = {'parliament': 'sansad.in', 'fund': 'mplads.mospi.gov.in'}        # the host each one asks, as the alert names it
NEXT_RUN = {'parliament': 'The next scheduled run makes the daily check again. A member\'s questions or a register that failed are '
                          'asked for again only when its passes call for them: a session pass (the latest session only), what is published not '
                          'being what is called for, or a 28th day; a run with `full=true` reads every one again',
            'fund': 'The next scheduled run tries again'}
REASONS_SAID = 12   # of the different reasons seats failed for, in one alert; the rest are counted
INSTANCES = {name: found['label'] for name, found in instances.INSTANCES.items()}     # the instances that exist; there is no other yet
RESULTS = ('success', 'failure', 'cancelled', 'skipped')
PAGES = 10          # of 100 open issues each, looked through for the alert issue
TIMEOUT = 30


class GitHubError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The job's token goes to the API it was given for and is not carried on to wherever an answer points."""

    def redirect_request(self, *args, **kwargs):
        return None


class GitHub:
    def __init__(self, api, repository, token, opener=urllib.request.build_opener(_NoRedirect).open):
        self.base = f'{api.rstrip("/")}/repos/{repository}'
        self._token, self._open = token, opener

    def call(self, method, path, body=None, missing_ok=False):
        """One call: the parsed answer, or None for a 404 when `missing_ok`. Raises GitHubError otherwise."""
        request = urllib.request.Request(self.base + path, method=method, data=None if body is None else json.dumps(body).encode('utf-8'))
        request.add_header('Accept', 'application/vnd.github+json')
        request.add_header('X-GitHub-Api-Version', '2022-11-28')
        request.add_header('User-Agent', 'election-atlas-harvest-record/1')
        request.add_header('Authorization', f'Bearer {self._token}')
        if body is not None:
            request.add_header('Content-Type', 'application/json')
        try:
            with self._open(request, timeout=TIMEOUT) as response:
                return json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 404 and missing_ok:
                return None
            raise GitHubError(f'{method} {path}: status {error.code}') from error
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise GitHubError(f'{method} {path}: {type(error).__name__}') from error


def title(harvester, instance):
    return f'Harvester: {HARVESTERS[harvester]} is failing ({INSTANCES[instance]})'


def quoted(text):
    """Words a host or a tool gave, as a code block: no mention, link or markup in them is read as one."""
    return '```text\n' + str(text).replace('```', "'''")[:1500] + '\n```'


def run_url(env):
    return f'{env.get("GITHUB_SERVER_URL", "https://github.com")}/{env.get("GITHUB_REPOSITORY", "")}/actions/runs/{env.get("GITHUB_RUN_ID", "")}'


def by_seat(kinds):
    """{kind without its seat: [seat ids]} of the kinds that are a seat's; the others are left out."""
    found = {}
    for kind in sorted(kinds):
        family, seat = mpdocs.family(kind)
        if seat:
            found.setdefault(family, []).append(seat)
    return found


def grouped(reasons):
    """{seat id: why} as lines, the seats that share a reason together."""
    seats = {}
    for seat, why in sorted(reasons.items()):
        seats.setdefault(why, []).append(seat)
    return '\n'.join(f'{", ".join(found)}: {why}' for why, found in sorted(seats.items(), key=lambda pair: pair[1]))


def read(path):
    """A report, or None when the job did not get as far as writing one."""
    try:
        found = json.loads(Path(path).read_text(encoding='utf-8')) if path else None
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


# ---- the check record ----

def check_record(harvester, instance, published, env):
    """(path on the branch, the record) for a publish report that wrote a manifest."""
    stamp = published['manifest']['stamp']
    record = {
        'harvester': harvester, 'instance': instance, 'manifest': published['manifest'],
        'documents': {kind: found for kind, found in published.get('documents', {}).items() if not mpdocs.family(kind)[1]},
        'published': [kind for kind in published.get('published', []) if not mpdocs.family(kind)[1]],
        'seats_changed': {**published.get('seats_changed', {}), **by_seat(published.get('published', []))},
        'held': published.get('held', {}), 'unbuilt': published.get('unbuilt', {}),
        'rolled_back_to': published.get('rolled_back_to'), 'notes': published.get('notes', []),
        'commit': env.get('GITHUB_SHA'), 'run': run_url(env),
    }
    if published.get('sets'):       # a record kept seat by seat: what each run did with the seats, by id
        record['sets'] = published['sets']
    return f'{harvester}/{instance}/{stamp[:4]}/{stamp}.json', record


def write_record(github, path, record):
    """Put the record on the branch, making the branch first when it is not there. Returns how."""
    text = json.dumps(record, indent=1, sort_keys=True) + '\n'
    message = f'{record["harvester"]} ({record["instance"]}): published {record["manifest"]["stamp"]}'
    if github.call('GET', f'/git/ref/heads/{BRANCH}', missing_ok=True) is None:
        tree = github.call('POST', '/git/trees', {'tree': [{'path': path, 'mode': '100644', 'type': 'blob', 'content': text}]})
        commit = github.call('POST', '/git/commits', {'message': message, 'tree': tree['sha'], 'parents': []})
        github.call('POST', '/git/refs', {'ref': f'refs/heads/{BRANCH}', 'sha': commit['sha']})
        return f'the branch {BRANCH} made, with {path}'
    github.call('PUT', f'/contents/{urllib.parse.quote(path)}',
                {'message': message, 'content': base64.b64encode(text.encode('utf-8')).decode('ascii'), 'branch': BRANCH})
    return f'{path} added to {BRANCH}'


# ---- the alert issue ----

def by_reason(failed):
    """{seat id: reason} as lines for a code block, one for each reason: how many seats, which, and why."""
    seats = {}
    for uid, reason in sorted(failed.items()):
        seats.setdefault(str(reason), []).append(uid)
    ranked = sorted(seats.items(), key=lambda item: (-len(item[1]), item[0]))
    lines = [f'{len(uids)} seat(s): {", ".join(uids[:15])}{", ..." if len(uids) > 15 else ""}\n    {reason[:300]}' for reason, uids in ranked[:REASONS_SAID]]
    if len(ranked) > REASONS_SAID:
        lines.append(f'and {len(ranked) - REASONS_SAID} more reason(s), for {sum(len(uids) for _, uids in ranked[REASONS_SAID:])} seat(s)')
    return lines


def set_lines(harvested, published, source):
    """The lines of an alert about a record kept seat by seat (harvest/sets.py): the seats that failed or are held, and a stale index."""
    lines = []
    built = (harvested or {}).get('sets') or {}
    done = (published or {}).get('sets') or {}
    for kind in sorted(set(built) | set(done)):
        failed = (done.get(kind) or {}).get('failed') or (built.get(kind) or {}).get('failed') or {}
        said = done.get(kind) or {}
        held = said.get('held') or {}
        if said.get('refused'):
            lines.append(f'**{kind}**: {said.get("failing")} seats failed or are held, more than the limit of {said.get("limit")}. '
                         '**Nothing of this run was published**: that many at once is a block or a change in what the source sends.')
        if failed:
            lines.append(f'**{kind}**: the record of {len(failed)} seat(s) could not be built from what {source} answered. '
                         + ('' if said.get('refused') else 'Each keeps the record that is published for it'
                            + (f'; {len(said["absent"])} of them have none published yet.' if said.get('absent') else '.')))
            for line in by_reason(failed):
                lines.append(quoted(line))
        if held:
            lines.append(f'**{kind}**: the record of {len(held)} seat(s) shrank in a way a record does not by itself, and is held back; '
                         'the published record is kept. The same count seen on three different days is published.')
            lines.append(quoted('\n'.join(f'{uid}: {found.get("check")}, {found.get("before")} works published and {found.get("value")} now; '
                                          f'seen on {", ".join(found.get("days") or [])}' for uid, found in sorted(held.items())[:30])
                                + (f'\nand {len(held) - 30} more' if len(held) > 30 else '')))
    requests = (harvested or {}).get('requests') or []
    if lines and requests and (harvested or {}).get('ok'):
        sent = (harvested or {}).get('requests_sent') or {}
        lines.append(f'Requests that failed, of {sum(found.get("sent", 0) for found in sent.values())} sent '
                     f'({sum(found.get("failed", 0) for found in sent.values())} failed; the first {len(requests)} are listed):')
        lines.append(quoted('\n'.join(f'{request.get("what")} to {request.get("host")}: status {request.get("status")}, {request.get("bytes")} bytes, '
                                      f'{request.get("attempts")} attempt(s), {request.get("reason")}' for request in requests[:20])))
    for kind, found in sorted(((published or {}).get('stale') or {}).items()):
        lines.append(f'**{kind}**: the published index was last built from what {source} said at {found.get("fetched_at")}, {found.get("days")} days ago: '
                     f'no run since has found a seat whose record changed. Longer than {found.get("limit")} days of that is not expected of this source, '
                     'and is worth a look at what the runs are being answered. This run did not fail for it.')
    return lines


def what_failed(ready_result, harvest_result, publish_result, ready, harvested, published, rollback_to=None, harvester='parliament'):
    """The lines of an alert: what failed or is held. Empty when nothing did."""
    lines = []
    source = SOURCES[harvester]
    if ready_result == 'failure':
        lines.append(f'The run stopped before it asked {source} anything: the key it publishes with is missing or cannot read the bucket. '
                     'Nothing was fetched and nothing was published.')
        lines.append(quoted((ready or {}).get('failure') or 'It did not say why: see the run\'s log.'))
    if harvest_result == 'failure':
        failure = (harvested or {}).get('failure')
        if failure:
            status = f', status {failure["status"]}' if failure.get('status') else ''
            lines.append(f'The harvest stopped at **{failure.get("what")}**{status}. Nothing was built and nothing was published.')
            lines.append(quoted(failure.get('reason')))
        else:
            lines.append('The harvest job failed before it could say why: see the run\'s log.')
        for request in (harvested or {}).get('requests', []):
            lines.append(f'- request `{request.get("what")}` to `{request.get("host")}`: status {request.get("status")}, '
                         f'{request.get("bytes")} bytes, {request.get("attempts")} attempt(s)')
    done = published or {}
    unbuilt = (harvested or {}).get('unbuilt') or {}
    for kind in sorted(kind for kind in unbuilt if not mpdocs.family(kind)[1]):
        lines.append(f'The **{kind}** document could not be built from what {source} answered, and was not published. '
                     f'The manifest keeps the {kind} document it already names, or names none if it never had one.')
        lines.append(quoted(unbuilt[kind]))
    for family, seats in by_seat(unbuilt).items():
        lines.append(f'The **{family}** of {len(seats)} seat(s) could not be built from what sansad.in answered, and were not published. '
                     'The manifest keeps what it names for those seats. The other seats\' were handed on.')
        lines.append(quoted(grouped({seat: unbuilt[f'{family}/{seat}'] for seat in seats})))
    failed_seats = ((harvested or {}).get('pass') or {}).get('seats_failed') or {}
    if 'questions' in unbuilt and failed_seats:
        lines.append(f'The seats that failed, {len(failed_seats)} of them, and why:')
        lines.append(quoted(grouped(failed_seats)))
    stale = (harvested or {}).get('stale')
    if stale:
        lines.append(f'**Stale.** A session is on, and the question total at sansad.in ({stale.get("total")}) is ahead of the published one '
                     f'({stale.get("published_total")}), which was last read or changed {stale.get("days")} days ago, at {stale.get("published_read")}.')
    if unbuilt and 'roster' in done.get('published', []) and (done.get('manifest') or {}).get('confirmed'):
        lines.append('The **roster** was built and was published.')
    elif unbuilt and 'roster' in done.get('same', []):
        lines.append('The **roster** was built and is the same as the published one, which stays.')
    unknown = ('It is **not known whether the rollback took effect**: if it did, `rolled_back_to` in the bucket\'s `manifest.json` '
               f'is `{rollback_to}`.')
    unconfirmed = (done.get('manifest') or {}).get('confirmed') is False
    if rollback_to and unconfirmed and publish_result in ('failure', 'cancelled'):
        lines.append(f'The publish job sent the manifest of a rollback and could not confirm it. {unknown} Its check record is written and marked unconfirmed.')
        lines.append(quoted(done.get('failure')))
    elif publish_result == 'failure':
        held = done.get('held') or {}
        if held:
            names = [f'**{kind}**' for kind in sorted(held) if not mpdocs.family(kind)[1]]
            names += [f'**{family}** of {len(seats)} seat(s) ({", ".join(seats)})' for family, seats in by_seat(held).items()]
            lines.append('Held back, the published version kept: ' + ', '.join(names) + '.')
        if done.get('withheld'):
            lines.append(f'More than {mpdocs.MAX_SEATS_FAILED} seats had a document held or not built in this run, so **no seat\'s document was published from it**, and no new question total: '
                         'that many at once is a block or a changed answer, not the world.')
        if held or done.get('withheld'):
            lines.append(quoted('\n'.join(done.get('notes', []))))
        if unconfirmed:
            lines.append('The publish job sent the manifest and **could not confirm it**: the new set may be the one the pages now read. '
                         'Its check record is written and marked unconfirmed. The next run says which set is published: '
                         'it publishes again if this one did not go through, and finds nothing new if it did.')
            lines.append(quoted(done.get('failure')))
        elif done.get('failure'):
            lines.append('The publish job failed. The manifest is the one it was: whatever the job wrote before it stopped is named by no manifest.')
            lines.append(quoted(done['failure']))
        elif published is not None and not (held or done.get('unbuilt') or done.get('withheld') or any(found.get('failing') for found in (done.get('sets') or {}).values())):
            lines.append('The publish job failed, and its report names no failure: see the run\'s log.')
    if publish_result in ('failure', 'cancelled') and published is None:
        left = f'The publish job ended as `{publish_result}` and left no report that could be read'
        lines.append(f'{left}. {unknown} See the run\'s log.' if rollback_to else
                     f'{left}, so it is **not known whether the manifest was written**. '
                     'The next run settles it: it finds nothing new if the set was published, and publishes what it builds if it was not. See the run\'s log.')
    return lines + set_lines(harvested, published, source)


def alert_issue(github, wanted):
    """The open issue this job opened under the title `wanted`, or None."""
    for page in range(1, PAGES + 1):
        issues = github.call('GET', f'/issues?state=open&per_page=100&page={page}')
        for issue in issues:
            if issue.get('title') == wanted and 'pull_request' not in issue and (issue.get('user') or {}).get('login') == BOT:
                return issue
        if len(issues) < 100:
            return None
    return None


def alert(github, harvester, instance, results, reports, env, rollback_to=None):
    """Open, add to or close the alert issue. `results` and `reports` are (ready, harvest, publish). Returns what was done, in words."""
    wanted = title(harvester, instance)
    failed = what_failed(*results, *reports, rollback_to, harvester)
    good = all(result == 'success' for result in results)
    if not failed and not good:
        return 'the alert issue is left as it is (ready {}, harvest {}, publish {})'.format(*results)
    issue = alert_issue(github, wanted)
    run = run_url(env)
    if failed:
        after = (f'This run was a rollback, and the next scheduled run does not retry it: it publishes what {SOURCES[harvester]} says then, which undoes a rollback '
                 'that did take effect. To put the set back for as long as you want it, run the rollback again and disable the workflow right after it; '
                 if rollback_to else
                 f'The pages of {INSTANCES[instance]} keep the last set that was published. {NEXT_RUN[harvester]}; ')
        body = '\n\n'.join([f'Run: {run}', *failed, after + 'this issue is closed by the first run whose three jobs all succeed.'])
        if issue:
            github.call('POST', f'/issues/{issue["number"]}/comments', {'body': body})
            return f'a comment added to the alert issue #{issue["number"]}'
        made = github.call('POST', '/issues', {'title': wanted, 'body': body})
        return f'the alert issue opened: #{made["number"]}'
    if issue:
        github.call('POST', f'/issues/{issue["number"]}/comments', {'body': f'Run: {run}\n\nThe key check, the harvest and the publish all succeeded. Closing.'})
        github.call('PATCH', f'/issues/{issue["number"]}', {'state': 'closed', 'state_reason': 'completed'})
        return f'the alert issue #{issue["number"]} closed'
    return 'no alert issue is open, and none is needed'


def main(argv=None, env=None, github=None, say=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--harvester', required=True, choices=sorted(HARVESTERS))
    ap.add_argument('--instance', required=True, choices=sorted(INSTANCES))
    ap.add_argument('--ready-result', required=True, choices=RESULTS)
    ap.add_argument('--harvest-result', required=True, choices=RESULTS)
    ap.add_argument('--publish-result', required=True, choices=RESULTS)
    ap.add_argument('--ready-report')
    ap.add_argument('--harvest-report')
    ap.add_argument('--publish-report')
    ap.add_argument('--rollback-to', help='the kept manifest this run was asked to put back; empty for a daily run')
    args = ap.parse_args(argv)
    env = os.environ if env is None else env
    say = say or (lambda line='': print(line, flush=True))
    github = github or GitHub(env.get('GITHUB_API_URL', 'https://api.github.com'), env.get('GITHUB_REPOSITORY', ''), env.get('GITHUB_TOKEN', ''))
    ready, harvested, published = read(args.ready_report), read(args.harvest_report), read(args.publish_report)
    failed = False
    if published and published.get('changed') and published.get('manifest'):
        try:
            say('check record: ' + write_record(github, *check_record(args.harvester, args.instance, published, env)))
        except GitHubError as error:
            failed = True
            say(f'check record: NOT written ({error})')
    elif published is None:
        say('check record: none, there is no report of a publish')
    else:
        say('check record: none, no manifest was written by this run')
    try:
        say('alert: ' + alert(github, args.harvester, args.instance, (args.ready_result, args.harvest_result, args.publish_result),
                              (ready, harvested, published), env, args.rollback_to))
    except GitHubError as error:
        failed = True
        say(f'alert: the issue could not be read or written ({error})')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
