#!/usr/bin/env python3
"""The Parliament-record Harvester: who sits for each Lok Sabha seat, and what each sitting member has done there.

    python3 harvest/parliament.py --out <directory> [--published <file>] [--full] [--report <file>]

Every request goes to sansad.in through harvest/politefetch.py: one at a time,
1.5 s apart, named honestly, retried and stopped by its rules. They are sent
only by .github/workflows/harvest-parliament.yml on a GitHub runner; anywhere
else the run is refused before anything is sent and builds nothing (the tests
ask a stand-in, tools/mp_standin.py).

THE DAILY CHECK, every run: four requests.

  1. the list of Lok Sabhas and their sessions. The Lok Sabha is the highest
     listed and the session its last; nothing here names a Lok Sabha, a session
     or a date;
  2. the member list of that Lok Sabha;
  3. the list of private members' bills of that Lok Sabha (a further request for
     each further page of 500);
  4. how many questions that Lok Sabha has, in one row.

From them: `seats` (which seat of the atlas map each seat of the member list
is, harvest/seatmatch.py), `sessions`, `roster` (who sits for every seat of the
map) and `bills` (every private member's bill, with the member who introduced
it when the name on the bill is the name of exactly one member of the list,
with or without the title; a bill it cannot place is kept and marked as not
attributed, and is on no member's page).

THE PASSES, decided from those four answers and from the published manifest
(--published: what `harvest/publish.py --check --published` wrote in the job
before this one, which holds the key; this job holds none):

  a session pass   when today in India is between the latest session's first
                   sitting date and 3 days after its last; or the question
                   total is not the published one; or a seat has a sitting
                   member whose questions are not the ones published for it.
                   The register of each sitting date of the latest session up
                   to today, and each sitting member's questions of that
                   session.
  a full pass      on every 28th day of the calendar; with --full; and for any
                   seat whose published questions of earlier sessions are not
                   that member's for exactly the sessions before the latest
                   (so: the first run, a new session, a new member, or a seat
                   whose earlier sessions were never published). The register of every sitting
                   date of this Lok Sabha, and each such member's whole list
                   of questions, page by page.
  neither          nothing more is asked.

A seat or a register that failed is not remembered. A later run asks for it
again only when one of the above calls for it: a session pass asks for the
latest session alone; a seat's whole list is asked for when what is published of
its earlier sessions is not what is called for, on a 28th day or with --full;
the register of the earlier sessions likewise. So outside a session, with the
question total unchanged, one that was published before and failed on a full
pass waits for the next 28th day or a run with --full.

A document the publisher is holding back (the manifest's `held`) is built again
whatever the day, since it is released only when the same document has been
built on three different days.

From the passes: `attendance.open` and `attendance.past` (the register of the
latest session, and of the earlier ones: for each member number, the mark of
each sitting date), `questions/<seat id>.open` and `.past` (the member's
questions of the latest session, and of the earlier ones: number, subject,
ministry, type, date, session and the link to the official document; never the
text of a question or an answer), and `question-total` (the total of request 4,
built only when no seat failed, so that it always says how far every member's
questions were read). Every document is built only from answers fetched in this
run, names each of them as a source, and passes the provenance gate
(harvest/validate.py) before it is written. index.json says what the run built.

It publishes nothing: harvest/publish.py does that, in another job.

WHAT A FAULT STOPS. The run stops, exits 1 and builds nothing when the session
list or the member list cannot be asked for or read, when the seats of the list
do not pair one to one with the map's, or when a seat has two sitting members:
without those there is no roster. Everything else stops only its own part, and
index.json and the report say under `unbuilt` what is missing and why:

  * the sessions (a date that is not dd/mm/yyyy, ...): `sessions` is not built,
    and no pass is made, since the passes are counted from the sessions;
  * the bills list, the question total, a register: that document is not built;
  * a member's questions (a request that failed after its retries, an answer
    without a field the document is built from, pages that do not add up): that
    seat's two documents are not built. More than 11 seats (2% of 543) failing
    in one run is a block or a changed shape and not the world: then no seat's
    questions are handed on from that run.

The run then exits 0, for the publish job to go on with what is sound;
harvest/publish.py publishes it and then fails. A document that is not built
keeps its published version.

Empty is not zero. A register that answers `[]` has not been put out yet: the
date is listed as pending and no member has a mark for it. A member with no
question in a session is an answer with a total of 0.

Three things are measured and left to the publisher to judge: FLOOR sitting
members for the roster, REGISTER_FLOOR rows for a register that is out, and,
against the version published before, that no member has fewer questions in a
session and no sitting date fewer rows (harvest/mpdocs.py, measures).

A member's row also holds an address, telephone numbers, a date of birth and
family details: none of that is read into a document, an answer is kept only in
a directory that is removed when the run ends, and nothing of a member's row is
printed. The member's title is read, to tell the name on a bill from the title
after it, and is stored nowhere.

--report writes what happened as JSON, for the job that opens the alert issue:
the status, size and time of each request of the daily check and of each
request that failed, how many more were made, the seats that failed and why,
the counts. It holds seat ids, never a member's name.

What is printed is a public workflow log: what happened, which check passed or
failed, the Lok Sabha and the session with its period as sansad.in gives them,
and the fixed thresholds of this file. No figure measured from an answer or a
document is printed, and no seat: those are in the report, and the alert issue
shows them.
"""
import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import mpdocs, seatmatch  # noqa: E402
from harvest.common import DATA, cache_path, sha256_bytes  # noqa: E402
from harvest.politefetch import FetchFailed, HostStopped, PoliteFetcher  # noqa: E402
from harvest.validate import validate  # noqa: E402

