#!/usr/bin/env python3
"""Whether a pre-prod deploy has to copy the live database again, and the record that lets it not.

    python3 backend/d1/preprod_copy.py kind    twin-tables.json
    python3 backend/d1/preprod_copy.py decide  --kind recorded --twin twin.json --live live.json \\
                                               --asked false --work <dir>
    python3 backend/d1/preprod_copy.py planned --plan whole-plan.txt --copies 1
    python3 backend/d1/preprod_copy.py record  --kind recorded --twin twin-after.json --work <dir> \\
                                               --copy no --commit <sha> --out record.sql

A copy of the live database into the pre-prod one (the tool's `seed`) writes every row of it.
deploy.yml used to make one on every pre-prod deploy. It now makes one only when this script
says the pre-prod database is not already what a copy would give. Nothing here reaches a
database: the workflow asks its questions with `wrangler d1 execute --json --command`, each one
SELECT, and hands the answers to this script as files. The SELECTs are the constants below; the
workflow writes them out and backend/test_workflows.py holds the two to the same text.

What makes a copy unnecessary. After a green deploy the last step of the job writes one small
table into the pre-prod database, `atlas_preprod_copy`, that says three things:

  * the pins of the commit it was built from: the data (backend/atlas-source.json's commit,
    countries/IN/inputs and every countries/<CC>/inputs/manifest.json), the migrations (backend/migrations), and the recipe (deploy.yml, this
    script, backend/d1/ingest.py and what it imports, and the files of preprod/ that the tool's
    copy reads);
  * the state of the live database it was copied from, read before the copy;
  * its own state at the end of that deploy.

A "state" is a digest of three lists a database answers with one SELECT: its tables, views and
indexes with their SQL, the migrations it has applied, and the documents it holds. Everything
that writes a database in this repository changes one of them: a release applies a migration or
imports documents, and a copy replaces every table.

The next deploy skips the copy only when all of this is still so: the record is there, the
pre-prod database is in the state it names, the live database is in the state it names, and the
commit's three pins are the record's. Then copying, migrating and importing would produce what
is already there. Anything else is a reason to copy, and the reason is printed in one line.

The record is inside the database it describes, so it cannot outlive it: the tool's copy drops
every table first, and a copy that fails empties the database. A deploy that copied and then
went red leaves no record, and the next one copies again.

A pending migration is the tool's own case: its `migrate` copies the live database itself
before it applies one. When the record is there and a migration of the commit is not yet
applied to the pre-prod database, the copy is left to that step (`copy=migrate`), and the last
step of the job fails if the record is then still there, which would mean no copy was made.

docs/adr/0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md
has the reasoning and what only a real run shows.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

RECORD = 'atlas_preprod_copy'
# The tables a database must have before the two questions below can be asked of it.
NEEDED = ('d1_migrations', 'document')

# The three questions, each one SELECT. deploy.yml writes them out in its steps.
SQL_TABLES = "SELECT name FROM sqlite_master WHERE type = 'table'"
SQL_STATE = ("SELECT 'object' AS kind, type || ' ' || name AS name, sql AS detail FROM sqlite_master "
             "UNION ALL SELECT 'migration', name, NULL FROM d1_migrations "
             "UNION ALL SELECT 'document', path, NULL FROM document")
SQL_STATE_AND_RECORD = SQL_STATE + f" UNION ALL SELECT 'record', key, value FROM {RECORD}"

# What the record holds: the three pins, the two states, and for a reader the commit and the time.
PINS = ('data_pin', 'migrations_pin', 'recipe_pin')
COMPARED = PINS + ('live_state', 'twin_state')
KEYS = COMPARED + ('commit', 'recorded_at')

DATA_PIN = REPO / 'backend' / 'atlas-source.json'
INPUTS = REPO / 'countries' / 'IN' / 'inputs'
# the national records a commit names (backend/national_store.py): data too
MANIFESTS = 'countries/*/inputs/manifest.json'
MIGRATIONS = REPO / 'backend' / 'migrations'
# What builds the pre-prod database from a copy: the steps (the tool's version is in them), the
# import and what it imports, this script, and the two files of preprod/ the tool's own copy
# reads from the commit: contact-columns.json, the columns whose email addresses it replaces
# in the copy, and after-seed.sql, the SQL it runs on a fresh copy when there is one. A change
# to the declaration alone has to reach pre-prod, and it reaches it only through a copy.
RECIPE = ('.github/workflows/deploy.yml', 'backend/d1/ingest.py', 'backend/d1/preprod_copy.py',
          'harvest/__init__.py', 'harvest/validate.py', 'harvest/common.py', 'harvest/registry.py',
          'backend/national_store.py', 'backend/d1/ingest_national.py', 'harvest/national_record.py',
          'preprod/contact-columns.json', 'preprod/after-seed.sql')
RECIPE_GLOBS = ('countries/*/sources.json',)

REASONS = {
    'asked': 'needed, because this run was started by hand with copy_live',
    'empty': 'needed, because the pre-prod database is empty',
    'no-record': 'needed, because the pre-prod database carries no record of a green deploy, so it is not in the state one left it',
    'migration-pending': 'left to the migrations step, because a migration of this commit is pending on the pre-prod database '
                         'and the tool copies the live database itself before it applies one',
    'twin-changed': 'needed, because the pre-prod database is not in the state the last green deploy left it',
    'live-changed': 'needed, because the live database has changed since the pre-prod database was copied from it',
    'data-pin': 'needed, because this commit\'s data pin differs from the one the pre-prod database was built from',
    'migrations': 'needed, because this commit\'s migrations are not the ones the pre-prod database was built with',
    'recipe': 'needed, because the steps that build the pre-prod database have changed since it was built '
              '(the deploy workflow, the import, this decision, or a file of preprod/ that the tool\'s copy reads)',
    'same': 'not needed: it holds what a green deploy of this data pin left, and the live database has not changed since',
}
SAID = 'copy of the live database into the pre-prod database: '


class Unreadable(ValueError):
    """An answer that is not the one successful statement that was asked."""


def rows(path):
    """The rows of one `wrangler d1 execute --json --command <one SELECT>` answer.

    Anything but one successful statement with a list of rows raises Unreadable: a database is
    never read as empty, or as unchanged, because the question went unanswered."""
    try:
        answer = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Unreadable(f'{path}: not JSON ({error.__class__.__name__})') from error
    if not (isinstance(answer, list) and len(answer) == 1 and isinstance(answer[0], dict)
            and answer[0].get('success') is True and isinstance(answer[0].get('results'), list)
            and all(isinstance(row, dict) for row in answer[0]['results'])):
        raise Unreadable(f'{path}: not the answer of one successful SELECT')
    return answer[0]['results']


def kind_of(tables):
    """`recorded`, `unrecorded` or `empty`, from the names of a database's tables."""
    names = {row.get('name') for row in tables}
    if not names & {RECORD, *NEEDED}:
        return 'empty'
    return 'recorded' if names >= {RECORD, *NEEDED} else 'unrecorded'


