#!/usr/bin/env python3
"""backend/d1/preprod_copy.py: what it reads from an answer, what a pin and a state are, and the record.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

No network and no database: answers are files written here. The steps of the deploy job that
ask the questions are run in backend/test_workflows_copy.py.
"""
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import preprod_copy  # noqa: E402

OBJECT = {'kind': 'object', 'name': 'table document', 'detail': 'CREATE TABLE document (path TEXT)'}
MIGRATION = {'kind': 'migration', 'name': '0001_init.sql', 'detail': None}
DOCUMENT = {'kind': 'document', 'name': 'results/ls/1980.json', 'detail': None}


class Answers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.n = 0

    def answer(self, *rows, text=None):
        """A file holding what `wrangler d1 execute --json --command` prints for one SELECT."""
        self.n += 1
        file = self.root / f'answer-{self.n}.json'
        file.write_text(json.dumps([{'results': list(rows), 'success': True, 'meta': {}}]) if text is None else text)
        return file

    def state(self, *extra):
        return preprod_copy.read_state(self.answer(OBJECT, MIGRATION, DOCUMENT, *extra))[0]


class AnAnswerIsReadOrRefused(Answers):
    def test_only_one_successful_statement_with_rows_is_an_answer(self):
        self.assertEqual(preprod_copy.rows(self.answer({'name': 'document'})), [{'name': 'document'}])
        self.assertEqual(preprod_copy.rows(self.answer()), [])
        refused = ['', 'Unauthorized', '{}', '[]', '{"error": {"text": "no such table: document"}}',
                   '[{"results": [], "success": false}]', '[{"success": true}]', '[{"results": {}, "success": true}]',
                   '[{"results": ["document"], "success": true}]', '[{"results": [], "success": "true"}]',
                   '[{"results": [], "success": true}, {"results": [], "success": true}]', 'null', '[null]']
        for text in refused:
            with self.subTest(text):
                with self.assertRaises(preprod_copy.Unreadable):
                    preprod_copy.rows(self.answer(text=text))
        with self.assertRaises(preprod_copy.Unreadable):
            preprod_copy.rows(self.root / 'never-written.json')

    def test_a_row_of_a_kind_that_was_not_asked_for_or_without_a_name_is_refused(self):
        for row in ({'kind': 'view', 'name': 'x', 'detail': None}, {'name': 'x'}, {'kind': 'document', 'name': None, 'detail': None},
                    {'kind': 'document', 'name': 7, 'detail': None}):
            with self.subTest(row):
                with self.assertRaises(preprod_copy.Unreadable):
                    preprod_copy.read_state(self.answer(OBJECT, row))

    def test_the_kind_of_a_database_is_read_from_its_tables(self):
        def kind(*names):
            return preprod_copy.kind_of([{'name': name} for name in names])
        self.assertEqual(kind(), 'empty')
        self.assertEqual(kind('_cf_KV', 'sqlite_sequence'), 'empty', 'what Cloudflare and SQLite keep is not the app\'s')
        self.assertEqual(kind('document', 'd1_migrations', 'result'), 'unrecorded')
        self.assertEqual(kind('document', 'd1_migrations', preprod_copy.RECORD), 'recorded')
        # a record beside half a database is not a record of anything: the two questions could not even be asked
        self.assertEqual(kind('document', preprod_copy.RECORD), 'unrecorded')
        self.assertEqual(kind(preprod_copy.RECORD), 'unrecorded')

    def test_the_questions_are_answered_by_sqlite_as_the_script_reads_them(self):
        """The three SELECTs run against a real SQLite database of the commit's schema, and the
        answer is read back: the same lists whatever order the rows come in."""
        import migrations
        con = sqlite3.connect(self.root / 'd1.sqlite')
        migrations.apply_all(con)
        con.execute('CREATE TABLE d1_migrations(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, applied_at TEXT NOT NULL)')
        con.executemany("INSERT INTO d1_migrations (name, applied_at) VALUES (?, 'now')", [(p.name,) for p in migrations.files()])
        con.executescript(preprod_copy.record_sql({key: 'a' for key in preprod_copy.KEYS}))

        def ask(statement):
            cursor = con.execute(statement)
            return [dict(zip([column[0] for column in cursor.description], row)) for row in cursor]
        self.assertEqual(preprod_copy.kind_of(ask(preprod_copy.SQL_TABLES)), 'recorded')
        without = preprod_copy.read_state(self.answer(*ask(preprod_copy.SQL_STATE)))
        with_record = preprod_copy.read_state(self.answer(*reversed(ask(preprod_copy.SQL_STATE_AND_RECORD))))
        self.assertEqual(without[:2], with_record[:2], 'the record is not part of the state it describes')
        self.assertEqual(without[1], [p.name for p in migrations.files()])
        self.assertEqual((without[2], with_record[2]), ({}, {key: 'a' for key in preprod_copy.KEYS}))
        con.close()


