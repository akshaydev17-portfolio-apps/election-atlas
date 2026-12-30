"""harvest/record.py writes the check record of a publish and opens, adds to or closes the Harvester's alert issue.

    python3 -m unittest discover -s tools -p 'test_*.py'

GitHub's API is a stand-in server on this machine (tools/standin.py) that keeps
branches, files and issues in memory and answers in the shapes of the REST API
calls record.py makes. Nothing is sent to GitHub.

What they cannot show: that the job's own token is let to make the branch and
the issue in the real repository (the workflow grants it `contents: write` and
`issues: write`; a repository rule or setting could still refuse), and that the
real API answers as this stand-in does. The first scheduled run that publishes
shows the first; the first run that fails shows the second for issues.
"""
import base64
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import record  # noqa: E402
from standin import CUT_SHORT, StandIn  # noqa: E402

ENV = {'GITHUB_REPOSITORY': 'o/r', 'GITHUB_SERVER_URL': 'https://github.com', 'GITHUB_RUN_ID': '77', 'GITHUB_SHA': 'c' * 40, 'GITHUB_TOKEN': 'the-token'}
TITLE = 'Harvester: Parliament record is failing (pre-prod)'
PUBLISHED = {'ok': True, 'changed': True, 'manifest': {'stamp': '20261230T212000Z', 'sha256': 'd' * 64}, 'published': ['roster'], 'same': ['seats', 'sessions'],
             'held': {}, 'notes': [], 'documents': {'roster': {'before': 'a' * 64, 'after': 'b' * 64}}, 'seats_changed': {'roster': ['S15_1']},
             'rolled_back_to': None}
READY = {'ok': True, 'changed': False, 'checked': True}
NO_KEY = {'ok': False, 'changed': False, 'failure': 'MP_HARVEST_R2_ACCESS_KEY_ID is not set: the publish key is read from the secrets '
          'MP_HARVEST_R2_ACCESS_KEY_ID and MP_HARVEST_R2_SECRET_ACCESS_KEY of the GitHub environment preprod'}
UNCONFIRMED = dict(PUBLISHED, ok=False, manifest={'stamp': '20261230T212000Z', 'sha256': 'd' * 64, 'confirmed': False},
                   failure='data/mp/v1/manifest.json was written and could not be read back')
NOTHING_NEW = {'ok': True, 'changed': False, 'manifest': None, 'published': [], 'same': ['roster', 'seats', 'sessions'], 'held': {}, 'notes': []}
HARVESTED = {'ok': True, 'failure': None, 'requests': [{'what': 'sessions', 'host': 'sansad.in', 'status': 200, 'bytes': 10, 'attempts': 1}]}
BLOCKED = {'ok': False, 'failure': {'what': 'sessions', 'reason': 'status 403 @someone see https://example.org ```', 'status': 403},
           'requests': [{'what': 'sessions', 'host': 'sansad.in', 'status': 403, 'bytes': 22, 'attempts': 1}]}
HELD = {'ok': False, 'changed': True, 'manifest': {'stamp': '20261231T212000Z', 'sha256': 'e' * 64}, 'published': [], 'same': ['seats', 'sessions'],
        'held': {'roster': {'floor': 'sitting-members', 'value': 493, 'days': ['2026-12-31']}},
        'notes': ['roster: sitting-members is 493, under its floor of 500: held, day 1 of 3'], 'documents': {}, 'seats_changed': {}, 'rolled_back_to': None}

WHY = 'a sitting date that is not dd/mm/yyyy'
NO_SESSIONS = dict(HARVESTED, unbuilt={'sessions': WHY})
ROSTER_ONLY = dict(PUBLISHED, ok=False, manifest={'stamp': '20261230T212000Z', 'sha256': 'd' * 64, 'confirmed': True}, same=['seats'], unbuilt={'sessions': WHY})