SANSAD = 'https://sansad.in'
WORKFLOW = '.github/workflows/harvest-parliament.yml'   # the only place sansad.in is asked from
PUBLISHER = 'sansad'
SITTING = 'Sitting'      # the member list's word for a member who holds the seat today
FLOOR = 500              # sitting members; the house has 543 seats
REGISTER_FLOOR = 500     # rows in the register of a sitting date that is out
PAGE = 600               # rows asked for in the one page of the member list
LIST_PAGE = 500          # rows asked for in a page of bills or of questions
MAX_PAGES = 40           # of one list; more is a list that does not end
AFTER_SESSION = 3        # days after a session's last sitting date on which the session pass still runs
FULL_EVERY = 28          # days: the full pass runs when the day's number in the calendar divides by this
MAX_SEATS_FAILED = mpdocs.MAX_SEATS_FAILED   # 11, 2% of 543; more in one run and no seat's questions are handed on
STALE_DAYS = 3           # days since the published question total was last read or changed, for the alert's stale line
RUN_LIMIT = 150 * 60     # seconds; harvest-parliament.yml's timeout-minutes is longer
TIMEOUT = 60
INDIA = dt.timedelta(hours=5, minutes=30)
MEMBER_FIELDS = ('mpsno', 'firstName', 'lastName', 'partySname', 'partyFname', 'stateName', 'constName', 'status')
QUESTION_FIELDS = ('quesNo', 'subjects', 'lokNo', 'ministry', 'type', 'date', 'sessionNo', 'questionsFilePath')
BILL_FIELDS = ('billNumber', 'billName', 'billYear', 'billCategory', 'ministryName', 'billIntroducedBy', 'billIntroducedDate',
               'billIntroducedFile', 'status')
# The marks of a register, as sansad.in's own legend gives them: signed, signed by the mobile app, signed both ways,
# did not sign, present but forgot to sign, not required. A document stores a mark as its place in this list.
MARKS = ('S', 'S*', 'S#', 'NS', 'NS@', 'NR')
CORE = ('seats', 'sessions', 'roster')       # a gate refusal of one of these stops the run
TOTAL = mpdocs.TOTAL


class Stopped(Exception):
    """A part of the run cannot go on. `what` is the request or document it stopped at.

    `reason` is for the report. `logged` is what the public log says instead, when the reason holds a count or a seat.
    `host`: the run has stopped for the host, so nothing more can be asked of it."""

    def __init__(self, what, reason, status=None, logged=None, host=False):
        super().__init__(f'{what}: {reason}')
        self.what, self.reason, self.status, self.logged, self.host = what, reason, status, logged or reason, host


def text(value):
    """A value of the list as single-spaced text."""
    return ' '.join(str(value if value is not None else '').split())


def whole(value):
    """A number the host writes as 18, "18" or "18 ": the number, or None."""
    digits = str(value).strip()
    return int(digits) if digits.isdecimal() else None


def need(condition, what, reason):
    if not condition:
        raise Stopped(what, reason)


def link(value):
    """An address on sansad.in as the answer gives it, or None: one is never made up here."""
    value = value.strip() if isinstance(value, str) else ''
    return value if value.startswith(SANSAD + '/') else None


def csv(numbers):
    return ','.join(str(number) for number in numbers)


# ---- what each answer must hold ----

def read_loksabha(doc):
    """The number of the highest Lok Sabha in the list of Lok Sabhas: all the roster needs of that answer."""
    what = 'sessions'
    need(isinstance(doc, list) and doc, what, 'not a list of Lok Sabhas')
    for row in doc:
        need(isinstance(row, dict) and 'loksabha' in row, what, 'a Lok Sabha lacks loksabha')
        need(whole(row['loksabha']) is not None, what, 'a loksabha that is not a number')
    return max(whole(row['loksabha']) for row in doc)


def read_sessions(doc, loksabha):
    """The sessions document's data for one Lok Sabha of the list. Raises Stopped when it cannot be built."""
    what = 'sessions'
    latest = next(row for row in doc if whole(row['loksabha']) == loksabha)
    need(isinstance(latest.get('sessions'), list), what, 'the Lok Sabha has no list of sessions')
    sessions = []
    for row in latest['sessions']:
        need(isinstance(row, dict) and all(name in row for name in ('sessionNo', 'sessionPeriod', 'dates')), what,
             'a session lacks sessionNo, sessionPeriod or dates')
        need(whole(row['sessionNo']) is not None and isinstance(row['dates'], list) and isinstance(row['sessionPeriod'], list), what,
             'a session whose number, periods or dates are not what they were')
        try:
            dates = sorted({dt.datetime.strptime(str(day).strip(), '%d/%m/%Y').date().isoformat() for day in row['dates']})
        except ValueError as error:
            raise Stopped(what, 'a sitting date that is not dd/mm/yyyy') from error
        sessions.append({'number': whole(row['sessionNo']), 'periods': [text(period) for period in row['sessionPeriod']], 'dates': dates})
    numbers = [session['number'] for session in sessions]
    need(len(set(numbers)) == len(numbers), what, 'two sessions with one number')
    return {'loksabha': loksabha, 'sessions': sorted(sessions, key=lambda s: s['number'])}