def own(name):
    """Whether a table, view or index is the app's: not SQLite's, not Cloudflare's, not the record."""
    return not (name.startswith('sqlite_') or name.startswith('_cf_') or name == RECORD)


def read_state(path):
    """(state digest, applied migrations, record) from an answer to SQL_STATE or
    SQL_STATE_AND_RECORD. The record is {} when the answer has none."""
    objects, migrations, documents, record = [], [], [], {}
    for row in rows(path):
        kind, name, detail = row.get('kind'), row.get('name'), row.get('detail')
        if not isinstance(name, str):
            raise Unreadable(f'{path}: a row without a name')
        if kind == 'object':
            if own(name.split(' ', 1)[-1]):
                objects.append([name, detail])
        elif kind == 'migration':
            migrations.append(name)
        elif kind == 'document':
            documents.append(name)
        elif kind == 'record':
            record[name] = detail
        else:
            raise Unreadable(f'{path}: a row of an unknown kind')
    listed = [sorted(objects, key=lambda o: o[0]), sorted(migrations), sorted(documents)]
    digest = hashlib.sha256(json.dumps(listed, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
    return digest, sorted(migrations), record


def digest_of(files, root=REPO):
    """One digest over files of the checkout: each path with the sha256 of its bytes."""
    listed = [[path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()]
              for path in sorted(files) if path.is_file()]
    return hashlib.sha256(json.dumps(listed, separators=(',', ':')).encode()).hexdigest()


def migration_files(root=REPO):
    """The commit's migration files, by name, as the tool lists them: every .sql of the directory."""
    directory = root / MIGRATIONS.relative_to(REPO)
    return sorted(path.name for path in directory.glob('*.sql')) if directory.is_dir() else []


def pins(root=REPO):
    """{data_pin, migrations_pin, recipe_pin} of a checkout."""
    source = json.loads((root / DATA_PIN.relative_to(REPO)).read_text(encoding='utf-8'))
    pinned = json.dumps([source.get('repository'), source.get('commit'), source.get('path')])
    inputs = root / INPUTS.relative_to(REPO)
    named = set(inputs.rglob('*')) | set(root.glob(MANIFESTS))
    data = hashlib.sha256((pinned + digest_of(named, root)).encode()).hexdigest()
    recipe = [root / rel for rel in RECIPE] + [path for pattern in RECIPE_GLOBS for path in root.glob(pattern)]
    return {
        'data_pin': data,
        'migrations_pin': digest_of((root / MIGRATIONS.relative_to(REPO)).glob('*.sql'), root),
        'recipe_pin': digest_of(recipe, root),
    }


def decide(kind, twin, live, asked, root=REPO):
    """(copy, reason, copies, live state): `copy` is yes, migrate or no; `copies` is how many copies
    of the live database this run may make, for the guard on rows written.

    `twin` is the answer to SQL_STATE_AND_RECORD (only read when `kind` is recorded), `live` the
    answer to SQL_STATE asked of the live database."""
    live_state, live_applied, _ = read_state(live)
    files = migration_files(root)
    # After a copy the pre-prod database has the live one's migrations: one of the commit's that
    # is not among them is pending then, and the tool copies a second time before it applies it.
    after_a_copy = 1 + (1 if set(files) - set(live_applied) else 0)
    if kind != 'recorded':
        return 'yes', 'empty' if kind == 'empty' else 'no-record', after_a_copy, live_state
    twin_state, twin_applied, record = read_state(twin)
    if not all(isinstance(record.get(key), str) and record[key] for key in COMPARED):
        return 'yes', 'no-record', after_a_copy, live_state
    if set(files) - set(twin_applied):
        return 'migrate', 'migration-pending', 1, live_state
    now = pins(root)
    reason = ('asked' if asked
              else 'twin-changed' if record['twin_state'] != twin_state
              else 'live-changed' if record['live_state'] != live_state
              else 'data-pin' if record['data_pin'] != now['data_pin']
              else 'migrations' if record['migrations_pin'] != now['migrations_pin']
              else 'recipe' if record['recipe_pin'] != now['recipe_pin']
              else 'same')
    if reason == 'same':
        return 'no', reason, 0, live_state
    return 'yes', reason, after_a_copy, live_state


def estimate_in(plan):
    """The rows ingest.py estimates for the SQL it wrote, from what it printed."""
    found = re.findall(r'^estimated rows written \(.*\): (\d+)$', Path(plan).read_text(encoding='utf-8'), re.M)
    if len(found) != 1:
        raise Unreadable(f'{plan}: no estimate of rows written in ingest.py\'s plan')
    return int(found[0])


def sql_text(value):
    return "'" + value.replace("'", "''") + "'"


def record_sql(values):
    """The SQL that replaces the record with `values`."""
    for key in KEYS:
        if not re.fullmatch(r'[0-9a-zA-Z:.+-]{1,80}', values[key]):
            raise ValueError(f'the record\'s {key} is not a digest, a commit or a time')
    listed = ',\n'.join(f'  ({sql_text(key)}, {sql_text(values[key])})' for key in KEYS)
    return (f'CREATE TABLE IF NOT EXISTS {RECORD} (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;\n'
            f'DELETE FROM {RECORD};\n'
            f'INSERT INTO {RECORD} (key, value) VALUES\n{listed};\n')


def record(kind, twin, live_state, copy, commit, root=REPO, now=None):
    """(what to say, the SQL to run or None). Raises ValueError when what the database holds at
    the end of the job contradicts what the job decided at its start."""
    if kind == 'empty':
        raise ValueError('the pre-prod database is empty at the end of a deploy that built a site from it')
    twin_state, _, held = read_state(twin)
    if copy in ('yes', 'migrate') and held:
        raise ValueError({
            'yes': 'the record of an earlier deploy is still in the pre-prod database after this run\'s copy, which drops every table',
            'migrate': 'the migrations step made no copy of the live database although a migration of this commit was pending '
                       'on the pre-prod database: the record of an earlier deploy is still there',
        }[copy])
    if copy == 'no' and not held:
        raise ValueError('this run made no copy, and the record it found in the pre-prod database at its start is gone: '
                         'the database was written during the run by something other than a copy')
    wanted = {**pins(root), 'live_state': live_state, 'twin_state': twin_state}
    if held:
        differing = [key for key in COMPARED if held.get(key) != wanted[key]]
        if differing:
            raise ValueError('this run made no copy, and the pre-prod database is no longer what its record says '
                             f'({", ".join(differing)}): it was written during the run by something other than a copy')
        return 'unchanged: the pre-prod database is as its record says', None
    wanted['commit'] = commit
    wanted['recorded_at'] = (now or datetime.now(timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return 'written: the next deploy copies the live database only if something has changed', record_sql(wanted)


def output(**values):
    """Writes step outputs for the workflow, when it runs in one."""
    path = os.environ.get('GITHUB_OUTPUT')
    if path:
        with open(path, 'a', encoding='utf-8') as out:
            out.writelines(f'{key}={value}\n' for key, value in values.items())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('kind', help='recorded, unrecorded or empty, from the answer to SQL_TABLES')
    p.add_argument('tables')
    p = sub.add_parser('decide', help='whether this deploy copies the live database, and why, in one line')
    p.add_argument('--kind', required=True, choices=('recorded', 'unrecorded', 'empty'))
    p.add_argument('--twin', help='the answer to SQL_STATE_AND_RECORD (a recorded database only)')
    p.add_argument('--live', required=True, help='the answer to SQL_STATE asked of the live database')
    p.add_argument('--asked', default='false', help='"true" when a person asked for the copy')
    p.add_argument('--work', required=True, help='where the live database\'s state is kept for the record step')
    p = sub.add_parser('planned', help='the rows a run that copies may write')
    p.add_argument('--plan', required=True, help='what ingest.py printed for the whole of the commit\'s data')
    p.add_argument('--copies', required=True, type=int)
    p = sub.add_parser('record', help='the SQL that records what the pre-prod database holds, when it has to be written')
    p.add_argument('--kind', required=True, choices=('recorded', 'unrecorded', 'empty'))
    p.add_argument('--twin', required=True, help='the answer to SQL_STATE or SQL_STATE_AND_RECORD at the end of the job')
    p.add_argument('--work', required=True)
    p.add_argument('--copy', required=True, choices=('yes', 'migrate', 'no'))
    p.add_argument('--commit', required=True)
    p.add_argument('--out', required=True)
    args = ap.parse_args(argv)
    try:
        if args.command == 'kind':
            print(kind_of(rows(args.tables)))
        elif args.command == 'decide':
            if args.kind == 'recorded' and not args.twin:
                ap.error('--twin is required for a recorded database')
            copy, reason, copies, live_state = decide(args.kind, args.twin, args.live, args.asked == 'true')
            (Path(args.work) / 'live-state').write_text(live_state + '\n', encoding='utf-8')
            (Path(args.work) / 'copies').write_text(f'{copies}\n', encoding='utf-8')
            output(copy=copy, reason=reason)
            print(SAID + REASONS[reason])
        elif args.command == 'planned':
            print(estimate_in(args.plan) * args.copies)
        else:
            live_state = (Path(args.work) / 'live-state').read_text(encoding='utf-8').strip()
            try:
                said, sql = record(args.kind, args.twin, live_state, args.copy, args.commit)
            except Unreadable:
                # Not a contradiction, only a question that went unanswered at the end of a deploy
                # that is otherwise done. Nothing is written: a run that copied leaves no record, and
                # a run that did not leaves the one it found, which the next deploy checks again.
                print('::warning title=Not recorded::what the pre-prod database holds could not be read at the end of the job. '
                      'The deploy stands. With no record that matches, the next pre-prod deploy copies the live database again.')
                return 0
            if sql:
                Path(args.out).write_text(sql, encoding='utf-8')
            print('record of what the pre-prod database holds: ' + said)
    except (Unreadable, ValueError, OSError) as error:
        print(f'::error title=Pre-prod database::{error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
