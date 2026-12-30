"""The national record's way into D1 and back out: ingest_national.py, export_national.py,
the shape gate (harvest/national_record.py), the R2 store's logic (backend/national_store.py)
and the shared harvest command (harvest/national.py).

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

The record these tests feed in is real: countries/GB/tests/fixtures/ holds the
United Kingdom's 2024 record cut to seven constituencies (marked `excerpt`, and
named by the fixtures' own manifest), and the code under test names no country.
Each test puts that record through one piece of logic in a database built from
the migrations in a scratch directory. None of them touches D1 or R2, runs
wrangler, or fetches a file, and none shows that the whole election imports:
backend/d1/national_proof.py puts a record through the whole local chain, and the
workflows' steps against the real D1 and R2 are proved only by running them.

The negative tests plant one wrong thing in a copy of the record, the database or
the bucket and require a refusal.
"""
import copy
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from collections import OrderedDict
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'backend'))
sys.path.insert(0, str(REPO / 'tools'))
import countries  # noqa: E402
import export  # noqa: E402
import export_national  # noqa: E402
import ingest_national  # noqa: E402
import migrations  # noqa: E402
import national_store  # noqa: E402
import check_provenance  # noqa: E402
from harvest import national as harvest_command  # noqa: E402
from harvest import national_record as national  # noqa: E402

FIXTURES = REPO / 'countries' / 'GB' / 'tests' / 'fixtures'
MANIFEST = FIXTURES / 'manifest.json'
ENTRY = national.load_manifest(MANIFEST)['records'][0]
RAW = (FIXTURES / 'bucket' / ENTRY['key']).read_bytes()
RECORD = json.loads(RAW, object_pairs_hook=OrderedDict)


def changed(edit):
    """A copy of the record with one thing changed by `edit(record)`."""
    rec = copy.deepcopy(RECORD)
    edit(rec)
    return rec


def sql_of(record):
    return ingest_national.to_sql(ingest_national.rows_of(record))


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / 'd1.sqlite'

    def tearDown(self):
        self.tmp.cleanup()

    def database(self, record=RECORD, before=None):
        """A local D1 from the migrations, with `record` imported."""
        con = sqlite3.connect(self.db)
        migrations.apply_all(con, migrations.files(before) if before else None)
        if record is not None:
            sql, _counts = sql_of(record)
            (self.dir / 'national.sql').write_text(sql, encoding='utf-8')
            migrations.load(con, self.dir / 'national.sql')
        return con