def read_members(doc):
    """The member list's rows, only the fields a document is built from: who represents which seat, for which party."""
    what = 'members'
    need(isinstance(doc, dict) and isinstance(doc.get('membersDtoList'), list), what, 'no membersDtoList')
    meta = doc.get('metaDatasDto')
    need(isinstance(meta, dict) and whole(meta.get('totalElements')) is not None and whole(meta.get('totalPages')) is not None, what,
         'no metaDatasDto with totalElements and totalPages')
    need(whole(meta['totalPages']) == 1 and whole(meta['totalElements']) == len(doc['membersDtoList']), what,
         'the list has more rows than the one page read')
    rows = []
    for row in doc['membersDtoList']:
        need(isinstance(row, dict), what, 'a row is not an object')
        absent = [name for name in MEMBER_FIELDS if name not in row]
        need(not absent, what, f'a row lacks {", ".join(absent)}')
        member = {
            'mpsno': whole(row['mpsno']),
            'name': text(f'{text(row["firstName"])} {text(row["lastName"])}'),
            'party': {'short': text(row['partySname']), 'name': text(row['partyFname'])},
            'state': text(row['stateName']),
            'seat': text(row['constName']),
            'status': text(row['status']),
            'title': text(row.get('initial')),      # to read the name on a bill; in no document
        }
        need(member['mpsno'] is not None, what, 'a member number that is not a number')
        empty = [name for name in ('name', 'state', 'seat', 'status') if not member[name]]
        need(not empty, what, f'a row with an empty {", ".join(empty)}')
        rows.append(member)
    numbers = [member['mpsno'] for member in rows]
    need(len(set(numbers)) == len(numbers), what, 'two rows with one member number')
    return rows


def read_bills(doc):
    """One page of the bills list: (its bills, the pages the list has, the bills the list has)."""
    what = 'bills'
    need(isinstance(doc, dict) and isinstance(doc.get('records'), list), what, 'no records')
    meta = doc.get('_metadata')
    need(isinstance(meta, dict) and whole(meta.get('totalElements')) is not None and whole(meta.get('totalPages')) is not None, what,
         'no _metadata with totalElements and totalPages')
    bills = []
    for row in doc['records']:
        need(isinstance(row, dict), what, 'a bill is not an object')
        absent = [name for name in BILL_FIELDS if name not in row]
        need(not absent, what, f'a bill lacks {", ".join(absent)}')
        bill = {'number': text(row['billNumber']), 'year': whole(row['billYear']), 'title': text(row['billName']),
                'category': text(row['billCategory']) or None, 'ministry': text(row['ministryName']) or None,
                'introduced': None, 'status': text(row['status']) or None, 'text': link(row['billIntroducedFile']),
                'by': text(row['billIntroducedBy']), 'mpsno': None}
        need(bill['number'] and bill['title'] and bill['year'] is not None, what, 'a bill without a number, a year or a title')
        if text(row['billIntroducedDate']):
            try:
                bill['introduced'] = dt.datetime.strptime(text(row['billIntroducedDate'])[:10], '%Y-%m-%d').date().isoformat()
            except ValueError as error:
                raise Stopped(what, 'a date of introduction that is not yyyy-mm-dd') from error
        bills.append(bill)
    return bills, whole(meta['totalPages']), whole(meta['totalElements'])


def envelope(doc, what):
    """The one object the question search answers with: its rows and its total."""
    need(isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict), what, 'not the one object the question search answers with')
    need(isinstance(doc[0].get('listOfQuestions'), list) and whole(doc[0].get('totalRecordSize')) is not None, what,
         'no listOfQuestions and totalRecordSize')
    return doc[0]['listOfQuestions'], whole(doc[0]['totalRecordSize'])


def read_question(row, loksabha):
    """One question as a document keeps it: where its official document is, never its text or its answer."""
    what = 'questions'
    need(isinstance(row, dict), what, 'a question is not an object')
    absent = [name for name in QUESTION_FIELDS if name not in row]
    need(not absent, what, f'a question lacks {", ".join(absent)}')
    number, session = whole(row['quesNo']), whole(row['sessionNo'])
    need(number is not None and session is not None, what, 'a question whose number or session is not a number')
    need(whole(row['lokNo']) == loksabha, what, 'a question of another Lok Sabha')
    try:
        day = dt.datetime.strptime(text(row['date']), '%d.%m.%Y').date().isoformat()
    except ValueError as error:
        raise Stopped(what, 'a question date that is not dd.mm.yyyy') from error
    kind = text(row['type'])
    need(kind, what, 'a question without a type')
    return {'session': session, 'date': day, 'type': kind, 'number': number, 'subject': text(row['subjects']),
            'ministry': text(row['ministry']), 'pdf': link(row['questionsFilePath'])}


def read_register(doc, what):
    """The register of one sitting date: {member number: mark}. Empty when it has not been put out."""
    need(isinstance(doc, list), what, 'a register that is not a list of rows')
    marks = {}
    for row in doc:
        need(isinstance(row, dict) and 'mpsno' in row and 'attendanceStatus' in row, what, 'a register row lacks mpsno or attendanceStatus')
        number, mark = whole(row['mpsno']), text(row['attendanceStatus'])
        need(number is not None, what, 'a member number that is not a number')
        need(mark in MARKS, what, f'a mark that is none of {", ".join(MARKS)}')
        need(marks.get(number, mark) == mark, what, 'two rows of one date give one member two marks')
        marks[number] = mark
    return marks

# ---- the documents ----

