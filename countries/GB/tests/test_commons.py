#!/usr/bin/env python3
"""The House of Commons harvester, fed real lines of the Library's files.

    python3 countries/GB/tests/test_commons.py

Each test feeds the committed excerpts (fixtures/: the files' own header and the
unaltered lines of seven constituencies; fixtures.json says what they were cut
from) into one function of countries/GB/harvest/commons.py. None of them fetches
anything, and none shows that the whole election harvests, cross-checks or
imports: the full files are compared only by a real harvest, whose record the
committed manifest names by sha256.

The negative tests plant one wrong figure in a copy of an excerpt and require
the harvester to hold the election or refuse the file.
"""
import csv
import hashlib
import importlib.util
import io
import json
import sys
import unittest
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FIXTURES = HERE / 'fixtures'
sys.path.insert(0, str(REPO))
from harvest import national_record as national  # noqa: E402
from harvest.common import SourceShapeError  # noqa: E402
from harvest.national import election_entry  # noqa: E402

spec = importlib.util.spec_from_file_location('gb_commons', HERE.parent / 'harvest' / 'commons.py')
commons = importlib.util.module_from_spec(spec)
spec.loader.exec_module(commons)

INDEX = json.loads((FIXTURES / 'fixtures.json').read_text(encoding='utf-8'))
CANDIDACIES = (FIXTURES / 'candidacies-excerpt.csv').read_bytes()
PARTIES = (FIXTURES / 'political-parties-excerpt.csv').read_bytes()
WINNERS = (FIXTURES / 'majority-excerpt.csv').read_bytes()
EXCERPT = json.loads((FIXTURES / 'bucket' / INDEX['record']['key']).read_bytes(), object_pairs_hook=OrderedDict)
ELECTION = election_entry('GB', 'commons-2024')


def planted(body, old, new):
    """A copy of an excerpt with one value changed; the value must be there exactly once."""
    assert body.count(old) == 1, (old, body.count(old))
    return body.replace(old, new)


def got(candidacies=CANDIDACIES, parties=PARTIES, winners=WINNERS):
    """The three files as the fetch hands them to build()."""
    urls = [ELECTION['source_url']] + [t['url'] for t in ELECTION['second_tables']]
    return {url: {'url': url, 'bytes': body, 'sha256': hashlib.sha256(body).hexdigest(),
                  'fetched_at': '2026-12-28T13:21:28Z'}
            for url, body in zip(urls, (candidacies, parties, winners))}


def contests_of(body=CANDIDACIES):
    """The seats of an excerpt, each parsed and checked on its own (read_seats)."""
    _rows, parties, contests, _polled = commons.read_seats(body)
    return parties, contests


def record_contests(contests):
    return [OrderedDict((k, v) for k, v in c.items() if not k.startswith('_')) for c in contests]


def party_table_of(contests):
    """The real party rows, their three figures replaced by these contests' own."""
    rows = list(csv.reader(io.StringIO(PARTIES.decode('utf-8-sig'))))
    head = rows[0]
    name, abbreviation = head.index('Party name'), head.index('Party abbreviation')
    figures = {}
    for c in contests:
        for entry, k in zip(c['_party'], c['candidacies']):
            f = figures.setdefault((entry.get('abbreviation'), entry['name']), [0, 0, 0])
            f[1] += k['votes']
            f[2] += 1
        first = c['_party'][0]
        figures[(first.get('abbreviation'), first['name'])][0] += 1
    for row in rows[1:]:
        won, votes, contested = figures[(row[abbreviation], row[name])]
        row[head.index('Constituencies won')] = str(won)
        row[head.index('Votes')] = str(votes)
        row[head.index('Constituencies contested')] = str(contested)
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows(rows)
    return out.getvalue().encode()


class TheFixturesAreWhatTheySay(unittest.TestCase):
    def test_each_excerpt_has_the_sha256_recorded_for_it(self):
        for f in INDEX['files']:
            body = (FIXTURES / f['file']).read_bytes()
            self.assertEqual(hashlib.sha256(body).hexdigest(), f['sha256'], f['file'])
            self.assertEqual(len(body), f['size'], f['file'])

    def test_each_excerpt_was_cut_from_a_file_the_manifest_names(self):
        entry = national.load_manifest(national.manifest_path('GB'))['records'][0]
        named = {s['url']: s['sha256'] for s in entry['sources']}
        for f in INDEX['files']:
            self.assertEqual(named[f['cut_from']['url']], f['cut_from']['sha256'], f['file'])
        self.assertEqual(INDEX['record']['cut_from'], entry['sha256'])

    def test_the_record_excerpt_is_marked_and_keyed_by_its_own_sha256(self):
        raw = (FIXTURES / 'bucket' / INDEX['record']['key']).read_bytes()
        self.assertEqual(national.key_of(hashlib.sha256(raw).hexdigest()), INDEX['record']['key'])
        self.assertEqual(EXCERPT['excerpt'], {'of': INDEX['record']['cut_from'], 'contests': 7})
        self.assertEqual(national.serialize(EXCERPT), raw)


