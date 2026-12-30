"""Made-up answers in the shapes sansad.in gave on 2026-12-29, for the Harvester's tests.

    lists = MemberList()                 # one sitting member for every seat of the atlas map
    lists.vacate('S15_1', 'Died')        # ... edited the way the world edits the real list
    with lists.served() as (fetcher, host):
        parliament.harvest(out, fetcher=fetcher)

The seats are the atlas map's own (data/geo/ls), spelled the way sansad.in
spelled them that day where the two differ: two states ("Keralam", "NCT of
Delhi") and three seats ("Guwahati", "Puducherry", "Andaman and Nicobar
Islands"). Every member, party, address and date here is made up: the names are
"Member 1" and on, and no row of the real list is in this file. A row carries
the kinds of personal field the real one does (an address, telephone numbers,
an email, a date of birth, family details), so a test can show none is stored.

It answers too, in the shapes of 2026-12-30: the list of private members' bills
(`bills`, each "by" a made-up member, name first and title last), the question
search (`questions`: a made-up few for every member, by member number, session
and page; with no member, the total alone), and the register of a sitting date
(a row for every sitting member; `not_out` are the dates whose register is not
out yet, which answer `[]`).

`served()` answers the requests from a local server and hands back a fetcher
that asks that server whatever is asked of sansad.in: the documents then name
sansad.in as their source, as the real ones do, and nothing is sent to a real
host. `published()` is a manifest that says everything is published and up to
date, for a run that should make the daily check and no pass.
"""
import contextlib
import datetime as dt
import json
import sys
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import seatmatch  # noqa: E402
from harvest.politefetch import PoliteFetcher  # noqa: E402
from standin import StandIn  # noqa: E402

SANSAD = 'https://sansad.in'
SESSIONS_PATH = '/api_ls/business/getAllLoksabhaAndSession'
MEMBERS_PATH = '/api_ls/member'
BILLS_PATH = '/api_rs/legislation/getBills'
QUESTIONS_PATH = '/api_ls/question/qetFilteredQuestionsAns'
REGISTER_PATH = '/api_ls/member/getMemberAttendanceDateWise'
DAILY = [SESSIONS_PATH, MEMBERS_PATH, BILLS_PATH, QUESTIONS_PATH]      # the daily check's four requests, in order
QUIET_DAY = dt.date(2027, 2, 11)       # in India: after every session of SESSIONS, and not a 28th day of the calendar
SITTING_DAY = dt.date(2026, 12, 30)    # session 9 is on
FULL_DAY = dt.date(2027, 1, 31)        # a 28th day of the calendar, with no session on
THEIR_STATES = {'IN-KL': 'Keralam', 'IN-DL': 'NCT of Delhi'}
THEIR_SEATS = {'S03_5': 'Guwahati', 'U07_1': 'Puducherry', 'U01_1': 'Andaman and Nicobar Islands'}
PARTIES = (('PA', 'Party A'), ('PB', 'Party B (Made Up)'), ('PC', 'Party C'))
SESSIONS = [
    {'loksabha': 17, 'sessions': [{'sessionNo': 15, 'sessionPeriod': ['31/01/2024 to 10/02/2024'], 'dates': ['31/01/2024', '10/02/2024']}]},
    {'loksabha': 18, 'sessions': [
        {'sessionNo': 8, 'sessionPeriod': ['20/07/2026 to 13/08/2026', '30/11/2026 to 03/12/2026'], 'dates': ['30/11/2026', '20/07/2026', '03/12/2026']},
        {'sessionNo': 9, 'sessionPeriod': ['21/12/2026 to 30/12/2026'], 'dates': ['21/12/2026', '24/12/2026', '30/12/2026']}]},
]


