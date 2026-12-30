"""Made-up answers in the shapes the MPLADS portal gave on 2026-12-30, for the fund Harvester's tests.

    portal = Portal()                    # one member row, with a few works, for every seat of the atlas map
    portal.add_works('S19_11', 3)        # ... edited the way the world edits the real portal
    with portal.served() as (fetcher, host):
        fund.harvest(out, fetcher=fetcher, base=host.url(''))

The seats are the atlas map's own (data/geo/ls), in capitals as the portal
writes them, and spelled the portal's way where it spelled them otherwise that
day: three states, the 26 seats it took a likeness of spelling to pair, and a
few with a reservation mark or a former name dropped. Every member, work,
agency and amount here is made up: the names are "MEMBER 1" and on, and no row
of the real portal is in this file.

The answers have the portal's envelopes: a list of {ID, CAPTION}; tiles as
lists of text with a no-break space before each amount, written the Indian
way; a chart inside one named object; the works as JSON text inside JSON, with
one last row that is the total and no work; and every answer sent as
text/plain said to be ISO-8859-1, its text in UTF-8 and each no-break space the
one byte 0xA0.

`small_map()` writes a made-up map of three states and fourteen seats, for the
tests that run a whole pass many times.

`served()` answers from a local server. The Harvester is given that server as
its base and still names the portal as its documents' source, as the real ones
do; nothing is sent to a real host.
"""
import contextlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import seatmatch  # noqa: E402
from harvest.politefetch import PoliteFetcher  # noqa: E402
from mp_standin import Hand  # noqa: E402
from standin import StandIn  # noqa: E402

PATH = '/rest/PreLoginDashboardData/'
THEIR_STATES = {'IN-AN': 'Andaman And Nicobar Islands', 'IN-DH': 'The Dadra And Nagar Haveli And Daman And Diu', 'IN-JK': 'Jammu And Kashmir'}
THEIR_SEATS = {
    # paired by a likeness of spelling on 2026-12-30
    'U01_1': 'ANDAMAN AND NICOBAR ISLANDS', 'S01_9': 'NARASAPURAM', 'S03_5': 'GUWAHATI', 'S03_9': 'NOWGONG', 'S04_12': 'PURNEA',
    'S04_19': 'MAHARAJGANJ_BR', 'S04_22': 'UJJARPUR', 'S04_37': 'AURANGABAD_BR', 'S26_1': 'SARGUJA(ST)', 'U05_1': 'CHANDINI CHOWK',
    'S08_3': 'HAMIRPUR_HP', 'S07_6': 'SONEPAT', 'U08_1': 'BARAMULLAH', 'U08_3': 'ANANTNAG', 'S10_27': 'CHIKBALLAPUR', 'S13_19': 'AURANGABAD_MH',
    'S19_11': 'BHATINDA', 'U07_1': 'Puducherry', 'S29_10': 'CHELVELLA', 'S29_11': 'MAHABUBNAGAR', 'S29_15': 'WARANGEL(SC)', 'S22_10': 'DHARAMAPURI',
    'S24_47': 'HAMIRPUR_UP', 'S24_63': 'MAHARAJGANJ_UP', 'S28_4': 'NAINITAL UDHAM SINGH NAG.', 'S25_19': 'JOYNAGAR(SC)',
    # the same name once marks, former names and punctuation are dropped
    'S03_10': 'Kaziranga', 'S03_11': 'Sonitpur', 'S03_4': 'Darrang-Udalguri', 'S03_6': 'Diphu (ST)', 'S26_3': 'JANJGIR CHAMPA(SC)',
    'U03_1': 'DAMAN and DIU', 'U03_2': 'DADRA & NAGAR HAVELI (ST)', 'S07_8': 'BHIWANI MAHENDRAGARH', 'S13_27': 'MUMBAI NORTH WEST',
    'S16_1': 'MIZORAM (ST)', 'S19_8': 'FATEHGARH SAHIB(SC)',
}
TERMS = [{'ID': 5, 'CAPTION': '17th Lok Sabha'}, {'ID': 7, 'CAPTION': '18th Lok Sabha'}]
LABELS = {'PieLabel1': 'Development Fund', 'PieLabel2': 'Location wise Development Work Recommendation',
          'PieLabel3': 'Development Work Recommendation Status', 'PieLabel4': 'Work Category wise Development Work Recommendation'}
STAGES = ('Pending for Sanction', 'Physical Inspection', 'Work partially Completed', 'Work Completed')
HEADERS = {'Content-Type': 'text/plain;charset=ISO-8859-1'}
SMALL = {       # a made-up map: state code -> (name, {seat id: name})
    'IN-AA': ('Alpha Pradesh', {'S91_1': 'North Town', 'S91_2': 'South Town', 'S91_3': 'Riverside', 'S91_4': 'Hill Tract', 'S91_5': 'Lakeside'}),
    'IN-BB': ('Beta and Gamma', {'S92_1': 'Old Fort', 'S92_2': 'New Market', 'S92_3': 'Saltpans', 'S92_4': 'Upper Valley', 'S92_5': 'Lower Valley',
                                 'S92_6': 'Harbour'}),
    'IN-CC': ('Delta', {'U93_1': 'Delta East', 'U93_2': 'Delta West', 'U93_3': 'Delta Islands'}),
}
SMALL_THEIR_SEATS = {'S91_4': 'HILL TRACT(ST)', 'S92_3': 'SALT PANS', 'S92_6': 'HARBOR'}


