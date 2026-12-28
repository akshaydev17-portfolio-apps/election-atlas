"""The /elections country list is derived from D1, never kept by hand.

    python3 -m unittest discover -s backend/d1 -p 'test_*.py'

Every fixture is a real excerpt, written straight into a database built from the
migrations, each under its own published source:

  * India: two constituencies of the Election Commission's published 2024 Lok
    Sabha result (Aruku and Eluru, Andhra Pradesh, each with the first parties of
    its published party list) and Jammu and Kashmir in the 1980 state-level file;
  * United Kingdom: two constituencies of the House of Commons Library's 2024
    general election candidacies (Aldershot and Aldridge-Brownhills, each with
    its first three candidates);
  * United States: Vermont and Wyoming in the Federal Election Commission's
    official 2024 presidential general election results (each state's electoral
    votes and its two leading candidates).

The two countries beside India are here to show that the one query reads a
country it has never heard of; neither is in the atlas, and their publishers
exist only in these test databases, not in any countries/<CC>/sources.json. Their
rows replace any a migration writes. The one fixture that is not an excerpt is the
two-ballot house of `add_two_ballots`, whose country code (ZZ) is no country's.

IndiasCardFromTheImport pins India's real card. It needs the whole local import
(ATLAS_D1=<d1.sqlite>, as CI builds it and as the deploy exports it from D1) and
is skipped without it.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import countries  # noqa: E402
import migrations  # noqa: E402

SRC_2024 = (1, 'eci', 'https://www.eci.gov.in/eci-backend/public/all_files/GE-2024-statistical-report/33-Constituency-Wise-Detailed-Result.xls',
            '91010daf2f545c89b053a45ebf17f04c6a602e0017d0b81d20f4eb5c456a0fac', '2026-11-02T08:52:28Z')
SRC_1980 = (2, 'eci', 'https://old.eci.gov.in/files/file/4117-general-election-1980-vol-i-ii/?do=download&r=9752&confirm=1&t=1',
            'c739cb72c63c645b1a3e00b1c1ba125cc7dff2e897f5474a865da705b59f0f76', '2026-11-02T09:57:47Z')
LAYOUT = json.dumps({'indent': None, 'ascii': False, 'newline': False})
# (geo uid, seat number, name, [(party, votes), ...] with the winner first)
PC_2024 = [
    ('S01_1', '1', 'Aruku', [('YSRCP', 477005), ('BJP', 426425), ('CPM', 123129), ('NOTA', 50470)]),
    ('S01_10', '10', 'Eluru', [('TDP', 746351), ('YSRCP', 564494), ('NOTA', 22515), ('INC', 20826)]),
]
JK_1980 = [('JKN', 3, 493143), ('IND', 1, 284459)]
PARTIES = [('YSRCP', 'Yuvajana Sramika Rythu Congress Party', '#1565C0'), ('TDP', 'Telugu Desam', '#FFC300'),
           ('BJP', 'Bharatiya Janata Party', '#E8590C'), ('INC', 'Indian National Congress', '#00A2E8'),
           ('CPM', 'Communist Party of India (Marxist)', '#9E1B32'), ('NOTA', 'None of the Above', '#B0BEC5'),
           ('JKN', 'Jammu & Kashmir National Conference', None), ('IND', 'Independent', '#78909C')]

SOURCE = 'INSERT INTO source (id, publisher, url, sha256, fetched_at) VALUES (?, ?, ?, ?, ?)'
REGION = 'INSERT INTO region (code, country, name, kind) VALUES (?, ?, ?, ?)'
HOUSE = 'INSERT INTO house (id, kind, region_code, name, system, national) VALUES (?, ?, ?, ?, ?, ?)'
PARTY = 'INSERT INTO party (code, name, colour, in_registry, country) VALUES (?, ?, ?, ?, ?)'
TERM = 'INSERT INTO term (id, house_id, election_year, label, source_id) VALUES (?, ?, ?, ?, ?)'
SEAT = ('INSERT INTO seat (id, house_id, region_code, number, name, geo_uid, delimitation, magnitude, tier) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)')
CONTEST = 'INSERT INTO contest (id, term_id, seat_id, seq, position, label, source_id) VALUES (?, ?, ?, 0, ?, ?, ?)'
CANDIDACY = 'INSERT INTO candidacy (contest_id, basis, position, party_code, candidate, votes) VALUES (?, ?, ?, ?, ?, ?)'
HOLDING = ("INSERT INTO seat_holding (id, seat_id, term_id, member, party_code, began_by, contest_id) "
           "VALUES (?, ?, ?, ?, ?, 'general', ?)")
ALLOCATION = 'INSERT INTO allocation (contest_id, party_code, seats, source_id) VALUES (?, ?, ?, ?)'


def database(path, *, pc=True, rollup=True, nation=True):
    """India as the import writes it (backend/d1/ingest.py): a constituency file's
    party totals and the member each seat returned; a state file's roll-ups."""
    con = sqlite3.connect(path)
    migrations.apply_all(con)
    con.executemany(SOURCE, [SRC_2024, SRC_1980])
    regions = [('IN-AP', 'IN', 'Andhra Pradesh', 'state'), ('IN-JK', 'IN', 'Jammu and Kashmir', 'state')]
    if nation:
        regions.append(('IN', 'IN', 'India', 'nation'))
    con.executemany(REGION, regions)
    con.executemany(PARTY, [(code, name, colour, 1, 'IN') for code, name, colour in PARTIES])
    if not nation:
        con.commit()
        return con
    con.execute(HOUSE, ('ls', 'ls', 'IN', 'Lok Sabha', 'fptp', 1))
    con.execute(TERM, (24, 'ls', 2024, '18th Lok Sabha', 1))
    con.execute(TERM, (80, 'ls', 1980, None, 2))
    if pc:
        head = json.dumps({'schema': 2, 'provenance': 'published', 'election': 'ls', 'year': 2024,
                           'source': {'publisher': 'Election Commission of India', 'url': SRC_2024[2]}})
        con.execute("INSERT INTO document (path, family, term_id, head, layout, source_id) "
                    "VALUES ('results/ls/pc/2024.json', 'ls-pc', 24, ?, ?, 1)", (head, LAYOUT))
        for i, (uid, no, name, rows) in enumerate(PC_2024):
            con.execute(SEAT, (i + 1, 'ls', 'IN-AP', no, name, uid, 2008, 1, 'district'))
            con.execute(CONTEST, (i + 1, 24, i + 1, i, name, 1))
            con.executemany(CANDIDACY, [(i + 1, 'party', j, p, '', v) for j, (p, v) in enumerate(rows)])
            con.execute(HOLDING, (i + 1, i + 1, 24, '', rows[0][0], i + 1))
    if rollup:
        head = json.dumps({'schema': 2, 'provenance': 'published', 'election': 'ls', 'year': 1980,
                           'source': {'publisher': 'Election Commission of India', 'url': SRC_1980[2]}})
        con.execute("INSERT INTO document (path, family, term_id, head, layout, source_id) "
                    "VALUES ('results/ls/1980.json', 'ls-rollup', 80, ?, ?, 2)", (head, LAYOUT))
        con.execute("INSERT INTO region_tally (term_id, region_code, position, seats, source_id) "
                    "VALUES (80, 'IN-JK', 0, 6, 2)")
        con.executemany("INSERT INTO region_party_tally (term_id, region_code, position, party_code, seats, votes, source_id) "
                        "VALUES (80, 'IN-JK', ?, ?, ?, ?, 2)", [(j, p, s, v) for j, (p, s, v) in enumerate(JK_1980)])
    con.commit()
    return con


