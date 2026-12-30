"""The D1 half of the provenance gate, the JSON -> D1 -> JSON round trip, and
migration 0003 over a database that already holds data.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

The fixture is a real excerpt: the first two constituencies of the Election
Commission's published Chhattisgarh 2023 result, with that file's own source block.
Each negative case plants one violation and asserts the gate refuses it.
"""
import contextlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import export  # noqa: E402
import ingest  # noqa: E402
import migration_proof  # noqa: E402
import migrations  # noqa: E402

SOURCE = {
    'publisher': 'eci',
    'url': 'https://www.eci.gov.in/eci-backend/public/all_files/full-statistical-reports/chhattisgarh/2023/Detailed_Results.xlsx',
    'sha256': '0a5e8276d4dad3fa13c7f2a5d9a0354de065122009eb532e69a21f9ee6481746',
    'fetched_at': '2026-11-01T21:19:50Z',
    'table': '10 - Detailed Results',
}
CANDIDATES = {
    '1': {'ac': 'Bharatpur-Sonhat (ST)', 'c': [
        {'n': 'Renuka Singh Saruta', 'p': 'BJP', 'v': 55809}, {'n': 'Gulab Kamro', 'p': 'INC', 'v': 50890},
        {'n': 'Shyam Singh Markam', 'p': 'GGP', 'v': 33863}, {'n': 'NOTA', 'p': 'NOTA', 'v': 2573},
        {'n': 'Shubh Sharan Singh', 'p': 'IND', 'v': 1042}, {'n': 'Shimla Cherwa', 'p': 'IND', 'v': 981}]},
    '2': {'ac': 'Manendragarh', 'c': [
        {'n': 'Shyam Bihari Jaiswal', 'p': 'BJP', 'v': 48503}, {'n': 'Ramesh Singh Vakil', 'p': 'INC', 'v': 36623},
        {'n': 'Shekh Ismail', 'p': 'GGP', 'v': 10411}, {'n': 'NOTA', 'p': 'NOTA', 'v': 1308}]},
}


def head(note):
    return {'schema': 2, 'election': 'ac', 'year': 2023, 'region': 'IN-CT', 'provenance': 'published',
            'source': dict(SOURCE), 'note': note}


def write(root, rel, doc):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def fixture(root):
    write(root, 'regions.json', {'schema': 1, 'regions': [
        {'code': 'IN-CT', 'name': 'Chhattisgarh', 'type': 'state'}]})
    write(root, 'parties.json', {'schema': 1, 'parties': [
        {'code': 'BJP', 'name': 'Bharatiya Janata Party', 'colour': '#E8590C'},
        {'code': 'INC', 'name': 'Indian National Congress', 'colour': '#00A2E8'}]})
    detail = {**head('Published Election Commission of India result: every candidate per AC.'),
              'constituencies': CANDIDATES}
    summary = {**head('Published Election Commission of India result.'),
               'constituencies': {no: ingest.summarize(x['c']) for no, x in CANDIDATES.items()}}
    write(root, 'results/ac/IN-CT/2023-detail.json', detail)
    write(root, 'results/ac/IN-CT/2023.json', summary)


def run_ingest(data, out, registry=None):
    args = [sys.executable, str(HERE / 'ingest.py'), '--data', str(data), '--day', 'all', '--out', str(out),
            '--registry', str(registry or Path(data) / 'no-registry.json'),
            '--inputs', str(Path(data) / 'no-inputs')]
    return subprocess.run(args, capture_output=True, text=True)


def load(db, *sql_files):
    con = sqlite3.connect(db)
    migrations.apply_all(con)
    for f in sql_files:
        migrations.load(con, f)
    return con


class RoundTrip(unittest.TestCase):
    def test_export_reproduces_the_committed_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            data = Path(t) / 'data'
            fixture(data)
            r = run_ingest(data, Path(t) / 'all.sql')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            load(Path(t) / 'd1.sqlite', Path(t) / 'all.sql').close()
            files = export.export(Path(t) / 'd1.sqlite')
            self.assertEqual(sorted(files), ['results/ac/IN-CT/2023-detail.json', 'results/ac/IN-CT/2023.json'])
            self.assertEqual(set(export.compare(files, data).values()), {'bytes'})


