#!/usr/bin/env python3
"""The United Kingdom's House of Commons general election, as a national record.

    python3 countries/GB/harvest/commons.py --out <dir> --cache <dir> [--write-manifest | --reproduce]

Reads the House of Commons Library's candidate-level results (one row per
candidacy; `source_url` of the election's entry in countries/GB/sources.json) and
writes the record harvest/national_record.py describes: every constituency's contest, its
candidates in result order and the member it returned. The command line is
harvest/national.py's.

Before anything is written the candidacies are compared with two other tables the
same site publishes, and the harvest stops (`Held`) on any difference:

  seats-by-party  political-parties.csv: for every party it lists, constituencies
                  won, votes and constituencies contested. It lists registered
                  parties only, so it does not account for the seats of
                  independents or the Speaker.
  seat-winners    majority.csv: for every constituency, the winner, the winner's
                  party (or that the winner stood as an independent or as the
                  Speaker), the majority and the valid vote count. One row a
                  constituency, so it accounts for every seat.

What the record says of each row, and where the source is normalized:

  party      `GB:<abbreviation>` as the file prints it (`GB:Lab`). Where one
             abbreviation is printed for several parties (`Green`: the Green Party,
             the Scottish Green Party and the Green Party Northern Ireland), every
             one of them carries its Members' Names Information Service id as well
             (`GB:Green-44`), so no two parties share a code. A candidate no party
             nominated is `GB:Ind` (Independent) or, standing as the Commons
             Speaker, `GB:Spk` (Speaker), the abbreviations the file's own result
             summaries use ("Ind gain from Lab", "Spk hold").
  candidate  given name, then family name, joined with one space. A name the
             file carries UTF-8 encoded twice is repaired (`repaired`), and the
             record's note says how many were.
  adjunct    a joint candidacy (Labour and Co-operative) keeps its main party as its
             party and names the adjunct party in the candidacy's `extra`.
  region     the file's four countries, by their ISO 3166-2 code (REGIONS).
  seat       numbered by the constituency's ONS geographic code; the delimitation
             is the year the file's boundary set started.
"""
import csv
import io
import sys
from collections import Counter, OrderedDict
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from harvest import national  # noqa: E402
from harvest.common import SourceShapeError  # noqa: E402
from harvest.national_record import Held, path_of  # noqa: E402

COUNTRY = 'GB'
ELECTION = 'commons-2024'
HOUSE = {'id': 'GB:commons', 'kind': 'lower', 'name': 'House of Commons', 'system': 'fptp', 'national': True,
         'region': 'GB'}
# The file's countries (ONS geographic code) by ISO 3166-2:GB code.
REGIONS = {'E92000001': ('GB-ENG', 'England'), 'S92000003': ('GB-SCT', 'Scotland'),
           'W92000004': ('GB-WLS', 'Wales'), 'N92000002': ('GB-NIR', 'Northern Ireland')}
INDEPENDENT = {'code': 'GB:Ind', 'name': 'Independent', 'abbreviation': 'Ind'}
SPEAKER = {'code': 'GB:Spk', 'name': 'Speaker', 'abbreviation': 'Spk'}
NOTE = ('Published result of the general election to the House of Commons, as the House of Commons Library '
        'compiled and verified it from each returning officer\'s result notice. Normalized by the Election Atlas: '
        'candidate names are joined (given name, family name), parties are keyed by the file\'s abbreviations, '
        'and the file\'s four countries carry their ISO 3166-2 codes.')
REPAIR_NOTE = 'Candidate names the file carries UTF-8 encoded twice are repaired; {} in this election.'


def rows_of(body: bytes, columns, what):
    """A CSV body as dict rows; a column the harvester reads must be there."""
    try:
        text = body.decode('utf-8-sig')
    except UnicodeDecodeError as e:
        raise SourceShapeError(f'{what}: not UTF-8 ({e})')
    reader = csv.DictReader(io.StringIO(text, newline=''))
    missing = [c for c in columns if c not in (reader.fieldnames or [])]
    if missing:
        raise SourceShapeError(f'{what}: no column {", ".join(repr(c) for c in missing)}')
    rows = list(reader)
    if not rows:
        raise SourceShapeError(f'{what}: no rows')
    return rows


