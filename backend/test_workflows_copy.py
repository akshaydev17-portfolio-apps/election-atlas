#!/usr/bin/env python3
"""A pre-prod deploy copies the live database only when it has to, and never past the guard on rows written.

    python3 -m unittest discover -s backend -p 'test_*.py'      (needs requirements.txt: PyYAML)

The deploy job's own steps are run here as a runner runs them (`bash -e`), in a copy of the
files of a commit, with the real backend/d1/preprod_copy.py, rows_guard.py and ingest.py over a
real excerpt of published data, and with stand-ins for what is not this repository's: wrangler
(local SQLite files, backend/test_workflows.py), curl (an answer written here, in the shape
Cloudflare documents for its analytics) and gh (a list of issues written here). The tool's two actions are stood in for by what their source
says they do at the version the workflows pin: `seed` replaces the pre-prod database with the
live one, and `migrate` does that first whenever a migration of the commit is not applied.

Shown here: each reason for a copy, and that without one no copy and no write is made; that a
database a deploy did not copy equals, row for row, one copied, migrated and imported afresh;
that the guard stops a run before anything is written and lets every other run through; what
the alert writes. Not shown here: anything D1, wrangler, Cloudflare's analytics or GitHub does.
docs/adr/0008-the-pre-prod-database-is-copied-only-when-needed-and-a-guard-on-rows-written.md
lists what only a real run shows.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_workflows as wf  # noqa: E402
import worker_config  # noqa: E402
sys.path.insert(0, str(HERE / 'd1'))
import export as d1_export  # noqa: E402
import migrations as d1_migrations  # noqa: E402
import preprod_copy  # noqa: E402
import rows_guard  # noqa: E402

REPO = wf.REPO
LIVE, TWIN = wf.LIVE_DATABASE, wf.TWIN
RECORD_TABLE = preprod_copy.RECORD
A_TOKEN, AN_ACCOUNT = 'the-deploy-token', '0123456789abcdef0123456789abcdef'
ENDPOINT = 'https://api.cloudflare.com/client/v4/graphql'
THRESHOLD = rows_guard.MONTHLY_ROWS_WRITTEN_THRESHOLD
SAID = 'copy of the live database into the pre-prod database: '


def analytics(*written):
    """Cloudflare's answer for an account whose D1 databases wrote `written` rows, a day each."""
    days = [{'sum': {'rowsRead': 1000 + n, 'rowsWritten': n}, 'dimensions': {'date': f'2026-12-{day + 1:02d}'}}
            for day, n in enumerate(written)]
    return json.dumps({'data': {'viewer': {'accounts': [{'d1AnalyticsAdaptiveGroups': days}]}}, 'errors': None})