def directory(rows, ours):
    """The seat directory for the member list's rows, and {(their state, their seat): seat id}."""
    theirs = {}
    for member in rows:
        seats = theirs.setdefault(member['state'], [])
        if member['seat'] not in seats:
            seats.append(member['seat'])
    try:
        paired = seatmatch.pair(theirs, ours)
    except seatmatch.Unmatched as error:
        raise Stopped('seats', str(error), logged='the check that every state and seat of the list pairs with one of the map failed; '
                                                  'the alert issue says which did not') from error
    data = {
        'states': {code: {'sansad': {'name': state['name'], 'how': state['how']}} for code, state in paired['states'].items()},
        'seats': {uid: {'state': seat['state'], 'name': seat['name'], 'sansad': {'name': seat['theirs'], 'how': seat['how']}}
                  for uid, seat in paired['seats'].items()},
    }
    where = {(paired['states'][seat['state']]['name'], seat['theirs']): uid for uid, seat in paired['seats'].items()}
    return data, where


def roster(rows, where, loksabha):
    """The roster document's data, and how many seats have a sitting member."""
    seats = {uid: {'sitting': None, 'others': []} for uid in sorted(where.values())}
    for member in sorted(rows, key=lambda m: m['mpsno']):
        uid = where[(member['state'], member['seat'])]
        if member['status'] == SITTING:
            if seats[uid]['sitting'] is not None:
                raise Stopped('roster', f'seat {uid} has two sitting members', logged='a seat has two sitting members; the alert issue says which')
            seats[uid]['sitting'] = {'mpsno': member['mpsno'], 'name': member['name'], 'party': member['party']}
        else:
            seats[uid]['others'].append({'mpsno': member['mpsno'], 'name': member['name'], 'status': member['status']})
    return {'loksabha': loksabha, 'seats': seats}, sum(1 for seat in seats.values() if seat['sitting'])


def attribute(bills, rows):
    """Set each bill's `mpsno` where the name on it is the name of exactly one member of the list. Returns how many were placed.

    The list writes a name as first and last name and keeps the title apart; a bill writes the name and then the
    title. So a bill is a member's when what is on it is that member's name, or that name followed by one word the
    list uses as a title. Nothing is matched by likeness, and a name two members share places no bill."""
    key = lambda words: ' '.join(str(words).split()).casefold()
    titles = {key(member['title']).rstrip('.') for member in rows if member['title']}
    named = {}
    for member in rows:
        named.setdefault(key(member['name']), []).append(member['mpsno'])
    placed = 0
    for bill in bills:
        words = key(bill['by']).split()
        found = set(named.get(' '.join(words), []))
        if words and words[-1].rstrip('.') in titles:
            found |= set(named.get(' '.join(words[:-1]), []))
        if len(found) == 1:
            bill['mpsno'] = found.pop()
            placed += 1
    return placed


def bills_data(bills, loksabha):
    number = lambda bill: (whole(bill['number']) is None, whole(bill['number']) or 0, bill['number'])
    return {'loksabha': loksabha, 'bills': sorted(bills, key=lambda bill: (bill['year'], number(bill), bill['title']))}


def attendance(loksabha, sessions, registers):
    """An attendance document's data and its floors, from {sitting date: {member number: mark}}.

    `sessions` are those it covers, each with the sitting dates that were asked about. A date whose register is
    not out is `pending`. A member's marks are one character for each date that has a register, in order: the
    mark's place in MARKS, or `-` where the register has no row for the member."""
    out = [{'number': session['number'], 'dates': [day for day in session['dates'] if registers[day]]} for session in sessions]
    order = [day for session in out for day in session['dates']]
    members = sorted({number for day in order for number in registers[day]})
    data = {'loksabha': loksabha, 'sessions': out, 'marks': list(MARKS),
            'pending': sorted(day for session in sessions for day in session['dates'] if not registers[day]),
            'members': {str(number): ''.join(str(MARKS.index(registers[day][number])) if number in registers[day] else '-' for day in order)
                        for number in members}}
    least = min((len(registers[day]) for day in order), default=None)
    floors = [] if least is None else [{'id': 'register-rows', 'value': least, 'floor': REGISTER_FLOOR, 'passed': least >= REGISTER_FLOOR}]
    return data, floors


def questions_data(uid, mpsno, loksabha, sessions, questions):
    """A member's questions of `sessions`, oldest first."""
    mine = sorted((q for q in questions if q['session'] in sessions), key=lambda q: (q['date'], q['type'], q['number'], q['subject']))
    return {'loksabha': loksabha, 'seat': uid, 'mpsno': mpsno, 'sessions': list(sessions), 'questions': mine}


def covers_questions(loksabha, mpsno, sessions):
    """A questions document's note in the manifest: whose it is and for which sessions."""
    return f'{loksabha}/{mpsno}:{csv(sessions)}'


# ---- which pass ----

SESSION_ON = 'the latest session is on, or ended within 3 days'
TOTAL_MOVED = 'the question total is not the published one'
NEW_MEMBER = 'a seat has a sitting member whose questions are not the published ones'
FULL_DAY = 'it is a 28th day of the calendar'
FULL_ASKED = 'a full pass was asked for'
NOT_COVERED = 'what is published of earlier sessions is not what the session list now calls for'
HELD = 'a document is being held back, and is built again'


def india_date(moment):
    return (moment.astimezone(dt.timezone.utc) + INDIA).date()