# House of Commons Library, general election of 4 July 2024, candidacies: fetched 2026-12-28.
SRC_GB = (10, 'gb-parliament', 'https://electionresults.parliament.uk/general-elections/6/candidacies.csv',
          'ad3b5a0a9970f54742bcaf771f2c2770cdcb55b67801a9e85ac44f7dae5188ad', '2026-12-28T11:19:41Z')
# (constituency geographic code, name, [(party, candidate, votes), ...] in result position order)
GB_2024 = [
    ('E14001063', 'Aldershot', [('GB:Lab', 'Alex Baker', 19764), ('GB:Con', 'Leo Docherty', 14081),
                                ('GB:RUK', 'Trevor Lloyd-Jones', 8210)]),
    ('E14001064', 'Aldridge-Brownhills', [('GB:Con', 'Wendy Morton', 15901), ('GB:Lab', 'Luke Davies', 11607),
                                          ('GB:RUK', 'Graham Eardley', 9903)]),
]
GB_PARTIES = [('GB:Lab', 'Labour'), ('GB:Con', 'Conservative'), ('GB:RUK', 'Reform UK')]


def add_united_kingdom(con):
    """First past the post, candidates only: no party totals, no geometry, no result file."""
    con.execute("INSERT OR REPLACE INTO country (code, name, slug) VALUES ('GB', 'United Kingdom', 'united-kingdom')")
    con.execute("INSERT OR REPLACE INTO publisher (id, country, name, hosts, licence, licence_url, licence_checked) VALUES "
                "('gb-parliament', 'GB', 'UK Parliament', '[\"electionresults.parliament.uk\"]', "
                "'open-parliament-licence', NULL, NULL)")
    con.execute(SOURCE, SRC_GB)
    con.executemany(REGION, [('GB', 'GB', 'United Kingdom', 'nation'), ('GB-ENG', 'GB', 'England', 'constituent-country')])
    con.execute(HOUSE, ('GB:commons', 'lower', 'GB', 'House of Commons', 'fptp', 1))
    con.executemany(PARTY, [(code, name, None, 0, 'GB') for code, name in GB_PARTIES])
    con.execute(TERM, (100, 'GB:commons', 2024, None, 10))
    for i, (code, name, rows) in enumerate(GB_2024):
        sid = 101 + i
        con.execute(SEAT, (sid, 'GB:commons', 'GB-ENG', code, name, None, 2024, 1, 'district'))
        con.execute(CONTEST, (sid, 100, sid, i, name, 10))
        con.executemany(CANDIDACY, [(sid, 'candidate', j, p, c, v) for j, (p, c, v) in enumerate(rows)])
        con.execute(HOLDING, (sid, sid, 100, rows[0][1], rows[0][0], sid))
    con.commit()