class FakeGitHub:
    """Branches, files and issues in memory, answering the calls record.py makes."""

    def __init__(self):
        self.refs, self.trees, self.commits, self.files, self.issues, self.calls = {}, {}, {}, {}, [], []
        self.refuse = None      # a (method, path prefix) to answer 403

    def issue(self, title, user=record.BOT, state='open', pull=False):
        made = {'number': len(self.issues) + 1, 'title': title, 'user': {'login': user}, 'state': state, 'body': '', 'comments': []}
        if pull:
            made['pull_request'] = {}
        self.issues.append(made)
        return made

    def answer(self, request):
        path = request.path[len('/repos/o/r'):]
        body = json.loads(request.body) if request.body else None
        self.calls.append((request.method, path, request.headers.get('authorization')))
        if not request.path.startswith('/repos/o/r/'):
            return self.json(404, {'message': 'Not Found'})
        if self.refuse and request.method == self.refuse[0] and path.startswith(self.refuse[1]):
            return self.json(403, {'message': 'Resource not accessible by integration'})
        if request.method == 'GET' and path.startswith('/git/ref/heads/'):
            name = path.rsplit('/', 1)[-1]
            return self.json(200, {'ref': f'refs/heads/{name}', 'object': {'sha': self.refs[name]}}) if name in self.refs else self.json(404, {})
        if (request.method, path) == ('POST', '/git/trees'):
            sha = f'tree{len(self.trees)}'
            self.trees[sha] = body['tree']
            return self.json(201, {'sha': sha})
        if (request.method, path) == ('POST', '/git/commits'):
            sha = f'commit{len(self.commits)}'
            self.commits[sha] = body
            return self.json(201, {'sha': sha})
        if (request.method, path) == ('POST', '/git/refs'):
            name = body['ref'][len('refs/heads/'):]
            self.refs[name] = body['sha']
            for entry in self.trees[self.commits[body['sha']]['tree']]:
                self.files[(name, entry['path'])] = entry['content']
            return self.json(201, {'ref': body['ref']})
        if request.method == 'PUT' and path.startswith('/contents/'):
            key = (body['branch'], path[len('/contents/'):])
            if key in self.files:
                return self.json(422, {'message': 'sha was not supplied'})
            self.files[key] = base64.b64decode(body['content']).decode('utf-8')
            return self.json(201, {'content': {'path': key[1]}})
        if request.method == 'GET' and path.startswith('/issues?'):
            page = int(re.search(r'[?&]page=(\d+)', path).group(1))
            found = [issue for issue in self.issues if issue['state'] == 'open']
            return self.json(200, found[(page - 1) * 100:page * 100])
        if (request.method, path) == ('POST', '/issues'):
            made = self.issue(body['title'])
            made['body'] = body['body']
            return self.json(201, made)
        comment = re.fullmatch(r'/issues/(\d+)/comments', path)
        if request.method == 'POST' and comment:
            self.issues[int(comment.group(1)) - 1]['comments'].append(body['body'])
            return self.json(201, {})
        patch = re.fullmatch(r'/issues/(\d+)', path)
        if request.method == 'PATCH' and patch:
            self.issues[int(patch.group(1)) - 1].update(body)
            return self.json(200, {})
        return self.json(404, {'message': f'the stand-in has no {request.method} {path}'})

    @staticmethod
    def json(status, value):
        return status, {'Content-Type': 'application/json'}, json.dumps(value).encode('utf-8')


class Recorded(unittest.TestCase):
    def setUp(self):
        self.hub = FakeGitHub()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_it(self, harvest='success', publish='success', harvested=HARVESTED, published=PUBLISHED, ready='success', readied=READY, rollback_to=''):
        said, argv = [], ['--harvester', 'parliament', '--instance', 'preprod', '--ready-result', ready, '--harvest-result', harvest,
                          '--publish-result', publish, f'--rollback-to={rollback_to}']
        for name, report in (('ready', readied), ('harvest', harvested), ('publish', published)):
            if report is not None:
                path = Path(self.tmp.name) / f'{name}.json'
                path.write_text(json.dumps(report))
                argv += [f'--{name}-report', str(path)]
        with StandIn(self.hub.answer) as host:
            status = record.main(argv, env=dict(ENV, GITHUB_API_URL=host.url('').rstrip('/')), say=said.append)
        return status, '\n'.join(said)