def decide(today, loksabha, sessions, sitting, published, total, full=False):
    """What to ask for beyond the daily check.

    `sessions` is the sessions document's list, `sitting` {seat id: member number}, `published` the manifest (None
    when there is none), `total` the question total (None when it could not be read). Returns
    {'members': {seat id: 'whole' | 'session'}, 'registers': {'open': bool, 'past': bool}, 'why': [...]}."""
    entries = published.get('documents') or {} if isinstance(published, dict) else {}
    held = published.get('held') or {} if isinstance(published, dict) else {}
    covers = lambda kind: (entries.get(kind) or {}).get(mpdocs.COVERS) if isinstance(entries.get(kind), dict) else None
    latest, earlier = sessions[-1], [session['number'] for session in sessions[:-1]]
    day = dt.date.fromisoformat
    on = bool(latest['dates']) and day(latest['dates'][0]) <= today <= day(latest['dates'][-1]) + dt.timedelta(days=AFTER_SESSION)
    moved = total is not None and covers(TOTAL) != f'{loksabha}:{total}'
    new = any(not str(covers(f'questions/{uid}.open') or '').startswith(f'{loksabha}/{mpsno}:') for uid, mpsno in sitting.items())
    session_pass = on or moved or new
    due = today.toordinal() % FULL_EVERY == 0
    everyone = bool(full) or due
    members, uncovered, again = {}, False, False
    for uid, mpsno in sorted(sitting.items()):
        open_kind, past_kind = f'questions/{uid}.open', f'questions/{uid}.past'
        past_right = covers(past_kind) == covers_questions(loksabha, mpsno, earlier)
        open_right = covers(open_kind) == covers_questions(loksabha, mpsno, [latest['number']])
        if everyone or not past_right or past_kind in held:
            members[uid] = 'whole'
            uncovered, again = uncovered or not past_right, again or past_kind in held
        elif session_pass or not open_right or open_kind in held:
            members[uid] = 'session'
            uncovered, again = uncovered or not open_right, again or open_kind in held
    past_right = covers('attendance.past') == f'{loksabha}:{csv(earlier)}'
    registers = {'open': session_pass or everyone or covers('attendance.open') != f'{loksabha}:{latest["number"]}' or 'attendance.open' in held,
                 'past': bool(earlier) and (everyone or not past_right or 'attendance.past' in held)}
    uncovered = uncovered or (bool(earlier) and not past_right)
    again = again or any(kind in held for kind in ('attendance.open', 'attendance.past'))
    why = [reason for reason, holds in ((SESSION_ON, on), (TOTAL_MOVED, moved), (NEW_MEMBER, new and published is not None), (FULL_DAY, due),
                                        (FULL_ASKED, bool(full)), (NOT_COVERED, uncovered), (HELD, again)) if holds]
    return {'members': members, 'registers': registers, 'why': why, 'session_pass': session_pass, 'everyone': everyone}


def stale(today, loksabha, sessions, published, total):
    """A session is on, the question total is ahead of the published one, and that one was last read or changed STALE_DAYS ago or more: what to say, or None."""
    entry = ((published or {}).get('documents') or {}).get(TOTAL) if isinstance(published, dict) else None
    latest = sessions[-1]
    if not isinstance(entry, dict) or total is None or not latest['dates']:
        return None
    if not dt.date.fromisoformat(latest['dates'][0]) <= today <= dt.date.fromisoformat(latest['dates'][-1]):
        return None
    had = str(entry.get(mpdocs.COVERS) or '').partition(':')
    try:
        read = dt.datetime.fromisoformat(str(entry.get('fetched_at')).replace('Z', '+00:00'))
    except ValueError:
        return None
    if had[0] != str(loksabha) or whole(had[2]) is None or whole(had[2]) >= total or (today - india_date(read)).days < STALE_DAYS:
        return None
    return {'published_total': whole(had[2]), 'total': total, 'published_read': entry.get('fetched_at'), 'days': (today - india_date(read)).days}

# ---- the run ----