# Federal Election Commission, official 2024 presidential general election results: fetched 2026-12-28.
SRC_US = (20, 'us-fec', 'https://www.fec.gov/documents/5645/2024presgeresults.xlsx',
          '68acdee2924d771b92a05cd950dec850b462c633c05563207ac7e206116e7366', '2026-12-28T11:19:42Z')
# (state, name, electoral votes, the party they went to, [(party, candidate, votes), ...])
US_2024 = [
    ('VT', 'Vermont', 3, 'US:D', [('US:D', 'HARRIS', 235791), ('US:R', 'TRUMP', 119395)]),
    ('WY', 'Wyoming', 3, 'US:R', [('US:R', 'TRUMP', 192633), ('US:D', 'HARRIS', 69527)]),
]


def add_united_states(con):
    """An electoral college: each state is one at-large seat whose magnitude is its
    electoral votes, and the published allocation says which party they went to."""
    con.execute("INSERT OR REPLACE INTO country (code, name, slug) VALUES ('US', 'United States', 'united-states')")
    con.execute("INSERT OR REPLACE INTO publisher (id, country, name, hosts, licence, licence_url, licence_checked) VALUES "
                "('us-fec', 'US', 'Federal Election Commission', '[\"fec.gov\"]', 'us-government-work', NULL, NULL)")
    con.execute(SOURCE, SRC_US)
    con.execute(REGION, ('US', 'US', 'United States', 'nation'))
    con.execute(HOUSE, ('US:president', 'president', 'US', 'President', 'electoral-college', 1))
    con.executemany(PARTY, [('US:R', 'Republican', None, 0, 'US'), ('US:D', 'Democratic', None, 0, 'US')])
    con.execute(TERM, (200, 'US:president', 2024, None, 20))
    for i, (state, name, votes, to, rows) in enumerate(US_2024):
        sid = 201 + i
        con.execute(REGION, (f'US-{state}', 'US', name, 'state'))
        con.execute(SEAT, (sid, 'US:president', f'US-{state}', state, name, None, 2020, votes, 'at-large'))
        con.execute(CONTEST, (sid, 200, sid, i, name, 20))
        con.executemany(CANDIDACY, [(sid, 'candidate', j, p, c, v) for j, (p, c, v) in enumerate(rows)])
        con.execute(ALLOCATION, (sid, to, votes, 20))
    con.commit()


