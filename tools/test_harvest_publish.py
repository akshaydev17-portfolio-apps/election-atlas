"""harvest/publish.py publishes only what changed, writes the manifest last, holds a roster under its floor, and rolls back.

    python3 -m unittest discover -s tools -p 'test_*.py'

The bucket is a dict in this process, and the documents are built by the daily
check from a stand-in sansad.in (tools/mp_standin.py). Nothing is sent to
Cloudflare or to a real host.

What they cannot show: that wrangler, with the token the job is given, reads
and writes the real bucket, and that its words for a missing object are still
the ones matched here. The first scheduled run shows both: it reads every
object it wrote back from the bucket and fails if any differs.
"""
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import mpdocs, parliament, publish  # noqa: E402
from mp_standin import MemberList  # noqa: E402

DAY = dt.datetime(2026, 12, 30, 21, 17, 0, tzinfo=dt.timezone.utc)


def day(n):
    return DAY + dt.timedelta(days=n)


class FakeBucket:
    """A bucket in memory that remembers each write, in order."""

    def __init__(self):
        self.objects, self.puts, self.gets, self.log = {}, [], [], []
        self.fail_put = self.fail_get = self.lose = None

    def get(self, key):
        self.gets.append(key)
        self.log.append(('get', key))
        if self.fail_get and self.fail_get in key:
            raise publish.Stopped(f'{key} could not be read from the bucket: 500')
        return self.objects.get(key)

    def put(self, key, data):
        if self.fail_put and self.fail_put in key:
            raise publish.Stopped(f'{key} could not be written to the bucket: 500')
        self.puts.append(key)
        self.log.append(('put', key))
        self.objects[key] = b'what the bucket kept instead' if self.lose and self.lose in key else data

    def manifest(self):
        return json.loads(self.objects[mpdocs.MANIFEST_KEY])