def repaired(text):
    """`text` with a second UTF-8 encoding undone, when its characters, taken as
    bytes, are themselves UTF-8 (so encoding the result again gives `text` back);
    anything else as it is."""
    try:
        return text.encode('latin-1').decode('utf-8')
    except UnicodeError:
        return text


def name_part(value):
    """A given or a family name: repaired first, as the second byte of a doubly
    encoded letter can be a character that splitting on whitespace would drop."""
    return ' '.join(repaired(value).split())


def count(row, column, what):
    v = (row[column] or '').strip()
    if not v.isdigit():
        raise SourceShapeError(f'{what}: {column} is {row[column]!r}, not a count')
    return int(v)


def flag(row, column, what):
    v = row[column]
    if v not in ('true', 'false'):
        raise SourceShapeError(f'{what}: {column} is {v!r}, not true or false')
    return v == 'true'


CANDIDACY_COLUMNS = (
    'General election polling date', 'General election is notional', 'Total electorate in general election',
    'Total valid votes in general election', 'Total invalid votes in general election', 'Country name',
    'Country geographic code', 'Constituency name', 'Constituency geographic code', 'Boundary set start date',
    'Electorate', 'Election polling date', 'Election is by-election', 'Election valid vote count',
    'Election invalid vote count', 'Election result summary', 'Candidate family name', 'Candidate given name',
    'Main party name', 'Main party abbreviation', 'Main party MNIS ID', 'Main party URL', 'Adjunct party name',
    'Adjunct party abbreviation', 'Candidate is standing as Commons Speaker', 'Candidate is standing as independent',
    'Candidate is notional political party aggregate', 'Candidate vote count', 'Majority', 'Candidate result position')


class Parties:
    """Party codes for one file: `GB:<abbreviation>`, with the MNIS id added for
    every party of an abbreviation the file prints for more than one."""

    def __init__(self, printed):
        """`printed`: every (abbreviation, name, MNIS id, url) the file prints for a party."""
        by_abbreviation = {}
        for abbreviation, name, mnis, url in printed:
            by_abbreviation.setdefault(abbreviation, set()).add((name, mnis, url))
        self.entries = {}
        for abbreviation, parties in sorted(by_abbreviation.items()):
            if not abbreviation.strip() or abbreviation in (INDEPENDENT['abbreviation'], SPEAKER['abbreviation']):
                raise SourceShapeError(f'a party is abbreviated {abbreviation!r}')
            if len({name for name, _mnis, _url in parties}) != len(parties):
                raise SourceShapeError(f'two parties abbreviated {abbreviation!r} share a name')
            for name, mnis, url in sorted(parties):
                if not name or not mnis.isdigit():
                    raise SourceShapeError(f'party {abbreviation!r} has name {name!r} and MNIS id {mnis!r}')
                code = f'GB:{abbreviation}' if len(parties) == 1 else f'GB:{abbreviation}-{mnis}'
                self.entries[(abbreviation, name)] = OrderedDict(
                    code=code, name=name, abbreviation=abbreviation, extra=OrderedDict(mnis_id=int(mnis), url=url))
        self.entries[('', INDEPENDENT['name'])] = OrderedDict(INDEPENDENT)
        self.entries[('', SPEAKER['name'])] = OrderedDict(SPEAKER)

    def of(self, abbreviation, name, speaker, independent, what):
        """The entry for a candidacy's (or a winner's) party columns."""
        if abbreviation or name:
            if speaker or independent:
                raise SourceShapeError(f'{what}: a party candidate marked as Speaker or independent')
            entry = self.entries.get((abbreviation, name))
            if entry is None:
                raise SourceShapeError(f'{what}: party {name!r} ({abbreviation!r}) is not in the candidacies')
            return entry
        if speaker == independent:
            raise SourceShapeError(f'{what}: no party, and not exactly one of Speaker and independent')
        return self.entries[('', SPEAKER['name'] if speaker else INDEPENDENT['name'])]