class Check:
    def __init__(self, fetcher, base=SANSAD, data=DATA, cache=None, out=print, wall=None, publisher=PUBLISHER, published=None, full=False, today=None):
        self.fetcher = fetcher
        self.base = base.rstrip('/')
        self.data = Path(data)
        self.cache = Path(cache) if cache else None
        self.say = out
        self._wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
        self.publisher = publisher
        self.published, self.full, self.today = published, full, today
        self.requests = []          # each request of the daily check, and each request of a pass that failed
        self.asked = {}             # how many requests of a pass were made, by what they were for
        self.built, self.unbuilt = [], {}
        self.seats_failed = {}      # seat id -> why its questions were not built
        self.said = {}              # for the report: counts, the pass and why

    def ask(self, what, path, quiet=False):
        """One request: (the answer as JSON, its source block). The bytes are kept for the gate.

        `quiet`: one of the many requests of a pass. It is counted, and only named in the report when it failed."""
        url = self.base + path
        host = url.split('://', 1)[-1].split('/', 1)[0]
        seen = {'what': what, 'host': host, 'status': None, 'bytes': None, 'seconds': None, 'attempts': None}
        if quiet:
            self.asked[what] = self.asked.get(what, 0) + 1
        else:
            self.requests.append(seen)
        try:
            answer = self.fetcher.fetch(url, headers={'Accept': 'application/json'})
        except HostStopped as stopped:
            if not quiet:
                self.say(f'{host}  {what}: not sent - {stopped.why}')
            raise Stopped(what, stopped.why, host=True) from stopped
        except FetchFailed as failed:
            seen.update(status=failed.status, seconds=failed.seconds, attempts=failed.attempts,
                        bytes=len(failed.answer.body) if failed.answer else None)
            if quiet:
                self.requests.append(seen)
            else:
                self.say(f'{host}  {what}: {failed.reason}, {failed.attempts} attempt{"" if failed.attempts == 1 else "s"}')
            raise Stopped(what, failed.reason, failed.status) from failed
        fetched_at = self._wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        seen.update(status=answer.status, bytes=len(answer.body), seconds=round(answer.seconds, 2), attempts=answer.attempts)
        if not quiet:
            self.say(f'{host}  {what}: {answer.status}, attempt {answer.attempts}')
        try:
            if answer.status != 200:
                raise Stopped(what, f'status {answer.status} where 200 is expected', answer.status)
            try:
                doc = json.loads(answer.body.decode('utf-8'))
            except ValueError as error:
                start = answer.body.lstrip()[:15].lower()
                page = 'an HTML page' if start.startswith((b'<html', b'<!doctype html')) else 'not JSON'
                raise Stopped(what, f'{page} where JSON is expected ({answer.header("content-type")})', answer.status) from error
        except Stopped:
            if quiet:
                self.requests.append(seen)
            raise
        if self.cache:
            cache_path(self.cache, url).write_bytes(answer.body)
        return doc, {'publisher': self.publisher, 'url': url, 'sha256': sha256_bytes(answer.body), 'fetched_at': fetched_at}

    def add(self, doc, floors=(), covers=None, gate=True):
        """Take a document for the output. One the provenance gate refuses is not taken: raises Stopped."""
        if gate:
            problems = validate(doc, self.cache)
            if problems:
                raise Stopped(doc['kind'], 'refused by the provenance gate: ' + '; '.join(problems))
        self.built.append((doc, list(floors), covers))

    def part(self, kind, build):
        """Build one document that is not the roster's: a fault leaves it unbuilt, with why, and the run goes on.
        Returns whether the host can still be asked."""
        try:
            build()
        except Stopped as stopped:
            self.unbuilt[kind] = stopped.reason
            self.say(f'   the {kind} document cannot be built: {stopped.logged}. The rest goes on')
            return not stopped.host
        return True

    # -- the daily check --

    def run(self):
        """The daily check and the passes it calls for: ([(document, floors, covers)], {kind: why it could not be built}). Raises Stopped."""
        doc, sessions_source = self.ask('sessions', '/api_ls/business/getAllLoksabhaAndSession?locale=en')
        loksabha = read_loksabha(doc)
        self.say(f'   Lok Sabha {loksabha}')
        sessions = None
        try:
            sessions = read_sessions(doc, loksabha)
            self.add(mpdocs.document('sessions', sessions_source, sessions), gate=False)
        except Stopped as stopped:
            self.unbuilt['sessions'] = stopped.reason
            self.say(f'   the sessions document cannot be built: {stopped.reason}. The roster does not need it, so the check goes on')
        doc, members_source = self.ask('members', f'/api_ls/member?lang=en&loksabha={loksabha}&page=1&size={PAGE}')
        rows = read_members(doc)
        del doc     # the whole rows, with what is not for a document, are not kept past here
        try:
            ours = seatmatch.map_states(self.data)
        except (OSError, ValueError, KeyError, seatmatch.Unmatched) as error:
            raise Stopped('seats', f'the atlas map could not be read ({type(error).__name__})') from error
        seats, where = directory(rows, ours)
        self.say('   every seat of the map paired once, by name or by a clearly closest spelling')
        members, sitting = roster(rows, where, loksabha)
        passed = sitting >= FLOOR
        self.say(f'   the roster {"passed" if passed else "failed"} its check sitting-members, whose floor is {FLOOR}')
        self.add(mpdocs.document('seats', members_source, seats), gate=False)
        self.add(mpdocs.document('roster', members_source, members), [{'id': 'sitting-members', 'value': sitting, 'floor': FLOOR, 'passed': passed}], gate=False)
        reachable = self.part('bills', lambda: self.bills(loksabha, rows))
        total = []
        reachable = reachable and self.part(TOTAL, lambda: total.append(self.total(loksabha)))
        total = total[0] if total else None
        if sessions is None or not sessions['sessions']:
            self.say('   no pass: the sessions could not be read, and the passes are counted from them')
        elif not reachable:
            self.say('   no pass: the run has stopped for the host')
        else:
            self.passes(loksabha, sessions['sessions'], {uid: seat['sitting']['mpsno'] for uid, seat in members['seats'].items() if seat['sitting']}, total)
        return self.built, self.unbuilt

    def bills(self, loksabha, rows):
        bills, sources = [], []
        for page in range(1, MAX_PAGES + 1):
            doc, source = self.ask('bills' if page == 1 else 'bills, a further page',
                                   f'/api_rs/legislation/getBills?loksabha={loksabha}&billType=Private%20Member&page={page}&size={LIST_PAGE}'
                                   '&locale=en&sortOn=billIntroducedDate&sortBy=desc')
            found, pages, count = read_bills(doc)
            sources.append(source)
            bills += found
            if page >= pages or not found:
                break
        need(len(bills) == count, 'bills', 'the pages read do not add up to the total the list gives')
        placed = attribute(bills, rows)
        self.add(mpdocs.document('bills', sources[0], bills_data(bills, loksabha), sources[1:]))
        self.said['bills'] = {'listed': len(bills), 'attributed': placed, 'not_attributed': len(bills) - placed}
        self.say('   the bills document is built; a bill whose name is not exactly one member\'s is kept as not attributed')

    def total(self, loksabha):
        doc, source = self.ask(TOTAL, f'/api_ls/question/qetFilteredQuestionsAns?loksabhaNo={loksabha}&pageNo=1&locale=en&pageSize=1')
        self._total_source = source
        return envelope(doc, TOTAL)[1]

    # -- the passes --

    def passes(self, loksabha, sessions, sitting, total):
        today = self.today or india_date(self._wall())
        latest, earlier = sessions[-1], sessions[:-1]
        self.say(f'   the latest session is {latest["number"]}: {"; ".join(latest["periods"]) or "no period given"}, as sansad.in lists it. '
                 f'Today in India is {today.isoformat()}')
        plan = decide(today, loksabha, sessions, sitting, self.published, total, self.full)
        whole_list = sum(1 for how in plan['members'].values() if how == 'whole')
        self.said['pass'] = {'today': today.isoformat(), 'session': latest['number'], 'why': plan['why'], 'registers': plan['registers'],
                             'members_whole': whole_list, 'members_session': len(plan['members']) - whole_list}
        if not plan['members'] and not any(plan['registers'].values()):
            self.say('   no pass: nothing calls for one')
        else:
            for reason in plan['why']:
                self.say(f'   a pass, because {reason}')
        upto = lambda session: {'number': session['number'], 'dates': [day for day in session['dates'] if dt.date.fromisoformat(day) <= today]}
        reachable = True
        for part, of in (('open', [upto(latest)]), ('past', [upto(session) for session in earlier])):
            if plan['registers'][part] and reachable:
                reachable = self.part(f'attendance.{part}', lambda: self.registers(part, loksabha, of))
        asked = self.questions(loksabha, latest['number'], [session['number'] for session in earlier], sitting, plan['members']) if reachable else {}
        if not reachable and plan['members']:
            self.unbuilt['questions'] = 'the run had stopped for the host before the members\' questions were asked for'
            self.say('   no member\'s questions were asked for: the run had stopped for the host')
        whole_house = not self.seats_failed and 'questions' not in self.unbuilt
        if total is not None and whole_house:
            self.add(mpdocs.document(TOTAL, self._total_source, {'loksabha': loksabha, 'total': total}), covers=f'{loksabha}:{total}')
        elif total is not None:
            self.say(f'   the {TOTAL} document is not handed on: it says how far every member\'s questions were read, and some were not')
            late = stale(today, loksabha, sessions, self.published, total)
            if late:
                self.said['stale'] = late
                self.say(f'   STALE: a session is on, the question total is ahead of the published one, and that one was last read or changed {STALE_DAYS} or more days ago')
        self.said['pass'].update(requests=dict(self.asked), seats_built=len(asked), seats_failed=dict(self.seats_failed))

    def registers(self, part, loksabha, sessions):
        """The attendance document of the latest session (`open`) or of the earlier ones (`past`)."""
        kind = f'attendance.{part}'
        registers, sources = {}, []
        for session in sessions:
            for day in session['dates']:
                doc, source = self.ask(kind, f'/api_ls/member/getMemberAttendanceDateWise?loksabha={loksabha}&session={session["number"]}'
                                             f'&dateOfAttendance={day.replace("-", "/")}&locale=en', quiet=True)
                registers[day] = read_register(doc, kind)
                sources.append(source)
        if not sources:
            self.say(f'   {kind}: no sitting date to ask about yet')
            return
        data, floors = attendance(loksabha, sessions, registers)
        self.add(mpdocs.document(kind, sources[0], data, sources[1:]), floors, f'{loksabha}:{csv(session["number"] for session in sessions)}')
        for floor in floors:
            self.say(f'   {kind} {"passed" if floor["passed"] else "failed"} its check {floor["id"]}, whose floor is {floor["floor"]}')
        self.say(f'   {kind}: every register asked for was answered; one that is not out yet is listed as pending')

    def member(self, uid, mpsno, how, loksabha, latest, earlier):
        """One member's questions: the latest session's (`session`), or the whole list (`whole`), as documents."""
        rows, sources, count = [], [], 0
        for page in range(1, MAX_PAGES + 1):
            doc, source = self.ask('questions', f'/api_ls/question/qetFilteredQuestionsAns?loksabhaNo={loksabha}&pageNo={page}&locale=en'
                                                f'&pageSize={LIST_PAGE}&memberCode={mpsno}' + (f'&sessionNumber={latest}' if how == 'session' else ''),
                                   quiet=True)
            found, count = envelope(doc, 'questions')
            sources.append(source)
            rows += [read_question(row, loksabha) for row in found]
            if len(rows) >= count or not found:
                break
        need(len(rows) == count, 'questions', 'the pages read do not add up to the total the answer gives')
        known = [latest] if how == 'session' else [latest, *earlier]
        need(all(q['session'] in known for q in rows), 'questions',
             'a question of another session than the one asked for' if how == 'session' else 'a question of a session the session list does not have')
        docs = [(mpdocs.document(f'questions/{uid}.open', sources[0], questions_data(uid, mpsno, loksabha, [latest], rows), sources[1:]),
                 covers_questions(loksabha, mpsno, [latest]))]
        if how == 'whole':
            docs.append((mpdocs.document(f'questions/{uid}.past', sources[0], questions_data(uid, mpsno, loksabha, earlier, rows), sources[1:]),
                         covers_questions(loksabha, mpsno, earlier)))
        for doc, _ in docs:
            problems = validate(doc, self.cache)
            if problems:
                raise Stopped(doc['kind'], 'refused by the provenance gate: ' + '; '.join(problems))
        return docs

    def questions(self, loksabha, latest, earlier, sitting, members):
        """Each planned member's questions. A seat that fails is left out; too many, and none is handed on. Returns the seats built."""
        built, ended = {}, None
        for uid, how in sorted(members.items()):
            if ended:       # the job does not keep knocking
                self.seats_failed[uid] = f'not asked: {ended}'
                continue
            try:
                built[uid] = self.member(uid, sitting[uid], how, loksabha, latest, earlier)
            except Stopped as stopped:
                self.seats_failed[uid] = stopped.reason
                if stopped.host:
                    ended = stopped.reason
                elif len(self.seats_failed) > MAX_SEATS_FAILED:
                    ended = f'more than {MAX_SEATS_FAILED} seats had failed'
        if not members:
            return built
        if len(self.seats_failed) > MAX_SEATS_FAILED:
            self.unbuilt['questions'] = (f'more than {MAX_SEATS_FAILED} seats failed in one run, which is a block or a changed answer and not the world: '
                                         'no seat\'s questions are handed on from this run')
            self.say(f'sansad.in  questions: more than {MAX_SEATS_FAILED} seats failed, so no seat\'s questions are handed on. The alert issue says which and why')
            return {}
        for uid, why in self.seats_failed.items():
            self.unbuilt[f'questions/{uid}'] = why
        for uid, docs in built.items():
            for doc, covers in docs:
                self.add(doc, covers=covers, gate=False)
        self.say('sansad.in  questions: ' + ('every member asked about was answered and read' if not self.seats_failed else
                                             f'some seats failed, no more than {MAX_SEATS_FAILED}: the others are handed on. The alert issue says which and why'))
        return built