class ReadingTheCandidacies(unittest.TestCase):
    def test_the_seven_seats_parse_to_the_contests_of_the_real_record(self):
        _parties, contests = contests_of()
        by_seat = {c['seat']['name']: c for c in record_contests(contests)}
        self.assertEqual(sorted(by_seat), sorted(INDEX['seats']))
        for c in EXCERPT['contests']:
            self.assertEqual(json.dumps(by_seat[c['seat']['name']], ensure_ascii=False),
                             json.dumps(c, ensure_ascii=False), c['seat']['name'])

    def test_a_seat_in_each_of_the_four_countries(self):
        _parties, contests = contests_of()
        self.assertEqual({c['seat']['name']: c['seat']['region'] for c in contests if c['seat']['name'] in
                          ('Aldershot', 'Belfast South and Mid Down', 'Edinburgh North and Leith', 'Ynys Môn')},
                         {'Aldershot': 'GB-ENG', 'Belfast South and Mid Down': 'GB-NIR',
                          'Edinburgh North and Leith': 'GB-SCT', 'Ynys Môn': 'GB-WLS'})

    def test_the_three_parties_abbreviated_green_get_three_codes(self):
        parties, contests = contests_of()
        greens = {e['name']: e['code'] for e in parties.entries.values() if e.get('abbreviation') == 'Green'}
        self.assertEqual(greens, {'Green Party': 'GB:Green-44', 'Scottish Green Party': 'GB:Green-1057',
                                  'Green Party Northern Ireland': 'GB:Green-1113'})
        standing = {c['seat']['name']: {k['party'] for k in c['candidacies']} for c in contests}
        self.assertIn('GB:Green-44', standing['Aldershot'])
        self.assertIn('GB:Green-1057', standing['Edinburgh North and Leith'])
        self.assertIn('GB:Green-1113', standing['Belfast South and Mid Down'])

    def test_an_abbreviation_printed_for_one_party_is_its_code(self):
        parties, _contests = contests_of()
        self.assertEqual(parties.entries[('Lab', 'Labour')]['code'], 'GB:Lab')
        self.assertEqual(parties.entries[('PC', 'Plaid Cymru')]['code'], 'GB:PC')

    def test_the_speaker_and_an_independent_winner(self):
        _parties, contests = contests_of()
        by_seat = {c['seat']['name']: c for c in contests}
        self.assertEqual(by_seat['Chorley']['elected'], [{'member': 'Lindsay Hoyle', 'party': 'GB:Spk'}])
        self.assertEqual(by_seat['Islington North']['elected'], [{'member': 'Jeremy Corbyn', 'party': 'GB:Ind'}])
        self.assertEqual(by_seat['Islington North']['extra']['summary'], 'Ind gain from Lab')

    def test_a_joint_candidacy_keeps_its_main_party_and_names_the_adjunct(self):
        _parties, contests = contests_of()
        winner = {c['seat']['name']: c for c in contests}['York Central']['candidacies'][0]
        self.assertEqual((winner['party'], winner['candidate']), ('GB:Lab', 'Rachael Maskell'))
        self.assertEqual(winner['extra'], {'adjunct': {'name': 'Co-operative Party', 'abbreviation': 'Co-op'}})

    def test_candidates_are_in_result_order_and_add_up_to_the_valid_votes(self):
        _parties, contests = contests_of()
        for c in contests:
            votes = [k['votes'] for k in c['candidacies']]
            self.assertEqual(votes, sorted(votes, reverse=True), c['seat']['name'])
            self.assertEqual(sum(votes), c['extra']['valid_votes'], c['seat']['name'])

    def test_planted_a_vote_count_that_breaks_the_seat_s_sum_is_refused(self):
        _parties, contests = contests_of()
        aldershot = {c['seat']['name']: c for c in contests}['Aldershot']
        votes = str(aldershot['candidacies'][0]['votes']).encode()
        line = next(l for l in CANDIDACIES.splitlines(keepends=True) if b'"Aldershot"' in l and b',1\n' == l[-3:])
        bad = CANDIDACIES.replace(line, planted(line, b',' + votes + b',', b',' + str(int(votes) + 1).encode() + b','))
        with self.assertRaisesRegex(SourceShapeError, 'Aldershot: its candidates\' votes do not add up'):
            commons.read_seats(bad)

    def test_planted_a_row_missing_from_a_seat_is_refused(self):
        lines = CANDIDACIES.splitlines(keepends=True)
        runner_up = next(l for l in lines if b'"Aldershot"' in l and l.endswith(b',2\n'))
        with self.assertRaisesRegex(SourceShapeError, 'Aldershot: result positions are not 1 to'):
            commons.read_seats(CANDIDACIES.replace(runner_up, b''))

    def test_planted_a_notional_result_is_refused(self):
        rows = list(csv.reader(io.StringIO(CANDIDACIES.decode('utf-8-sig'))))
        rows[1][rows[0].index('General election is notional')] = 'true'
        out = io.StringIO()
        csv.writer(out, lineterminator='\n').writerows(rows)
        with self.assertRaisesRegex(SourceShapeError, 'General election is notional'):
            commons.read_seats(out.getvalue().encode())

    def test_a_file_without_a_column_the_harvester_reads_is_refused(self):
        with self.assertRaisesRegex(SourceShapeError, "no column 'Candidate vote count'"):
            commons.read_seats(CANDIDACIES.replace(b'Candidate vote count', b'Votes', 1))


