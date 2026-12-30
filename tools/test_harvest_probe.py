"""harvest/probe.py makes its twelve requests, judges each answer and fails by name.

    python3 -m unittest discover -s tools -p 'test_*.py'

Both hosts are one stand-in server on this machine under two names
(tools/standin.py): 127.0.0.1 plays sansad.in and localhost plays the fund
portal. The answers are made up here in the shapes the two hosts gave on
2026-12-29. Nothing is sent to a real host.
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import probe  # noqa: E402
from harvest.politefetch import PoliteFetcher, client_string  # noqa: E402
from standin import StandIn, run_off_the_runner  # noqa: E402

TODAY = dt.date(2026, 12, 29)
FUND = '/rest/PreLoginDashboardData/'
QUESTION = {'quesNo': 100, 'subjects': 'A subject', 'ministry': 'CULTURE', 'type': 'STARRED', 'date': '28.12.2026',
            'sessionNo': '9', 'questionsFilePath': 'https://sansad.in/getFile/x.pdf', 'member': ['Shri Made Up']}
WORK = {field: 'x' for field in probe.WORK_FIELDS}


def answers():
    """Path (to the first `?`, or the whole path where two requests share one) -> the body to answer with."""
    members = [{'mpsno': n, 'firstName': 'Madeup', 'lastName': f'Person{n}', 'partySname': 'P', 'partyFname': 'Party',
                'stateName': 'State', 'constName': f'Seat {n}', 'status': 'Sitting', 'email': 'secret@example.org'} for n in (40, 31, 77)]
    members.append(dict(members[0], mpsno=5, status='Died'))
    works = [dict(WORK, WORK_RECOMMENDATION_DTL_ID=n) for n in (1, 2, 3)] + [{'Total_Amt': 9.0}]
    return {
        '/api_ls/business/getAllLoksabhaAndSession': [
            {'loksabha': 17, 'sessions': [{'sessionNo': 15, 'sessionPeriod': ['31/01/2024 to 10/02/2024'], 'dates': ['31/01/2024']}]},
            {'loksabha': 18, 'sessions': [
                {'sessionNo': 8, 'sessionPeriod': ['30/11/2026 to 03/12/2026'], 'dates': ['30/11/2026', '03/12/2026']},
                {'sessionNo': 9, 'sessionPeriod': ['21/12/2026 to 30/12/2026'], 'dates': ['21/12/2026', '24/12/2026', '28/12/2026', '30/12/2026']}]}],
        '/api_ls/member': {'metaDatasDto': {'totalElements': 4}, 'membersDtoList': members},
        '/api_rs/legislation/getBills': {'_metadata': {}, 'records': [
            {'billNumber': '1', 'billName': 'A Bill', 'billType': 'Private Member', 'billIntroducedBy': 'Someone',
             'billIntroducedDate': '2026-12-24 00:00:00.0', 'status': 'Pending'}]},
        'total': [{'listOfQuestions': [QUESTION], 'totalRecordSize': 35970, '_metadata': None}],
        'member questions': [{'listOfQuestions': [QUESTION, QUESTION], 'totalRecordSize': 2, '_metadata': None}],
        '/api_ls/member/getMemberAttendanceDateWise': [{'mpsno': n, 'memberName': 'Madeup', 'attendanceStatus': mark, 'division': 1}
                                                       for n, mark in ((31, 'NR'), (40, 'S'), (77, 'S*'))],
        FUND + 'getStateData': [{'STATE_NAME': 'First State', 'STATE_ID': 35}, {'STATE_NAME': 'Second', 'STATE_ID': 2}],
        FUND + 'getConstituencyData': [{'ID': 1, 'CAPTION': 'FIRST SEAT'}, {'ID': 9, 'CAPTION': 'OTHER'}],
        FUND + 'getMpAndConstCombo': [{'ID': 3042276, 'CAPTION': 'MADE UP MEMBER'}],
        FUND + 'getTilesData': {"Allocated Limit for Hon'ble MPs": ['\xa018,61', '\xa018.62 Crore'],
                                'Expenditure on Completed and On-going Works as on Date': ['\xa02,02', '\xa02.03 Crore'],
                                'Works Recommended': ['3', '\xa09,41', '\xa09.41 Crore'], 'Works Completed': ['0', '0', '0'],
                                'Works Sanctioned': ['2', '6,23', '6.23 Crore'], 'Current Tenure': [{'ID': 7, 'CAPTION': '18th Lok Sabha'}]},
        FUND + 'getgraphdata': {'drawPie1': {'title': 'Development Fund', 'Allocated Limit': 9.4e7, 'Available Limit': 9.2e7}},
        FUND + 'getTilesReportData': {'Total Works Recommended': json.dumps(works)},
    }


def key(request):
    path = request.path.split('?')[0]
    if path.endswith('qetFilteredQuestionsAns'):
        return 'member questions' if 'memberCode=' in request.path else 'total'
    return path


def run(change=None, today=TODAY, **fetcher_settings):
    """Run the probe against the stand-in. `change(bodies)` edits the answers; a value that is a
    (status, headers, bytes) tuple is sent as it is. Returns (passed, what was printed, the requests)."""
    bodies = answers()
    if change:
        change(bodies)

    def answer(request):
        if request.path == '/cdn-cgi/trace':
            return 200, {}, b'fl=1\nloc=US\ncolo=IAD\n'
        body = bodies.get(key(request), (404, {}, b'no such path'))
        if isinstance(body, tuple):
            return body
        return 200, {}, json.dumps(body).encode('utf-8' if request.host == '127.0.0.1' else 'iso-8859-1')
    printed = []
    fetcher_settings.setdefault('gap', 0)
    fetcher_settings.setdefault('sleep', lambda seconds: None)
    with StandIn(answer) as host:
        passed = probe.Probe(PoliteFetcher(**fetcher_settings), sansad=host.url('', host='127.0.0.1'), fund=host.url('', host='localhost'),
                             trace=host.url('/cdn-cgi/trace'), today=today, out=lambda line='': printed.append(line)).run()
    return passed, '\n'.join(printed), [r for r in host.requests if r.path != '/cdn-cgi/trace']


def table(printed):
    """The summary table's rows as lists of cells, keyed by request number."""
    rows = [[cell.strip() for cell in line.strip('|').split('|')] for line in printed.splitlines() if line.startswith('| ')]
    return {int(row[0]): row for row in rows[1:]}