class TheCheckRecord(Recorded):
    def test_the_first_record_makes_the_branch_with_no_parent(self):
        status, said = self.run_it()
        self.assertEqual(status, 0, said)
        self.assertEqual(list(self.hub.refs), ['harvest-log'])
        self.assertEqual(self.hub.commits[self.hub.refs['harvest-log']]['parents'], [])
        self.assertEqual(list(self.hub.files), [('harvest-log', 'parliament/preprod/2026/20261230T212000Z.json')])

    def test_it_says_what_was_published_which_seats_changed_and_which_run_did_it(self):
        self.run_it()
        written = json.loads(self.hub.files[('harvest-log', 'parliament/preprod/2026/20261230T212000Z.json')])
        self.assertEqual(written, {
            'harvester': 'parliament', 'instance': 'preprod', 'manifest': {'stamp': '20261230T212000Z', 'sha256': 'd' * 64},
            'documents': {'roster': {'before': 'a' * 64, 'after': 'b' * 64}}, 'published': ['roster'], 'seats_changed': {'roster': ['S15_1']},
            'held': {}, 'unbuilt': {}, 'rolled_back_to': None, 'notes': [], 'commit': 'c' * 40, 'run': 'https://github.com/o/r/actions/runs/77'})

    def test_a_later_record_is_added_to_the_branch_that_is_there(self):
        self.hub.refs['harvest-log'] = 'commit-from-before'
        status, said = self.run_it()
        self.assertEqual(status, 0, said)
        self.assertEqual(self.hub.refs, {'harvest-log': 'commit-from-before'})       # not made again, not moved by a ref write
        self.assertIn(('harvest-log', 'parliament/preprod/2026/20261230T212000Z.json'), self.hub.files)
        self.assertEqual([call[:2] for call in self.hub.calls if call[0] != 'GET'], [('PUT', '/contents/parliament/preprod/2026/20261230T212000Z.json')])

    def test_a_run_that_published_nothing_leaves_no_record(self):
        status, said = self.run_it(published=NOTHING_NEW)
        self.assertEqual(status, 0)
        self.assertEqual((self.hub.refs, self.hub.files), ({}, {}))
        self.assertIn('check record: none', said)

    def test_no_report_from_the_publish_job_leaves_no_record(self):
        status, said = self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(self.hub.files, {})

    def test_a_report_that_is_not_there_is_read_as_an_empty_one(self):
        seen = []
        for there in (False, True):
            self.hub, said = FakeGitHub(), []
            paths = {name: Path(self.tmp.name) / f'none-{name}.json' for name in ('ready', 'harvest', 'publish')}
            for path in paths.values():
                if there:
                    path.write_text('')
            with StandIn(self.hub.answer) as host:
                status = record.main(['--harvester', 'parliament', '--instance', 'preprod', '--ready-result', 'success', '--harvest-result', 'failure',
                                      '--publish-result', 'skipped', *[word for name, path in paths.items() for word in (f'--{name}-report', str(path))]],
                                     env=dict(ENV, GITHUB_API_URL=host.url('').rstrip('/')), say=said.append)
            seen.append((status, said, self.hub.issues, self.hub.files))
        self.assertEqual(seen[0], seen[1])
        self.assertEqual((seen[0][0], len(seen[0][2]), seen[0][3]), (0, 1, {}))

    def test_a_record_that_cannot_be_written_fails_the_job_and_still_handles_the_alert(self):
        self.hub.refuse = ('POST', '/git/')
        self.hub.issue(TITLE)
        status, said = self.run_it()
        self.assertEqual(status, 1)
        self.assertIn('check record: NOT written', said)
        self.assertEqual(self.hub.issues[0]['state'], 'closed')

    def test_every_call_carries_the_jobs_token_and_none_is_printed(self):
        status, said = self.run_it()
        self.assertEqual({call[2] for call in self.hub.calls}, {'Bearer the-token'})
        self.assertNotIn('the-token', said)

    def test_it_only_writes_to_the_branch_harvest_log(self):
        self.run_it()
        self.hub.refs['harvest-log'] = 'x'
        self.run_it(published=dict(PUBLISHED, manifest={'stamp': '20270101T212000Z', 'sha256': 'f' * 64}))
        self.assertEqual({branch for branch, _ in self.hub.files}, {'harvest-log'})
        self.assertEqual(sorted(path for _, path in self.hub.files),
                         ['parliament/preprod/2026/20261230T212000Z.json', 'parliament/preprod/2027/20270101T212000Z.json'])