def small_map(where):
    """Write the made-up map SMALL as a data directory under `where`, and return it."""
    data = Path(where) / 'data'
    (data / 'geo' / 'ls').mkdir(parents=True)
    (data / 'regions.json').write_text(json.dumps({'regions': [{'code': code, 'name': name} for code, (name, _) in SMALL.items()]}))
    for code, (name, seats) in SMALL.items():
        shapes = [{'properties': {'unique_id': uid, 'ls_seat_name': seat, 'state_ut_name': name}} for uid, seat in seats.items()]
        (data / 'geo' / 'ls' / f'{code}.json').write_text(json.dumps({'objects': {'pcs': {'geometries': shapes}}}))
    return data


def indian(amount):
    """An amount as the portal writes it: a no-break space, then 9,73,94,000.00."""
    whole, paise = f'{amount:.2f}'.split('.')
    head, last = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return '\u00a0' + ','.join([*groups, last]) + '.' + paise


def portal_bytes(doc):
    """An answer as the portal sends it: UTF-8, but for the no-break space, which is the one byte 0xA0."""
    return json.dumps(doc, ensure_ascii=False).encode('utf-8').replace(b'\xc2\xa0', b'\xa0')


class Portal:
    def __init__(self, data=REPO / 'data', their_states=THEIR_STATES, their_seats=THEIR_SEATS):
        self.map = seatmatch.map_states(data)
        self.states, self.seats, self.rows, self.works = {}, {}, {}, {}      # by the portal's ids
        self.terms, self.labels = json.loads(json.dumps(TERMS)), dict(LABELS)
        self.answers = {}       # a path, or (path, the body sent) -> (status, headers, bytes) to send instead
        self.changed = {}       # a path -> a function of the parsed answer, which returns what to send instead
        number = 0
        for at, (code, state) in enumerate(self.map.items()):
            state_id = 2 + at
            self.states[state_id] = {'name': their_states.get(code, state['names'][0]), 'code': code}
            for uid, name in state['seats'].items():
                number += 1
                seat_id = 100 + number
                self.seats[seat_id] = {'state': state_id, 'uid': uid, 'name': their_seats.get(uid, re.sub(r'\s*\(ex [^)]*\)', '', name).upper())}
                self.rows[seat_id] = [{'ID': 3000000 + number, 'CAPTION': f'MEMBER {number}'}]
                self.works[3000000 + number] = [self.work(3000000 + number, seat_id, i) for i in range(1 + number % 4)]

    # ---- editing the portal ----

    def seat_of(self, uid):
        return next(seat_id for seat_id, seat in self.seats.items() if seat['uid'] == uid)

    def row_of(self, uid, at=0):
        return self.rows[self.seat_of(uid)][at]['ID']

    def work(self, row, seat_id, i, stage=None):
        return {
            'WORK_CATEGORY': 'Normal/Others', 'ACTIVITY_NAME': f'WS/MP{row % 1000}/2026-2027/{row * 100 + i}-Made-up activity',
            'STATE_NAME': self.states[self.seats[seat_id]['state']]['name'], 'HOUSE_OF_PARLIAMENT': 2, 'IDA_NAME': 'MADE UP(DISTRICT AUTHORITY_IDA)',
            'TENURE': self.terms[-1]['CAPTION'], 'MP_NAME': f'Member {row - 3000000}', 'WORK_DESCRIPTION': f'Made-up work {i + 1} of row {row}',
            'RECOMMENDATION_DATE': f'{1 + i % 28:02d}-Dec-2025', 'RECOMMENDED_AMOUNT': 100000.0 * (i + 1), 'FLAG': 1, 'CONSTITUENCY_ID': seat_id,
            'WORK_STAGE': stage or STAGES[i % len(STAGES)], 'LETTER_NO': f'LN/MP{row % 1000}/2025-2026/{i + 1}', 'SANCTION_AMOUNT': 90000.0 * (i + 1),
            'Sno': i + 1, 'CONSTITUENCY': self.seats[seat_id]['name'], 'WORK_RECOMMENDATION_DTL_ID': row * 100 + i,
            'TENURE_START_DATE': 'Jun 4, 2024 12:00:00 AM', 'TENURE_END_DATE': 'Jun 3, 2029 11:59:59 PM', 'SANCTION_DATE': f'{1 + i % 28:02d}-Jan-2026',
        }

    def add_works(self, uid, n=1, at=0):
        row, seat_id = self.row_of(uid, at), self.seat_of(uid)
        start = max((work['Sno'] for work in self.works[row]), default=0)
        self.works[row] += [self.work(row, seat_id, start + i) for i in range(n)]

    def drop_works(self, uid, n=None, at=0):
        """The row's last `n` works are gone; all of them with no `n`."""
        row = self.row_of(uid, at)
        self.works[row] = [] if n is None else self.works[row][:len(self.works[row]) - n]

    def add_row(self, uid, name, works=0):
        """A second member row for the seat, with `works` works. Returns its id."""
        seat_id = self.seat_of(uid)
        row = max(found['ID'] for rows in self.rows.values() for found in rows) + 1
        self.rows[seat_id].append({'ID': row, 'CAPTION': name})
        self.works[row] = [dict(self.work(row, seat_id, i), MP_NAME=name) for i in range(works)]
        return row

    # ---- its answers ----

    def tiles(self, row, term=None):
        """A member row's tiles; `term` is the id of the term asked for, the last listed when none is given."""
        works = self.works.get(row, [])
        total = lambda found, field='RECOMMENDED_AMOUNT': sum(work.get(field) or 0 for work in found)      # noqa: E731
        sanctioned = [work for work in works if work.get('SANCTION_AMOUNT') is not None]
        completed = [work for work in works if work['WORK_STAGE'] == 'Work Completed']
        crore = lambda amount: f'\u00a0{amount / 1e7:.2f} Crore'      # noqa: E731
        both = lambda amount: [indian(amount), crore(amount)]         # noqa: E731
        allocated = 98000000.0 if works else 0.0
        return {
            "Allocated Limit for Hon'ble MPs": both(allocated),
            'Expenditure on Completed and On-going Works as on Date': both(total(completed)),
            'Works Recommended': [str(len(works)), *both(total(works))],
            'Works Completed': [str(len(completed)), *both(total(completed))],
            'Works Sanctioned': [str(len(sanctioned)), *both(total(sanctioned, 'SANCTION_AMOUNT'))],
            'Amount consented for Calamity': ['0', *both(0.0)],
            'Current Tenure': [next((found for found in self.terms if found['ID'] == term), self.terms[-1])],
        }

    def chart(self, row, name):
        works = self.works.get(row, [])
        total = float(sum(work['RECOMMENDED_AMOUNT'] for work in works))
        done = float(sum(work['RECOMMENDED_AMOUNT'] for work in works if work['WORK_STAGE'] == 'Work Completed'))
        figures = {
            'Development Fund': {'Allocated Limit': total, 'Available Limit': (98000000.0 - total) if works else 0.0},
            'Location wise Development Work Recommendation': {'Rural': total * 0.75, 'Urban': total * 0.25},
            'Development Work Recommendation Status': {'Unsanctioned': 0.0, 'Completed': done, 'On Going': total - done},
            'Work Category wise Development Work Recommendation': {'Normal and Others': total, 'Repair and Renovation': 0.0},
        }
        number = next(key for key, label in self.labels.items() if label == name)[len('PieLabel'):]
        return {f'drawPie{number}': {'title': name, **figures[name]}}

    def report(self, row):
        works = self.works.get(row, [])
        return {'Total Works Recommended': json.dumps([*works, {'Total_Amt': float(sum(work['RECOMMENDED_AMOUNT'] for work in works))}], ensure_ascii=False)}

    def answer(self, request):
        path, body = request.path[len(PATH):], request.body.decode('utf-8')
        for key in ((path, body), path):
            if key in self.answers:
                return self.answers[key]
        if path == 'getStateData':
            doc = [{'STATE_NAME': state['name'], 'STATE_ID': state_id} for state_id, state in self.states.items()]
        elif path == 'getTenureData':
            doc = self.terms
        elif path == 'getPieChartLabels':
            doc = self.labels
        elif path == 'getConstituencyData':
            state_id = int(json.loads(body)['id'])
            doc = [{'ID': seat_id, 'CAPTION': seat['name']} for seat_id, seat in self.seats.items() if seat['state'] == state_id]
        elif path == 'getMpAndConstCombo':
            doc = self.rows[int(json.loads(body)['const_combo'].split(',')[0])]
        elif path == 'getTilesData':
            asked = json.loads(body)['uname'].split(',')
            doc = self.tiles(int(asked[2]), int(asked[4]))
        elif path == 'getgraphdata':
            combo = body.split(',', 5)
            doc = self.chart(int(combo[2]), combo[5])
        elif path == 'getTilesReportData':
            doc = self.report(int(json.loads(body)['combo'].split(',')[2]))
        else:
            return 500, {'Content-Type': 'text/html'}, b'<html><body>Error</body></html>'
        if path in self.changed:
            doc = self.changed[path](doc, body)
        return 200, HEADERS, portal_bytes(doc)

    @contextlib.contextmanager
    def served(self, **fetcher_settings):
        hand = Hand()
        with StandIn(self.answer) as host:
            fetcher = PoliteFetcher(sleep=hand.sleep, clock=hand.clock, **fetcher_settings)
            fetcher.sleeps = hand.sleeps
            yield fetcher, host
