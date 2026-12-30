"""What the Parliament-record Harvester prints holds no figure measured from the data; the record and the alert issue have them.

    python3 -m unittest discover -s tools -p 'test_*.py'

Whole days through the scripts as the workflow runs them: the key check
(harvest/publish.py --check), which hands on the manifest it read; the daily
check and its passes (harvest/parliament.py) against a stand-in sansad.in; the
publish (harvest/publish.py) into a bucket in memory; the record
(harvest/record.py) against a stand-in GitHub. Everything each prints is
collected. The first day finds an empty bucket and so reads every member's
whole list of questions and every register; the days after it are days on
which the latest session is on. The logs of the
real workflow are public; what GitHub or an action prints by itself is not
shown here.
"""
import datetime as dt
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import mpdocs, parliament, publish, record  # noqa: E402
from mp_standin import BILLS_PATH, MEMBERS_PATH, QUESTIONS_PATH, SESSIONS_PATH, MemberList  # noqa: E402
from standin import StandIn  # noqa: E402
from test_harvest_publish import KEY, PREPROD, FakeBucket  # noqa: E402
from test_harvest_record import ENV, FakeGitHub  # noqa: E402

SEAT_ID = re.compile(r'\b[SU]\d\d_\d+\b')


class Day:
    """One run: what each script printed, the reports, and every figure measured in it."""

    def __init__(self):
        self.logs, self.reports, self.measured = {}, {}, set()