class RoundTrip(Scratch):
    def test_the_record_comes_back_out_of_d1_byte_for_byte(self):
        self.database().close()
        files = export_national.export(self.db)
        self.assertEqual(list(files), ['national/GB/commons/2024.json'])
        self.assertEqual(files['national/GB/commons/2024.json'], RAW)
        self.assertEqual(export_national.unnamed(files, [ENTRY]), [])

    def test_the_rows_are_the_record_s_and_every_foreign_key_holds(self):
        con = self.database()
        self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(), [])
        count = lambda t: con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]  # noqa: E731
        self.assertEqual(count('contest'), 7)
        self.assertEqual(count('seat'), 7)
        self.assertEqual(count('seat_holding'), 7)
        self.assertEqual(count('candidacy'), sum(len(c['candidacies']) for c in RECORD['contests']))
        self.assertEqual(con.execute("SELECT id, kind, region_code, system, national FROM house").fetchall(),
                         [('GB:commons', 'lower', 'GB', 'fptp', 1)])
        self.assertEqual(con.execute('SELECT election_year, held_from, held_to, status, provenance FROM term').fetchall(),
                         [(2024, '2024-07-04', '2024-07-04', 'certified', 'published')])
        self.assertEqual(con.execute('SELECT check_name, outcome FROM cross_check ORDER BY check_name').fetchall(),
                         [('seat-winners', 'match'), ('seats-by-party', 'match')])
        # every id and code carries the country, so none can meet a row of another
        self.assertEqual(con.execute("SELECT count(*) FROM party WHERE code NOT LIKE 'GB:%' OR country IS NOT 'GB'").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT count(*) FROM region WHERE country IS NOT 'GB'").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT member, party_code FROM seat_holding sh JOIN seat s ON s.id = sh.seat_id "
                                     "WHERE s.name = 'Chorley'").fetchall(), [('Lindsay Hoyle', 'GB:Spk')])
        con.close()

    def test_the_document_row_is_written_after_every_fact(self):
        sql, _counts = sql_of(RECORD)
        order = [line.split()[2 if line.startswith('INSERT INTO') else 4] for line in sql.splitlines()
                 if line.startswith('INSERT')]
        self.assertEqual(order[-2:], ['document', 'document_source'])
        self.assertLess(order.index('candidacy'), order.index('document'))

    def test_the_estimate_counts_a_row_and_each_secondary_index(self):
        _sql, counts = sql_of(RECORD)
        rows = sum(counts.values())
        indexed = sum(counts[t] for t in ('source', 'term', 'seat', 'contest', 'seat_holding'))
        self.assertEqual(ingest_national.estimate_rows_written(counts), rows + indexed)

    def test_a_second_record_of_the_house_reuses_its_shared_rows(self):
        later = changed(lambda r: (r['election'].update(year=2029, held_from='2029-07-05', held_to='2029-07-05'),
                                   [c.update(held_on='2029-07-05') for c in r['contests']],
                                   r.update(path='national/GB/commons/2029.json')))
        self.assertEqual(national.problems(later, allow_excerpt=True), [])
        con = self.database()
        sql, counts = ingest_national.to_sql(ingest_national.rows_of(later))
        (self.dir / 'later.sql').write_text(sql, encoding='utf-8')
        migrations.load(con, self.dir / 'later.sql')
        self.assertEqual(con.execute('SELECT count(*) FROM seat').fetchone()[0], 7)
        self.assertEqual(con.execute('SELECT count(*) FROM term').fetchone()[0], 2)
        self.assertEqual(con.execute('SELECT count(*) FROM contest').fetchone()[0], 14)
        con.close()
        files = export_national.export(self.db)
        self.assertEqual(files['national/GB/commons/2024.json'], RAW)
        self.assertEqual(files['national/GB/commons/2029.json'], national.serialize(later))


