#!/usr/bin/env python3
"""backend/d1/rows_guard.py: the window, the total, and who is refused.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

No network: an answer of Cloudflare's analytics is a file written here. The step of the deploy
job that asks, and the alert, are run in backend/test_workflows_copy.py.
"""
import calendar
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rows_guard  # noqa: E402

THRESHOLD = rows_guard.MONTHLY_ROWS_WRITTEN_THRESHOLD
INCLUDED = 50_000_000    # Workers Paid: D1 rows written a month, for the account


def days(*written):
    return {'data': {'viewer': {'accounts': [{'d1AnalyticsAdaptiveGroups': [
        {'sum': {'rowsRead': 9, 'rowsWritten': n}, 'dimensions': {'date': f'2026-12-{i + 1:02d}'}} for i, n in enumerate(written)]}]}},
        'errors': None}


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def answer(self, doc):
        file = self.root / 'answer.json'
        file.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        return file

    def planned(self, text):
        file = self.root / 'planned-rows'
        file.write_text(text)
        return file


class TheWindow(unittest.TestCase):
    def test_it_is_the_trailing_thirty_one_days_today_included(self):
        sent = rows_guard.request('an-account', date(2027, 3, 31))
        self.assertEqual(sent['variables'], {'accountTag': 'an-account', 'start': '2027-03-01', 'end': '2027-03-31'})
        self.assertEqual(rows_guard.request('an-account', date(2027, 3, 1))['variables']['start'], '2027-01-30')

    def test_it_holds_every_day_of_the_billing_month_whichever_day_that_renews(self):
        """Cloudflare resets what is included on the subscription's renewal day, which the token
        cannot read. For every day of two years (a leap year among them) and every renewal day,
        the billing month that day is in began inside the window: the total is never short."""
        def began(today, renewal):
            day = today
            while day.day != min(renewal, calendar.monthrange(day.year, day.month)[1]):
                day -= timedelta(days=1)
            return day
        today = date(2027, 1, 1)
        while today < date(2029, 1, 1):
            start = date.fromisoformat(rows_guard.request('an-account', today)['variables']['start'])
            for renewal in range(1, 32):
                self.assertGreaterEqual(began(today, renewal), start, (today, renewal))
            today += timedelta(days=1)

    def test_the_request_names_the_account_and_no_database(self):
        sent = rows_guard.request('an-account', date(2027, 3, 31))
        self.assertIn('d1AnalyticsAdaptiveGroups', sent['query'])
        self.assertIn('rowsWritten', sent['query'])
        self.assertIn('accounts(filter: { accountTag: $accountTag })', sent['query'])
        self.assertNotIn('databaseId', sent['query'])


class TheTotal(Files):
    def test_it_is_the_sum_over_the_days(self):
        self.assertEqual(rows_guard.total_written(self.answer(days(120_532, 0, 45_307))), 165_839)
        self.assertEqual(rows_guard.total_written(self.answer(days(0))), 0)

    def test_an_answer_it_cannot_be_taken_from_is_never_read_as_nothing_written(self):
        one = days(5)
        group = one['data']['viewer']['accounts'][0]['d1AnalyticsAdaptiveGroups'][0]
        unreadable = ['', '<html>', 'null', '[]', {'data': None, 'errors': [{'message': 'not authorized'}]}, {**one, 'errors': [{'message': 'partial'}]},
                      {'data': {'viewer': {'accounts': []}}}, {'data': {'viewer': {'accounts': [{}, {}]}}}, {'data': {'viewer': {}}}, days(),
                      days(-1), days(1.5), days('12'), days(True), days(None),
                      {'data': {'viewer': {'accounts': [{'d1AnalyticsAdaptiveGroups': [{**group, 'sum': {'rowsRead': 5}}]}]}}}]
        for doc in unreadable:
            with self.subTest(doc=str(doc)[:80]):
                with self.assertRaises(rows_guard.Unreadable):
                    rows_guard.total_written(self.answer(doc))
        with self.assertRaises(rows_guard.Unreadable):
            rows_guard.total_written(self.root / 'never-written.json')


class WhoIsRefused(Files):
    def check(self, written, planned, environment):
        answer = self.answer(written if isinstance(written, (str, dict)) else days(*written))
        plan = None if planned is None else self.planned(str(planned))
        verdict, refused, lines = rows_guard.check(answer, plan, environment)
        return verdict, refused, '\n'.join(lines)

    def test_the_threshold_is_well_under_what_the_plan_includes(self):
        self.assertEqual(THRESHOLD, 40_000_000)
        self.assertLessEqual(THRESHOLD, INCLUDED * 4 // 5)

    def test_total_and_planned_together_are_held_to_the_threshold(self):
        for written, planned, verdict in (((THRESHOLD - 165_000,), 165_000, 'under'), ((THRESHOLD - 165_000, 1), 165_000, 'over'),
                                          ((1,), THRESHOLD, 'over'), ((0,), THRESHOLD, 'under'), ((THRESHOLD + 1,), 0, 'over')):
            with self.subTest(written=written, planned=planned):
                self.assertEqual(self.check(written, planned, 'preprod')[0], verdict)

    def test_only_a_pre_prod_run_that_plans_to_write_is_refused(self):
        over, unreadable = (THRESHOLD, 1), '<html>'
        cases = [
            # the answer, the plan, the environment: the verdict, refused
            ((5,), 165_000, 'preprod', 'under', False),
            (over, 165_000, 'preprod', 'over', True),
            (unreadable, 165_000, 'preprod', 'unreadable', True),
            (over, 0, 'preprod', 'over', False),            # a merge of code alone goes on
            (unreadable, 0, 'preprod', 'unreadable', False),
            ((5,), None, 'preprod', 'unreadable', True),    # no plan worked out: taken as a plan to write
            ((5,), 'many', 'preprod', 'unreadable', True),
            ((5,), '-3', 'preprod', 'unreadable', True),
            (over, None, 'production', 'over', False),      # a release is never stopped
            (over, 165_000, 'production', 'over', False),
            (unreadable, None, 'production', 'unreadable', False),
        ]
        for written, planned, environment, verdict, refused in cases:
            with self.subTest(written=written, planned=planned, environment=environment):
                found = self.check(written, planned, environment)
                self.assertEqual(found[:2], (verdict, refused))
                self.assertEqual('::error title=Copy refused::' in found[2], refused)
                self.assertEqual('::warning title=D1 rows written::' in found[2], verdict != 'under' and not refused)

    def test_no_figure_is_said_whatever_the_answer(self):
        for written, planned, environment in (((123_456_789,), 987_654, 'preprod'), ((7,), 3, 'preprod'), ((123_456_789,), 0, 'preprod'),
                                              ((123_456_789,), None, 'production'), ('<html>', 987_654, 'preprod')):
            said = self.check(written, planned, environment)[2]
            self.assertTrue(said.startswith('under the monthly threshold: '))
            self.assertIn('(MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)', said)
            self.assertNotRegex(said, r'(?<![Dd])\d', said)

    def test_what_the_api_said_is_not_repeated(self):
        said = self.check({'data': None, 'errors': [{'message': 'account 0123 is not authorized'}]}, 5, 'preprod')[2]
        self.assertNotIn('authorized', said)
        self.assertNotIn('0123', said)


if __name__ == '__main__':
    unittest.main()
