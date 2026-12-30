#!/usr/bin/env python3
"""Turn national records into SQL for the election-atlas D1 database.

    python3 backend/d1/ingest_national.py --records <dir> --out national.sql
        [--manifest countries/GB/inputs/manifest.json ...] [--only GB/commons-2024]
        [--skip-present present.txt] [--max-rows N]

A national record is one election of one country's national house, in the one
shape every country's harvester writes (harvest/national_record.py). The committed
manifests (countries/<CC>/inputs/manifest.json; every country's unless --manifest
names some) say which records exist; their bytes are read from --records, a
directory laid out like the R2 bucket they are kept in (<dir>/<key>, as
backend/national_store.py fetches them). Nothing here names a country.

Before any SQL is written, each record's bytes must be the ones its manifest
entry names (sha256 and size), its path and sources must be that entry's, and it
must pass both gates: harvest/validate.py (published, registered publisher on its
own host, sha256 and fetched_at on every source) and harvest/national_record.py's shape
gate (which also refuses a cross-check that is not a match). One problem refuses
the whole run.

A record writes new rows only, under ids no other country can hold: its house,
parties and regions carry its ISO code (`GB:commons`, `GB:Lab`, `GB-ENG`), and
every row id is a hash of a natural key that starts from that house
(backend/d1/ingest.py `rid`, the same function India's import uses). The country
row and the publisher rows are not written here: a reviewed migration writes
them, and a record whose country or publisher D1 does not hold fails on its
foreign key.

    term, seat, contest, candidacy, seat_holding
                     the facts: export_national.py rebuilds the contests from them
    cross_check      one row per second table compared, with what was compared
    document         one row: the record without its contests (`head`); written
                     last, so D1 holds a record's document only with all its facts
    document_source  the record's source and each second table, in order

--skip-present leaves out a record whose document D1 already holds, so a re-run
writes nothing. --max-rows refuses, with no SQL written, a run whose estimated
rows written exceed it (the free plan allows 100,000 a day).
"""
import argparse
import json
import sys
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
from ingest import SECONDARY_INDEXES, STATEMENT_BYTES, lit, rid  # noqa: E402
from harvest import national_record as national  # noqa: E402
from harvest.validate import validate  # noqa: E402

FAMILY = 'national'
COLUMNS = OrderedDict([
    ('source', ('id', 'publisher', 'url', 'sha256', 'fetched_at')),
    ('region', ('code', 'country', 'name', 'kind')),
    ('party', ('code', 'name', 'colour', 'in_registry', 'country')),
    ('house', ('id', 'kind', 'region_code', 'name', 'system', 'national')),
    ('term', ('id', 'house_id', 'election_year', 'label', 'source_id', 'held_from', 'held_to', 'status')),
    ('seat', ('id', 'house_id', 'region_code', 'number', 'name', 'geo_uid', 'delimitation', 'magnitude', 'tier')),
    ('contest', ('id', 'term_id', 'seat_id', 'seq', 'position', 'label', 'held_on', 'reason', 'uncontested',
                 'extra', 'source_id')),
    ('candidacy', ('contest_id', 'basis', 'position', 'party_code', 'candidate', 'votes')),
    ('seat_holding', ('id', 'seat_id', 'term_id', 'member', 'party_code', 'began_by', 'from_date', 'to_date',
                      'ended_by', 'contest_id')),
    ('cross_check', ('term_id', 'check_name', 'primary_id', 'second_id', 'outcome', 'detail')),
    # last: a record's document row is what --skip-present reads, so it is written
    # only after every fact it stands for
    ('document', ('path', 'family', 'term_id', 'ministry_id', 'head', 'layout', 'source_id')),
    ('document_source', ('path', 'position', 'source_id')),
])
# Rows a later record of the same country may need again: written once, ignored after.
SHARED = ('source', 'region', 'party', 'house', 'term', 'seat')
D1_STATEMENT_LIMIT = 100_000


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def contest_extra(contest):
    """A contest's published fields with no column, and its candidacies': the JSON
    kept in contest.extra, from which the export puts them back; None when there are none."""
    extra = OrderedDict()
    if contest.get('extra'):
        extra['contest'] = contest['extra']
    per = OrderedDict((str(i), k['extra']) for i, k in enumerate(contest['candidacies']) if k.get('extra'))
    if per:
        extra['candidacies'] = per
    return dumps(extra) if extra else None


