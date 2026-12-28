#!/usr/bin/env python3
"""Tests for backend/d1/pending_migrations.py: which migration files a database has not had.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

The answer decides whether a `production` run of "Import into D1" must pass the
release gate, so it is never "none" by accident: every input it cannot read is
an error, with nothing printed.
"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pending_migrations  # noqa: E402

FILES = ['0001_init.sql', '0002_region_tally_extra.sql', '0003_countries.sql']


def answer(names, success=True):
    """What `wrangler d1 execute --json` writes for one SELECT of `name`."""
    return json.dumps([{'results': [{'name': n} for n in names], 'success': success, 'meta': {'rows_read': len(names)}}])


class Pending(unittest.TestCase):
    def run_main(self, applied_text, files=FILES, make_dir=True):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'migrations'
            if make_dir:
                directory.mkdir()
                for name in files:
                    (directory / name).write_text('-- a migration\n', encoding='utf-8')
            applied = Path(tmp) / 'applied.json'
            if applied_text is not None:
                applied.write_text(applied_text, encoding='utf-8')
            out, err = io.StringIO(), io.StringIO()
            code = pending_migrations.main(['--applied', str(applied), '--dir', str(directory)], out=out, err=err)
            return code, out.getvalue(), err.getvalue()

    def test_a_database_that_has_every_file_has_none_pending(self):
        self.assertEqual(self.run_main(answer(FILES))[:2], (0, ''))

    def test_the_files_the_database_does_not_list_are_pending_in_the_order_they_apply(self):
        code, out, _ = self.run_main(answer(FILES[:1]), files=['0003_countries.sql', '0001_init.sql', '0002_region_tally_extra.sql'])
        self.assertEqual((code, out.splitlines()), (0, FILES[1:]))

    def test_a_database_with_an_empty_migrations_table_has_every_file_pending(self):
        code, out, _ = self.run_main(answer([]))
        self.assertEqual((code, out.splitlines()), (0, FILES))

    def test_a_name_the_database_lists_and_the_directory_does_not_hold_is_not_pending(self):
        self.assertEqual(self.run_main(answer(FILES + ['0004_from_a_newer_commit.sql']))[:2], (0, ''))

    def test_only_sql_files_are_migrations(self):
        code, out, _ = self.run_main(answer(FILES), files=FILES + ['README.md', '0004_draft.sql.bak'])
        self.assertEqual((code, out), (0, ''))

    def test_an_answer_it_cannot_read_is_an_error_and_never_none_pending(self):
        unreadable = {
            'no file': None,
            'empty': '',
            'not JSON': 'npx: installed 1 package\n',
            'an error object': json.dumps({'error': {'text': 'no such table: d1_migrations'}}),
            'no statement': '[]',
            'two statements': json.dumps(json.loads(answer(FILES)) * 2),
            'a failed statement': answer(FILES, success=False),
            'no results': json.dumps([{'success': True}]),
            'a row without a name': json.dumps([{'results': [{'id': 1}], 'success': True}]),
            'an empty name': json.dumps([{'results': [{'name': ''}], 'success': True}]),
        }
        for what, text in unreadable.items():
            with self.subTest(what):
                code, out, err = self.run_main(text)
                self.assertEqual((code, out), (1, ''))
                self.assertIn('pending_migrations:', err)

    def test_a_directory_with_no_migration_file_is_an_error(self):
        for make_dir in (True, False):
            with self.subTest(directory_exists=make_dir):
                code, out, err = self.run_main(answer([]), files=[], make_dir=make_dir)
                self.assertEqual((code, out), (1, ''))
                self.assertIn('no migration file', err)


if __name__ == '__main__':
    unittest.main()