class DoubleEncodedNames(unittest.TestCase):
    """The Library's file carries one of the seven seats' names UTF-8 encoded twice."""

    def printed(self):
        rows = csv.DictReader(io.StringIO(CANDIDACIES.decode('utf-8-sig'), newline=''))
        return [(r['Constituency name'], f"{r['Candidate given name']} {r['Candidate family name']}") for r in rows]

    def test_it_is_repaired_and_every_other_name_is_left_as_published(self):
        _parties, contests = contests_of()
        read = {(c['seat']['name'], k['candidate']) for c in contests for k in c['candidacies']}
        printed = set(self.printed())
        self.assertEqual(printed - read, {('Belfast South and Mid Down', '\u00c3\u0081ine Groogan')})
        self.assertEqual(read - printed, {('Belfast South and Mid Down', '\u00c1ine Groogan')})
        self.assertEqual(sum(c['_repaired'] for c in contests), 1)

    def test_text_that_cannot_be_proved_doubly_encoded_is_not_changed(self):
        for text in ('Si\u00e2n', 'Sh\u00e2o-Lan', '\u00c1ine', 'Ynys M\u00f4n', 'Jo\u00e3o', '\u00c3 and \u00e9', 'O\u2019Neill'):
            self.assertEqual(commons.repaired(text), text)

    def test_a_letter_whose_second_byte_reads_as_a_space_is_repaired_whole(self):
        for name in ('\u00c5sa', 'Voil\u00e0'):
            self.assertEqual(commons.name_part(name.encode('utf-8').decode('latin-1')), name)

    def test_the_winners_table_is_read_the_same_way(self):
        parties, contests = contests_of()
        doubled = 'Si\u00e2n'.encode('utf-8').decode('latin-1')
        for c in contests:
            if c['seat']['name'] == 'Chorley':
                c['candidacies'][0]['candidate'] = 'Si\u00e2n Hoyle'
        winners = planted(WINNERS, b'"Lindsay"', f'"{doubled}"'.encode())
        _detail, differences = commons.check_seat_winners(parties, contests, winners)
        self.assertEqual(differences, [])

    def test_the_record_s_note_says_how_many_were_repaired(self):
        _rows, parties, contests, polled = commons.read_seats(CANDIDACIES)
        whole = commons.read_candidacies
        commons.read_candidacies = lambda body: (parties, contests, OrderedDict(electorate=0, valid_votes=0, invalid_votes=0), polled, 2024)
        try:
            record = commons.build(ELECTION, got(parties=party_table_of(contests)))
        finally:
            commons.read_candidacies = whole
        self.assertTrue(record['note'].endswith('are repaired; 1 in this election.'), record['note'])
        self.assertEqual(record['note'], EXCERPT['note'])
        self.assertEqual(record['contests'], record_contests(contests))