def curl_stand_in(path):
    """A stand-in for curl: appends its arguments to $STUB_D1/curl.jsonl and writes $STUB_ANALYTICS
    to the file `--output` names, or fails as curl does with nothing written when STUB_CURL_FAILS."""
    path.write_text(r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
with (Path(os.environ['STUB_D1']) / 'curl.jsonl').open('a') as calls:
    calls.write(json.dumps(args) + '\n')
if os.environ.get('STUB_CURL_FAILS'):
    print('curl: (28) Operation timed out', file=sys.stderr)
    sys.exit(28)
Path(args[args.index('--output') + 1]).write_text(os.environ['STUB_ANALYTICS'])
""", encoding='utf-8')
    path.chmod(0o755)


def gh_stand_in(path):
    """A stand-in for gh: appends its arguments to $STUB_GH/calls.jsonl. A request for the issues
    answers $STUB_ISSUES through the real jq, as gh's --jq does; a POST answers issue 41."""
    path.write_text(r"""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
with (Path(os.environ['STUB_GH']) / 'calls.jsonl').open('a') as calls:
    calls.write(json.dumps(args) + '\n')
assert args[0] == 'api', args
answer = '{"number": 41}' if '--method' in args else os.environ['STUB_ISSUES']
if '--silent' in args:
    sys.exit(0)
if '--jq' in args:
    done = subprocess.run(['jq', '-r', args[args.index('--jq') + 1]], input=answer, capture_output=True, text=True)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    sys.exit(done.returncode)
print(answer)
""", encoding='utf-8')
    path.chmod(0o755)


class PreProd(unittest.TestCase):
    """A commit's files, the two databases, and a pre-prod deploy made of the job's real steps."""

    PAIR, LOK_SABHA = wf.TheImport.PAIR, wf.TheImport.LOK_SABHA
    lists = wf.TheImport.lists
    ingest = wf.TheImport.ingest
    rows = staticmethod(wf.TheImport.rows)
    FILES = ('backend/d1/ingest.py', 'backend/d1/preprod_copy.py', 'backend/d1/rows_guard.py', 'backend/d1/rows_read.py', 'backend/worker_config.py',
             'backend/wrangler.jsonc', 'backend/atlas-source.json', 'backend/migrations', 'harvest', 'countries/IN/sources.json',
             'preprod/contact-columns.json', '.github/workflows/deploy.yml')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / 'checkout'
        for rel in self.FILES:
            target = self.checkout / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if (REPO / rel).is_dir():
                shutil.copytree(REPO / rel, target, ignore=shutil.ignore_patterns('__pycache__'))
            else:
                shutil.copy(REPO / rel, target)
        self.data = self.checkout / 'atlas-source' / 'work' / 'election-atlas' / 'data'
        self.state = self.root / 'd1'
        self.state.mkdir()
        (self.root / 'bin').mkdir()
        wf.wrangler_stand_in(self.root / 'bin' / 'npx')
        curl_stand_in(self.root / 'bin' / 'curl')
        self.settings = wf.workflow('deploy.yml')['env']
        self.runs = 0
        self.copies = 0

    # ---- the two databases ----

    def path(self, name):
        return self.state / f'{name}.sqlite'

    def migration_files(self):
        return sorted((self.checkout / 'backend' / 'migrations').glob('*.sql'))

    def build(self, name, **holding):
        """A database with the commit's migrations applied as wrangler records them, holding the
        documents `holding` selects (none: only the schema)."""
        con = sqlite3.connect(self.path(name))
        d1_migrations.apply_all(con, self.migration_files())
        con.execute('CREATE TABLE d1_migrations(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, applied_at TEXT NOT NULL)')
        con.executemany("INSERT INTO d1_migrations (name, applied_at) VALUES (?, '2026-12-01 00:00:00')", [(p.name,) for p in self.migration_files()])
        con.commit()
        if holding:
            data = self.lists(into=self.root / f'held-by-{name}', **holding)
            done = self.ingest(data, self.root / f'{name}.sql')
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            d1_migrations.load(con, self.root / f'{name}.sql')
        con.close()
        return self.path(name)

    def sql(self, name, statement):
        con = sqlite3.connect(self.path(name))
        found = con.execute(statement).fetchall()
        con.commit()
        con.close()
        return found

    def record(self):
        """The record the pre-prod database holds, {} when it has none."""
        try:
            return dict(self.sql(TWIN, f'SELECT key, value FROM {RECORD_TABLE}'))
        except sqlite3.OperationalError:
            return {}

    def held(self, name=TWIN):
        """Every row of a database but the record, which only the pre-prod one has."""
        return {table: rows for table, rows in self.rows(self.path(name)).items() if table != RECORD_TABLE}

    # ---- the tool's two actions, as its source at the pinned version says they behave ----

    def seed(self):
        """`seed`: every table of the pre-prod database dropped, then a copy of the live one's."""
        shutil.copy(self.path(LIVE), self.path(TWIN))
        self.copies += 1

    def migrate(self, name=TWIN):
        """`migrate`: the migration files the database has not applied; for pre-prod, when there is
        one, a copy of the live database first; then they are applied."""
        def pending():
            try:
                applied = {row[0] for row in self.sql(name, 'SELECT name FROM d1_migrations')}
            except sqlite3.OperationalError:
                applied = set()
            return [p for p in self.migration_files() if p.name not in applied]
        if not pending():
            return
        if name == TWIN:
            self.seed()
        con = sqlite3.connect(self.path(name))
        for file in pending():
            d1_migrations.apply(con, file)
            con.execute("INSERT INTO d1_migrations (name, applied_at) VALUES (?, '2026-12-02 00:00:00')", (file.name,))
            con.commit()
        con.close()

    # ---- the job's steps ----

    def step(self, name, temp, **env):
        """Runs one step of the deploy job for pre-prod; returns (the run, its outputs, wrangler's calls)."""
        job, step = wf.named('deploy.yml', name)
        (self.state / 'calls.jsonl').write_text('')
        output = temp / f'output-{len(list(temp.glob("output-*")))}'
        output.touch()
        base = {'PATH': f"{self.root / 'bin'}:{os.environ['PATH']}", 'WRANGLER': self.settings['WRANGLER'],
                'D1_DATABASE': TWIN, 'WRANGLER_ENV': '--env preprod', 'ENVIRONMENT': 'preprod', 'RUNNER_TEMP': str(temp),
                'STUB_D1': str(self.state), 'GITHUB_OUTPUT': str(output), 'SHA': wf.A_SHA,
                'CLOUDFLARE_API_TOKEN': A_TOKEN, 'CLOUDFLARE_ACCOUNT_ID': AN_ACCOUNT, 'STUB_ANALYTICS': analytics(120_532, 0, 45_307)}
        done = wf.run_step(job, step, {**base, **env}, self.checkout / step['working-directory'])
        outputs = dict(line.split('=', 1) for line in output.read_text().splitlines())
        calls = [json.loads(line) for line in (self.state / 'calls.jsonl').read_text().splitlines()]
        return done, outputs, calls

    def runner_temp(self):
        self.runs += 1
        temp = self.root / f'runner-temp-{self.runs}'
        temp.mkdir()
        return temp

    def deploy(self, asked=False, tool_copies=True, between=None, **env):
        """One pre-prod deploy: the decision, the guard, the copy when the decision says so, the
        migrations, the import and the record, each run only if the one before it passed, as in
        the job. Returns what happened. `between` is called after the decision and the guard.
        `tool_copies=False` is a `migrate` that copies nothing, which the tool's is not."""
        temp, self.copies = self.runner_temp(), 0
        run = {'failed': None, 'written': [], 'said': {}}

        def ran(name, **more):
            done, outputs, calls = self.step(name, temp, **env, **more)
            run['said'][name] = done.stdout + done.stderr
            run['written'] += [(name, words) for words in calls if '--file' in words]
            if done.returncode:
                run['failed'] = name
            return done, outputs
        decided, outputs = ran(wf.DECIDE, COPY_ASKED='true' if asked else 'false')
        run.update(decision=decided.stdout.strip(), copy=outputs.get('copy'), reason=outputs.get('reason'), outputs=outputs)
        if not run['failed']:
            ran(wf.GUARD)
        if not run['failed']:
            if between:
                between()
            self.assertEqual(wf.named('deploy.yml', wf.SEED)[1]['if'], wf.WHEN_A_COPY_IS_NEEDED)
            if outputs['copy'] == 'yes':
                self.seed()
            if tool_copies:
                self.migrate()
            run['imported'] = ran(wf.IMPORT)[1].get('imported')
        if not run['failed']:
            ran(wf.RECORD, COPY=outputs['copy'])
        run['copies'] = self.copies
        if (temp / 'atlas-copy' / 'planned-rows').exists():
            run['planned'] = int((temp / 'atlas-copy' / 'planned-rows').read_text())
        return run

    def green(self, **more):
        run = self.deploy(**more)
        self.assertIsNone(run['failed'], run['said'])
        return run

    def a_green_deploy(self):
        """The live database with the Chhattisgarh pair, a commit that lists the same, an empty
        pre-prod database, and a first deploy of the commit, which copies."""
        for name in (LIVE, TWIN):
            self.path(name).unlink(missing_ok=True)
        self.build(LIVE, lok_sabha=False)
        self.lists(lok_sabha=False)
        sqlite3.connect(self.path(TWIN)).close()
        first = self.green()
        self.assertEqual((first['copy'], first['reason'], first['copies']), ('yes', 'empty', 1))
        return first

    def repin(self, lok_sabha=True):
        """A merge that moves the data pin to a commit that also lists the Lok Sabha file."""
        pin = self.checkout / 'backend' / 'atlas-source.json'
        source = json.loads(pin.read_text())
        source['commit'] = 'f' * 40 if source['commit'] != 'f' * 40 else 'e' * 40
        pin.write_text(json.dumps(source))
        self.lists(lok_sabha=lok_sabha)

    def rebuilt(self):
        """What the pre-prod database would hold had this commit's deploy copied the live database,
        applied the migrations and imported: the same steps, on a copy set aside."""
        kept = self.root / 'kept.sqlite'
        shutil.copy(self.path(TWIN), kept)
        try:
            self.seed()
            self.migrate()
            done, _, _ = self.step(wf.IMPORT, self.runner_temp())
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return self.held()
        finally:
            shutil.copy(kept, self.path(TWIN))

    def assertNothingWritten(self, run):
        self.assertEqual(run['written'], [], 'a command that writes a database was run')
        self.assertEqual(run['copies'], 0, 'the live database was copied')

    def assertNoFigure(self, text):
        """Nothing counted or measured is printed: D1's own name is the only digit."""
        self.assertNotRegex(text.replace(A_TOKEN, ''), r'(?<![Dd])\d', 'a figure in what the step printed')


class TheCopyIsMadeOnlyWhenItIsNeeded(PreProd):
    """The decision step's one line and what the job then does, for a pre-prod database in each
    state it can be in. The reasons are the ones the step prints."""

    def test_an_empty_database_is_copied_and_the_next_deploy_of_the_same_data_copies_nothing_and_writes_nothing(self):
        first = self.a_green_deploy()
        self.assertEqual(first['decision'], SAID + 'needed, because the pre-prod database is empty')
        self.assertEqual([name for name, _ in first['written']], [wf.RECORD], 'the copy brought every document; the one write of a file is the record')
        record = self.record()
        self.assertEqual(sorted(record), sorted(preprod_copy.KEYS))
        self.assertEqual(record['commit'], wf.A_SHA)
        held = self.held()
        for _ in range(3):
            again = self.green()
            self.assertEqual(again['decision'], SAID + 'not needed: it holds what a green deploy of this data pin left, '
                             'and the live database has not changed since')
            self.assertEqual((again['copy'], again['reason'], again['planned']), ('no', 'same', 0))
            self.assertNothingWritten(again)
            self.assertEqual(self.held(), held)
            self.assertEqual(self.record(), record, 'the record is not rewritten: it names the deploy that built the database')
            self.assertIn('record of what the pre-prod database holds: unchanged', again['said'][wf.RECORD])

    def test_a_database_a_deploy_did_not_copy_is_what_a_copy_the_migrations_and_the_import_would_give(self):
        """Why skipping the copy proves no less: the database the export, the comparison and the
        build then read equals, row for row, the one this deploy would have made."""
        self.a_green_deploy()
        skipped = self.green()
        self.assertEqual(skipped['copy'], 'no')
        self.assertEqual(self.held(), self.rebuilt())
        files = d1_export.export(self.path(TWIN))
        self.assertEqual(sorted(files), sorted(self.PAIR))
        self.assertEqual(set(d1_export.compare(files, self.data).values()), {'bytes'}, 'the comparison the deploy runs next, record and all')

    def test_a_database_with_tables_and_no_record_is_copied(self):
        self.build(LIVE, lok_sabha=False)
        self.lists(lok_sabha=False)
        shutil.copy(self.path(LIVE), self.path(TWIN))    # as every deploy left it before there was a record
        run = self.green()
        self.assertEqual(run['decision'], SAID + 'needed, because the pre-prod database carries no record of a green deploy, '
                         'so it is not in the state one left it')
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'no-record', 1))
        self.assertEqual(self.green()['copy'], 'no')

    def test_a_record_someone_removed_or_emptied_is_no_record(self):
        for statement in (f'DROP TABLE {RECORD_TABLE}', f"DELETE FROM {RECORD_TABLE} WHERE key = 'live_state'", f'DELETE FROM {RECORD_TABLE}'):
            with self.subTest(statement):
                self.a_green_deploy()
                self.sql(TWIN, statement)
                run = self.green()
                self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'no-record', 1))

    def test_a_deploy_that_copied_and_then_failed_leaves_no_record_so_the_next_one_copies(self):
        self.a_green_deploy()
        self.assertEqual(self.green()['copy'], 'no')
        # a new pin: the deploy copies, and then a later step of the job fails, so the record step never runs
        self.repin()
        temp = self.runner_temp()
        done, outputs, _ = self.step(wf.DECIDE, temp)
        self.assertEqual(outputs['copy'], 'yes', done.stdout)
        self.seed()
        self.assertEqual(self.record(), {}, 'the copy dropped the record with every other table')
        run = self.green()
        self.assertEqual((run['copy'], run['reason']), ('yes', 'no-record'))

    def test_a_new_data_pin_is_copied_and_imported_once_and_pre_prod_then_stays_ahead_of_live_without_a_copy(self):
        self.a_green_deploy()
        self.repin()
        bump = self.green()
        self.assertEqual(bump['decision'], SAID + "needed, because this commit's data pin differs from the one the pre-prod database was built from")
        self.assertEqual((bump['copy'], bump['reason'], bump['copies']), ('yes', 'data-pin', 1))
        self.assertEqual([name for name, _ in bump['written']], [wf.IMPORT, wf.RECORD])
        ahead = self.held()
        self.assertEqual(len(ahead['document']), 3)
        self.assertEqual(len(self.held(LIVE)['document']), 2, 'the live database gets the document in the release, not before')
        # every later merge of code alone: pre-prod is ahead of live by the unreleased bump, which is intended, and nothing is copied
        for _ in range(2):
            later = self.green()
            self.assertEqual((later['copy'], later['reason']), ('no', 'same'))
            self.assertNothingWritten(later)
            self.assertEqual(self.held(), ahead)
        self.assertEqual(self.held(), self.rebuilt(), 'ahead by exactly what a copy and the import of this commit would add')

    def test_a_file_laid_over_the_pinned_data_is_part_of_the_data_pin(self):
        self.a_green_deploy()
        overlay = self.checkout / 'countries' / 'IN' / 'inputs' / 'results' / 'ls'
        overlay.mkdir(parents=True)
        self.lists()
        shutil.copy(self.data / self.LOK_SABHA, overlay / '1980.json')
        (self.data / self.LOK_SABHA).unlink()
        run = self.green()
        self.assertEqual((run['copy'], run['reason']), ('yes', 'data-pin'))
        self.assertEqual(len(self.held()['document']), 3)

    def release(self):
        """A release of the commit: its migrations and its missing documents, into the live database.
        Returns what the import step says it did."""
        self.migrate(LIVE)
        done, outputs, _ = self.step(wf.IMPORT, self.runner_temp(), D1_DATABASE=LIVE, WRANGLER_ENV='', ENVIRONMENT='production')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return outputs['imported']

    def test_a_release_that_wrote_the_live_database_makes_the_next_deploy_copy_and_one_that_wrote_nothing_does_not(self):
        self.a_green_deploy()
        self.release()                    # code alone: nothing to migrate or import
        self.assertEqual(self.green()['copy'], 'no', 'the live database is as it was copied')
        self.repin()
        self.assertEqual(self.green()['reason'], 'data-pin')
        self.release()                    # the bump reaches the live database
        self.assertEqual(len(self.held(LIVE)['document']), 3)
        after = self.green()
        self.assertEqual(after['decision'], SAID + 'needed, because the live database has changed since the pre-prod database was copied from it')
        self.assertEqual((after['copy'], after['reason'], after['copies']), ('yes', 'live-changed', 1))
        self.assertEqual([name for name, _ in after['written']], [wf.RECORD], 'the copy now brings the documents: nothing to import')
        self.assertEqual(self.green()['copy'], 'no')
        self.assertEqual(self.held(), self.held(LIVE), 'with nothing unreleased, pre-prod is the live database')

    def test_a_database_changed_outside_a_deploy_is_copied_again(self):
        changes = {
            'a document gone': f"DELETE FROM document WHERE path = '{self.PAIR[0]}'",
            'a table added': 'CREATE TABLE left_by_hand (id INTEGER PRIMARY KEY)',
            'an index added': 'CREATE INDEX left_by_hand ON document (family)',
            'a migration recorded': "INSERT INTO d1_migrations (name, applied_at) VALUES ('0099_by_hand.sql', '2026-12-03')",
        }
        for what, statement in changes.items():
            with self.subTest(what):
                self.a_green_deploy()
                self.sql(TWIN, statement)
                run = self.green()
                self.assertEqual(run['decision'], SAID + 'needed, because the pre-prod database is not in the state the last green deploy left it')
                self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'twin-changed', 1))
                self.assertEqual(self.held(), self.held(LIVE))

    def test_a_person_can_ask_for_the_copy(self):
        self.a_green_deploy()
        self.assertEqual(wf.named('deploy.yml', wf.DECIDE)[1]['env'], {'COPY_ASKED': '${{ inputs.copy_live }}'})
        run = self.green(asked=True)
        self.assertEqual(run['decision'], SAID + 'needed, because this run was started by hand with copy_live')
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'asked', 1))
        self.assertEqual(self.green()['copy'], 'no')
        # a called run has no copy_live input, so GitHub hands the step an empty value
        temp = self.runner_temp()
        _, outputs, _ = self.step(wf.DECIDE, temp, COPY_ASKED='')
        self.assertEqual(outputs['copy'], 'no')

    def test_a_change_to_what_builds_the_database_is_a_reason(self):
        # preprod/contact-columns.json: the columns whose email addresses the tool's copy replaces. A
        # change to it alone reaches the pre-prod database only through a copy.
        for rel in ('.github/workflows/deploy.yml', 'backend/d1/ingest.py', 'backend/d1/preprod_copy.py', 'harvest/validate.py',
                    'countries/IN/sources.json', 'preprod/contact-columns.json'):
            with self.subTest(rel):
                self.a_green_deploy()
                file = self.checkout / rel
                file.write_text(file.read_text() + '\n')
                run = self.green()
                self.assertEqual(run['decision'], SAID + 'needed, because the steps that build the pre-prod database have changed since '
                                 'it was built (the deploy workflow, the import, this decision, or a file of preprod/ that the '
                                 'tool\'s copy reads)')
                self.assertEqual((run['copy'], run['reason']), ('yes', 'recipe'))
                shutil.copy(REPO / rel, file)

    def test_a_change_to_a_file_that_builds_nothing_is_not(self):
        self.a_green_deploy()
        for rel in ('backend/src/index.js', 'frontend/app/page.tsx', 'README.md', 'backend/smoke.py', '.github/workflows/ci.yml'):
            (self.checkout / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.checkout / rel).write_text('a merge of code alone\n')
        run = self.green()
        self.assertEqual(run['copy'], 'no')
        self.assertNothingWritten(run)

    def test_a_document_imported_without_a_copy_fails_the_job(self):
        """The record matches in every part and the database still lacks a listed document, which a
        checkout at a pinned commit cannot bring about: here the data directory grows and the pin
        stays. The import writes the document, and the record step then fails the job."""
        self.a_green_deploy()
        self.lists()
        run = self.deploy()
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('no', 'same', 0))
        self.assertEqual([name for name, _ in run['written']], [wf.IMPORT])
        self.assertEqual(run['failed'], wf.RECORD)
        self.assertIn('no longer what its record says (twin_state)', run['said'][wf.RECORD])

    def reported(self, run, **env):
        """What the end-of-job report says of the copy and the import of `run`."""
        (self.checkout / 'd1-gate.json').write_text(json.dumps([{'results': [], 'success': True, 'meta': {'rows_read': 5}}]))
        done, _, _ = self.step(wf.REPORT, self.runner_temp(), COPY=run['copy'] or '', IMPORTED=run['imported'], **env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return [line.strip() for line in done.stdout.splitlines() if 'this deploy copied' in line or 'this deploy imported' in line]

    def test_the_report_at_the_end_says_whether_the_deploy_copied_and_whether_it_imported(self):
        def said(copied, imported):
            return [f'this deploy copied the live database into the pre-prod database: {copied}', f'this deploy imported documents: {imported}']
        self.assertEqual(self.reported(self.a_green_deploy()), said('yes', 'no'))
        self.assertEqual(self.reported(self.green()), said('no', 'no'))
        self.repin()
        self.assertEqual(self.reported(self.green()), said('yes', 'yes'))
        self.add_migration()
        by_the_tool = self.green()
        self.assertEqual(by_the_tool['copy'], 'migrate')
        self.assertEqual(self.reported(by_the_tool), said('yes', 'yes'))
        for imported in ('yes', 'no'):        # a release: the decision step does not run, so it has no output
            released = {'copy': None, 'imported': self.release()}
            self.assertEqual(released['imported'], imported)
            self.assertEqual(self.reported(released, D1_DATABASE=LIVE, WRANGLER_ENV='', ENVIRONMENT='production'), said('no', imported))

    # ---- migrations ----

    def add_migration(self, name='0004_a_new_table.sql'):
        (self.checkout / 'backend' / 'migrations' / name).write_text('CREATE TABLE added_by_0004 (id INTEGER PRIMARY KEY);\n')

    def test_a_pending_migration_is_left_to_the_tools_own_copy_which_is_made_once(self):
        self.a_green_deploy()
        self.add_migration()
        run = self.green()
        self.assertEqual(run['decision'], SAID + 'left to the migrations step, because a migration of this commit is pending on the '
                         'pre-prod database and the tool copies the live database itself before it applies one')
        self.assertEqual((run['copy'], run['reason']), ('migrate', 'migration-pending'))
        self.assertEqual(run['copies'], 1, 'one copy, the tool\'s: the copy step in front of it did not run')
        self.assertIn('added_by_0004', self.held())
        self.assertNotIn('added_by_0004', self.held(LIVE), 'the live database gets the migration in the release')
        self.assertEqual([name for name, _ in run['written']], [wf.RECORD])
        # ahead of live by an unreleased migration, and no copy for the merges that follow
        later = self.green()
        self.assertEqual(later['copy'], 'no')
        self.assertNothingWritten(later)
        self.assertEqual(self.held(), self.rebuilt())

    def test_a_pending_migration_wins_over_every_other_reason_because_the_tools_copy_answers_them_all(self):
        self.a_green_deploy()
        self.add_migration()
        self.repin()
        self.sql(TWIN, 'CREATE TABLE left_by_hand (id INTEGER PRIMARY KEY)')
        run = self.green(asked=True)
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('migrate', 'migration-pending', 1))
        self.assertNotIn('left_by_hand', self.held())
        self.assertEqual(len(self.held()['document']), 3)
        self.assertEqual(self.held(), self.rebuilt())

    def test_migrate_making_no_copy_when_one_was_left_to_it_fails_the_job(self):
        self.a_green_deploy()
        self.add_migration()
        before = self.record()
        run = self.deploy(tool_copies=False)
        self.assertEqual(run['failed'], wf.RECORD)
        self.assertIn('::error title=Pre-prod database::the migrations step made no copy of the live database although a migration of this '
                      'commit was pending', run['said'][wf.RECORD])
        self.assertEqual(run['written'], [])
        self.assertEqual(self.record(), before)

    def test_migrations_that_are_no_longer_the_ones_the_database_was_built_with_are_a_reason(self):
        self.a_green_deploy()
        self.add_migration()
        self.assertEqual(self.green()['copy'], 'migrate')
        # the unreleased migration is taken back: no file is pending, and the database still has its table
        (self.checkout / 'backend' / 'migrations' / '0004_a_new_table.sql').unlink()
        run = self.green()
        self.assertEqual(run['decision'], SAID + "needed, because this commit's migrations are not the ones the pre-prod database was built with")
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'migrations', 1))
        self.assertNotIn('added_by_0004', self.held())

    def test_a_copy_onto_which_a_migration_is_then_pending_is_planned_as_two(self):
        """The tool copies again when a migration is pending on the copy just made. The guard is told
        of both copies before the first."""
        self.build(LIVE, lok_sabha=False)
        self.lists(lok_sabha=False)
        shutil.copy(self.path(LIVE), self.path(TWIN))
        self.add_migration()
        run = self.green()
        self.assertEqual((run['copy'], run['reason'], run['copies']), ('yes', 'no-record', 2))
        whole = self.estimate()
        self.assertEqual(run['planned'], 2 * whole)
        self.assertEqual(self.green()['planned'], 0)

    def estimate(self):
        """What ingest.py estimates for everything the commit lists."""
        done = self.ingest(self.data, self.root / 'whole.sql')
        self.assertEqual(done.returncode, 0, done.stderr)
        return int(re.search(r'^estimated rows written \(.*\): (\d+)$', done.stdout, re.M).group(1))

    def test_the_rows_a_copying_run_plans_are_ingests_estimate_for_all_the_commit_lists(self):
        first = self.a_green_deploy()
        self.assertGreater(self.estimate(), 0)
        self.assertEqual(first['planned'], self.estimate(), 'one copy: what the copy and the import after it write together')
        self.repin()
        self.assertEqual(self.green()['planned'], self.estimate())

    # ---- what the step reads, prints and refuses ----

    def test_it_asks_only_selects_writes_nothing_and_prints_one_line_with_no_figure(self):
        self.a_green_deploy()
        for change in (None, self.repin):
            if change:
                change()
            held, record = self.held(), self.record()
            temp = self.runner_temp()
            later_steps_env = temp / 'github-env'
            later_steps_env.touch()
            done, outputs, calls = self.step(wf.DECIDE, temp, GITHUB_ENV=str(later_steps_env))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(len(done.stdout.splitlines()), 1)
            self.assertEqual(done.stderr, '')
            self.assertNoFigure(done.stdout)
            self.assertEqual(sorted(outputs), ['copy', 'reason'])
            self.assertEqual(later_steps_env.read_text(), '', 'the live database\'s name does not outlive the step')
            self.assertEqual([words[:2] for words in calls], [['d1', 'execute']] * 3)
            self.assertEqual([words[2] for words in calls], [TWIN, TWIN, LIVE], 'the pre-prod database twice, the live one once')
            for words in calls:
                self.assertNotIn('--file', words)
                statement = words[words.index('--command') + 1]
                self.assertRegex(statement, r'^SELECT\b')
                self.assertIsNone(wf.WRITING_SQL.search(statement))
                self.assertEqual('--env' in words, words[2] == TWIN, 'the live database is asked under the config\'s top level')
            self.assertEqual((self.held(), self.record()), (held, record))
            self.assertEqual(self.held(LIVE), self.rows(self.path(LIVE)))

    def test_the_questions_in_the_workflow_are_the_scripts(self):
        asked = {name: [args[args.index('--command') + 1] for subcommand, args in wf.d1_of(wf.named('deploy.yml', name)[1])
                        if subcommand == 'execute' and '--command' in args] for name in (wf.DECIDE, wf.RECORD)}
        self.assertEqual(asked[wf.DECIDE], [preprod_copy.SQL_TABLES, preprod_copy.SQL_STATE_AND_RECORD, preprod_copy.SQL_STATE])
        self.assertEqual(asked[wf.RECORD], [preprod_copy.SQL_TABLES, preprod_copy.SQL_STATE_AND_RECORD, preprod_copy.SQL_STATE])
        for statement in (preprod_copy.SQL_TABLES, preprod_copy.SQL_STATE, preprod_copy.SQL_STATE_AND_RECORD):
            self.assertLessEqual(statement.count('UNION ALL') + 1, 5, 'D1 refuses a compound SELECT of more than five terms')

    def test_a_question_that_goes_unanswered_stops_the_job_with_nothing_written(self):
        self.a_green_deploy()
        held = self.held()
        unreadable = {'nothing printed': ('', 0), 'an error': ('{"error": {"text": "Authentication error [code: 10000]"}}', 1),
                      'a failed statement': ('[{"results": [], "success": false}]', 0), 'no statement': ('[]', 0),
                      'two statements': ('[{"results": [], "success": true}, {"results": [], "success": true}]', 0),
                      'not JSON': ('Unauthorized', 0), 'a good answer and a failed command': ('[{"results": [], "success": true}]', 1)}
        questions = {'the tables of the pre-prod database': "type = 'table'", 'what the pre-prod database holds': RECORD_TABLE,
                     'what the live database holds': f'{LIVE} --remote'}
        for question, only in questions.items():
            for what, (answer, code) in unreadable.items():
                with self.subTest(question=question, answer=what):
                    run = self.deploy(STUB_ANSWER=answer, STUB_EXIT=str(code), STUB_ONLY=only)
                    self.assertEqual(run['failed'], wf.DECIDE, run['said'])
                    self.assertEqual(run['outputs'], {}, 'no decision: the copy step has nothing to run on')
                    self.assertNothingWritten(run)
                    self.assertEqual(self.held(), held)
                    self.assertRegex(run['said'][wf.DECIDE], r'::error title=(Not deployed|Pre-prod database)::')

    def test_data_the_import_would_refuse_stops_the_job_before_anything_is_written(self):
        self.a_green_deploy()
        self.repin()
        doc = json.loads((self.data / self.LOK_SABHA).read_text(encoding='utf-8'))
        doc['provenance'] = 'synthetic'
        wf.d1_fixture.write(self.data, self.LOK_SABHA, doc)
        run = self.deploy()
        self.assertEqual(run['failed'], wf.DECIDE)
        self.assertNothingWritten(run)
        self.assertIn("::error title=Not deployed::backend/d1/ingest.py refused the commit's data", run['said'][wf.DECIDE])

    # ---- the record ----

    def test_a_database_that_changes_in_a_run_that_made_no_copy_fails_the_job(self):
        self.a_green_deploy()
        run = self.deploy(between=lambda: self.sql(TWIN, 'CREATE TABLE left_by_hand (id INTEGER PRIMARY KEY)'))
        self.assertEqual(run['copy'], 'no')
        self.assertEqual(run['failed'], wf.RECORD)
        self.assertIn('this run made no copy, and the pre-prod database is no longer what its record says (twin_state)', run['said'][wf.RECORD])
        # and the next deploy, which reads the same contradiction at its start, copies
        self.assertEqual(self.green()['reason'], 'twin-changed')

    def test_a_record_that_cannot_be_read_or_written_is_a_warning_and_the_next_deploy_copies(self):
        self.a_green_deploy()
        self.repin()
        # the write fails at the end of a run that copied: no record, and the deploy stands
        temp = self.runner_temp()
        done, outputs, _ = self.step(wf.DECIDE, temp)
        self.assertEqual(outputs['copy'], 'yes', done.stdout)
        self.seed()
        done, _, _ = self.step(wf.RECORD, temp, COPY='yes', STUB_IMPORT_FAILS='1')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('::warning title=Not recorded::wrangler did not write the record', done.stdout)
        self.assertNoFigure(done.stdout)
        self.assertEqual(self.record(), {})
        self.assertEqual(self.green()['reason'], 'no-record')
        # the read fails at the end of a run that copied nothing: the record stays, and stays true
        temp = self.runner_temp()
        _, outputs, _ = self.step(wf.DECIDE, temp)
        self.assertEqual(outputs['copy'], 'no')
        record = self.record()
        for only in ("type = 'table'", RECORD_TABLE):
            for answer, code in (('', '0'), ('{"error": {"text": "Authentication error"}}', '1'), ('[{"results": [], "success": false}]', '0')):
                with self.subTest(question=only, answer=answer):
                    done, _, calls = self.step(wf.RECORD, temp, COPY='no', STUB_ANSWER=answer, STUB_EXIT=code, STUB_ONLY=only)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertIn('::warning title=Not recorded::', done.stdout)
                    self.assertNotIn('::error', done.stdout)
                    self.assertEqual([words for words in calls if '--file' in words], [])
                    self.assertEqual(self.record(), record)
        self.assertEqual(self.green()['copy'], 'no')

    def test_the_record_step_prints_no_figure_and_its_file_writes_only_the_record(self):
        run = self.a_green_deploy()
        self.assertNoFigure(run['said'][wf.RECORD])
        ((_, words),) = run['written']
        self.assertEqual(words[2:5], [TWIN, '--env', 'preprod'])
        statements = [line for line in Path(words[words.index('--file') + 1]).read_text().splitlines() if not line.startswith('  (')]
        self.assertEqual(statements, [
            f'CREATE TABLE IF NOT EXISTS {RECORD_TABLE} (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;',
            f'DELETE FROM {RECORD_TABLE};', f'INSERT INTO {RECORD_TABLE} (key, value) VALUES'])
        self.assertNotIn(RECORD_TABLE, self.rows(self.path(LIVE)), 'the live database never has the record')


