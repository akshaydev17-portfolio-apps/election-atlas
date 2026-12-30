#!/usr/bin/env python3
"""Can a GitHub runner reach the two official hosts the MP-record Harvesters will read?

    python3 harvest/probe.py

Twelve requests through harvest/politefetch.py (one at a time per host, 1.5 s
apart, named honestly), six to each host:

  sansad.in             the four calls of the daily check (sessions, members,
                        private members' bills, the question total), the register
                        of one sitting day, one member's questions in one session
  mplads.mospi.gov.in   the states, one state's seats, one seat's member rows,
                        and that member's tiles, one chart and works

For each it prints the status, the size, the time taken and whether the fields a
Harvester reads are there; then one table of all twelve, the same rows in the
same order on every run, so that runs on different days can be laid side by
side. A 200 with an empty list is shown as "reached, nothing published for this
yet": it is an answer, and no failure. Fields are judged only where there are
rows to judge, and counts are printed and decide nothing. It exits 1 when any
of the twelve failed, answered without its fields or could not be sent because
of such a failure, and says which host and which status. Before the twelve it
asks Cloudflare's trace page which country the requests leave from; that
thirteenth request decides nothing.

The whole run ends within RUN_LIMIT seconds, whatever the hosts do: what could
not be asked by then is "not attempted", the run fails, and the table is still
printed before the job's own time limit.

It reads only. It writes no file and keeps no answer. It prints counts and
ids, never a member's name or any other field of a member's row.

Nothing is chosen by hand: the Lok Sabha is the highest listed; the session is
the one before the latest that has begun, so that its records have had time to
appear (the latest, while there is only one), and the sitting day its last; the
member is the lowest number that signed that day's register, since those who
need not sign it are mostly ministers, who ask no questions (the lowest sitting
number, when there is no register to read). On the fund portal it is the first
state listed, its first seat and that seat's first member row. Three values the
Harvester will read from the portal's own lists are written here instead,
because those lists are not among the twelve: HOUSE, TERM and CHART.

.github/workflows/harvest-probe.yml runs this on a GitHub runner, started by
hand. Anywhere else it is refused before anything is sent, says so and exits 1
(harvest/politefetch.py).
"""
import datetime as dt
import json
import platform
import sys
import threading
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest.common import portal_text  # noqa: E402
from harvest.politefetch import FetchFailed, HostStopped, PoliteFetcher  # noqa: E402

SANSAD = 'https://sansad.in'
FUND = 'https://mplads.mospi.gov.in'
WORKFLOW = '.github/workflows/harvest-probe.yml'   # the only place the hosts are asked from
TRACE = 'https://www.cloudflare.com/cdn-cgi/trace'
FUND_PATH = '/rest/PreLoginDashboardData/'
FUND_CONTENT_TYPE = 'application/json; charset=utf-8'   # the portal answers 415 without it

HOUSE = 2                    # the portal's number for the Lok Sabha
TERM = 7                     # the portal's id for the 18th Lok Sabha (its getTenureData)
CHART = 'Development Fund'   # the first of the portal's four chart names (its getPieChartLabels)
TIMEOUT = 60
RUN_LIMIT = 35 * 60          # seconds; harvest-probe.yml's timeout-minutes is longer
INDIA = dt.timezone(dt.timedelta(hours=5, minutes=30))

MEMBER_FIELDS = ('mpsno', 'firstName', 'lastName', 'partySname', 'partyFname', 'stateName', 'constName', 'status')
BILL_FIELDS = ('billNumber', 'billName', 'billType', 'billIntroducedBy', 'billIntroducedDate', 'status')
QUESTION_FIELDS = ('quesNo', 'subjects', 'ministry', 'type', 'date', 'sessionNo', 'questionsFilePath')
REGISTER_FIELDS = ('mpsno', 'attendanceStatus')
WORK_FIELDS = ('WORK_RECOMMENDATION_DTL_ID', 'WORK_DESCRIPTION', 'WORK_CATEGORY', 'WORK_STAGE', 'ACTIVITY_NAME',
               'IDA_NAME', 'RECOMMENDED_AMOUNT', 'RECOMMENDATION_DATE', 'SANCTION_AMOUNT', 'SANCTION_DATE',
               'MP_NAME', 'CONSTITUENCY', 'TENURE_START_DATE', 'TENURE_END_DATE')
TILES = ('Works Recommended', 'Works Sanctioned', 'Works Completed')
TILE_STARTS = ('Allocated Limit', 'Expenditure')