def rows_of(record):
    """{table: [row, ...]} for one record, in insert order."""
    rows = OrderedDict((t, []) for t in COLUMNS)
    cc = record['country']
    blocks = [record['source']] + list(record['sources'])
    source_ids = []
    for b in blocks:
        sid = rid('source', b['url'], b['sha256'])
        source_ids.append(sid)
        if sid not in [r['id'] for r in rows['source']]:
            rows['source'].append(dict(id=sid, publisher=b['publisher'], url=b['url'], sha256=b['sha256'],
                                       fetched_at=b['fetched_at']))
    primary = source_ids[0]
    for r in record['regions']:
        rows['region'].append(dict(code=r['code'], country=cc, name=r['name'], kind=r['kind']))
    for p in record['parties']:
        rows['party'].append(dict(code=p['code'], name=p['name'], colour=p.get('colour'), in_registry=0, country=cc))
    house = record['house']
    rows['house'].append(dict(id=house['id'], kind=house['kind'], region_code=house['region'], name=house['name'],
                              system=house['system'], national=1 if house['national'] else 0))
    election = record['election']
    term_id = rid('term', house['id'], election['year'])
    rows['term'].append(dict(id=term_id, house_id=house['id'], election_year=election['year'], label=election['label'],
                             source_id=primary, held_from=election['held_from'], held_to=election['held_to'],
                             status=election['status']))
    head = OrderedDict((k, (None if k == national.BODY else v)) for k, v in record.items())
    rows['document'].append(dict(path=record['path'], family=FAMILY, term_id=term_id, ministry_id=None,
                                 head=dumps(head), layout=json.dumps(national.LAYOUT), source_id=primary))
    for i, sid in enumerate(source_ids):
        rows['document_source'].append(dict(path=record['path'], position=i, source_id=sid))
    for c in record['cross_checks']:
        rows['cross_check'].append(dict(term_id=term_id, check_name=c['check'], primary_id=primary,
                                        second_id=source_ids[1 + c['second']], outcome=c['outcome'],
                                        detail=c['detail']))
    for position, c in enumerate(record['contests']):
        seat = {**record['seat_defaults'], **c['seat']}
        seat_id = rid('seat', house['id'], seat['region'], seat['number'], seat['delimitation'])
        rows['seat'].append(dict(id=seat_id, house_id=house['id'], region_code=seat['region'], number=seat['number'],
                                 name=seat['name'], geo_uid=None, delimitation=seat['delimitation'],
                                 magnitude=seat['magnitude'], tier=seat['tier']))
        contest_id = rid('contest', term_id, seat_id, 0)
        rows['contest'].append(dict(id=contest_id, term_id=term_id, seat_id=seat_id, seq=0, position=position,
                                    label=seat['name'], held_on=c['held_on'], reason=None, uncontested=0,
                                    extra=contest_extra(c), source_id=primary))
        for i, k in enumerate(c['candidacies']):
            rows['candidacy'].append(dict(contest_id=contest_id, basis='candidate', position=i, party_code=k['party'],
                                          candidate=k['candidate'], votes=k['votes']))
        for i, e in enumerate(c['elected']):
            # the natural key India's import gives a general winner, with the member's
            # place added for a seat that returns more than one
            key = ('holding', seat_id, term_id, 'general', '', contest_id) + ((i,) if i else ())
            rows['seat_holding'].append(dict(id=rid(*key), seat_id=seat_id, term_id=term_id, member=e['member'],
                                             party_code=e['party'], began_by='general', from_date=None, to_date=None,
                                             ended_by=None, contest_id=contest_id))
    return rows


def merge(per_record):
    """One {table: rows} for several records; a shared row is written once."""
    out = OrderedDict((t, []) for t in COLUMNS)
    seen = set()
    for rows in per_record:
        for table, items in rows.items():
            key_columns = COLUMNS[table][:1] if table in SHARED else None
            for r in items:
                if key_columns:
                    key = (table, r[key_columns[0]])
                    if key in seen:
                        continue
                    seen.add(key)
                out[table].append(r)
    return out


