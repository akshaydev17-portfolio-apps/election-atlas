"""The fund record through the publish job, the record job and their public logs (harvest/sets.py, publish.py, record.py).

    python3 -m unittest discover -s tools -p 'test_*.py'

Whole weeks as the workflow runs them: the weekly pass (harvest/fund.py)
against a stand-in portal over a made-up map of fourteen seats
(tools/fund_standin.py), the publish into a bucket in memory, the record
against a stand-in GitHub. Nothing is sent to a real host, to Cloudflare or to
GitHub.

What they cannot show: that Cloudflare accepts the real key for the real
bucket and some hundreds of writes in one job, how long the first publish of
543 seats takes there, and that two workflows publishing within the same moment
are as rare as their schedules make them. The first scheduled run on pre-prod
shows the first two; each run reads every object it wrote back and fails if any
differs.
"""
import datetime as dt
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
from harvest import fund, mpdocs, parliament, publish, record, sets  # noqa: E402
from harvest.validate import validate  # noqa: E402
from fund_standin import SMALL, SMALL_THEIR_SEATS, Portal, small_map  # noqa: E402
from mp_standin import MemberList  # noqa: E402
from standin import StandIn  # noqa: E402
from test_harvest_publish import KEY, LIVE, PREPROD, FakeBucket  # noqa: E402
from test_harvest_record import ENV, FakeGitHub  # noqa: E402

WEEK0 = dt.datetime(2027, 1, 2, 20, 43, 0, tzinfo=dt.timezone.utc)
SEAT_ID = re.compile(r'\b[SU]\d\d_\d+\b')
ALL = sorted(uid for _, seats in SMALL.values() for uid in seats)
# Twelve seats, in the order the pass asks for them, with never five in a row: five failed requests in a row stop the host for the run
TWELVE = ['S91_1', 'S91_2', 'S91_3', 'S91_4', 'S92_1', 'S92_2', 'S92_3', 'S92_4', 'S92_6', 'U93_1', 'U93_2', 'U93_3']
TITLE = 'Harvester: Fund record is failing (pre-prod)'


def day(n):
    return WEEK0 + dt.timedelta(days=n)


class Weeks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.data = small_map(self.tmp)
        self.portal = Portal(self.data, {}, SMALL_THEIR_SEATS)
        self.bucket, self.hub, self.runs = FakeBucket(), FakeGitHub(), 0
        self.logs, self.reports = {}, {}

    def harvest(self, n):
        """One weekly pass on day `n`: (whether it built anything, the output directory)."""
        self.runs += 1
        out, said = self.tmp / f'out{self.runs}', []
        with self.portal.served(log=said.append) as (fetcher, host):
            ok = fund.harvest(out, report=self.tmp / 'harvest.json', fetcher=fetcher, base=host.url(''), data=self.data, say=said.append,
                              wall=lambda: day(n), env={'GITHUB_SHA': 'c' * 40})
        self.logs['harvest'] = '\n'.join(said)
        self.reports['harvest'] = json.loads((self.tmp / 'harvest.json').read_text())
        return ok, out

    def publish(self, n=0, documents=None, argv=None, bucket=PREPROD):
        """Harvest and publish on day `n`: (exit status, report, what was printed)."""
        said = []
        if argv is None:
            argv = ['--documents', str(documents or self.harvest(n)[1])]
        puts = len(self.bucket.puts)
        status = publish.main(argv + ['--instance', 'preprod', '--bucket', bucket, '--report', str(self.tmp / 'publish.json')], bucket=self.bucket,
                              now=day(n) + dt.timedelta(hours=2), say=said.append, env=KEY)
        self.wrote = self.bucket.puts[puts:]
        self.logs['publish'] = '\n'.join(said)
        self.reports['publish'] = json.loads((self.tmp / 'publish.json').read_text())
        return status, self.reports['publish'], self.logs['publish']

    def index(self):
        """The published fund index: (its manifest entry, the document, its seats)."""
        entry = self.bucket.manifest()['documents']['fund']
        doc = json.loads(self.bucket.objects[entry['key']])
        return entry, doc, doc['data']['seats']

    def fail_seat(self, uid):
        seat = self.portal.seat_of(uid)
        self.portal.answers[('getMpAndConstCombo', f'{{"const_combo":"{seat},2,"}}')] = (404, {}, b'')

    def set_works(self, uid, n):
        row, seat = self.portal.row_of(uid), self.portal.seat_of(uid)
        self.portal.works[row] = [self.portal.work(row, seat, i) for i in range(n)]