class TheLogs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.lists, self.bucket, self.hub = Path(tmp.name), MemberList(), FakeBucket(), FakeGitHub()

    def run_day(self, n, spoil=None):
        """Day `n` as the workflow runs it. `spoil` is called with the documents' directory between the harvest and the publish."""
        day, now = Day(), dt.datetime(2026, 12, 30, 21, 17, tzinfo=dt.timezone.utc) + dt.timedelta(days=n)
        out, paths = self.tmp / f'out{n}', {name: self.tmp / f'{name}{n}.json' for name in ('harvest', 'publish')}
        said, handed = day.logs.setdefault('ready', []), self.tmp / f'published{n}.json'
        self.assertEqual(publish.main(['--check', '--published', str(handed), '--instance', 'preprod', '--bucket', PREPROD],
                                      bucket=self.bucket, now=now, say=said.append, env=KEY), 0)
        said = day.logs['harvest'] = []
        with self.lists.served(log=said.append) as (fetcher, host):
            ok = parliament.harvest(out, report=paths['harvest'], fetcher=fetcher, say=said.append, wall=lambda: now, env={}, published=handed)
            day.asked = [request.path for request in host.requests]
        results = ['success' if ok else 'failure', 'skipped']
        if ok:
            if spoil:
                spoil(out)
            said = day.logs['publish'] = []
            status = publish.main(['--documents', str(out), '--instance', 'preprod', '--bucket', PREPROD, '--report', str(paths['publish'])],
                                  bucket=self.bucket, now=now + dt.timedelta(minutes=3), say=said.append, env=KEY)
            results[1] = 'failure' if status else 'success'
        said = day.logs['record'] = []
        with StandIn(self.hub.answer) as host:
            self.assertEqual(record.main(['--harvester', 'parliament', '--instance', 'preprod', '--ready-result', 'success', '--harvest-result', results[0],
                                          '--publish-result', results[1], '--harvest-report', str(paths['harvest']), '--publish-report', str(paths['publish'])],
                                         env=dict(ENV, GITHUB_API_URL=host.url('').rstrip('/')), say=said.append), 0)
        day.logs = {name: '\n'.join(lines) for name, lines in day.logs.items()}
        day.reports = {name: json.loads(path.read_text()) for name, path in paths.items() if path.exists()}
        sitting = sum(row['status'] == 'Sitting' for row in self.lists.rows)
        day.measured = {len(self.lists.rows), sitting, 543 - sitting, self.lists.total(), len(day.asked),
                        *[len(self.lists.body(path)[2]) for path in (SESSIONS_PATH, MEMBERS_PATH, BILLS_PATH)],
                        *[path.stat().st_size for path in out.rglob('*.json')]} - set(range(40)) - {parliament.FLOOR}     # a small figure is in every date; a count that happens to equal the fixed floor is the floor
        return day

    def assert_silent(self, day, *also):
        for name, log in day.logs.items():
            self.assertTrue(log, name)
            log = re.sub(r'attempt \d+|#\d+', '', log)     # numbers of the run itself, which may be equal to a measured one
            for value in (*day.measured, *also):
                self.assertNotRegex(log, rf'(?<![0-9A-Za-z]){re.escape(str(value))}(?![0-9A-Za-z])', f'the {name} log holds a measured value')
            self.assertNotRegex(log, SEAT_ID, f'the {name} log names a seat')
            self.assertNotRegex(log, r'\d bytes|\d\.\d+ s\b', f'the {name} log holds a size or a time')

    def issue(self):
        (issue,) = self.hub.issues
        return '\n'.join([issue['body'], *issue['comments']])

    def last_record(self):
        return json.loads(self.hub.files[max(self.hub.files)])

    def test_a_normal_day_and_a_day_on_which_seats_changed(self):
        first = self.run_day(0)
        self.assert_silent(first)
        self.assertIn('the roster passed its check sitting-members, whose floor is 500', first.logs['harvest'])
        self.assertIn('sansad.in  members: 200, attempt 1', first.logs['harvest'])
        self.assertEqual(len(self.last_record()['seats_changed']['roster']), 543)
        self.assertEqual(first.reports['harvest']['documents']['roster']['floors'][0]['value'], 543)
        self.assertEqual(first.reports['harvest']['requests'][1]['bytes'], len(self.lists.body(MEMBERS_PATH)[2]))
        self.hub.refs['harvest-log'] = 'commit-from-before'
        self.lists.vacate('S15_1', 'Died')
        changed = self.run_day(1)
        self.assert_silent(changed)
        self.assertEqual(self.last_record()['seats_changed'], {'roster': ['S15_1']})
        self.assertIn('roster: passed its checks', changed.logs['publish'])
        self.assertIn('seats: left as it was', changed.logs['publish'])

    def test_a_roster_held_and_then_released(self):
        self.run_day(0)
        gone = sorted(uid for state in self.lists.map.values() for uid in state['seats'])[:50]
        for uid in gone:
            self.lists.vacate(uid, 'Resigned')
        for n in (1, 2):
            held = self.run_day(n)
            self.assert_silent(held, 493)
            self.assertIn('the roster failed its check sitting-members, whose floor is 500', held.logs['harvest'])
            self.assertIn('held', held.logs['publish'])
            self.assertEqual(self.last_record()['held']['roster']['value'], 493)
            self.assertEqual(self.bucket.manifest()['held']['roster']['value'], 493)
            self.assertIn('sitting-members is 493, under its floor of 500', self.issue())
        released = self.run_day(3)
        self.assert_silent(released, 493)
        self.assertIn('released', released.logs['publish'])
        self.assertEqual(self.last_record()['seats_changed'], {'roster': gone})
        self.assertIn('sitting-members is 493', '\n'.join(self.last_record()['notes']))

    def test_a_seat_that_cannot_be_paired(self):
        self.lists.of('S05_2')[0]['constName'] = 'Zzyx'
        day = self.run_day(0)
        self.assert_silent(day, 'Zzyx', 'South Goa', 'IN-GA')
        self.assertIn('STOPPED at seats: the check that every state and seat of the list pairs with one of the map failed', day.logs['harvest'])
        self.assertIn("the publisher's ['Zzyx'], the map's ['South Goa']", self.issue())

    def test_a_state_that_cannot_be_paired(self):
        for row in self.lists.rows:
            if row['stateName'] == 'Goa':
                row.update(stateName='Elsewhere', constName='Zzyx ' + row['constName'])
        day = self.run_day(0)
        self.assert_silent(day, 'Elsewhere', 'IN-GA')
        self.assertIn("the publisher's ['Elsewhere'], the map's ['IN-GA']", self.issue())

    def test_a_state_with_a_seat_missing(self):
        self.lists.rows.remove(self.lists.of('S24_64')[0])
        day = self.run_day(0)
        self.assert_silent(day, 79, 80, 'IN-UP')
        self.assertIn('the publisher lists 79 seats and the map has 80', self.issue())

    def test_a_seat_with_two_sitting_members(self):
        self.lists.rows.append(dict(self.lists.of('S24_64')[0], mpsno=9999))
        day = self.run_day(0)
        self.assert_silent(day)
        self.assertIn('a seat has two sitting members', day.logs['harvest'])
        self.assertIn('seat S24_64 has two sitting members', self.issue())

    def test_a_harvest_stopped_by_the_host(self):
        self.lists.answers[MEMBERS_PATH] = (503, {}, b'x' * 777)
        day = self.run_day(0)
        self.assert_silent(day, 777)
        self.assertIn('status 503', day.logs['harvest'])
        self.assertIn('777 bytes', self.issue())

    def test_a_publish_stopped_by_documents_that_are_not_the_ones_named(self):
        def spoil(out):
            path = next(out.glob('roster.*.json'))
            path.write_bytes(path.read_bytes() + b' ')
        day = self.run_day(0, spoil)
        self.assert_silent(day)
        self.assertIn('not what their index says', day.logs['publish'])
        self.assertIn('not what their index says', self.issue())
        self.assertNotIn(mpdocs.MANIFEST_KEY, self.bucket.objects)


if __name__ == '__main__':
    unittest.main()
