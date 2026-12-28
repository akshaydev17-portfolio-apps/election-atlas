#!/usr/bin/env python3
"""Prove migration 0003 and every later one change nothing India's pages read.

    python3 backend/d1/migration_proof.py --data <atlas data dir> --work <scratch dir> [--fresh d1.sqlite]

Builds a copy of D1 as it is before the migration (migrations 0001 and 0002, then
the import with the columns it wrote then), applies 0003 and every later migration
to a copy of that, each in one transaction with foreign keys on, as D1 does, and
fails unless all of these hold:

  1. every migration applies, `PRAGMA foreign_key_check` is empty and
     `PRAGMA integrity_check` says ok;
  2. every row of every table that existed before is still there with the values
     it had (ids included), in the columns it had;
  3. backend/d1/export.py writes the same files, byte for byte, from the copy
     before and the copy after;
  4. tools/check_provenance.py reports 0 violations over the files and the
     database after (with the atlas's data/manifest.json beside the files, as the
     assembled site has it: the gate reads the real assembly cycles from it);
  5. with --fresh (the local D1 CI builds from every migration and today's
     import): the migrated copy and that database have the same schema, the same
     rows and the same /elections country list, so the database D1 becomes is the
     one CI tests.

The row counts it prints are the ones 0003 rewrites.
"""
import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import countries  # noqa: E402
import export  # noqa: E402
import ingest  # noqa: E402
import migrations  # noqa: E402

MIGRATION = '0003_countries.sql'
MANIFEST = REPO / 'data' / 'manifest.json'
REBUILT = ('source', 'region', 'house', 'document')


def tables(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def columns(con, table):
    return [r[1] for r in con.execute(f'PRAGMA table_info({table})')]


def rows(con, table, cols):
    return sorted(con.execute(f'SELECT {", ".join(cols)} FROM {table}').fetchall(), key=repr)


def schema(con):
    return con.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()


def database_before(path, data, overlay, registry):
    """D1 as it is before the migration: the earlier migrations, then the import
    written with the columns it had then (ingest.COLUMNS_BEFORE_0003)."""
    model, _static = ingest.build(ingest.Inputs(data, overlay), registry)
    sql, _counts = ingest.to_sql(model, 'all', ingest.COLUMNS_BEFORE_0003)
    con = sqlite3.connect(path)
    migrations.apply_all(con, migrations.files(before=MIGRATION))
    with tempfile.NamedTemporaryFile('w', suffix='.sql', encoding='utf-8') as f:
        f.write(sql)
        f.flush()
        migrations.load(con, f.name)
    con.close()


def write_files(files, out):
    for rel, raw in files.items():
        p = Path(out) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)


def country_list(db):
    """The /elections list D1 gives, with every country's page taken as present."""
    with tempfile.TemporaryDirectory() as site:
        con = sqlite3.connect(db)
        for (slug,) in con.execute('SELECT slug FROM country'):
            page = Path(site) / 'elections' / slug / 'index.html'
            page.parent.mkdir(parents=True)
            page.write_text('<!DOCTYPE html>')
        con.close()
        return countries.derive(db, site)