def read_seats(body):
    """(rows, parties, contests in file order, polling date): every constituency in
    the file, each checked on its own. Each contest is the record's, plus `_party`
    entries kept for the cross-checks and `_repaired`, its count of repaired names. Whether the constituencies are the whole
    election is `read_candidacies`'s question, not this function's."""
    rows = rows_of(body, CANDIDACY_COLUMNS, 'candidacies')
    for column, want in (('General election is notional', 'false'), ('Election is by-election', 'false'),
                         ('Candidate is notional political party aggregate', 'false')):
        if {r[column] for r in rows} != {want}:
            raise SourceShapeError(f'candidacies: {column} is not {want!r} in every row')
    for column in ('General election polling date', 'Election polling date', 'Boundary set start date',
                   'Total electorate in general election', 'Total valid votes in general election',
                   'Total invalid votes in general election'):
        if len({r[column] for r in rows}) != 1:
            raise SourceShapeError(f'candidacies: {column} differs between rows')
    first = rows[0]
    polled = first['General election polling date']
    if first['Election polling date'] != polled:
        raise SourceShapeError('candidacies: the constituencies did not poll on the general election\'s date')

    parties = Parties({(r['Main party abbreviation'], r['Main party name'], r['Main party MNIS ID'], r['Main party URL'])
                       for r in rows if r['Main party abbreviation'] or r['Main party name']})
    by_seat = OrderedDict()
    for r in rows:
        by_seat.setdefault(r['Constituency geographic code'], []).append(r)
    contests = []
    for code, group in by_seat.items():
        name = group[0]['Constituency name']
        what = f'candidacies: {name}'
        for column in ('Constituency name', 'Country geographic code', 'Electorate', 'Election valid vote count',
                       'Election invalid vote count', 'Election result summary'):
            if len({r[column] for r in group}) != 1:
                raise SourceShapeError(f'{what}: {column} differs between its rows')
        if not code or not name:
            raise SourceShapeError(f'{what}: a constituency without a code or a name')
        region = REGIONS.get(group[0]['Country geographic code'])
        if region is None or region[1] != group[0]['Country name']:
            raise SourceShapeError(f'{what}: country {group[0]["Country name"]!r} '
                                   f'({group[0]["Country geographic code"]!r}) is not one of the four')
        group = sorted(group, key=lambda r: count(r, 'Candidate result position', what))
        if [count(r, 'Candidate result position', what) for r in group] != list(range(1, len(group) + 1)):
            raise SourceShapeError(f'{what}: result positions are not 1 to {len(group)}')
        candidacies, entries, mended = [], [], 0
        for r in group:
            entry = parties.of(r['Main party abbreviation'], r['Main party name'],
                               flag(r, 'Candidate is standing as Commons Speaker', what),
                               flag(r, 'Candidate is standing as independent', what), what)
            printed = (r['Candidate given name'], r['Candidate family name'])
            given, family = map(name_part, printed)
            mended += any(repaired(v) != v for v in printed)
            if not given or not family:
                raise SourceShapeError(f'{what}: a candidate without a given or a family name')
            k = OrderedDict(party=entry['code'], candidate=f'{given} {family}', votes=count(r, 'Candidate vote count', what))
            if r['Adjunct party name'] or r['Adjunct party abbreviation']:
                k['extra'] = OrderedDict(adjunct=OrderedDict(name=r['Adjunct party name'],
                                                             abbreviation=r['Adjunct party abbreviation']))
            candidacies.append(k)
            entries.append(entry)
        valid = count(group[0], 'Election valid vote count', what)
        if sum(k['votes'] for k in candidacies) != valid:
            raise SourceShapeError(f'{what}: its candidates\' votes do not add up to its valid vote count')
        if len(candidacies) > 1 and candidacies[0]['votes'] <= candidacies[1]['votes']:
            raise SourceShapeError(f'{what}: the candidate in position 1 does not have the most votes')
        majority = count(group[0], 'Majority', what)
        if len(candidacies) > 1 and majority != candidacies[0]['votes'] - candidacies[1]['votes']:
            raise SourceShapeError(f'{what}: the majority is not the winner\'s lead over the runner-up')
        contests.append(OrderedDict(
            seat=OrderedDict(number=code, name=name, region=region[0]),
            held_on=polled,
            extra=OrderedDict(electorate=count(group[0], 'Electorate', what), valid_votes=valid,
                              invalid_votes=count(group[0], 'Election invalid vote count', what),
                              majority=majority, summary=group[0]['Election result summary']),
            candidacies=candidacies,
            elected=[OrderedDict(member=candidacies[0]['candidate'], party=candidacies[0]['party'])],
            _party=entries,
            _repaired=mended))
    return rows, parties, contests, polled