class TheImportRefuses(Scratch):
    def ingest(self, raw=RAW, entry=ENTRY, allow=True):
        bucket = self.dir / 'bucket'
        (bucket / entry['key']).parent.mkdir(parents=True, exist_ok=True)
        (bucket / entry['key']).write_bytes(raw)
        manifest = self.dir / 'manifest.json'
        manifest.write_text(json.dumps({'schema': 1, 'records': [entry]}), encoding='utf-8')
        argv = ['--records', str(bucket), '--manifest', str(manifest), '--out', str(self.dir / 'out.sql')]
        with redirect_stdout(io.StringIO()):
            return ingest_national.main(argv + (['--allow-excerpt'] if allow else []))

    def entry_for(self, record):
        raw = national.serialize(record)
        sha = hashlib.sha256(raw).hexdigest()
        return raw, dict(ENTRY, key=national.key_of(sha), sha256=sha, size=len(raw))

    def assertRefused(self, needle, record=None, **kw):
        if record is not None:
            kw['raw'], kw['entry'] = self.entry_for(record)
        with self.assertRaises(SystemExit) as stop:
            self.ingest(**kw)
        self.assertIn(needle, str(stop.exception))
        self.assertFalse((self.dir / 'out.sql').exists(), 'a refused import wrote SQL')

    def test_the_real_excerpt_is_accepted_only_when_asked_for(self):
        self.assertEqual(self.ingest(), 0)
        self.assertIn('INSERT INTO document ', (self.dir / 'out.sql').read_text(encoding='utf-8'))

    def test_an_excerpt_is_not_an_election(self):
        self.assertRefused('the record is an excerpt (a test fixture), not an election', allow=False)

    def test_planted_bytes_the_manifest_does_not_name(self):
        self.assertRefused('is not the manifest\'s', raw=RAW.replace(b'"votes":19764', b'"votes":19765'))

    def test_planted_synthetic_provenance(self):
        self.assertRefused('provenance', record=changed(lambda r: r.update(provenance='synthetic')))

    def test_planted_a_publisher_no_registry_names(self):
        self.assertRefused('publisher', record=changed(lambda r: r['source'].update(publisher='wikipedia')))

    def test_planted_a_source_on_another_host(self):
        self.assertRefused('en.wikipedia.org', record=changed(
            lambda r: r['source'].update(url='https://en.wikipedia.org/wiki/2024_United_Kingdom_general_election')))

    def test_planted_a_source_without_its_sha256(self):
        self.assertRefused('sha256', record=changed(lambda r: r['sources'][1].update(sha256='')))

    def test_planted_another_country_s_publisher(self):
        self.assertRefused('is IN\'s, not GB\'s', record=changed(lambda r: r['sources'][0].update(
            publisher='eci', url='https://www.eci.gov.in/statistical-reports')))

    def test_planted_a_held_cross_check(self):
        self.assertRefused('a held election is not imported',
                           record=changed(lambda r: r['cross_checks'][0].update(outcome='held')))

    def test_planted_no_cross_check_at_all(self):
        self.assertRefused('cross_checks is empty', record=changed(lambda r: r.update(cross_checks=[])))

    def test_planted_a_winner_who_did_not_top_the_poll(self):
        def swap(r):
            c = r['contests'][0]
            c['elected'] = [{'member': c['candidacies'][1]['candidate'], 'party': c['candidacies'][1]['party']}]
        self.assertRefused('is not the one candidate with the most votes', record=changed(swap))

    def test_planted_a_winner_who_did_not_stand(self):
        self.assertRefused('is not one of its candidates',
                           record=changed(lambda r: r['contests'][0]['elected'][0].update(member='A. N. Other')))

    def test_planted_a_party_outside_the_record_s_list(self):
        self.assertRefused('is not in parties',
                           record=changed(lambda r: r['contests'][0]['candidacies'][0].update(party='GB:Nope')))

    def test_planted_a_party_code_without_the_country(self):
        self.assertRefused('is not GB:<code>', record=changed(lambda r: r['parties'][0].update(code='BJP')))

    def test_planted_a_house_of_another_country(self):
        self.assertRefused('is not GB:<body>', record=changed(lambda r: r['house'].update(id='ls')))

    def test_planted_a_licence_that_is_not_the_publisher_s(self):
        self.assertRefused('is not the registered licence of gb-parliament',
                           record=changed(lambda r: r['licence'].update(url='https://creativecommons.org/licenses/by/4.0/')))

    def test_a_system_the_importer_does_not_carry_is_refused_not_guessed(self):
        self.assertRefused('this importer carries only fptp yet', record=changed(lambda r: r['house'].update(system='list-pr')))

    def test_a_key_the_importer_does_not_carry_is_refused_not_dropped(self):
        self.assertRefused('which this importer does not carry', record=changed(lambda r: r.update(allocation=[])))
        self.assertRefused('which this importer does not carry',
                           record=changed(lambda r: r['contests'][0].update(rounds=[])))

    def test_a_record_already_in_d1_is_left_out(self):
        present = self.dir / 'present.txt'
        present.write_text(ENTRY['path'] + '\n', encoding='utf-8')
        bucket = self.dir / 'bucket'
        out = io.StringIO()
        with redirect_stdout(out):
            code = ingest_national.main(['--records', str(bucket), '--manifest', str(MANIFEST), '--out',
                                         str(self.dir / 'out.sql'), '--skip-present', str(present)])
        self.assertEqual(code, 0)
        self.assertIn('left out, already in D1: national/GB/commons/2024.json', out.getvalue())
        self.assertNotIn('INSERT', (self.dir / 'out.sql').read_text(encoding='utf-8'))

    def test_more_rows_than_the_day_allows_writes_no_sql(self):
        bucket = FIXTURES / 'bucket'
        with self.assertRaises(SystemExit) as stop, redirect_stdout(io.StringIO()):
            ingest_national.main(['--records', str(bucket), '--manifest', str(MANIFEST), '--allow-excerpt',
                                  '--out', str(self.dir / 'out.sql'), '--max-rows', '50'])
        self.assertIn('exceeds --max-rows 50', str(stop.exception))
        self.assertFalse((self.dir / 'out.sql').exists())


