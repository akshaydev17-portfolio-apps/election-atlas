"""The weekly pass (harvest/fund.py) and the pairing it rests on (harvest/seatmatch.py, pair_each).

    python3 -m unittest discover -s tools -p 'test_*.py'

The MPLADS portal is a stand-in server on this machine (tools/fund_standin.py):
the answers are made up in the shapes the portal gave on 2026-12-30. One test
runs the whole pass over the atlas's own map, 543 seats, with the portal's own
spellings of that day; the rest run it over a made-up map of fourteen seats.
Nothing is sent to a real host, and no real member or work is in these tests.

What they cannot show: that the portal answers a GitHub runner at all, that it
answers some thousands of requests in a row without refusing, how long the real
pass takes, and that its answers still have the shapes of that day. Only the
scheduled run on pre-prod shows those. A changed shape fails the seat it is
found in, by the name of the field, which these tests do show.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import fund, mpdocs, publish, seatmatch, sets  # noqa: E402
from harvest.politefetch import FetchFailed, client_string  # noqa: E402
from harvest.validate import validate  # noqa: E402
from fund_standin import HEADERS, PATH, SMALL, SMALL_THEIR_SEATS, Portal, portal_bytes, small_map  # noqa: E402

SEAT_ID = re.compile(r'\b[SU]\d\d_\d+\b')
ALL_SMALL = {uid for _, seats in SMALL.values() for uid in seats}
ENV = {'GITHUB_SHA': 'c' * 40, 'GITHUB_SERVER_URL': 'https://github.com', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '7'}


class Ran:
    """One pass against the stand-in: what it built, said and sent."""

    def __init__(self, portal, data, **fetcher_settings):
        said = self.said = []
        with tempfile.TemporaryDirectory() as tmp, portal.served(log=said.append, **fetcher_settings) as (fetcher, host):
            out, report = Path(tmp) / 'out', Path(tmp) / 'report.json'
            self.ok = fund.harvest(out, report=report, fetcher=fetcher, base=host.url(''), data=data, say=said.append, env=ENV)
            self.index = json.loads((out / mpdocs.INDEX).read_text()) if (out / mpdocs.INDEX).exists() else None
            self.set = ((self.index or {}).get('sets') or {}).get('fund') or {'parts': {}, 'failed': {}}
            self.docs = {uid: json.loads((out / found['key'][len(mpdocs.PREFIX):]).read_text()) for uid, found in self.set['parts'].items()}
            self.files = sorted(str(path.relative_to(out)) for path in out.rglob('*') if path.is_file()) if out.exists() else []
            self.report = json.loads(report.read_text())
            self.requests, self.most_at_once, self.sleeps = list(host.requests), host.most_in_flight, fetcher.sleeps
            self.loaded = publish.load(out) if self.ok else None
        self.log = '\n'.join(said)

    def sent(self, path):
        return [request.body.decode() for request in self.requests if request.path == PATH + path]


class Small(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = small_map(tmp.name)
        self.portal = Portal(self.data, {}, SMALL_THEIR_SEATS)

    def run_pass(self, **fetcher_settings):
        return Ran(self.portal, self.data, **fetcher_settings)

    def only_failed(self, ran, *uids):
        """The run built every seat but `uids`, and says why of each of those."""
        self.assertTrue(ran.ok, ran.log)
        self.assertEqual(sorted(ran.set['failed']), sorted(uids))
        self.assertEqual(sorted(ran.docs), sorted(ALL_SMALL - set(uids)))
        return [ran.set['failed'][uid] for uid in uids]




class PairingStateByState(unittest.TestCase):
    OURS = {
        'IN-AA': {'names': ['Alpha Pradesh'], 'seats': {'A_1': 'North Town', 'A_2': 'Gauhati'}},
        'IN-BB': {'names': ['Beta & Gamma'], 'seats': {'B_1': 'Riverside (SC)', 'B_2': 'Hill-Top'}},
        'IN-CC': {'names': ['Delhi'], 'seats': {'C_1': 'East', 'C_2': 'West'}},
    }
    THEIRS = {'ALPHA PRADESH': ['North Town', 'Guwahati'], 'Beta and Gamma': ['Riverside', 'Hill Top'], 'NCT of the Capital': ['West', 'East']}

    def test_every_state_pairs_as_the_strict_pairing_does(self):
        found, left_out = seatmatch.pair_each(self.THEIRS, self.OURS)
        self.assertEqual((found, left_out), (seatmatch.pair(self.THEIRS, self.OURS), {}))
        self.assertEqual(found['seats']['A_2'], {'state': 'IN-AA', 'name': 'Gauhati', 'theirs': 'Guwahati', 'how': 'spelling'})

    def test_a_state_whose_seats_do_not_pair_is_left_out_alone_and_no_seat_of_it_is_guessed(self):
        found, left_out = seatmatch.pair_each(dict(self.THEIRS, **{'Beta and Gamma': ['Riverside', 'Zzyx']}), self.OURS)
        self.assertEqual(sorted(found['states']), ['IN-AA', 'IN-CC'])
        self.assertEqual(sorted(found['seats']), ['A_1', 'A_2', 'C_1', 'C_2'])
        self.assertEqual(list(left_out), ['IN-BB'])
        self.assertIn("the publisher's ['Zzyx'], the map's ['Hill-Top']", left_out['IN-BB'])

    def test_a_state_with_a_seat_too_many_or_too_few_is_left_out(self):
        for seats in (['Riverside'], ['Riverside', 'Hill Top', 'Third']):
            found, left_out = seatmatch.pair_each(dict(self.THEIRS, **{'Beta and Gamma': seats}), self.OURS)
            self.assertEqual(list(left_out), ['IN-BB'])
            self.assertNotIn('B_1', found['seats'])

    def test_a_state_whose_seats_could_not_be_read_is_placed_by_its_name_and_left_out(self):
        found, left_out = seatmatch.pair_each(dict(self.THEIRS, **{'Beta and Gamma': None}), self.OURS)
        self.assertEqual(sorted(found['states']), ['IN-AA', 'IN-CC'])
        self.assertEqual(left_out, {'IN-BB': "the seats of 'Beta and Gamma' could not be read"})

    def test_an_unread_state_the_map_names_otherwise_leaves_out_the_state_left_over(self):
        found, left_out = seatmatch.pair_each(dict(self.THEIRS, **{'NCT of the Capital': None}), self.OURS)
        self.assertEqual(sorted(found['states']), ['IN-AA', 'IN-BB'])
        self.assertEqual(list(left_out), ['IN-CC'])
        self.assertIn('NCT of the Capital', left_out['IN-CC'])

    def test_a_state_that_was_read_and_cannot_be_placed_stops_everything(self):
        with self.assertRaises(seatmatch.Unmatched) as stopped:
            seatmatch.pair_each(dict(self.THEIRS, **{'NCT of the Capital': ['West', 'Elsewhere']}), self.OURS)
        self.assertIn('NCT of the Capital', str(stopped.exception))

    def test_two_unread_states_the_map_names_otherwise_are_not_told_apart(self):
        ours = dict(self.OURS, **{'IN-DD': {'names': ['Delta'], 'seats': {'D_1': 'Only'}}})
        theirs = dict(self.THEIRS, **{'NCT of the Capital': None, 'The Delta Territory': None})
        found, left_out = seatmatch.pair_each(theirs, ours)
        self.assertEqual(sorted(left_out), ['IN-CC', 'IN-DD'])
        self.assertEqual(sorted(found['states']), ['IN-AA', 'IN-BB'])


class TheWholeMap(unittest.TestCase):
    """One pass over the atlas's own 543 seats, against the portal's own spellings of 2026-12-30."""

    @classmethod
    def setUpClass(cls):
        cls.portal = Portal()
        cls.ran = Ran(cls.portal, REPO / 'data')

    def test_it_builds_one_document_for_every_seat_of_the_map_named_by_the_maps_seat_id(self):
        ran = self.ran
        self.assertTrue(ran.ok, ran.log)
        ours = {uid for state in seatmatch.map_states(REPO / 'data').values() for uid in state['seats']}
        self.assertEqual((len(ours), set(ran.docs), ran.set['failed']), (543, ours, {}))
        self.assertEqual(len(ran.files), 544)
        for uid, doc in ran.docs.items():
            self.assertEqual((doc['kind'], doc['data']['seat']), ('fund-seat', uid))
            self.assertRegex(ran.set['parts'][uid]['key'], rf'^data/mp/v1/fund/{uid}\.[0-9a-f]{{12}}\.json$')

    def test_the_seats_the_portal_spells_otherwise_are_paired_with_the_maps(self):
        seat = {uid: doc['data']['portal']['seat'] for uid, doc in self.ran.docs.items()}
        self.assertEqual((seat['S03_9']['name'], seat['S03_9']['how']), ('NOWGONG', 'spelling'))
        self.assertEqual((seat['S19_11']['name'], seat['S19_11']['how']), ('BHATINDA', 'spelling'))
        self.assertEqual((seat['S16_1']['name'], seat['S16_1']['how']), ('MIZORAM (ST)', 'exact'))
        self.assertEqual(sum(found['how'] == 'spelling' for found in seat.values()), 26)
        state = self.ran.docs['U03_1']['data']['portal']['state']
        self.assertEqual((state['name'], state['how']), ('The Dadra And Nagar Haveli And Daman And Diu', 'seats'))

    def test_what_it_sent_is_one_request_at_a_time_named_honestly_with_the_gap_between(self):
        ran = self.ran
        self.assertEqual(ran.most_at_once, 1)
        self.assertEqual({request.method for request in ran.requests}, {'POST'})
        self.assertEqual({request.headers['user-agent'] for request in ran.requests}, {client_string()})
        self.assertEqual({request.headers['content-type'] for request in ran.requests}, {fund.CONTENT_TYPE})
        self.assertEqual(len(ran.requests), 3 + 36 + 543 * (1 + 1 + 4 + 1))
        self.assertEqual((len(ran.sleeps), set(ran.sleeps)), (len(ran.requests) - 1, {1.5}))
        self.assertEqual(ran.report['requests_sent']['member rows'], {'sent': 543, 'failed': 0})

    def test_every_document_passes_the_gate_and_the_publish_jobs_own_reading_of_the_output(self):
        index, stored = self.ran.loaded
        self.assertEqual((stored, sorted(index['sets'])), ({}, ['fund']))
        for doc in list(self.ran.docs.values())[:40]:
            self.assertEqual(validate(doc, None, []), [])

    def test_the_log_names_no_seat_and_holds_no_figure_of_the_data(self):
        counted = self.ran.report['sets']['fund']['counted']
        self.assertEqual((counted['seats'], counted['states'], counted['rows']), (543, 36, 543))
        # the pass's own start time is not a figure of the data, and its minutes or seconds may read as one
        started, log = self.ran.log.split('\n', 1)
        self.assertRegex(started, r'^Weekly pass started [0-9T:-]+Z; client string: ')
        for value in {*counted.values(), len(self.ran.requests)} - {0}:
            self.assertNotRegex(log, rf'(?<![0-9A-Za-z]){value}(?![0-9A-Za-z])')
        self.assertNotRegex(self.ran.log, SEAT_ID)
        self.assertNotIn('MEMBER', self.ran.log.upper().replace('MEMBER ROWS', ''))


class TheDocument(Small):
    def test_an_account_has_the_rows_name_its_tiles_as_numbers_its_charts_and_its_works(self):
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        data = ran.docs['S91_1']['data']
        row = self.portal.row_of('S91_1')
        self.assertEqual((data['seat'], data['state'], data['loksabha'], data['term'], data['empty']), ('S91_1', 'IN-AA', 18, '18th Lok Sabha', []))
        self.assertEqual(data['portal'], {'state': {'id': 2, 'name': 'Alpha Pradesh', 'how': 'name'}, 'seat': {'id': 101, 'name': 'NORTH TOWN', 'how': 'exact'}})
        (account,) = data['accounts']
        self.assertEqual((account['id'], account['name'], account['name_on_works']), (row, 'MEMBER 1', 'Member 1'))
        self.assertEqual(account['tenure'], {'start': '2024-06-04', 'end': '2029-06-03'})
        self.assertEqual(account['tiles'], {'allocated': 98000000.0, 'expenditure': 0.0, 'recommended': {'works': 2, 'rupees': 300000.0},
                                            'sanctioned': {'works': 2, 'rupees': 270000.0}, 'completed': {'works': 0, 'rupees': 0.0},
                                            'calamity': {'count': 0, 'rupees': 0.0}})
        self.assertEqual(sorted(account['charts']), sorted(self.portal.labels.values()))
        self.assertEqual(account['charts']['Location wise Development Work Recommendation'], {'Rural': 225000.0, 'Urban': 75000.0})
        self.assertEqual(account['works'][0], {
            'id': row * 100, 'category': 'Normal/Others', 'activity': f'WS/MP1/2026-2027/{row * 100}-Made-up activity',
            'description': f'Made-up work 1 of row {row}', 'agency': 'MADE UP(DISTRICT AUTHORITY_IDA)', 'letter_no': 'LN/MP1/2025-2026/1',
            'stage': 'Pending for Sanction', 'recommended_amount': 100000.0, 'recommended_date': '01-Dec-2025',
            'sanctioned_amount': 90000.0, 'sanctioned_date': '01-Jan-2026'})
        self.assertEqual(ran.set['parts']['S91_1']['works'], 2)

    def test_it_names_every_answer_it_was_built_from_with_the_request_that_was_sent(self):
        ran = self.run_pass()
        doc = ran.docs['S91_1']
        seat, row, state = self.portal.seat_of('S91_1'), self.portal.row_of('S91_1'), 2
        combo = f'{state},{seat},{row},2,7'
        asked = [(block['url'].rsplit('/', 1)[-1], block['request']) for block in (doc['source'], *doc['sources'])]
        self.assertEqual(asked[0], ('getMpAndConstCombo', {'method': 'POST', 'body': f'{{"const_combo":"{seat},2,"}}'}))
        self.assertEqual(asked[1:5], [('getStateData', {'method': 'POST', 'body': '{}'}),
                                      ('getTenureData', {'method': 'POST', 'body': '{"uname":"0,0,0,2"}'}),
                                      ('getPieChartLabels', {'method': 'POST', 'body': ''}),
                                      ('getConstituencyData', {'method': 'POST', 'body': f'{{"id":"{state}"}}'})])
        self.assertEqual(asked[5], ('getTilesData', {'method': 'POST', 'body': f'{{"uname":"{combo}"}}'}))
        self.assertEqual([found[1]['body'] for found in asked[6:10]], [f'{combo},{name}' for name in sorted(self.portal.labels.values(), key=list(
            self.portal.labels.values()).index)])
        self.assertEqual(asked[10], ('getTilesReportData', {'method': 'POST', 'body': f'{{"combo":"{combo}","key":"Works Recommended"}}'}))
        self.assertEqual(len(asked), 11)
        for block in (doc['source'], *doc['sources']):
            self.assertEqual((block['publisher'], block['url'].startswith('https://mplads.mospi.gov.in/rest/PreLoginDashboardData/')), ('mospi-mplads', True))
            self.assertRegex(block['sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(ran.sent('getTilesData'), [json.dumps({'uname': f'{s["state"]},{sid},{self.portal.rows[sid][0]["ID"]},2,7'}, separators=(',', ':'))
                                                    for sid, s in sorted(self.portal.seats.items(), key=lambda item: (
                                                        self.portal.states[item[1]['state']]['code'], item[1]['uid']))])

    def test_the_term_is_the_highest_lok_sabha_the_portal_lists(self):
        self.portal.terms.append({'ID': 9, 'CAPTION': '19th Lok Sabha'})
        self.portal.terms.append({'ID': 11, 'CAPTION': 'Rajya Sabha 2026'})
        for works in self.portal.works.values():
            for work in works:
                work['TENURE'] = '19th Lok Sabha'
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        self.assertEqual((ran.docs['S91_1']['data']['loksabha'], ran.docs['S91_1']['data']['term'], ran.set['data']), (
            19, '19th Lok Sabha', {'loksabha': 19, 'term': '19th Lok Sabha'}))
        self.assertTrue(all(json.loads(body)['uname'].endswith(',2,9') for body in ran.sent('getTilesData')))

    def test_a_row_with_nothing_in_the_term_is_listed_as_empty_and_a_second_row_with_works_is_a_second_account(self):
        self.portal.add_row('S91_1', 'Late MEMBER X', works=0)
        other = self.portal.add_row('S91_2', 'FORMER MEMBER Y', works=3)
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        one, two = ran.docs['S91_1']['data'], ran.docs['S91_2']['data']
        self.assertEqual((len(one['accounts']), one['empty']), (1, [{'id': other - 1, 'name': 'Late MEMBER X'}]))
        self.assertEqual([(account['id'], account['name'], len(account['works'])) for account in two['accounts']],
                         [(self.portal.row_of('S91_2'), 'MEMBER 2', 3), (other, 'FORMER MEMBER Y', 3)])
        self.assertEqual((two['empty'], ran.set['parts']['S91_2']['works']), ([], 6))
        counted = ran.report['sets']['fund']['counted']
        self.assertEqual((counted['rows'], counted['accounts'], counted['seats_with_more_than_one_account']), (16, 15, 1))

    def test_a_seat_with_no_account_still_has_its_document_which_says_so(self):
        self.portal.drop_works('U93_1')
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        data = ran.docs['U93_1']['data']
        self.assertEqual((data['accounts'], data['empty']), ([], [{'id': self.portal.row_of('U93_1'), 'name': 'MEMBER 12'}]))
        self.assertEqual((ran.set['parts']['U93_1']['works'], ran.set['failed'], ran.report['sets']['fund']['counted']['seats_with_no_account']), (0, {}, 1))

    def test_a_seat_with_no_member_row_at_all_has_a_document_with_no_account(self):
        self.portal.rows[self.portal.seat_of('U93_2')] = []
        ran = self.run_pass()
        data = ran.docs['U93_2']['data']
        self.assertEqual((ran.ok, data['accounts'], data['empty'], len(ran.docs['U93_2']['sources'])), (True, [], [], 4))

    def test_a_row_with_no_work_and_money_allocated_is_an_account(self):
        row = self.portal.row_of('U93_3')
        self.portal.drop_works('U93_3')
        tiles = self.portal.tiles(row)
        tiles["Allocated Limit for Hon'ble MPs"] = ['\u00a09,80,00,000.00', '\u00a09.80 Crore']
        self.portal.answers[('getTilesData', f'{{"uname":"4,{self.portal.seat_of("U93_3")},{row},2,7"}}')] = (
            200, HEADERS, portal_bytes(tiles))
        ran = self.run_pass()
        (account,) = ran.docs['U93_3']['data']['accounts']
        self.assertEqual((account['tiles']['allocated'], account['works'], account['name_on_works'], account['tenure']), (98000000.0, [], None, None))

    def test_a_work_not_yet_sanctioned_has_no_sanctioned_amount_date_or_stage_made_up(self):
        work = self.portal.works[self.portal.row_of('S92_1')][0]
        del work['SANCTION_AMOUNT']
        work.update(SANCTION_DATE='NA', WORK_STAGE='NA', FLAG=2)
        ran = self.run_pass()
        built = ran.docs['S92_1']['data']['accounts'][0]['works'][0]
        self.assertEqual((built['sanctioned_amount'], built['sanctioned_date'], built['stage']), (None, None, 'NA'))

    def test_text_sent_as_utf8_is_read_as_utf8_and_a_lone_latin1_byte_as_latin1(self):
        work = self.portal.works[self.portal.row_of('S91_1')][0]
        work.update(WORK_DESCRIPTION='BHAGU\u2019S HOUSE to caf\u00e9, \u0917\u093e\u0901\u0935', IDA_NAME='A\u00a0B')
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        built = ran.docs['S91_1']['data']['accounts'][0]['works'][0]
        self.assertEqual((built['description'], built['agency']), ('BHAGU\u2019S HOUSE to caf\u00e9, \u0917\u093e\u0901\u0935', 'A B'))

    def test_the_same_answers_build_the_same_content_whenever_they_are_fetched(self):
        first, second = self.run_pass(), self.run_pass()
        self.assertEqual({uid: found['content'] for uid, found in first.set['parts'].items()},
                         {uid: found['content'] for uid, found in second.set['parts'].items()})
        self.portal.add_works('S92_4')
        third = self.run_pass()
        changed = {uid for uid, found in third.set['parts'].items() if found['content'] != first.set['parts'][uid]['content']}
        self.assertEqual(changed, {'S92_4'})


class OneSeatDoesNotStopAnother(Small):
    def spoil(self, uid, path, change):
        """Answer the seat's own request to `path` with `change`(the real answer), and every other request as it is."""
        row, seat = self.portal.row_of(uid), self.portal.seat_of(uid)

        def changed(doc, body):
            mine = f',{seat},{row},' in body or f'"{seat},2,"' in body
            return change(doc) if mine else doc
        self.portal.changed[path] = changed

    def test_a_request_that_fails_for_one_seat_fails_that_seat_alone(self):
        row, seat = self.portal.row_of('S92_2'), self.portal.seat_of('S92_2')
        self.portal.answers[('getTilesData', f'{{"uname":"3,{seat},{row},2,7"}}')] = (404, {}, b'x' * 777)
        ran = self.run_pass()
        (why,) = self.only_failed(ran, 'S92_2')
        self.assertEqual(why, 'tiles: status 404')
        self.assertEqual(ran.report['requests'], [{'what': 'tiles', 'host': 'mplads.mospi.gov.in', 'status': 404, 'attempts': 1, 'bytes': 777,
                                                   'reason': 'status 404'}])
        self.assertEqual(ran.report['requests_sent']['tiles'], {'sent': 14, 'failed': 1})
        self.assertIn('a seat\'s document could not be built, at tiles: status 404. The rest goes on', ran.log)
        self.assertNotRegex(ran.log, r'S92_2|777')
        self.assertNotIn('S92_2', ran.files)

    def test_a_request_the_host_refuses_for_a_while_is_tried_again_and_the_seat_is_built(self):
        row, seat = self.portal.row_of('S92_2'), self.portal.seat_of('S92_2')
        key, tries = ('getTilesData', f'{{"uname":"3,{seat},{row},2,7"}}'), []
        real = self.portal.answer

        def answer(request):
            if request.path.endswith('getTilesData') and request.body.decode() == key[1] and len(tries) < 2:
                tries.append(1)
                return 503, {}, b'busy'
            return real(request)
        self.portal.answer = answer
        ran = self.run_pass()
        self.only_failed(ran)
        self.assertEqual([wait for wait in ran.sleeps if wait != 1.5], [30, 60])
        self.assertIn('tiles: 200, attempt 3', ran.log)

    def test_works_that_do_not_number_what_the_tile_says_fail_the_seat(self):
        self.spoil('S91_3', 'getTilesReportData', lambda doc: {'Total Works Recommended': json.dumps(json.loads(doc['Total Works Recommended'])[1:])})
        ran = self.run_pass()
        (why,) = self.only_failed(ran, 'S91_3')
        self.assertEqual(why, 'works: the report holds 3 works and the tile says 4')
        self.assertIn('at works: the report and the tile disagree on how many works there are', ran.log)

    def test_a_report_cut_short_of_its_total_row_fails_the_seat(self):
        self.spoil('S91_3', 'getTilesReportData', lambda doc: {'Total Works Recommended': json.dumps(json.loads(doc['Total Works Recommended'])[:-1])})
        (why,) = self.only_failed(self.run_pass(), 'S91_3')
        self.assertIn('does not end in its one Total_Amt row', why)

    def test_a_work_of_another_seat_or_another_term_fails_the_seat(self):
        for field, value, said in (('CONSTITUENCY_ID', 999, 'another seat'), ('TENURE', '17th Lok Sabha', 'another term')):
            with self.subTest(field=field):
                def change(doc, field=field, value=value):
                    rows = json.loads(doc['Total Works Recommended'])
                    rows[0][field] = value
                    return {'Total Works Recommended': json.dumps(rows)}
                self.spoil('S91_5', 'getTilesReportData', change)
                (why,) = self.only_failed(self.run_pass(), 'S91_5')
                self.assertIn(said, why)

    def test_a_work_without_a_field_the_document_is_built_from_fails_the_seat_by_the_fields_name(self):
        def change(doc):
            rows = json.loads(doc['Total Works Recommended'])
            del rows[0]['IDA_NAME'], rows[0]['WORK_STAGE']
            return {'Total Works Recommended': json.dumps(rows)}
        self.spoil('S91_5', 'getTilesReportData', change)
        (why,) = self.only_failed(self.run_pass(), 'S91_5')
        self.assertEqual(why, 'works: a work lacks WORK_STAGE, IDA_NAME')

    def test_tiles_without_a_figure_or_of_another_term_fail_the_seat(self):
        def no_tile(doc):
            return {key: value for key, value in doc.items() if key != 'Works Sanctioned'}

        def not_a_count(doc):
            return dict(doc, **{'Works Recommended': ['many', *doc['Works Recommended'][1:]]})

        def other_term(doc):
            return dict(doc, **{'Current Tenure': [{'ID': 5, 'CAPTION': '17th Lok Sabha'}]})
        for change, said in ((no_tile, "the tile 'Works Sanctioned' is not a count and an amount"),
                             (not_a_count, "the tile 'Works Recommended' is not a count and an amount"),
                             (other_term, "'Current Tenure' does not name the term asked for")):
            with self.subTest(said=said):
                self.spoil('S92_5', 'getTilesData', change)
                (why,) = self.only_failed(self.run_pass(), 'S92_5')
                self.assertEqual(why, f'tiles: {said}')

    def test_a_chart_that_is_another_chart_or_holds_words_fails_the_seat(self):
        for change, said in ((lambda doc: {'drawPie1': dict(next(iter(doc.values())), title='Something Else')}, 'the chart is not the one asked for'),
                             (lambda doc: {'drawPie1': dict(next(iter(doc.values())), Rural='a lot')}, 'a figure that is not a number')):
            with self.subTest(said=said):
                self.spoil('S92_5', 'getgraphdata', change)
                (why,) = self.only_failed(self.run_pass(), 'S92_5')
                self.assertEqual(why, f'chart: {said}')

    def test_an_html_page_or_broken_json_where_json_is_expected_fails_the_seat(self):
        seat = self.portal.seat_of('S92_6')
        for body, said in ((b'<html><body>Session expired</body></html>', 'an HTML page where JSON is expected'), (b'[{"ID": 1, "CAP', 'not JSON where JSON is expected')):
            with self.subTest(said=said):
                self.portal.answers[('getMpAndConstCombo', f'{{"const_combo":"{seat},2,"}}')] = (200, {'Content-Type': 'text/html'}, body)
                ran = self.run_pass()
                (why,) = self.only_failed(ran, 'S92_6')
                self.assertEqual(why, f'member rows: {said} (text/html)')
                self.assertEqual(ran.report['requests'][0]['reason'], said)

    def test_member_rows_that_are_not_ids_and_names_fail_the_seat(self):
        self.spoil('S92_6', 'getMpAndConstCombo', lambda doc: [{'ID': 'x', 'CAPTION': 'MEMBER'}])
        (why,) = self.only_failed(self.run_pass(), 'S92_6')
        self.assertEqual(why, 'member rows: a row whose ID is not a number or whose CAPTION is empty')

    def test_a_state_whose_seats_cannot_be_read_fails_its_seats_and_no_other(self):
        self.portal.answers[('getConstituencyData', '{"id":"3"}')] = (500, {}, b'')
        ran = self.run_pass()
        why = self.only_failed(ran, *SMALL['IN-BB'][1])
        self.assertEqual(set(why), {"no seat of IN-BB is paired: the seats of 'Beta and Gamma' could not be read"})
        self.assertIn('a state\'s seats could not be read: status 500. The rest goes on', ran.log)
        self.assertIn('the seats of some states do not pair with the map\'s, and are left out', ran.log)
        self.assertNotRegex(ran.log, r'IN-BB|Beta')
        self.assertEqual(ran.sent('getMpAndConstCombo').__len__(), 8, 'no request is sent for a seat that is not paired')

    def test_a_state_with_a_seat_the_map_does_not_have_fails_its_seats_and_no_other(self):
        self.portal.seats[self.portal.seat_of('U93_3')]['name'] = 'ZZYX'
        ran = self.run_pass()
        why = self.only_failed(ran, 'U93_1', 'U93_2', 'U93_3')
        self.assertIn("the publisher's ['ZZYX'], the map's ['Delta Islands']", why[0])
        self.assertNotRegex(ran.log, r'ZZYX|Delta')

    def test_after_five_failed_requests_in_a_row_nothing_more_is_sent_and_every_seat_left_is_failed(self):
        self.portal.answers['getMpAndConstCombo'] = (403, {}, b'Forbidden')
        ran = self.run_pass()
        self.assertFalse(ran.ok)
        self.assertEqual(len(ran.sent('getMpAndConstCombo')), 5)
        self.assertEqual((ran.report['failure']['what'], ran.files), ('seats', []))
        self.assertIn('member rows: status 403', ran.report['failure']['reason'])
        self.assertIn('sends nothing more to the host in this run', ran.log)
        self.assertEqual(ran.log.count('could not be built, at'), 5)
        self.assertIn('STOPPED at seats: no seat\'s document could be built', ran.log)

    def test_a_host_that_stops_answering_part_way_leaves_what_was_built_and_fails_the_rest(self):
        seats = sorted(ALL_SMALL, key=lambda uid: (next(code for code, (_, found) in SMALL.items() if uid in found), uid))
        real, seen = self.portal.answer, []

        def answer(request):
            if request.path.endswith('getMpAndConstCombo'):
                seen.append(1)
            return (500, {}, b'') if len(seen) > 6 else real(request)
        self.portal.answer = answer
        ran = self.run_pass()
        self.assertTrue(ran.ok, ran.log)
        self.assertEqual((sorted(ran.docs), sorted(ran.set['failed'])), (sorted(seats[:6]), sorted(seats[6:])))
        self.assertEqual(len(ran.sent('getMpAndConstCombo')), 6 + 5 * 4, 'five requests, each tried four times, then none')
        self.assertEqual(sum('not sent' in why for why in ran.set['failed'].values()), 3)
        self.assertEqual(ran.log.count('sends nothing more to the host in this run'), 1)

    def test_a_document_the_gate_refuses_fails_the_seat(self):
        real = fund.validate

        def refuse(doc, cache):
            return ['source.sha256 does not match the cached copy'] if doc['data']['seat'] == 'S91_2' else real(doc, cache)
        fund.validate = refuse
        self.addCleanup(setattr, fund, 'validate', real)
        ran = self.run_pass()
        (why,) = self.only_failed(ran, 'S91_2')
        self.assertEqual(why, 'gate: refused by the provenance gate: source.sha256 does not match the cached copy')

    def test_the_gate_checks_each_answer_against_the_request_it_answered(self):
        """Two requests to one address with different bodies are two sources: the hash of one does not pass for the other."""
        seen = {}
        real = fund.validate

        def keep(doc, cache):
            seen.setdefault('doc', (json.loads(json.dumps(doc)), {path.name: path.read_bytes() for path in Path(cache).iterdir()}))
            return real(doc, cache)
        fund.validate = keep
        self.addCleanup(setattr, fund, 'validate', real)
        self.run_pass()
        doc, files = seen['doc']
        with tempfile.TemporaryDirectory() as cache:
            for name, data in files.items():
                (Path(cache) / name).write_bytes(data)
            self.assertEqual(validate(doc, cache), [])
            charts = [block for block in doc['sources'] if block['url'].endswith('getgraphdata')]
            charts[0]['sha256'], charts[1]['sha256'] = charts[1]['sha256'], charts[0]['sha256']
            problems = validate(doc, cache)
            self.assertEqual(len(problems), 2)
            self.assertIn('POST', problems[0])