class TheFirstPublish(Weeks):
    def test_it_writes_every_seats_part_then_the_index_then_the_kept_manifest_then_the_manifest_last(self):
        status, report, said = self.publish()
        self.assertEqual(status, 0, said)
        parts, rest = self.wrote[:14], self.wrote[14:]
        self.assertEqual(sorted(key.split('/')[-1].split('.')[0] for key in parts), ALL)
        self.assertTrue(all(key.startswith('data/mp/v1/fund/') for key in parts))
        self.assertRegex(rest[0], r'^data/mp/v1/fund\.[0-9a-f]{12}\.json$')
        self.assertEqual(rest[1:], ['data/mp/v1/manifests/20270102T224300Z.json', 'data/mp/v1/manifest.json'])
        self.assertEqual((report['published'], report['seats_changed'], report['sets']['fund']['published']), (['fund'], {'fund': ALL}, ALL))
        self.assertEqual(report['sets']['fund']['seats'], {'before': 0, 'after': 14, 'same': 0})

    def test_the_manifest_names_one_fund_document_and_that_index_names_every_seats_part(self):
        self.publish()
        manifest = self.bucket.manifest()
        self.assertEqual((sorted(manifest['documents']), manifest['held']), (['fund'], {}))
        entry, doc, seats = self.index()
        self.assertEqual(mpdocs.check_entry('fund', entry, self.bucket.objects[entry['key']]), [])
        self.assertEqual((doc['kind'], doc['data']['loksabha'], doc['data']['term'], sorted(seats)), ('fund', 18, '18th Lok Sabha', ALL))
        self.assertEqual(entry['fetched_at'], '2027-01-02T20:43:00Z')
        for uid, found in seats.items():
            self.assertEqual(sorted(found), sorted(sets.SEAT_KEYS))
            part = json.loads(self.bucket.objects[found['key']])
            self.assertEqual((part['kind'], part['data']['seat'], mpdocs.content_hash(part)), ('fund-seat', uid, found['content']))
            self.assertEqual(found['works'], sum(len(account['works']) for account in part['data']['accounts']))
            self.assertEqual(validate(part, None, []), [])

    def test_the_index_names_the_portals_lists_as_its_sources_and_passes_the_gate(self):
        self.publish()
        _, doc, _ = self.index()
        self.assertEqual(validate(doc, None, []), [])
        self.assertEqual([block['url'].rsplit('/', 1)[-1] for block in (doc['source'], *doc['sources'])], ['getStateData', 'getTenureData', 'getPieChartLabels'])
        self.assertTrue(all(block['request']['method'] == 'POST' for block in (doc['source'], *doc['sources'])))

    def test_a_seat_that_could_not_be_built_on_the_first_run_is_not_in_the_index_and_the_run_fails(self):
        self.fail_seat('S92_3')
        status, report, said = self.publish()
        self.assertEqual(status, 1)
        self.assertNotIn('S92_3', self.index()[2])
        self.assertEqual(len(self.index()[2]), 13)
        self.assertEqual((report['sets']['fund']['absent'], report['sets']['fund']['kept'], report['ok'], report['changed']), (['S92_3'], [], False, True))

    def test_it_refuses_any_bucket_but_the_pre_prod_one_before_anything_is_read_or_written(self):
        _, out = self.harvest(0)
        status, report, said = self.publish(0, documents=out, bucket=LIVE)
        self.assertEqual((status, self.bucket.log), (1, []))
        self.assertIn(LIVE, report['failure'])