class D1Refuses(Scratch):
    def test_without_the_country_s_migration_the_import_fails_on_its_foreign_key(self):
        """The import writes no country and no publisher row: before migration 0004
        D1 holds neither for the United Kingdom, and the first insert is refused."""
        con = sqlite3.connect(self.db)
        migrations.apply_all(con, migrations.files('0004'))
        sql, _counts = sql_of(RECORD)
        (self.dir / 'national.sql').write_text(sql, encoding='utf-8')
        with self.assertRaises(sqlite3.IntegrityError):
            migrations.load(con, self.dir / 'national.sql')
        self.assertEqual(con.execute('SELECT count(*) FROM source').fetchone()[0], 0, 'a refused import left rows')
        con.close()

    def test_importing_the_same_record_twice_is_refused_and_changes_nothing(self):
        con = self.database()
        before = con.execute('SELECT count(*) FROM candidacy').fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            migrations.load(con, self.dir / 'national.sql')
        self.assertEqual(con.execute('SELECT count(*) FROM candidacy').fetchone()[0], before)
        con.close()


class TheExportRefuses(Scratch):
    def test_planted_a_vote_changed_in_d1_is_not_the_record_the_manifest_names(self):
        con = self.database()
        con.execute("UPDATE candidacy SET votes = votes + 1 WHERE candidate = 'Alex Baker'")
        con.commit()
        con.close()
        problems = export_national.unnamed(export_national.export(self.db), [ENTRY])
        self.assertEqual(len(problems), 1)
        self.assertIn('is not the manifest\'s', problems[0])

    def test_planted_a_record_in_d1_that_no_manifest_names(self):
        self.database().close()
        self.assertEqual(export_national.unnamed(export_national.export(self.db), []),
                         ['national/GB/commons/2024.json: D1 holds a national record no committed manifest names'])

    def test_main_exits_1_on_either(self):
        self.database().close()
        empty = self.dir / 'empty.json'
        empty.write_text('{"schema": 1, "records": []}', encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(export_national.main(['--db', str(self.db), '--out', str(self.dir / 'x'),
                                                   '--manifest', str(MANIFEST)]), 0)
            self.assertEqual(export_national.main(['--db', str(self.db), '--out', str(self.dir / 'y'),
                                                   '--manifest', str(empty)]), 1)

    def test_india_s_export_leaves_the_national_family_alone(self):
        """backend/d1/export.py writes the atlas's own families; a database that
        holds only a national record gives it nothing to write, and no error."""
        self.database().close()
        self.assertEqual(export.export(self.db), {})


class TheCard(Scratch):
    def site(self):
        page = self.dir / 'site' / 'elections' / 'united-kingdom' / 'index.html'
        page.parent.mkdir(parents=True)
        page.write_text('<!DOCTYPE html>', encoding='utf-8')
        return self.dir / 'site'

    def test_the_card_cites_the_record_s_source_and_licence_and_prints_the_source_s_abbreviations(self):
        self.database().close()
        listed, skipped = countries.derive(self.db, self.site())
        self.assertEqual([c['code'] for c in listed], ['GB'])
        e = listed[0]['election']
        self.assertEqual((e['year'], e['house'], e['unit'], e['total']), (2024, 'House of Commons', 'seats', 7))
        self.assertEqual(e['source'], {
            'publisher': 'UK Parliament (House of Commons Library)',
            'url': 'https://electionresults.parliament.uk/general-elections/6/candidacies.csv',
            'licence': {'name': 'Open Parliament Licence v3.0',
                        'url': 'https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/',
                        'attribution': 'Contains Parliamentary information licensed under the Open Parliament Licence v3.0.'}})
        self.assertEqual([(t['code'], t['abbr'], t['name'], t['seats']) for t in e['top']],
                         [('GB:Lab', 'Lab', 'Labour', 3), ('GB:Spk', 'Spk', 'Speaker', 1)])
        self.assertEqual(e['votesPolled'], sum(k['votes'] for c in RECORD['contests'] for k in c['candidacies']))
        self.assertIsNone(listed[0]['seats'], 'no map geometry: the seats carry no geometry key')

    def test_a_country_with_no_national_record_gets_neither_key(self):
        """India's card is pinned whole in test_countries.py; this is the rule that keeps it unchanged."""
        con = self.database()
        con.execute("DELETE FROM document_source")
        con.execute("DELETE FROM document")
        con.commit()
        con.close()
        listed, _skipped = countries.derive(self.db, self.site())
        self.assertEqual(sorted(listed[0]['election']['source']), ['publisher', 'url'])
        self.assertTrue(all('abbr' not in t for t in listed[0]['election']['top']))


class TheGateOverD1(Scratch):
    def test_the_imported_record_passes_the_gate(self):
        self.database().close()
        self.assertEqual(check_provenance.check_db(self.db), [])

    def test_planted_a_synthetic_header_in_d1_fails_it(self):
        con = self.database()
        head = json.loads(con.execute('SELECT head FROM document').fetchone()[0])
        head['note'] = 'Synthetic placeholder result.'
        con.execute('UPDATE document SET head = ?', (json.dumps(head),))
        con.commit()
        con.close()
        errs = check_provenance.check_db(self.db)
        self.assertTrue(any('national/GB/commons/2024.json' in e and 'metadata says' in e for e in errs), errs)

    def test_planted_a_source_row_on_another_host_fails_it(self):
        con = self.database()
        con.execute("UPDATE source SET url = 'https://en.wikipedia.org/wiki/2024_United_Kingdom_general_election' "
                    "WHERE url LIKE '%majority.csv'")
        con.commit()
        con.close()
        errs = check_provenance.check_db(self.db)
        self.assertTrue(any('is not https on an allowed publisher host' in e for e in errs), errs)

    def test_planted_a_publisher_row_that_differs_from_the_registry_fails_it(self):
        con = self.database()
        con.execute("UPDATE publisher SET licence = 'cc0' WHERE id = 'gb-parliament'")
        con.commit()
        con.close()
        errs = check_provenance.check_db(self.db)
        self.assertTrue(any("publisher 'gb-parliament' licence is 'cc0'" in e for e in errs), errs)


class FakeBucket:
    """What national_store.ensure asks of a bucket, over a dict."""

    def __init__(self, held=None, corrupt=False):
        self.held = dict(held or {})
        self.puts = []
        self.corrupt = corrupt

    def get(self, key):
        return self.held.get(key)

    def put(self, key, path):
        self.puts.append(key)
        raw = Path(path).read_bytes()
        self.held[key] = raw[:-2] + b'\n' if self.corrupt else raw


class TheStore(Scratch):
    def ensure(self, bucket, rebuilt=RAW):
        self.rebuilds = 0

        def rebuild(country, entry, manifest):
            self.rebuilds += 1
            return rebuilt
        return national_store.ensure(bucket, 'GB', ENTRY, MANIFEST, self.dir / 'records', rebuild=rebuild)

    def test_a_record_the_bucket_lacks_is_rebuilt_put_and_read_back(self):
        bucket = FakeBucket()
        self.assertEqual(self.ensure(bucket), 'stored')
        self.assertEqual(bucket.puts, [ENTRY['key']])
        self.assertEqual(bucket.held[ENTRY['key']], RAW)
        self.assertEqual((self.dir / 'records' / ENTRY['key']).read_bytes(), RAW)

    def test_a_record_the_bucket_holds_is_fetched_and_nothing_is_rebuilt_or_put(self):
        bucket = FakeBucket({ENTRY['key']: RAW})
        self.assertEqual(self.ensure(bucket), 'already stored')
        self.assertEqual((bucket.puts, self.rebuilds), ([], 0))
        self.assertEqual((self.dir / 'records' / ENTRY['key']).read_bytes(), RAW)

    def test_planted_other_bytes_under_the_key_stop_the_run_and_are_not_overwritten(self):
        other = RAW.replace(b'"votes":19764', b'"votes":19765')
        bucket = FakeBucket({ENTRY['key']: other})
        with self.assertRaisesRegex(RuntimeError, 'nothing is overwritten'):
            self.ensure(bucket)
        self.assertEqual((bucket.puts, bucket.held[ENTRY['key']]), ([], other))
        self.assertFalse((self.dir / 'records' / ENTRY['key']).exists())

    def test_planted_a_rebuilt_record_that_is_not_the_manifest_s_is_never_put(self):
        bucket = FakeBucket()
        with self.assertRaisesRegex(RuntimeError, 'is not the manifest\'s'):
            self.ensure(bucket, rebuilt=RAW.replace(b'"votes":19764', b'"votes":19765'))
        self.assertEqual(bucket.puts, [])

    def test_a_bucket_that_gives_back_other_bytes_fails_the_run(self):
        bucket = FakeBucket(corrupt=True)
        with self.assertRaisesRegex(RuntimeError, 'is not the record that was put'):
            self.ensure(bucket)
        self.assertFalse((self.dir / 'records' / ENTRY['key']).exists(), 'a record that failed its read-back was left for the import')


class TheHarvestCommand(Scratch):
    """harvest/national.py's --reproduce, with the fetch replaced by fixed bytes and
    the build by a function that returns the excerpt record for them."""
    BODIES = {s['url']: f'the bytes of {s["url"]}'.encode() for s in ENTRY['sources']}

    def run_command(self, entry, bodies=None, build=None, extra=()):
        bodies = bodies or self.BODIES
        manifest = self.dir / 'manifest.json'
        manifest.write_text(json.dumps({'schema': 1, 'records': [entry]}), encoding='utf-8')

        def fetch(url, cache, refresh=False, **kw):
            body = bodies[url]
            return {'url': url, 'bytes': body, 'sha256': hashlib.sha256(body).hexdigest(),
                    'fetched_at': '2027-01-01T00:00:00Z', 'path': None}
        real_fetch, real_validate = harvest_command.fetch, harvest_command.validate
        real_problems = harvest_command.national.problems
        harvest_command.fetch = fetch
        # the gates are tested above; here the record is an excerpt and its sources are stand-ins
        harvest_command.validate = lambda rec, cache: []
        harvest_command.national.problems = lambda rec, allow_excerpt=False: []
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                code = harvest_command.main('GB', 'commons-2024', build or self.build, [
                    '--out', str(self.dir / 'out'), '--cache', str(self.dir / 'cache'), '--manifest', str(manifest),
                    *extra])
        finally:
            harvest_command.fetch, harvest_command.validate = real_fetch, real_validate
            harvest_command.national.problems = real_problems
        return code, out.getvalue()

    def build(self, election, got):
        rec = copy.deepcopy(RECORD)
        blocks = [rec['source']] + rec['sources']
        for block in blocks:
            block.update(sha256=got[block['url']]['sha256'], fetched_at=got[block['url']]['fetched_at'])
        return rec

    def entry(self, fetched_at='2026-12-28T13:21:28Z'):
        """The manifest entry of the record `build` gives for BODIES fetched at `fetched_at`."""
        got = {u: {'sha256': hashlib.sha256(b).hexdigest(), 'fetched_at': fetched_at, 'bytes': b}
               for u, b in self.BODIES.items()}
        rec = self.build(None, got)
        return national.manifest_entry('commons-2024', rec, national.serialize(rec),
                                       {u: len(b) for u, b in self.BODIES.items()})

    def test_the_same_files_reproduce_the_record_with_the_manifest_s_fetch_time(self):
        entry = self.entry()
        code, out = self.run_command(entry, extra=['--reproduce'])
        self.assertEqual(code, 0, out)
        self.assertIn('reproduced: the record is the one the manifest names', out)
        written = (self.dir / 'out' / f'{entry["sha256"]}.json').read_bytes()
        self.assertEqual(hashlib.sha256(written).hexdigest(), entry['sha256'])
        self.assertIn(b'"fetched_at":"2026-12-28T13:21:28Z"', written)

    def test_planted_an_official_file_that_changed_stops_it_before_anything_is_built(self):
        entry = self.entry()
        url = ENTRY['sources'][0]['url']
        built = []
        code, out = self.run_command(entry, bodies=dict(self.BODIES, **{url: b'a corrected file'}),
                                     build=lambda e, g: built.append(1), extra=['--reproduce'])
        self.assertEqual(code, 1)
        self.assertIn('the official files are not the ones the manifest names', out)
        self.assertIn(url, out)
        self.assertEqual(built, [])
        self.assertFalse((self.dir / 'out').exists())

    def test_planted_a_harvester_that_builds_another_record_is_not_reproduced(self):
        entry = self.entry()

        def other(election, got):
            rec = self.build(election, got)
            rec['contests'][0]['candidacies'][0]['votes'] += 1
            return rec
        code, out = self.run_command(entry, build=other, extra=['--reproduce'])
        self.assertEqual(code, 1)
        self.assertIn('the record built now is not the one the manifest names', out)
        self.assertFalse((self.dir / 'out').exists())

    def test_a_held_election_writes_nothing(self):
        def held(election, got):
            raise national.Held('seat-winners: 1 difference(s)')
        code, out = self.run_command(self.entry(), build=held)
        self.assertEqual(code, 1)
        self.assertIn('HELD commons-2024', out)
        self.assertFalse((self.dir / 'out').exists())


class TheShapeGate(unittest.TestCase):
    def test_the_real_excerpt_passes_only_as_an_excerpt(self):
        self.assertEqual(national.problems(RECORD, allow_excerpt=True), [])
        self.assertEqual(national.problems(RECORD), ['the record is an excerpt (a test fixture), not an election'])

    def test_a_record_s_path_is_its_country_house_and_year(self):
        self.assertEqual(national.path_of(RECORD), 'national/GB/commons/2024.json')
        bad = changed(lambda r: r.update(path='results/ls/2024.json'))
        self.assertIn("path is 'results/ls/2024.json', not 'national/GB/commons/2024.json'",
                      national.problems(bad, allow_excerpt=True))

    def test_the_manifest_entry_names_the_record_by_its_own_sha256(self):
        self.assertEqual(national.entry_problems(ENTRY), [])
        self.assertEqual(national.bytes_problems(RAW, ENTRY), [])
        self.assertEqual(national.record_matches_entry(RECORD, ENTRY), [])
        self.assertIn('manifest key', national.entry_problems(dict(ENTRY, key='national-records/other.json'))[0])


if __name__ == '__main__':
    unittest.main()