def read_candidacies(body):
    """(parties, contests in file order, the file's own totals, polling date, the
    year its boundaries started). The constituencies must add up to the totals the
    file prints for the whole election, so part of the file is refused."""
    rows, parties, contests, polled = read_seats(body)
    first = rows[0]
    totals = OrderedDict(electorate=count(first, 'Total electorate in general election', 'candidacies'),
                         valid_votes=count(first, 'Total valid votes in general election', 'candidacies'),
                         invalid_votes=count(first, 'Total invalid votes in general election', 'candidacies'))
    for key in totals:
        if sum(c['extra'][key] for c in contests) != totals[key]:
            raise SourceShapeError(f'candidacies: the constituencies\' {key} do not add up to the file\'s total')
    year = first['Boundary set start date'][:4]
    if not year.isdigit():
        raise SourceShapeError(f'candidacies: boundary set start date is {first["Boundary set start date"]!r}')
    return parties, contests, totals, polled, int(year)


def ranked(seats):
    """'Labour 411, Conservative 121, ...' for {party name: seats}, most seats first."""
    return ', '.join(f'{name} {n}' for name, n in sorted(seats.items(), key=lambda kv: (-kv[1], kv[0])) if n)


def check_seats_by_party(parties, contests, body):
    """political-parties.csv against the candidacies; (detail, differences)."""
    table = rows_of(body, ('Party name', 'Party abbreviation', 'Party MNIS ID', 'Constituencies contested', 'Votes',
                           'Constituencies won'), 'party table')
    rebuilt = {}
    for c in contests:
        for entry, k in zip(c['_party'], c['candidacies']):
            r = rebuilt.setdefault(entry['code'], [0, 0, set()])
            r[1] += k['votes']
            r[2].add(c['seat']['number'])
        rebuilt[c['_party'][0]['code']][0] += 1
    listed, differences, seats = set(), [], {}
    for row in table:
        what = f'party table: {row["Party name"]}'
        entry = parties.of(row['Party abbreviation'], row['Party name'], False, False, what)
        if str(entry['extra']['mnis_id']) != row['Party MNIS ID'] or entry['code'] in listed:
            raise SourceShapeError(f'{what}: listed twice, or under another MNIS id')
        listed.add(entry['code'])
        won, votes, contested = rebuilt.get(entry['code'], [0, 0, set()])
        said = (count(row, 'Constituencies won', what), count(row, 'Votes', what), count(row, 'Constituencies contested', what))
        if said != (won, votes, len(contested)):
            differences.append(f'{row["Party name"]}: the table says {said[0]} won, {said[1]} votes, {said[2]} contested; '
                               f'the candidacies give {won}, {votes}, {len(contested)}')
        seats[row['Party name']] = said[0]
    unlisted = {INDEPENDENT['code'], SPEAKER['code']}
    for code in sorted(set(rebuilt) - listed - unlisted):
        differences.append(f'{code}: in the candidacies, not in the party table')
    outside = sum(rebuilt.get(code, [0])[0] for code in unlisted)
    detail = (f'{len(table)} parties: constituencies won, votes and constituencies contested all equal '
              f'({ranked(seats)}). The table lists registered parties only: it accounts for {sum(seats.values())} '
              f'of the {len(contests)} seats, and not for the {outside} that independents and the Speaker won.')
    return detail, differences