class NothingToBuildOn(Small):
    def stopped(self, what):
        ran = self.run_pass()
        self.assertEqual((ran.ok, ran.index, ran.files, ran.report['failure']['what']), (False, None, [], what))
        self.assertIn(f'STOPPED at {what}', ran.log)
        self.assertIn('Nothing was built', ran.log)
        return ran

    def test_the_states_the_terms_or_the_chart_names_unreadable_stop_the_run(self):
        for path, what, requests in (('getStateData', 'states', 1), ('getTenureData', 'terms', 2), ('getPieChartLabels', 'chart names', 3)):
            with self.subTest(what=what):
                self.portal.answers = {path: (403, {}, b'no')}
                ran = self.stopped(what)
                self.assertEqual((len(ran.requests), ran.report['failure']['status']), (requests, 403))

    def test_no_term_of_the_lok_sabha_stops_the_run(self):
        self.portal.terms = [{'ID': 3, 'CAPTION': 'Rajya Sabha'}]
        self.assertIn('no term is called', self.stopped('terms').report['failure']['reason'])

    def test_a_state_that_cannot_be_placed_on_the_map_stops_the_run_before_any_seat_is_asked_for(self):
        self.portal.states[4]['name'] = 'Elsewhere'
        self.portal.seats[self.portal.seat_of('U93_3')]['name'] = 'ZZYX'
        ran = self.stopped('seats')
        self.assertEqual(ran.sent('getMpAndConstCombo'), [])
        self.assertIn("the publisher's ['Elsewhere'], the map's ['IN-CC']", ran.report['failure']['reason'])
        self.assertNotRegex(ran.log, r'Elsewhere|IN-CC|ZZYX')

    def test_the_runs_own_limit_of_time_fails_the_seats_it_did_not_reach(self):
        ran = self.run_pass(run_limit=60)
        self.assertTrue(ran.ok, ran.log)
        self.assertTrue(ran.docs and ran.set['failed'])
        self.assertTrue(all('leaves no time for it' in why for why in ran.set['failed'].values()))
        self.assertLess(sum(ran.sleeps), 60)


