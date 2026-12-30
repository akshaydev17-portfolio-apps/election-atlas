#!/usr/bin/env python3
"""The fund Harvester's weekly pass: every Lok Sabha seat's MPLADS record, from the eSAKSHI portal.

    python3 harvest/fund.py --out <directory> [--report <file>]

Every request is a POST to https://mplads.mospi.gov.in/rest/PreLoginDashboardData/
through harvest/politefetch.py: one at a time, 1.5 s apart, named honestly,
retried and stopped by its rules. Nothing is kept by hand: the states, the
seats, the member rows, the term and the chart names are the portal's own
lists, read in this run.

  1. the states; the terms of the Lok Sabha (the term is the highest "Nth Lok
     Sabha" the portal lists); the names of its charts: 3 requests;
  2. each state's seats: one request a state;
  3. each seat's member rows: one request a seat;
  4. for each member row, in that term: the tiles, each chart, and the works
     recommended: 2 requests and one for each chart name.

The portal's seats are paired with the atlas map's, state by state
(harvest/seatmatch.py, pair_each): by name, or by a spelling that is clearly the
closest on both sides. A document is named by the map's seat id, whatever the
portal calls the seat.

For every seat it builds one document, `fund/<seat id>`, into --out, with
index.json, which says what the run built (harvest/sets.py):

  accounts   every member row of the seat that has anything in this term, each
             with the name the portal gives the row, the name and the term's
             dates its works carry, the five figures of its tiles, its charts
             and its works. A seat can have more than one, or a former
             member's alone; nothing here says whose the seat is today.
  empty      the member rows with nothing in this term, by id and name. A seat
             with no account at all still has its document: that the portal
             has no record for it in this term is a fact, and the page says it.

Each document is built only from answers of this run, names every one of them
as a source with the request that was sent (the gate's `request` field), and
passes the provenance gate (harvest/validate.py) against those answers before
it is written. It writes nothing else and publishes nothing: harvest/publish.py
does that, in another job. It holds no secret.

One seat does not stop another. A seat's document is not built, and the seat is
written into index.json and the report under `failed` with the reason, when a
request for it failed, when an answer is not the JSON expected or lacks a field
the document is built from, when the works and the tile disagree on how many
works there are, when an answer is about another seat, term or chart than the
one asked for, or when the gate refuses the document. The same goes for every
seat of a state whose seats could not be read or do not pair one to one with
the map's. harvest/publish.py keeps the published document of such a seat, and
publishes nothing at all from a run in which more seats failed than its limit.

The run stops, exits 1 and builds nothing when the states, the terms or the
chart names cannot be read, when a state whose seats were read cannot be placed
on the map, or when no seat's document could be built. After five failed
requests in a row the fetcher sends nothing more to the host; every seat not
yet built is then failed without a request.

Only the workflow's own job may ask the portal. Unless the run is
harvest-fund.yml's, on a GitHub-hosted runner (GITHUB_ACTIONS,
RUNNER_ENVIRONMENT and GITHUB_WORKFLOW_REF, as GitHub sets them), the pass
refuses any host that is not this machine before a request is made, exits 1 and
says so: a test, a check of a pull request or a person at a terminal never
reaches mplads.mospi.gov.in through this file. harvest/politefetch.py refuses it too, by the same workflow's name,
before a connection is made.

--report writes what happened as JSON, for the job that opens the alert issue:
how many requests were sent and how long the run took, the requests that
failed, the seats that failed and why, and what the run counted. It holds
counts, seat ids and the portal's names of states and seats, never the name on
a member row.

What is printed is a public workflow log: what happened, by the name of each
kind of request, with each failed request's status and attempts. No figure
measured from an answer or a document is printed, nor a seat: those are in the
report, and the alert issue and the check record show them.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import mpdocs, seatmatch, sets  # noqa: E402
from harvest.common import DATA, cache_path, sha256_bytes  # noqa: E402
from harvest.politefetch import FetchFailed, HostStopped, PoliteFetcher  # noqa: E402
from harvest.validate import validate  # noqa: E402

FUND = 'https://mplads.mospi.gov.in'
PATH = '/rest/PreLoginDashboardData/'
PUBLISHER = 'mospi-mplads'
CONTENT_TYPE = 'application/json; charset=utf-8'     # what the portal's own page sends
HOUSE = 2                           # the portal's number for the Lok Sabha, in every request about a house
WORKS_KEY = 'Works Recommended'     # the tile whose report is every work of a member row
RUN_LIMIT = 225 * 60                # seconds; harvest-fund.yml's timeout-minutes is longer
TIMEOUT = 90
FAILED_REQUESTS_KEPT = 40           # in the report; every one is counted
WORKFLOW = 'harvest-fund.yml'       # the one workflow whose job may ask the portal
LOCAL = ('127.0.0.1', 'localhost', '::1')

TERM = re.compile(r'^(\d+)(?:st|nd|rd|th) Lok Sabha$')
TILE_STARTS = {'allocated': 'Allocated Limit', 'expenditure': 'Expenditure'}      # one figure each: rupees
TILES = {'recommended': 'Works Recommended', 'sanctioned': 'Works Sanctioned', 'completed': 'Works Completed'}     # a count and rupees
CALAMITY = 'Amount consented for Calamity'
TENURE_TILE = 'Current Tenure'
WORK_ID = 'WORK_RECOMMENDATION_DTL_ID'
WORK_FIELDS = (WORK_ID, 'WORK_DESCRIPTION', 'WORK_CATEGORY', 'WORK_STAGE', 'ACTIVITY_NAME', 'IDA_NAME', 'LETTER_NO', 'RECOMMENDED_AMOUNT',
               'RECOMMENDATION_DATE', 'SANCTION_DATE', 'MP_NAME', 'CONSTITUENCY_ID', 'TENURE', 'TENURE_START_DATE', 'TENURE_END_DATE')
TOTAL_ROW = 'Total_Amt'             # the one row of a works report that is no work
NOTHING = ('', 'NA')                # what the portal writes where there is no date
TENURE_DATE = '%b %d, %Y %I:%M:%S %p'       # Jun 4, 2024 12:00:00 AM


class Stopped(Exception):
    """The run cannot go on. `what` is the request it stopped at; nothing was built.

    `reason` is for the report. `logged` is what the public log says instead, when the reason holds a count or a name."""

    def __init__(self, what, reason, status=None, logged=None):
        super().__init__(f'{what}: {reason}')
        self.what, self.reason, self.status, self.logged = what, reason, status, logged or reason


class Failed(Exception):
    """One part of the run cannot be built: a state's seats or a seat's document. The rest goes on.

    `reason` is for the report; `logged` is what the public log says, with no figure, seat or name."""

    def __init__(self, what, reason, logged=None, status=None):
        super().__init__(f'{what}: {reason}')
        self.what, self.reason, self.logged, self.status = what, reason, logged or reason, status


def text(value):
    """A value of the portal's as single-spaced text. The no-break space it puts before a figure is a space."""
    return ' '.join(str(value if value is not None else '').replace('\u00c2\u00a0', ' ').replace('\u00a0', ' ').split())