class TheAlertIssue(Recorded):
    def test_a_failed_harvest_opens_one_issue_that_names_the_request_and_its_status(self):
        status, said = self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(status, 0, said)
        self.assertEqual(len(self.hub.issues), 1)
        issue = self.hub.issues[0]
        self.assertEqual(issue['title'], TITLE)
        self.assertIn('https://github.com/o/r/actions/runs/77', issue['body'])
        self.assertIn('**sessions**, status 403', issue['body'])
        self.assertIn('request `sessions` to `sansad.in`: status 403', issue['body'])
        self.assertIn('keep the last set that was published', issue['body'])

    def test_what_a_host_said_is_put_in_a_code_block(self):
        self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        body = self.hub.issues[0]['body']
        block = body[body.index('```text\n'):body.index('\n```', body.index('```text\n'))]
        self.assertIn("status 403 @someone see https://example.org '''", block)
        self.assertEqual(body.count('@someone'), 1)       # only inside the block
        self.assertEqual(body.count('```'), 2)            # and the host's own fence did not close it

    def test_a_second_failure_adds_a_comment_to_the_open_issue(self):
        self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        status, said = self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(len(self.hub.issues), 1)
        self.assertEqual(len(self.hub.issues[0]['comments']), 1)
        self.assertIn('status 403', self.hub.issues[0]['comments'][0])
        self.assertIn('a comment added to the alert issue #1', said)

    def test_the_first_good_run_comments_and_closes_it(self):
        self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        status, said = self.run_it(published=NOTHING_NEW)
        self.assertEqual(status, 0)
        self.assertEqual((self.hub.issues[0]['state'], self.hub.issues[0]['state_reason']), ('closed', 'completed'))
        self.assertIn('all succeeded', self.hub.issues[0]['comments'][-1])

    def test_a_good_run_with_no_issue_open_opens_none(self):
        status, said = self.run_it(published=NOTHING_NEW)
        self.assertEqual(self.hub.issues, [])
        self.assertIn('none is needed', said)

    def test_a_held_document_opens_the_issue_and_the_record_is_still_written(self):
        status, said = self.run_it(publish='failure', published=HELD)
        self.assertEqual(status, 0, said)
        body = self.hub.issues[0]['body']
        self.assertIn('Held back, the published version kept: **roster**', body)
        self.assertIn('sitting-members is 493, under its floor of 500', body)
        self.assertNotIn('The publish job failed', body)
        self.assertIn(('harvest-log', 'parliament/preprod/2026/20261231T212000Z.json'), self.hub.files)

    def test_a_publish_that_failed_says_what_it_said(self):
        self.run_it(publish='failure', published={'ok': False, 'changed': False, 'failure': 'data/mp/v1/manifest.json could not be read from the bucket: 500'})
        body = self.hub.issues[0]['body']
        self.assertIn('The publish job failed', body)
        self.assertIn('could not be read from the bucket', body)

    def test_a_job_that_died_without_a_report_still_opens_the_issue(self):
        self.run_it(harvest='failure', publish='skipped', harvested=None, published=None)
        self.assertIn('failed before it could say why', self.hub.issues[0]['body'])

    def test_a_publish_that_left_no_report_is_not_known_to_be_published_or_not(self):
        for ended in ('failure', 'cancelled'):
            with self.subTest(publish=ended):
                self.hub = FakeGitHub()
                status, said = self.run_it(publish=ended, published=None)
                (issue,) = self.hub.issues
                self.assertIn('not known whether the manifest was written', issue['body'])
                self.assertIn('The next run settles it', issue['body'])
                self.assertNotIn('The manifest is the one it was', issue['body'])
                self.assertNotIn('named by no manifest', issue['body'])
                self.assertNotIn('no manifest was written', said)
                self.assertEqual((status, self.hub.files), (0, {}))

    def test_a_job_that_failed_after_its_publish_went_through_is_not_said_to_have_left_the_manifest(self):
        self.run_it(publish='failure', published=PUBLISHED)
        self.assertIn('its report names no failure', self.hub.issues[0]['body'])
        self.assertNotIn('The manifest is the one it was', self.hub.issues[0]['body'])
        self.assertEqual(len(self.hub.files), 1)

    def test_a_cancelled_run_and_a_rollback_leave_the_issue_as_it_is(self):
        self.hub.issue(TITLE)
        for harvest, publish in (('cancelled', 'skipped'), ('skipped', 'success'), ('skipped', 'skipped')):
            status, said = self.run_it(harvest=harvest, publish=publish, harvested=None, published=None)
            self.assertEqual(status, 0)
            self.assertIn('left as it is', said)
        self.assertEqual((self.hub.issues[0]['state'], self.hub.issues[0]['comments']), ('open', []))
        self.assertEqual(len(self.hub.issues), 1)

    def test_only_an_issue_this_job_opened_is_touched(self):
        self.hub.issue(TITLE, user='a-visitor')                       # the same title, opened by somebody else
        self.hub.issue(TITLE, pull=True)                              # a pull request with that title
        self.hub.issue(TITLE + ' ')                                   # nearly the title
        self.hub.issue(TITLE, state='closed')                         # one closed before
        status, said = self.run_it(published=NOTHING_NEW)
        self.assertEqual([(issue['state'], issue['comments']) for issue in self.hub.issues],
                         [('open', []), ('open', []), ('open', []), ('closed', [])])
        self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(len(self.hub.issues), 5)                     # its own was opened beside them
        self.assertEqual(self.hub.issues[4]['user']['login'], record.BOT)

    def test_the_issue_is_found_past_the_first_hundred_open_issues(self):
        for n in range(130):
            self.hub.issue(f'Something else {n}', user='a-visitor')
        mine = self.hub.issue(TITLE)
        self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(len(self.hub.issues), 131)
        self.assertEqual(len(mine['comments']), 1)

    def test_an_issue_that_cannot_be_written_fails_the_job(self):
        self.hub.refuse = ('POST', '/issues')
        status, said = self.run_it(harvest='failure', publish='skipped', harvested=BLOCKED, published=None)
        self.assertEqual(status, 1)
        self.assertIn('could not be read or written', said)

    def test_the_only_instance_there_is_is_pre_prod(self):
        self.assertEqual(sorted(record.INSTANCES), ['preprod'])
        with self.assertRaises(SystemExit), mock.patch('sys.stderr', io.StringIO()):
            record.main(['--harvester', 'parliament', '--instance', 'production', '--ready-result', 'success', '--harvest-result', 'success',
                         '--publish-result', 'success'], env=ENV, say=lambda line: None)