class WhatIsWrittenAndSaid(Small):
    def test_the_report_holds_counts_and_seat_ids_and_no_name_from_a_member_row(self):
        self.portal.add_row('S91_1', 'SHRI MADE UP PERSON', works=2)
        self.portal.answers[('getConstituencyData', '{"id":"4"}')] = (500, {}, b'')
        ran = self.run_pass()
        text = json.dumps(ran.report)
        self.assertNotIn('MADE UP PERSON', text)
        self.assertNotIn('MEMBER', text.replace('member rows', ''))
        self.assertEqual(ran.report['sets']['fund']['built'], 11)
        self.assertEqual(sorted(ran.report['sets']['fund']['failed']), ['U93_1', 'U93_2', 'U93_3'])
        self.assertEqual((ran.report['harvester'], ran.report['ok'], ran.report['failure']), ('fund', True, None))

    def test_the_log_of_a_run_with_failures_names_no_seat_and_holds_no_figure(self):
        self.portal.add_works('S91_1', 37)
        row, seat = self.portal.row_of('S92_2'), self.portal.seat_of('S92_2')
        self.portal.answers[('getTilesReportData', f'{{"combo":"3,{seat},{row},2,7","key":"Works Recommended"}}')] = (502, {}, b'x' * 4321)
        ran = self.run_pass()
        self.only_failed(ran, 'S92_2')
        self.assertNotRegex(ran.log, SEAT_ID)
        counted = ran.report['sets']['fund']['counted']
        for value in {*counted.values(), 37, 4321, len(ran.requests)} - {0, 1, 2, 3, 4}:
            self.assertNotRegex(re.sub(r'attempt \d+|\d+ attempts?|attempt \d+ of \d+ in \d+ s|status \d+', '', ran.log), rf'(?<![0-9A-Za-z]){value}(?![0-9A-Za-z])')
        self.assertNotRegex(ran.log, r'\d bytes')
        self.assertIn('Some seats\' documents could not be built: the alert issue says which and why', ran.log)

    def test_index_json_names_the_set_its_sources_and_the_commit_and_no_seat_twice(self):
        ran = self.run_pass()
        self.assertEqual((ran.index['schema'], ran.index['documents'], ran.index['unbuilt'], sorted(ran.index['sets'])), ('mp/v1', {}, {}, ['fund']))
        self.assertEqual(ran.index['harvester'], {'commit': 'c' * 40, 'run': 'https://github.com/o/r/actions/runs/7'})
        found = ran.set
        self.assertEqual([found['source']['url'].rsplit('/', 1)[-1], *[block['url'].rsplit('/', 1)[-1] for block in found['sources']]],
                         ['getStateData', 'getTenureData', 'getPieChartLabels'])
        self.assertEqual(sets.check_set('fund', found), [])
        for uid, entry in found['parts'].items():
            self.assertEqual(sorted(entry), sorted(sets.PART_KEYS))

    def test_the_command_refuses_a_directory_that_is_not_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'x').write_text('')
            self.assertEqual(fund.main(['--out', tmp]), 2)