def write(built, unbuilt, out, cache, harvester, built_at):
    """Gate each document and write it and index.json into `out`. Raises Stopped when the gate refuses one."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    index = {'schema': mpdocs.SCHEMA, 'built_at': built_at, 'harvester': harvester, 'documents': {}, 'unbuilt': unbuilt}
    files = {}
    for doc, floors, *covers in built:
        problems = validate(doc, cache)
        if problems:
            raise Stopped(doc['kind'], 'refused by the provenance gate: ' + '; '.join(problems))
        stored, found = mpdocs.entry(doc, *covers)
        files[mpdocs.filename(found['key'])] = stored
        index['documents'][doc['kind']] = dict(found, floors=floors)
    for name, stored in files.items():      # nothing is written until every document has passed
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(stored)
    (out / mpdocs.INDEX).write_bytes(mpdocs.encode(index))
    return index


def run_url(env):
    if not all(env.get(name) for name in ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')):
        return None
    return f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}'


def read_published(path):
    """The manifest the job before this one read from the bucket: a manifest, or None when the bucket has none. Raises Stopped."""
    try:
        found = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Stopped('published', f'the published manifest handed to this job could not be read ({type(error).__name__})') from error
    if found is not None and not (isinstance(found, dict) and found.get('schema') == mpdocs.SCHEMA and isinstance(found.get('documents'), dict)):
        raise Stopped('published', f'what was handed to this job is not a {mpdocs.SCHEMA} manifest')
    return found


def harvest(out, report=None, fetcher=None, base=SANSAD, data=DATA, say=print, env=None, wall=None, publisher=PUBLISHER, published=None, full=False,
            today=None):
    """The whole run. True when documents were built and written, also when some could not be.

    `published` is the published manifest (or the file `harvest/publish.py --check --published` wrote); None is a
    bucket with nothing published, where every member's whole list is asked for. `today` is the day in India the
    passes are decided for: the clock's, unless a test gives another."""
    env = os.environ if env is None else env
    wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
    built_at = wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    fetcher = fetcher or PoliteFetcher(workflow=WORKFLOW, timeout=TIMEOUT, run_limit=RUN_LIMIT, log=lambda line: say(f'   {line}'))
    said = {'harvester': 'parliament', 'at': built_at, 'ok': False, 'requests': [], 'failure': None, 'documents': {}, 'unbuilt': {}}
    say(f'Daily check started {built_at}; client string: {fetcher.client}')
    with tempfile.TemporaryDirectory() as cache:
        check = None
        try:
            if isinstance(published, (str, Path)):
                published = read_published(published)
            check = Check(fetcher, base=base, data=data, cache=cache, out=say, wall=wall, publisher=publisher, published=published, full=full, today=today)
            index = write(*check.run(), out, cache, {'commit': env.get('GITHUB_SHA'), 'run': run_url(env)}, built_at)
            said['ok'] = True
            said['documents'] = {kind: {'content': found['content'], 'floors': found['floors']} for kind, found in index['documents'].items()
                                 if mpdocs.family(kind)[1] is None}
            said['unbuilt'] = index['unbuilt']
            say(f'Built {", ".join(sorted({mpdocs.family(kind)[0] for kind in index["documents"]}))}: '
                'every document passed the provenance gate. Nothing is published by this job.')
        except Stopped as stopped:
            said['failure'] = {'what': stopped.what, 'reason': stopped.reason, 'status': stopped.status}
            say(f'STOPPED at {stopped.what}: {stopped.logged}. Nothing was built.')
        if check:
            said['requests'] = check.requests
            said.update(check.said)
    if report:
        Path(report).parent.mkdir(parents=True, exist_ok=True)
        Path(report).write_text(json.dumps(said, indent=1) + '\n', encoding='utf-8')
    return said['ok']


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', required=True, help='an empty directory for the documents and index.json')
    ap.add_argument('--published', help='the published manifest, as `harvest/publish.py --check --published` wrote it; without it nothing is taken to be published')
    ap.add_argument('--full', action='store_true', help='a full pass, whatever the day')
    ap.add_argument('--report', help='write what happened here as JSON')
    args = ap.parse_args(argv)
    if Path(args.out).exists() and any(Path(args.out).iterdir()):
        print(f'{args.out} is not empty', file=sys.stderr)
        return 2
    return 0 if harvest(args.out, args.report, say=lambda line='': print(line, flush=True), published=args.published, full=args.full) else 1


if __name__ == '__main__':
    sys.exit(main())
