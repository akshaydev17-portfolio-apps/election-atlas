#!/usr/bin/env python3
"""Import national records into a copy of a local D1 and show what moved: nothing that was there.

    python3 backend/d1/national_proof.py --db d1.sqlite --site dist --work national-proof \
        --records countries/GB/tests/fixtures/bucket --manifest countries/GB/tests/fixtures/manifest.json \
        --allow-excerpt

`--db` is a local copy of D1 as it stands (CI: the import of the pinned atlas data,
built from every migration), `--site` the site assembled from it. The records the
manifests name are imported into a copy, <work>/d1.sqlite, by the SQL
backend/d1/ingest_national.py writes, in one transaction with foreign keys on.
Then, and each is a failure (exit 1) if it does not hold:

  1. every row the database held is still there, unchanged: the import added rows
     and did nothing else (each table's rows before are a subset of its rows after);
  2. the atlas's own data files (backend/d1/export.py) are byte-identical before
     and after, file for file;
  3. every country /elections listed before has the same card, key for key;
  4. D1's foreign-key and integrity checks are clean;
  5. the provenance gate passes over the copy (tools/check_provenance.py --db);
  6. each record comes back out of the copy (backend/d1/export_national.py) with
     the exact bytes its manifest names.

CI runs this with the committed excerpt of a real record (--allow-excerpt), so it
shows the chain on seven real constituencies, not on an election. The same
command over the full record, read from a local stand-in for R2, is how the whole
election was proved before the first live import; neither run touches D1 or R2.
"""
import argparse
import io
import shutil
import sqlite3
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
import countries  # noqa: E402
import export  # noqa: E402
import export_national  # noqa: E402
import ingest_national  # noqa: E402
import migrations  # noqa: E402
import check_provenance  # noqa: E402


def tables(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def rows(db):
    """{table: set of its rows} for a database."""
    con = sqlite3.connect(db)
    out = {t: set(con.execute(f'SELECT * FROM {t}').fetchall()) for t in tables(con)}
    con.close()
    return out


def cards(db, site):
    listed, _skipped = countries.derive(db, site)
    return {c['code']: c for c in listed}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--db', required=True, help='a local copy of D1 as it stands; it is not written to')
    ap.add_argument('--site', required=True, help='the site assembled from that database (for the country pages)')
    ap.add_argument('--work', required=True, help='directory for the copy and the SQL (must not exist)')
    ap.add_argument('--records', required=True, help='the records, laid out like the bucket')
    ap.add_argument('--manifest', action='append', help='a manifest to import instead of every country\'s (repeatable)')
    ap.add_argument('--allow-excerpt', action='store_true', help='the records are test fixtures')
    args = ap.parse_args(argv)
    work = Path(args.work)
    if work.exists():
        print(f'national_proof: {work} already exists')
        return 1
    work.mkdir(parents=True)
    copy = work / 'd1.sqlite'
    shutil.copyfile(args.db, copy)

    before_rows, before_files, before_cards = rows(args.db), export.export(args.db), cards(args.db, args.site)

    argv = ['--records', args.records, '--out', str(work / 'national.sql')]
    for m in args.manifest or []:
        argv += ['--manifest', m]
    plan = io.StringIO()
    with redirect_stdout(plan):
        ingest_national.main(argv + (['--allow-excerpt'] if args.allow_excerpt else []))
    print(plan.getvalue().rstrip())
    con = sqlite3.connect(copy)
    migrations.load(con, work / 'national.sql')
    fk = con.execute('PRAGMA foreign_key_check').fetchall()
    integrity = con.execute('PRAGMA integrity_check').fetchall()
    con.close()

    failures = []
    after_rows = rows(copy)
    added = {t: len(after_rows[t]) - len(before_rows.get(t, ())) for t in after_rows}
    for t, held in before_rows.items():
        gone = held - after_rows.get(t, set())
        if gone:
            failures.append(f'{t}: {len(gone)} row(s) the database held are gone or changed')
    print('rows added: ' + ', '.join(f'{t} {n}' for t, n in added.items() if n) + f' ({sum(added.values())} in all)')
    print(f'rows the database held before: {sum(len(r) for r in before_rows.values())}, all still there unchanged'
          if not failures else 'ROWS CHANGED')

    after_files = export.export(copy)
    if list(after_files) != list(before_files):
        failures.append('the atlas\'s data files are not the same set before and after')
    differing = [rel for rel in before_files if after_files.get(rel) != before_files[rel]]
    failures += [f'{rel}: differs after the import' for rel in differing]
    print(f'the atlas\'s own data files: {len(before_files)} before, {len(after_files)} after, '
          f'{len(before_files) - len(differing)} byte-identical')

    after_cards = cards(copy, args.site)
    for code, card in before_cards.items():
        if after_cards.get(code) != card:
            failures.append(f'{code}: its /elections card changed')
    print(f'/elections cards listed before: {", ".join(sorted(before_cards)) or "none"}; each unchanged: '
          f'{all(after_cards.get(c) == card for c, card in before_cards.items())}')

    if fk:
        failures.append(f'foreign_key_check: {len(fk)} violation(s)')
    if integrity != [('ok',)]:
        failures.append(f'integrity_check: {integrity[:3]}')
    print(f'foreign_key_check: {len(fk)} violation(s); integrity_check: {integrity[0][0]}')

    gate = check_provenance.check_db(copy)
    failures += [f'provenance gate: {e}' for e in gate]
    print(f'provenance gate over the copy: {len(gate)} violation(s)')

    national_files = export_national.export(copy)
    named = export_national.unnamed(national_files, export_national.entries_of(args.manifest))
    failures += named
    for rel, raw in national_files.items():
        print(f'{rel}: {len(raw)} bytes back out of the copy, sha256 {export_national.national.sha256_bytes(raw)}')
    print(f'national records: {len(national_files)} exported, {len(national_files) - len(named)} with the bytes their manifest names')
    if not national_files:
        failures.append('no national record was imported')

    for f in failures:
        print('FAIL', f)
    print(f'national_proof: {len(failures)} failure(s); the copy is {copy}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