class NeverAsked(Exception):
    pass


class Asked:
    """A fetcher that sends nothing: it notes what it was asked to fetch, and fails the request."""
    client = 'a test'

    def __init__(self):
        self.urls = []

    def fetch(self, url, body=None, headers=None):
        self.urls.append(url)
        raise FetchFailed('a host', url, 'not sent by this test')


WORKFLOW_ENV = {**ENV, 'GITHUB_ACTIONS': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted',
                'GITHUB_WORKFLOW_REF': 'o/r/.github/workflows/harvest-fund.yml@refs/heads/main'}


class OnlyTheWorkflowsJobAsksThePortal(unittest.TestCase):
    """No request of these tests leaves the machine: the fetcher they hand over sends nothing."""

    def run_with(self, env, base=fund.FUND, **more):
        fetcher, said = Asked(), []
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / 'report.json'
            ok = fund.harvest(Path(tmp) / 'out', report=report, fetcher=fetcher, base=base, say=said.append, env=env, **more)
            return ok, fetcher.urls, '\n'.join(said), json.loads(report.read_text()), (Path(tmp) / 'out').exists()

    def test_the_portal_is_the_host_the_pass_asks_unless_it_is_given_another(self):
        self.assertEqual((fund.FUND, fund.WORKFLOW), ('https://mplads.mospi.gov.in', 'harvest-fund.yml'))
        self.assertTrue((REPO / '.github' / 'workflows' / fund.WORKFLOW).is_file())

    def test_run_anywhere_else_it_asks_the_portal_nothing_and_says_why(self):
        for env, lacks in (
                ({}, 'GITHUB_ACTIONS is not "true"; RUNNER_ENVIRONMENT is not "github-hosted"; GITHUB_WORKFLOW_REF does not name harvest-fund.yml'),
                (ENV, 'GITHUB_ACTIONS is not "true"'),
                ({**WORKFLOW_ENV, 'GITHUB_ACTIONS': 'false'}, 'GITHUB_ACTIONS is not "true"'),
                ({**WORKFLOW_ENV, 'RUNNER_ENVIRONMENT': 'self-hosted'}, 'RUNNER_ENVIRONMENT is not "github-hosted"'),
                # another workflow of this repository, a pull request's check among them
                ({**WORKFLOW_ENV, 'GITHUB_WORKFLOW_REF': 'o/r/.github/workflows/ci.yml@refs/pull/9/merge'}, 'GITHUB_WORKFLOW_REF does not name harvest-fund.yml'),
                ({**WORKFLOW_ENV, 'GITHUB_WORKFLOW_REF': 'o/r/.github/workflows/harvest-parliament.yml@refs/heads/main'}, 'GITHUB_WORKFLOW_REF does not name harvest-fund.yml'),
                ({**WORKFLOW_ENV, 'GITHUB_WORKFLOW_REF': 'o/r/.github/workflows/not-harvest-fund.yml@refs/heads/main'}, 'GITHUB_WORKFLOW_REF does not name harvest-fund.yml')):
            with self.subTest(lacks=lacks, env=sorted(env)):
                ok, asked, log, report, wrote = self.run_with(env)
                self.assertEqual((ok, asked, wrote), (False, [], False))
                self.assertEqual(report['failure']['what'], 'the guard on who may ask the host')
                self.assertIn(f'may ask mplads.mospi.gov.in, and this is not it: {lacks}', report['failure']['reason'])
                self.assertIn('REFUSED: only the job of harvest-fund.yml on a GitHub-hosted runner may ask mplads.mospi.gov.in', log)
                self.assertIn('Nothing was asked and nothing was built.', log)
                self.assertEqual(report['requests_sent'], {})

    def test_the_guard_is_before_the_fetcher_is_made(self):
        # the command as a person or a check would run it: no fetcher handed over, so a real one would be made
        with mock.patch.object(fund, 'PoliteFetcher', side_effect=NeverAsked('a fetcher was made')), tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {}, clear=True), mock.patch('builtins.print') as printed:
            self.assertEqual(fund.main(['--out', str(Path(tmp) / 'out'), '--report', str(Path(tmp) / 'report.json')]), 1)
            self.assertIn('REFUSED', printed.call_args.args[0])
            self.assertFalse((Path(tmp) / 'out').exists())

    def test_the_fetcher_it_makes_names_the_same_workflow_so_the_shared_guard_lets_that_job_ask(self):
        made = []

        class Noted(Asked):
            def __init__(self, **kwargs):
                super().__init__()
                made.append(kwargs.get('workflow'))

        with mock.patch.object(fund, 'PoliteFetcher', Noted), tempfile.TemporaryDirectory() as tmp:
            fund.harvest(Path(tmp) / 'out', say=lambda line: None, env=WORKFLOW_ENV)
        self.assertEqual(made, ['.github/workflows/harvest-fund.yml'])

    def test_any_host_that_is_not_this_machine_is_refused_the_same_way(self):
        for base in ('https://sansad.in', 'https://example.org', 'http://10.0.0.7:8080', 'https://mplads.mospi.gov.in.example.org'):
            ok, asked, log, report, _ = self.run_with(ENV, base=base)
            self.assertEqual((ok, asked), (False, []), base)

    def test_the_workflows_own_job_on_a_github_runner_may_ask(self):
        ok, asked, log, report, _ = self.run_with(WORKFLOW_ENV)
        # it got as far as asking: the first request is the portal's list of states, which this test's fetcher did not send
        self.assertEqual(asked, ['https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getStateData'])
        self.assertEqual((ok, report['failure']['what']), (False, 'states'))
        self.assertNotIn('REFUSED', log)

    def test_a_stand_in_on_this_machine_is_asked_whoever_runs_it(self):
        self.assertIsNone(fund.may_not_ask('http://127.0.0.1:8123/', {}))
        self.assertIsNone(fund.may_not_ask('http://localhost:8123/', {}))
        self.assertIsNone(fund.may_not_ask('http://[::1]:8123/', {}))
        self.assertIsNotNone(fund.may_not_ask('http://127.0.0.1.example.org/', {}))


if __name__ == '__main__':
    unittest.main()