class TheTokenGoesNowhereElse(Recorded):
    def test_a_redirect_from_the_api_is_not_followed(self):
        with StandIn(lambda request: (200, {'Content-Type': 'application/json'}, b'[]')) as elsewhere:
            self.hub.answer = lambda request: (302, {'Location': elsewhere.url('/repos/o/r/issues')}, b'')
            status, said = self.run_it(published=NOTHING_NEW)
            self.assertEqual(status, 1)
            self.assertIn('status 302', said)
            self.assertEqual(elsewhere.requests, [])


class TheKeyAndTheLastWrite(Recorded):
    def test_a_run_with_no_key_opens_the_issue_naming_the_missing_secret_and_says_nothing_was_fetched(self):
        status, said = self.run_it(ready='failure', readied=NO_KEY, harvest='skipped', publish='skipped', harvested=None, published=None)
        self.assertEqual(status, 0, said)
        (issue,) = self.hub.issues
        self.assertEqual(issue['title'], TITLE)
        self.assertIn('before it asked sansad.in anything', issue['body'])
        self.assertIn('MP_HARVEST_R2_ACCESS_KEY_ID is not set', issue['body'])
        self.assertIn('GitHub environment preprod', issue['body'])
        self.assertEqual(self.hub.files, {}, 'and no check record')

    def test_a_key_check_that_died_without_a_report_still_opens_the_issue(self):
        status, said = self.run_it(ready='failure', readied=None, harvest='skipped', publish='skipped', harvested=None, published=None)
        self.assertIn('It did not say why', self.hub.issues[0]['body'])

    def test_the_issue_stays_open_until_the_key_check_passes_too(self):
        self.run_it(ready='failure', readied=NO_KEY, harvest='skipped', publish='skipped', harvested=None, published=None)
        self.run_it(ready='failure', readied=NO_KEY, harvest='skipped', publish='skipped', harvested=None, published=None)
        self.assertEqual((len(self.hub.issues), len(self.hub.issues[0]['comments']), self.hub.issues[0]['state']), (1, 1, 'open'))
        self.run_it()
        self.assertEqual(self.hub.issues[0]['state'], 'closed')

    def test_a_manifest_sent_and_not_confirmed_is_recorded_as_such_and_the_alert_does_not_say_nothing_was_published(self):
        status, said = self.run_it(publish='failure', published=UNCONFIRMED)
        self.assertEqual(status, 0, said)
        ((where, text),) = self.hub.files.items()
        self.assertEqual(where, ('harvest-log', 'parliament/preprod/2026/20261230T212000Z.json'))
        self.assertIs(json.loads(text)['manifest']['confirmed'], False)
        body = self.hub.issues[0]['body']
        self.assertIn('could not confirm it', body)
        self.assertIn('was written and could not be read back', body)
        self.assertNotIn('named by no manifest', body)

    def test_a_publish_that_stopped_before_the_manifest_says_the_manifest_is_the_one_it_was(self):
        self.run_it(publish='failure', published={'ok': False, 'changed': False, 'failure': 'roster could not be written to the bucket: status 503'})
        self.assertIn('The manifest is the one it was', self.hub.issues[0]['body'])
        self.assertEqual(self.hub.files, {})