class WhatAStateAndAPinAre(Answers):
    def test_the_state_of_a_database_leaves_out_what_is_not_the_apps(self):
        for name in ('table sqlite_sequence', 'index sqlite_autoindex_x_1', 'table _cf_KV', f'table {preprod_copy.RECORD}',
                     f'index sqlite_autoindex_{preprod_copy.RECORD}_1'):
            self.assertEqual(self.state({'kind': 'object', 'name': name, 'detail': 'CREATE TABLE x (id)'}), self.state(), name)
        self.assertEqual(self.state({'kind': 'record', 'name': 'commit', 'detail': 'abc'}), self.state())

    def test_the_state_changes_with_every_table_index_migration_and_document(self):
        for row in ({'kind': 'object', 'name': 'table left_by_hand', 'detail': 'CREATE TABLE left_by_hand (id)'},
                    {'kind': 'object', 'name': 'index by_family', 'detail': 'CREATE INDEX by_family ON document (family)'},
                    {'kind': 'migration', 'name': '0002.sql', 'detail': None}, {'kind': 'document', 'name': 'results/ls/1984.json', 'detail': None}):
            self.assertNotEqual(self.state(row), self.state(), row['name'])
        changed = preprod_copy.read_state(self.answer({**OBJECT, 'detail': 'CREATE TABLE document (path TEXT, family TEXT)'}, MIGRATION, DOCUMENT))[0]
        self.assertNotEqual(changed, self.state(), 'the SQL of a table is part of the state')
        self.assertEqual(preprod_copy.read_state(self.answer(DOCUMENT, MIGRATION, OBJECT))[0], self.state(), 'the order of the rows is not')

    def checkout(self):
        root = self.root / 'checkout'
        for rel in ('backend/atlas-source.json', 'backend/migrations', '.github/workflows/deploy.yml', 'backend/d1/ingest.py',
                    'countries/IN/sources.json', 'preprod/contact-columns.json'):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            if (REPO / rel).is_dir():
                shutil.copytree(REPO / rel, root / rel)
            else:
                shutil.copy(REPO / rel, root / rel)
        return root

    def test_a_pin_changes_with_what_it_names_and_with_nothing_else(self):
        root = self.checkout()
        before = preprod_copy.pins(root)
        self.assertEqual(sorted(before), sorted(preprod_copy.PINS))

        def moved():
            return {key for key, value in preprod_copy.pins(root).items() if value != before[key]}
        pin = root / 'backend' / 'atlas-source.json'
        source = json.loads(pin.read_text())
        pin.write_text(json.dumps({**source, 'note': 'reworded'}))
        self.assertEqual(moved(), set(), 'the words beside the pin are not the pin')
        pin.write_text(json.dumps({**source, 'commit': '0' * 40}))
        self.assertEqual(moved(), {'data_pin'})
        pin.write_text(json.dumps(source))
        overlay = root / 'countries' / 'IN' / 'inputs' / 'results' / 'ls' / '1980.json'
        overlay.parent.mkdir(parents=True)
        overlay.write_text('{}')
        self.assertEqual(moved(), {'data_pin'}, 'a file laid over the pinned data is data')
        overlay.unlink()
        (root / 'backend' / 'migrations' / '0001_init.sql').write_text('-- edited\n')
        self.assertEqual(moved(), {'migrations_pin'})
        shutil.copy(REPO / 'backend' / 'migrations' / '0001_init.sql', root / 'backend' / 'migrations' / '0001_init.sql')
        (root / 'backend' / 'migrations' / '0099_new.sql').write_text('SELECT 1;\n')
        self.assertEqual(moved(), {'migrations_pin'})
        (root / 'backend' / 'migrations' / '0099_new.sql').unlink()
        for rel in ('.github/workflows/deploy.yml', 'backend/d1/ingest.py', 'countries/IN/sources.json', 'preprod/contact-columns.json'):
            kept = (root / rel).read_bytes()
            (root / rel).write_bytes(kept + b'\n')
            self.assertEqual(moved(), {'recipe_pin'}, rel)
            (root / rel).write_bytes(kept)
        (root / 'preprod' / 'after-seed.sql').write_text('SELECT 1;\n')
        self.assertEqual(moved(), {'recipe_pin'}, 'the SQL the tool runs after a copy, when there is one')

    def test_every_file_of_the_recipe_but_the_tools_optional_one_exists(self):
        for rel in preprod_copy.RECIPE:
            if rel != 'preprod/after-seed.sql':
                self.assertTrue((REPO / rel).is_file(), rel)
        for pattern in preprod_copy.RECIPE_GLOBS:
            self.assertTrue(any(REPO.glob(pattern)), pattern)