class ALaterRun(Weeks):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.publish(0)[0], 0)
        self.first = self.index()

    def test_nothing_changed_writes_nothing(self):
        status, report, said = self.publish(7)
        self.assertEqual((status, self.wrote, report['changed'], report['same']), (0, [], False, ['fund']))
        self.assertIn('nothing new', said)

    def test_one_seat_changed_writes_that_part_a_new_index_and_the_manifest_and_no_other_part(self):
        self.portal.add_works('S92_4')
        status, report, said = self.publish(7)
        self.assertEqual(status, 0, said)
        self.assertEqual(len(self.wrote), 4)
        self.assertRegex(self.wrote[0], r'^data/mp/v1/fund/S92_4\.[0-9a-f]{12}\.json$')
        self.assertRegex(self.wrote[1], r'^data/mp/v1/fund\.[0-9a-f]{12}\.json$')
        entry, doc, seats = self.index()
        self.assertEqual({uid for uid in ALL if seats[uid] != self.first[2][uid]}, {'S92_4'})
        self.assertEqual((seats['S92_4']['works'], self.first[2]['S92_4']['works'] + 1, entry['fetched_at']), (
            seats['S92_4']['works'], seats['S92_4']['works'], '2027-01-09T20:43:00Z'))
        self.assertEqual((report['seats_changed'], report['sets']['fund']['seats']), ({'fund': ['S92_4']}, {'before': 14, 'after': 14, 'same': 13}))
        self.assertIn(self.first[2]['S92_4']['key'], self.bucket.objects, 'the part it replaced is still there for a rollback')
        self.assertIn(self.first[0]['key'], self.bucket.objects)

    def test_a_seat_that_could_not_be_built_keeps_its_published_record_and_the_run_fails_after_publishing_the_rest(self):
        self.fail_seat('S91_2')
        self.portal.add_works('U93_1', 2)
        status, report, said = self.publish(7)
        self.assertEqual(status, 1)
        _, _, seats = self.index()
        self.assertEqual((seats['S91_2'], seats['U93_1'] != self.first[2]['U93_1']), (self.first[2]['S91_2'], True))
        found = report['sets']['fund']
        self.assertEqual((found['kept'], found['absent'], found['published'], found['failing'], found['refused']), (['S91_2'], [], ['U93_1'], 1, False))
        self.assertEqual(found['failed'], {'S91_2': 'member rows: status 404'})
        self.assertIn('SEATS FAILED OR HELD: fund', said)
        self.assertNotRegex(said, SEAT_ID)

    def test_a_seat_that_fails_and_nothing_else_changed_writes_nothing_and_the_run_fails(self):
        self.fail_seat('S91_2')
        status, report, said = self.publish(7)
        self.assertEqual((status, self.wrote, report['ok'], report['changed']), (1, [], False, False))

    def test_eleven_seats_failing_still_publishes_the_rest_and_twelve_publishes_nothing(self):
        for uid in ALL:
            self.portal.add_works(uid)
        for uid in TWELVE[:11]:
            self.fail_seat(uid)
        status, report, said = self.publish(7)
        self.assertEqual((status, report['sets']['fund']['failing'], report['sets']['fund']['refused'], report['sets']['fund']['published']),
                         (1, 11, False, ['S91_5', 'S92_5', 'U93_3']))
        self.fail_seat('U93_3')
        for uid in ('S91_5', 'S92_5'):
            self.portal.add_works(uid)
        before = self.index()
        status, report, said = self.publish(14)
        self.assertEqual((status, self.wrote, report['sets']['fund']['failing'], report['sets']['fund']['refused'], report['sets']['fund']['published']),
                         (1, [], 12, True, []))
        self.assertEqual(self.index(), before)
        self.assertIn('more seats failed or are held than the limit of 11: nothing of this run is published', said)

    def test_a_part_that_is_not_the_one_its_index_names_stops_the_publish_and_the_log_names_no_seat(self):
        _, out = self.harvest(7)
        path = next((out / 'fund').glob('S92_1.*.json'))
        path.write_bytes(path.read_bytes() + b' ')
        before = dict(self.bucket.objects)
        status, report, said = self.publish(7, documents=out)
        self.assertEqual((status, self.bucket.objects), (1, before))
        self.assertIn('fund/S92_1: the bytes are not the ones the entry names', report['failure'])
        self.assertIn('STOPPED: the documents are not what their index says: fund: the set or some of its parts', said)
        self.assertNotRegex(said, SEAT_ID)

    def test_a_part_named_outside_its_own_place_or_as_another_seat_is_refused(self):
        for change in (lambda entry: entry.update(key='data/mp/v1/fund/../roster.0123456789ab.json'),
                       lambda entry: entry.update(key=entry['key'].replace('S92_1', 'S92_2'))):
            _, out = self.harvest(7)
            index = json.loads((out / 'index.json').read_text())
            change(index['sets']['fund']['parts']['S92_1'])
            (out / 'index.json').write_text(json.dumps(index))
            status, report, said = self.publish(7, documents=out)
            self.assertEqual((status, self.wrote), (1, []))
            self.assertIn('fund/S92_1: the key', report['failure'])

    def test_a_part_that_is_another_seats_document_is_refused(self):
        _, out = self.harvest(7)
        index = json.loads((out / 'index.json').read_text())
        parts = index['sets']['fund']['parts']
        other = (out / parts['S92_2']['key'][len(mpdocs.PREFIX):]).read_bytes()
        (out / 'fund' / f'S92_1.{mpdocs.sha256(other)[:12]}.json').write_bytes(other)
        parts['S92_1'] = dict(parts['S92_2'], key=f'data/mp/v1/fund/S92_1.{mpdocs.sha256(other)[:12]}.json')
        (out / 'index.json').write_text(json.dumps(index))
        status, report, said = self.publish(7, documents=out)
        self.assertEqual(status, 1)
        self.assertIn('fund/S92_1: the document is not of the seat it is named by', report['failure'])

    def test_a_published_index_that_cannot_be_read_stops_the_publish(self):
        self.portal.add_works('S92_4')
        for spoil in (lambda key: self.bucket.objects.pop(key), lambda key: self.bucket.objects.update({key: b'{}'})):
            bucket = dict(self.bucket.objects)
            spoil(self.first[0]['key'])
            status, report, said = self.publish(7)
            self.assertEqual((status, self.wrote), (1, []))
            self.assertIn('the published index cannot be read', report['failure'])
            self.bucket.objects = bucket

    def test_an_index_with_no_new_seat_for_longer_than_fifteen_days_is_reported_stale_and_does_not_fail_the_run(self):
        status, report, said = self.publish(14)
        self.assertEqual((status, report['stale']), (0, {}))
        status, report, said = self.publish(21)
        self.assertEqual((status, report['ok'], report['changed']), (0, True, False))
        self.assertEqual(report['stale'], {'fund': {'fetched_at': '2027-01-02T20:43:00Z', 'days': 21, 'limit': 15}})
        self.assertIn('STALE: no run has found a new fund record for longer than 15 days', said)
        self.portal.add_works('S92_4')
        status, report, said = self.publish(28)
        self.assertEqual((status, report['stale']), (0, {}))


class ABucketThatFailsOnASeatsDocument(Weeks):
    def test_the_public_log_names_no_seat_and_the_report_does(self):
        out = self.harvest(0)[1]
        for fault in ('fail_put', 'refuse_put', 'lose', 'fail_get'):
            with self.subTest(fault):
                self.bucket = FakeBucket()
                setattr(self.bucket, fault, '/fund/S91_1.')
                status, report, said = self.publish(0, documents=out)
                self.assertEqual(status, 1)
                self.assertIn('data/mp/v1/fund/S91_1.', report['failure'])
                self.assertIn("STOPPED: a seat's fund document", said)
                self.assertEqual([uid for uid in ALL if uid in said], [])

    def test_a_rollback_that_cannot_put_back_a_seats_document_names_no_seat(self):
        stored, entry = mpdocs.entry(mpdocs.document('questions/S91_1.open', {'fetched_at': '2027-01-02T20:43:00Z'}, {}))
        manifest = {'schema': mpdocs.SCHEMA, 'documents': {'questions/S91_1.open': entry}}
        self.bucket.objects['data/mp/v1/manifests/20270102T224300Z.json'] = mpdocs.encode(manifest)
        status, report, said = self.publish(0, argv=['--rollback-to', '20270102T224300Z', '--only', 'questions'])
        self.assertEqual(status, 1)
        self.assertIn('questions/S91_1.open', report['failure'])
        self.assertIn("a seat's questions document", said)
        self.assertNotIn('S91_1', said)