class ARollbackThatFailed(Recorded):
    TO = '20261229T212000Z'
    UNKNOWN = 'not known whether the rollback took effect'

    def alerted(self, **run):
        self.hub = FakeGitHub()
        status, said = self.run_it(**{'harvest': 'skipped', 'harvested': None, 'rollback_to': self.TO, **run})
        self.assertEqual(status, 0, said)
        (issue,) = self.hub.issues
        for wrong in ('tries again', 'The next run', 'settles it', 'finds nothing new', 'publishes again'):
            self.assertNotIn(wrong, issue['body'])
        self.assertIn('the next scheduled run does not retry it: it publishes what sansad.in says then, which undoes a rollback', issue['body'])
        self.assertIn('run the rollback again and disable the workflow', issue['body'])
        self.assertNotIn(self.TO, said)
        return issue['body']

    def test_with_no_report_its_outcome_is_not_known(self):
        for ended in ('failure', 'cancelled'):
            with self.subTest(publish=ended):
                body = self.alerted(publish=ended, published=None)
                self.assertIn(self.UNKNOWN, body)
                self.assertIn(f'`rolled_back_to` in the bucket\'s `manifest.json` is `{self.TO}`', body)
                self.assertNotIn('The manifest is the one it was', body)

    def test_with_a_manifest_not_confirmed_its_outcome_is_not_known_and_it_is_recorded(self):
        for ended in ('failure', 'cancelled'):
            with self.subTest(publish=ended):
                body = self.alerted(publish=ended, published=dict(UNCONFIRMED, rolled_back_to=self.TO))
                self.assertIn(self.UNKNOWN, body)
                self.assertIn('was written and could not be read back', body)
                (text,) = self.hub.files.values()
                self.assertEqual((json.loads(text)['rolled_back_to'], json.loads(text)['manifest']['confirmed']), (self.TO, False))

    def test_one_that_stopped_before_the_manifest_is_known_to_have_changed_nothing(self):
        body = self.alerted(publish='failure', published={'ok': False, 'changed': False, 'failure': 'the bucket holds no such manifest'})
        self.assertIn('The manifest is the one it was', body)
        self.assertNotIn(self.UNKNOWN, body)

    def test_one_that_had_no_key_is_not_said_to_be_tried_again(self):
        self.assertIn('is not set', self.alerted(ready='failure', readied=NO_KEY, publish='skipped', published=None))

    def test_a_daily_publish_is_still_settled_by_the_next_run(self):
        for published, says in ((None, 'The next run settles it'), (UNCONFIRMED, 'The next run says which set is published')):
            self.hub = FakeGitHub()
            self.run_it(publish='failure', published=published)
            body = self.hub.issues[0]['body']
            self.assertIn(says, body)
            self.assertIn('The next scheduled run makes the daily check again', body)
            self.assertNotIn('rollback', body)


