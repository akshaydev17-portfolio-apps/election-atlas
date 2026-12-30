#!/usr/bin/env python3
"""Cut the test fixtures from the real files: how countries/GB/tests/fixtures/ was made.

    python3 countries/GB/harvest/commons.py --out <records> --cache <cache>
    python3 countries/GB/tests/make_fixtures.py --cache <cache> --records <records>

The official files and the record are never committed; these excerpts are. Each
is the file's own header line and the unaltered lines of a few constituencies
(or, for the party table, of the parties that stood in them), byte for byte:

  candidacies-excerpt.csv        every candidacy of the SEATS below
  political-parties-excerpt.csv  the table's rows for the parties standing in them
  majority-excerpt.csv           the winners table's rows for the SEATS

fixtures.json records, for each, its own sha256 and the url, sha256 and
fetched_at of the file it was cut from. record-excerpt is the real record cut to
the same seats (its contests, and the parties and regions they name) and marked
`excerpt`, which the import refuses outside a test; it is kept under bucket/ at
the key its sha256 gives it, named by fixtures/manifest.json, the way the real
record is kept in R2 and named by countries/GB/inputs/manifest.json.

The seats were chosen for what the harvester has to get right: a seat in each of
the four countries, the Speaker's seat, a seat an independent won, a joint
Labour and Co-operative candidacy, a name outside ASCII, a name the file carries
UTF-8 encoded twice, and all three parties the file abbreviates `Green`.
"""
import argparse
import json
import sys
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
from harvest import national_record as national  # noqa: E402
from harvest.common import fetch  # noqa: E402
from harvest.national import election_entry  # noqa: E402

FIXTURES = HERE / 'fixtures'
SEATS = ('Aldershot', 'Belfast South and Mid Down', 'Chorley', 'Edinburgh North and Leith', 'Islington North',
         'York Central', 'Ynys Môn')
BOM = b'\xef\xbb\xbf'


def lines_of(body):
    """(header line, [other lines]), each with its line ending, as bytes."""
    lines = body.splitlines(keepends=True)
    return lines[0], lines[1:]


def field(line, index):
    import csv
    import io
    return next(csv.reader(io.StringIO(line.decode('utf-8-sig'))))[index]


def column(header, name):
    import csv
    import io
    return next(csv.reader(io.StringIO(header.decode('utf-8-sig')))).index(name)


def cut(body, name, keep):
    header, rest = lines_of(body)
    i = column(header, name)
    kept = [line for line in rest if field(line, i) in keep]
    return header + b''.join(kept), len(kept)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--cache', required=True, help='the harvest cache holding the three official files')
    ap.add_argument('--records', required=True, help='the directory the harvester wrote the record into')
    args = ap.parse_args(argv)
    election = election_entry('GB', 'commons-2024')
    entry = next(e for e in national.load_manifest(national.manifest_path('GB'))['records']
                 if e['election'] == 'commons-2024')
    raw = (Path(args.records) / f'{entry["sha256"]}.json').read_bytes()
    assert not national.bytes_problems(raw, entry), 'the record is not the one the manifest names'
    record = json.loads(raw, object_pairs_hook=OrderedDict)

    got = {url: fetch(url, args.cache) for url in [election['source_url']] + [t['url'] for t in election['second_tables']]}
    for s in entry['sources']:
        assert got[s['url']]['sha256'] == s['sha256'], f'{s["url"]} is not the file the manifest names'
    candidacies, parties, winners = (got[u]['bytes'] for u in got)
    out = OrderedDict()
    excerpt, n = cut(candidacies, 'Constituency name', SEATS)
    out['candidacies-excerpt.csv'] = (excerpt, election['source_url'], n)
    header, rest = lines_of(excerpt)
    standing = {field(line, column(header, 'Main party name')) for line in rest} - {''}
    excerpt, n = cut(parties, 'Party name', standing)
    out['political-parties-excerpt.csv'] = (excerpt, election['second_tables'][0]['url'], n)
    excerpt, n = cut(winners, 'Constituency name', SEATS)
    out['majority-excerpt.csv'] = (excerpt, election['second_tables'][1]['url'], n)

    FIXTURES.mkdir(parents=True, exist_ok=True)
    index = OrderedDict(note='Excerpts of the House of Commons Library\'s files for the 2024 general election: each '
                             'file\'s header line and the unaltered lines of the seats listed. Made by '
                             'countries/GB/tests/make_fixtures.py.',
                        seats=list(SEATS), files=[])
    for name, (body, url, n) in out.items():
        (FIXTURES / name).write_bytes(body)
        index['files'].append(OrderedDict(file=name, sha256=national.sha256_bytes(body), size=len(body), rows=n,
                                          cut_from=OrderedDict(url=url, sha256=got[url]['sha256'],
                                                               size=len(got[url]['bytes']),
                                                               fetched_at=got[url]['fetched_at'])))

    contests = [c for c in record['contests'] if c['seat']['name'] in SEATS]
    assert len(contests) == len(SEATS)
    used = {k['party'] for c in contests for k in c['candidacies']}
    regions = {c['seat']['region'] for c in contests} | {record['house']['region']}
    cutting = OrderedDict(record)
    cutting['parties'] = [p for p in record['parties'] if p['code'] in used]
    cutting['regions'] = [r for r in record['regions'] if r['code'] in regions]
    cutting['contests'] = contests
    cutting['excerpt'] = OrderedDict(of=entry['sha256'], contests=len(contests))
    body = national.serialize(cutting)
    sha = national.sha256_bytes(body)
    bucket = FIXTURES / 'bucket' / national.KEY_PREFIX
    bucket.mkdir(parents=True, exist_ok=True)
    for old in bucket.glob('*.json'):
        old.unlink()
    (bucket / f'{sha}.json').write_bytes(body)
    fixture_entry = OrderedDict(entry, key=national.key_of(sha), sha256=sha, size=len(body))
    (FIXTURES / 'manifest.json').write_text(json.dumps(
        OrderedDict(schema=1, note='Names the record excerpt under bucket/: a test fixture, never imported into D1.',
                    records=[fixture_entry]), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    index['record'] = OrderedDict(key=national.key_of(sha), sha256=sha, size=len(body), cut_from=entry['sha256'])
    (FIXTURES / 'fixtures.json').write_text(json.dumps(index, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for f in index['files']:
        print(f'{f["file"]}: {f["rows"]} rows, {f["size"]} bytes, sha256 {f["sha256"]}')
    print(f'record excerpt: {len(contests)} contests, {len(body)} bytes, sha256 {sha}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