class OneNamePerPartyCode(unittest.TestCase):
    def test_a_code_two_parties_used_keeps_its_own_entry(self):
        model = ingest.Model(ingest.Inputs(REPO / 'data'))
        for day in (1, 2):
            model.party('JnP', day)
        self.assertEqual([(r['code'], r['name']) for r in model.rows['party'].values()], [('JnP', 'Janasena Party')])

    def test_a_row_already_there_is_not_updated(self):
        with tempfile.TemporaryDirectory() as t:
            data, sql = Path(t) / 'data', Path(t) / 'all.sql'
            fixture(data)
            r = run_ingest(data, sql)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            named = "SELECT name FROM party WHERE code = 'BJP'"
            with contextlib.closing(load(Path(t) / 'new.sqlite', sql)) as con:
                self.assertEqual(con.execute(named).fetchone(), ('Bharatiya Janata Party',))
            with contextlib.closing(load(Path(t) / 'old.sqlite')) as con:
                con.execute("INSERT INTO party (code, country) VALUES ('BJP', 'IN')")
                migrations.load(con, sql)
                self.assertEqual(con.execute(named).fetchone(), (None,))


class NoControlCharacterInAName(unittest.TestCase):
    """A name the import writes holds no control character: the import stops,
    names the row, and writes nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        fixture(self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, table, column):
        r = run_ingest(self.data, self.root / 'all.sql')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertRegex(r.stderr, rf'{table} .*: {column} .* holds a control character')
        self.assertFalse((self.root / 'all.sql').exists(), 'nothing is written')

    def edit(self, rel, change):
        doc = load_json_text(self.data / rel)
        change(doc)
        write(self.data, rel, doc)

    def test_the_fixture_as_it_is_imports(self):
        r = run_ingest(self.data, self.root / 'all.sql')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_seat_name(self):
        def change(doc):
            doc['constituencies']['1']['ac'] = 'Bharatpur\x02 Sonhat (ST)'
        self.edit('results/ac/IN-CT/2023-detail.json', change)
        self.refused('seat', 'name')

    def test_a_candidate_name(self):
        def change(doc):
            doc['constituencies']['2']['c'][0]['n'] += '\x00'
        self.edit('results/ac/IN-CT/2023-detail.json', change)
        self.refused('candidacy', 'candidate')

    def test_a_party_name_and_a_party_code(self):
        def name(doc):
            doc['parties'][0]['name'] = 'Bharatiya\tJanata Party'
        self.edit('parties.json', name)
        self.refused('party', 'name')
        fixture(self.data)

        def code(doc):
            for seat in doc['constituencies'].values():
                for c in seat['c']:
                    c['p'] = c['p'].replace('INC', 'IN\x1fC')
        self.edit('results/ac/IN-CT/2023-detail.json', code)
        self.edit('results/ac/IN-CT/2023.json', lambda doc: doc.update(
            constituencies={no: ingest.summarize(x['c']) for no, x in
                            load_json_text(self.data / 'results/ac/IN-CT/2023-detail.json')['constituencies'].items()}))
        self.refused('party', 'code')

    def test_a_state_name(self):
        def change(doc):
            doc['regions'][0]['name'] = 'Chhattis\x7fgarh'
        self.edit('regions.json', change)
        self.refused('region', 'name')


class SeatsOfTheMapAnElectionWasHeldOn(unittest.TestCase):
    """An assembly document names the delimitation it was held on: its seats are
    that map's, beside the seats of the same numbers on the map in force."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        fixture(self.data)
        earlier = {'1': {'ac': 'Manendragarh', 'c': [{'n': 'Deepak Kumar Patel', 'p': 'BJP', 'v': 0}]},
                   '2': {'ac': 'Baikunthpur', 'c': [{'n': 'Bhaiyalal Rajwade', 'p': 'BJP', 'v': 45180},
                                                    {'n': 'Vedanti Tiwari', 'p': 'INC', 'v': 44110}]}}
        more = {'year': 2003, 'delimitation': 1976, 'uncontested': {'1': 'Manendragarh'}}
        write(self.data, 'results/ac/IN-CT/2003-detail.json',
              {**head('Every candidate per AC.'), **more, 'constituencies': earlier})
        write(self.data, 'results/ac/IN-CT/2003.json',
              {**head('Winner per AC.'), **more,
               'constituencies': {no: ingest.summarize(x['c']) for no, x in earlier.items()}})
        r = run_ingest(self.data, self.root / 'all.sql')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.con = load(self.root / 'd1.sqlite', self.root / 'all.sql')

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_one_seat_number_is_two_seats_on_two_maps(self):
        seats = self.con.execute(
            "SELECT number, delimitation, name FROM seat WHERE region_code = 'IN-CT' ORDER BY delimitation, number").fetchall()
        self.assertEqual(seats, [('1', 1976, 'Manendragarh'), ('2', 1976, 'Baikunthpur'),
                                 ('1', 2008, 'Bharatpur-Sonhat (ST)'), ('2', 2008, 'Manendragarh')])

    def test_each_election_is_contested_on_its_own_maps_seats(self):
        held = self.con.execute(
            """SELECT t.election_year, s.number, s.delimitation FROM contest c JOIN term t ON t.id = c.term_id
               JOIN seat s ON s.id = c.seat_id ORDER BY t.election_year, s.number""").fetchall()
        self.assertEqual(held, [(2003, '1', 1976), (2003, '2', 1976), (2023, '1', 2008), (2023, '2', 2008)])

    def test_a_seat_returned_with_no_poll_is_marked_so(self):
        marked = self.con.execute(
            """SELECT t.election_year, s.number FROM contest c JOIN term t ON t.id = c.term_id
               JOIN seat s ON s.id = c.seat_id WHERE c.uncontested = 1""").fetchall()
        self.assertEqual(marked, [(2003, '1')])

    def test_the_documents_come_back_byte_for_byte_with_their_map_named(self):
        files = export.export(self.root / 'd1.sqlite')
        self.assertEqual(set(export.compare(files, self.data).values()), {'bytes'})
        doc = json.loads(files['results/ac/IN-CT/2003-detail.json'])
        self.assertEqual((doc['delimitation'], doc['uncontested']), (1976, {'1': 'Manendragarh'}))
        self.assertNotIn('delimitation', json.loads(files['results/ac/IN-CT/2023-detail.json']))