class Published(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bucket = FakeBucket()
        self.lists = MemberList()
        self.runs = 0

    def harvest(self, when):
        """One daily check of self.lists at `when`: the output directory."""
        self.runs += 1
        out = Path(self.tmp.name) / f'out{self.runs}'
        with self.lists.served() as (fetcher, host):
            self.assertTrue(parliament.harvest(out, fetcher=fetcher, say=lambda line: None, wall=lambda: when,
                                               env={'GITHUB_SHA': 'c' * 40}))
        return out

    def publish(self, n=0, documents=None, argv=None):
        """Harvest and publish on day `n`: (exit status, report, what was printed)."""
        said = []
        report = Path(self.tmp.name) / f'report{self.runs}-{n}.json'
        documents = documents or self.harvest(day(n))
        argv = argv or ['--documents', str(documents)]
        with mock.patch.dict(os.environ):
            os.environ.pop('GITHUB_OUTPUT', None)
            status = publish.main(argv + ['--bucket', 'a-bucket', '--report', str(report)], bucket=self.bucket,
                                  now=day(n) + dt.timedelta(minutes=3), say=said.append)
        return status, json.loads(report.read_text()), '\n'.join(said)

    def vacate(self, how_many, status='Resigned'):
        for uid in sorted(uid for state in self.lists.map.values() for uid in state['seats'])[:how_many]:
            self.lists.vacate(uid, status)


class TheFirstPublish(Published):
    def test_it_writes_the_three_documents_then_the_kept_manifest_then_the_manifest_last(self):
        status, report, said = self.publish()
        self.assertEqual(status, 0, said)
        self.assertEqual(len(self.bucket.puts), 5)
        self.assertEqual([key.split('/')[-1].split('.')[0] for key in self.bucket.puts[:3]], ['roster', 'seats', 'sessions'])
        self.assertEqual(self.bucket.puts[3:], ['data/mp/v1/manifests/20261230T212000Z.json', 'data/mp/v1/manifest.json'])
        self.assertIn('first publish', said)
        self.assertEqual(report['published'], ['roster', 'seats', 'sessions'])
        self.assertTrue(report['changed'])

    def test_the_manifest_names_each_document_by_key_and_hash_and_the_object_is_those_bytes(self):
        self.publish()
        manifest = self.bucket.manifest()
        self.assertEqual((manifest['schema'], manifest['published_at'], manifest['held']), ('mp/v1', '2026-12-30T21:20:00Z', {}))
        self.assertEqual(manifest['harvester']['commit'], 'c' * 40)
        self.assertEqual(sorted(manifest['documents']), ['roster', 'seats', 'sessions'])
        for kind, found in manifest['documents'].items():
            self.assertEqual(sorted(found), sorted(mpdocs.ENTRY_KEYS))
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
        self.assertEqual(report['same'], ['roster', 'seats', 'sessions'])
        self.assertEqual(self.bucket.objects, before)
        self.assertEqual(len(self.bucket.puts), 5)
        self.assertIn('nothing new', said)
        self.assertEqual(self.bucket.manifest()['published_at'], '2026-12-30T21:20:00Z')      # and so the fetch time shown stays the last change's

    def test_it_tells_the_workflow_nothing_changed(self):
        self.publish(0)
        documents = self.harvest(day(1))
        with tempfile.NamedTemporaryFile('r+') as output, mock.patch.dict(os.environ, {'GITHUB_OUTPUT': output.name}):
            publish.main(['--documents', str(documents), '--bucket', 'a-bucket'], bucket=self.bucket, now=day(1), say=lambda line: None)
            self.assertEqual(output.read(), 'changed=false\n')


class AChange(Published):
    def test_only_the_changed_document_is_written_and_the_others_keep_their_entries(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.lists.vacate('S15_1', 'Died')
        status, report, said = self.publish(1)
        self.assertEqual((status, report['published'], report['same']), (0, ['roster'], ['seats', 'sessions']))
        now = self.bucket.manifest()
        self.assertEqual(now['documents']['seats'], first['documents']['seats'])
        self.assertEqual(now['documents']['sessions'], first['documents']['sessions'])
        self.assertNotEqual(now['documents']['roster']['key'], first['documents']['roster']['key'])
        self.assertEqual(now['documents']['roster']['fetched_at'], '2026-12-31T21:17:00Z')
        self.assertEqual(len(self.bucket.puts), 5 + 3)       # the roster, the kept manifest, the manifest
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

    def test_a_manifest_that_reads_back_differently_fails_the_run(self):
        self.bucket.lose = 'v1/manifest.json'
        status, report, said = self.publish(0)
        self.assertEqual(status, 1)
        self.assertIn('manifest.json read back', report['failure'])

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


class ARosterUnderItsFloor(Published):
    """493 sitting members where the floor is 500: a fault in the list, or the world?"""

    def test_it_is_held_and_the_published_roster_stays(self):
        self.publish(0)
        first = self.bucket.manifest()
        self.vacate(50)
        status, report, said = self.publish(1)
        self.assertEqual(status, 1)                                  # a red run: the alert job opens the issue
        self.assertEqual(report['held'], {'roster': {'floor': 'sitting-members', 'value': 493, 'days': ['2026-12-31']}})
        now = self.bucket.manifest()
        self.assertEqual(now['documents'], first['documents'])       # the roster readers get is the one from before
        self.assertEqual(now['held'], report['held'])
        self.assertIn('held, day 1 of 3', said)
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
        self.assertEqual(sorted(self.bucket.manifest()['documents']), ['seats', 'sessions'])

    def test_the_same_value_on_a_second_run_of_the_same_day_does_not_count_twice(self):
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        puts = len(self.bucket.puts)
        status, report, said = self.publish(1)
        self.assertEqual((status, report['changed']), (1, False))
        self.assertEqual(len(self.bucket.puts), puts)
        self.assertEqual(self.bucket.manifest()['held']['roster']['days'], ['2026-12-31'])

    def test_the_same_value_on_three_different_days_is_published_on_the_third(self):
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
        self.assertIn('seen on 3 days', said)

    def test_another_value_starts_the_count_again(self):
        self.publish(0)
        self.vacate(50)
        self.publish(1)
        self.publish(2)
        self.vacate(51)
        status, report, said = self.publish(3)
        self.assertEqual(status, 1)
        self.assertEqual(report['held']['roster'], {'floor': 'sitting-members', 'value': 492, 'days': ['2027-01-02']})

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


class TheBucketThroughWrangler(unittest.TestCase):
    """What is asked of wrangler, with wrangler itself a function here."""

    def bucket(self, answers):
        calls = []

        def run(argv, stdout=None, stderr=None):
            calls.append(argv)
            code, out, err = answers(argv)
            return subprocess.CompletedProcess(argv, code, out, err)
        return publish.Bucket('a-bucket', run=run), calls

    def test_a_read_asks_for_the_remote_object_and_takes_its_bytes(self):
        bucket, calls = self.bucket(lambda argv: (0, b'{"a":1}', b''))
        self.assertEqual(bucket.get('data/mp/v1/manifest.json'), b'{"a":1}')
        self.assertEqual(calls[0][-6:], ['r2', 'object', 'get', 'a-bucket/data/mp/v1/manifest.json', '--remote', '--pipe'])
        self.assertEqual(calls[0][:3], ['npx', '--yes', 'wrangler@4.151.1'])

    def test_only_wranglers_words_for_a_missing_object_mean_there_is_none(self):
        bucket, _ = self.bucket(lambda argv: (1, b'', b'\x1b[31mX [ERROR] The specified key does not exist.\n'))
        self.assertIsNone(bucket.get('data/mp/v1/manifest.json'))
        for said in (b'Authentication error [code: 10000]', b'fetch failed', b'', b'The specified bucket does not exist.'):
            bucket, _ = self.bucket(lambda argv, said=said: (1, b'', said))
            with self.assertRaises(publish.Stopped):
                bucket.get('data/mp/v1/manifest.json')

    def test_a_write_sends_the_bytes_as_json_to_the_remote_bucket(self):
        sent = {}

        def answer(argv):
            sent['bytes'] = Path(argv[argv.index('--file') + 1]).read_bytes()
            return 0, b'', b''
        bucket, calls = self.bucket(answer)
        bucket.put('data/mp/v1/roster.abc.json', b'{"b":2}\n')
        self.assertEqual(sent['bytes'], b'{"b":2}\n')
        self.assertEqual(calls[0][3:7], ['r2', 'object', 'put', 'a-bucket/data/mp/v1/roster.abc.json'])
        self.assertIn('--remote', calls[0])
        self.assertEqual(calls[0][calls[0].index('--content-type') + 1], 'application/json')

    def test_a_write_wrangler_refuses_stops_the_run(self):
        bucket, _ = self.bucket(lambda argv: (1, b'', b'Authentication error'))
        with self.assertRaises(publish.Stopped):
            bucket.put('data/mp/v1/roster.abc.json', b'{}')

    def test_the_script_names_no_bucket_and_no_environment_of_its_own(self):
        source = (REPO / 'harvest' / 'publish.py').read_text()
        self.assertNotIn('election-atlas', source)
        for word in ('preprod', 'production'):
            self.assertNotIn(word, source)
        with self.assertRaises(SystemExit), mock.patch('sys.stderr', io.StringIO()):
            publish.main(['--documents', 'x'])        # no --bucket: nothing is assumed


if __name__ == '__main__':
    unittest.main()
