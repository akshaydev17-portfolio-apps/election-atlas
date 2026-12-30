#!/usr/bin/env python3
"""The Parliament-record Harvester's daily check: who sits for each Lok Sabha seat.

    python3 harvest/parliament.py --out <directory> [--report <file>]

Two requests to sansad.in through harvest/politefetch.py (one at a time, 1.5 s
apart, named honestly, retried and stopped by its rules). They are sent only by
.github/workflows/harvest-parliament.yml on a GitHub runner; anywhere else the
run is refused before anything is sent and builds nothing (the tests ask a
stand-in, tools/mp_standin.py):

  1. the list of Lok Sabhas and their sessions. The Lok Sabha is the highest
     listed; nothing here names a Lok Sabha, a session or a date;
  2. the member list of that Lok Sabha.

From them it builds three documents (harvest/mpdocs.py) into --out, with
index.json, which says what the run built:

  seats      the seat directory: which seat of the atlas map each seat of the
             member list is (harvest/seatmatch.py)
  sessions   that Lok Sabha's sessions, their periods and sitting dates
  roster     for every seat of the map: the sitting member, if there is one,
             with the party as the member list names it, and every other
             member the list has for the seat with the status it gives

It writes nothing else and publishes nothing: harvest/publish.py does that, in
another job. It holds no secret.

One document can be missing. The roster needs only the Lok Sabha's number from
the first answer, so when the sessions in it are not what they were (a sitting
date that is not dd/mm/yyyy, a session without its periods, two with one number)
the other two documents are built and handed on, and index.json and the report
say under `unbuilt` why `sessions` is not there. The run then exits 0, for the
publish job to go on; harvest/publish.py publishes the rest and then fails.

Nothing else is built from part of an answer. The run stops, exits 1 and builds
nothing when a request fails, when the first answer does not give the Lok
Sabha's number, when an answer is not the JSON expected, lacks a
field the documents are built from or holds more pages than were read, when a
seat of the list cannot be paired with exactly one seat of the map, when a seat
has two sitting members, or when a document does not pass the provenance gate
(harvest/validate.py: its source's sha256 must be the hash of the answer this
run fetched). A member's row also holds an address, telephone numbers, a date of
birth and family details: none of that is read into a document, an answer is
kept only in a directory that is removed when the run ends, and nothing of a
member's row is printed.

One thing is measured and left to the publisher to judge, because it takes the
runs before to judge it: FLOOR sitting members. A roster under it is built and
marked, and harvest/publish.py holds it back.

--report writes what happened as JSON, for the job that opens the alert issue:
each request's status, size and time, the count of sitting members, and the
failure in words when there was one. It holds counts, seat ids and seat names,
never a member's name.

What is printed is a public workflow log: what happened, which check passed or
failed, and the fixed thresholds of this file. No figure measured from an answer
or a document is printed, nor the seats that could not be paired: those are in
the report, and the alert issue shows them.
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
PAGE = 600               # rows asked for in the one page of the member list
RUN_LIMIT = 20 * 60      # seconds; harvest-parliament.yml's timeout-minutes is longer
TIMEOUT = 60
MEMBER_FIELDS = ('mpsno', 'firstName', 'lastName', 'partySname', 'partyFname', 'stateName', 'constName', 'status')


class Stopped(Exception):
    """The run cannot go on. `what` is the request or document it stopped at; nothing was built.

    `reason` is for the report. `logged` is what the public log says instead, when the reason holds a count or a seat."""

    def __init__(self, what, reason, status=None, logged=None):
        super().__init__(f'{what}: {reason}')
        self.what, self.reason, self.status, self.logged = what, reason, status, logged or reason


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
        }
        need(member['mpsno'] is not None, what, 'a member number that is not a number')
        empty = [name for name in ('name', 'state', 'seat', 'status') if not member[name]]
        need(not empty, what, f'a row with an empty {", ".join(empty)}')
        rows.append(member)
    numbers = [member['mpsno'] for member in rows]
    need(len(set(numbers)) == len(numbers), what, 'two rows with one member number')
    return rows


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


# ---- the run ----

class Check:
    def __init__(self, fetcher, base=SANSAD, data=DATA, cache=None, out=print, wall=None, publisher=PUBLISHER):
        self.fetcher = fetcher
        self.base = base.rstrip('/')
        self.data = Path(data)
        self.cache = Path(cache) if cache else None
        self.say = out
        self._wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
        self.publisher = publisher
        self.requests = []

    def ask(self, what, path):
        """One request: (the answer as JSON, its source block). The bytes are kept for the gate."""
        url = self.base + path
        host = url.split('://', 1)[-1].split('/', 1)[0]
        seen = {'what': what, 'host': host, 'status': None, 'bytes': None, 'seconds': None, 'attempts': None}
        self.requests.append(seen)
        try:
            answer = self.fetcher.fetch(url, headers={'Accept': 'application/json'})
        except HostStopped as stopped:
            self.say(f'{host}  {what}: not sent - {stopped.why}')
            raise Stopped(what, stopped.why) from stopped
        except FetchFailed as failed:
            seen.update(status=failed.status, seconds=failed.seconds, attempts=failed.attempts,
                        bytes=len(failed.answer.body) if failed.answer else None)
            self.say(f'{host}  {what}: {failed.reason}, {failed.attempts} attempt{"" if failed.attempts == 1 else "s"}')
            raise Stopped(what, failed.reason, failed.status) from failed
        fetched_at = self._wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        seen.update(status=answer.status, bytes=len(answer.body), seconds=round(answer.seconds, 2), attempts=answer.attempts)
        self.say(f'{host}  {what}: {answer.status}, attempt {answer.attempts}')
        if answer.status != 200:
            raise Stopped(what, f'status {answer.status} where 200 is expected', answer.status)
        try:
            doc = json.loads(answer.body.decode('utf-8'))
        except ValueError as error:
            start = answer.body.lstrip()[:15].lower()
            page = 'an HTML page' if start.startswith((b'<html', b'<!doctype html')) else 'not JSON'
            raise Stopped(what, f'{page} where JSON is expected ({answer.header("content-type")})', answer.status) from error
        if self.cache:
            cache_path(self.cache, url).write_bytes(answer.body)
        return doc, {'publisher': self.publisher, 'url': url, 'sha256': sha256_bytes(answer.body), 'fetched_at': fetched_at}

    def run(self):
        """Make the two requests and build the documents: ([(document, floors)], {kind: why it could not be built}). Raises Stopped."""
        doc, sessions_source = self.ask('sessions', '/api_ls/business/getAllLoksabhaAndSession?locale=en')
        loksabha = read_loksabha(doc)
        self.say(f'   Lok Sabha {loksabha}')
        built, unbuilt = [], {}
        try:
            built.append((mpdocs.document('sessions', sessions_source, read_sessions(doc, loksabha)), []))
        except Stopped as stopped:
            unbuilt['sessions'] = stopped.reason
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
        built += [
            (mpdocs.document('seats', members_source, seats), []),
            (mpdocs.document('roster', members_source, members),
             [{'id': 'sitting-members', 'value': sitting, 'floor': FLOOR, 'passed': passed}]),
        ]
        return built, unbuilt


def write(built, unbuilt, out, cache, harvester, built_at):
    """Gate each document and write it and index.json into `out`. Raises Stopped when the gate refuses one."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    index = {'schema': mpdocs.SCHEMA, 'built_at': built_at, 'harvester': harvester, 'documents': {}, 'unbuilt': unbuilt}
    for doc, floors in built:
        problems = validate(doc, cache)
        if problems:
            raise Stopped(doc['kind'], 'refused by the provenance gate: ' + '; '.join(problems))
        stored, found = mpdocs.entry(doc)
        (out / found['key'].rsplit('/', 1)[-1]).write_bytes(stored)
        index['documents'][doc['kind']] = dict(found, floors=floors)
    (out / mpdocs.INDEX).write_bytes(mpdocs.encode(index))
    return index