def to_sql(rows):
    """(SQL text, {table: row count}); statements stay under STATEMENT_BYTES, and a
    single row too large for one D1 statement refuses the run."""
    out = ['-- election-atlas D1 import, national records; generated by backend/d1/ingest_national.py']
    counts = OrderedDict()
    for table, items in rows.items():
        counts[table] = len(items)
        if not items:
            continue
        cols = COLUMNS[table]
        verb = 'INSERT OR IGNORE' if table in SHARED else 'INSERT'
        prefix = f'{verb} INTO {table} ({", ".join(cols)}) VALUES\n'
        chunk, size = [], len(prefix.encode())
        for r in items:
            values = '(' + ', '.join(lit(r[c]) for c in cols) + ')'
            n = len(values.encode()) + 2
            if len(prefix.encode()) + n > D1_STATEMENT_LIMIT:
                raise SystemExit(f'refusing: one {table} row is {n} bytes, more than a D1 statement holds')
            if chunk and size + n > STATEMENT_BYTES:
                out.append(prefix + ',\n'.join(chunk) + ';')
                chunk, size = [], len(prefix.encode())
            chunk.append(values)
            size += n
        out.append(prefix + ',\n'.join(chunk) + ';')
    return '\n'.join(out) + '\n', counts


def estimate_rows_written(counts):
    """rows x (1 + secondary indexes): D1's documented counting rule (ingest.py's figures)."""
    return sum(n * (1 + SECONDARY_INDEXES.get(t, 0)) for t, n in counts.items())


def read_record(raw, entry=None, allow_excerpt=False):
    """(record, problems) for a record's bytes, checked against its manifest entry and both gates."""
    report = national.bytes_problems(raw, entry) if entry else []
    try:
        rec = json.loads(raw.decode('utf-8'), object_pairs_hook=OrderedDict)
    except (UnicodeDecodeError, ValueError) as e:
        return None, report + [f'not a JSON record ({e})']
    where = rec.get('path') if isinstance(rec, dict) else None
    report += [f'{where}: {p}' for p in validate(rec, None, [])]
    report += [f'{where}: {p}' for p in national.problems(rec, allow_excerpt)]
    if entry and isinstance(rec, dict):
        report += national.record_matches_entry(rec, entry)
    return rec, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--records', required=True, help='a directory laid out like the R2 bucket: <dir>/<key>')
    ap.add_argument('--out', required=True, help='write the SQL here')
    ap.add_argument('--manifest', action='append', help='a manifest to read instead of every country\'s (repeatable)')
    ap.add_argument('--only', help='<CC>/<election id>: import that one record')
    ap.add_argument('--skip-present', help='a file of document paths already in D1 (one per line)')
    ap.add_argument('--max-rows', type=int, help='refuse (exit 1, no SQL written) if the estimated rows written exceed this')
    ap.add_argument('--allow-excerpt', action='store_true',
                    help='accept a record marked as an excerpt: a test fixture, for a local stand-in database only')
    args = ap.parse_args(argv)
    if args.manifest:
        # a record's country is in its path: national/<CC>/<house>/<year>.json
        named = [((str(e.get('path', '')).split('/')[1:2] or [''])[0], e) for m in args.manifest
                 for e in national.load_manifest(m).get('records') or []]
    else:
        named = national.manifests()
    if args.only:
        named = [(cc, e) for cc, e in named if f'{cc}/{e["election"]}' == args.only]
    if not named:
        raise SystemExit('ingest_national: the manifests name no such record')
    present = set()
    if args.skip_present:
        present = {l.strip() for l in Path(args.skip_present).read_text(encoding='utf-8').splitlines() if l.strip()}

    report, records, skipped = [], [], []
    for _cc, entry in named:
        report += national.entry_problems(entry)
        if report:
            continue
        if entry['path'] in present:
            skipped.append(entry['path'])
            continue
        path = Path(args.records) / entry['key']
        if not path.is_file():
            report.append(f'{entry["path"]}: no record at {path}')
            continue
        rec, bad = read_record(path.read_bytes(), entry, args.allow_excerpt)
        report += bad
        if not bad:
            records.append(rec)
    if report:
        raise SystemExit('ingest_national: refusing to import\n  ' + '\n  '.join(report))
    for path in skipped:
        print(f'left out, already in D1: {path}')
    sql, counts = to_sql(merge([rows_of(r) for r in records]))
    estimate = estimate_rows_written(counts)
    for t, n in counts.items():
        print(f'{t:20s} {n:7d}')
    if args.max_rows is not None and estimate > args.max_rows:
        raise SystemExit(f'refusing: an estimated {estimate} rows written exceeds --max-rows {args.max_rows}')
    Path(args.out).write_text(sql, encoding='utf-8')
    for r in records:
        print(f'{r["path"]}: {len(r["contests"])} contests')
    print(f'estimated rows written (rows x (1 + secondary indexes)): {estimate}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