class AnAnswerCutShort(Recorded):
    def cut(self, method, start):
        whole = self.hub.answer
        self.hub.answer = lambda request: ((200, {'Content-Type': 'application/json'}, CUT_SHORT)
                                           if request.method == method and request.path.startswith('/repos/o/r' + start) else whole(request))

    def test_while_writing_the_record_it_fails_the_job_and_the_alert_is_still_handled(self):
        self.hub.issue(TITLE)
        self.cut('GET', '/git/ref/')
        status, said = self.run_it()
        self.assertEqual(status, 1)
        self.assertIn('check record: NOT written (GET /git/ref/heads/harvest-log: IncompleteRead)', said)
        self.assertEqual(self.hub.issues[0]['state'], 'closed')

    def test_while_reading_the_issues_it_fails_the_job_in_words(self):
        self.cut('GET', '/issues')
        status, said = self.run_it()
        self.assertEqual(status, 1)
        self.assertIn('the issue could not be read or written', said)


class SessionsThatCouldNotBeBuilt(Recorded):
    def test_the_alert_says_so_and_that_the_roster_was_published_and_the_record_lists_it(self):
        status, said = self.run_it(publish='failure', harvested=NO_SESSIONS, published=ROSTER_ONLY)
        self.assertEqual(status, 0, said)
        body = self.hub.issues[0]['body']
        self.assertIn('The **sessions** document could not be built', body)
        self.assertIn(WHY, body)
        self.assertIn('The **roster** was built and was published.', body)
        self.assertNotIn('The publish job failed', body)
        ((_, text),) = self.hub.files.items()
        written = json.loads(text)
        self.assertEqual((written['published'], written['unbuilt']), (['roster'], {'sessions': WHY}))

    def test_the_alert_claims_no_publish_of_the_roster_that_did_not_happen(self):
        same = dict(NOTHING_NEW, ok=False, same=['roster', 'seats'], unbuilt={'sessions': WHY})
        stopped = {'ok': False, 'changed': False, 'failure': 'roster could not be written to the bucket: status 503'}
        unsure = dict(UNCONFIRMED, unbuilt={'sessions': WHY})
        held = dict(HELD, same=['seats'], unbuilt={'sessions': WHY})
        for published, says in ((same, 'is the same as the published one'), (stopped, 'The manifest is the one it was'), (unsure, 'could not confirm it'),
                                (held, 'Held back, the published version kept: **roster**'), (None, 'not known whether the manifest was written')):
            with self.subTest(says=says):
                self.hub = FakeGitHub()
                self.run_it(publish='failure', harvested=NO_SESSIONS, published=published)
                body = self.hub.issues[0]['body']
                self.assertIn('The **sessions** document could not be built', body)
                self.assertIn(says, body)
                self.assertNotIn('was built and was published', body)

    def test_the_first_run_that_builds_them_closes_the_issue(self):
        self.run_it(publish='failure', harvested=NO_SESSIONS, published=ROSTER_ONLY)
        self.run_it()
        self.assertEqual(self.hub.issues[0]['state'], 'closed')


if __name__ == '__main__':
    unittest.main()