class TheTwelveRequests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.passed, cls.printed, cls.requests = run()

    def test_they_are_the_plans_twelve_and_no_more(self):
        sansad = [(r.method, r.path) for r in self.requests if r.host == '127.0.0.1']
        fund = [(r.method, r.path, r.body.decode()) for r in self.requests if r.host == 'localhost']
        self.assertEqual(sansad, [
            ('GET', '/api_ls/business/getAllLoksabhaAndSession?locale=en'),
            ('GET', '/api_ls/member?lang=en&loksabha=18&page=1&size=600'),
            ('GET', '/api_rs/legislation/getBills?loksabha=18&billType=Private%20Member&page=1&size=500&locale=en&sortOn=billIntroducedDate&sortBy=desc'),
            ('GET', '/api_ls/question/qetFilteredQuestionsAns?loksabhaNo=18&pageNo=1&locale=en&pageSize=1'),
            ('GET', '/api_ls/member/getMemberAttendanceDateWise?loksabha=18&session=8&dateOfAttendance=2026/12/03&locale=en'),
            ('GET', '/api_ls/question/qetFilteredQuestionsAns?loksabhaNo=18&pageNo=1&locale=en&pageSize=500&memberCode=40&sessionNumber=8'),
        ])
        self.assertEqual(fund, [
            ('POST', FUND + 'getStateData', '{}'),
            ('POST', FUND + 'getConstituencyData', '{"id":"35"}'),
            ('POST', FUND + 'getMpAndConstCombo', '{"const_combo":"1,2,"}'),
            ('POST', FUND + 'getTilesData', '{"uname":"35,1,3042276,2,7"}'),
            ('POST', FUND + 'getgraphdata', '35,1,3042276,2,7,Development Fund'),
            ('POST', FUND + 'getTilesReportData', '{"combo":"35,1,3042276,2,7","key":"Works Recommended"}'),
        ])

    def test_every_one_carries_the_client_string_and_the_portals_carry_its_content_type(self):
        self.assertEqual({r.headers['user-agent'] for r in self.requests}, {client_string()})
        self.assertEqual({r.headers['content-type'] for r in self.requests if r.host == 'localhost'}, {'application/json; charset=utf-8'})
        self.assertIn(f'Client string: {client_string()}', self.printed)

    def test_it_passes_and_says_so(self):
        self.assertTrue(self.passed)
        self.assertIn('RESULT: 12 of 12 answered 200 with the expected fields.', self.printed)

    def test_the_table_has_the_twelve_in_order_with_status_size_time_and_fields(self):
        rows = table(self.printed)
        self.assertEqual(list(rows), list(range(1, 13)))
        self.assertEqual([rows[n][1] for n in rows], ['sansad.in'] * 6 + ['mplads'] * 6)
        self.assertEqual([rows[n][2] for n in rows], [what for _, _, what in probe.ROWS])
        for row in rows.values():
            self.assertEqual((row[3], row[6], row[7]), ('200', '1', 'yes'), row)
            self.assertGreater(int(row[4]), 0, row)
            self.assertRegex(row[5], r'^\d+\.\d\d$', row)

    def test_it_prints_the_country_the_requests_leave_from(self):
        self.assertIn('Requests leave from: US (Cloudflare colo IAD)', self.printed)
        self.assertRegex(self.printed, r'Summary, \d{4}-\d\d-\d\d UTC, requests leave from US')

    def test_it_prints_counts_and_ids_and_no_field_of_a_members_row(self):
        for private in ('Madeup', 'Person', 'secret@example.org', 'MADE UP MEMBER', 'Made Up'):
            self.assertNotIn(private, self.printed)
        self.assertIn('4 rows, 3 sitting', self.printed)

    def test_nothing_is_chosen_by_hand(self):
        rows = table(self.printed)
        self.assertIn('Lok Sabha 18, 2 sessions, 2 begun; asking about session 8', rows[1][8])
        self.assertIn('session 8, 2026-12-03: 3 rows, 2 signed, the lowest number that signed 40', rows[5][8])   # the last day of the session before the latest
        self.assertIn('member 40, session 8: 2 rows, total 2', rows[6][8])             # the lowest that signed; 31 need not sign
        self.assertIn('3 works, 3 different ids, the tile says 3', rows[12][8])

    def test_a_session_that_has_not_begun_is_not_counted_and_the_only_one_begun_is_used(self):
        passed, printed, requests = run(today=dt.date(2026, 12, 21))
        self.assertTrue(passed)
        self.assertIn('/api_ls/member/getMemberAttendanceDateWise?loksabha=18&session=8&dateOfAttendance=2026/12/03&locale=en', [r.path for r in requests])

    def test_without_a_register_the_lowest_sitting_number_is_asked_about(self):
        passed, printed, requests = run(lambda bodies: bodies.update({'/api_ls/member/getMemberAttendanceDateWise': []}))
        self.assertIn('memberCode=31&sessionNumber=8', [r.path for r in requests if 'memberCode' in r.path][0])

    def test_it_leaves_no_file_behind(self):
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as empty:
            os.chdir(empty)
            try:
                run()
                left = os.listdir(empty)
            finally:
                os.chdir(before)
        self.assertEqual(left, [])


