#!/usr/bin/env python3
"""Apply the D1 migrations to a local SQLite database the way D1 applies them.

    python3 backend/d1/migrations.py --db d1.sqlite [--load day1.sql day2.sql]

builds a local copy of D1: every migration, then each --load file (the SQL
backend/d1/ingest.py writes) in one transaction, then a foreign-key check.

    wrangler d1 execute <database> --remote --json --command "SELECT name FROM d1_migrations" > applied.json
    python3 backend/d1/migrations.py --applied applied.json

fails, naming each one, when D1 has not applied a migration this repository
holds: the deploy runs it before it reads anything else, because the code it is
about to ship reads the schema those files create. The deploy never applies a
migration itself; the Import into D1 workflow does. From Python:

    import migrations
    con = sqlite3.connect('d1.sqlite')
    migrations.apply_all(con)

D1 enforces foreign keys in every query and runs one migration file as one
transaction. A migration that rebuilds a table other rows name (0003) depends on
both: it defers the foreign-key check to the end of its transaction, where one
row left naming a row that is gone fails the whole file. Run statement by
statement (sqlite3's executescript, which commits as it goes) the same file
fails at its first DROP TABLE on a database that holds data. So every local
copy of D1 (the tests, CI's import, the migration proof) is built through here.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / 'migrations'


def files(before=None):
    """The migration files in the order D1 applies them: by name. With `before`
    ('0003'), only the files whose name sorts before it."""
    return [p for p in sorted(DIR.glob('*.sql')) if before is None or p.name < before]


def apply(con, path):
    """Run one migration file in one transaction, foreign keys on. A failure, at
    any statement or at the commit, rolls the whole file back and is raised."""
    con.commit()
    con.execute('PRAGMA foreign_keys = ON')
    try:
        con.executescript('BEGIN;\n' + Path(path).read_text(encoding='utf-8') + '\nCOMMIT;')
    except sqlite3.Error:
        if con.in_transaction:
            con.rollback()
        raise


def apply_all(con, paths=None):
    for path in files() if paths is None else paths:
        apply(con, path)


def load(con, sql_path):
    """Run one import file (backend/d1/ingest.py's SQL) in one transaction."""
    con.commit()
    con.execute('PRAGMA foreign_keys = ON')
    try:
        con.executescript('BEGIN;\n' + Path(sql_path).read_text(encoding='utf-8') + '\nCOMMIT;')
    except sqlite3.Error:
        if con.in_transaction:
            con.rollback()
        raise


def missing_from(applied_json):
    """The migration files D1 has not applied, given the JSON `wrangler d1 execute
    --json` printed for `SELECT name FROM d1_migrations`."""
    doc = json.loads(Path(applied_json).read_text(encoding='utf-8'))
    applied = {row['name'] for result in doc for row in result['results']}
    return [p.name for p in files() if p.name not in applied]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--db', help='the SQLite file to build (must not exist yet)')
    mode.add_argument('--applied', metavar='JSON', help="D1's answer to SELECT name FROM d1_migrations "
                      '(wrangler d1 execute --json): fail if a migration file is not among them')
    ap.add_argument('--load', nargs='*', default=[], metavar='SQL', help='import files to run after the migrations')
    args = ap.parse_args(argv)
    if args.applied:
        missing = missing_from(args.applied)
        for name in missing:
            print(f'::error::D1 has not applied {name}')
        if missing:
            print('migrations: refusing to deploy code that reads a schema D1 does not have yet. Run the '
                  '"Import into D1" workflow (it applies outstanding migrations before it imports, and imports '
                  'nothing when D1 already holds every document), then run this deploy again.')
            return 1
        print(f'migrations: D1 has applied all {len(files())} migration(s)')
        return 0
    if Path(args.db).exists():
        print(f'migrations: {args.db} already exists; a local copy of D1 is built from nothing')
        return 1
    con = sqlite3.connect(args.db)
    apply_all(con)
    for sql_path in args.load:
        load(con, sql_path)
    bad = con.execute('PRAGMA foreign_key_check').fetchall()
    con.close()
    if bad:
        print(f'migrations: {len(bad)} foreign-key violation(s) in {args.db}: {bad[:5]}')
        return 1
    print(f'migrations: {args.db} built from {len(files())} migration(s) and {len(args.load)} import file(s); '
          'foreign_key_check empty')
    return 0


if __name__ == '__main__':
    sys.exit(main())