class ARecordThatShrank(Weeks):
    def setUp(self):
        super().setUp()
        self.set_works('S91_1', 20)
        self.set_works('S92_1', 20)
        self.assertEqual(self.publish(0)[0], 0)
        self.first = self.index()

    def test_works_gone_to_none_are_held_and_the_same_count_on_three_days_is_published(self):
        self.portal.drop_works('S91_1')
        for n, days in ((7, ['2027-01-09']), (14, ['2027-01-09', '2027-01-16'])):
            status, report, said = self.publish(n)
            self.assertEqual(status, 1)
            self.assertEqual(self.index()[2]['S91_1'], self.first[2]['S91_1'])
            held = {'S91_1': {'check': 'works-to-none', 'value': 0, 'before': 20, 'days': days}}
            self.assertEqual((self.bucket.manifest()['held'], report['sets']['fund']['held']), ({'fund': {'seats': held}}, held))
            self.assertIn('some seats failed a check against the published record and are held', said)
            self.assertNotRegex(said, SEAT_ID)
            self.assertEqual(self.wrote, [f'data/mp/v1/manifests/{(day(n) + dt.timedelta(hours=2)).strftime("%Y%m%dT%H%M%SZ")}.json', 'data/mp/v1/manifest.json'],
                             'no part and no index: only what is held is remembered')
        status, report, said = self.publish(21)
        self.assertEqual(status, 0, said)
        self.assertEqual((self.index()[2]['S91_1']['works'], self.bucket.manifest()['held'], report['sets']['fund']['released']), (0, {}, ['S91_1']))
        self.assertIn('released', said)
        self.assertIn('S91_1: the published record has 20 works and this one none', report['notes'][0])

    def test_a_seat_due_for_release_in_a_run_that_publishes_nothing_keeps_its_days_and_is_released_by_the_next(self):
        self.portal.drop_works('S91_1')
        self.publish(7)
        self.publish(14)
        for uid in (*TWELVE[1:], 'S92_5'):
            self.fail_seat(uid)
        status, report, said = self.publish(21)
        days = ['2027-01-09', '2027-01-16', '2027-01-23']
        self.assertEqual((status, report['sets']['fund']['refused'], report['sets']['fund']['released']), (1, True, []))
        self.assertEqual((self.index()[2], self.bucket.manifest()['held']['fund']['seats']['S91_1']['days']), (self.first[2], days))
        self.assertNotIn('so it is published', ' '.join(report['notes']))
        self.portal.answers.clear()
        status, report, said = self.publish(28)
        self.assertEqual((status, report['sets']['fund']['released'], self.index()[2]['S91_1']['works'], self.bucket.manifest()['held']),
                         (0, ['S91_1'], 0, {}), said)

    def test_a_second_run_on_the_same_day_is_not_a_second_day(self):
        self.portal.drop_works('S91_1')
        self.publish(7)
        status, report, said = self.publish(7)
        self.assertEqual((status, self.wrote, self.bucket.manifest()['held']['fund']['seats']['S91_1']['days']), (1, [], ['2027-01-09']))

    def test_another_count_starts_the_days_over(self):
        self.portal.drop_works('S91_1', 10)
        self.publish(7)
        self.publish(14)
        self.portal.drop_works('S91_1', 2)
        status, report, said = self.publish(21)
        self.assertEqual((status, self.bucket.manifest()['held']['fund']['seats']['S91_1']),
                         (1, {'check': 'works-lost', 'value': 8, 'before': 20, 'days': ['2027-01-23']}))

    def test_a_tenth_of_the_works_lost_is_published_and_more_than_a_tenth_is_held(self):
        self.portal.drop_works('S91_1', 2)
        self.portal.drop_works('S92_1', 3)
        status, report, said = self.publish(7)
        self.assertEqual(status, 1)
        _, _, seats = self.index()
        self.assertEqual((seats['S91_1']['works'], seats['S92_1']['works'], list(report['sets']['fund']['held'])), (18, 20, ['S92_1']))

    def test_a_held_seat_that_grows_back_is_published_and_no_longer_held(self):
        self.portal.drop_works('S91_1')
        self.publish(7)
        self.set_works('S91_1', 21)
        status, report, said = self.publish(14)
        self.assertEqual((status, self.index()[2]['S91_1']['works'], self.bucket.manifest()['held']), (0, 21, {}))

    def test_a_held_seat_that_cannot_be_built_the_next_week_keeps_the_days_it_was_seen(self):
        self.portal.drop_works('S91_1')
        self.publish(7)
        self.fail_seat('S91_1')
        status, report, said = self.publish(14)
        self.assertEqual((status, self.bucket.manifest()['held']['fund']['seats']['S91_1']['days'], self.wrote), (1, ['2027-01-09'], []))

    def test_what_is_held_is_remembered_also_by_a_run_that_publishes_nothing_for_too_many_failures(self):
        self.portal.drop_works('S91_1')
        for uid in TWELVE[1:]:
            self.fail_seat(uid)
        self.portal.add_works('S92_5')
        status, report, said = self.publish(7)
        self.assertEqual((status, report['sets']['fund']['refused'], report['sets']['fund']['failing']), (1, True, 12))
        self.assertEqual((self.index()[2], list(self.bucket.manifest()['held']['fund']['seats'])), (self.first[2], ['S91_1']))