def need(condition, what, reason, logged=None):
    if not condition:
        raise Failed(what, reason, logged)


def whole(value):
    """A count the portal writes as 7 or "7": the number, or None. True and 7.5 are not counts."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    digits = text(value)
    return int(digits) if digits.isdecimal() else None


def number(value):
    """An amount the portal gives as a number: the number, or None when it is not one."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def rupees(value):
    """An amount written the Indian way, "9,73,94,000.00", as a number; None when it is not one."""
    digits = text(value).replace(',', '')
    return float(digits) if re.fullmatch(r'\d+(\.\d+)?', digits) else None


def listed(doc, what, fields=('ID', 'CAPTION')):
    """A list of the portal's, each row with an id and a name: [(id, name)]. A row listed twice, the same, is one row."""
    id_field, name_field = fields
    need(isinstance(doc, list), what, 'not a list')
    rows = []
    for row in doc:
        need(isinstance(row, dict) and id_field in row and name_field in row, what, f'a row lacks {id_field} or {name_field}')
        found = (whole(row[id_field]), text(row[name_field]))
        need(found[0] is not None and found[1], what, f'a row whose {id_field} is not a number or whose {name_field} is empty')
        if found not in rows:
            rows.append(found)
    need(len({i for i, _ in rows}) == len(rows), what, 'two rows with one id')
    need(len({n for _, n in rows}) == len(rows), what, 'two rows with one name')
    return rows


