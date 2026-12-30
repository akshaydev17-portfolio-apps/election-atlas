"""harvest/publish.py publishes only what changed, writes the manifest last, holds a roster under its floor, and rolls back.

    python3 -m unittest discover -s tools -p 'test_*.py'

The documents are built by the daily check from a stand-in sansad.in
(tools/mp_standin.py). The bucket is a dict in this process for most tests, so
that a test can make one write fail; the last class publishes through the real
client (harvest/r2s3.py) to a stand-in for R2's S3 API (tools/r2_standin.py),
whose key is limited to one bucket as the job's is. Nothing is sent to
Cloudflare or to a real host.

What they cannot show: that Cloudflare accepts the real token for the real
bucket. The job's first step shows that on a runner, and each run reads every
object it wrote back from the bucket and fails if any differs.
"""
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import instances, mpdocs, parliament, publish, r2s3  # noqa: E402
from mp_standin import QUIET_DAY, MemberList  # noqa: E402
from r2_standin import KEY_ID, SECRET, R2StandIn  # noqa: E402

DAY = dt.datetime(2026, 12, 30, 21, 17, 0, tzinfo=dt.timezone.utc)
PREPROD, LIVE = 'election-atlas-docs-preprod', 'election-atlas-docs'
# what the workflow puts in the publish step's environment; the values are made up
KEY = {publish.KEY_ID: KEY_ID, publish.SECRET: SECRET, publish.ACCOUNT: '0123456789abcdef0123456789abcdef'}
DAILY = ['bills', 'question-total', 'roster', 'seats', 'sessions']      # what the daily check builds when no pass is called for


def day(n):
    return DAY + dt.timedelta(days=n)


class FakeBucket:
    """A bucket in memory that remembers each write, in order."""

    name = PREPROD

    def __init__(self):
        self.objects, self.puts, self.gets, self.log = {}, [], [], []
        # part of a key whose write gets no answer / is refused / is done but answered as failed / is kept as other bytes; whose read fails
        self.fail_put = self.refuse_put = self.lost_put = self.lose = self.fail_get = None

    def get(self, key):
        self.gets.append(key)
        self.log.append(('get', key))
        if self.fail_get and self.fail_get in key:
            raise publish.Stopped(f'{key} could not be read from the bucket: 500')
        return self.objects.get(key)

    def put(self, key, data, only_if_absent=False):
        if self.refuse_put and self.refuse_put in key:
            raise publish.Stopped(f'{key} could not be written to the bucket: 403', refused=True)
        if self.fail_put and self.fail_put in key:
            raise publish.Stopped(f'{key} could not be written to the bucket: 500')
        if only_if_absent and key in self.objects:
            raise publish.Stopped(f'{key} could not be written to the bucket: 412', refused=True, exists=True)
        self.puts.append(key)
        self.log.append(('put', key))
        self.objects[key] = b'what the bucket kept instead' if self.lose and self.lose in key else data
        if self.lost_put and self.lost_put in key:
            self.lost_put = None
            raise publish.Stopped(f'{key} could not be written to the bucket: no answer')

    def manifest(self):
        return json.loads(self.objects[mpdocs.MANIFEST_KEY])