def add_two_ballots(con):
    """100 voters, two ballots each: a constituency (A 60, B 40) that A won, and a
    list district (A 30, B 70) whose one seat went to B."""
    con.execute("INSERT INTO country (code, name, slug) VALUES ('ZZ', 'Two Ballots', 'two-ballots')")
    con.execute(REGION, ('ZZ', 'ZZ', 'Two Ballots', 'nation'))
    con.execute(HOUSE, ('ZZ:lower', 'lower', 'ZZ', 'Lower House', 'parallel', 1))
    con.executemany(PARTY, [('ZZ:A', 'A', None, 0, 'ZZ'), ('ZZ:B', 'B', None, 0, 'ZZ')])
    con.execute(TERM, (300, 'ZZ:lower', 2024, None, 1))
    con.execute(SEAT, (301, 'ZZ:lower', 'ZZ', '1', 'District', None, 2024, 1, 'district'))
    con.execute(SEAT, (302, 'ZZ:lower', 'ZZ', 'L1', 'List', None, 2024, 1, 'list'))
    con.executemany(CONTEST, [(301, 300, 301, 0, 'District', 1), (302, 300, 302, 1, 'List', 1)])
    con.executemany(CANDIDACY, [(301, 'candidate', 0, 'ZZ:A', 'a', 60), (301, 'candidate', 1, 'ZZ:B', 'b', 40),
                                (302, 'party', 0, 'ZZ:B', '', 70), (302, 'party', 1, 'ZZ:A', '', 30)])
    con.execute(HOLDING, (301, 301, 300, 'a', 'ZZ:A', 301))
    con.execute(ALLOCATION, (302, 'ZZ:B', 1, 1))
    con.commit()