class TwoHarvestersOneManifest(Weeks):
    def roster(self, n, members):
        """The Parliament record's daily publish on day `n`."""
        out, said = self.tmp / f'roster{n}', []
        with members.served() as (fetcher, host):
            self.assertTrue(parliament.harvest(out, fetcher=fetcher, say=lambda line: None, wall=lambda: day(n), env={}))
        status = publish.main(['--documents', str(out), '--instance', 'preprod', '--bucket', PREPROD, '--report', str(self.tmp / 'roster.json')],
                              bucket=self.bucket, now=day(n) + dt.timedelta(minutes=5), say=said.append, env=KEY)
        return status, json.loads((self.tmp / 'roster.json').read_text())

    def test_each_changes_its_own_kinds_and_leaves_the_others_as_they_are(self):
        members = MemberList()
        self.assertEqual(self.roster(0, members)[0], 0)
        roster = dict(self.bucket.manifest()['documents'])
        self.assertEqual(self.publish(0)[0], 0)
        both = self.bucket.manifest()['documents']
        self.assertEqual((sorted(set(both) - set(roster)), {kind: both[kind] for kind in roster}), (['fund'], roster))
        members.vacate('S15_1', 'Died')
        self.roster(1, members)     # its attendance is held, a member gone being a row fewer: the roster is published all the same
        now = self.bucket.manifest()['documents']
        self.assertEqual((now['fund'], now['roster'] != roster['roster']), (both['fund'], True))

    def test_a_roster_that_is_held_does_not_fail_the_funds_run_and_stays_held(self):
        members = MemberList()
        self.roster(0, members)
        self.publish(0)
        for uid in sorted(uid for state in members.map.values() for uid in state['seats'])[:50]:
            members.vacate(uid, 'Resigned')
        self.assertEqual(self.roster(1, members)[0], 1)
        held = self.bucket.manifest()['held']
        self.assertIn('roster', held)
        self.assertNotIn('fund', held)
        self.portal.add_works('S92_4')
        status, report, said = self.publish(7)
        self.assertEqual((status, report['held'], self.bucket.manifest()['held']), (0, {}, held))
        self.assertNotIn('HELD', said)

    def test_seats_of_the_fund_that_are_held_do_not_fail_the_rosters_run_and_stay_held(self):
        members = MemberList()
        self.set_works('S91_1', 20)
        self.publish(0)
        self.portal.drop_works('S91_1')
        self.assertEqual(self.publish(7)[0], 1)
        held = self.bucket.manifest()['held']
        status, report = self.roster(8, members)
        self.assertEqual((status, report['ok'], self.bucket.manifest()['held']), (0, True, held))
        members.vacate('S15_1', 'Died')
        self.roster(9, members)     # its attendance is held, a member gone being a row fewer
        self.assertEqual(self.bucket.manifest()['held']['fund'], held['fund'])

    def test_rolling_the_roster_back_leaves_the_fund_and_what_it_holds_as_they_are(self):
        members = MemberList()
        self.roster(0, members)
        roster = dict(self.bucket.manifest()['documents'])
        kept = day(0) + dt.timedelta(minutes=5)
        self.set_works('S91_1', 20)
        self.publish(0)
        members.vacate('S15_1', 'Died')
        self.roster(1, members)
        self.portal.drop_works('S91_1')
        self.publish(7)
        before = self.bucket.manifest()
        self.assertIn('fund', before['held'])
        status, report, said = self.publish(8, argv=['--rollback-to', kept.strftime('%Y%m%dT%H%M%SZ'),
                                                     '--only', 'roster', '--only', 'seats', '--only', 'sessions'])
        self.assertEqual(status, 0, said)
        now = self.bucket.manifest()
        three = ('roster', 'seats', 'sessions')
        self.assertEqual((now['documents'], now['held']),
                         ({**before['documents'], **{kind: roster[kind] for kind in three}}, {kind: held for kind, held in before['held'].items() if kind not in three}))
        self.assertEqual(now['documents']['fund'], before['documents']['fund'])

    def test_what_another_harvester_published_while_this_one_was_writing_is_kept(self):
        self.publish(0)
        self.portal.add_works('S92_4')
        other = {'key': 'data/mp/v1/other.0123456789ab.json', 'content': 'a' * 64, 'sha256': '0123456789ab' + 'b' * 52, 'bytes': 2,
                 'fetched_at': '2027-01-09T21:17:00Z'}
        real_put = self.bucket.put

        def put(key, data, only_if_absent=False):
            if '/fund/' in key:      # the other Harvester's whole publish lands while this run is writing its parts
                manifest = self.bucket.manifest()
                manifest['documents']['other'] = other
                manifest['held'] = {'other': {'floor': 'x', 'value': 1, 'content': 'c' * 64, 'days': ['2027-01-09']}}
                self.bucket.objects[mpdocs.MANIFEST_KEY] = mpdocs.encode(manifest)
            return real_put(key, data, only_if_absent)
        self.bucket.put = put
        status, report, said = self.publish(7)
        self.assertEqual(status, 0, said)
        manifest = self.bucket.manifest()
        self.assertEqual((manifest['documents']['other'], list(manifest['held']), sorted(manifest['documents'])), (other, ['other'], ['fund', 'other']))
        self.assertEqual(self.index()[2]['S92_4']['works'], report['sets']['fund']['works']['after'] - sum(
            seat['works'] for uid, seat in self.index()[2].items() if uid != 'S92_4'))
        self.assertIn('the manifest changed while this run was writing', said)