class Published(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bucket = FakeBucket()
        self.lists = MemberList()
        self.runs = 0

    def harvest(self, when, today=QUIET_DAY, published='everything', full=False):
        """One run of the Harvester over self.lists at `when`: the output directory.

        As it is, the daily check alone: a day on which nothing sits and a manifest in which every member's
        questions and every register are published already. `published=None` is a bucket with nothing in it."""
        self.runs += 1
        out = Path(self.tmp.name) / f'out{self.runs}'
        with self.lists.served() as (fetcher, host):
            self.assertTrue(parliament.harvest(out, fetcher=fetcher, say=lambda line: None, wall=lambda: when, env={'GITHUB_SHA': 'c' * 40}, today=today,
                                               published=self.lists.published() if published == 'everything' else published, full=full))
        return out

    def publish(self, n=0, documents=None, argv=None, bucket=PREPROD, env=KEY):
        """Harvest and publish on day `n`: (exit status, report, what was printed)."""
        said = []
        self.reports = getattr(self, 'reports', 0) + 1
        report = Path(self.tmp.name) / f'report{self.reports}.json'
        if argv is None:
            argv = ['--documents', str(documents or self.harvest(day(n)))]
        status = publish.main(argv + ['--instance', 'preprod', '--bucket', bucket, '--report', str(report)], bucket=self.bucket,
                              now=day(n) + dt.timedelta(minutes=3), say=said.append, env=env)
        return status, json.loads(report.read_text()), '\n'.join(said)

    def vacate(self, how_many, status='Resigned'):
        for uid in sorted(uid for state in self.lists.map.values() for uid in state['seats'])[:how_many]:
            self.lists.vacate(uid, status)


class TheFirstPublish(Published):
    def test_it_writes_the_documents_then_the_kept_manifest_then_the_manifest_last(self):
        status, report, said = self.publish()
        self.assertEqual(status, 0, said)
        self.assertEqual(len(self.bucket.puts), 7)
        self.assertEqual([key.split('/')[-1].split('.')[0] for key in self.bucket.puts[:5]], DAILY)
        self.assertEqual(self.bucket.puts[5:], ['data/mp/v1/manifests/20261230T212000Z.json', 'data/mp/v1/manifest.json'])
        self.assertIn('first publish', said)
        self.assertEqual(report['published'], DAILY)
        self.assertTrue(report['changed'])

    def test_the_manifest_names_each_document_by_key_and_hash_and_the_object_is_those_bytes(self):
        self.publish()
        manifest = self.bucket.manifest()
        self.assertEqual((manifest['schema'], manifest['published_at'], manifest['held']), ('mp/v1', '2026-12-30T21:20:00Z', {}))
        self.assertEqual(manifest['harvester']['commit'], 'c' * 40)
        self.assertEqual(sorted(manifest['documents']), DAILY)
        self.assertEqual(manifest['documents']['question-total']['covers'], f'18:{self.lists.total()}')
        for kind, found in manifest['documents'].items():
            self.assertEqual(sorted(set(found) - {'covers'}), sorted(mpdocs.ENTRY_KEYS))
            self.assertEqual(mpdocs.check_entry(kind, found, self.bucket.objects[found['key']]), [])
            self.assertEqual(found['fetched_at'], '2026-12-30T21:17:00Z')
        self.assertEqual(self.bucket.objects['data/mp/v1/manifests/20261230T212000Z.json'], self.bucket.objects[mpdocs.MANIFEST_KEY])

    def test_every_object_is_read_back_after_it_is_written(self):
        self.publish()
        for key in self.bucket.puts:
            self.assertEqual(self.bucket.log[self.bucket.log.index(('put', key)) + 1], ('get', key))
        self.assertEqual(self.bucket.log[-2:], [('put', mpdocs.MANIFEST_KEY), ('get', mpdocs.MANIFEST_KEY)])

    def test_the_report_lists_the_seat_ids_of_a_first_roster_and_names_no_member(self):
        status, report, said = self.publish()
        self.assertEqual(len(report['seats_changed']['roster']), 543)
        self.assertNotIn('Member', json.dumps(report) + said)


class ARunThatFindsNothingNew(Published):
    def test_it_writes_nothing_at_all(self):
        self.publish(0)
        before = dict(self.bucket.objects)
        status, report, said = self.publish(1)
        self.assertEqual((status, report['changed'], report['published']), (0, False, []))
        self.assertEqual(report['same'], DAILY)
        self.assertEqual(self.bucket.objects, before)
        self.assertEqual(len(self.bucket.puts), 7)
        self.assertIn('nothing new', said)
        self.assertEqual(self.bucket.manifest()['published_at'], '2026-12-30T21:20:00Z')      # and so the fetch time shown stays the last change's


class AChange(Published):
    def test_only_the_changed_document_is_written_and_the_others_keep_their_entries(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        status, report, said = self.publish(1)
        self.assertEqual((status, report['published'], report['same']), (0, ['roster'], ['bills', 'question-total', 'seats', 'sessions']))
        now = self.bucket.manifest()
        self.assertEqual(now['documents']['seats'], first['documents']['seats'])
        self.assertEqual(now['documents']['sessions'], first['documents']['sessions'])
        self.assertNotEqual(now['documents']['roster']['key'], first['documents']['roster']['key'])
        self.assertEqual(now['documents']['roster']['fetched_at'], '2026-12-31T21:17:00Z')
        self.assertEqual(len(self.bucket.puts), 7 + 3)       # the roster, the kept manifest, the manifest
        self.assertEqual(report['seats_changed'], {'roster': ['S15_1']})

    def test_nothing_is_written_over_and_the_old_roster_stays_in_the_bucket(self):
        self.publish(0)
        first = self.bucket.manifest()
        old = self.bucket.objects[first['documents']['roster']['key']]
        self.lists.seat_new_member('S03_9')
        self.publish(1)
        self.assertEqual(self.bucket.objects[first['documents']['roster']['key']], old)
        self.assertEqual([key for key in self.bucket.puts if self.bucket.puts.count(key) > 1], [mpdocs.MANIFEST_KEY] * 2)
        self.assertIn('data/mp/v1/manifests/20261230T212000Z.json', self.bucket.objects)
        self.assertIn('data/mp/v1/manifests/20261231T212000Z.json', self.bucket.objects)

    def test_a_name_already_in_the_bucket_with_other_bytes_stops_it_before_any_manifest(self):
        documents = self.harvest(day(0))
        key = json.loads((documents / mpdocs.INDEX).read_text())['documents']['roster']['key']
        self.bucket.objects[key] = b'something else'
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual(status, 1)
        self.assertIn('nothing is written over', report['failure'])
        self.assertEqual(self.bucket.objects[key], b'something else')
        self.assertNotIn(mpdocs.MANIFEST_KEY, self.bucket.objects)

    def test_a_document_already_there_with_the_same_bytes_is_not_written_again(self):
        documents = self.harvest(day(0))
        self.bucket.fail_put = 'manifests/'
        self.assertEqual(self.publish(0, documents=documents)[0], 1)       # stopped after the documents, before the manifest
        self.assertNotIn(mpdocs.MANIFEST_KEY, self.bucket.objects)
        self.bucket.fail_put = None
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual(status, 0, said)
        self.assertEqual(len([key for key in self.bucket.puts if 'roster.' in key]), 1)
        self.assertIn('was already in the bucket with these bytes', said)


class WhatStopsAPublish(Published):
    def test_a_bucket_that_cannot_be_read_is_never_taken_for_an_empty_one(self):
        self.publish(0)
        self.bucket.fail_get = 'manifest.json'
        self.lists.vacate('S15_1', 'Died')
        puts = len(self.bucket.puts)
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)
        self.assertIn('could not be read', report['failure'])
        self.assertEqual(len(self.bucket.puts), puts)

    def test_a_write_that_fails_leaves_the_old_manifest_and_so_the_old_set(self):
        self.publish(0)
        first = self.bucket.objects[mpdocs.MANIFEST_KEY]
        self.lists.vacate('S15_1', 'Died')
        self.bucket.fail_put = 'roster.'
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)
        self.assertEqual(self.bucket.objects[mpdocs.MANIFEST_KEY], first)

    def test_an_object_that_reads_back_differently_stops_it_before_the_manifest(self):
        self.publish(0)
        first = self.bucket.objects[mpdocs.MANIFEST_KEY]
        self.lists.vacate('S15_1', 'Died')
        self.bucket.lose = 'roster.'
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)
        self.assertIn('read back from the bucket is not what was written', report['failure'])
        self.assertEqual(self.bucket.objects[mpdocs.MANIFEST_KEY], first)

    def test_a_name_the_bucket_itself_says_is_taken_is_not_written_over(self):
        # between this run's look and its write somebody else took the name: the bucket refuses the write (If-None-Match)
        documents = self.harvest(day(0))
        key = json.loads((documents / mpdocs.INDEX).read_text())['documents']['roster']['key']
        real_get = self.bucket.get

        def get(asked):
            found = real_get(asked)
            if asked == key and key not in self.bucket.objects:
                self.bucket.objects[key] = b'somebody else got there first'
            return found
        self.bucket.get = get
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual(status, 1)
        self.assertIn('nothing is written over', report['failure'])
        self.assertEqual(self.bucket.objects[key], b'somebody else got there first')
        self.assertNotIn(mpdocs.MANIFEST_KEY, self.bucket.objects)