class Derive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / 'd1.sqlite'
        self.site = self.root / 'dist'

    def tearDown(self):
        self.tmp.cleanup()

    def page(self, slug):
        p = self.site / 'elections' / slug / 'index.html'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('<!DOCTYPE html>')

    def assertNotListed(self, why):
        listed, skipped = countries.derive(self.db, self.site)
        self.assertEqual(listed, [])
        self.assertEqual(dict(skipped)['IN'], why)

    def test_a_nation_with_a_published_result_and_a_page_is_listed_from_its_latest_election(self):
        database(self.db).close()
        self.page('india')
        listed, skipped = countries.derive(self.db, self.site)
        self.assertNotIn('IN', dict(skipped))
        self.assertEqual([c['code'] for c in listed], ['IN'])
        india = listed[0]
        self.assertEqual((india['name'], india['slug']), ('India', 'india'))
        e = india['election']
        self.assertEqual((e['year'], e['label'], e['house'], e['unit']), (2024, '18th Lok Sabha', 'Lok Sabha', 'seats'))
        # one seat each: the tie goes to the party with more votes, counted in every seat it contested
        self.assertEqual(e['total'], 2)
        self.assertEqual(e['votesPolled'], 477005 + 426425 + 123129 + 50470 + 746351 + 564494 + 22515 + 20826)
        self.assertEqual([(t['code'], t['seats'], t['votes']) for t in e['top']],
                         [('YSRCP', 1, 477005 + 564494), ('TDP', 1, 746351)])
        self.assertEqual(e['top'][0]['share'], round(100 * (477005 + 564494) / e['votesPolled'], 1))
        self.assertEqual((e['top'][0]['name'], e['top'][0]['colour']), ('Yuvajana Sramika Rythu Congress Party', '#1565C0'))
        self.assertEqual(e['source'], {'publisher': 'Election Commission of India', 'url': SRC_2024[2]})
        self.assertEqual(india['history'], {'elections': 2, 'first': 1980})
        self.assertEqual(india['seats'], {'winners': {'S01_1': 'YSRCP', 'S01_10': 'TDP'},
                                          'colours': {'TDP': '#FFC300', 'YSRCP': '#1565C0'}})

    def test_without_its_country_page_a_nation_is_not_listed(self):
        database(self.db).close()
        self.assertNotListed('no country page at /elections/india/')

    def test_a_region_rollup_is_the_headline_when_no_constituency_file_exists(self):
        database(self.db, pc=False).close()
        self.page('india')
        (india,), _ = countries.derive(self.db, self.site)
        e = india['election']
        self.assertEqual((e['year'], e['label'], e['total']), (1980, None, 6))
        self.assertEqual([(t['code'], t['seats']) for t in e['top']], [('JKN', 3), ('IND', 1)])
        self.assertEqual(e['top'][0]['colour'], None)
        self.assertEqual(e['source']['url'], SRC_1980[2])
        self.assertIsNone(india['seats'])
        self.assertEqual(india['history'], {'elections': 1, 'first': 1980})

    def test_a_nation_without_a_published_national_result_is_not_listed(self):
        database(self.db, pc=False, rollup=False).close()
        self.page('india')
        self.assertNotListed('no published national result in D1')

    def test_states_are_never_countries(self):
        # no national house: India's states and their pages list nothing, India included
        database(self.db, nation=False).close()
        for slug in ('india', 'andhra-pradesh', 'jammu-and-kashmir'):
            self.page(slug)
        self.assertNotListed('no published national result in D1')

    def test_a_house_that_is_not_national_is_never_a_countrys_card(self):
        con = database(self.db)
        con.execute("UPDATE house SET national = 0 WHERE id = 'ls'")
        con.commit()
        con.close()
        self.page('india')
        self.assertNotListed('no published national result in D1')

    def test_a_declared_result_waits_for_certification(self):
        con = database(self.db)
        con.execute("UPDATE term SET status = 'declared' WHERE id = 24")
        con.commit()
        con.close()
        self.page('india')
        (india,), _ = countries.derive(self.db, self.site)
        self.assertEqual((india['election']['year'], india['history']), (1980, {'elections': 1, 'first': 1980}))

    def test_a_seat_returned_unopposed_counts_as_a_seat_and_polls_no_votes(self):
        con = database(self.db)
        con.execute('UPDATE contest SET uncontested = 1 WHERE id = 2')
        con.commit()
        con.close()
        self.page('india')
        (india,), _ = countries.derive(self.db, self.site)
        e = india['election']
        self.assertEqual((e['total'], e['votesPolled']), (2, 477005 + 426425 + 123129 + 50470))
        self.assertEqual([(t['code'], t['seats'], t['votes']) for t in e['top']], [('YSRCP', 1, 477005), ('TDP', 1, 0)])

    def test_another_country_is_listed_by_the_same_query_from_its_candidates(self):
        con = database(self.db)
        add_united_kingdom(con)
        con.close()
        for slug in ('india', 'united-kingdom'):
            self.page(slug)
        listed, skipped = countries.derive(self.db, self.site)
        self.assertTrue({'IN', 'GB'}.isdisjoint(dict(skipped)))
        self.assertEqual([c['code'] for c in listed], ['IN', 'GB'])       # A to Z by name
        uk = listed[1]
        self.assertEqual((uk['name'], uk['slug']), ('United Kingdom', 'united-kingdom'))
        e = uk['election']
        self.assertEqual((e['year'], e['label'], e['house'], e['unit'], e['total']), (2024, None, 'House of Commons', 'seats', 2))
        self.assertEqual(e['votesPolled'], 19764 + 14081 + 8210 + 15901 + 11607 + 9903)
        self.assertEqual([(t['code'], t['name'], t['seats'], t['votes']) for t in e['top']],
                         [('GB:Lab', 'Labour', 1, 19764 + 11607), ('GB:Con', 'Conservative', 1, 14081 + 15901)])
        self.assertEqual(e['top'][0]['share'], round(100 * (19764 + 11607) / e['votesPolled'], 1))
        self.assertEqual(e['source'], {'publisher': 'UK Parliament', 'url': SRC_GB[2]})
        self.assertEqual(uk['history'], {'elections': 1, 'first': 2024})
        self.assertIsNone(uk['seats'])                                    # no geometry key, so no map
        # and India's card is what it was
        self.assertEqual(listed[0]['election']['total'], 2)

    def test_an_electoral_college_counts_the_published_allocation(self):
        con = database(self.db)
        add_united_states(con)
        con.close()
        self.page('united-states')
        (us,), skipped = countries.derive(self.db, self.site)
        self.assertEqual(dict(skipped)['IN'], 'no country page at /elections/india/')
        e = us['election']
        self.assertEqual((e['year'], e['house'], e['unit'], e['total']), (2024, 'President', 'electoral votes', 6))
        self.assertEqual([(t['code'], t['seats'], t['votes']) for t in e['top']],
                         [('US:R', 3, 192633 + 119395), ('US:D', 3, 69527 + 235791)])
        self.assertEqual(e['source'], {'publisher': 'Federal Election Commission', 'url': SRC_US[2]})
        self.assertIsNone(us['seats'])

    def test_two_ballots_a_voter_show_seats_and_no_votes(self):
        con = database(self.db)
        add_two_ballots(con)
        con.close()
        self.page('two-ballots')
        (card,), _ = countries.derive(self.db, self.site)
        e = card['election']
        self.assertEqual((e['total'], e['votesPolled']), (2, None))
        # one seat each: A leads by code, though B has more votes over the two ballots
        self.assertEqual([(t['code'], t['seats'], t['votes'], t['share']) for t in e['top']],
                         [('ZZ:A', 1, None, None), ('ZZ:B', 1, None, None)])

    def test_an_allocated_contest_is_counted_once_when_its_members_are_held_too(self):
        # Aruku returned one member, YSRCP's: stated as an allocation as well, it is still one seat
        con = database(self.db)
        con.execute(ALLOCATION, (1, 'YSRCP', 1, 1))
        con.commit()
        con.close()
        self.page('india')
        (india,), _ = countries.derive(self.db, self.site)
        e = india['election']
        self.assertEqual(e['total'], 2)
        self.assertEqual([(t['code'], t['seats']) for t in e['top']], [('YSRCP', 1), ('TDP', 1)])

    def test_main_writes_the_list_and_refuses_an_empty_one(self):
        database(self.db).close()
        out = self.root / 'countries.json'
        self.assertEqual(countries.main(['--db', str(self.db), '--site', str(self.site), '--out', str(out)]), 1)
        self.assertFalse(out.exists())
        self.page('india')
        self.assertEqual(countries.main(['--db', str(self.db), '--site', str(self.site), '--out', str(out)]), 0)
        self.assertEqual([c['slug'] for c in json.loads(out.read_text())], ['india'])