ROWS = (  # (number, host, what it asks for), in the order of the table
    (1, 'sansad', 'sessions'), (2, 'sansad', 'members'), (3, 'sansad', 'bills'), (4, 'sansad', 'question total'),
    (5, 'sansad', 'register, one day'), (6, 'sansad', 'questions, one member'),
    (7, 'fund', 'states'), (8, 'fund', 'seats, one state'), (9, 'fund', 'member rows, one seat'),
    (10, 'fund', 'tiles'), (11, 'fund', 'chart'), (12, 'fund', 'works'),
)


class Missing(Exception):
    """The answer is not shaped the way a Harvester reads it."""


class NothingYet(Exception):
    """The answer is a 200 with nothing in it: reached, and nothing published for this yet."""


def need(condition, what):
    if not condition:
        raise Missing(what)


def rows_with(rows, fields, what):
    """`rows` is a list, every row a dict with every one of `fields`. An empty list raises NothingYet."""
    need(isinstance(rows, list), f'{what}: not a list')
    if not rows:
        raise NothingYet(f'{what}: no rows')
    for row in rows:
        need(isinstance(row, dict), f'{what}: a row is not an object')
        absent = [f for f in fields if f not in row]
        need(not absent, f'{what}: a row lacks {", ".join(absent)}')
    return rows


def whole(value):
    """A count the hosts write as 18, "18" or "18 ": the number, or None."""
    text = str(value).strip()
    return int(text) if text.isdigit() else None


def day(text):
    return dt.datetime.strptime(text.strip(), '%d/%m/%Y').date()


# ---- what each answer must hold; each returns (a short note, what later requests need) ----

def read_sessions(doc, today):
    rows_with(doc, ('loksabha', 'sessions'), 'Lok Sabhas')
    need(all(whole(row['loksabha']) is not None for row in doc), 'a loksabha that is not a number')
    latest = max(doc, key=lambda row: whole(row['loksabha']))
    sessions = rows_with(latest['sessions'], ('sessionNo', 'sessionPeriod', 'dates'), 'sessions')
    for session in sessions:
        need(whole(session['sessionNo']) is not None and isinstance(session['dates'], list), 'a session without a number or dates')
    try:
        sat = [(sorted(d for d in map(day, s['dates']) if d < today), whole(s['sessionNo'])) for s in sessions]
    except (ValueError, AttributeError, TypeError) as error:
        raise Missing(f'a date that is not dd/mm/yyyy ({error})') from error
    begun = sorted(x for x in sat if x[0])
    if not begun:
        raise NothingYet(f'Lok Sabha {latest["loksabha"]} has not sat')
    days, session = begun[-2:][0]
    found = {'loksabha': whole(latest['loksabha']), 'session': session, 'register_day': days[-1]}
    return (f'Lok Sabha {found["loksabha"]}, {len(sessions)} sessions, {len(begun)} begun; '
            f'asking about session {session} and its sitting of {days[-1]:%Y-%m-%d}'), found


def read_members(doc):
    need(isinstance(doc, dict) and 'membersDtoList' in doc, 'no membersDtoList')
    rows = rows_with(doc['membersDtoList'], MEMBER_FIELDS, 'members')
    sitting = [whole(row['mpsno']) for row in rows if row['status'] == 'Sitting']
    need(sitting and None not in sitting, 'no sitting member with a number')
    return f'{len(rows)} rows, {len(sitting)} sitting, the lowest number {min(sitting)}', {'member': min(sitting)}


def read_bills(doc):
    need(isinstance(doc, dict) and 'records' in doc, 'no records')
    return f'{len(rows_with(doc["records"], BILL_FIELDS, "bills"))} bills', {}


def questions(doc, what):
    need(isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict), 'not a list of one object')
    total = whole(doc[0].get('totalRecordSize'))
    rows = rows_with(doc[0].get('listOfQuestions'), QUESTION_FIELDS, f'{what}, total {total}')
    need(total is not None, 'no totalRecordSize that is a number')
    return total, rows


def read_question_total(doc):
    total, _ = questions(doc, 'questions')
    return f'total {total}', {}


def read_register(doc, asked):
    rows = rows_with(doc, REGISTER_FIELDS, f'register, {asked}')
    signed = [whole(row['mpsno']) for row in rows if str(row['attendanceStatus']).startswith('S') and whole(row['mpsno']) is not None]
    return (f'{asked}: {len(rows)} rows, {len(signed)} signed'
            f'{f", the lowest number that signed {min(signed)}" if signed else ""}',
            {'member': min(signed)} if signed else {})