class TheLastWrite(Published):
    """The manifest itself. Before it is sent a failure leaves the old set, for certain. Once it is sent, the run must not say so."""

    def test_a_manifest_the_bucket_refuses_leaves_the_old_set_and_says_so(self):
        self.publish(0)
        first = self.bucket.objects[mpdocs.MANIFEST_KEY]
        self.lists.vacate('S15_1', 'Died')
        self.bucket.refuse_put = 'v1/manifest.json'
        status, report, said = self.publish(1)
        self.assertEqual((status, report['changed']), (1, False))
        self.assertNotIn('manifest', report)
        self.assertEqual(self.bucket.objects[mpdocs.MANIFEST_KEY], first)

    def test_a_manifest_that_was_written_and_cannot_be_read_back_is_reported_as_possibly_published(self):
        self.publish(0)
        self.lists.vacate('S15_1', 'Died')
        real_get, reads = self.bucket.get, []

        def get(key):
            reads.append(key)
            # the first is the read before publishing, the second the one just before the manifest is written
            if key == mpdocs.MANIFEST_KEY and len([k for k in reads if k == mpdocs.MANIFEST_KEY]) == 3:
                raise publish.Stopped(f'{key} could not be read from the bucket: no answer')
            return real_get(key)
        self.bucket.get = get
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)
        self.assertEqual((report['ok'], report['changed'], report['published']), (False, True, ['roster']))
        self.assertEqual(report['manifest'], {'stamp': '20261231T212000Z', 'sha256': mpdocs.sha256(self.bucket.objects[mpdocs.MANIFEST_KEY]), 'confirmed': False})
        self.assertIn('was written and could not be read back', report['failure'])
        self.assertIn('UNCONFIRMED', said)
        self.assertEqual(report['seats_changed'], {'roster': ['S15_1']}, 'the record job can still say what this publish changed')

    def test_a_manifest_whose_write_got_no_answer_may_or_may_not_be_published(self):
        for went_through in (True, False):
            with self.subTest(went_through=went_through):
                self.bucket = FakeBucket()
                setattr(self.bucket, 'lost_put' if went_through else 'fail_put', 'v1/manifest.json')
                status, report, said = self.publish(0)
                self.assertEqual((status, report['ok'], report['changed'], report['manifest']['confirmed']), (1, False, True, False))
                self.assertIn('may or may not have been written', report['failure'])
                self.assertEqual(mpdocs.MANIFEST_KEY in self.bucket.objects, went_through)

    def test_a_manifest_that_reads_back_as_something_else_is_unconfirmed(self):
        self.bucket.lose = 'v1/manifest.json'
        status, report, said = self.publish(0)
        self.assertEqual((status, report['manifest']['confirmed']), (1, False))
        self.assertIn('reads back as something else', report['failure'])

    def test_a_confirmed_manifest_says_so(self):
        status, report, said = self.publish(0)
        self.assertEqual((status, report['manifest']['confirmed']), (0, True))

    def test_a_rollback_whose_manifest_cannot_be_confirmed_says_the_same(self):
        self.publish(0)
        self.lists.vacate('S15_1', 'Died')
        self.publish(1)
        self.bucket.lost_put = 'v1/manifest.json'
        status, report, said = self.publish(2, argv=['--rollback-to', '20261230T212000Z'])
        self.assertEqual((status, report['changed'], report['manifest']['confirmed'], report['rolled_back_to']), (1, True, False, '20261230T212000Z'))

    def test_documents_that_are_not_the_ones_their_index_names_are_refused(self):
        documents = self.harvest(day(0))
        roster = next(documents.glob('roster.*.json'))
        doc = json.loads(roster.read_text())
        doc['data']['seats']['S15_1']['sitting']['name'] = 'Somebody Else'
        roster.write_bytes(mpdocs.encode(doc))
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual(status, 1)
        self.assertIn('not what their index says', report['failure'])
        self.assertEqual(self.bucket.puts, [])

    def test_a_document_from_a_publisher_that_is_not_allow_listed_is_refused_even_with_a_matching_index(self):
        documents = self.harvest(day(0))
        index = json.loads((documents / mpdocs.INDEX).read_text())
        roster = next(documents.glob('roster.*.json'))
        doc = json.loads(roster.read_text())
        doc['source'].update(publisher='somebody', url='https://example.org/list')
        stored, found = mpdocs.entry(doc)
        (documents / found['key'].rsplit('/', 1)[-1]).write_bytes(stored)
        index['documents']['roster'] = dict(found, floors=[])
        (documents / mpdocs.INDEX).write_bytes(mpdocs.encode(index))
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual(status, 1)
        self.assertIn('not on the allow-list', report['failure'])
        self.assertEqual(self.bucket.puts, [])

    def test_an_index_that_names_a_key_outside_the_mp_prefix_is_refused(self):
        documents = self.harvest(day(0))
        index = json.loads((documents / mpdocs.INDEX).read_text())
        index['documents']['roster']['key'] = 'data/state-legislation/x.json'
        (documents / mpdocs.INDEX).write_bytes(mpdocs.encode(index))
        status, report, said = self.publish(0, documents=documents)
        self.assertEqual((status, self.bucket.puts), (1, []))

    def test_a_manifest_in_the_bucket_that_this_job_did_not_write_stops_it(self):
        for found in (b'not json', b'{"schema": "mp/v0", "documents": {}}', b'{"schema": "mp/v1", "documents": {"roster": {"key": "x"}}}'):
            self.bucket.objects = {mpdocs.MANIFEST_KEY: found}
            status, report, said = self.publish(0)
            self.assertEqual(status, 1, found)
            self.assertEqual(self.bucket.objects, {mpdocs.MANIFEST_KEY: found})

    def test_a_directory_with_no_index_is_refused(self):
        status, report, said = self.publish(0, documents=Path(self.tmp.name))
        self.assertEqual(status, 1)
        self.assertIn('no readable index.json', report['failure'])