# ---- what each answer must hold ----

def read_term(doc):
    """(the Lok Sabha's number, the portal's id for that term, its name there): the highest "Nth Lok Sabha" listed."""
    terms = [(int(TERM.match(name).group(1)), term, name) for term, name in listed(doc, 'terms') if TERM.match(name)]
    need(terms, 'terms', 'no term is called "<number>th Lok Sabha"')
    return max(terms)


def read_chart_names(doc):
    need(isinstance(doc, dict) and doc, 'chart names', 'not an object of names')
    names = [text(doc[key]) for key in sorted(doc)]
    need(all(isinstance(doc[key], str) for key in doc) and all(names) and len(set(names)) == len(names), 'chart names', 'a chart name that is empty or given twice')
    return names


def read_tiles(doc, term):
    """The figures of a member row's tiles. Raises Failed when one the documents are built from is not there."""
    what = 'tiles'
    need(isinstance(doc, dict), what, 'not an object of tiles')
    tenure = doc.get(TENURE_TILE)
    need(isinstance(tenure, list) and len(tenure) == 1 and isinstance(tenure[0], dict) and whole(tenure[0].get('ID')) == term, what,
         f'{TENURE_TILE!r} does not name the term asked for')
    tiles = {}
    for name, start in TILE_STARTS.items():
        keys = [key for key in doc if key.startswith(start)]
        need(len(keys) == 1, what, f'not one tile that begins {start!r}')
        value = doc[keys[0]]
        need(isinstance(value, list) and value and rupees(value[0]) is not None, what, f'the tile {keys[0]!r} does not begin with an amount')
        tiles[name] = rupees(value[0])
    counted = dict(TILES, calamity=CALAMITY)
    for name, key in counted.items():
        if name == 'calamity' and key not in doc:
            continue
        value = doc.get(key)
        need(isinstance(value, list) and len(value) >= 2 and whole(value[0]) is not None and rupees(value[1]) is not None, what,
             f'the tile {key!r} is not a count and an amount')
        tiles[name] = {'works' if name != 'calamity' else 'count': whole(value[0]), 'rupees': rupees(value[1])}
    return tiles


def read_chart(doc, name):
    """One chart's figures by its labels. Raises Failed when the answer is not that chart."""
    what = 'chart'
    need(isinstance(doc, dict) and len(doc) == 1 and isinstance(next(iter(doc.values())), dict), what, 'not one chart')
    chart = dict(next(iter(doc.values())))
    need(text(chart.pop('title', None)) == name, what, 'the chart is not the one asked for')
    need(all(isinstance(label, str) and number(value) is not None for label, value in chart.items()), what, 'a figure that is not a number')
    return {text(label): value for label, value in chart.items()}


def tenure_date(value, what):
    try:
        return dt.datetime.strptime(text(value), TENURE_DATE).date().isoformat()
    except ValueError as error:
        raise Failed(what, 'a term date that is not written "Jun 4, 2024 12:00:00 AM"') from error


