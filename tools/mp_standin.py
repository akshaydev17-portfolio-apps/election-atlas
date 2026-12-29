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

`served()` answers the two requests of the daily check from a local server and
hands back a fetcher that asks that server whatever is asked of sansad.in: the
documents then name sansad.in as their source, as the real ones do, and nothing
is sent to a real host.
"""
import contextlib
import json
import sys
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
        number = 0
        for code, state in self.map.items():
            for uid, name in state['seats'].items():
                number += 1
                self.rows.append(self.row(number, uid, code, name, 'Sitting'))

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

    def body(self, path):
        if path in self.answers:
            return self.answers[path]
        doc = self.sessions if path == SESSIONS_PATH else {
            'metaDatasDto': {'currentPageNumber': 1, 'perPageSize': 600, 'totalElements': len(self.rows), 'totalPages': 1},
            'membersDtoList': self.rows}
        return 200, {'Content-Type': 'application/json'}, json.dumps(doc).encode('utf-8')

    @contextlib.contextmanager
    def served(self, **fetcher_settings):
        hand = Hand()
        with StandIn(lambda request: self.body(request.path.split('?')[0])) as host:
            yield Routed(PoliteFetcher(sleep=hand.sleep, clock=hand.clock, **fetcher_settings), host.url(''), hand), host
