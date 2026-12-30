"""The daily check (harvest/parliament.py), the seat directory (harvest/seatmatch.py) and the documents (harvest/mpdocs.py).

    python3 -m unittest discover -s tools -p 'test_*.py'

sansad.in is a stand-in server on this machine (tools/mp_standin.py): the
answers are made up in the shapes the host gave on 2026-12-29, for the seats of
the atlas's own map. Nothing is sent to a real host, and no real member is in
these tests.

What they cannot show: that sansad.in answers a GitHub runner, and that its
list still has the shape of that day. Only the scheduled run shows those; a
changed shape stops the run by name, which these tests do show.
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import mpdocs, parliament, seatmatch  # noqa: E402
from harvest.politefetch import client_string  # noqa: E402
from harvest.validate import validate  # noqa: E402
from mp_standin import DAILY, MEMBERS_PATH, QUIET_DAY, SESSIONS_PATH, MemberList  # noqa: E402
from standin import run_off_the_runner  # noqa: E402

PERSONAL = ('Made Up Road', '110001', '011-00000000', '0000000000', 'example.org', '01 Jan 1970', 'Married', 'x.jpg')


def run(lists, today=QUIET_DAY, published='everything', full=False, **fetcher_settings):
    """One run against the stand-in: (ok, {kind: document}, index, report, what was printed, the requests, the files).

    As it is, the daily check alone: a day on which nothing sits, and a manifest in which every member's questions
    and every register are published already. `published=None` is a bucket with nothing in it."""
    said = []
    with tempfile.TemporaryDirectory() as tmp, lists.served(**fetcher_settings) as (fetcher, host):
        out, report = Path(tmp) / 'out', Path(tmp) / 'report.json'
        ok = parliament.harvest(out, report=report, fetcher=fetcher, say=said.append, today=today, full=full,
                                published=lists.published() if published == 'everything' else published,
                                env={'GITHUB_SHA': 'c' * 40, 'GITHUB_SERVER_URL': 'https://github.com',
                                     'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '7'})
        index = json.loads((out / mpdocs.INDEX).read_text()) if (out / mpdocs.INDEX).exists() else None
        docs = {kind: json.loads((out / mpdocs.filename(found['key'])).read_text()) for kind, found in (index or {}).get('documents', {}).items()}
        files = sorted(str(p.relative_to(out)) for p in out.rglob('*') if p.is_file()) if out.exists() else []
        lists.sleeps = fetcher.sleeps
        return ok, docs, index, json.loads(report.read_text()), '\n'.join(said), list(host.requests), files


class TheSeatDirectory(unittest.TestCase):
    OURS = {
        'IN-AA': {'names': ['Alpha Pradesh', 'Alpha'], 'seats': {'A_1': 'North Town', 'A_2': 'Gauhati', 'A_3': 'Kaziranga (ex Kaliabor)'}},
        'IN-BB': {'names': ['Beta & Gamma'], 'seats': {'B_1': 'Riverside (SC)', 'B_2': 'Hill-Top'}},
        'IN-CC': {'names': ['Delhi'], 'seats': {'C_1': 'East', 'C_2': 'West'}},
    }

    def test_states_pair_by_name_then_by_their_set_of_seats(self):
        found = seatmatch.pair({'ALPHA PRADESH': ['North Town', 'Gauhati', 'Kaziranga'], 'Beta and Gamma': ['Riverside', 'Hill Top'],
                                'NCT of the Capital': ['West', 'East']}, self.OURS)
        self.assertEqual({code: state['how'] for code, state in found['states'].items()}, {'IN-AA': 'name', 'IN-BB': 'name', 'IN-CC': 'seats'})
        self.assertEqual(found['states']['IN-CC']['name'], 'NCT of the Capital')

    def test_a_state_is_not_paired_for_being_the_last_one_left(self):
        with self.assertRaises(seatmatch.Unmatched) as stopped:
            seatmatch.pair({'Alpha': ['North Town', 'Gauhati', 'Kaziranga'], 'Beta & Gamma': ['Riverside', 'Hill Top'],
                            'Somewhere Renamed': ['Eastern', 'Western']}, self.OURS)
        self.assertIn("the publisher's ['Somewhere Renamed'], the map's ['IN-CC']", str(stopped.exception))

    def test_a_seat_is_not_paired_for_being_the_last_one_left(self):
        with self.assertRaises(seatmatch.Unmatched) as stopped:
            seatmatch.pair({'Goa': ['North Goa', 'Zzyx']}, {'IN-GA': {'names': ['Goa'], 'seats': {'S05_1': 'North Goa', 'S05_2': 'South Goa'}}})
        self.assertIn("the publisher's ['Zzyx'], the map's ['South Goa']", str(stopped.exception))

    def test_two_states_that_cannot_be_told_apart_stop_it(self):
        with self.assertRaises(seatmatch.Unmatched) as stopped:
            seatmatch.pair({'Alpha': ['North Town', 'Gauhati', 'Kaziranga'], 'New Name One': ['Riverside', 'Hill'], 'New Name Two': ['East', 'W']}, self.OURS)
        self.assertIn('states not paired', str(stopped.exception))

    def test_seats_pair_by_name_ignoring_case_punctuation_and_bracketed_notes(self):
        found = seatmatch.pair({'Alpha': ['NORTH TOWN', 'Gauhati', 'Kaziranga'], 'Beta & Gamma': ['Riverside', 'Hill Top'], 'Delhi': ['East', 'West']}, self.OURS)
        self.assertEqual({uid: seat['how'] for uid, seat in found['seats'].items()}, dict.fromkeys(('A_1', 'A_2', 'A_3', 'B_1', 'B_2', 'C_1', 'C_2'), 'exact'))
        self.assertEqual(found['seats']['B_1'], {'state': 'IN-BB', 'name': 'Riverside (SC)', 'theirs': 'Riverside', 'how': 'exact'})

    def test_a_seat_spelled_another_way_pairs_when_it_is_clearly_the_closest(self):
        found = seatmatch.pair({'Alpha': ['North Town', 'Guwahati', 'Kaziranga'], 'Beta & Gamma': ['Riverside', 'Hill Top'], 'Delhi': ['East', 'West']}, self.OURS)
        self.assertEqual(found['seats']['A_2'], {'state': 'IN-AA', 'name': 'Gauhati', 'theirs': 'Guwahati', 'how': 'spelling'})

    def test_a_seat_that_is_not_clearly_one_of_the_maps_stops_it(self):
        # two seats of the list are each as like "East" as "West": nothing says which is which
        with self.assertRaises(seatmatch.Unmatched) as stopped:
            seatmatch.pair({'Alpha': ['North Town', 'Gauhati', 'Kaziranga'], 'Beta & Gamma': ['Riverside', 'Hill Top'], 'Delhi': ['Xest', 'Yest']}, self.OURS)
        self.assertIn('IN-CC', str(stopped.exception))
        self.assertIn('seats not paired', str(stopped.exception))

    def test_a_seat_too_many_or_too_few_stops_it(self):
        for seats in (['East'], ['East', 'West', 'Centre'], ['East', 'East']):
            with self.assertRaises(seatmatch.Unmatched):
                seatmatch.pair({'Alpha': ['North Town', 'Gauhati', 'Kaziranga'], 'Beta & Gamma': ['Riverside', 'Hill Top'], 'Delhi': seats}, self.OURS)

    def test_the_atlas_map_has_543_seats_in_36_states_each_with_its_own_id(self):
        ours = seatmatch.map_states(REPO / 'data')
        seats = [uid for state in ours.values() for uid in state['seats']]
        self.assertEqual((len(ours), len(seats), len(set(seats))), (36, 543, 543))

    def test_the_spellings_sansad_used_on_2026_12_29_pair_with_every_seat_of_the_map(self):
        lists = MemberList()
        theirs = {}
        for row in lists.rows:
            theirs.setdefault(row['stateName'], []).append(row['constName'])
        found = seatmatch.pair(theirs, lists.map)
        self.assertEqual(sorted(found['seats']), sorted(uid for state in lists.map.values() for uid in state['seats']))
        self.assertEqual({code: state['name'] for code, state in found['states'].items() if state['how'] != 'name'},
                         {'IN-KL': 'Keralam', 'IN-DL': 'NCT of Delhi'})
        self.assertEqual({uid: (seat['name'], seat['theirs']) for uid, seat in found['seats'].items() if seat['how'] != 'exact'},
                         {'S03_5': ('Gauhati', 'Guwahati'), 'U07_1': ('Pondicherry', 'Puducherry'), 'U01_1': ('Andaman & Nicobar', 'Andaman and Nicobar Islands')})


class TheDocuments(unittest.TestCase):
    SOURCE = {'publisher': 'sansad', 'url': 'https://sansad.in/api_ls/member', 'sha256': 'a' * 64, 'fetched_at': '2026-12-30T21:17:05Z'}

    def test_the_content_hash_is_of_the_facts_and_not_of_when_they_were_fetched(self):
        one = mpdocs.document('roster', self.SOURCE, {'seats': {'S01_1': 1}})
        later = mpdocs.document('roster', dict(self.SOURCE, sha256='b' * 64, fetched_at='2026-12-31T21:17:05Z'), {'seats': {'S01_1': 1}})
        other = mpdocs.document('roster', self.SOURCE, {'seats': {'S01_1': 2}})
        self.assertEqual(mpdocs.content_hash(one), mpdocs.content_hash(later))
        self.assertNotEqual(mpdocs.content_hash(one), mpdocs.content_hash(other))
        self.assertNotEqual(mpdocs.content_hash(one), mpdocs.content_hash(dict(one, kind='seats')))

    def test_a_documents_name_is_the_hash_of_its_bytes_so_two_documents_never_share_one(self):
        one = mpdocs.document('roster', self.SOURCE, {'seats': {}})
        later = mpdocs.document('roster', dict(self.SOURCE, fetched_at='2026-12-31T21:17:05Z'), {'seats': {}})
        stored, found = mpdocs.entry(one)
        self.assertEqual(found['key'], f'data/mp/v1/roster.{mpdocs.sha256(stored)[:12]}.json')
        self.assertNotEqual(found['key'], mpdocs.entry(later)[1]['key'])
        self.assertEqual(mpdocs.check_entry('roster', found, stored), [])

    def test_bytes_that_are_not_the_ones_an_entry_names_are_refused(self):
        stored, found = mpdocs.entry(mpdocs.document('roster', self.SOURCE, {'seats': {}}))
        self.assertTrue(mpdocs.check_entry('roster', found, stored + b' '))
        self.assertTrue(mpdocs.check_entry('seats', found, stored))
        self.assertTrue(mpdocs.check_entry('roster', dict(found, key='data/mp/v1/../roster.000000000000.json'), stored))
        self.assertTrue(mpdocs.check_entry('roster', dict(found, key='data/state-legislation/roster.' + found['sha256'][:12] + '.json'), stored))
        self.assertTrue(mpdocs.check_entry('roster', dict(found, content='0' * 64), stored))
        self.assertTrue(mpdocs.check_entry('roster', {k: v for k, v in found.items() if k != 'sha256'}))

    def test_a_kept_manifests_name_is_a_time_and_nothing_else(self):
        self.assertEqual(mpdocs.kept_manifest_key('20261230T211700Z'), 'data/mp/v1/manifests/20261230T211700Z.json')
        for bad in ('', '../manifest', '2026-12-30', '20261230T211700Z/../../x'):
            with self.assertRaises(ValueError):
                mpdocs.kept_manifest_key(bad)


class TheDailyCheck(unittest.TestCase):
    def test_it_makes_four_requests_to_sansad_one_at_a_time_named_honestly(self):
        ok, docs, index, report, said, requests, files = run(MemberList())
        self.assertTrue(ok, said)
        self.assertEqual([(r.method, r.path.split('?')[0]) for r in requests], [('GET', path) for path in DAILY])
        self.assertEqual({r.headers['user-agent'] for r in requests}, {client_string()})
        self.assertEqual(client_string(), 'Election Atlas (+https://akshayprabhakant.com/elections/)')
        self.assertIn('loksabha=18', requests[1].path)        # the highest Lok Sabha the first answer lists, not a number written here
        self.assertEqual([r['what'] for r in report['requests']], ['sessions', 'members', 'bills', 'question-total'])
        self.assertIn('no pass: nothing calls for one', said)
        self.assertEqual({r['host'] for r in report['requests']}, {'sansad.in'})

    def test_the_gap_between_the_requests_is_the_polite_one(self):
        lists = MemberList()
        self.assertTrue(run(lists)[0])
        self.assertEqual(lists.sleeps, [1.5, 1.5, 1.5])

    def test_it_builds_five_documents_that_pass_the_provenance_gate(self):
        ok, docs, index, report, said, requests, files = run(MemberList())
        self.assertEqual(sorted(docs), ['bills', 'question-total', 'roster', 'seats', 'sessions'])
        self.assertEqual(len(files), 6)
        for kind, doc in docs.items():
            self.assertEqual((doc['schema'], doc['kind'], doc['provenance']), ('mp/v1', kind, 'published'))
            self.assertEqual(validate(doc), [])
            self.assertEqual(doc['source']['publisher'], 'sansad')
            self.assertEqual(mpdocs.content_hash(doc), index['documents'][kind]['content'])
        self.assertTrue(docs['roster']['source']['url'].startswith('https://sansad.in/api_ls/member?'))
        self.assertEqual(docs['seats']['source'], docs['roster']['source'])
        self.assertTrue(docs['sessions']['source']['url'].startswith('https://sansad.in/api_ls/business/getAllLoksabhaAndSession'))
        self.assertEqual(index['harvester'], {'commit': 'c' * 40, 'run': 'https://github.com/o/r/actions/runs/7'})

    def test_a_documents_source_hash_is_the_hash_of_the_answer_that_was_fetched(self):
        lists = MemberList()
        ok, docs, *_ = run(lists)
        self.assertEqual(docs['roster']['source']['sha256'], mpdocs.sha256(lists.body(MEMBERS_PATH)[2]))
        self.assertEqual(docs['sessions']['source']['sha256'], mpdocs.sha256(lists.body(SESSIONS_PATH)[2]))

    def test_the_roster_has_every_seat_of_the_map_with_its_sitting_member_and_party(self):
        lists = MemberList()
        ok, docs, *_ = run(lists)
        seats = docs['roster']['data']['seats']
        self.assertEqual(sorted(seats), sorted(uid for state in lists.map.values() for uid in state['seats']))
        self.assertEqual(len(seats), 543)
        row = lists.of('S24_64')[0]
        self.assertEqual(seats['S24_64'], {'sitting': {'mpsno': row['mpsno'], 'name': f'Member {row["lastName"].strip()}',
                                                       'party': {'short': row['partySname'], 'name': row['partyFname']}}, 'others': []})
        self.assertEqual(docs['roster']['data']['loksabha'], 18)

    def test_a_name_is_the_lists_first_and_last_name_single_spaced_with_no_title(self):
        lists = MemberList()
        row = lists.of('S03_5')[0]
        row.update(initial='Dr.', firstName=' D  K', lastName='Madeup ')
        ok, docs, *_ = run(lists)
        self.assertEqual(docs['roster']['data']['seats']['S03_5']['sitting']['name'], 'D K Madeup')

    def test_a_seat_whose_member_died_or_resigned_has_no_sitting_member_and_keeps_the_lists_word(self):
        lists = MemberList()
        died, resigned = lists.of('S15_1')[0], lists.of('U08_2')[0]
        lists.vacate('S15_1', 'Died')
        lists.vacate('U08_2', 'Resigned')
        ok, docs, index, report, said, *_ = run(lists)
        self.assertTrue(ok, said)
        seats = docs['roster']['data']['seats']
        self.assertEqual(seats['S15_1'], {'sitting': None, 'others': [{'mpsno': died['mpsno'], 'name': f'Member {died["lastName"].strip()}', 'status': 'Died'}]})
        self.assertEqual(seats['U08_2']['others'][0]['status'], 'Resigned')
        self.assertEqual(index['documents']['roster']['floors'], [{'id': 'sitting-members', 'value': 541, 'floor': 500, 'passed': True}])

    def test_after_a_by_election_the_new_member_sits_and_the_old_one_is_kept_as_the_list_has_them(self):
        lists = MemberList()
        old = lists.of('S03_9')[0]['mpsno']
        new = lists.seat_new_member('S03_9', 'Resigned')
        ok, docs, *_ = run(lists)
        seat = docs['roster']['data']['seats']['S03_9']
        self.assertEqual(seat['sitting']['mpsno'], new['mpsno'])
        self.assertEqual(seat['sitting']['name'], 'Member New')
        self.assertEqual([(other['mpsno'], other['status']) for other in seat['others']], [(old, 'Resigned')])

    def test_who_sits_is_decided_by_the_lists_status_and_member_number_never_by_a_name(self):
        lists = MemberList()
        old = lists.of('S03_9')[0]
        new = lists.seat_new_member('S03_9', 'Died')
        new.update(firstName=old['firstName'], lastName=old['lastName'])        # the same name as the member who died
        ok, docs, *_ = run(lists)
        seat = docs['roster']['data']['seats']['S03_9']
        self.assertEqual((seat['sitting']['mpsno'], seat['others'][0]['mpsno']), (new['mpsno'], old['mpsno']))

    def test_no_document_and_no_line_printed_holds_anything_personal_from_a_members_row(self):
        with tempfile.TemporaryDirectory() as tmp, MemberList().served() as (fetcher, host):
            said = []
            self.assertTrue(parliament.harvest(Path(tmp) / 'out', report=Path(tmp) / 'report.json', fetcher=fetcher, say=said.append, env={}))
            written = b''.join(path.read_bytes() for path in Path(tmp).rglob('*') if path.is_file()).decode('utf-8')
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['out', 'report.json'])
        for secret in PERSONAL:
            self.assertNotIn(secret, written)
            self.assertNotIn(secret, '\n'.join(said))
        self.assertNotIn('Member', '\n'.join(said))          # a log line never names a member

    def test_the_report_names_no_member(self):
        ok, docs, index, report, said, *_ = run(MemberList())
        self.assertNotIn('Member', json.dumps(report))
        self.assertNotIn('Member', said)

    def test_the_seat_directory_says_how_each_seat_was_paired(self):
        ok, docs, *_ = run(MemberList())
        data = docs['seats']['data']
        self.assertEqual(data['states']['IN-KL'], {'sansad': {'name': 'Keralam', 'how': 'seats'}})
        self.assertEqual(data['seats']['S03_5'], {'state': 'IN-AS', 'name': 'Gauhati', 'sansad': {'name': 'Guwahati', 'how': 'spelling'}})
        self.assertEqual(len(data['seats']), 543)

    def test_the_sessions_document_has_the_latest_lok_sabhas_sessions_with_dates_in_order(self):
        ok, docs, *_ = run(MemberList())
        self.assertEqual(docs['sessions']['data'], {'loksabha': 18, 'sessions': [
            {'number': 8, 'periods': ['20/07/2026 to 13/08/2026', '30/11/2026 to 03/12/2026'], 'dates': ['2026-07-20', '2026-11-30', '2026-12-03']},
            {'number': 9, 'periods': ['21/12/2026 to 30/12/2026'], 'dates': ['2026-12-21', '2026-12-24', '2026-12-30']}]})

    def test_the_same_list_on_another_day_builds_the_same_content(self):
        lists = MemberList()
        first = run(lists)[2]['documents']
        with tempfile.TemporaryDirectory() as tmp, lists.served() as (fetcher, host):
            parliament.harvest(Path(tmp) / 'out', fetcher=fetcher, say=lambda line: None, env={},
                               wall=lambda: dt.datetime(2027, 1, 5, 21, 17, tzinfo=dt.timezone.utc))
            later = json.loads((Path(tmp) / 'out' / mpdocs.INDEX).read_text())['documents']
        for kind in first:
            self.assertEqual(first[kind]['content'], later[kind]['content'])
            self.assertNotEqual(first[kind]['key'], later[kind]['key'])     # other bytes (the fetch time), so another name
        self.assertEqual(later['roster']['fetched_at'], '2027-01-05T21:17:00Z')

    def test_a_sitting_member_whose_party_the_list_leaves_blank_is_in_the_roster_with_a_blank_party(self):
        for blank in (None, '', ' '):
            lists = MemberList()
            lists.of('S03_9')[0].update(partySname=blank, partyFname=blank)
            ok, docs, *_ = run(lists)
            self.assertTrue(ok)
            self.assertEqual(docs['roster']['data']['seats']['S03_9']['sitting']['party'], {'short': '', 'name': ''})

    def test_sessions_that_cannot_be_built_leave_the_roster_and_the_seats_built_and_say_why(self):
        def no_date(latest):
            latest['sessions'][0]['dates'].append('2026-12-03')

        def no_period(latest):
            del latest['sessions'][0]['sessionPeriod']

        def twice(latest):
            latest['sessions'][1]['sessionNo'] = latest['sessions'][0]['sessionNo']

        def no_number(latest):
            latest['sessions'][0]['sessionNo'] = '\u00b2'

        def no_sessions(latest):
            del latest['sessions']
        want = run(MemberList())[2]['documents']
        for spoil, why in ((no_date, 'not dd/mm/yyyy'), (no_period, 'lacks sessionNo, sessionPeriod or dates'), (twice, 'two sessions with one number'),
                           (no_number, 'a session whose number'), (no_sessions, 'no list of sessions')):
            with self.subTest(spoil=spoil.__name__):
                lists = MemberList()
                spoil(lists.sessions[1])
                ok, docs, index, report, said, requests, files = run(lists)
                self.assertTrue(ok, said)
                self.assertEqual((sorted(docs), len(files), len(requests)), (['bills', 'roster', 'seats'], 4, 4))
                self.assertEqual({kind: found['content'] for kind, found in index['documents'].items()}, {kind: want[kind]['content'] for kind in ('bills', 'roster', 'seats')})
                self.assertIn('no pass: the sessions could not be read', said)
                self.assertEqual(list(index['unbuilt']), ['sessions'])
                self.assertIn(why, index['unbuilt']['sessions'])
                self.assertEqual((report['unbuilt'], report['failure']), (index['unbuilt'], None))
                self.assertIn('the sessions document cannot be built', said)

    def test_a_roster_under_its_floor_is_built_and_marked_for_the_publisher_to_hold(self):
        lists = MemberList()
        for uid in sorted(uid for state in lists.map.values() for uid in state['seats'])[:50]:
            lists.vacate(uid, 'Resigned')
        ok, docs, index, report, said, *_ = run(lists)
        self.assertTrue(ok)
        self.assertEqual(index['documents']['roster']['floors'], [{'id': 'sitting-members', 'value': 493, 'floor': 500, 'passed': False}])
        self.assertEqual(report['documents']['roster']['floors'][0]['passed'], False)


class WhatStopsTheDailyCheck(unittest.TestCase):
    """Each of these builds nothing: no document, no index."""

    def stopped(self, lists, what, reason, **fetcher_settings):
        ok, docs, index, report, said, requests, files = run(lists, **fetcher_settings)
        self.assertFalse(ok)
        self.assertEqual((docs, index, files), ({}, None, []))
        self.assertEqual(report['failure']['what'], what)
        self.assertIn(reason, report['failure']['reason'])
        self.assertIn('Nothing was built', said)
        return report, requests

    def test_a_block_stops_at_once_with_no_retry_and_no_second_request(self):
        lists = MemberList()
        lists.answers[SESSIONS_PATH] = (403, {'Content-Type': 'text/html'}, b'<html>Forbidden</html>')
        report, requests = self.stopped(lists, 'sessions', '403')
        self.assertEqual(len(requests), 1)
        self.assertEqual(report['failure']['status'], 403)

    def test_a_server_error_is_retried_three_times_with_the_stated_waits_then_stops(self):
        lists = MemberList()
        lists.answers[MEMBERS_PATH] = (503, {}, b'busy')
        report, requests = self.stopped(lists, 'members', '503')
        self.assertEqual([r.path.split('?')[0] for r in requests], [SESSIONS_PATH] + [MEMBERS_PATH] * 4)
        self.assertEqual(lists.sleeps, [1.5, 30, 60, 120])
        self.assertEqual(report['requests'][1]['attempts'], 4)

    def test_an_html_page_where_json_is_expected_stops_it(self):
        lists = MemberList()
        lists.answers[MEMBERS_PATH] = (200, {'Content-Type': 'text/html'}, b'<!DOCTYPE html><html>Please wait</html>')
        self.stopped(lists, 'members', 'an HTML page where JSON is expected')

    def test_a_member_row_without_a_field_the_roster_is_built_from_stops_it_by_the_fields_name(self):
        for field in parliament.MEMBER_FIELDS:
            lists = MemberList()
            del lists.rows[7][field]
            self.stopped(lists, 'members', f'a row lacks {field}')

    def test_a_list_with_more_rows_than_the_one_page_read_stops_it(self):
        lists = MemberList()
        doc = json.loads(lists.body(MEMBERS_PATH)[2])
        doc['metaDatasDto'].update(totalElements=700, totalPages=2)
        lists.answers[MEMBERS_PATH] = (200, {'Content-Type': 'application/json'}, json.dumps(doc).encode())
        self.stopped(lists, 'members', 'more rows than the one page read')

    def test_an_empty_list_stops_it(self):
        lists = MemberList()
        lists.rows.clear()
        self.stopped(lists, 'seats', 'states not paired')

    def test_a_seat_missing_from_the_list_stops_it_and_names_the_state(self):
        lists = MemberList()
        lists.rows.remove(lists.of('S24_64')[0])
        report, _ = self.stopped(lists, 'seats', 'the publisher lists 79 seats and the map has 80')
        self.assertIn('IN-UP', report['failure']['reason'])

    def test_a_seat_the_map_does_not_have_stops_it(self):
        lists = MemberList()
        lists.rows.append(dict(lists.of('S24_64')[0], mpsno=9999, constName='Nowhere Nagar'))
        self.stopped(lists, 'seats', 'the publisher lists 81 seats and the map has 80')

    def test_two_sitting_members_for_one_seat_stop_it(self):
        lists = MemberList()
        lists.rows.append(dict(lists.of('S24_64')[0], mpsno=9999))
        self.stopped(lists, 'roster', 'seat S24_64 has two sitting members')

    def test_two_rows_with_one_member_number_stop_it(self):
        lists = MemberList()
        lists.rows[3]['mpsno'] = lists.rows[4]['mpsno']
        self.stopped(lists, 'members', 'two rows with one member number')

    def test_a_session_list_that_does_not_give_the_lok_sabhas_number_stops_it_before_the_member_list_is_asked_for(self):
        for sessions, why in (([], 'not a list of Lok Sabhas'), ({'loksabha': 18}, 'not a list of Lok Sabhas'), ([{'sessions': []}], 'lacks loksabha'),
                              ([{'loksabha': 17, 'sessions': []}, {'loksabha': 'eighteen', 'sessions': []}], 'a loksabha that is not a number')):
            with self.subTest(sessions=sessions):
                lists = MemberList()
                lists.sessions = sessions
                report, requests = self.stopped(lists, 'sessions', why)
                self.assertEqual(len(requests), 1)

    def test_a_seat_name_the_map_does_not_know_stops_it_though_it_is_the_last_one_left(self):
        lists = MemberList()
        lists.of('S05_2')[0]['constName'] = 'Zzyx'
        self.stopped(lists, 'seats', "the publisher's ['Zzyx'], the map's ['South Goa']")

    def test_a_document_whose_source_is_not_the_answer_fetched_is_refused_by_the_gate(self):
        doc = mpdocs.document('roster', {'publisher': 'sansad', 'url': 'https://sansad.in/api_ls/member', 'sha256': 'a' * 64,
                                         'fetched_at': '2026-12-30T21:17:05Z'}, {'seats': {}})
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / 'cache'
            cache.mkdir()
            with self.assertRaises(parliament.Stopped) as none_cached:
                parliament.write([(doc, [])], {}, Path(tmp) / 'out', cache, {}, 'now')
            self.assertIn('no cached copy', str(none_cached.exception))
            parliament.cache_path(cache, doc['source']['url']).write_bytes(b'other bytes')
            with self.assertRaises(parliament.Stopped) as other_bytes:
                parliament.write([(doc, [])], {}, Path(tmp) / 'out', cache, {}, 'now')
            self.assertIn('does not match the cached copy', str(other_bytes.exception))
            self.assertEqual(list((Path(tmp) / 'out').glob('*.json')), [])

    def test_a_publisher_that_is_not_allow_listed_is_refused_by_the_gate(self):
        with tempfile.TemporaryDirectory() as tmp, MemberList().served() as (fetcher, host):
            said = []
            ok = parliament.harvest(Path(tmp) / 'out', fetcher=fetcher, say=said.append, env={}, publisher='somebody-else')
            self.assertFalse(ok)
            self.assertIn('not on the allow-list', '\n'.join(said))
            self.assertFalse((Path(tmp) / 'out' / mpdocs.INDEX).exists())

    def test_the_command_refuses_a_directory_that_is_not_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'left-over.json').write_text('{}')
            self.assertEqual(parliament.main(['--out', tmp]), 2)

    def test_off_the_runner_it_asks_nobody_builds_nothing_says_why_and_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, report = Path(tmp) / 'out', Path(tmp) / 'report.json'
            status, printed, tried = run_off_the_runner('harvest/parliament.py', '--out', str(out), '--report', str(report))
            self.assertEqual((status, tried, out.exists()), (1, [], False), printed)
            self.assertIn('by the scheduled job on a GitHub runner and by nothing else', printed.splitlines()[-1])
            self.assertIn('tools/mp_standin.py', printed.splitlines()[-1])
            self.assertIn('GitHub runner', json.loads(report.read_text())['failure']['reason'])


if __name__ == '__main__':
    unittest.main()
