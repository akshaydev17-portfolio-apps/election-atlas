#!/usr/bin/env python3
"""Write each national record back out of a copy of the election-atlas D1 database.

    python3 backend/d1/export_national.py --db d1.sqlite --out <dir> [--manifest <manifest.json> ...]

Each `document` row of family 'national' becomes one file at its path
(national/<CC>/<house>/<year>.json): the record's own header (`document.head`)
with its contests rebuilt from the fact tables (`seat`, `contest`, `candidacy`,
`seat_holding`), serialized by the function that serialized the record
(harvest/national_record.py). So the file D1 gives back is, byte for byte, the record that
was imported, and that is checked: every file must be named, by path, sha256 and
size, in a committed manifest (countries/<CC>/inputs/manifest.json; every country's
unless --manifest names some). A national file no manifest names, or whose bytes are
not the manifest's, is a failure (exit 1): D1 then holds something other than the
record that was reviewed.

backend/build_site.py calls `export` and `unnamed` itself when it assembles the site;
nothing here names a country. India's files are backend/d1/export.py's, which leaves
this family alone.
"""
import argparse
import json
import sqlite3
import sys
from collections import OrderedDict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))
from harvest import national_record as national  # noqa: E402

FAMILY = 'national'


def loads(text):
    return json.loads(text, object_pairs_hook=OrderedDict)


def contests_of(con, term_id, defaults):
    """The record's contests, as its harvester wrote them, from the fact tables."""
    out = []
    for contest_id, held_on, extra, number, name, region, tier, magnitude, delimitation in con.execute(
            '''SELECT c.id, c.held_on, c.extra, s.number, s.name, s.region_code, s.tier, s.magnitude, s.delimitation
               FROM contest c JOIN seat s ON s.id = c.seat_id
               WHERE c.term_id = ? AND c.seq = 0 ORDER BY c.position''', (term_id,)):
        extra = loads(extra) if extra else {}
        seat = OrderedDict(number=number, name=name, region=region)
        for key, value in (('tier', tier), ('magnitude', magnitude), ('delimitation', delimitation)):
            if value != defaults.get(key):
                seat[key] = value
        item = OrderedDict(seat=seat, held_on=held_on)
        if 'contest' in extra:
            item['extra'] = extra['contest']
        item['candidacies'] = []
        for position, party, candidate, votes in con.execute(
                "SELECT position, party_code, candidate, votes FROM candidacy "
                "WHERE contest_id = ? AND basis = 'candidate' ORDER BY position", (contest_id,)):
            k = OrderedDict(party=party, candidate=candidate, votes=votes)
            if str(position) in extra.get('candidacies', {}):
                k['extra'] = extra['candidacies'][str(position)]
            item['candidacies'].append(k)
        # the members the seat returned, in the order of its candidates
        place = {(k['candidate'], k['party']): i for i, k in reversed(list(enumerate(item['candidacies'])))}
        elected = con.execute(
            "SELECT member, party_code FROM seat_holding WHERE contest_id = ? AND began_by = 'general'",
            (contest_id,)).fetchall()
        item['elected'] = [OrderedDict(member=m, party=p)
                           for m, p in sorted(elected, key=lambda e: place.get((e[0], e[1]), len(place)))]
        out.append(item)
    return out


def export(db_path):
    """{path: bytes} for every national record in the database."""
    con = sqlite3.connect(db_path)
    files = OrderedDict()
    for path, term_id, head in con.execute(
            'SELECT path, term_id, head FROM document WHERE family = ? ORDER BY path', (FAMILY,)).fetchall():
        record = loads(head)
        record[national.BODY] = contests_of(con, term_id, record.get('seat_defaults') or {})
        files[path] = national.serialize(record)
    con.close()
    return files


def unnamed(files, entries):
    """Why the exported files are not the records the manifest entries name (empty
    when every file is named and has its entry's bytes)."""
    by_path = {e['path']: e for e in entries}
    out = []
    for path, raw in files.items():
        entry = by_path.get(path)
        if entry is None:
            out.append(f'{path}: D1 holds a national record no committed manifest names')
        else:
            out += [f'{p} (as exported from D1)' for p in national.bytes_problems(raw, entry)]
    return out


def entries_of(manifests=None):
    """The manifest entries to hold the export to: those of `manifests` (paths), or every country's."""
    if manifests:
        return [e for m in manifests for e in national.load_manifest(m).get('records') or []]
    return [e for _cc, e in national.manifests()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--db', required=True, help='SQLite copy of the D1 database')
    ap.add_argument('--out', required=True, help='directory to write the files into')
    ap.add_argument('--manifest', action='append', help='a manifest to hold the files to instead of every country\'s (repeatable)')
    args = ap.parse_args(argv)
    files = export(args.db)
    for rel, raw in files.items():
        p = Path(args.out) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        print(f'{rel}: {len(raw)} bytes, sha256 {national.sha256_bytes(raw)}')
    print(f'exported {len(files)} national record(s) from {args.db}')
    problems = unnamed(files, entries_of(args.manifest))
    for p in problems:
        print('FAIL', p)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