class NothingPublishedYet(unittest.TestCase):
    def test_an_empty_200_is_its_own_outcome_and_fails_nothing(self):
        cases = (
            ('/api_rs/legislation/getBills', {'records': []}, 3),
            ('total', [], 4),
            ('/api_ls/member/getMemberAttendanceDateWise', [], 5),
            ('member questions', [], 6),
            ('member questions', [{'listOfQuestions': [], 'totalRecordSize': 0}], 6),
            ('member questions', [{'listOfQuestions': [], 'totalRecordSize': None}], 6),
            (FUND + 'getTilesReportData', {'Total Works Recommended': json.dumps([{'Total_Amt': 0.0}])}, 12),
        )
        for path, body, number in cases:
            with self.subTest(request=number, body=body):
                passed, printed, requests = run(lambda bodies: bodies.update({path: body}))
                row = table(printed)[number]
                self.assertTrue(passed, printed)
                self.assertEqual(len(requests), 12)
                self.assertEqual((row[3], row[7]), ('200', 'none yet'))
                self.assertIn('reached, nothing published for this yet', row[8])
                self.assertIn('RESULT: PASSED. 11 of 12 answered 200 with the expected fields', printed)

    def test_what_is_built_from_an_empty_answer_is_not_attempted_and_fails_nothing(self):
        passed, printed, requests = run(lambda bodies: bodies.update({FUND + 'getConstituencyData': []}))
        rows = table(printed)
        self.assertTrue(passed, printed)
        self.assertEqual([rows[n][3] for n in range(8, 13)], ['200'] + ['not attempted'] * 4)
        self.assertIn('which had nothing published yet', rows[12][8])
        self.assertIn('RESULT: PASSED. 7 of 12', printed)

    def test_a_failure_beside_it_still_fails_the_run(self):
        passed, printed, requests = run(lambda bodies: bodies.update({'total': [], FUND + 'getStateData': (403, {}, b'')}))
        self.assertFalse(passed)
        self.assertNotIn('request 4', printed.split('RESULT:')[1])