class RollingTheFundBack(Weeks):
    def setUp(self):
        super().setUp()
        self.publish(0)
        self.first = self.index()
        self.portal.add_works('S92_4')
        self.publish(7)

    def test_only_fund_puts_the_fund_back_and_leaves_the_other_kinds_as_they_are(self):
        manifest = self.bucket.manifest()
        stored, other = mpdocs.entry(mpdocs.document('other', dict(self.first[1]['source']), {'made': 'up'}))
        manifest['documents']['other'] = other
        self.bucket.objects[other['key']] = stored
        manifest['held'] = {'other': {'days': ['2027-01-09']}, 'fund': {'seats': {'S91_1': {}}}}
        self.bucket.objects[mpdocs.MANIFEST_KEY] = mpdocs.encode(manifest)
        status, report, said = self.publish(8, argv=['--rollback-to', '20270102T224300Z', '--only', 'fund'])
        self.assertEqual(status, 0, said)
        now = self.bucket.manifest()
        self.assertEqual((now['documents']['fund'], now['documents']['other'], now['held'], now['rolled_back_to'], now['rolled_back_only']),
                         (self.first[0], manifest['documents']['other'], {'other': {'days': ['2027-01-09']}}, '20270102T224300Z', ['fund']))
        self.assertEqual(self.index()[2], self.first[2])

    def test_what_another_harvester_published_while_the_rollback_was_reading_is_kept(self):
        stored, other = mpdocs.entry(mpdocs.document('other', dict(self.first[1]['source']), {'made': 'up'}))
        self.bucket.objects[other['key']] = stored
        held = {'other': {'days': ['2027-01-09']}}
        real_get = self.bucket.get

        def get(key):
            if key == self.first[0]['key']:      # the other Harvester's publish lands while the rollback is checking its objects
                manifest = self.bucket.manifest()
                manifest['documents']['other'] = other
                manifest['held'] = held
                self.bucket.objects[mpdocs.MANIFEST_KEY] = mpdocs.encode(manifest)
            return real_get(key)
        self.bucket.get = get
        status, report, said = self.publish(8, argv=['--rollback-to', '20270102T224300Z', '--only', 'fund'])
        self.assertEqual(status, 0, said)
        now = self.bucket.manifest()
        self.assertEqual((now['documents'], now['held']), ({'fund': self.first[0], 'other': other}, held))
        self.assertEqual((report['same'], report['documents']['other']), (['other'], {'before': other['content'], 'after': other['content']}))

    def test_a_kept_manifest_from_before_the_fund_takes_the_fund_out_and_leaves_the_other_kinds(self):
        # the manifest a roster's publish kept before any fund run: it names the other document and no fund
        stored, other = mpdocs.entry(mpdocs.document('other', dict(self.first[1]['source']), {'made': 'up'}))
        self.bucket.objects[other['key']] = stored
        kept = json.loads(self.bucket.objects['data/mp/v1/manifests/20270102T224300Z.json'])
        kept['documents'] = {'other': other}
        self.bucket.objects['data/mp/v1/manifests/20270102T224300Z.json'] = mpdocs.encode(kept)
        # since then the other Harvester published a newer document, which must stay
        newer_stored, newer = mpdocs.entry(mpdocs.document('other', dict(self.first[1]['source']), {'made': 'up', 'later': True}))
        self.bucket.objects[newer['key']] = newer_stored
        manifest = self.bucket.manifest()
        manifest['documents']['other'] = newer
        manifest['held'] = {'fund': {'seats': {'S91_1': {}}}}
        self.bucket.objects[mpdocs.MANIFEST_KEY] = mpdocs.encode(manifest)
        parts = sorted(key for key in self.bucket.objects if '/fund/' in key)
        status, report, said = self.publish(8, argv=['--rollback-to', '20270102T224300Z', '--only', 'fund'])
        self.assertEqual(status, 0, said)
        now = self.bucket.manifest()
        self.assertEqual((now['documents'], now['held'], now['rolled_back_to'], now['rolled_back_only']), ({'other': newer}, {}, '20270102T224300Z', ['fund']))
        self.assertIn('the manifest now names none of some fund documents it did', report['notes'])
        self.assertEqual(report['documents']['fund']['after'], None)
        self.assertEqual(sorted(key for key in self.bucket.objects if '/fund/' in key), parts, 'nothing is deleted: a later run can name the parts again')
        # the next pass publishes the fund again, over a manifest that names none
        status, report, said = self.publish(14)
        self.assertEqual((status, sorted(self.bucket.manifest()['documents'])), (0, ['fund', 'other']), said)

    def test_a_kept_manifest_that_names_nothing_leaves_a_manifest_that_names_nothing(self):
        kept = json.loads(self.bucket.objects['data/mp/v1/manifests/20270102T224300Z.json'])
        kept['documents'] = {}
        self.bucket.objects['data/mp/v1/manifests/20270102T224300Z.json'] = mpdocs.encode(kept)
        status, report, said = self.publish(8, argv=['--rollback-to', '20270102T224300Z', '--only', 'fund'])
        self.assertEqual((status, self.bucket.manifest()['documents']), (0, {}), said)

    def test_only_goes_with_a_rollback(self):
        with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
            publish.main(['--documents', 'x', '--only', 'fund', '--instance', 'preprod', '--bucket', PREPROD], bucket=self.bucket, env=KEY)