def check_seat_winners(parties, contests, body):
    """majority.csv against the candidacies; (detail, differences)."""
    table = rows_of(body, ('Constituency name', 'Constituency geographic code', 'Winning candidate family name',
                           'Winning candidate given name', 'Winning main party name', 'Winning main party abbreviation',
                           'Winning adjunct party abbreviation', 'Winning candidate standing as Commons Speaker',
                           'Winning candidate standing as independent', 'Majority', 'Valid vote count'), 'winners table')
    said = {}
    for row in table:
        what = f'winners table: {row["Constituency name"]}'
        if row['Constituency geographic code'] in said:
            raise SourceShapeError(f'{what}: listed twice')
        entry = parties.of(row['Winning main party abbreviation'], row['Winning main party name'],
                           flag(row, 'Winning candidate standing as Commons Speaker', what),
                           flag(row, 'Winning candidate standing as independent', what), what)
        member = ' '.join(filter(None, (name_part(row['Winning candidate given name']),
                                        name_part(row['Winning candidate family name']))))
        said[row['Constituency geographic code']] = (
            row['Constituency name'], member, entry['code'], row['Winning adjunct party abbreviation'],
            count(row, 'Majority', what), count(row, 'Valid vote count', what))
    differences, seats = [], Counter()
    for c in contests:
        winner = c['candidacies'][0]
        ours = (c['seat']['name'], winner['candidate'], winner['party'],
                winner.get('extra', {}).get('adjunct', {}).get('abbreviation', ''),
                c['extra']['majority'], c['extra']['valid_votes'])
        theirs = said.pop(c['seat']['number'], None)
        if theirs != ours:
            differences.append(f'{c["seat"]["name"]}: the table says {theirs}; the candidacies give {ours}')
        seats[c['_party'][0]['name']] += 1
    differences += [f'{row[0]}: in the winners table, not in the candidacies' for row in said.values()]
    detail = (f'{len(table)} constituencies: winner, winner\'s party, majority and valid votes all equal. '
              f'{sum(seats.values())} seats: {ranked(seats)}.')
    return detail, differences


CHECKS = {'seats-by-party': check_seats_by_party, 'seat-winners': check_seat_winners}


def build(election, got):
    """The national record from the fetched files ({url: fetch result}); `Held` when
    a second table disagrees."""
    parties, contests, totals, polled, delimitation = read_candidacies(got[election['source_url']]['bytes'])
    if int(polled[:4]) != election['year']:
        raise SourceShapeError(f'the file is the election of {polled}, not of {election["year"]}')
    cross_checks, held = [], []
    for i, second in enumerate(election['second_tables']):
        detail, differences = CHECKS[second['check']](parties, contests, got[second['url']]['bytes'])
        if differences:
            held.append(f'{second["check"]} ({second["url"]}): {len(differences)} difference(s)\n  '
                        + '\n  '.join(differences[:20]))
        cross_checks.append(OrderedDict(check=second['check'], second=i, outcome='match', detail=detail))
    if held:
        raise Held('\n'.join(held))
    used = {k['party'] for c in contests for k in c['candidacies']}
    regions = sorted({c['seat']['region'] for c in contests})
    names = dict(REGIONS.values())
    publisher = election['publisher']
    record = OrderedDict(
        schema=1,
        provenance='published',
        country=COUNTRY,
        house=OrderedDict(HOUSE),
        election=OrderedDict(year=election['year'], label=None, held_from=polled, held_to=polled, status=election['status']),
        path='',
        note=f"{NOTE} {REPAIR_NOTE.format(sum(c['_repaired'] for c in contests))}",
        licence=OrderedDict(national.licence_block(election['publisher_entry'])),
        source=OrderedDict(national.source_block(publisher, got[election['source_url']])),
        sources=[OrderedDict(national.source_block(publisher, got[t['url']])) for t in election['second_tables']],
        cross_checks=cross_checks,
        regions=[OrderedDict(code=COUNTRY, name=election['country_name'], kind='nation')]
        + [OrderedDict(code=code, name=names[code], kind='constituent-country') for code in regions],
        parties=sorted((e for e in parties.entries.values() if e['code'] in used), key=lambda e: e['code']),
        seat_defaults=OrderedDict(tier='district', magnitude=1, delimitation=delimitation),
        totals=OrderedDict(totals, seats=len(contests), candidacies=sum(len(c['candidacies']) for c in contests)),
        contests=[OrderedDict((k, v) for k, v in c.items() if not k.startswith('_')) for c in contests],
    )
    record['path'] = path_of(record)
    return record


if __name__ == '__main__':
    sys.exit(national.main(COUNTRY, ELECTION, build, description=__doc__.split('\n\n')[0]))