LS_1980_SOURCE = {
    'publisher': 'eci',
    'url': 'https://old.eci.gov.in/files/file/4117-general-election-1980-vol-i-ii/?do=download&r=9752&confirm=1&t=1',
    'sha256': 'c739cb72c63c645b1a3e00b1c1ba125cc7dff2e897f5474a865da705b59f0f76',
    'fetched_at': '2026-11-02T09:57:47Z',
    'file': 'eci_pdfs/general-election-1980-vol-i-ii_part1.pdf',
}
# Jammu and Kashmir in the rebuilt 1980 state file (two of its parties): Srinagar
# was returned unopposed.
LS_1980_JK = {'seats': 6, 'electors': None, 'parties': [
    {'code': 'JKN', 'seats': 3, 'votes': 493143}, {'code': 'IND', 'seats': 1, 'votes': 284459}],
    'unopposed': [{'no': 2, 'constituency': 'SRINAGAR', 'party': 'JKN', 'report_page': 159}]}


def ls_1980(regions):
    return {'schema': 2, 'provenance': 'published', 'election': 'ls', 'year': 1980,
            'note': 'Published result.', 'source': dict(LS_1980_SOURCE), 'regions': regions}


class InputsOverlayAndExtras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        fixture(self.data)
        regions = load_json_text(self.data / 'regions.json')
        regions['regions'].append({'code': 'IN-JK', 'name': 'Jammu and Kashmir', 'type': 'ut'})
        write(self.data, 'regions.json', regions)

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, *extra):
        args = [sys.executable, str(HERE / 'ingest.py'), '--data', str(self.data), '--day', 'all',
                '--out', str(self.root / 'all.sql'), '--registry', str(self.root / 'none.json'),
                '--inputs', str(self.root / 'inputs'), *extra]
        return subprocess.run(args, capture_output=True, text=True)

    def test_an_input_replaces_the_pinned_file_and_its_region_extras_round_trip(self):
        # pinned: no unopposed list; the committed input carries one
        write(self.data, 'results/ls/1980.json', ls_1980({'IN-JK': {k: v for k, v in LS_1980_JK.items() if k != 'unopposed'}}))
        write(self.root / 'inputs', 'results/ls/1980.json', ls_1980({'IN-JK': LS_1980_JK}))
        r = self.ingest()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('results/ls/1980.json', r.stdout)
        load(self.root / 'd1.sqlite', self.root / 'all.sql').close()
        files = export.export(self.root / 'd1.sqlite')
        verdicts = export.compare(files, self.data, self.root / 'inputs')
        self.assertEqual(verdicts['results/ls/1980.json'], 'bytes')
        self.assertEqual(json.loads(files['results/ls/1980.json'])['regions']['IN-JK']['unopposed'],
                         LS_1980_JK['unopposed'])

    def test_years_select_documents_and_max_rows_refuses_an_overrun(self):
        write(self.data, 'results/ls/1980.json', ls_1980({'IN-JK': LS_1980_JK}))
        r = self.ingest('--years', '1980')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        sql = (self.root / 'all.sql').read_text()
        self.assertIn("'results/ls/1980.json'", sql)
        self.assertNotIn("'results/ac/IN-CT/2023.json'", sql)
        (self.root / 'all.sql').unlink()
        r = self.ingest('--max-rows', '10')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('exceeds --max-rows 10', r.stdout + r.stderr)
        self.assertFalse((self.root / 'all.sql').exists(), 'SQL was written for a refused import')

    def test_documents_already_in_d1_are_left_out(self):
        present = self.root / 'present.txt'
        present.write_text('results/ac/IN-CT/2023-detail.json\nresults/ac/IN-CT/2023.json\n')
        r = self.ingest('--skip-present', str(present))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('INSERT INTO document', (self.root / 'all.sql').read_text())