ATLAS_D1 = os.environ.get('ATLAS_D1')


@unittest.skipUnless(ATLAS_D1, 'needs the whole local import: ATLAS_D1=<d1.sqlite>')
class IndiasCardFromTheImport(unittest.TestCase):
    """India's card from the pinned import (backend/atlas-source.json): the Lok Sabha
    general election of 2024 as the Election Commission published it. These are the
    figures the card showed before the query became generic, and the ones
    frontend/landing/landing.test.mjs renders. A new pinned commit with a later
    general election changes them, here and there, in the same change."""

    def test_the_card(self):
        with tempfile.TemporaryDirectory() as site:
            page = Path(site) / 'elections' / 'india' / 'index.html'
            page.parent.mkdir(parents=True)
            page.write_text('<!DOCTYPE html>')
            listed, _skipped = countries.derive(ATLAS_D1, site)
        (india,) = [c for c in listed if c['code'] == 'IN']
        self.assertEqual((india['name'], india['slug']), ('India', 'india'))
        self.assertEqual(india['election'], {
            'year': 2024, 'label': '18th Lok Sabha', 'house': 'Lok Sabha', 'unit': 'seats',
            'total': 542, 'votesPolled': 645362531,
            'top': [
                {'code': 'BJP', 'name': 'Bharatiya Janata Party', 'colour': '#E8590C', 'seats': 239,
                 'votes': 235974144, 'share': 36.6},
                {'code': 'INC', 'name': 'Indian National Congress', 'colour': '#00A2E8', 'seats': 99,
                 'votes': 136758952, 'share': 21.2},
            ],
            'source': {'publisher': 'Election Commission of India',
                       'url': 'https://www.eci.gov.in/eci-backend/public/all_files/GE-2024-statistical-report/'
                              '33-Constituency-Wise-Detailed-Result.xls'},
        })
        self.assertEqual(india['history'], {'elections': 10, 'first': 1980})
        winners = india['seats']['winners']
        self.assertEqual(len(winners), 542)
        self.assertEqual(sum(1 for p in winners.values() if p == 'BJP'), 239)
        self.assertEqual(sum(1 for p in winners.values() if p == 'INC'), 99)
        self.assertEqual(set(india['seats']['colours']), set(winners.values()))


if __name__ == '__main__':
    unittest.main()