class TheWinnersTable(unittest.TestCase):
    """seat-winners: majority.csv against the candidacies, a row a constituency."""

    def test_the_real_rows_agree_with_the_real_candidacies(self):
        parties, contests = contests_of()
        detail, differences = commons.check_seat_winners(parties, contests, WINNERS)
        self.assertEqual(differences, [])
        self.assertIn('7 constituencies: winner, winner\'s party, majority and valid votes all equal', detail)
        self.assertIn('Labour 3', detail)

    def test_planted_another_majority_is_a_difference(self):
        parties, contests = contests_of()
        aldershot = {c['seat']['name']: c for c in contests}['Aldershot']
        majority = str(aldershot['extra']['majority']).encode()
        line = next(l for l in WINNERS.splitlines(keepends=True) if b'"Aldershot"' in l)
        bad = WINNERS.replace(line, planted(line, b',' + majority + b',', b',' + str(int(majority) + 1).encode() + b','))
        _detail, differences = commons.check_seat_winners(parties, contests, bad)
        self.assertEqual(len(differences), 1)
        self.assertIn('Aldershot', differences[0])

    def test_planted_another_winner_is_a_difference(self):
        parties, contests = contests_of()
        _detail, differences = commons.check_seat_winners(parties, contests, planted(WINNERS, b'"Corbyn"', b'"Corbin"'))
        self.assertEqual(len(differences), 1)
        self.assertIn('Islington North', differences[0])

    def test_planted_another_winning_party_is_a_difference(self):
        parties, contests = contests_of()
        line = next(l for l in WINNERS.splitlines(keepends=True) if b'"Ynys M' in l)
        swapped = planted(planted(line, b'"Plaid Cymru"', b'"Labour"'), b',PC,', b',Lab,')
        _detail, differences = commons.check_seat_winners(parties, contests, WINNERS.replace(line, swapped))
        self.assertEqual(len(differences), 1)
        self.assertIn('Ynys Môn', differences[0])

    def test_a_seat_the_table_lacks_and_one_the_candidacies_lack_are_differences(self):
        parties, contests = contests_of()
        line = next(l for l in WINNERS.splitlines(keepends=True) if b'"Chorley"' in l)
        _detail, differences = commons.check_seat_winners(parties, contests, WINNERS.replace(line, b''))
        self.assertEqual(len(differences), 1)
        self.assertIn('Chorley: the table says None', differences[0])
        fewer = [c for c in contests if c['seat']['name'] != 'Chorley']
        _detail, differences = commons.check_seat_winners(parties, fewer, WINNERS)
        self.assertEqual(differences, ['Chorley: in the winners table, not in the candidacies'])


class ThePartyTable(unittest.TestCase):
    """seats-by-party: political-parties.csv against the candidacies. The table's
    figures are national, so against seven seats' candidacies it must disagree:
    that is the check failing on real data, not a planted case."""

    def test_seven_seats_do_not_add_up_to_the_national_table(self):
        parties, contests = contests_of()
        _detail, differences = commons.check_seats_by_party(parties, contests, PARTIES)
        said = {d.split(':')[0] for d in differences}
        self.assertIn('Labour', said)
        self.assertIn('Conservative', said)
        labour = next(d for d in differences if d.startswith('Labour:'))
        self.assertIn('the table says 411 won, 9708716 votes, 631 contested; the candidacies give 3,', labour)

    def test_a_table_cut_to_what_the_seven_seats_give_agrees(self):
        """The comparison itself, on the real party rows with their three figures
        replaced by the seven seats' own: no difference left."""
        parties, contests = contests_of()
        detail, differences = commons.check_seats_by_party(parties, contests, party_table_of(contests))
        self.assertEqual(differences, [])
        self.assertIn('it accounts for 5 of the 7 seats, and not for the 2 that independents and the Speaker won', detail)

    def test_a_party_in_the_candidacies_that_the_table_lacks_is_a_difference(self):
        parties, contests = contests_of()
        line = next(l for l in PARTIES.splitlines(keepends=True) if b'"Plaid Cymru"' in l)
        _detail, differences = commons.check_seats_by_party(parties, contests, PARTIES.replace(line, b''))
        self.assertIn('GB:PC: in the candidacies, not in the party table', differences)


class TheWholeFile(unittest.TestCase):
    """What only the whole file can pass. The excerpts are real, and they are part
    of the election, so each of these refusals is the harvester failing on real
    data: no test here builds a record, and none can."""

    def test_part_of_the_file_does_not_add_up_to_the_totals_it_prints(self):
        with self.assertRaisesRegex(SourceShapeError, 'electorate do not add up to the file\'s total'):
            commons.read_candidacies(CANDIDACIES)

    def test_so_a_harvest_of_part_of_the_election_writes_no_record(self):
        with self.assertRaises(SourceShapeError):
            commons.build(ELECTION, got())

    def test_a_difference_in_either_table_holds_the_election(self):
        """build() with the totals check passed for it: the party table (real, and
        national) disagrees with seven seats, and so does a winners table with one
        planted name; both are reported, and nothing is returned."""
        _rows, parties, contests, polled = commons.read_seats(CANDIDACIES)
        whole = commons.read_candidacies
        commons.read_candidacies = lambda body: (parties, contests, OrderedDict(electorate=0, valid_votes=0, invalid_votes=0), polled, 2024)
        try:
            with self.assertRaises(national.Held) as held:
                commons.build(ELECTION, got(winners=planted(WINNERS, b'"Corbyn"', b'"Corbin"')))
        finally:
            commons.read_candidacies = whole
        self.assertIn('seats-by-party', str(held.exception))
        self.assertIn('seat-winners', str(held.exception))
        self.assertIn('Islington North', str(held.exception))


if __name__ == '__main__':
    unittest.main()