def read_works(doc, seat, term_name, expected):
    """(the works of a member row, the name on them, the term's dates on them). Raises Failed when the report is not whole."""
    what = 'works'
    need(isinstance(doc, dict) and len(doc) == 1, what, 'not one report')
    rows = next(iter(doc.values()))
    if isinstance(rows, str):       # the portal sends the list as JSON text inside the JSON
        try:
            rows = json.loads(rows)
        except ValueError as error:
            raise Failed(what, 'the report is not JSON') from error
    need(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), what, 'the report is not a list of rows')
    works = [row for row in rows if WORK_ID in row]
    rest = [row for row in rows if WORK_ID not in row]
    need(len(rest) == 1 and number(rest[0].get(TOTAL_ROW)) is not None, what, f'the report does not end in its one {TOTAL_ROW} row',
         'the report does not end in its one total row')
    need(len(works) == expected, what, f'the report holds {len(works)} works and the tile says {expected}',
         'the report and the tile disagree on how many works there are')
    out, names, dates = [], set(), set()
    for row in works:
        absent = [name for name in WORK_FIELDS if name not in row]
        need(not absent, what, f'a work lacks {", ".join(absent)}')
        need(whole(row[WORK_ID]) is not None, what, f'a work whose {WORK_ID} is not a number')
        need(whole(row['CONSTITUENCY_ID']) == seat, what, 'a work of another seat than the one asked for')
        need(text(row['TENURE']) == term_name, what, 'a work of another term than the one asked for')
        amounts = {name: row.get(name) for name in ('RECOMMENDED_AMOUNT', 'SANCTION_AMOUNT')}
        need(all(value is None or number(value) is not None for value in amounts.values()), what, 'an amount that is not a number')
        names.add(text(row['MP_NAME']))
        dates.add((tenure_date(row['TENURE_START_DATE'], what), tenure_date(row['TENURE_END_DATE'], what)))
        gone = lambda value: None if text(value) in NOTHING else text(value)     # noqa: E731
        out.append({
            'id': whole(row[WORK_ID]), 'category': text(row['WORK_CATEGORY']), 'activity': text(row['ACTIVITY_NAME']),
            'description': text(row['WORK_DESCRIPTION']), 'agency': text(row['IDA_NAME']), 'letter_no': text(row['LETTER_NO']),
            'stage': text(row['WORK_STAGE']), 'recommended_amount': amounts['RECOMMENDED_AMOUNT'], 'recommended_date': gone(row['RECOMMENDATION_DATE']),
            'sanctioned_amount': amounts['SANCTION_AMOUNT'], 'sanctioned_date': gone(row['SANCTION_DATE']),
        })
    need(len({work['id'] for work in out}) == len(out), what, 'two works with one id')
    need(len(names) <= 1 and len(dates) <= 1 and '' not in names, what, 'the works are not all in one name and one term\'s dates')
    return (sorted(out, key=lambda work: work['id']), next(iter(names), None),
            dict(zip(('start', 'end'), next(iter(dates)))) if dates else None)


def is_empty(tiles, works):
    """Whether a member row has nothing in the term: no work, and every figure of its tiles nought."""
    figures = [tiles['allocated'], tiles['expenditure'], *[value for name in (*TILES, 'calamity') if name in tiles for value in tiles[name].values()]]
    return not works and not any(figures)


# ---- the run ----