class SessionsThatCannotBeBuilt(Published):
    """The session list gives the Lok Sabha's number and a sitting date that is no date: the rest is published, and the run fails."""

    def spoil(self):
        self.lists.sessions[1]['sessions'][0]['dates'].append('2026-12-03')

    def test_the_roster_is_published_and_the_manifest_keeps_its_sessions_entry_and_the_run_fails(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        self.spoil()
        status, report, said = self.publish(1)
        self.assertEqual((status, report['ok'], report['changed'], report['published'], report['same']), (1, False, True, ['roster'], ['bills', 'seats']))
        self.assertEqual(report['unbuilt'], {'sessions': 'a sitting date that is not dd/mm/yyyy'})
        now = self.bucket.manifest()
        self.assertEqual(now['documents']['sessions'], first['documents']['sessions'])
        self.assertNotEqual(now['documents']['roster'], first['documents']['roster'])
        self.assertIn('NOT BUILT: sessions', said)

    def test_a_first_publish_names_no_sessions_document_until_one_can_be_built(self):
        self.spoil()
        status, report, said = self.publish(0)
        self.assertEqual((status, report['published'], report['manifest']['confirmed']), (1, ['bills', 'roster', 'seats'], True))
        self.assertEqual(sorted(self.bucket.manifest()['documents']), ['bills', 'roster', 'seats'])
        self.lists = MemberList()
        status, report, said = self.publish(1)
        self.assertEqual((status, report['published'], report['unbuilt']), (0, ['question-total', 'sessions'], {}))
        self.assertEqual(sorted(self.bucket.manifest()['documents']), DAILY)

    def test_with_nothing_else_new_nothing_is_written_and_the_run_still_fails(self):
        self.publish(0)
        before = dict(self.bucket.objects)
        self.spoil()
        status, report, said = self.publish(1)
        self.assertEqual((status, report['ok'], report['changed'], report['same']), (1, False, False, ['bills', 'roster', 'seats']))
        self.assertEqual(self.bucket.objects, before)


class ARosterUnderItsFloor(Published):
    """493 sitting members where the floor is 500: a fault in the list, or the world?"""

    def test_it_is_held_and_the_published_roster_stays(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.vacate(50)
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)                                  # a red run: the alert job opens the issue
        built = report['documents']['roster']['after']
        self.assertEqual(report['held'], {'roster': {'floor': 'sitting-members', 'value': 493, 'content': built, 'days': ['2026-12-31']}})
        self.assertNotEqual(built, first['documents']['roster']['content'])
        now = self.bucket.manifest()
        self.assertEqual(now['documents'], first['documents'])       # the roster readers get is the one from before
        self.assertEqual(now['held'], report['held'])
        self.assertIn('held, day 1 of 3', report['notes'][0])
        self.assertIn('roster: failed its check sitting-members, whose floor is 500: held', said)
        self.assertEqual([key for key in self.bucket.puts if 'roster.' in key], [first['documents']['roster']['key']])

    def test_the_rest_is_still_published_when_the_roster_is_held(self):
        self.publish(0)
        self.vacate(50)
        self.lists.sessions[1]['sessions'].append({'sessionNo': 10, 'sessionPeriod': ['01/02/2027 to 05/02/2027'], 'dates': ['01/02/2027']})
        status, report, said = self.publish(1)
        self.assertEqual((status, report['published'], sorted(report['held'])), (1, ['sessions'], ['roster']))
        self.assertEqual(len(json.loads(self.bucket.objects[self.bucket.manifest()['documents']['sessions']['key']])['data']['sessions']), 3)

    def test_a_first_roster_under_its_floor_is_held_and_no_roster_is_published(self):
        self.vacate(50)
        status, report, said = self.publish(0)
        self.assertEqual(status, 1)
        self.assertEqual(sorted(self.bucket.manifest()['documents']), ['bills', 'question-total', 'seats', 'sessions'])

    def test_the_same_roster_on_a_second_run_of_the_same_day_does_not_count_twice(self):
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        puts = len(self.bucket.puts)
        status, report, said = self.publish(1)
        self.assertEqual((status, report['changed']), (1, False))
        self.assertEqual(len(self.bucket.puts), puts)
        self.assertEqual(self.bucket.manifest()['held']['roster']['days'], ['2026-12-31'])

    def test_the_same_roster_on_three_different_days_is_published_on_the_third(self):
        self.publish(0)
        self.vacate(50)
        self.assertEqual(self.publish(1)[0], 1)
        self.assertEqual(self.publish(2)[0], 1)
        self.assertEqual(self.bucket.manifest()['held']['roster']['days'], ['2026-12-31', '2027-01-01'])
        status, report, said = self.publish(3)
        self.assertEqual((status, report['published'], report['held']), (0, ['roster'], {}))
        manifest = self.bucket.manifest()
        self.assertEqual(manifest['held'], {})
        roster = json.loads(self.bucket.objects[manifest['documents']['roster']['key']])
        self.assertEqual(sum(1 for seat in roster['data']['seats'].values() if seat['sitting']), 493)
        self.assertIn('the same document was built on 3 days', report['notes'][0])
        self.assertIn('released', said)

    def test_another_count_starts_the_days_again(self):
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        self.publish(2)
        self.vacate(51)
        status, report, said = self.publish(3)
        self.assertEqual(status, 1)
        self.assertEqual((report['held']['roster']['value'], report['held']['roster']['days']), (492, ['2027-01-02']))

    def test_the_same_count_with_other_seats_empty_is_another_roster_and_starts_the_days_again(self):
        # 493 sitting members on three days, but on the third a seat is back and another is gone: that roster was seen once
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        self.publish(2)
        seats = sorted(uid for state in self.lists.map.values() for uid in state['seats'])
        self.lists = MemberList()
        for uid in seats[1:51]:
            self.lists.vacate(uid, 'Resigned')
        status, report, said = self.publish(3)
        self.assertEqual(status, 1, said)
        self.assertEqual((report['held']['roster']['value'], report['held']['roster']['days']), (493, ['2027-01-02']))
        self.assertEqual(report['published'], [])
        published = json.loads(self.bucket.objects[self.bucket.manifest()['documents']['roster']['key']])
        self.assertEqual(sum(1 for seat in published['data']['seats'].values() if seat['sitting']), 543, 'the roster readers get is still the first')

    def test_a_roster_back_over_its_floor_clears_what_was_held(self):
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        self.lists = MemberList()
        status, report, said = self.publish(2)
        self.assertEqual((status, report['held']), (0, {}))
        self.assertEqual(self.bucket.manifest()['held'], {})


class ARollback(Published):
    def test_it_puts_back_the_set_a_kept_manifest_names_and_writes_no_document(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        self.publish(1)
        puts = len(self.bucket.puts)
        status, report, said = self.publish(2, argv=['--rollback-to', '20261230T212000Z'])
        self.assertEqual(status, 0, said)
        now = self.bucket.manifest()
        self.assertEqual(now['documents'], first['documents'])
        self.assertEqual(now['rolled_back_to'], '20261230T212000Z')
        self.assertEqual(self.bucket.puts[puts:], ['data/mp/v1/manifests/20270101T212000Z.json', mpdocs.MANIFEST_KEY])
        self.assertEqual((report['published'], report['rolled_back_to']), (['roster'], '20261230T212000Z'))

    def test_only_the_named_documents_are_put_back_and_the_rest_stay_as_they_are(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        self.publish(1)
        # an entry of another Harvester, and one of this Harvester under another name, both published since
        now = self.bucket.manifest()
        now['documents']['fund'] = now['documents']['sessions']
        now['documents']['questions/S15_1.open'] = now['documents']['seats']
        self.bucket.objects[mpdocs.MANIFEST_KEY] = json.dumps(now).encode()

        with mock.patch.object(mpdocs, 'check_entry', return_value=[]):     # the two made-up entries borrow another document's bytes
            status, report, said = self.publish(2, argv=['--rollback-to', '20261230T212000Z', '--only', 'roster'])
        self.assertEqual(status, 0, said)
        after = self.bucket.manifest()
        self.assertEqual(after['documents'], dict(now['documents'], roster=first['documents']['roster']))
        self.assertEqual((after['rolled_back_to'], after['rolled_back_only']), ('20261230T212000Z', ['roster']))

        with mock.patch.object(mpdocs, 'check_entry', return_value=[]):
            status, report, said = self.publish(3, argv=['--rollback-to', '20261230T212000Z', '--only', 'questions'])
        self.assertEqual(status, 0, said)
        self.assertEqual(sorted(self.bucket.manifest()['documents']), sorted([*first['documents'], 'fund']),
                         'a document from before the kept manifest is taken out, and only one of the name asked for')
        self.assertNotIn('S15_1', said)

    def test_a_time_no_manifest_was_kept_for_is_refused(self):
        self.publish(0)
        puts = len(self.bucket.puts)
        status, report, said = self.publish(1, argv=['--rollback-to', '20250101T000000Z'])
        self.assertEqual(status, 1)
        self.assertIn('the bucket holds no', report['failure'])
        self.assertEqual(len(self.bucket.puts), puts)

    def test_a_time_that_is_not_a_time_is_refused_before_the_bucket_is_asked(self):
        status, report, said = self.publish(1, argv=['--rollback-to', '../../manifest'])
        self.assertEqual(status, 1)
        self.assertEqual(self.bucket.gets, [])

    def test_a_set_with_an_object_missing_or_changed_is_not_put_back(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        self.publish(1)
        current = self.bucket.objects[mpdocs.MANIFEST_KEY]
        key = first['documents']['roster']['key']
        for broken in (None, b'other bytes'):
            if broken is None:
                kept = self.bucket.objects.pop(key)
            else:
                self.bucket.objects[key] = broken
            status, report, said = self.publish(2, argv=['--rollback-to', '20261230T212000Z'])
            self.assertEqual(status, 1)
            self.assertIn('cannot be put back', report['failure'])
            self.assertEqual(self.bucket.objects[mpdocs.MANIFEST_KEY], current)
            self.bucket.objects[key] = kept


class TheGuard(Published):
    """The job is pre-prod's. It refuses any other bucket before it reads a key or sends a request."""

    def test_the_live_bucket_is_refused_whatever_else_is_right(self):
        documents = self.harvest(day(0))
        for argv in (['--documents', str(documents)], ['--rollback-to', '20261230T212000Z'], ['--check']):
            for bucket in (LIVE, 'election-atlas-docs-preprod-2', '', 'ELECTION-ATLAS-DOCS-PREPROD'):
                with self.subTest(argv=argv[0], bucket=bucket):
                    status, report, said = self.publish(0, argv=argv, bucket=bucket)
                    self.assertEqual(status, 1)
                    self.assertIn('refused: the bucket given is', report['failure'])
                    self.assertIn(f"the preprod instance writes '{PREPROD}' and nothing else", report['failure'])
        self.assertEqual((self.bucket.gets, self.bucket.puts), ([], []))

    def test_there_is_one_instance_and_no_other_can_be_asked_for(self):
        self.assertEqual(instances.INSTANCES, {'preprod': {'label': 'pre-prod', 'environment': 'preprod', 'bucket': PREPROD}})
        for instance in ('production', 'live', ''):
            with self.assertRaises(SystemExit), mock.patch('sys.stderr', io.StringIO()):
                publish.main(['--check', '--instance', instance, '--bucket', LIVE], bucket=self.bucket, env=KEY)
            with self.assertRaises(instances.Refused):
                instances.target(instance, LIVE)
        for missing in (['--instance', 'preprod'], ['--bucket', PREPROD]):
            with self.assertRaises(SystemExit), mock.patch('sys.stderr', io.StringIO()):
                publish.main(['--check', *missing], bucket=self.bucket, env=KEY)        # neither is assumed
        self.assertEqual(self.bucket.gets, [])

    def test_the_worker_config_must_bind_that_bucket_for_pre_prod_and_another_for_live(self):
        def config(preprod, live):
            return {'r2_buckets': [{'binding': 'DOCS', 'bucket_name': live}], 'd1_databases': [{'binding': 'DB', 'database_name': 'a'}],
                    'env': {'preprod': {'r2_buckets': [{'binding': 'DOCS', 'bucket_name': preprod}], 'd1_databases': [{'binding': 'DB', 'database_name': 'b'}]}}}
        self.assertEqual(instances.target('preprod', PREPROD, config(PREPROD, LIVE)), PREPROD)
        self.assertEqual(instances.target('preprod', PREPROD), PREPROD, 'and the config in this checkout does')
        for preprod, live, why in ((LIVE, LIVE, 'binds'), ('another-bucket', LIVE, 'binds'), (PREPROD, PREPROD, 'live environment too')):
            with self.subTest(preprod=preprod, live=live), self.assertRaises(instances.Refused) as raised:
                instances.target('preprod', PREPROD, config(preprod, live))
            self.assertIn(why, str(raised.exception))
        with self.assertRaises(instances.Refused):
            instances.target('preprod', PREPROD, {'env': {}})


class TheKey(Published):
    """Read from the job's own three variables. One that is missing stops the run by name; nothing else is tried."""

    def test_a_missing_secret_stops_it_by_name_before_any_request_and_no_other_credential_is_used(self):
        documents = self.harvest(day(0))
        deploy_token = {'CLOUDFLARE_API_TOKEN': 'the-deploy-token', 'AWS_ACCESS_KEY_ID': 'x', 'AWS_SECRET_ACCESS_KEY': 'y'}
        for missing in ([publish.KEY_ID], [publish.SECRET], [publish.ACCOUNT], [publish.KEY_ID, publish.SECRET]):
            for blank in (None, '', '  '):
                env = {**KEY, **deploy_token, **{name: blank for name in missing}}
                env = {name: value for name, value in env.items() if value is not None}
                for argv in (['--check'], ['--documents', str(documents)], ['--rollback-to', '20261230T212000Z']):
                    with self.subTest(missing=missing, blank=blank, argv=argv[0]):
                        status, report, said = self.publish(0, argv=argv, env=env)
                        self.assertEqual(status, 1)
                        for name in missing:
                            self.assertIn(name, report['failure'])
                        self.assertIn(' not set: ', report['failure'])
                        self.assertIn('of the GitHub environment preprod', report['failure'])
                        self.assertNotIn('the-deploy-token', json.dumps(report) + said)
        self.assertEqual((self.bucket.gets, self.bucket.puts), ([], []))

    def test_an_account_id_that_is_not_one_stops_it(self):
        status, report, said = self.publish(0, argv=['--check'], env={**KEY, publish.ACCOUNT: 'not-an-account.example'})
        self.assertEqual(status, 1)
        self.assertIn('not 32 hex digits', report['failure'])
        self.assertEqual(self.bucket.gets, [])

    def test_nothing_of_the_key_is_printed_or_reported(self):
        status, report, said = self.publish(0)
        self.assertEqual(status, 0)
        for value in KEY.values():
            self.assertNotIn(value, json.dumps(report) + said)

    def test_the_check_reads_the_manifest_once_and_writes_nothing(self):
        status, report, said = self.publish(0, argv=['--check'])
        self.assertEqual((status, report), (0, {'ok': True, 'changed': False, 'checked': True}))
        self.assertIn('no manifest is published yet', said)
        self.publish(0)
        gets, puts = len(self.bucket.gets), len(self.bucket.puts)
        status, report, said = self.publish(1, argv=['--check'])
        self.assertEqual(status, 0)
        self.assertIn('its manifest was published 2026-12-30T21:20:00Z', said)
        self.assertEqual((self.bucket.gets[gets:], len(self.bucket.puts)), ([mpdocs.MANIFEST_KEY], puts))

    def test_the_check_fails_when_the_bucket_cannot_be_read(self):
        self.bucket.fail_get = 'manifest.json'
        status, report, said = self.publish(0, argv=['--check'])
        self.assertEqual(status, 1)
        self.assertIn('could not be read from the bucket', report['failure'])


class ThroughTheRealClient(Published):
    """The same publish through harvest/r2s3.py to a stand-in for R2's S3 API whose key is limited to one bucket."""

    def serve(self, allowed, fail=None):
        r2 = R2StandIn(buckets=[PREPROD, LIVE], allowed=allowed, fail=fail)
        r2.__enter__()
        self.addCleanup(r2.__exit__, None, None, None)
        self.bucket = publish.Bucket(r2s3.R2Bucket(r2.endpoint, PREPROD, r2.key_id, r2.secret, sleep=lambda seconds: None))
        return r2

    def test_a_first_publish_a_change_and_a_run_with_nothing_new(self):
        r2 = self.serve([PREPROD])
        self.assertEqual(self.publish(0, argv=['--check'])[0], 0)
        status, report, said = self.publish(0)
        self.assertEqual((status, report['published'], report['manifest']['confirmed']), (0, DAILY, True), said)
        held = r2.objects[PREPROD]
        manifest = json.loads(held[mpdocs.MANIFEST_KEY])
        self.assertEqual(sorted(held), sorted([mpdocs.MANIFEST_KEY, 'data/mp/v1/manifests/20261230T212000Z.json',
                                               *[found['key'] for found in manifest['documents'].values()]]))
        for kind, found in manifest['documents'].items():
            self.assertEqual(mpdocs.check_entry(kind, found, held[found['key']]), [])
        writes = [request for request in r2.requests if request.method == 'PUT']
        self.assertEqual([request.path for request in writes][-1], f'/{PREPROD}/{mpdocs.MANIFEST_KEY}', 'the manifest last')
        self.assertEqual([request.headers.get('if-none-match') for request in writes], ['*', '*', '*', '*', '*', '*', None],
                         'every name but the manifest\'s is written only if the bucket does not hold it')
        before = len(r2.requests)
        status, report, said = self.publish(1)
        self.assertEqual((status, report['changed']), (0, False))
        self.assertEqual([request.method for request in r2.requests[before:]], ['GET'], 'nothing new: the manifest is read and nothing is written')
        self.lists.vacate('S15_1', 'Died')
        status, report, said = self.publish(2)
        self.assertEqual((status, report['published'], report['seats_changed']), (0, ['roster'], {'roster': ['S15_1']}))
        self.assertEqual(r2.objects[LIVE], {}, 'the other bucket was never written')
        self.assertEqual({request.path.split('/')[1] for request in r2.requests}, {PREPROD}, 'nor asked for')

    def test_a_key_that_is_not_for_this_bucket_fails_the_check_and_the_publish_and_writes_nothing(self):
        r2 = self.serve([LIVE])       # a key made for another bucket
        for argv in (['--check'], None):
            status, report, said = self.publish(0, argv=argv)
            self.assertEqual(status, 1)
            self.assertIn('status 403 AccessDenied', report['failure'])
        self.assertEqual((r2.objects[PREPROD], r2.objects[LIVE]), ({}, {}))

    def test_a_write_the_bucket_did_but_answered_as_failed_is_sent_again_found_there_and_kept(self):
        r2 = self.serve([PREPROD], fail=lambda method, name, key, count: 'lost' if method == 'PUT' and 'roster.' in key and count == 1 else None)
        status, report, said = self.publish(0)
        self.assertEqual((status, report['published']), (0, DAILY), said)
        self.assertEqual(sorted(json.loads(r2.objects[PREPROD][mpdocs.MANIFEST_KEY])['documents']), DAILY)

    def test_a_manifest_whose_write_or_read_back_is_cut_short_is_reported_as_unconfirmed(self):
        for method, first_cut in (('PUT', 1), ('GET', 2)):          # the first GET is the read before publishing
            with self.subTest(method=method):
                r2 = self.serve([PREPROD], fail=lambda asked, name, key, count: 'cut' if (asked, key) == (method, mpdocs.MANIFEST_KEY) and count >= first_cut else None)
                status, report, said = self.publish(0)
                self.assertEqual((status, report['ok'], report['changed'], report['manifest']['confirmed']), (1, False, True, False))
                self.assertIn('no answer (IncompleteRead)', report['failure'])
                self.assertIn(mpdocs.MANIFEST_KEY, r2.objects[PREPROD])

    def test_a_document_whose_write_is_never_answered_whole_stops_it_with_a_report_and_no_manifest(self):
        r2 = self.serve([PREPROD], fail=lambda method, name, key, count: 'cut refusal' if method == 'PUT' else None)
        status, report, said = self.publish(0)
        self.assertEqual((status, report['changed']), (1, False))
        self.assertIn('no answer (IncompleteRead)', report['failure'])
        self.assertEqual(r2.objects[PREPROD], {})


if __name__ == '__main__':
    unittest.main()
