"""The Parliament-record Harvester's passes: what a day calls for, what a pass builds, and what a fault stops.

    python3 -m unittest discover -s tools -p 'test_*.py'

harvest/parliament.py against a stand-in sansad.in (tools/mp_standin.py: made-up
members, questions, registers and bills, in the shapes sansad.in answered with on
2026-12-30), then harvest/publish.py into a bucket in memory and
harvest/record.py against a stand-in GitHub. Nothing is sent to a real host.

The failures are the plan's check E, fed as recorded bad answers: `[]` for a
register that was published, a member list cut short, an HTML page where JSON is
expected, a question count that falls. A seat the directory cannot place is in
tools/test_harvest_parliament.py.

What these cannot show: what sansad.in answers a GitHub runner, how long a pass
takes there, and whether the lists keep these shapes. The first scheduled runs
on pre-prod show that (docs/adr/0013).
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
from harvest import mpdocs, parliament, publish, record  # noqa: E402
from mp_standin import BILLS_PATH, DAILY, FULL_DAY, MEMBERS_PATH, QUESTIONS_PATH, QUIET_DAY, REGISTER_PATH, SITTING_DAY, MemberList  # noqa: E402
from standin import StandIn  # noqa: E402
from test_harvest_parliament import run  # noqa: E402
from test_harvest_publish import KEY, PREPROD, Published, day  # noqa: E402
from test_harvest_record import ENV, FakeGitHub  # noqa: E402

HTML = (200, {'Content-Type': 'text/html'}, b'<html><body>Request unsuccessful.</body></html>')


def asked(requests, path):
    """The queries of the requests to `path`, in order."""
    return [request.path.split('?', 1)[1] for request in requests if request.path.split('?')[0] == path]


def sitting(lists):
    return {lists.uid_of(row): row['mpsno'] for row in lists.rows if row['status'] == 'Sitting'}


class WhatADayCallsFor(unittest.TestCase):
    """parliament.decide: the passes, from the four answers of the daily check and the published manifest."""

    def setUp(self):
        self.lists = MemberList()
        self.sessions = [{'number': number, 'dates': dates} for number, dates in self.lists.sessions_of()]
        self.sitting = sitting(self.lists)

    def decide(self, today=QUIET_DAY, published='everything', total=None, full=False, sessions=None):
        published = self.lists.published() if published == 'everything' else published
        return parliament.decide(today, 18, sessions or self.sessions, self.sitting, published, self.lists.total() if total is None else total, full)

    def test_with_everything_published_and_no_session_on_nothing_more_is_asked(self):
        plan = self.decide()
        self.assertEqual((plan['members'], plan['registers'], plan['why']), ({}, {'open': False, 'past': False}, []))

    def test_while_the_latest_session_is_on_and_for_three_days_after_every_member_and_its_registers_are_asked_for(self):
        last = dt.date.fromisoformat(self.sessions[-1]['dates'][-1])
        first = dt.date.fromisoformat(self.sessions[-1]['dates'][0])
        for today in (first, SITTING_DAY, last, last + dt.timedelta(days=3)):
            plan = self.decide(today)
            self.assertEqual(set(plan['members'].values()), {'session'}, today)
            self.assertEqual(len(plan['members']), len(self.sitting))
            self.assertEqual(plan['registers'], {'open': True, 'past': False})
            self.assertEqual(plan['why'], [parliament.SESSION_ON])
        for today in (first - dt.timedelta(days=1), last + dt.timedelta(days=4)):
            self.assertNotIn(parliament.SESSION_ON, self.decide(today)['why'], today)
        self.assertEqual(self.decide(first - dt.timedelta(days=1))['members'], {})

    def test_a_question_total_that_is_not_the_published_one_starts_a_session_pass_whatever_the_calendar_says(self):
        plan = self.decide(total=self.lists.total() + 1)
        self.assertEqual((set(plan['members'].values()), plan['registers'], plan['why']), ({'session'}, {'open': True, 'past': False}, [parliament.TOTAL_MOVED]))
        # a total that could not be read decides nothing
        self.assertEqual(parliament.decide(QUIET_DAY, 18, self.sessions, self.sitting, self.lists.published(), None)['members'], {})

    def test_a_seat_with_a_new_sitting_member_starts_a_session_pass_and_that_seat_is_read_whole(self):
        published = self.lists.published()
        self.sitting['S24_64'] = 9999        # a by-election winner the published documents are not of
        plan = parliament.decide(QUIET_DAY, 18, self.sessions, self.sitting, published, self.lists.total())
        self.assertEqual(plan['members']['S24_64'], 'whole')
        self.assertEqual({how for uid, how in plan['members'].items() if uid != 'S24_64'}, {'session'})
        self.assertIn(parliament.NEW_MEMBER, plan['why'])

    def test_a_new_session_number_calls_for_every_members_whole_list_and_the_earlier_registers(self):
        published = self.lists.published()
        sessions = [*self.sessions, {'number': 10, 'dates': ['2027-03-01', '2027-03-02']}]
        plan = parliament.decide(QUIET_DAY, 18, sessions, self.sitting, published, self.lists.total())
        self.assertEqual(set(plan['members'].values()), {'whole'})
        self.assertEqual(plan['registers'], {'open': True, 'past': True})
        self.assertEqual(plan['why'], [parliament.NOT_COVERED])

    def test_every_28th_day_of_the_calendar_and_a_run_asked_to_is_a_full_pass(self):
        self.assertEqual(FULL_DAY.toordinal() % parliament.FULL_EVERY, 0)
        for plan, why in ((self.decide(FULL_DAY), parliament.FULL_DAY), (self.decide(full=True), parliament.FULL_ASKED)):
            self.assertEqual((set(plan['members'].values()), len(plan['members'])), ({'whole'}, len(self.sitting)))
            self.assertEqual((plan['registers'], plan['why']), ({'open': True, 'past': True}, [why]))
        days = [FULL_DAY + dt.timedelta(days=n) for n in range(1, 28)]
        self.assertEqual([d for d in days if self.decide(d)['why']], [], 'and on no day between two of them')

    def test_an_empty_bucket_calls_for_everything(self):
        plan = self.decide(published=None)
        self.assertEqual((set(plan['members'].values()), len(plan['members']), plan['registers']), ({'whole'}, len(self.sitting), {'open': True, 'past': True}))

    def test_a_document_that_is_held_back_is_built_again(self):
        published = self.lists.published()
        published['held'] = {'questions/S24_64.past': {}, 'questions/S24_65.open': {}, 'attendance.past': {}}
        plan = parliament.decide(QUIET_DAY, 18, self.sessions, self.sitting, published, self.lists.total())
        self.assertEqual(plan['members'], {'S24_64': 'whole', 'S24_65': 'session'})
        self.assertEqual((plan['registers'], plan['why']), ({'open': False, 'past': True}, [parliament.HELD]))


class APass(unittest.TestCase):
    def setUp(self):
        self.lists = MemberList()

    def test_the_first_run_reads_every_register_and_every_members_whole_list_one_request_at_a_time(self):
        ok, docs, index, report, said, requests, files = run(self.lists, published=None)
        self.assertTrue(ok, said)
        seats, dates = sitting(self.lists), [d for _, days in self.lists.sessions_of() for d in days]
        self.assertEqual([r.path.split('?')[0] for r in requests[:4]], DAILY)
        self.assertEqual(len(asked(requests, REGISTER_PATH)), len(dates))
        members = [q for q in asked(requests, QUESTIONS_PATH) if 'memberCode' in q]
        self.assertEqual(len(members), len(seats))
        self.assertTrue(all('sessionNumber' not in q for q in members), 'the whole list, not one session of it')
        self.assertEqual(set(self.lists.sleeps), {1.5}, 'the polite gap before every request but the first')
        self.assertEqual(len(self.lists.sleeps), len(requests) - 1)
        kinds = {mpdocs.family(kind)[0] for kind in docs}
        self.assertEqual(kinds, {'seats', 'sessions', 'roster', 'bills', 'question-total', 'attendance.open', 'attendance.past', 'questions.open', 'questions.past'})
        self.assertEqual(sum(1 for kind in docs if kind.startswith('questions/')), 2 * len(seats))
        self.assertEqual(report['pass']['requests'], {'attendance.open': 3, 'attendance.past': len(dates) - 3, 'questions': len(seats)})
        self.assertEqual(report['requests'], report['requests'][:4], 'only the daily check\'s requests are listed one by one')
        self.assertIn('the latest session is 9: 21/12/2026 to 30/12/2026, as sansad.in lists it', said)

    def test_a_members_questions_are_split_into_the_latest_session_and_the_earlier_ones_and_keep_no_text_and_no_other_name(self):
        ok, docs, index, report, said, requests, files = run(self.lists, published=None)
        uid, mpsno = next((uid, mpsno) for uid, mpsno in sorted(sitting(self.lists).items()) if mpsno % 2 and mpsno % 3 == 2)
        open_doc, past = docs[f'questions/{uid}.open'], docs[f'questions/{uid}.past']
        self.assertEqual((open_doc['data']['sessions'], past['data']['sessions']), ([9], [8]))
        self.assertEqual(([q['session'] for q in open_doc['data']['questions']], [q['session'] for q in past['data']['questions']]), ([9, 9], [8]))
        self.assertEqual((open_doc['data']['mpsno'], open_doc['data']['seat'], open_doc['data']['loksabha']), (mpsno, uid, 18))
        first = past['data']['questions'][0]
        self.assertEqual(sorted(first), ['date', 'ministry', 'number', 'pdf', 'session', 'subject', 'type'])
        self.assertEqual((first['date'], first['subject'], first['type']), ('2026-08-12', f'Made-up subject {100 + mpsno}', 'UNSTARRED'))
        self.assertTrue(first['pdf'].startswith('https://sansad.in/getFile/'))
        whole = json.dumps([open_doc, past])
        for kept_out in ('Somebody Else', 'questionText', 'answerText', 'Hindi', '.docx'):
            self.assertNotIn(kept_out, whole)
        # both are built from the one answer of this run, whose hash each names
        self.assertEqual(open_doc['source'], past['source'])
        self.assertIn(f'memberCode={mpsno}', open_doc['source']['url'])
        self.assertEqual(index['documents'][f'questions/{uid}.open']['covers'], f'18/{mpsno}:9')
        self.assertEqual(index['documents'][f'questions/{uid}.past']['covers'], f'18/{mpsno}:8')
        self.assertEqual(index['documents'][f'questions/{uid}.open']['key'], f'data/mp/v1/questions/{uid}.open.{index["documents"][f"questions/{uid}.open"]["sha256"][:12]}.json')
        self.assertIn(f'questions/{uid}.open.{index["documents"][f"questions/{uid}.open"]["sha256"][:12]}.json', files)

    def test_a_session_pass_asks_each_member_for_the_latest_session_alone_and_builds_no_earlier_document(self):
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok, said)
        members = [q for q in asked(requests, QUESTIONS_PATH) if 'memberCode' in q]
        self.assertEqual(len(members), len(sitting(self.lists)))
        self.assertTrue(all('sessionNumber=9' in q for q in members))
        self.assertEqual([q.split('dateOfAttendance=')[1].split('&')[0] for q in asked(requests, REGISTER_PATH)], ['2026/12/21', '2026/12/24', '2026/12/30'])
        self.assertEqual({mpdocs.family(kind)[0] for kind in docs},
                         {'seats', 'sessions', 'roster', 'bills', 'question-total', 'attendance.open', 'questions.open'})
        self.assertIn('a pass, because the latest session is on, or ended within 3 days', said)

    def test_a_list_longer_than_a_page_is_read_page_by_page(self):
        self.lists.page = 2
        ok, docs, index, report, said, requests, files = run(self.lists, published=None)
        self.assertTrue(ok, said)
        uid, mpsno = next((uid, mpsno) for uid, mpsno in sorted(sitting(self.lists).items()) if mpsno % 2 and mpsno % 3 == 2)
        pages = [q for q in asked(requests, QUESTIONS_PATH) if f'memberCode={mpsno}' in q]
        self.assertEqual([q.split('pageNo=')[1].split('&')[0] for q in pages], ['1', '2'])
        doc = docs[f'questions/{uid}.past']
        self.assertEqual(len(doc['sources']), 1, 'a source block for each further answer it was built from')
        self.assertEqual(len(docs[f'questions/{uid}.open']['data']['questions']) + len(doc['data']['questions']), 3)
        self.assertEqual([q.split('page=')[1].split('&')[0] for q in asked(requests, BILLS_PATH)], ['1', '2', '3'])
        self.assertEqual(len(docs['bills']['data']['bills']), 5)

    def test_the_registers_are_kept_as_a_mark_for_each_member_and_date_and_a_date_not_out_yet_is_pending(self):
        self.lists.not_out = {'2026-12-30'}
        ok, docs, index, report, said, requests, files = run(self.lists, published=None)
        data = docs['attendance.open']['data']
        self.assertEqual(data['sessions'], [{'number': 9, 'dates': ['2026-12-21', '2026-12-24']}])
        self.assertEqual((data['pending'], data['marks']), (['2026-12-30'], ['S', 'S*', 'S#', 'NS', 'NS@', 'NR']))
        seats = sitting(self.lists)
        self.assertEqual(sorted(data['members']), sorted(str(mpsno) for mpsno in seats.values()))
        mpsno = next(iter(seats.values()))
        want = ''.join(str(data['marks'].index(next(row['attendanceStatus'] for row in self.lists.register(day) if row['mpsno'] == mpsno)))
                       for day in ('2026-12-21', '2026-12-24'))
        self.assertEqual(data['members'][str(mpsno)], want)
        self.assertEqual(len(docs['attendance.open']['sources']), 2, 'the first answer is its source, the two more are its sources')
        self.assertEqual(index['documents']['attendance.open']['floors'], [{'id': 'register-rows', 'value': len(seats), 'floor': 500, 'passed': True}])
        self.assertEqual((index['documents']['attendance.open']['covers'], index['documents']['attendance.past']['covers']), ('18:9', '18:8'))
        self.assertNotIn('memberName', json.dumps(docs['attendance.open']))

    def test_a_bill_is_a_members_only_when_the_name_on_it_is_exactly_one_members_with_or_without_the_title(self):
        first, second = self.lists.rows[1], self.lists.rows[2]
        name = lambda row: f'{row["firstName"].strip()} {row["lastName"].strip()}'
        self.lists.bills[0]['billIntroducedBy'] = name(first)                        # no title
        self.lists.bills[1]['billIntroducedBy'] = f'{name(second)}  Dr.'              # another title than the list gives, and it is one the list uses
        self.lists.rows[3]['initial'] = 'Dr.'
        self.lists.bills[2]['billIntroducedBy'] = name(second).upper() + ' Shri'      # other capitals
        self.lists.bills[3]['billIntroducedBy'] = name(second)[:-1] + ' Shri'         # a letter short: not the name
        ok, docs, index, report, said, requests, files = run(self.lists)
        bills = docs['bills']['data']['bills']
        by_number = {(bill['number'], bill['by']): bill['mpsno'] for bill in bills}
        self.assertEqual([by_number[(row['billNumber'], ' '.join(row['billIntroducedBy'].split()))] for row in self.lists.bills],
                         [first['mpsno'], second['mpsno'], second['mpsno'], None, None])
        self.assertEqual(report['bills'], {'listed': 5, 'attributed': 3, 'not_attributed': 2})
        self.assertEqual(sorted(bills[0]), ['by', 'category', 'introduced', 'ministry', 'mpsno', 'number', 'status', 'text', 'title', 'year'])
        self.assertEqual((bills[0]['introduced'], bills[0]['status']), ('2026-12-24', 'Pending'))
        unstated = next(bill for bill in bills if bill['by'] == 'Somebody Else Shri')
        self.assertEqual((unstated['status'], unstated['text'], unstated['mpsno']), (None, None, None))
        # two members of one name: the name places no bill
        twin = dict(first, mpsno=9999, constName=self.lists.rows[40]['constName'], stateName=self.lists.rows[40]['stateName'], status='Resigned')
        self.lists.rows.append(twin)
        ok, docs, index, report, said, requests, files = run(self.lists)
        self.assertIsNone(next(bill for bill in docs['bills']['data']['bills'] if bill['number'] == self.lists.bills[0]['billNumber'])['mpsno'])

    def test_the_question_total_is_kept_as_the_mark_of_how_far_every_member_was_read(self):
        ok, docs, index, report, said, requests, files = run(self.lists)
        self.assertEqual(docs['question-total']['data'], {'loksabha': 18, 'total': self.lists.total()})
        self.assertEqual(index['documents']['question-total']['covers'], f'18:{self.lists.total()}')

    def test_what_the_job_before_handed_on_is_read_as_a_manifest_or_as_none_and_anything_else_stops_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            handed = Path(tmp) / 'published.json'
            handed.write_text('null\n')
            self.assertIsNone(parliament.read_published(handed))
            handed.write_text(json.dumps(self.lists.published()))
            self.assertEqual(parliament.read_published(handed)['schema'], 'mp/v1')
            for bad in ('{"schema": "mp/v2", "documents": {}}', '[]', 'not json'):
                handed.write_text(bad)
                with self.assertRaises(parliament.Stopped):
                    parliament.read_published(handed)
            said = []
            with self.lists.served() as (fetcher, host):
                self.assertFalse(parliament.harvest(Path(tmp) / 'out', fetcher=fetcher, say=said.append, published=handed, env={}))
                self.assertEqual(host.requests, [], 'sansad.in is asked nothing')
            self.assertIn('STOPPED at published', '\n'.join(said))


class WhatAFaultStops(unittest.TestCase):
    """A malformed part of an answer does not stop the parts that are sound."""

    def setUp(self):
        self.lists = MemberList()
        self.seats = sitting(self.lists)

    def refuse_members(self, mpsnos, answer=HTML):
        self.lists.refuse = lambda path, query: answer if path == QUESTIONS_PATH and int(query.get('memberCode', 0)) in mpsnos else None

    def test_a_member_list_cut_to_100_rows_stops_the_run_with_nothing_built(self):
        self.lists.rows = self.lists.rows[:100]
        ok, docs, index, report, said, requests, files = run(self.lists, published=None)
        self.assertEqual((ok, files, report['failure']['what']), (False, [], 'seats'))
        self.assertEqual(len(requests), 2, 'nothing more is asked once the list cannot be trusted')

    def test_a_page_of_html_where_a_members_questions_are_expected_leaves_that_seat_out_and_hands_on_the_rest(self):
        bad = dict(list(self.seats.items())[:3])
        self.refuse_members(set(bad.values()))
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok, said)
        self.assertEqual({kind: why for kind, why in index['unbuilt'].items()},
                         {f'questions/{uid}': 'an HTML page where JSON is expected (text/html)' for uid in bad})
        self.assertEqual(sum(1 for kind in docs if kind.startswith('questions/')), len(self.seats) - 3)
        for uid in bad:
            self.assertNotIn(f'questions/{uid}.open', docs)
        self.assertNotIn('question-total', docs, 'so that a moved total still calls for a session pass')
        self.assertEqual(report['pass']['seats_failed'], index['unbuilt'] and {uid: 'an HTML page where JSON is expected (text/html)' for uid in bad})
        self.assertEqual([r['what'] for r in report['requests'][4:]], ['questions'] * 3, 'each request that failed is in the report')
        self.assertIn('some seats failed, no more than 11', said)

    def test_more_than_eleven_seats_failing_hands_on_no_seats_questions_and_asks_no_further(self):
        bad = dict(list(self.seats.items())[:40])
        self.refuse_members(set(bad.values()))
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok, 'the roster, the bills and the registers are sound, and are handed on')
        self.assertEqual([kind for kind in docs if kind.startswith('questions/')], [])
        self.assertEqual(sorted(kind for kind in index['unbuilt']), ['questions'])
        self.assertIn('more than 11 seats failed in one run', index['unbuilt']['questions'])
        self.assertEqual({mpdocs.family(kind)[0] for kind in docs}, {'seats', 'sessions', 'roster', 'bills', 'attendance.open'})
        members = [q for q in asked(requests, QUESTIONS_PATH) if 'memberCode' in q]
        self.assertEqual(len(members), 12, 'the twelfth failure ends the asking')
        self.assertEqual(len(report['pass']['seats_failed']), len(self.seats))
        self.assertEqual(sum(1 for why in report['pass']['seats_failed'].values() if why.startswith('not asked')), len(self.seats) - 12)

    def test_a_host_that_refuses_five_requests_in_a_row_is_asked_nothing_more(self):
        self.refuse_members(set(self.seats.values()), (403, {'Content-Type': 'text/html'}, b'Access Denied'))
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok)
        members = [q for q in asked(requests, QUESTIONS_PATH) if 'memberCode' in q]
        self.assertEqual(len(members), 5, 'five refusals in a row: the job does not keep knocking')
        self.assertEqual(set(self.lists.sleeps), {1.5}, 'and a refusal is not retried')
        self.assertIn('questions', index['unbuilt'])

    def test_bills_that_cannot_be_read_leave_the_bills_document_out_and_the_rest_goes_on(self):
        self.lists.answers[BILLS_PATH] = HTML
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok)
        self.assertEqual(index['unbuilt'], {'bills': 'an HTML page where JSON is expected (text/html)'})
        self.assertEqual({mpdocs.family(kind)[0] for kind in docs}, {'seats', 'sessions', 'roster', 'question-total', 'attendance.open', 'questions.open'})
        for spoil, why in ((lambda bill: bill.pop('billIntroducedBy'), 'a bill lacks billIntroducedBy'),
                           (lambda bill: bill.update(billIntroducedDate='24/12/2026'), 'a date of introduction that is not yyyy-mm-dd')):
            lists = MemberList()
            spoil(lists.bills[0])
            ok, docs, index, report, said, requests, files = run(lists)
            self.assertEqual((ok, index['unbuilt']), (True, {'bills': why}))

    def test_a_register_with_a_mark_nobody_knows_leaves_that_attendance_document_out_and_the_questions_are_still_read(self):
        self.lists.refuse = lambda path, query: ((200, {'Content-Type': 'application/json'}, json.dumps([{'mpsno': 5001, 'attendanceStatus': 'PRESENT'}]).encode())
                                                 if path == REGISTER_PATH and query['dateOfAttendance'] == '2026/12/24' else None)
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        self.assertTrue(ok)
        self.assertEqual(index['unbuilt'], {'attendance.open': 'a mark that is none of S, S*, S#, NS, NS@, NR'})
        self.assertEqual(sum(1 for kind in docs if kind.startswith('questions/')), len(self.seats))

    def test_a_question_of_another_session_than_the_one_asked_for_or_a_row_without_a_field_fails_that_seat_alone(self):
        (uid, mpsno), (other, second) = list(self.seats.items())[:2]
        self.lists.questions[mpsno] = [dict(self.lists.question(mpsno, 9, 1, '24.12.2026'), sessionNo='8')]
        self.lists.questions[second] = [{key: value for key, value in self.lists.question(second, 9, 2, '24.12.2026').items() if key != 'ministry'}]
        published = self.lists.published()
        self.lists.refuse = lambda path, query: None
        # the search ignores the session asked for and answers the member's whole list
        body = self.lists.body
        self.lists.body = lambda path, query='': body(path, query.replace('&sessionNumber=9', '') if f'memberCode={mpsno}' in query else query)
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY, published=published)
        self.assertEqual(index['unbuilt'], {f'questions/{uid}': 'a question of another session than the one asked for',
                                            f'questions/{other}': 'a question lacks ministry'})

    def test_no_measured_figure_and_no_seat_is_printed_when_seats_fail(self):
        bad = dict(list(self.seats.items())[:3])
        self.refuse_members(set(bad.values()))
        ok, docs, index, report, said, requests, files = run(self.lists, today=SITTING_DAY)
        for uid in self.seats:
            self.assertNotIn(uid, said)
        for figure in (len(self.seats), len(self.seats) - 3, self.lists.total(), len(requests)):
            self.assertNotRegex(said, rf'(?<![0-9A-Za-z]){figure}(?![0-9A-Za-z])')


class PublishedPasses(Published):
    """The passes through harvest/publish.py: what changed is published, a count that falls is held, too many seats and none is."""

    def test_a_first_publish_of_everything_and_a_second_run_that_writes_nothing(self):
        out = self.harvest(day(0), today=SITTING_DAY, published=None)
        status, report, said = self.publish(0, documents=out)
        self.assertEqual(status, 0, said)
        manifest = self.bucket.manifest()
        seats = sitting(self.lists)
        self.assertEqual(len(manifest['documents']), 7 + 2 * len(seats))
        for kind, found in manifest['documents'].items():
            self.assertEqual(mpdocs.check_entry(kind, found, self.bucket.objects[found['key']]), [], kind)
        self.assertEqual(self.bucket.puts[-1], mpdocs.MANIFEST_KEY, 'the manifest last')
        for uid in seats:
            self.assertNotIn(uid, said)
        self.assertIn('questions.open, a document for a seat: all passed its checks, to be published', said)
        # check D, on a sitting day: the same lists again, read from the manifest just published
        before = dict(self.bucket.objects)
        out = self.harvest(day(1), today=SITTING_DAY, published=manifest)
        status, report, said = self.publish(1, documents=out)
        self.assertEqual((status, report['changed'], report['published']), (0, False, []), said)
        self.assertEqual(self.bucket.objects, before)
        # and on a day with no sitting, where the daily check alone runs
        out = self.harvest(day(50), today=QUIET_DAY, published=manifest)
        status, report, said = self.publish(50, documents=out)
        self.assertEqual((status, report['changed'], sorted(report['same'])), (0, False, ['bills', 'question-total', 'roster', 'seats', 'sessions']))
        self.assertEqual(self.bucket.objects, before)

    def first(self):
        status, report, said = self.publish(0, documents=self.harvest(day(0), today=SITTING_DAY, published=None))
        self.assertEqual(status, 0, said)
        return self.bucket.manifest()

    def test_a_member_whose_question_count_falls_is_held_back_and_the_others_are_published(self):
        first = self.first()
        seats = sitting(self.lists)
        (fell, mpsno), (grew, other) = [(uid, mpsno) for uid, mpsno in sorted(seats.items()) if mpsno % 3 == 2][:2]
        self.lists.questions[mpsno] = [row for row in self.lists.questions[mpsno] if row['sessionNo'] != '9'][:1] + \
            [row for row in self.lists.questions[mpsno] if row['sessionNo'] == '9'][:1]
        self.lists.questions[other].append(self.lists.question(other, 9, 4242, '28.12.2026'))
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual(status, 1, said)
        self.assertEqual(list(report['held']), [f'questions/{fell}.open'])
        held = report['held'][f'questions/{fell}.open']
        self.assertEqual((held['floor'], held['value']), (publish.NOT_FEWER, 1))
        self.assertIn(f'questions/{grew}.open', report['published'])
        now = self.bucket.manifest()
        self.assertEqual(now['documents'][f'questions/{fell}.open'], first['documents'][f'questions/{fell}.open'], 'the published version stays')
        self.assertNotEqual(now['documents'][f'questions/{grew}.open'], first['documents'][f'questions/{grew}.open'])
        self.assertIn(f'questions/{fell}.open', now['held'])
        self.assertIn('questions.open, a document for a seat: some failed its check not-fewer: held, until the same document has been built on 3 different days', said)
        self.assertNotIn(fell, said)
        self.assertNotRegex(said, r'under its floor of \d')
        self.assertIn(f'not-fewer of 18/{mpsno}/session 9 is 1, under its floor of 2', '\n'.join(report['notes']))
        # the next run builds the held document again, though nothing else calls for a pass
        plan = parliament.decide(QUIET_DAY, 18, [{'number': n, 'dates': d} for n, d in self.lists.sessions_of()], seats, now, self.lists.total())
        self.assertEqual(plan['members'], {fell: 'session'})
        # the same on three different days is the world, and is published
        for n in (2, 3):
            status, report, said = self.publish(n, documents=self.harvest(day(n), today=SITTING_DAY, published=self.bucket.manifest()))
        self.assertEqual((status, report['held']), (0, {}), said)
        self.assertIn(f'questions/{fell}.open', report['published'])

    def test_what_is_held_for_a_seat_that_falls_vacant_is_dropped_and_the_run_succeeds(self):
        first = self.first()
        uid, mpsno = next((uid, mpsno) for uid, mpsno in sorted(sitting(self.lists).items()) if mpsno % 3 == 2)
        self.lists.questions[mpsno] = self.lists.questions[mpsno][:1]
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual(status, 1, said)
        self.assertTrue(report['held'])
        self.lists.vacate(uid, 'Resigned')
        status, report, said = self.publish(2, documents=self.harvest(day(2), published=self.bucket.manifest()))
        self.assertEqual((status, report['held'], self.bucket.manifest()['held']), (0, {}, {}), said)

    def test_an_empty_answer_for_a_register_that_was_published_holds_the_attendance_document(self):
        first = self.first()
        self.lists.not_out = {'2026-12-24'}
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual((status, list(report['held'])), (1, ['attendance.open']), said)
        self.assertEqual(self.bucket.manifest()['documents']['attendance.open'], first['documents']['attendance.open'])
        self.assertIn('not-fewer of 2026-12-24 is 0', '\n'.join(report['notes']))
        self.assertIn('attendance.open: failed its check not-fewer: held, until the same document has been built on 3 different days', said)

    def test_a_register_that_loses_one_members_row_is_held_as_any_falling_count_is(self):
        """What a seat falling vacant does if sansad.in then drops the member from registers already out, as this stand-in does."""
        first = self.first()
        self.lists.vacate('S15_1', 'Died')
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual((status, list(report['held']), 'roster' in report['published']), (1, ['attendance.open'], True), said)

    def test_more_than_eleven_seats_held_or_not_built_and_no_seats_document_is_published_from_the_run(self):
        first = self.first()
        seats = sorted(sitting(self.lists).items())
        fall = [(uid, mpsno) for uid, mpsno in seats if mpsno % 3 == 2][:8]
        fail = [(uid, mpsno) for uid, mpsno in seats if mpsno % 3 == 0][:4]
        grew = next((uid, mpsno) for uid, mpsno in seats if mpsno % 3 == 1)
        for uid, mpsno in fall:
            self.lists.questions[mpsno] = [row for row in self.lists.questions[mpsno] if row['sessionNo'] != '9']
        self.lists.questions[grew[1]].append(self.lists.question(grew[1], 9, 4242, '28.12.2026'))
        failing = {mpsno for _, mpsno in fail}
        self.lists.refuse = lambda path, query: HTML if path == QUESTIONS_PATH and int(query.get('memberCode', 0)) in failing else None
        self.lists.bills.append(self.lists.bill(77, self.lists.rows[7]))      # a change of another kind, which is still published
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual(status, 1, said)
        self.assertEqual((len(report['held']), sum(1 for kind in report['unbuilt'] if '/' in kind)), (8, 4))
        self.assertEqual(report['withheld'], [f'questions/{grew[0]}.open'])
        self.assertEqual(report['published'], ['bills'])
        now = self.bucket.manifest()
        self.assertEqual({kind: found for kind, found in now['documents'].items() if kind.startswith('questions/')},
                         {kind: found for kind, found in first['documents'].items() if kind.startswith('questions/')})
        self.assertNotEqual(now['documents']['bills'], first['documents']['bills'])
        self.assertIn("more than 11 seats have a document held or not built: no seat's document is published from this run", said)
        # eleven is still the world: the one that grew is published
        self.lists.refuse = lambda path, query: HTML if path == QUESTIONS_PATH and int(query.get('memberCode', 0)) in sorted(failing)[:3] else None
        status, report, said = self.publish(2, documents=self.harvest(day(2), today=SITTING_DAY, published=now))
        self.assertEqual((status, report.get('withheld')), (1, None), said)
        self.assertIn(f'questions/{grew[0]}.open', report['published'])

    def test_a_question_total_is_held_back_with_the_seats_documents_and_the_run_fails(self):
        first = self.first()
        seats = sorted(sitting(self.lists).items())
        fall = [(uid, mpsno) for uid, mpsno in seats if mpsno % 3 == 2][:12]
        grew = next((uid, mpsno) for uid, mpsno in seats if mpsno % 3 == 1)
        for uid, mpsno in fall:
            self.lists.questions[mpsno] = [row for row in self.lists.questions[mpsno] if row['sessionNo'] != '9']
        self.lists.questions[grew[1]].append(self.lists.question(grew[1], 9, 4242, '28.12.2026'))
        status, report, said = self.publish(1, documents=self.harvest(day(1), today=SITTING_DAY, published=first))
        self.assertEqual((status, len(report['held']), report['unbuilt']), (1, 12, {}), said)
        self.assertEqual(sorted(report['withheld']), ['question-total', f'questions/{grew[0]}.open'])
        now = self.bucket.manifest()
        self.assertEqual(now['documents']['question-total'], first['documents']['question-total'])
        plan = parliament.decide(QUIET_DAY, 18, [{'number': n, 'dates': d} for n, d in self.lists.sessions_of()], dict(seats), now, self.lists.total())
        self.assertIn(grew[0], plan['members'], 'the seat that was withheld is asked for again')

    def test_the_key_check_hands_on_the_manifest_it_read_or_that_there_is_none(self):
        handed = Path(self.tmp.name) / 'handed' / 'manifest.json'
        argv = ['--check', '--published', str(handed)]
        status, report, said = self.publish(0, argv=argv)
        self.assertEqual((status, handed.read_text()), (0, 'null\n'))
        self.assertIsNone(parliament.read_published(handed))
        first = self.first()
        status, report, said = self.publish(1, argv=argv)
        self.assertEqual(parliament.read_published(handed), first)
        self.assertIn('handed to the harvest job', said)
        self.assertEqual(len(self.bucket.puts), len(first['documents']) + 2, 'the check writes nothing')
        with self.assertRaises(SystemExit):
            publish.main(['--documents', self.tmp.name, '--published', str(handed), '--instance', 'preprod', '--bucket', PREPROD], bucket=self.bucket, env=KEY)


class TheRecordOfAPass(unittest.TestCase):
    """harvest/record.py: a small check record, the seats in the alert issue, and the alert's stale line."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hub = FakeGitHub()

    def record(self, harvested, published, results=('success', 'success', 'success')):
        paths = {}
        for name, report in (('harvest', harvested), ('publish', published)):
            paths[name] = Path(self.tmp.name) / f'{name}.json'
            paths[name].write_text(json.dumps(report))
        said = []
        with StandIn(self.hub.answer) as host:
            status = record.main(['--harvester', 'parliament', '--instance', 'preprod', '--ready-result', results[0], '--harvest-result', results[1],
                                  '--publish-result', results[2], '--harvest-report', str(paths['harvest']), '--publish-report', str(paths['publish'])],
                                 env=dict(ENV, GITHUB_API_URL=host.url('').rstrip('/')), say=said.append)
        return status, '\n'.join(said)

    def issue(self):
        (issue,) = self.hub.issues
        return '\n'.join([issue['body'], *issue['comments']])

    def test_the_check_record_lists_the_seats_whose_document_was_published_by_kind_and_not_a_pair_of_hashes_for_each(self):
        hashes = {'before': None, 'after': 'e' * 64}
        published = {'ok': True, 'changed': True, 'manifest': {'stamp': '20261230T212000Z', 'sha256': 'd' * 64, 'confirmed': True},
                     'published': ['bills', 'questions/S01_1.open', 'questions/S01_1.past', 'questions/S01_2.open', 'roster'], 'same': [], 'held': {}, 'unbuilt': {},
                     'notes': [], 'seats_changed': {'roster': ['S01_1']}, 'rolled_back_to': None,
                     'documents': {kind: hashes for kind in ('bills', 'questions/S01_1.open', 'questions/S01_1.past', 'questions/S01_2.open', 'roster')}}
        status, said = self.record({'ok': True, 'unbuilt': {}}, published)
        self.assertEqual(status, 0, said)
        written = json.loads(self.hub.files[max(self.hub.files)])
        self.assertEqual(written['published'], ['bills', 'roster'])
        self.assertEqual(sorted(written['documents']), ['bills', 'roster'])
        self.assertEqual(written['seats_changed'], {'roster': ['S01_1'], 'questions.open': ['S01_1', 'S01_2'], 'questions.past': ['S01_1']})
        self.assertNotIn('S01_1', said)
        self.assertEqual(self.hub.issues, [])

    def test_seats_whose_questions_could_not_be_read_are_listed_in_the_alert_issue_with_why(self):
        why = 'an HTML page where JSON is expected (text/html)'
        unbuilt = {'questions/S01_1': why, 'questions/S01_2': why, 'questions/S02_1': 'a question lacks ministry'}
        published = {'ok': False, 'changed': False, 'manifest': None, 'published': [], 'same': ['roster'], 'held': {}, 'unbuilt': unbuilt, 'notes': []}
        status, said = self.record({'ok': True, 'unbuilt': unbuilt}, published, ('success', 'success', 'failure'))
        issue = self.issue()
        self.assertIn('The **questions** of 3 seat(s) could not be built', issue)
        self.assertIn(f'S01_1, S01_2: {why}', issue)
        self.assertIn('S02_1: a question lacks ministry', issue)
        self.assertNotIn('S01_1', said)

    def test_a_run_that_handed_on_no_seat_says_which_failed_and_one_that_withheld_them_says_so(self):
        failed = {f'S01_{n}': 'status 403 where 200 is expected' if n < 6 else 'not asked: more than 11 seats had failed' for n in range(1, 20)}
        unbuilt = {'questions': 'more than 11 seats failed in one run, which is a block or a changed answer and not the world: '
                                "no seat's questions are handed on from this run"}
        published = {'ok': False, 'changed': False, 'manifest': None, 'published': [], 'same': ['roster'], 'held': {}, 'unbuilt': unbuilt, 'notes': []}
        self.record({'ok': True, 'unbuilt': unbuilt, 'pass': {'seats_failed': failed}}, published, ('success', 'success', 'failure'))
        issue = self.issue()
        self.assertIn('The **questions** document could not be built', issue)
        self.assertIn('The seats that failed, 19 of them, and why:', issue)
        self.assertIn('S01_1, S01_2, S01_3, S01_4, S01_5: status 403 where 200 is expected', issue)
        self.hub = FakeGitHub()
        held = {f'questions/S01_{n}.open': {'floor': 'not-fewer', 'value': 1, 'days': ['2026-12-31']} for n in range(1, 13)}
        published = {'ok': False, 'changed': True, 'manifest': {'stamp': '20261231T212000Z', 'sha256': 'd' * 64, 'confirmed': True}, 'published': ['roster'],
                     'withheld': ['questions/S02_1.open'], 'same': [], 'held': held, 'unbuilt': {}, 'seats_changed': {}, 'documents': {},
                     'notes': ['12 seats have a document held or not built, more than 11: no seat\'s document is published from this run']}
        self.record({'ok': True, 'unbuilt': {}}, published, ('success', 'success', 'failure'))
        issue = self.issue()
        self.assertIn('**questions.open** of 12 seat(s) (S01_1, S01_10,', issue)
        self.assertIn("**no seat's document was published from it**", issue)

    def test_a_total_ahead_in_session_of_one_read_three_days_ago_and_not_handed_on_adds_a_line_to_the_alert(self):
        lists = MemberList()
        published = lists.published(at='2026-12-26T21:20:00Z')
        published['documents']['question-total']['covers'] = f'18:{lists.total() - 40}'
        sessions = [{'number': n, 'dates': d} for n, d in lists.sessions_of()]
        late = parliament.stale(SITTING_DAY, 18, sessions, published, lists.total())
        self.assertEqual(late, {'published_total': lists.total() - 40, 'total': lists.total(), 'published_read': '2026-12-26T21:20:00Z', 'days': 3})
        # two days is not yet stale, a total that is the published one never is, and nor is a day with no session on
        self.assertIsNone(parliament.stale(dt.date(2026, 12, 29), 18, sessions, published, lists.total()))
        self.assertIsNone(parliament.stale(SITTING_DAY, 18, sessions, published, lists.total() - 40))
        self.assertIsNone(parliament.stale(QUIET_DAY, 18, sessions, published, lists.total()))
        self.assertIsNone(parliament.stale(SITTING_DAY, 18, sessions, None, lists.total()))
        ok, docs, index, report, said, requests, files = run(lists, today=SITTING_DAY, published=published)
        self.assertIn('question-total', docs)
        self.assertNotIn('stale', report, 'this run read every member, so the record is not behind')
        behind = next(iter(sitting(lists).values()))
        lists.refuse = lambda path, query: HTML if path == QUESTIONS_PATH and int(query.get('memberCode', 0)) == behind else None
        ok, docs, index, report, said, requests, files = run(lists, today=SITTING_DAY, published=published)
        self.assertNotIn('question-total', docs)
        self.assertEqual(report['stale'], late)
        self.assertIn('STALE: a session is on, the question total is ahead of the published one, and that one was last read or changed 3 or more days ago', said)
        self.assertNotIn(str(lists.total()), said)
        failed = {'ok': False, 'changed': False, 'manifest': None, 'published': [], 'same': ['roster'], 'held': {}, 'unbuilt': index['unbuilt'], 'notes': []}
        status, said = self.record(report, failed, ('success', 'success', 'failure'))
        issue = self.issue()
        self.assertIn('**Stale.**', issue)
        self.assertIn(f'({lists.total()}) is ahead of the published one ({lists.total() - 40}), which was last read or changed 3 days ago, at 2026-12-26T21:20:00Z', issue)
        self.assertIn('the alert issue opened', said)


if __name__ == '__main__':
    unittest.main()