class CountsAreNotes(unittest.TestCase):
    def test_works_that_differ_from_the_tile_or_share_an_id_and_short_question_rows_pass(self):
        def differ(bodies):
            bodies[FUND + 'getTilesReportData'] = {'Total Works Recommended': json.dumps([WORK, WORK])}
            bodies['member questions'][0]['totalRecordSize'] = 7
        passed, printed, requests = run(differ)
        self.assertTrue(passed, printed)
        self.assertIn('2 works, 1 different ids, the tile says 3', table(printed)[12][8])
        self.assertIn('2 rows, total 7', table(printed)[6][8])

    def test_the_works_are_asked_for_when_the_tiles_failed(self):
        passed, printed, requests = run(lambda bodies: bodies.update({FUND + 'getTilesData': (403, {}, b'')}))
        rows = table(printed)
        self.assertFalse(passed)
        self.assertEqual((rows[10][3], rows[12][3], rows[12][7]), ('403', '200', 'yes'))
        self.assertIn('no tile to compare', rows[12][8])


class AHostThatDoesNotAnswerAsExpected(unittest.TestCase):
    def failing(self, change, **settings):
        passed, printed, requests = run(change, **settings)
        self.assertFalse(passed)
        self.assertIn('RESULT: FAILED.', printed)
        return printed, requests, table(printed)

    def test_a_refusal_fails_the_probe_and_names_the_host_and_the_status(self):
        def refuse(bodies):
            for path in list(bodies):
                if not path.startswith(FUND):
                    bodies[path] = (403, {}, b'<html>Access Denied</html>')
        printed, requests, rows = self.failing(refuse)
        self.assertIn('RESULT: FAILED. 6 of 12 answered 200 with the expected fields.', printed)
        self.assertIn('  127.0.0.1:', printed)
        self.assertRegex(printed, r'127\.0\.0\.1:\d+: request 1 \(sessions\): 403 - status 403; the answer begins b\'<html>Access Denied</html>\'')
        self.assertEqual((rows[1][3], rows[1][7]), ('403', '-'))
        self.assertEqual([rows[n][3] for n in range(7, 13)], ['200'] * 6)

    def test_requests_built_from_an_answer_that_did_not_come_are_not_sent_and_are_counted_as_failed(self):
        printed, requests, rows = self.failing(lambda bodies: bodies.update({'/api_ls/business/getAllLoksabhaAndSession': (403, {}, b'')}))
        self.assertEqual([r.path for r in requests if r.host == '127.0.0.1'], ['/api_ls/business/getAllLoksabhaAndSession?locale=en'])
        self.assertEqual([rows[n][3] for n in range(2, 7)], ['not attempted'] * 5)
        self.assertIn('it is built from the answer to request 1', rows[2][8])
        self.assertIn('RESULT: FAILED. 6 of 12', printed)

    def test_an_outage_is_retried_by_the_rule_and_the_tries_are_in_the_table(self):
        waits, now = [], [0.0]

        def sleep(seconds):     # a clock that moves only when the fetcher waits
            waits.append(round(seconds))
            now[0] += seconds
        printed, requests, rows = self.failing(lambda bodies: bodies.update({FUND + 'getStateData': (503, {}, b'Service Unavailable')}),
                                               sleep=sleep, clock=lambda: now[0])
        self.assertEqual(sum(1 for r in requests if r.path.endswith('getStateData')), 4)
        self.assertEqual([w for w in waits if w >= 30], [30, 60, 120])
        self.assertEqual((rows[7][3], rows[7][6]), ('503', '4'))
        self.assertRegex(printed, r'localhost:\d+: request 7 \(states\): 503')

    def test_a_host_that_stops_answering_is_left_alone_after_five_failed_requests(self):
        def refuse(bodies):
            for path in list(bodies):
                if not path.startswith(FUND):
                    bodies[path] = (404, {}, b'')
            bodies['/api_ls/business/getAllLoksabhaAndSession'] = answers()['/api_ls/business/getAllLoksabhaAndSession']
            bodies['/api_ls/member'] = answers()['/api_ls/member']
        printed, requests, rows = self.failing(refuse, failed_in_a_row=2)
        self.assertEqual([rows[n][3] for n in range(1, 7)], ['200', '200', '404', '404', 'not attempted', 'not attempted'])
        self.assertIn('2 requests in a row failed', rows[5][8])
        self.assertEqual(sum(1 for r in requests if r.host == '127.0.0.1'), 4)

    def test_a_200_without_the_fields_fails_and_names_the_field(self):
        cases = (
            ('/api_ls/member', lambda b: [row.pop('partyFname') for row in b['membersDtoList']], 2, 'members: a row lacks partyFname'),
            ('total', lambda b: b[0].pop('totalRecordSize'), 4, 'no totalRecordSize'),
            (FUND + 'getTilesData', lambda b: b.pop('Works Sanctioned'), 10, 'no tile Works Sanctioned'),
            (FUND + 'getTilesData', lambda b: b.pop('Expenditure on Completed and On-going Works as on Date'), 10, 'no tile Expenditure…'),
            (FUND + 'getgraphdata', lambda b: b['drawPie1'].update(title='Other'), 11, 'no chart titled Development Fund'),
            (FUND + 'getTilesReportData', lambda b: b.update({'Total Works Recommended': json.dumps([{'WORK_STAGE': 'x'}])}), 12,
             'member row 3042276: works: a row lacks WORK_RECOMMENDATION_DTL_ID, WORK_DESCRIPTION'),
        )
        for path, damage, number, said in cases:
            printed, requests, rows = self.failing(lambda bodies: damage(bodies[path]))
            self.assertEqual((rows[number][3], rows[number][7]), ('200', 'NO'), said)
            self.assertIn(f'fields missing: {said}', rows[number][8])
            self.assertRegex(printed, rf'request {number} \([^)]+\): 200, fields NO - fields missing')

    def test_a_host_that_asks_for_long_waits_does_not_keep_the_table_from_being_printed(self):
        now = [0.0]

        def sleep(seconds):
            now[0] += seconds

        def busy(bodies):
            bodies['/api_ls/member'] = (503, {'Retry-After': '600'}, b'')
        printed, requests, rows = self.failing(busy, sleep=sleep, clock=lambda: now[0], run_limit=probe.RUN_LIMIT)
        self.assertLessEqual(now[0], probe.RUN_LIMIT)
        self.assertEqual([rows[n][3] for n in range(1, 7)], ['200', '503'] + ['not attempted'] * 4)
        self.assertIn("the run's limit of 2100 s leaves no time for it", rows[4][8])
        self.assertRegex(printed.split('RESULT: FAILED.')[1], r'request 2 \(members\): 503')

    def test_a_host_that_never_finishes_an_answer_does_not_either(self):
        bodies, printed = answers(), []

        def answer(request):
            if request.path == '/cdn-cgi/trace':
                return 200, {}, b'loc=US\n'
            if request.host == 'localhost':
                time.sleep(3)
            return 200, {}, json.dumps(bodies[key(request)]).encode('latin-1')
        with StandIn(answer) as host:
            passed = probe.Probe(PoliteFetcher(gap=0, run_limit=1.5), sansad=host.url('', host='127.0.0.1'), fund=host.url('', host='localhost'),
                                 trace=host.url('/cdn-cgi/trace'), today=TODAY, out=lambda line='': printed.append(line)).run()
        rows = table('\n'.join(printed))
        self.assertFalse(passed)
        self.assertEqual([rows[n][3] for n in range(1, 13)], ['200'] * 6 + ['no answer'] + ['not attempted'] * 5)

    def test_a_page_where_json_is_expected_fails_and_shows_how_it_begins(self):
        printed, requests, rows = self.failing(lambda bodies: bodies.update({FUND + 'getStateData': (200, {'Content-Type': 'text/html'}, b'<html>Request Rejected</html>')}))
        self.assertEqual((rows[7][3], rows[7][7]), ('200', 'NO'))
        self.assertIn("not JSON (text/html, JSONDecodeError); the answer begins b'<html>Request Rejected</html>'", rows[7][8])

    def test_no_field_of_a_members_row_is_printed_when_an_answer_fails_or_cannot_be_read(self):
        register = '/api_ls/member/getMemberAttendanceDateWise'
        row = b'[{"mpsno":31,"memberName":"Madeup"}]'
        damaged = (
            (200, {}, row + b'\xff'),
            (200, {}, b'[{"mpsno":31,"memberName":"Madeup\x01"}]'),
            (200, {}, b'\xef\xbb\xbf' + row),
            (200, {}, b'<List><item><memberName>Madeup</memberName></item></List>'),
            (200, {}, b'31,Madeup'),
            (403, {}, row),
            (500, {}, b'\xef\xbb\xbf' + row),
        )
        for path, number in ((register, 5), (FUND + 'getMpAndConstCombo', 9)):
            for body in damaged:
                with self.subTest(request=number, body=body):
                    printed, requests, rows = self.failing(lambda bodies: bodies.update({path: body}))
                    self.assertEqual(rows[number][3], str(body[0]))
                    self.assertNotIn('Madeup', printed)

    def test_a_member_row_with_a_name_where_its_number_should_be_is_not_printed(self):
        printed, requests, rows = self.failing(lambda bodies: bodies.update({FUND + 'getMpAndConstCombo': [{'ID': 'Madeup', 'CAPTION': 'Madeup'}]}))
        self.assertIn('a member row whose ID is not a number', rows[9][8])
        self.assertNotIn('Madeup', printed)

    def test_the_members_questions_are_asked_for_when_only_the_member_list_failed(self):
        printed, requests, rows = self.failing(lambda bodies: bodies.update({'/api_ls/member': (403, {}, b'')}))
        self.assertEqual([rows[n][3] for n in range(1, 7)], ['200', '403', '200', '200', '200', '200'])
        self.assertIn('member 40, session 8', rows[6][8])

    def test_without_the_member_list_and_the_register_there_is_no_member_to_ask_about(self):
        def refuse(bodies):
            bodies['/api_ls/member'] = bodies['/api_ls/member/getMemberAttendanceDateWise'] = (403, {}, b'')
        printed, requests, rows = self.failing(refuse)
        self.assertEqual(rows[6][3], 'not attempted')
        self.assertIn('the answer to request 2', rows[6][8])

    def test_an_unknown_country_fails_nothing(self):
        bodies = answers()
        printed = []
        with StandIn(lambda r: (500, {}, b'') if r.path == '/cdn-cgi/trace' else (200, {}, json.dumps(bodies[key(r)]).encode('latin-1'))) as host:
            passed = probe.Probe(PoliteFetcher(gap=0, retry_waits=()), sansad=host.url('', host='127.0.0.1'), fund=host.url('', host='localhost'),
                                 trace=host.url('/cdn-cgi/trace'), today=TODAY, out=lambda line='': printed.append(line)).run()
        self.assertTrue(passed)
        self.assertIn('Requests leave from: unknown (status 500)', printed)


class TheCommand(unittest.TestCase):
    def test_it_asks_the_two_official_hosts_and_takes_no_argument_that_could_point_it_elsewhere(self):
        self.assertEqual((probe.SANSAD, probe.FUND), ('https://sansad.in', 'https://mplads.mospi.gov.in'))
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(probe.main(['--anything']), 2)
        self.assertIn('python3 harvest/probe.py', said.getvalue())

    def test_off_the_runner_it_asks_nobody_says_why_and_fails(self):
        status, printed, tried = run_off_the_runner('harvest/probe.py')
        self.assertEqual((status, tried), (1, []), printed)
        self.assertIn('by the scheduled job on a GitHub runner and by nothing else', printed.splitlines()[-1])
        self.assertIn('tools/mp_standin.py', printed.splitlines()[-1])


if __name__ == '__main__':
    unittest.main()