def load_json_text(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


class IngestRefuses(unittest.TestCase):
    def assertRefused(self, mutate, needle):
        with tempfile.TemporaryDirectory() as t:
            data = Path(t) / 'data'
            fixture(data)
            p = data / 'results/ac/IN-CT/2023-detail.json'
            doc = json.loads(p.read_text())
            mutate(doc)
            p.write_text(json.dumps(doc))
            r = run_ingest(data, Path(t) / 'all.sql')
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn(needle, r.stdout + r.stderr)
            self.assertFalse((Path(t) / 'all.sql').exists(), 'SQL was written for a refused import')

    def test_synthetic_provenance(self):
        self.assertRefused(lambda d: d.update(provenance='synthetic'), "provenance is 'synthetic'")

    def test_dummy_note(self):
        self.assertRefused(lambda d: d.update(note='Dummy result for the atlas'), "forbidden word 'Dummy'")

    def test_publisher_off_the_allow_list(self):
        self.assertRefused(lambda d: d['source'].update(publisher='wikipedia'), 'not on the allow-list')

    def test_missing_sha256(self):
        self.assertRefused(lambda d: d['source'].pop('sha256'), 'sha256 is missing')


class SchemaRefuses(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = load(Path(self.tmp.name) / 'd1.sqlite')
        self.con.execute("INSERT INTO source (id, publisher, url, sha256, fetched_at) "
                         "VALUES (1, 'eci', 'https://www.eci.gov.in/x.xlsx', ?, '2026-11-01')", ('0' * 64,))
        self.con.execute("INSERT INTO region (code, country, name, kind) VALUES ('IN', 'IN', 'India', 'nation')")
        self.con.execute("INSERT INTO house (id, kind, region_code, name, system, national) "
                         "VALUES ('ls', 'ls', 'IN', 'Lok Sabha', 'fptp', 1)")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def assertRejected(self, sql, params=()):
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute(sql, params)

    def test_synthetic_row(self):
        self.assertRejected("INSERT INTO term (id, house_id, election_year, provenance, source_id) "
                            "VALUES (1, 'ls', 2024, 'synthetic', 1)")

    def test_dummy_row(self):
        self.assertRejected("INSERT INTO term (id, house_id, election_year, provenance, source_id) "
                            "VALUES (1, 'ls', 2024, 'dummy', 1)")

    def test_row_without_source(self):
        self.assertRejected("INSERT INTO term (id, house_id, election_year) VALUES (1, 'ls', 2024)")

    def test_row_naming_a_missing_source(self):
        self.assertRejected("INSERT INTO term (id, house_id, election_year, source_id) VALUES (1, 'ls', 2024, 99)")

    SOURCE = 'INSERT INTO source (id, publisher, url, sha256, fetched_at) VALUES '

    def test_publisher_off_the_allow_list(self):
        self.assertRejected(self.SOURCE + "(2, 'wikipedia', 'https://en.wikipedia.org/x', ?, 'd')", ('0' * 64,))

    def test_source_without_a_hash(self):
        self.assertRejected(self.SOURCE + "(2, 'eci', 'https://www.eci.gov.in/y', 'abc', 'd')")

    def test_plain_http_source(self):
        self.assertRejected(self.SOURCE + "(2, 'eci', 'http://www.eci.gov.in/y', ?, 'd')", ('0' * 64,))

    def test_a_region_of_no_country(self):
        self.assertRejected("INSERT INTO region (code, country, name, kind) VALUES ('ZZ-A', 'ZZ', 'Nowhere', "
                            "'state')")

    def test_a_house_with_an_electoral_system_off_the_list(self):
        self.assertRejected("INSERT INTO house (id, kind, region_code, name, system, national) "
                            "VALUES ('IN:x', 'lower', 'IN', 'House', 'sortition', 0)")

    def test_an_uncertified_status_off_the_list(self):
        self.assertRejected("INSERT INTO term (id, house_id, election_year, source_id, status) "
                            "VALUES (1, 'ls', 2024, 1, 'projected')")

    def test_a_synthetic_allocation(self):
        self.con.execute("INSERT INTO term (id, house_id, election_year, source_id) VALUES (1, 'ls', 2024, 1)")
        self.con.execute("INSERT INTO seat (id, house_id, region_code, number, delimitation) VALUES (1, 'ls', 'IN', '1', 2008)")
        self.con.execute("INSERT INTO contest (id, term_id, seat_id, position, source_id) VALUES (1, 1, 1, 0, 1)")
        self.con.execute("INSERT INTO party (code, country) VALUES ('BJP', 'IN')")
        self.assertRejected("INSERT INTO allocation (contest_id, party_code, seats, provenance, source_id) "
                            "VALUES (1, 'BJP', 1, 'synthetic', 1)")


class Migration0003(unittest.TestCase):
    """0003 over a database that holds the import as D1 held it before the migration
    (migration_proof.py, which CI runs over the whole pinned import)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        fixture(self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def prove(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            failures = migration_proof.prove(self.data, self.root / 'proof', **kw)
        return failures, out.getvalue()

    def test_the_export_is_byte_identical_and_no_row_or_id_changes(self):
        failures, said = self.prove()
        self.assertEqual(failures, [], said)
        self.assertIn('export before and after: 2 of 2 files byte-identical', said)
        self.assertIn('foreign_key_check empty; integrity_check ok', said)
        self.assertIn('provenance gate: 0 violation(s)', said)
        before = sqlite3.connect(self.root / 'proof' / 'before.sqlite')
        after = sqlite3.connect(self.root / 'proof' / 'after.sqlite')
        self.assertNotIn('country', migration_proof.tables(before))
        for table in ('term', 'seat', 'contest', 'seat_holding', 'source'):
            ids = f'SELECT id FROM {table} ORDER BY id'
            self.assertEqual(before.execute(ids).fetchall(), after.execute(ids).fetchall(), table)
        self.assertEqual(after.execute('SELECT code, country, kind FROM region ORDER BY code').fetchall(),
                         [('IN-CT', 'IN', 'state')])
        self.assertEqual(after.execute('SELECT id, name, system, national FROM house').fetchall(),
                         [('vs:IN-CT', 'Vidhan Sabha', 'fptp', 0)])
        self.assertEqual(after.execute('SELECT DISTINCT country FROM party').fetchall(), [('IN',)])
        self.assertEqual(after.execute('SELECT DISTINCT status, held_from FROM term').fetchall(), [('certified', None)])
        self.assertEqual(after.execute('SELECT DISTINCT magnitude, tier FROM seat').fetchall(), [(1, 'district')])
        # the two indexes that serve the rebuild of `source` are gone again
        self.assertEqual(after.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_0003'").fetchall(), [])
        before.close()
        after.close()

    def test_the_migrated_database_is_the_one_a_fresh_import_builds(self):
        r = run_ingest(self.data, self.root / 'all.sql')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        load(self.root / 'fresh.sqlite', self.root / 'all.sql').close()
        failures, said = self.prove(fresh=self.root / 'fresh.sqlite')
        self.assertEqual(failures, [], said)
        self.assertIn('same schema, rows and country list', said)

    def test_a_later_migration_that_adds_a_country_is_part_of_the_proof(self):
        later = self.root / 'migrations'
        shutil.copytree(migrations.DIR, later)
        (later / '9999_later.sql').write_text(
            "INSERT INTO country (code, name, slug) VALUES ('ZZ', 'Later', 'later');\n"
            'ALTER TABLE term ADD COLUMN later TEXT;\n', encoding='utf-8')
        r = run_ingest(self.data, self.root / 'all.sql')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with mock.patch.object(migrations, 'DIR', later):
            load(self.root / 'fresh.sqlite', self.root / 'all.sql').close()
            failures, said = self.prove(fresh=self.root / 'fresh.sqlite')
        self.assertEqual(failures, [], said)
        self.assertIn('9999_later.sql applied, each in one transaction', said)

    def test_a_rebuild_that_loses_a_row_others_name_is_rolled_back(self):
        # the engine, not a later check, refuses it: one region left out of the
        # copy back, while a house and its seats still name it
        sql = (migrations.DIR / migration_proof.MIGRATION).read_text(encoding='utf-8')
        kept = "SELECT code, 'IN', name, kind FROM region_before_0003"
        self.assertEqual(sql.count(kept + ';'), 1)
        bad = self.root / 'lossy.sql'
        bad.write_text(sql.replace(kept + ';', kept + " WHERE code <> 'IN-CT';"), encoding='utf-8')
        failures, _said = self.prove(migration=bad)
        self.assertEqual(len(failures), 1, failures)
        self.assertIn('FOREIGN KEY constraint failed', failures[0])
        con = sqlite3.connect(self.root / 'proof' / 'after.sqlite')
        self.assertEqual(migration_proof.schema(con),
                         migration_proof.schema(sqlite3.connect(self.root / 'proof' / 'before.sqlite')))
        self.assertEqual(con.execute('SELECT count(*) FROM region').fetchone(), (1,))
        con.close()

    def test_statement_by_statement_the_migration_fails_on_a_database_with_data(self):
        # why every local copy of D1 goes through migrations.apply: outside one
        # transaction the deferral ends with each statement
        self.prove()
        con = sqlite3.connect(self.root / 'proof' / 'before.sqlite')
        con.execute('PRAGMA foreign_keys = ON')
        with self.assertRaises(sqlite3.IntegrityError):
            con.executescript((migrations.DIR / migration_proof.MIGRATION).read_text(encoding='utf-8'))
        con.close()


class CheckerOverD1(unittest.TestCase):
    """check_provenance.py --db must fail on a database whose schema lost its CHECKs."""

    def run_checker(self, db, data):
        return subprocess.run([sys.executable, str(REPO / 'tools' / 'check_provenance.py'), str(data), '--db', str(db)],
                              capture_output=True, text=True)

    def test_clean_database_passes(self):
        with tempfile.TemporaryDirectory() as t:
            data = Path(t) / 'data'
            fixture(data)
            self.assertEqual(run_ingest(data, Path(t) / 'all.sql').returncode, 0)
            load(Path(t) / 'd1.sqlite', Path(t) / 'all.sql').close()
            r = self.run_checker(Path(t) / 'd1.sqlite', data)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_drifted_schema_with_a_synthetic_row_fails(self):
        with tempfile.TemporaryDirectory() as t:
            data = Path(t) / 'data'
            fixture(data)
            self.assertEqual(run_ingest(data, Path(t) / 'all.sql').returncode, 0)
            con = load(Path(t) / 'd1.sqlite', Path(t) / 'all.sql')
            # the drift: term rebuilt without its CHECK, then a synthetic row
            con.executescript('''PRAGMA foreign_keys = OFF;
                CREATE TABLE term2 AS SELECT * FROM term; DROP TABLE term; ALTER TABLE term2 RENAME TO term;
                INSERT INTO term (id, house_id, election_year, provenance, source_id)
                VALUES (7, 'ls', 2014, 'synthetic', NULL);''')
            con.commit()
            con.close()
            r = self.run_checker(Path(t) / 'd1.sqlite', data)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn('not provenance = published', r.stdout)
            self.assertIn('have no source_id', r.stdout)

    def planted(self, sql):
        """The checker's result over a clean import plus `sql`, foreign keys off."""
        with tempfile.TemporaryDirectory() as t:
            data = Path(t) / 'data'
            fixture(data)
            self.assertEqual(run_ingest(data, Path(t) / 'all.sql').returncode, 0)
            con = load(Path(t) / 'd1.sqlite', Path(t) / 'all.sql')
            con.executescript('PRAGMA foreign_keys = OFF;' + sql)
            con.close()
            return self.run_checker(Path(t) / 'd1.sqlite', data)

    def test_a_drifted_allocation_or_round_that_is_not_published_or_has_no_source_fails(self):
        rows = {
            'allocation': '(contest_id, party_code, seats, provenance, source_id) '
                          "SELECT id, 'BJP', 1, 'synthetic', NULL FROM contest LIMIT 1",
            'contest_round': '(contest_id, round, kind, provenance, source_id) '
                             "SELECT id, 2, 'runoff', 'synthetic', NULL FROM contest LIMIT 1",
        }
        for table, row in rows.items():
            with self.subTest(table):
                r = self.planted(f'CREATE TABLE drifted AS SELECT * FROM {table}; DROP TABLE {table}; '
                                 f'ALTER TABLE drifted RENAME TO {table}; INSERT INTO {table} {row};')
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f'1 row(s) of {table} are not provenance = published', r.stdout)
                self.assertIn(f'1 row(s) of {table} have no source_id', r.stdout)

    def test_a_row_naming_a_source_that_does_not_exist_fails(self):
        planted = {
            ('allocation', 'source_id'): 'INSERT INTO allocation (contest_id, party_code, seats, source_id) '
                                         "SELECT id, 'BJP', 1, 99 FROM contest LIMIT 1",
            ('contest_round', 'source_id'): 'INSERT INTO contest_round (contest_id, round, kind, source_id) '
                                            "SELECT id, 2, 'runoff', 99 FROM contest LIMIT 1",
            ('list_member', 'source_id'): 'INSERT INTO list_member (list_code, member_code, term_id, position, source_id) '
                                          "SELECT 'BJP', 'INC', id, 0, 99 FROM term LIMIT 1",
            ('party_link', 'source_id'): 'INSERT INTO party_link (party_code, line_id, relation, source_id) '
                                         "VALUES ('BJP', 'IN:bjp', 'same', 99)",
            ('cross_check', 'primary_id'): 'INSERT INTO cross_check (term_id, check_name, primary_id, second_id, outcome) '
                                           "SELECT t.id, 'candidates', 99, s.id, 'match' FROM term t, source s LIMIT 1",
            ('cross_check', 'second_id'): 'INSERT INTO cross_check (term_id, check_name, primary_id, second_id, outcome) '
                                          "SELECT t.id, 'candidates', s.id, 99, 'match' FROM term t, source s LIMIT 1",
            ('source', 'supersedes'): 'UPDATE source SET supersedes = 99',
        }
        for (table, column), sql in planted.items():
            with self.subTest(f'{table}.{column}'):
                r = self.planted(sql + ';')
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f'FAIL D1: 1 row(s) of {table} name a source that does not exist ({column})', r.stdout)
                self.assertIn('provenance gate: 1 violation(s)', r.stdout)


if __name__ == '__main__':
    unittest.main()