class Pass:
    def __init__(self, fetcher, base=FUND, data=DATA, cache=None, out=print, wall=None, publisher=PUBLISHER, source_base=FUND):
        self.fetcher = fetcher
        self.base = base.rstrip('/')
        self.source_base = source_base.rstrip('/')      # what a document names as its source: the portal, also when a test asks a stand-in
        self.data = Path(data)
        self.cache = Path(cache)
        self.say = out
        self._wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
        self.publisher = publisher
        self.sent = {}              # kind of request -> [sent, failed]
        self.failed_requests = []
        self.host_stopped = False
        self.host = self.source_base.split('://', 1)[-1].split('/', 1)[0]

    def ask(self, what, path, body):
        """One POST: (the answer as JSON, its source block). The bytes are kept for the gate. Raises Failed."""
        if not isinstance(body, str):
            body = json.dumps(body, separators=(',', ':'))
        url = self.source_base + PATH + path
        count = self.sent.setdefault(what, [0, 0])
        try:
            answer = self.fetcher.fetch(self.base + PATH + path, body=body.encode('utf-8'), headers={'Content-Type': CONTENT_TYPE})
        except HostStopped as stopped:
            if not self.host_stopped:
                self.host_stopped = True
                self.say(f'{self.host}  the fetcher sends nothing more to the host in this run: every seat not yet built is failed without a request')
            raise Failed(what, f'not sent: {stopped.why}', 'not sent: the run has stopped for the host') from stopped
        except FetchFailed as failed:
            count[0] += 1
            count[1] += 1
            self.failed_requests.append({'what': what, 'host': self.host, 'status': failed.status, 'attempts': failed.attempts,
                                         'bytes': len(failed.answer.body) if failed.answer else None, 'reason': failed.reason})
            self.say(f'{self.host}  {what}: {failed.reason}, {failed.attempts} attempt{"" if failed.attempts == 1 else "s"}')
            raise Failed(what, failed.reason, status=failed.status) from failed
        count[0] += 1
        fetched_at = self._wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        if answer.attempts > 1:
            self.say(f'{self.host}  {what}: {answer.status}, attempt {answer.attempts}')
        try:
            doc = json.loads(answer.body.decode('iso-8859-1'))      # the portal says its answers are ISO-8859-1
        except ValueError as error:
            start = answer.body.lstrip()[:15].lower()
            page = 'an HTML page' if start.startswith((b'<html', b'<!doctype html')) else 'not JSON'
            count[1] += 1
            self.failed_requests.append({'what': what, 'host': self.host, 'status': answer.status, 'attempts': answer.attempts,
                                         'bytes': len(answer.body), 'reason': f'{page} where JSON is expected'})
            self.say(f'{self.host}  {what}: {page} where JSON is expected')
            raise Failed(what, f'{page} where JSON is expected ({answer.header("content-type")})', f'{page} where JSON is expected') from error
        request = {'method': 'POST', 'body': body}
        cache_path(self.cache, url, request).write_bytes(answer.body)
        return doc, {'publisher': self.publisher, 'url': url, 'sha256': sha256_bytes(answer.body), 'fetched_at': fetched_at, 'request': request}

    def lists(self):
        """The three lists every document rests on. Raises Stopped: without them nothing can be built."""
        try:
            doc, states_source = self.ask('states', 'getStateData', '{}')
            states = listed(doc, 'states', ('STATE_ID', 'STATE_NAME'))
            need(states, 'states', 'no state is listed')
            self.say(f'{self.host}  states: read')
            doc, terms_source = self.ask('terms', 'getTenureData', {'uname': f'0,0,0,{HOUSE}'})
            loksabha, term, term_name = read_term(doc)
            self.say(f'{self.host}  terms: read. Lok Sabha {loksabha}')
            doc, charts_source = self.ask('chart names', 'getPieChartLabels', '')
            charts = read_chart_names(doc)
            self.say(f'{self.host}  chart names: read')
        except Failed as failed:
            raise Stopped(failed.what, failed.reason, failed.status, failed.logged) from failed
        return states, {'loksabha': loksabha, 'id': term, 'name': term_name}, charts, [states_source, terms_source, charts_source]

    def seats_of(self, states):
        """Each state's seats: ({state name: [(seat id, seat name)] or None}, {state name: why not}, {state name: source block})."""
        seats, why, sources = {}, {}, {}
        for state, name in states:
            try:
                doc, sources[name] = self.ask('seats of a state', 'getConstituencyData', {'id': str(state)})
                seats[name] = listed(doc, 'seats of a state')
                need(seats[name], 'seats of a state', 'no seat is listed')
            except Failed as failed:
                seats[name], why[name] = None, failed.reason
                self.say(f'   a state\'s seats could not be read: {failed.logged}. The rest goes on')
        return seats, why, sources

    def account(self, combo, row, name, seat, term, charts, sources):
        """One member row in the term: (the account, whether it is empty). Its requests' source blocks are added to `sources`."""
        doc, source = self.ask('tiles', 'getTilesData', {'uname': combo})
        sources.append(source)
        tiles = read_tiles(doc, term['id'])
        drawn = {}
        for chart in charts:
            doc, source = self.ask('chart', 'getgraphdata', f'{combo},{chart}')       # bare text, not JSON
            sources.append(source)
            drawn[chart] = read_chart(doc, chart)
        doc, source = self.ask('works', 'getTilesReportData', {'combo': combo, 'key': WORKS_KEY})
        sources.append(source)
        works, on_works, tenure = read_works(doc, seat, term['name'], tiles['recommended']['works'])
        return ({'id': row, 'name': name, 'name_on_works': on_works, 'tenure': tenure, 'tiles': tiles, 'charts': drawn, 'works': works},
                is_empty(tiles, works))

    def seat(self, uid, paired, state, seat, term, charts, shared):
        """One seat's document. Raises Failed."""
        state_id, state_name, state_how = state
        seat_id, seat_name = seat
        doc, rows_source = self.ask('member rows', 'getMpAndConstCombo', {'const_combo': f'{seat_id},{HOUSE},'})
        rows = listed(doc, 'member rows')
        sources, accounts, empty = list(shared), [], []
        for row, name in sorted(rows):
            account, nothing = self.account(f'{state_id},{seat_id},{row},{HOUSE},{term["id"]}', row, name, seat_id, term, charts, sources)
            if nothing:
                empty.append({'id': row, 'name': name})
            else:
                accounts.append(account)
        data = {
            'seat': uid, 'state': paired['state'], 'loksabha': term['loksabha'], 'term': term['name'],
            'portal': {'state': {'id': state_id, 'name': state_name, 'how': state_how}, 'seat': {'id': seat_id, 'name': seat_name, 'how': paired['how']}},
            'accounts': accounts, 'empty': empty,
        }
        return sets.part_document(sets.FUND, rows_source, sources, data), {'rows': len(rows), 'accounts': len(accounts),
                                                                             'works': sum(len(account['works']) for account in accounts)}

    def run(self, out):
        """The whole pass: (the set for index.json, what the run counted). Raises Stopped when nothing can be built."""
        states, term, charts, shared = self.lists()
        seats, unread, seat_sources = self.seats_of(states)
        self.say(f'{self.host}  seats of a state: asked of every state listed')
        try:
            ours = seatmatch.map_states(self.data)
        except (OSError, ValueError, KeyError, seatmatch.Unmatched) as error:
            raise Stopped('seats', f'the atlas map could not be read ({type(error).__name__})') from error
        try:
            paired, left_out = seatmatch.pair_each({name: None if found is None else [seat for _, seat in found] for name, found in seats.items()}, ours)
        except seatmatch.Unmatched as error:
            raise Stopped('seats', str(error), logged='the check that every state of the portal\'s list is one state of the map failed; '
                                                      'the alert issue says which was not') from error
        failed = {}
        for code, why in sorted(left_out.items()):
            for uid in ours[code]['seats']:
                failed[uid] = f'no seat of {code} is paired: {why}'
        self.say('   every state is placed on the map; ' + ('the seats of every state pair with the map\'s, one to one' if not left_out else
                                                             'the seats of some states do not pair with the map\'s, and are left out: the alert issue says which'))
        ids = {name: {seat: seat_id for seat_id, seat in found} for name, found in seats.items() if found is not None}
        state_ids = {name: state_id for state_id, name in states}
        parts, counted = {}, {'states': len(states), 'seats': len(paired['seats']), 'by_spelling': 0, 'rows': 0, 'accounts': 0, 'works': 0,
                              'seats_with_no_account': 0, 'seats_with_more_than_one_account': 0}
        counted['by_spelling'] = sum(1 for seat in paired['seats'].values() if seat['how'] != 'exact')
        done_states = set()
        for uid, found in sorted(paired['seats'].items(), key=lambda item: (item[1]['state'], item[0])):
            theirs = paired['states'][found['state']]
            if found['state'] not in done_states and done_states:
                self.say('   one more state\'s seats are done')
            done_states.add(found['state'])
            try:
                doc, seen = self.seat(uid, found, (state_ids[theirs['name']], theirs['name'], theirs['how']),
                                      (ids[theirs['name']][found['theirs']], found['theirs']), term, charts,
                                      [*shared, seat_sources[theirs['name']]])
                problems = validate(doc, self.cache)
                need(not problems, 'gate', 'refused by the provenance gate: ' + '; '.join(problems), 'refused by the provenance gate')
            except Failed as cannot:
                failed[uid] = f'{cannot.what}: {cannot.reason}'
                if not self.host_stopped:
                    self.say(f'   a seat\'s document could not be built, at {cannot.what}: {cannot.logged}. The rest goes on')
                continue
            stored, entry = sets.part_entry(sets.FUND, uid, doc, works=seen['works'])
            path = Path(out) / entry['key'][len(mpdocs.PREFIX):]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(stored)
            parts[uid] = entry
            for name in ('rows', 'accounts', 'works'):
                counted[name] += seen[name]
            counted['seats_with_no_account'] += seen['accounts'] == 0
            counted['seats_with_more_than_one_account'] += seen['accounts'] > 1
        if not parts:
            raise Stopped('seats', 'no seat\'s document could be built: ' + '; '.join(sorted(set(failed.values()))[:5]),
                          logged='no seat\'s document could be built; the alert issue says why')
        return ({'source': shared[0], 'sources': shared[1:], 'data': {'loksabha': term['loksabha'], 'term': term['name']},
                 'parts': parts, 'failed': failed}, counted)