class WhatTheDecisionRestsOn(unittest.TestCase):
    """What backend/d1/preprod_copy.py takes for granted about the commit and the tool."""

    def test_the_recipe_names_every_file_of_this_repository_the_import_loads(self):
        """backend/d1/ingest.py and what it loads decide what an import writes, as ingest_national.py and
        national_store.py do for a national record: a change to any of them must be a reason to copy.
        The import is run, the national two are loaded, and Python is asked which files were loaded."""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'data'
            wf.d1_fixture.fixture(data)
            script = ('import json, sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + "/.."]; import ingest, ingest_national, national_store; '
                      'ingest.main(["--data", sys.argv[2], "--day", "all", "--out", sys.argv[3], "--inputs", sys.argv[4]]); '
                      'print(json.dumps([m.__file__ for m in list(sys.modules.values()) if getattr(m, "__file__", None)]))')
            done = subprocess.run([sys.executable, '-c', script, str(REPO / 'backend' / 'd1'), str(data), str(Path(tmp) / 'all.sql'),
                                   str(Path(tmp) / 'no-inputs')],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
        files = [Path(file).resolve() for file in json.loads(done.stdout.splitlines()[-1])]
        loaded = {file.relative_to(REPO).as_posix() for file in files if file.is_relative_to(REPO)}
        not_the_imports = {'.github/workflows/deploy.yml', 'backend/d1/preprod_copy.py', 'preprod/contact-columns.json',
                           'preprod/after-seed.sql'}
        self.assertEqual(loaded, set(preprod_copy.RECIPE) - not_the_imports, 'the files the import loads and the recipe differ')
        for rel in preprod_copy.RECIPE:
            if rel != 'preprod/after-seed.sql':
                self.assertTrue((REPO / rel).is_file(), rel)
        self.assertFalse((REPO / 'preprod' / 'after-seed.sql').exists(), 'the tool runs this file after a copy; none today')

    def test_the_migrations_are_where_and_under_the_table_the_tool_and_the_decision_both_expect(self):
        """The decision calls a migration pending as the tool does: a .sql file of the config's
        migrations_dir whose name is not in the migrations table, wrangler's default one."""
        config = json.loads(worker_config.strip_jsonc((REPO / 'backend' / 'wrangler.jsonc').read_text(encoding='utf-8')))
        for entry in config['d1_databases'] + config['env']['preprod']['d1_databases']:
            self.assertEqual(entry['migrations_dir'], 'migrations')
            self.assertNotIn('migrations_table', entry, 'wrangler\'s default, d1_migrations')
        self.assertEqual(preprod_copy.MIGRATIONS, REPO / 'backend' / 'migrations')
        self.assertIn('d1_migrations', preprod_copy.NEEDED)
        self.assertEqual(preprod_copy.migration_files(), [p.name for p in d1_migrations.files()])


class TheGuardOnRowsWritten(PreProd):
    """The step that asks Cloudflare's analytics, with a stand-in for curl, and what the job does on its answer."""

    def guard(self, environment='preprod', planned=None, **env):
        temp = self.runner_temp()
        if planned is not None:
            (temp / 'atlas-copy').mkdir()
            (temp / 'atlas-copy' / 'planned-rows').write_text(f'{planned}\n')
        (self.state / 'curl.jsonl').write_text('')
        done, outputs, _ = self.step(wf.GUARD, temp, ENVIRONMENT=environment, **env)
        self.temp = temp
        return done, outputs

    def test_under_the_threshold_it_says_yes_and_no_figure(self):
        for environment, planned in (('preprod', 165_000), ('preprod', 0), ('production', None)):
            with self.subTest(environment=environment, planned=planned):
                done, outputs = self.guard(environment, planned, STUB_ANALYTICS=analytics(1_085_000, 120_532, 45_307))
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(done.stdout.splitlines(), ['under the monthly threshold: yes (MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)'])
                self.assertEqual(done.stderr, '')
                self.assertEqual(outputs, {'verdict': 'under', 'refused': 'no'})
                self.assertNoFigure(done.stdout)

    def test_the_planned_rows_count_and_the_threshold_itself_is_still_under(self):
        planned = 165_000
        for total, verdict in ((THRESHOLD - planned, 'under'), (THRESHOLD - planned + 1, 'over'), (THRESHOLD, 'over')):
            with self.subTest(total=total):
                done, outputs = self.guard('preprod', planned, STUB_ANALYTICS=analytics(total - 7, 7))
                self.assertEqual(outputs['verdict'], verdict)
                self.assertEqual(done.returncode, 0 if verdict == 'under' else 1)

    def test_a_pre_prod_copy_that_would_pass_it_is_refused_before_anything_is_written_and_the_job_says_who_decides(self):
        done, outputs = self.guard('preprod', 165_000, STUB_ANALYTICS=analytics(THRESHOLD - 100_000, 60_000))
        self.assertEqual(done.returncode, 1)
        self.assertEqual(outputs, {'verdict': 'over', 'refused': 'yes'})
        said = done.stdout.splitlines()
        self.assertEqual(said[0], 'under the monthly threshold: no (MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)')
        self.assertTrue(said[1].startswith('::error title=Copy refused::'), said[1])
        for words in ('was not copied', 'Nothing was written and nothing was deployed', 'pre-prod stays on the commit it was running',
                      'red by design', 'The owner decides', 'not printed here'):
            self.assertIn(words, said[1])
        self.assertNoFigure(done.stdout + done.stderr)

    def test_a_run_that_copies_nothing_and_a_release_are_warned_and_never_stopped(self):
        over = analytics(THRESHOLD, 5_000_000)
        for environment, planned, why in (('preprod', 0, 'this run copies nothing'), ('production', None, 'a release is not stopped'),
                                          ('production', 165_000, 'a release is not stopped')):
            with self.subTest(environment=environment):
                done, outputs = self.guard(environment, planned, STUB_ANALYTICS=over)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(outputs, {'verdict': 'over', 'refused': 'no'})
                said = done.stdout.splitlines()
                self.assertEqual(said[0], 'under the monthly threshold: no (MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)')
                self.assertTrue(said[1].startswith('::warning title=D1 rows written::'), said[1])
                self.assertIn(why, said[1])
                self.assertNoFigure(done.stdout + done.stderr)

    def test_a_figure_that_cannot_be_read_refuses_a_copy_and_warns_every_other_run(self):
        unreadable = {
            'no answer': {'STUB_CURL_FAILS': '1'},
            'not JSON': {'STUB_ANALYTICS': '<html>error code: 1015</html>'},
            'an error for the token': {'STUB_ANALYTICS': json.dumps({'data': None, 'errors': [{'message': 'not authorized for that account'}]})},
            'no account': {'STUB_ANALYTICS': json.dumps({'data': {'viewer': {'accounts': []}}, 'errors': None})},
            'no day at all': {'STUB_ANALYTICS': analytics()},
            'a day without the count': {'STUB_ANALYTICS': json.dumps({'data': {'viewer': {'accounts': [
                {'d1AnalyticsAdaptiveGroups': [{'sum': {'rowsRead': 5}, 'dimensions': {'date': '2026-12-01'}}]}]}}, 'errors': None})},
            'a count that is not one': {'STUB_ANALYTICS': json.dumps({'data': {'viewer': {'accounts': [
                {'d1AnalyticsAdaptiveGroups': [{'sum': {'rowsRead': 5, 'rowsWritten': '12'}, 'dimensions': {'date': '2026-12-01'}}]}]}}, 'errors': None})},
        }
        for what, env in unreadable.items():
            for environment, planned, refused in (('preprod', 165_000, True), ('preprod', 0, False), ('production', None, False)):
                with self.subTest(what, environment=environment, planned=planned):
                    done, outputs = self.guard(environment, planned, **env)
                    self.assertEqual(done.returncode, 1 if refused else 0, done.stdout + done.stderr)
                    self.assertEqual(outputs, {'verdict': 'unreadable', 'refused': 'yes' if refused else 'no'})
                    self.assertEqual(done.stdout.splitlines()[-2], 'under the monthly threshold: not known (MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py)')
                    self.assertTrue(done.stdout.splitlines()[-1].startswith('::error title=Copy refused::' if refused else '::warning title=D1 rows written::'))
                    self.assertNotIn(A_TOKEN, done.stdout + done.stderr)
                    self.assertNotIn('not authorized', done.stdout, 'what the API said is not printed')

    def test_a_pre_prod_run_whose_plan_was_not_worked_out_is_refused(self):
        for planned in (None, 'many'):
            with self.subTest(planned=planned):
                done, outputs = self.guard('preprod', planned, STUB_ANALYTICS=analytics(5))
                self.assertEqual((done.returncode, outputs), (1, {'verdict': 'unreadable', 'refused': 'yes'}))

    def test_it_asks_cloudflare_alone_with_the_deploy_token_for_the_whole_account_over_the_trailing_window(self):
        job, step = wf.named('deploy.yml', wf.GUARD)
        self.assertNotIn('if', step, 'one step for both environments')
        self.assertNotIn('continue-on-error', step)
        self.assertNotIn('env', step, 'handed nothing of its own: the token and the account are the job\'s, as for wrangler')
        self.assertEqual(job['env']['CLOUDFLARE_API_TOKEN'], '${{ secrets.CLOUDFLARE_API_TOKEN }}')
        done, _ = self.guard('preprod', 0)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        (call,) = [json.loads(line) for line in (self.state / 'curl.jsonl').read_text().splitlines()]
        self.assertEqual(call[-1], ENDPOINT)
        self.assertEqual([word for word in call if word.startswith('http')], [ENDPOINT], 'one address, Cloudflare\'s')
        self.assertEqual([call[i + 1] for i, word in enumerate(call) if word == '--header'],
                         [f'Authorization: Bearer {A_TOKEN}', 'Content-Type: application/json'])
        self.assertNotIn('--location', call)
        self.assertNotIn('-L', call)
        self.assertNotIn('--verbose', call)
        self.assertNotIn(A_TOKEN, done.stdout + done.stderr)
        sent = json.loads(Path(call[call.index('--data') + 1].lstrip('@')).read_text())
        self.assertEqual(sorted(sent), ['query', 'variables'])
        self.assertEqual(sent['variables']['accountTag'], AN_ACCOUNT)
        start, end = date.fromisoformat(sent['variables']['start']), date.fromisoformat(sent['variables']['end'])
        self.assertEqual((end - start).days, 30, 'thirty-one days, today included')
        self.assertEqual(rows_guard.WINDOW_DAYS, 31)
        self.assertIn('d1AnalyticsAdaptiveGroups', sent['query'])
        self.assertIn('rowsWritten', sent['query'])
        self.assertNotIn('databaseId', sent['query'], 'no database is named: every one of the account is counted')
        self.assertEqual(sorted(re.findall(r'\$\w+', sent['query'].split('{')[0])), ['$accountTag', '$end', '$start'])

    def test_the_threshold_is_well_under_what_the_plan_includes(self):
        self.assertEqual(THRESHOLD, 40_000_000)
        self.assertLessEqual(THRESHOLD, 0.8 * 50_000_000)

    def test_the_guard_comes_before_every_step_that_can_write(self):
        job_steps = wf.jobs('deploy.yml')['deploy']['steps']
        guard = wf.index('deploy.yml', 'deploy', lambda step: step.get('name') == wf.GUARD)
        self.assertEqual(job_steps[guard]['id'], 'rows_guard')
        self.assertLess(guard, min(i for i, step in enumerate(job_steps) if wf.can_write(step)))
        self.assertEqual(job_steps[guard - 1]['name'], wf.DECIDE, 'it follows the decision, which says what the run plans to write')
        (check,) = [words for words in wf.commands(job_steps[guard]['run']) if words[:3] == ['python3', 'd1/rows_guard.py', 'check']]
        self.assertEqual(check[check.index('--planned') + 1], '$RUNNER_TEMP/atlas-copy/planned-rows')
        self.assertEqual(check[check.index('--environment') + 1], '$ENVIRONMENT')
        self.assertEqual(wf.jobs('deploy.yml')['deploy']['outputs'], {'copy_refused': '${{ steps.rows_guard.outputs.refused }}',
                                                                      'rows_verdict': '${{ steps.rows_guard.outputs.verdict }}'})

    def test_a_refused_run_leaves_both_databases_and_the_record_as_they_were(self):
        self.a_green_deploy()
        self.repin()                              # a merge that needs a copy
        held, record, live = self.held(), self.record(), self.held(LIVE)
        over = analytics(THRESHOLD - 10, 20)
        for _ in range(2):
            run = self.deploy(STUB_ANALYTICS=over)
            self.assertEqual((run['copy'], run['reason'], run['failed']), ('yes', 'data-pin', wf.GUARD))
            self.assertNothingWritten(run)
            self.assertEqual((self.held(), self.record(), self.held(LIVE)), (held, record, live))
            self.assertNoFigure(run['said'][wf.DECIDE] + run['said'][wf.GUARD])
        # the owner's decision made (here: the total has fallen), the same commit deploys
        run = self.green()
        self.assertEqual((run['copy'], run['copies']), ('yes', 1))

    def test_over_the_threshold_a_merge_that_needs_no_copy_still_deploys(self):
        self.a_green_deploy()
        run = self.green(STUB_ANALYTICS=analytics(THRESHOLD + 1))
        self.assertEqual(run['copy'], 'no')
        self.assertNothingWritten(run)
        self.assertIn('::warning title=D1 rows written::', run['said'][wf.GUARD])

    def test_a_release_of_a_commit_from_before_the_check_goes_on_and_a_pre_prod_run_without_it_does_not(self):
        (self.checkout / 'backend' / 'd1' / 'rows_guard.py').unlink()
        done, outputs = self.guard('production')
        self.assertEqual((done.returncode, outputs), (0, {}), done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), ['the commit being released is from before the check on D1 rows written: not asked'])
        self.assertEqual((self.state / 'curl.jsonl').read_text(), '', 'nothing is asked')
        done, _ = self.guard('preprod', 165_000)
        self.assertEqual(done.returncode, 1)
        self.assertIn('::error title=Not deployed::', done.stdout)


