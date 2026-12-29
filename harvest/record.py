#!/usr/bin/env python3
"""After a Harvester's run: write the check record of what it published, and open, add to or close its alert issue.

    python3 harvest/record.py --harvester parliament --instance preprod \\
        --harvest-result success --publish-result success \\
        [--harvest-report <file>] [--publish-report <file>]

The two results are GitHub's words for how the jobs before this one ended
(success, failure, cancelled, skipped); the two reports are what
harvest/parliament.py and harvest/publish.py wrote with --report, when they got
that far.

The check record. A run that wrote a manifest leaves one small JSON file on the
branch `harvest-log`, at <harvester>/<instance>/<year>/<manifest time>.json:
the manifest's time and hash, each document's content hash before and after,
the seat ids whose entry changed, what is held, the commit of the Harvester and
the run's address. It is the public, permanent log of what was published and
when; the bucket keeps the manifests themselves. The branch is made on the
first record, with no parent: it shares no history with main, and main's rules
do not cover it. A run that published nothing leaves no record.

The alert issue. One per Harvester and instance, by its title:

  * a job failed, or a document is held: the open issue gets a comment, or is
    opened, saying which request or document, with what status, and the run;
  * the harvest and the publish both succeeded: the open issue, if there is
    one, gets a comment and is closed;
  * anything else (a run cancelled, a rollback) leaves the issue as it is.

Only an issue this job's own token opened is touched: one opened by
github-actions[bot] with exactly that title. What a host or a tool said is put
in a code block, so nothing in it is read as a mention or a link.

It talks to GitHub's REST API with the job's own token (GITHUB_TOKEN; the job
grants it `contents: write` for the branch and `issues: write` for the issue)
and reads GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID
and GITHUB_SHA. It reads no bucket and holds no other secret. Standard library
only.
"""
import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BRANCH = 'harvest-log'
BOT = 'github-actions[bot]'
HARVESTERS = {'parliament': 'Parliament record'}
INSTANCES = {'preprod': 'pre-prod'}     # the instances that exist; there is no other yet
RESULTS = ('success', 'failure', 'cancelled', 'skipped')
PAGES = 10          # of 100 open issues each, looked through for the alert issue
TIMEOUT = 30


class GitHubError(RuntimeError):
    pass


class GitHub:
    def __init__(self, api, repository, token, opener=urllib.request.urlopen):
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
        except (OSError, ValueError) as error:
            raise GitHubError(f'{method} {path}: {type(error).__name__}') from error


def title(harvester, instance):
    return f'Harvester: {HARVESTERS[harvester]} is failing ({INSTANCES[instance]})'


def quoted(text):
    """Words a host or a tool gave, as a code block: no mention, link or markup in them is read as one."""
    return '```text\n' + str(text).replace('```', "'''")[:1500] + '\n```'


def run_url(env):
    return f'{env.get("GITHUB_SERVER_URL", "https://github.com")}/{env.get("GITHUB_REPOSITORY", "")}/actions/runs/{env.get("GITHUB_RUN_ID", "")}'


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
        'documents': published.get('documents', {}), 'published': published.get('published', []),
        'seats_changed': published.get('seats_changed', {}), 'held': published.get('held', {}),
        'rolled_back_to': published.get('rolled_back_to'), 'notes': published.get('notes', []),
        'commit': env.get('GITHUB_SHA'), 'run': run_url(env),
    }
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

def what_failed(harvest_result, publish_result, harvested, published):
    """The lines of an alert: what failed or is held. Empty when nothing did."""
    lines = []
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
    if publish_result == 'failure':
        held = (published or {}).get('held') or {}
        if held:
            lines.append('Held back, the published version kept: ' + ', '.join(f'**{kind}**' for kind in sorted(held)) + '.')
            lines.append(quoted('\n'.join((published or {}).get('notes', []))))
        if (published or {}).get('failure') or not held:
            lines.append('The publish job failed. Whatever it wrote before that is named by no manifest.')
            lines.append(quoted((published or {}).get('failure') or 'It did not say why: see the run\'s log.'))
    return lines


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


def alert(github, harvester, instance, harvest_result, publish_result, harvested, published, env):
    """Open, add to or close the alert issue. Returns what was done, in words."""
    wanted = title(harvester, instance)
    failed = what_failed(harvest_result, publish_result, harvested, published)
    good = harvest_result == 'success' and publish_result == 'success'
    if not failed and not good:
        return f'the alert issue is left as it is (harvest {harvest_result}, publish {publish_result})'
    issue = alert_issue(github, wanted)
    run = run_url(env)
    if failed:
        body = '\n\n'.join([f'Run: {run}', *failed,
                            f'The pages of {INSTANCES[instance]} keep the last set that was published. The next scheduled run tries again; '
                            'this issue is closed by the first run that harvests and publishes without a failure.'])
        if issue:
            github.call('POST', f'/issues/{issue["number"]}/comments', {'body': body})
            return f'a comment added to the alert issue #{issue["number"]}'
        made = github.call('POST', '/issues', {'title': wanted, 'body': body})
        return f'the alert issue opened: #{made["number"]}'
    if issue:
        github.call('POST', f'/issues/{issue["number"]}/comments', {'body': f'Run: {run}\n\nThe harvest and the publish both succeeded. Closing.'})
        github.call('PATCH', f'/issues/{issue["number"]}', {'state': 'closed', 'state_reason': 'completed'})
        return f'the alert issue #{issue["number"]} closed'
    return 'no alert issue is open, and none is needed'


def main(argv=None, env=None, github=None, say=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--harvester', required=True, choices=sorted(HARVESTERS))
    ap.add_argument('--instance', required=True, choices=sorted(INSTANCES))
    ap.add_argument('--harvest-result', required=True, choices=RESULTS)
    ap.add_argument('--publish-result', required=True, choices=RESULTS)
    ap.add_argument('--harvest-report')
    ap.add_argument('--publish-report')
    args = ap.parse_args(argv)
    env = os.environ if env is None else env
    say = say or (lambda line='': print(line, flush=True))
    github = github or GitHub(env.get('GITHUB_API_URL', 'https://api.github.com'), env.get('GITHUB_REPOSITORY', ''), env.get('GITHUB_TOKEN', ''))
    harvested, published = read(args.harvest_report), read(args.publish_report)
    failed = False
    if published and published.get('changed') and published.get('manifest'):
        try:
            say('check record: ' + write_record(github, *check_record(args.harvester, args.instance, published, env)))
        except GitHubError as error:
            failed = True
            say(f'check record: NOT written ({error})')
    else:
        say('check record: none, no manifest was written by this run')
    try:
        say('alert: ' + alert(github, args.harvester, args.instance, args.harvest_result, args.publish_result, harvested, published, env))
    except GitHubError as error:
        failed = True
        say(f'alert: the issue could not be read or written ({error})')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
