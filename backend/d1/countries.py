#!/usr/bin/env python3
"""Derive the /elections country list from a copy of the election-atlas D1 database.

    python3 backend/d1/countries.py --db d1.sqlite --site dist --out countries.json

A country is listed only when both hold:

  * D1 has its published national result: a row of `country` with a national
    house (house.national = 1) that has a certified general election whose seats
    D1 holds; every such row is provenance 'published' with a source, by D1's
    CHECK constraints, and the deploy runs the provenance gate over D1 before
    anything ships;
  * its country page exists in the assembled site: <site>/elections/<slug>/index.html.

Nothing else decides which countries show: there is no hand-kept list, and no
country or house is named here. One query shape reads every country's latest
result, its seats under any electoral system and its votes where each voter casts
one ballot:

  * seats per party are the members returned at the general election
    (seat_holding began_by 'general'), and, for a contest whose seats were
    allocated to lists or parties (a list district, a US state's electors), the
    published allocation instead of its members;
  * where D1 holds an election only as region roll-ups (India's Lok Sabha before
    the atlas geometry), the seats and votes are the roll-ups';
  * votes per party are each general contest's party totals where the source
    prints them, else its candidates' votes, a seat returned unopposed left out;
    a share is the party's votes over every vote polled (NOTA included);
  * where the general contests fill seats of more than one tier (a constituency
    ballot and a list ballot), the two ballots do not add up to a published
    figure and nothing here chooses between them: votesPolled, votes and share
    are null, and votes break no tie in seats. The page builder has no wording
    for a card without votes yet, so it stops on one rather than print a number;
  * the source is the one the counted rows cite;
  * where the election came in as a national record (a `document` of family
    'national': backend/d1/ingest_national.py), the record's own header adds what
    the source's licence asks of a page that shows it: `source.licence` (its name,
    url and attribution statement), and each headline party's abbreviation as the
    source prints it (`abbr`; its code in D1 carries the country's ISO code).
    An election with no such record, India's, gets neither key.

India's card is what the national page derives from the files export.py writes.

The output is a build artifact that the page builder (frontend/landing/build.mjs)
renders, in an order kept only so the file is deterministic: the builder puts
the list A to Z itself. It carries D1's facts only; the pictures
and search aliases are the builder's own assets.
"""
import argparse
import json
import sqlite3
import sys
import unicodedata
from pathlib import Path

# What a card counts, by electoral system; every other system counts seats.
UNIT = {'electoral-college': 'electoral votes'}

# The general elections of a country's national houses, newest first. Two national
# houses polled in one year are ordered by house id, so the list is deterministic.
ELECTIONS = '''
    SELECT h.name, h.system, t.id, t.election_year, t.label
    FROM region r
    JOIN house h ON h.region_code = r.code AND h.national = 1
    JOIN term t ON t.house_id = h.id AND t.provenance = 'published' AND t.source_id IS NOT NULL
               AND t.status = 'certified'
    WHERE r.country = ?
    ORDER BY t.election_year DESC, h.id'''

# Seats per party at a general election. An allocated contest counts its published
# allocation and not the members returned for its seat, so a list district held
# both ways is counted once.
SEATS = '''
    SELECT party_code, SUM(seats) FROM (
        SELECT a.party_code AS party_code, a.seats AS seats
        FROM contest c JOIN allocation a ON a.contest_id = c.id
        WHERE c.term_id = :term AND c.seq = 0
        UNION ALL
        SELECT sh.party_code, 1
        FROM seat_holding sh
        WHERE sh.term_id = :term AND sh.began_by = 'general'
          AND NOT EXISTS (SELECT 1 FROM contest c JOIN allocation a ON a.contest_id = c.id
                          WHERE c.term_id = sh.term_id AND c.seat_id = sh.seat_id AND c.seq = 0)
    ) GROUP BY party_code'''

# Votes per party over the general contests that went to a poll: a contest's party
# totals where it has them, else its candidates'.
VOTES = '''
    SELECT k.party_code, SUM(k.votes)
    FROM contest c JOIN candidacy k ON k.contest_id = c.id
    WHERE c.term_id = :term AND c.seq = 0 AND c.uncontested = 0
      AND k.basis = CASE WHEN EXISTS (SELECT 1 FROM candidacy p WHERE p.contest_id = c.id AND p.basis = 'party')
                         THEN 'party' ELSE 'candidate' END
    GROUP BY k.party_code'''

TIERS = '''
    SELECT COUNT(DISTINCT s.tier) FROM contest c JOIN seat s ON s.id = c.seat_id
    WHERE c.term_id = :term AND c.seq = 0'''

# The party that won each single-member seat the atlas can draw (it has a geometry key).
WINNERS = '''
    SELECT s.geo_uid, sh.party_code
    FROM seat_holding sh JOIN seat s ON s.id = sh.seat_id
    WHERE sh.term_id = :term AND sh.began_by = 'general' AND s.magnitude = 1 AND s.geo_uid IS NOT NULL'''

ROLLUP = 'SELECT party_code, SUM(seats), SUM(votes) FROM region_party_tally WHERE term_id = :term GROUP BY party_code'
ROLLUP_TOTAL = 'SELECT SUM(seats) FROM region_tally WHERE term_id = :term'

# The source most of the counted rows cite (the lowest id breaks a tie).
CONTEST_SOURCE = '''SELECT source_id FROM contest WHERE term_id = :term AND seq = 0
                    GROUP BY source_id ORDER BY COUNT(*) DESC, source_id LIMIT 1'''
ROLLUP_SOURCE = '''SELECT source_id FROM region_tally WHERE term_id = :term
                   GROUP BY source_id ORDER BY COUNT(*) DESC, source_id LIMIT 1'''