def run_url(env):
    if not all(env.get(name) for name in ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')):
        return None
    return f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}'


def harvest(out, report=None, fetcher=None, base=SANSAD, data=DATA, say=print, env=None, wall=None, publisher=PUBLISHER):
    """The whole check. True when the documents were built and written, also when the sessions document could not be."""
    env = os.environ if env is None else env
    wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
    built_at = wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    fetcher = fetcher or PoliteFetcher(workflow=WORKFLOW, timeout=TIMEOUT, run_limit=RUN_LIMIT, log=lambda line: say(f'   {line}'))
    said = {'harvester': 'parliament', 'at': built_at, 'ok': False, 'requests': [], 'failure': None, 'documents': {}, 'unbuilt': {}}
    say(f'Daily check started {built_at}; client string: {fetcher.client}')
    with tempfile.TemporaryDirectory() as cache:
        check = Check(fetcher, base=base, data=data, cache=cache, out=say, wall=wall, publisher=publisher)
        try:
            index = write(*check.run(), out, cache, {'commit': env.get('GITHUB_SHA'), 'run': run_url(env)}, built_at)
            said['ok'] = True
            said['documents'] = {kind: {'content': found['content'], 'floors': found['floors']} for kind, found in index['documents'].items()}
            said['unbuilt'] = index['unbuilt']
            say(f'Built {", ".join(sorted(index["documents"]))}: every document passed the provenance gate. Nothing is published by this job.')
        except Stopped as stopped:
            said['failure'] = {'what': stopped.what, 'reason': stopped.reason, 'status': stopped.status}
            say(f'STOPPED at {stopped.what}: {stopped.logged}. Nothing was built.')
        said['requests'] = check.requests
    if report:
        Path(report).parent.mkdir(parents=True, exist_ok=True)
        Path(report).write_text(json.dumps(said, indent=1) + '\n', encoding='utf-8')
    return said['ok']


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', required=True, help='an empty directory for the documents and index.json')
    ap.add_argument('--report', help='write what happened here as JSON')
    args = ap.parse_args(argv)
    if Path(args.out).exists() and any(Path(args.out).iterdir()):
        print(f'{args.out} is not empty', file=sys.stderr)
        return 2
    return 0 if harvest(args.out, args.report, say=lambda line='': print(line, flush=True)) else 1


if __name__ == '__main__':
    sys.exit(main())