def read_member_questions(doc, asked):
    total, rows = questions(doc, asked)
    return f'{asked}: {len(rows)} rows, total {total}', {}


def read_states(doc):
    rows = rows_with(doc, ('STATE_ID', 'STATE_NAME'), 'states')
    return f'{len(rows)} states, the first {rows[0]["STATE_ID"]}', {'state': rows[0]['STATE_ID']}


def read_seats(doc, asked):
    rows = rows_with(doc, ('ID', 'CAPTION'), 'seats')
    return f'{asked}: {len(rows)} seats, the first {rows[0]["ID"]}', {'seat': rows[0]['ID']}


def read_member_rows(doc, asked):
    rows = rows_with(doc, ('ID', 'CAPTION'), 'member rows')
    first = whole(rows[0]['ID'])
    need(first is not None, 'a member row whose ID is not a number')
    return f'{asked}: {len(rows)} member rows, the first {first}', {'fund_member': first}


def read_tiles(doc, asked):
    need(isinstance(doc, dict), 'not an object')
    absent = [t for t in TILES if t not in doc] + [f'{t}…' for t in TILE_STARTS if not any(k.startswith(t) for k in doc)]
    need(not absent, f'no tile {", ".join(absent)}')
    counts = []
    for tile in TILES:
        need(isinstance(doc[tile], list) and doc[tile] and whole(doc[tile][0]) is not None, f'tile {tile} has no count')
        counts.append(whole(doc[tile][0]))
    return f'{asked}: recommended {counts[0]}, sanctioned {counts[1]}, completed {counts[2]}', {'works': counts[0]}


def read_chart(doc, asked):
    need(isinstance(doc, dict) and len(doc) == 1, 'not an object with one chart')
    chart = next(iter(doc.values()))
    need(isinstance(chart, dict) and chart.get('title') == CHART, f'no chart titled {CHART}')
    values = [v for k, v in chart.items() if k != 'title']
    need(values and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values), 'chart values are not numbers')
    return f'{asked}: {len(values)} values', {}


def read_works(doc, asked, tile_count):
    need(isinstance(doc, dict) and len(doc) == 1, 'not an object with one report')
    report = next(iter(doc.values()))
    if isinstance(report, str):      # the portal sends the list as text inside the object
        try:
            report = json.loads(report)
        except ValueError as error:
            raise Missing('the report is not JSON') from error
    need(isinstance(report, list), 'the report is not a list')
    # the report's last row is no work: it holds the total amount alone
    works = [row for row in report if not (isinstance(row, dict) and 'Total_Amt' in row and 'WORK_DESCRIPTION' not in row)]
    rows_with(works, WORK_FIELDS, f'{asked}: works')
    ids = {str(row['WORK_RECOMMENDATION_DTL_ID']) for row in works}
    tile = 'no tile to compare' if tile_count is None else f'the tile says {tile_count}'
    return f'{asked}: {len(works)} works, {len(ids)} different ids, {tile}', {}


def beginning(answer):
    """How an HTML page begins, for a note. Any other body may hold a member's row and is never shown."""
    start = answer.body.lstrip()[:80]
    return f'; the answer begins {start!r}' if start.lower().startswith((b'<html', b'<!doctype html')) else ''


# ---- the run ----

class Result:
    def __init__(self, number, host, what):
        self.number, self.host, self.what = number, host, what
        self.status = self.size = self.seconds = self.attempts = None
        self.sent = False
        self.fields = None      # True, False, or None when there were no rows to look in
        self.nothing_yet = False    # reached and empty, or built from an answer that was
        self.note = ''

    @property
    def ok(self):
        return self.status == 200 and self.fields is True