class TheAlert(unittest.TestCase):
    """The job that tells the repository a pre-prod copy was refused: one issue, updated."""

    TITLE = 'Pre-prod deploy stopped by the guard on D1 rows written'
    RUN = 'https://github.com/an-owner/a-repository/actions/runs/52628147549'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'bin').mkdir()
        gh_stand_in(self.root / 'bin' / 'gh')
        self.job = wf.jobs('deploy.yml')[wf.ALERT]
        (self.step,) = self.job['steps']

    def alert(self, issues, verdict='over'):
        (self.root / 'calls.jsonl').write_text('')
        env = {'PATH': f"{self.root / 'bin'}:{os.environ['PATH']}", 'STUB_GH': str(self.root), 'STUB_ISSUES': json.dumps(issues),
               'GH_TOKEN': 'a-github-token', 'GITHUB_REPOSITORY': 'an-owner/a-repository', 'VERDICT': verdict, 'COMMIT': wf.A_SHA,
               'RUN_URL': self.RUN}
        done = wf.run_step(self.job, self.step, env, self.root)
        return done, [json.loads(line) for line in (self.root / 'calls.jsonl').read_text().splitlines()]

    @staticmethod
    def fields(call):
        return dict(call[i + 1].split('=', 1) for i, word in enumerate(call) if word == '-f')

    def issue(self, number, title=None, login='github-actions[bot]', **more):
        return {'number': number, 'title': title or self.TITLE, 'user': {'login': login}, **more}

    def test_it_runs_only_for_a_refused_copy_and_may_write_issues_and_nothing_else(self):
        self.assertEqual(self.job['needs'], 'deploy')
        self.assertEqual(self.job['if'], "always() && needs.deploy.outputs.copy_refused == 'yes'",
                         'always(): the deploy job has failed by then; and only on the guard\'s own word')
        self.assertEqual(self.job['permissions'], {'issues': 'write'})
        self.assertNotIn('environment', self.job, 'no GitHub environment: no Cloudflare secret, and no preprod deployment record')
        self.assertNotIn('uses', self.step, 'no action, and no checkout: no file of the commit is run')
        self.assertEqual(self.step['env'], {
            'GH_TOKEN': '${{ github.token }}', 'VERDICT': '${{ needs.deploy.outputs.rows_verdict }}',
            'COMMIT': '${{ inputs.sha || github.sha }}',
            'RUN_URL': '${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}'})
        self.assertNotIn('secrets.', json.dumps(self.job))
        self.assertNotIn('${{', self.step['run'], 'what the run was given reaches the script as variables, never as its text')
        programs = {words[0] for words in wf.commands(self.step['run'])} - {'set', 'if', 'then', 'else', 'fi', '['}
        self.assertEqual({word for word in programs if not re.match(r'^\w+=', word)}, {'gh', 'echo'})

    def test_the_first_refusal_opens_the_issue_which_says_what_happened_who_decides_and_no_figure(self):
        for verdict, why in (('over', 'reached the threshold'), ('unreadable', 'could not be read')):
            with self.subTest(verdict):
                done, calls = self.alert([], verdict)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(done.stdout.strip(), 'opened issue #41')
                listing, opening = calls
                self.assertEqual(listing[:3], ['api', '--paginate', 'repos/an-owner/a-repository/issues?state=open&per_page=100'])
                self.assertEqual(opening[:4], ['api', '--method', 'POST', 'repos/an-owner/a-repository/issues'])
                sent = self.fields(opening)
                self.assertEqual(sent['title'], self.TITLE)
                for words in (wf.A_SHA, self.RUN, why, 'MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py',
                              'Nothing was written to either database and nothing was deployed', 'still on the commit it was running',
                              'red by design', 'Who decides: the owner', 'No figure is given here'):
                    self.assertIn(words, sent['body'])
                said = sent['body'].replace(wf.A_SHA, '').replace(self.RUN, '').replace('31 days', '')
                self.assertNotRegex(said, r'(?<![Dd])\d', 'a figure in a public issue')

    def test_while_that_issue_is_open_a_refused_run_is_added_to_it_and_no_second_issue_is_opened(self):
        done, calls = self.alert([self.issue(7, title='Something else'), self.issue(12)])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), 'added this run to the open issue #12')
        self.assertEqual([call[:4] for call in calls[1:]], [['api', '--method', 'POST', 'repos/an-owner/a-repository/issues/12/comments']])
        comment = self.fields(calls[1])['body']
        self.assertIn(wf.A_SHA, comment)
        self.assertIn(self.RUN, comment)
        self.assertNotRegex(comment.replace(wf.A_SHA, '').replace(self.RUN, '').replace('31 days', ''), r'(?<![Dd])\d')
        # two open: the first is taken, and nothing is opened
        done, calls = self.alert([self.issue(12), self.issue(15)])
        self.assertEqual(calls[1][3], 'repos/an-owner/a-repository/issues/12/comments')

    def test_an_issue_of_the_same_title_by_anyone_else_or_a_pull_request_is_not_taken_for_it(self):
        others = [self.issue(3, login='a-visitor'), self.issue(4, pull_request={'url': 'https://example.invalid'})]
        done, calls = self.alert(others)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls[1][:4], ['api', '--method', 'POST', 'repos/an-owner/a-repository/issues'])
        self.assertEqual(done.stdout.strip(), 'opened issue #41')

    def test_a_request_github_refuses_fails_the_job(self):
        (self.root / 'bin' / 'gh').write_text('#!/bin/sh\necho "HTTP 403: Resource not accessible by integration" >&2\nexit 1\n')
        done, _ = self.alert([])
        self.assertNotEqual(done.returncode, 0, 'an alert that was not raised must not look raised')


if __name__ == '__main__':
    unittest.main()
