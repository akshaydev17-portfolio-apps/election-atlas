"""The deploy's report of what it read from D1.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

The fixtures are what D1 really answered: GATE is the response to the deploy's
gate query in the deploy of 2026-12-21, and INFO the figures `wrangler d1 info`
printed for the database in the import run of 2026-11-03.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rows_read  # noqa: E402

GATE = [{
    'results': [{'not_published': 0}],
    'success': True,
    'meta': {'served_by': 'v3-prod', 'served_by_region': 'APAC', 'served_by_colo': 'SIN', 'served_by_primary': True,
             'timings': {'sql_duration_ms': 2.6217}, 'duration': 2.6217, 'changes': 0, 'last_row_id': 0,
             'changed_db': False, 'size_after': 6332416, 'rows_read': 13819, 'rows_written': 0, 'total_attempts': 1},
}]
INFO = {'uuid': '29a39717-fbde-4cf8-a7de-27392b1d7161', 'name': 'election-atlas', 'num_tables': 16,
        'running_in_region': 'APAC', 'read_queries_24h': 38, 'write_queries_24h': 22,
        'rows_read_24h': 898431, 'rows_written_24h': 120391}


class RowsRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._summary = os.environ.pop('GITHUB_STEP_SUMMARY', None)

    def tearDown(self):
        if self._summary is not None:
            os.environ['GITHUB_STEP_SUMMARY'] = self._summary
        self.tmp.cleanup()

    def file(self, name, doc):
        p = self.root / name
        p.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding='utf-8')
        return str(p)

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rows_read.main(argv)
        return code, out.getvalue()

    def test_a_querys_rows_read_is_the_number_in_d1s_response(self):
        self.assertEqual(rows_read.query_meta(self.file('gate.json', GATE)), 13819)

    def test_the_report_prints_the_query_and_both_analytics_readings(self):
        later = dict(INFO, rows_read_24h=INFO['rows_read_24h'] + 120250, read_queries_24h=41)
        code, out = self.run_main([
            '--before', self.file('before.json', INFO), '--after', self.file('after.json', later),
            '--query', 'provenance gate=' + self.file('gate.json', GATE)])
        self.assertEqual(code, 0, out)
        self.assertIn('query "provenance gate": 13,819 rows read (response metadata)', out)
        self.assertIn('before the export: 898,431 rows read, 38 read queries', out)
        self.assertIn('at the end of this deploy: 1,018,681 rows read, 41 read queries', out)
        self.assertIn('difference between the two readings: 120,250 rows read', out)
        self.assertIn('the last 24 hours are 20.4% of that', out)

    def test_a_query_without_rows_read_fails_rather_than_print_a_guess(self):
        bare = [{'results': [{'not_published': 0}], 'success': True, 'meta': {'duration': 33}}]   # local D1's meta
        code, out = self.run_main(['--query', 'provenance gate=' + self.file('gate.json', bare)])
        self.assertEqual(code, 1)
        self.assertIn('::error::query "provenance gate"', out)
        self.assertIn('D1 returned no rows-read metadata for it', out)
        self.assertNotIn('(response metadata)', out)

    def test_a_query_file_that_is_missing_fails(self):
        code, out = self.run_main(['--query', 'provenance gate=' + str(self.root / 'absent.json')])
        self.assertEqual(code, 1)
        self.assertIn('::error::query "provenance gate"', out)

    def test_missing_analytics_are_a_warning_and_never_a_number(self):
        # `wrangler d1 info` failed (an empty file), or answered without the 24-hour figures
        no_figures = {'uuid': INFO['uuid'], 'name': INFO['name']}
        code, out = self.run_main([
            '--before', self.file('before.json', ''), '--after', self.file('after.json', no_figures),
            '--query', 'provenance gate=' + self.file('gate.json', GATE)])
        self.assertEqual(code, 0, out)
        self.assertIn('::warning::D1 analytics before the export are missing', out)
        self.assertIn('::warning::D1 analytics at the end of this deploy are missing', out)
        self.assertNotIn('difference between', out)
        self.assertNotIn('free plan', out)
        self.assertIn('query "provenance gate": 13,819 rows read', out)

    def test_the_same_lines_go_to_the_job_summary(self):
        summary = self.root / 'summary.md'
        os.environ['GITHUB_STEP_SUMMARY'] = str(summary)
        try:
            code, _ = self.run_main(['--before', self.file('before.json', INFO),
                                                '--query', 'provenance gate=' + self.file('gate.json', GATE)])
        finally:
            del os.environ['GITHUB_STEP_SUMMARY']
        self.assertEqual(code, 0)
        text = summary.read_text(encoding='utf-8')
        self.assertIn('### D1 rows read, as D1 reports them:', text)
        self.assertIn('- query "provenance gate": 13,819 rows read (response metadata)', text)

    def test_no_rows_written_figure_is_printed_for_a_query_or_from_the_analytics(self):
        """The log and the job summary are public: what the account has written is checked by
        backend/d1/rows_guard.py, which prints no figure, and is not printed here either."""
        summary = self.root / 'summary.md'
        os.environ['GITHUB_STEP_SUMMARY'] = str(summary)
        wrote = [dict(GATE[0], meta=dict(GATE[0]['meta'], rows_written=4321))]
        later = dict(INFO, rows_written_24h=INFO['rows_written_24h'] + 120532, write_queries_24h=77)
        try:
            code, out = self.run_main(['--before', self.file('before.json', INFO), '--after', self.file('after.json', later),
                                       '--query', 'provenance gate=' + self.file('gate.json', wrote)])
        finally:
            del os.environ['GITHUB_STEP_SUMMARY']
        self.assertEqual(code, 0, out)
        for text in (out, summary.read_text(encoding='utf-8')):
            self.assertNotIn('written', text)
            for figure in ('4,321', '4321', '120,391', '120391', '240,923', '240923', '120,532', '77'):
                self.assertNotIn(figure, text)

    def test_it_says_in_words_whether_the_deploy_copied_and_whether_it_imported_and_gives_no_figure_for_either(self):
        summary = self.root / 'summary.md'
        for copy, copied in (('yes', 'yes'), ('migrate', 'yes'), ('no', 'no'), ('', 'no')):    # '' is a release
            for imported in ('yes', 'no'):
                with self.subTest(copy=copy, imported=imported):
                    summary.unlink(missing_ok=True)
                    with mock.patch.dict(os.environ, {'COPY': copy, 'IMPORTED': imported, 'GITHUB_STEP_SUMMARY': str(summary)}):
                        code, out = self.run_main(['--query', 'provenance gate=' + self.file('gate.json', GATE)])
                    self.assertEqual(code, 0, out)
                    for text, bullet in ((out, '  '), (summary.read_text(encoding='utf-8'), '- ')):
                        self.assertEqual([line for line in text.splitlines() if 'this deploy' in line],
                                         [f'{bullet}this deploy copied the live database into the pre-prod database: {copied}',
                                          f'{bullet}this deploy imported documents: {imported}'])


if __name__ == '__main__':
    unittest.main()