class Hand:
    """A clock that moves only when the fetcher sleeps, so a test waits no real time and can read every wait."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


class Routed:
    """A fetcher that asks the stand-in whatever is asked of sansad.in. `sleeps` is every wait it made, in seconds."""

    def __init__(self, fetcher, to, hand):
        self.fetcher, self.to, self.client, self.sleeps = fetcher, to.rstrip('/'), fetcher.client, hand.sleeps

    def fetch(self, url, body=None, headers=None):
        assert url.startswith(SANSAD + '/'), f'a request to another host: {url}'
        return self.fetcher.fetch(self.to + url[len(SANSAD):], body=body, headers=headers)


class MemberList:
    def __init__(self, data=REPO / 'data'):
        self.map = seatmatch.map_states(data)
        self.rows = []
        self.sessions = json.loads(json.dumps(SESSIONS))
        self.answers = {}       # path -> (status, headers, bytes) to send instead
        self.refuse = None      # called with (path, query); a (status, headers, bytes) it returns is sent instead
        self.not_out = set()    # sitting dates (yyyy-mm-dd) whose register answers []
        self.page = 500         # rows the question search and the bills list give in a page, whatever is asked for
        number = 0
        for code, state in self.map.items():
            for uid, name in state['seats'].items():
                number += 1
                self.rows.append(self.row(number, uid, code, name, 'Sitting'))
        self.questions = {row['mpsno']: self.asked(row['mpsno']) for row in self.rows}
        self.bills = [self.bill(n, self.rows[n]) for n in (1, 2, 2, 40)]
        self.bills.append(dict(self.bill(5, self.rows[5]), billIntroducedBy='Somebody Else Shri', billIntroducedFile=None, status=None))

    def row(self, number, uid, code, seat, status):
        short, full = PARTIES[number % len(PARTIES)]
        return {
            'mpsno': 5000 + number, 'initial': 'Shri', 'firstName': ' Member', 'lastName': f'{number} ',
            'mpFirstLastName': f'Member {number}', 'mpLastFirstName': f'{number}, Shri Member', 'gender': 'Male',
            'partySname': short, 'partyFname': full, 'stateName': THEIR_STATES.get(code, self.map[code]['names'][0]),
            'constName': THEIR_SEATS.get(uid, seat), 'status': status,
            # what the real row also holds, and no document may
            'presentFaddr': '1 Made Up Road', 'presentLaddr': '110001', 'permanentFaddr': '2 Made Up Road', 'delhiPhone': '011-00000000',
            'personalPhone': '0000000000', 'email': ['member@example.org'], 'dob': '01 Jan 1970', 'age': 56, 'maritalStatus': 'Married',
            'numberOfSons': 1, 'numberOfDaughters': 1, 'qualification': 'Made up', 'profession': 'Made up', 'imageUrl': 'https://sansad.in/x.jpg',
        }

    def asked(self, mpsno):
        """A member's made-up questions: one in session 8 for every second member, and up to two in session 9."""
        rows = [self.question(mpsno, 8, 100 + mpsno, '12.08.2026')] if mpsno % 2 else []
        return rows + [self.question(mpsno, 9, 900 + mpsno * 10 + n, '24.12.2026', 'STARRED' if n else 'UNSTARRED') for n in range(mpsno % 3)]

    def question(self, mpsno, session, number, date, kind='UNSTARRED'):
        where = f'https://sansad.in/getFile/loksabhaquestions/annex/{180 + session}/A{kind[0]}{number}_made-up'
        return {'quesNo': number, 'subjects': f'Made-up subject {number}        ', 'lokNo': '18', 'member': [f'Shri Member {mpsno - 5000}', 'Shri Somebody Else'],
                'ministry': 'MADE-UP AFFAIRS', 'type': kind, 'date': date, 'questionText': None, 'answerText': None, 'answerTextHindi': None,
                'questionsFilePath': where + '.pdf?source=pqals', 'questionsFilePathHindi': where + 'h.pdf', 'questionsDocPath': where + '.docx',
                'questionsDocPathHindi': None, 'sessionNo': str(session), 'supplementaryQuestionResDtoList': None, 'supplementaryType': False}

    def bill(self, number, by):
        return {'billNumber': str(number), 'billName': f'The Made-Up (Amendment) Bill, 2026 ({number}).', 'billType': 'Private Member',
                'billCategory': 'Ordinary Bill', 'ministryName': 'MADE-UP AFFAIRS', 'billYear': 2026, 'billIntroducedInHouse': 'Lok Sabha',
                'billIntroducedBy': f'{by["firstName"].strip()} {by["lastName"].strip()} {by["initial"]}', 'billIntroducedDate': '2026-12-24 00:00:00.0',
                'billIntroducedFile': f'https://sansad.in/getFile/BillsTexts/LSBillTexts/Asintroduced/{number} of 2026 made up.pdf?source=legislation',
                'billPassedInLSDate': None, 'actNo': None, 'status': 'Pending'}

    def sessions_of(self, loksabha=18):
        """[(session number, [its sitting dates, yyyy-mm-dd, in order])] as the sessions answer lists them."""
        iso = lambda day: '-'.join(reversed(day.split('/')))
        found = next(row for row in self.sessions if row['loksabha'] == loksabha)['sessions']
        return sorted((int(session['sessionNo']), sorted(iso(day) for day in session['dates'])) for session in found)

    def total(self):
        return sum(len(rows) for rows in self.questions.values())

    def register(self, day):
        """The register of a sitting date: a row for every sitting member, every seventh not signed and every ninth not required."""
        if day in self.not_out:
            return []
        mark = lambda number: 'NR' if number % 9 == 0 else 'NS' if number % 7 == 0 else 'S*' if number % 5 == 0 else 'S'
        return [{'mpsno': row['mpsno'], 'memberName': f'Member {row["mpsno"] - 5000}', 'attendanceStatus': mark(row['mpsno'] + int(day[-2:])), 'division': '1'}
                for row in self.rows if row['status'] == 'Sitting']

    def published(self, at='2026-12-20T21:20:00Z'):
        """A manifest in which all that the lists now hold is published: the next run makes the daily check and no pass.

        Of a session list or a row a test has spoiled, it says what the unspoiled one would."""
        try:
            sessions = self.sessions_of()
        except (KeyError, ValueError, TypeError, StopIteration):
            sessions = MemberList.sessions_of(type('Unspoiled', (), {'sessions': SESSIONS}))
        latest, earlier = sessions[-1][0], ','.join(str(number) for number, _ in sessions[:-1])
        entry = lambda covers: {'covers': covers, 'fetched_at': at}
        documents = {'question-total': entry(f'18:{self.total()}'), 'attendance.open': entry(f'18:{latest}'), 'attendance.past': entry(f'18:{earlier}')}
        for row in self.rows:
            if row.get('status') == 'Sitting' and 'mpsno' in row:
                try:
                    uid = self.uid_of(row)
                except (KeyError, StopIteration):
                    continue
                documents[f'questions/{uid}.open'] = entry(f'18/{row["mpsno"]}:{latest}')
                documents[f'questions/{uid}.past'] = entry(f'18/{row["mpsno"]}:{earlier}')
        return {'schema': 'mp/v1', 'published_at': at, 'documents': documents, 'held': {}}

    def uid_of(self, row):
        """The map's id of the seat a row is for."""
        code = next(code for code, state in self.map.items() if THEIR_STATES.get(code, state['names'][0]) == row['stateName'])
        return next(uid for uid, seat in self.map[code]['seats'].items() if THEIR_SEATS.get(uid, seat) == row['constName'])

    def of(self, uid):
        """The rows for a seat of the map."""
        code = next(code for code, state in self.map.items() if uid in state['seats'])
        seat = THEIR_SEATS.get(uid, self.map[code]['seats'][uid])
        state = THEIR_STATES.get(code, self.map[code]['names'][0])
        return [row for row in self.rows if row['stateName'] == state and row['constName'] == seat]

    def vacate(self, uid, status):
        """The seat's sitting member died or resigned: the row stays, with that status."""
        for row in self.of(uid):
            if row['status'] == 'Sitting':
                row['status'] = status

    def seat_new_member(self, uid, status='Resigned'):
        """A by-election: the old row stays with `status`, and a new sitting member's row is added. Returns the new row."""
        old = self.of(uid)[0]
        self.vacate(uid, status)
        new = dict(old, mpsno=max(row['mpsno'] for row in self.rows) + 1, firstName='Member', lastName='New', status='Sitting')
        self.rows.append(new)
        return new

    def body(self, path, query=''):
        asked = {name: values[0] for name, values in urllib.parse.parse_qs(query).items()}
        refused = self.refuse(path, asked) if self.refuse else None
        if refused:
            return refused
        if path in self.answers:
            return self.answers[path]
        if path == SESSIONS_PATH:
            doc = self.sessions
        elif path == MEMBERS_PATH:
            doc = {'metaDatasDto': {'currentPageNumber': 1, 'perPageSize': 600, 'totalElements': len(self.rows), 'totalPages': 1},
                   'membersDtoList': self.rows}
        elif path == BILLS_PATH:
            page = int(asked.get('page', 1))
            doc = {'_metadata': {'currentPageNumber': page, 'perPageSize': self.page, 'totalElements': len(self.bills),
                                 'totalPages': max(1, -(-len(self.bills) // self.page))},
                   'records': self.bills[(page - 1) * self.page:page * self.page]}
        elif path == QUESTIONS_PATH:
            if 'memberCode' in asked:
                rows = [row for row in self.questions.get(int(asked['memberCode']), [])
                        if 'sessionNumber' not in asked or row['sessionNo'] == asked['sessionNumber']]
            else:
                rows = [row for rows in self.questions.values() for row in rows]
            size, page = min(int(asked.get('pageSize', self.page)), self.page), int(asked.get('pageNo', 1))
            total = self.total() if 'memberCode' not in asked else len(rows)
            doc = [{'listOfQuestions': rows[(page - 1) * size:page * size], 'totalRecordSize': total, '_metadata': None}]
        elif path == REGISTER_PATH:
            doc = self.register(asked['dateOfAttendance'].replace('/', '-'))
        else:
            return 404, {}, b'no such path'
        return 200, {'Content-Type': 'application/json'}, json.dumps(doc).encode('utf-8')

    @contextlib.contextmanager
    def served(self, **fetcher_settings):
        hand = Hand()
        with StandIn(lambda request: self.body(*(request.path.split('?', 1) + [''])[:2])) as host:
            yield Routed(PoliteFetcher(sleep=hand.sleep, clock=hand.clock, **fetcher_settings), host.url(''), hand), host