def prove(data, work, overlay=None, registry=None, fresh=None, migration=None):
    """Runs the proof under `work`; returns the list of failures (empty = proved)."""
    work = Path(work)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    migration = Path(migration) if migration else migrations.DIR / MIGRATION
    applied = [migration] + [p for p in migrations.files() if p.name > MIGRATION]
    names = ', '.join(p.name for p in applied)
    before_db, after_db = work / 'before.sqlite', work / 'after.sqlite'
    failures = []

    database_before(before_db, data, overlay, registry or {})
    shutil.copyfile(before_db, after_db)
    before = sqlite3.connect(before_db)
    print(f'before {migration.name}: {sum(len(rows(before, t, columns(before, t))) for t in tables(before))} rows '
          f'in {len(tables(before))} tables')
    print(f'rebuilt by {migration.name}: ' + ', '.join(
        f'{t} {before.execute(f"SELECT count(*) FROM {t}").fetchone()[0]}' for t in REBUILT)
        + f'; party rows given a country: {before.execute("SELECT count(*) FROM party").fetchone()[0]}')

    # 1. each applies in one transaction, foreign keys on
    after = sqlite3.connect(after_db)
    for path in applied:
        try:
            migrations.apply(after, path)
        except sqlite3.Error as e:
            before.close()
            after.close()
            return [f'{path.name} does not apply to the import (rolled back): {e}']
    after.commit()
    bad = after.execute('PRAGMA foreign_key_check').fetchall()
    if bad:
        failures.append(f'foreign_key_check: {len(bad)} violation(s), e.g. {bad[:3]}')
    integrity = [r[0] for r in after.execute('PRAGMA integrity_check')]
    if integrity != ['ok']:
        failures.append(f'integrity_check: {integrity[:3]}')
    print(f'{names} applied, each in one transaction: {after.total_changes} row changes; '
          f'foreign_key_check {"empty" if not bad else "NOT EMPTY"}; integrity_check {", ".join(integrity[:1])}')

    # 2. every row that was there is still there, unchanged
    kept = 0
    for t in tables(before):
        cols = columns(before, t)
        if t not in tables(after):
            failures.append(f'table {t} is gone')
        elif rows(before, t, cols) != rows(after, t, cols):
            failures.append(f'table {t}: rows differ after the migrations')
        else:
            kept += len(rows(before, t, cols))
    print(f'rows unchanged in the columns they had: {kept}')

    # 3. the export is byte-identical
    files_before, files_after = export.export(before_db), export.export(after_db)
    write_files(files_before, work / 'before')
    write_files(files_after, work / 'after')
    differing = sorted(rel for rel in set(files_before) | set(files_after)
                       if files_before.get(rel) != files_after.get(rel))
    if not files_before:
        failures.append('the import exported no files: nothing was compared')
    for rel in differing:
        failures.append(f'export differs: {rel}')
    print(f'export before and after: {len(files_before) - len([r for r in differing if r in files_before])} of '
          f'{len(files_before)} files byte-identical')

    # 4. the provenance gate over the files and the database after
    if MANIFEST.is_file():
        shutil.copyfile(MANIFEST, work / 'after' / 'manifest.json')
    gate = subprocess.run([sys.executable, str(REPO / 'tools' / 'check_provenance.py'), str(work / 'after'),
                           '--db', str(after_db)], capture_output=True, text=True)
    print((gate.stdout.strip().splitlines() or ['provenance gate: no output'])[-1])
    if gate.returncode != 0:
        failures += [line[5:] for line in gate.stdout.splitlines() if line.startswith('FAIL ')] or ['provenance gate failed']

    # 5. the migrated copy is the database CI builds from every migration
    if fresh:
        built = sqlite3.connect(fresh)
        if schema(after) != schema(built):
            failures.append(f'schema differs from {fresh}')
        for t in tables(after):
            if t in tables(built) and rows(after, t, columns(after, t)) != rows(built, t, columns(after, t)):
                failures.append(f'table {t}: the migrated rows differ from {fresh}')
        built.close()
        if json.dumps(country_list(after_db)) != json.dumps(country_list(fresh)):
            failures.append(f'the /elections country list differs from the one {fresh} gives')
        print(f'the migrated copy against {fresh}: same schema, rows and country list'
              if not failures else f'the migrated copy against {fresh}: see the failures')
    before.close()
    after.close()
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--data', required=True, help='the atlas data directory (work/election-atlas/data)')
    ap.add_argument('--work', required=True, help='scratch directory for the two databases and exports (replaced)')
    ap.add_argument('--inputs', default=str(ingest.INPUTS), help='the import overlay (default countries/IN/inputs)')
    ap.add_argument('--registry', default=str(ingest.LS_SOURCES))
    ap.add_argument('--fresh', help='a local D1 built from every migration and the import, to compare with')
    args = ap.parse_args(argv)
    registry = ingest.load_json(args.registry) if Path(args.registry).exists() else {}
    failures = prove(args.data, args.work, args.inputs, registry, args.fresh)
    for f in failures:
        print('FAIL', f)
    print(f'migration proof: {len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
