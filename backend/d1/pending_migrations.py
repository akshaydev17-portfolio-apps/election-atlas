#!/usr/bin/env python3
"""Which migration files a D1 database has not had yet.

    npx wrangler d1 execute <database> --remote --json \\
        --command "SELECT name FROM d1_migrations" > applied.json
    python3 backend/d1/pending_migrations.py --applied applied.json --dir backend/migrations

Prints the file name of every `.sql` file in --dir that the database's
migrations table does not list, in the order they would be applied, one to a
line, and nothing when the database has had them all. wrangler records each
migration it applies under its file name in `d1_migrations`, the table it uses
unless the Worker config names another (`migrations_table`; this repository's
names none).

"Import into D1" asks this before it writes the live database: a run that would
apply a migration there must first pass the release gate, so the migration has
been rehearsed on pre-prod. The answer therefore has to be right or absent.
Exits 1, printing nothing on stdout, when --applied is not what
`wrangler d1 execute --json` writes for one successful SELECT of `name`, or when
--dir holds no migration file: a database is never read as up to date because
the question could not be answered.
"""
import argparse
import json
import sys
from pathlib import Path


def applied_names(text):
    """The names a `wrangler d1 execute --json` answer lists. Raises ValueError."""
    try:
        answer = json.loads(text)
    except ValueError as e:
        raise ValueError(f'not JSON ({e})') from None
    if not isinstance(answer, list) or len(answer) != 1 or not isinstance(answer[0], dict):
        raise ValueError('expected the result of exactly one statement')
    result = answer[0]
    rows = result.get('results')
    if result.get('success') is not True or not isinstance(rows, list):
        raise ValueError('the statement did not succeed')
    names = []
    for row in rows:
        name = row.get('name') if isinstance(row, dict) else None
        if not isinstance(name, str) or not name:
            raise ValueError(f'a row without a name: {row!r}')
        names.append(name)
    return names


def pending(files, applied):
    """The migration files not among `applied`, in file-name order, which is the order wrangler applies them in."""
    done = set(applied)
    return [name for name in sorted(files) if name not in done]


def main(argv=None, out=sys.stdout, err=sys.stderr):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--applied', required=True, help='what `wrangler d1 execute --json --command "SELECT name FROM d1_migrations"` wrote')
    ap.add_argument('--dir', required=True, help='the migrations directory (the Worker config\'s migrations_dir)')
    args = ap.parse_args(argv)
    directory = Path(args.dir)
    files = [p.name for p in directory.glob('*.sql')] if directory.is_dir() else []
    if not files:
        print(f'pending_migrations: no migration file in {args.dir}', file=err)
        return 1
    try:
        applied = applied_names(Path(args.applied).read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        print(f'pending_migrations: cannot read which migrations the database has from {args.applied}: {e}', file=err)
        return 1
    for name in pending(files, applied):
        print(name, file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