class TheRecordAndTheAlert(Weeks):
    def record(self, harvest_ok, status, rollback_to=''):
        said = []
        results = ['success' if harvest_ok else 'failure', 'skipped' if status is None else ('failure' if status else 'success')]
        argv = ['--harvester', 'fund', '--instance', 'preprod', '--ready-result', 'success', '--harvest-result', results[0], '--publish-result', results[1],
                '--harvest-report', str(self.tmp / 'harvest.json'), f'--rollback-to={rollback_to}']
        if status is not None:
            argv += ['--publish-report', str(self.tmp / 'publish.json')]
        with StandIn(self.hub.answer) as host:
            self.assertEqual(record.main(argv, env=dict(ENV, GITHUB_API_URL=host.url('').rstrip('/')), say=said.append), 0)
        self.logs['record'] = '\n'.join(said)

    def week(self, n):
        """Day `n` as the workflow runs it: harvest, publish when the harvest built anything, record."""
        self.logs = {}
        ok, out = self.harvest(n)
        status = self.publish(n, documents=out)[0] if ok else None
        self.record(ok, status)
        return status

    def issue(self):
        (issue,) = self.hub.issues
        return issue, '\n'.join([issue['body'], *issue['comments']])

    def last_record(self):
        key = max(self.hub.files)
        self.assertEqual(key[0], 'harvest-log')
        return key[1], json.loads(self.hub.files[key])

    def assert_silent(self, *also):
        counted = self.reports['harvest'].get('sets', {}).get('fund', {}).get('counted', {})
        works = (self.reports.get('publish', {}).get('sets', {}).get('fund') or {}).get('works', {})
        for name, log in self.logs.items():
            self.assertTrue(log, name)
            log = re.sub(r'attempt \d+( of \d+ in \d+ s)?|\d+ attempts?|#\d+|status \d+|limit of 11|15 days|three|20\d\d-\d\d-\d\dT[0-9:]+Z|20\d{6}T\d{6}Z', '', log)
            for value in {*counted.values(), *works.values(), *also} - {0, 1, 2, 3}:
                self.assertNotRegex(log, rf'(?<![0-9A-Za-z]){re.escape(str(value))}(?![0-9A-Za-z])', f'the {name} log holds a measured value')
            self.assertNotRegex(log, SEAT_ID, f'the {name} log names a seat')
            self.assertNotRegex(log, r'\d bytes|\d\.\d+ s\b', f'the {name} log holds a size or a time')
            self.assertNotIn('MEMBER', log)

    def test_a_good_week_leaves_a_check_record_with_the_seats_that_changed_and_no_issue(self):
        self.assertEqual(self.week(0), 0)
        self.assert_silent(14)
        path, found = self.last_record()
        self.assertEqual(path, 'fund/preprod/2027/20270102T224300Z.json')
        self.assertEqual((found['harvester'], found['published'], found['seats_changed'], found['sets']['fund']['seats']),
                         ('fund', ['fund'], {'fund': ALL}, {'before': 0, 'after': 14, 'same': 0}))
        self.assertEqual(self.hub.issues, [])
        self.portal.add_works('S92_4', 37)
        self.assertEqual(self.week(7), 0)
        self.assert_silent(37)
        self.assertEqual(self.last_record()[1]['seats_changed'], {'fund': ['S92_4']})
        self.assertEqual(self.week(14), 0)
        self.assertEqual(len(self.hub.files), 2, 'a run that published nothing leaves no record')

    def test_seats_that_failed_open_the_issue_which_names_them_by_reason_and_the_first_clean_week_closes_it(self):
        self.week(0)
        self.fail_seat('S91_2')
        self.fail_seat('S92_5')
        self.portal.add_works('U93_1')
        self.assertEqual(self.week(7), 1)
        self.assert_silent()
        issue, text = self.issue()
        self.assertEqual((issue['title'], issue['state']), (TITLE, 'open'))
        self.assertIn('**fund**: the record of 2 seat(s) could not be built from what mplads.mospi.gov.in answered. '
                      'Each keeps the record that is published for it.', text)
        self.assertIn('2 seat(s): S91_2, S92_5\n    member rows: status 404', text)
        self.assertIn('member rows to mplads.mospi.gov.in: status 404', text)
        self.assertNotIn('sansad.in', text)
        self.assertNotIn('its report names no failure', text)
        self.assertEqual(self.last_record()[1]['sets']['fund']['kept'], ['S91_2', 'S92_5'])
        self.portal.answers = {}
        self.assertEqual(self.week(14), 0)
        self.assertEqual(self.issue()[0]['state'], 'closed')

    def test_a_held_seat_is_named_with_its_counts_and_days(self):
        self.set_works('S91_1', 20)
        self.week(0)
        self.portal.drop_works('S91_1')
        self.assertEqual(self.week(7), 1)
        self.assert_silent(20)
        _, text = self.issue()
        self.assertIn('**fund**: the record of 1 seat(s) shrank in a way a record does not by itself, and is held back', text)
        self.assertIn('S91_1: works-to-none, 20 works published and 0 now; seen on 2027-01-09', text)
        self.assertEqual(self.last_record()[1]['sets']['fund']['held']['S91_1']['days'], ['2027-01-09'])

    def test_too_many_failures_say_that_nothing_was_published(self):
        self.week(0)
        for uid in TWELVE:
            self.fail_seat(uid)
        self.portal.add_works('S92_5')
        self.assertEqual(self.week(7), 1)
        self.assert_silent(12)
        _, text = self.issue()
        self.assertIn('**fund**: 12 seats failed or are held, more than the limit of 11. **Nothing of this run was published**', text)
        self.assertEqual(len(self.hub.files), 1, 'no manifest was written, so there is no record')

    def test_a_pass_that_built_nothing_says_where_it_stopped(self):
        self.portal.answers['getStateData'] = (403, {}, b'Forbidden' * 5)
        self.assertIsNone(self.week(0))
        self.assert_silent(45)
        _, text = self.issue()
        self.assertIn('The harvest stopped at **states**, status 403. Nothing was built and nothing was published.', text)
        self.assertIn('request `states` to `mplads.mospi.gov.in`: status 403, 45 bytes, 1 attempt(s)', text)

    def test_a_stale_index_opens_the_issue_though_no_job_failed_and_a_new_record_closes_it(self):
        self.week(0)
        self.assertEqual(self.week(21), 0)
        self.assert_silent(21)
        issue, text = self.issue()
        self.assertEqual(issue['state'], 'open')
        self.assertIn('**fund**: the published index was last built from what mplads.mospi.gov.in said at 2027-01-02T20:43:00Z, 21 days ago', text)
        self.portal.add_works('S92_4')
        self.assertEqual(self.week(28), 0)
        self.assertEqual(self.issue()[0]['state'], 'closed')

    def test_a_part_that_was_spoiled_between_the_jobs_is_named_in_the_issue_and_not_in_the_log(self):
        self.logs = {}
        ok, out = self.harvest(0)
        path = next((out / 'fund').glob('S92_1.*.json'))
        path.write_bytes(path.read_bytes() + b' ')
        self.record(ok, self.publish(0, documents=out)[0])
        self.assert_silent()
        self.assertIn('fund/S92_1: the bytes are not the ones the entry names', self.issue()[1])
        self.assertNotIn(mpdocs.MANIFEST_KEY, self.bucket.objects)

    def test_a_fund_rollback_that_failed_names_the_funds_source(self):
        self.week(0)
        status, report, said = self.publish(1, argv=['--rollback-to', '20270101T000000Z', '--only', 'fund'])
        self.record(True, status, rollback_to='20270101T000000Z')
        _, text = self.issue()
        self.assertIn('it publishes what mplads.mospi.gov.in says then', text)