def result(con, term_id):
    """A general election's seats: ({party: [seats, votes]}, total seats, source id,
    {geometry key: winning party} or None), or None when D1 holds no seats for it.
    Every party's votes are None when voters cast more than one ballot."""
    term = {'term': term_id}
    seats = dict(con.execute(SEATS, term).fetchall())
    if seats:
        if con.execute(TIERS, term).fetchone()[0] > 1:
            party = {code: [n, None] for code, n in seats.items()}
        else:
            party = {code: [n, 0] for code, n in seats.items()}
            for code, votes in con.execute(VOTES, term):
                party.setdefault(code, [0, 0])[1] = votes
        winners = dict(sorted(con.execute(WINNERS, term).fetchall()))
        return party, sum(seats.values()), con.execute(CONTEST_SOURCE, term).fetchone()[0], winners or None
    party = {code: [n, votes] for code, n, votes in con.execute(ROLLUP, term)}
    total = con.execute(ROLLUP_TOTAL, term).fetchone()[0] or 0
    if total <= 0 or not party:
        return None
    return party, total, con.execute(ROLLUP_SOURCE, term).fetchone()[0], None


def headline(con, party, total, n=2):
    """The top `n` parties by seats (most votes breaks a tie), as the national page ranks them."""
    votes = [v for _s, v in party.values()]
    votes_polled = None if None in votes else sum(votes)
    ranked = sorted(((code, s, v) for code, (s, v) in party.items() if s > 0), key=lambda r: (-r[1], -(r[2] or 0), r[0]))[:n]
    top = []
    for code, s, v in ranked:
        row = con.execute('SELECT name, colour FROM party WHERE code = ?', (code,)).fetchone()
        top.append({
            'code': code,
            'name': row[0] if row and row[0] else code,
            'colour': row[1] if row else None,
            'seats': s,
            'votes': v,
            'share': round(100 * v / votes_polled, 1) if votes_polled else None,
        })
    return {'total': total, 'votesPolled': votes_polled, 'top': top}


def source_of(con, source_id):
    """The source as a card cites it: the publisher by its registered name."""
    url, publisher = con.execute(
        'SELECT s.url, p.name FROM source s JOIN publisher p ON p.id = s.publisher WHERE s.id = ?',
        (source_id,)).fetchone()
    return {'publisher': publisher, 'url': url}


def national_head(con, term_id):
    """The header of the term's national record, or None when it has none."""
    row = con.execute("SELECT head FROM document WHERE term_id = ? AND family = 'national' ORDER BY path LIMIT 1",
                      (term_id,)).fetchone()
    return json.loads(row[0]) if row else None


def cite(election, head):
    """Adds a national record's licence and its parties' printed abbreviations to a card's election."""
    licence = head.get('licence') or {}
    if all(licence.get(k) for k in ('name', 'url', 'attribution')):
        election['source']['licence'] = {k: licence[k] for k in ('name', 'url', 'attribution')}
    printed = {p['code']: p['abbreviation'] for p in head.get('parties') or [] if p.get('abbreviation')}
    for t in election['top']:
        if t['code'] in printed:
            t['abbr'] = printed[t['code']]


def colours_of(con, codes):
    return {code: colour for code, colour in con.execute(
        f'SELECT code, colour FROM party WHERE code IN ({",".join("?" * len(codes))})', sorted(codes))} if codes else {}


def country(con, code, name, slug):
    """The country's latest published national result, or None when D1 holds none."""
    elections = []
    for house, system, term_id, year, label in con.execute(ELECTIONS, (code,)):
        counted = result(con, term_id)
        if counted:
            elections.append((house, system, year, label, counted, term_id))
    if not elections:
        return None
    house, system, year, label, (party, total, source_id, winners), term_id = elections[0]
    out = {
        'code': code,
        'name': name,
        'slug': slug,
        'election': {
            'year': year,
            'label': label,
            'house': house,
            'unit': UNIT.get(system, 'seats'),
            **headline(con, party, total),
            'source': source_of(con, source_id),
        },
        'history': {'elections': len(elections), 'first': min(e[2] for e in elections)},
        'seats': None,
    }
    if winners:
        out['seats'] = {'winners': winners, 'colours': colours_of(con, set(winners.values()))}
    head = national_head(con, term_id)
    if head:
        cite(out['election'], head)
    return out


def page_exists(site, slug):
    return (Path(site) / 'elections' / slug / 'index.html').is_file()


def derive(db_path, site):
    """(listed countries A to Z, [(code, why) for each country D1 holds that is not listed])."""
    con = sqlite3.connect(db_path)
    listed, skipped = [], []
    for code, name, slug in con.execute('SELECT code, name, slug FROM country ORDER BY code').fetchall():
        c = country(con, code, name, slug)
        if c is None:
            skipped.append((code, 'no published national result in D1'))
        elif not page_exists(site, slug):
            skipped.append((code, f'no country page at /elections/{slug}/'))
        else:
            listed.append(c)
    con.close()
    listed.sort(key=lambda c: (unicodedata.normalize('NFKD', c['name']).casefold(), c['code']))
    return listed, skipped


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--db', required=True, help='SQLite copy of the D1 database')
    ap.add_argument('--site', required=True, help='the assembled site (backend/build_site.py --out)')
    ap.add_argument('--out', required=True, help='where to write the derived country list (JSON)')
    args = ap.parse_args(argv)
    listed, skipped = derive(args.db, args.site)
    for code, why in skipped:
        print(f'countries: {code} not listed: {why}')
    if not listed:
        print('countries: D1 holds no country with a published national result and a country page')
        return 1
    Path(args.out).write_text(json.dumps(listed, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'countries: {len(listed)} listed ({", ".join(c["name"] for c in listed)}) -> {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