class Probe:
    def __init__(self, fetcher, sansad=SANSAD, fund=FUND, trace=TRACE, today=None, out=print):
        self.fetcher = fetcher
        self.base = {'sansad': sansad.rstrip('/'), 'fund': fund.rstrip('/')}
        self.trace = trace
        self.today = today or dt.datetime.now(INDIA).date()
        self._out = out
        self._lock = threading.Lock()
        self.results = {number: Result(number, host, what) for number, host, what in ROWS}
        self.found = {}

    def say(self, line=''):
        with self._lock:
            self._out(line)

    def host_name(self, host):
        return self.base[host].split('://', 1)[-1]

    def ask(self, number, path, read, body=None, needs=()):
        """Request `number`: send it, look for its fields, print its line."""
        result = self.results[number]
        lacking = [n for n in needs if not self.results[n].ok]
        if lacking:
            result.nothing_yet = all(self.results[n].nothing_yet for n in lacking)
            result.note = (f'it is built from the answer to request {", ".join(map(str, lacking))}'
                           f'{", which had nothing published yet" if result.nothing_yet else ""}')
            self.line(result)
            return
        url = self.base[result.host] + (FUND_PATH + path if result.host == 'fund' else path)
        headers = {'Content-Type': FUND_CONTENT_TYPE} if result.host == 'fund' else {'Accept': 'application/json'}
        try:
            answer = self.fetcher.fetch(url, body=None if body is None else body.encode('utf-8'), headers=headers)
        except HostStopped as stopped:
            result.note = stopped.why
            self.line(result)
            return
        except FetchFailed as failed:
            result.sent, result.status, result.seconds, result.attempts = True, failed.status, failed.seconds, failed.attempts
            result.size = len(failed.answer.body) if failed.answer else None
            result.note = failed.reason + (beginning(failed.answer) if failed.answer else '')
            self.line(result)
            return
        result.sent, result.status, result.size = True, answer.status, len(answer.body)
        result.seconds, result.attempts = answer.seconds, answer.attempts
        if answer.status != 200:
            result.note = f'status {answer.status} where 200 is expected'
            self.line(result)
            return
        try:
            # sansad.in answers in UTF-8; the portal says ISO-8859-1, but its text is UTF-8 around lone Latin-1 bytes
            doc = json.loads(answer.body.decode('utf-8') if result.host == 'sansad' else portal_text(answer.body))
            if doc == []:
                raise NothingYet('an empty list')
            result.note, found = read(doc)
            result.fields = True
            self.found.update(found)
        except NothingYet as empty:
            result.nothing_yet = True
            result.note = f'reached, nothing published for this yet ({empty})'
        except (ValueError, Missing) as error:
            result.fields = False
            result.note = (f'fields missing: {error}' if isinstance(error, Missing)
                           else f'not JSON ({answer.header("content-type")}, {type(error).__name__}){beginning(answer)}')
        self.line(result)

    def line(self, result):
        self.say(f'#{result.number:<2} {self.host_name(result.host)}  {result.what}: {cells(result)[3]}'
                 f'{"" if not result.sent else f", {cells(result)[4]} bytes, {cells(result)[5]} s, fields {cells(result)[7]}"}'
                 f'{" - " + result.note if result.note else ""}')

    def sansad(self):
        f = self.found
        self.ask(1, '/api_ls/business/getAllLoksabhaAndSession?locale=en', lambda doc: read_sessions(doc, self.today))
        self.ask(2, f'/api_ls/member?lang=en&loksabha={f.get("loksabha")}&page=1&size=600', read_members, needs=(1,))
        self.ask(3, f'/api_rs/legislation/getBills?loksabha={f.get("loksabha")}&billType=Private%20Member&page=1&size=500'
                    '&locale=en&sortOn=billIntroducedDate&sortBy=desc', read_bills, needs=(1,))
        self.ask(4, f'/api_ls/question/qetFilteredQuestionsAns?loksabhaNo={f.get("loksabha")}&pageNo=1&locale=en&pageSize=1',
                 read_question_total, needs=(1,))
        when = f.get('register_day')
        self.ask(5, f'/api_ls/member/getMemberAttendanceDateWise?loksabha={f.get("loksabha")}&session={f.get("session")}'
                    f'&dateOfAttendance={when:%Y/%m/%d}&locale=en' if when else '',
                 lambda doc: read_register(doc, f'session {f["session"]}, {when:%Y-%m-%d}'), needs=(1,))
        self.ask(6, f'/api_ls/question/qetFilteredQuestionsAns?loksabhaNo={f.get("loksabha")}&pageNo=1&locale=en&pageSize=500'
                    f'&memberCode={f.get("member")}&sessionNumber={f.get("session")}',
                 lambda doc: read_member_questions(doc, f'member {f["member"]}, session {f["session"]}'),
                 needs=(1,) if 'member' in f else (1, 2))

    def fund(self):
        f = self.found
        self.ask(7, 'getStateData', read_states, body='{}')
        self.ask(8, 'getConstituencyData', lambda doc: read_seats(doc, f'state {f["state"]}'),
                 body=json.dumps({'id': str(f.get('state'))}, separators=(',', ':')), needs=(7,))
        self.ask(9, 'getMpAndConstCombo', lambda doc: read_member_rows(doc, f'seat {f["seat"]}'),
                 body=json.dumps({'const_combo': f'{f.get("seat")},{HOUSE},'}, separators=(',', ':')), needs=(8,))
        combo = f'{f.get("state")},{f.get("seat")},{f.get("fund_member")},{HOUSE},{TERM}'
        who = f'member row {f.get("fund_member")}'
        self.ask(10, 'getTilesData', lambda doc: read_tiles(doc, who),
                 body=json.dumps({'uname': combo}, separators=(',', ':')), needs=(9,))
        self.ask(11, 'getgraphdata', lambda doc: read_chart(doc, who), body=f'{combo},{CHART}', needs=(9,))   # bare text, not JSON
        self.ask(12, 'getTilesReportData', lambda doc: read_works(doc, who, f.get('works')),
                 body=json.dumps({'combo': combo, 'key': 'Works Recommended'}, separators=(',', ':')), needs=(9,))

    def country(self):
        """Where the requests leave from, as Cloudflare's trace page sees it: 'US (colo IAD)', or why it is unknown."""
        try:
            lines = dict(line.split('=', 1) for line in self.fetcher.fetch(self.trace).body.decode('utf-8', 'replace').splitlines() if '=' in line)
        except FetchFailed as error:
            return f'unknown ({error.reason})'
        return f'{lines.get("loc", "unknown")} (Cloudflare colo {lines.get("colo", "unknown")})'

    def run(self):
        """Make the requests and print the lines and the table. True when none of the twelve failed."""
        started = dt.datetime.now(dt.timezone.utc)
        self.say(f'Probe started {started:%Y-%m-%d %H:%M:%S} UTC, {self.today:%Y-%m-%d} in India')
        self.say(f'Client string: {self.fetcher.client}')
        self.say(f'Python {platform.python_version()} on {platform.system()}')
        where = self.country()
        self.say(f'Requests leave from: {where}')
        self.say()
        threads = [threading.Thread(target=target, name=name) for name, target in (('sansad', self.sansad), ('fund', self.fund))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        results = [self.results[number] for number, _, _ in ROWS]
        self.say()
        self.say(f'Summary, {started:%Y-%m-%d} UTC, requests leave from {where}')
        self.say()
        head = ('#', 'host', 'request', 'status', 'bytes', 'seconds', 'tries', 'fields', 'note')
        table = [head] + [cells(r) + (r.note,) for r in results]
        widths = [max(len(row[i]) for row in table) for i in range(len(head) - 1)]
        for n, row in enumerate(table):
            self.say('| ' + ' | '.join([cell.ljust(width) for cell, width in zip(row, widths)] + [row[-1]]) + ' |')
            if n == 0:
                self.say('|' + '|'.join('-' * (width + 2) for width in widths) + '|---|')
        self.say()
        rest = [r for r in results if not r.ok]
        bad = [r for r in rest if not r.nothing_yet]
        count = f'{12 - len(rest)} of 12 answered 200 with the expected fields'
        if not rest:
            self.say(f'RESULT: {count}.')
        elif not bad:
            self.say(f'RESULT: PASSED. {count}; for the others nothing is published yet:')
        else:
            self.say(f'RESULT: FAILED. {count}. What failed:')
        for host in ('sansad', 'fund'):
            for r in (r for r in bad or rest if r.host == host):
                self.say(f'  {self.host_name(host)}: request {r.number} ({r.what}): {cells(r)[3]}'
                         f'{", fields " + cells(r)[7] if r.status == 200 else ""}{" - " + r.note if r.note else ""}')
        return not bad


def cells(result):
    """A result as the table's cells, without the note: #, host, request, status, bytes, seconds, tries, fields."""
    status = 'not attempted' if not result.sent else 'no answer' if result.status is None else str(result.status)
    blank = lambda value, text: '-' if value is None else text   # noqa: E731
    host = {'sansad': 'sansad.in', 'fund': 'mplads'}[result.host]
    return (str(result.number), host, result.what, status, blank(result.size, str(result.size)),
            blank(result.seconds, f'{result.seconds or 0:.2f}'), blank(result.attempts, str(result.attempts)),
            'none yet' if result.sent and result.nothing_yet else {True: 'yes', False: 'NO', None: '-'}[result.fields])


def main(argv=None):
    if (argv if argv is not None else sys.argv[1:]):
        print(__doc__)
        return 2
    say = lambda line='': print(line, flush=True)   # noqa: E731
    fetcher = PoliteFetcher(workflow=WORKFLOW, timeout=TIMEOUT, run_limit=RUN_LIMIT, log=lambda line: say(f'   {line}'))
    try:
        return 0 if Probe(fetcher, out=say).run() else 1
    except HostStopped as refused:      # the first request of all may not be sent from here
        say(f'STOPPED: {refused}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