class TheRecord(Answers):
    def test_only_digests_a_commit_and_a_time_can_be_written(self):
        good = {key: 'a1' * 20 for key in preprod_copy.KEYS}
        sql = preprod_copy.record_sql({**good, 'recorded_at': '2026-12-30T10:00:00Z'})
        self.assertEqual(sql.count(';'), 3, 'three statements: the table if it is not there, the old rows out, the new rows in')
        for bad in ("x'); DROP TABLE document; --", '', 'a b', 'a' * 81, "a'b", 'a;b', 'a\nb'):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    preprod_copy.record_sql({**good, 'commit': bad})

    def test_the_sql_replaces_the_record_and_touches_no_other_table(self):
        con = sqlite3.connect(':memory:')
        con.execute('CREATE TABLE document (path TEXT PRIMARY KEY)')
        con.execute("INSERT INTO document VALUES ('results/ls/1980.json')")
        for value in ('first', 'second'):
            con.executescript(preprod_copy.record_sql({key: value for key in preprod_copy.KEYS}))
            self.assertEqual(dict(con.execute(f'SELECT key, value FROM {preprod_copy.RECORD}')), {key: value for key in preprod_copy.KEYS})
        self.assertEqual(con.execute('SELECT count(*) FROM document').fetchone(), (1,))
        con.close()

    def test_what_the_database_holds_at_the_end_must_agree_with_what_the_job_decided(self):
        fresh = self.answer(OBJECT, MIGRATION, DOCUMENT)
        now = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
        said, sql = preprod_copy.record('unrecorded', fresh, 'live', 'yes', 'c0ffee', now=now)
        self.assertTrue(said.startswith('written'))
        self.assertIn("('commit', 'c0ffee')", sql)
        self.assertIn("('recorded_at', '2026-12-30T10:00:00Z')", sql)
        held = {**preprod_copy.pins(), 'live_state': 'live', 'twin_state': self.state()}
        kept = [{'kind': 'record', 'name': key, 'detail': value} for key, value in held.items()]
        same = self.answer(OBJECT, MIGRATION, DOCUMENT, *kept)
        self.assertEqual(preprod_copy.record('recorded', same, 'live', 'no', 'c0ffee'), ('unchanged: the pre-prod database is as its record says', None))
        with self.assertRaisesRegex(ValueError, 'empty at the end'):
            preprod_copy.record('empty', fresh, 'live', 'yes', 'c0ffee')
        for copy, words in (('yes', "still in the pre-prod database after this run's copy"), ('migrate', 'made no copy of the live database')):
            with self.assertRaisesRegex(ValueError, words):
                preprod_copy.record('recorded', same, 'live', copy, 'c0ffee')
        with self.assertRaisesRegex(ValueError, r'no longer what its record says \(live_state\)'):
            preprod_copy.record('recorded', same, 'another', 'no', 'c0ffee')
        grown = self.answer(OBJECT, MIGRATION, DOCUMENT, {**DOCUMENT, 'name': 'results/ls/1984.json'}, *kept)
        with self.assertRaisesRegex(ValueError, r'no longer what its record says \(twin_state\)'):
            preprod_copy.record('recorded', grown, 'live', 'no', 'c0ffee')
        for kind in ('unrecorded', 'recorded'):
            with self.subTest(gone=kind), self.assertRaisesRegex(ValueError, 'the record it found .* is gone'):
                preprod_copy.record(kind, fresh, 'live', 'no', 'c0ffee')


class TheRowsARunPlans(Answers):
    def test_the_estimate_is_the_one_line_ingest_prints_and_anything_else_is_refused(self):
        plan = self.root / 'plan.txt'
        plan.write_text('document                   3\nestimated rows written (rows x (1 + secondary indexes)): 120532\n')
        self.assertEqual(preprod_copy.estimate_in(plan), 120532)
        for text in ('', 'estimated rows written: many\n', 'estimated rows written (a): 1\nestimated rows written (b): 2\n'):
            plan.write_text(text)
            with self.assertRaises(preprod_copy.Unreadable):
                preprod_copy.estimate_in(plan)


if __name__ == '__main__':
    unittest.main()