class ThePlan(unittest.TestCase):
    """harvest/sets.py by itself: what is done with each seat."""

    @staticmethod
    def part(uid, works, content='a'):
        return {'key': f'data/mp/v1/fund/{uid}.{"0" * 12}.json', 'content': content * 64, 'sha256': '0' * 64, 'bytes': 1, 'fetched_at': 't', 'works': works}

    def plan(self, parts, before, failed=(), held=None, today='2027-01-09'):
        return sets.plan({'parts': parts, 'failed': {uid: 'why' for uid in failed}}, before, held, today)

    def test_the_same_content_is_left_and_other_content_is_published(self):
        made = self.plan({'S01_1': self.part('S01_1', 5), 'S01_2': self.part('S01_2', 5, 'b')}, {'S01_1': self.part('S01_1', 5), 'S01_2': self.part('S01_2', 5)})
        self.assertEqual((made['same'], made['publish'], made['held'], made['failing'], made['refused']), (['S01_1'], ['S01_2'], {}, 0, False))

    def test_a_seat_never_published_is_published_whatever_its_count(self):
        made = self.plan({'S01_1': self.part('S01_1', 0)}, {})
        self.assertEqual((made['publish'], made['held']), (['S01_1'], {}))

    def test_the_shrink_checks_at_their_edges(self):
        for before, now, check in ((10, 9, None), (10, 8, 'works-lost'), (9, 8, 'works-lost'), (1, 0, 'works-to-none'), (0, 0, None), (5, 50, None),
                                   (100, 90, None), (100, 89, 'works-lost')):
            with self.subTest(before=before, now=now):
                found = sets.shrunk(before, now)
                self.assertEqual(found[0] if found else None, check)

    def test_the_limit_counts_seats_that_failed_and_seats_that_are_held_together(self):
        before = {f'S01_{i}': self.part(f'S01_{i}', 20) for i in range(1, 14)}
        parts = {f'S01_{i}': self.part(f'S01_{i}', 0 if i <= 6 else 21, 'b') for i in range(1, 8)}
        made = self.plan(parts, before, failed=[f'S01_{i}' for i in range(8, 13)])
        self.assertEqual((made['failing'], made['refused'], made['publish']), (11, False, ['S01_7']))
        made = self.plan(parts, before, failed=[f'S01_{i}' for i in range(8, 14)])
        self.assertEqual((made['failing'], made['refused'], made['publish'], sorted(made['held'])), (12, True, [], [f'S01_{i}' for i in range(1, 7)]))

    def test_a_published_index_that_is_not_one_this_job_wrote_is_refused(self):
        good = {'schema': 'mp/v1', 'kind': 'fund', 'data': {'seats': {'S01_1': {'key': 'data/mp/v1/fund/S01_1.0123456789ab.json', 'content': 'a' * 64, 'works': 3}}}}
        self.assertEqual(list(sets.published_seats(good, 'fund')), ['S01_1'])
        for spoil in (lambda doc: doc.update(kind='roster'), lambda doc: doc['data']['seats']['S01_1'].update(works=-1),
                      lambda doc: doc['data']['seats']['S01_1'].update(key='data/mp/v1/fund/S01_2.0123456789ab.json'),
                      lambda doc: doc['data'].update(seats={'../x': doc['data']['seats']['S01_1']})):
            doc = json.loads(json.dumps(good))
            spoil(doc)
            with self.assertRaises(ValueError):
                sets.published_seats(doc, 'fund')


if __name__ == '__main__':
    unittest.main()