def run_url(env):
    if not all(env.get(name) for name in ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')):
        return None
    return f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}'


def may_not_ask(base, env):
    """Why this run may not ask the host of `base`, or None when it may.

    A host that is this machine (a stand-in) may always be asked. Any other is asked only by the job of
    harvest-fund.yml on a GitHub-hosted runner, told by three values GitHub sets for every job: no test, no check of a
    pull request and nobody at a terminal sends the portal a request by running this file."""
    host = urllib.parse.urlsplit(base).hostname or ''
    if host in LOCAL:
        return None
    missing = [name for name, held in (
        ('GITHUB_ACTIONS is not "true"', env.get('GITHUB_ACTIONS') == 'true'),
        ('RUNNER_ENVIRONMENT is not "github-hosted"', env.get('RUNNER_ENVIRONMENT') == 'github-hosted'),
        (f'GITHUB_WORKFLOW_REF does not name {WORKFLOW}', f'/.github/workflows/{WORKFLOW}@' in (env.get('GITHUB_WORKFLOW_REF') or '')),
    ) if not held]
    if not missing:
        return None
    return f'only the job of {WORKFLOW} on a GitHub-hosted runner may ask {host}, and this is not it: {"; ".join(missing)}'


def harvest(out, report=None, fetcher=None, base=FUND, data=DATA, say=print, env=None, wall=None, clock=time.monotonic):
    """The whole pass. True when at least one seat's document was built and written."""
    env = os.environ if env is None else env
    wall = wall or (lambda: dt.datetime.now(dt.timezone.utc))
    built_at = wall().replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    said = {'harvester': 'fund', 'at': built_at, 'ok': False, 'requests': [], 'requests_sent': {}, 'seconds': None, 'failure': None,
            'documents': {}, 'unbuilt': {}, 'sets': {}}
    refused = may_not_ask(base, env)
    if refused:
        said['failure'] = {'what': 'the guard on who may ask the host', 'reason': refused, 'status': None}
        say(f'REFUSED: {refused}. Nothing was asked and nothing was built.')
        if report:
            Path(report).parent.mkdir(parents=True, exist_ok=True)
            Path(report).write_text(json.dumps(said, indent=1) + '\n', encoding='utf-8')
        return False
    fetcher = fetcher or PoliteFetcher(workflow=f'.github/workflows/{WORKFLOW}', timeout=TIMEOUT, run_limit=RUN_LIMIT, log=lambda line: say(f'   {line}'))
    say(f'Weekly pass started {built_at}; client string: {fetcher.client}')
    started = clock()
    with tempfile.TemporaryDirectory() as cache:
        run = Pass(fetcher, base=base, data=data, cache=cache, out=say, wall=wall)
        try:
            found, counted = run.run(out)
            index = {'schema': mpdocs.SCHEMA, 'built_at': built_at, 'harvester': {'commit': env.get('GITHUB_SHA'), 'run': run_url(env)},
                     'documents': {}, 'unbuilt': {}, 'sets': {sets.FUND: found}}
            Path(out).mkdir(parents=True, exist_ok=True)
            (Path(out) / mpdocs.INDEX).write_bytes(mpdocs.encode(index))
            said['ok'] = True
            said['sets'] = {sets.FUND: {'built': len(found['parts']), 'failed': found['failed'], 'counted': counted}}
            say('Built the fund document of every seat that could be built: each passed the provenance gate. Nothing is published by this job.')
            if found['failed']:
                say('Some seats\' documents could not be built: the alert issue says which and why. The publish job keeps what is published for them.')
        except Stopped as stopped:
            said['failure'] = {'what': stopped.what, 'reason': stopped.reason, 'status': stopped.status}
            say(f'STOPPED at {stopped.what}: {stopped.logged}. Nothing was built.')
        said['requests_sent'] = {what: {'sent': sent, 'failed': failed} for what, (sent, failed) in sorted(run.sent.items())}
        said['requests'] = run.failed_requests[:FAILED_REQUESTS_KEPT]
        said['seconds'] = round(clock() - started)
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
