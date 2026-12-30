#!/usr/bin/env python3
"""What the workflows may and may not do to each environment's database and bucket.

    python3 -m unittest discover -s backend -p 'test_*.py'      (needs requirements.txt: PyYAML)

Each workflow file is parsed as YAML into its triggers, jobs and steps, and each
step's script into the commands it runs. The tests then do two things:

  * run the steps that decide: each Guard, the step that reads an environment's
    names from the Worker config, and the deploy's step that picks the address
    to smoke-check, as bash with a runner's environment variables, and assert
    what they exit with and write;
  * assert on the parsed model: which trigger starts what, which GitHub
    environment a job runs in, the arguments of every wrangler command, the
    inputs of every action of the portfolio-app tool, and the order of a
    deploy's steps.

They hold the rules that keep a pre-prod step off the live database, a merge
from writing it or deploying the live site, and a release, a migration or an
import from reaching the live site or database around the release gate. The
import step itself is run too, as the deploy runs it, against a stand-in for
wrangler over local SQLite files. They show what the files say and what those
few steps do; what a real run does on GitHub and Cloudflare, only a real run
shows: see
docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md,
docs/adr/0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md and
docs/adr/0006-new-data-reaches-pre-prod-on-the-merge-and-the-live-database-inside-the-release.md.

The steps that decide whether a pre-prod deploy copies the live database, the
guard on rows written and its alert are run in backend/test_workflows_copy.py,
with the helpers of this file.
"""
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError as error:  # pragma: no cover
    raise ImportError('backend/test_workflows.py parses the workflow files with PyYAML: pip install -r requirements.txt') from error

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from harvest import parliament, probe  # noqa: E402
sys.path.insert(0, str(REPO / 'backend' / 'd1'))
import export as d1_export  # noqa: E402
import migrations as d1_migrations  # noqa: E402
import test_d1 as d1_fixture  # noqa: E402

WORKFLOWS = REPO / '.github' / 'workflows'
ALL = ('ci.yml', 'deploy.yml', 'harvest-fund.yml', 'harvest-parliament.yml', 'harvest-probe.yml', 'r2-upload.yml', 'release.yml')
# The workflows whose own steps build, deploy or write on Cloudflare. release.yml's deploy job
# and the deploy job of ci.yml call deploy.yml: its steps are theirs. release.yml's own steps
# tag the commit after the deploy (AReleaseIsTaggedWithItsVersion).
WITH_STEPS = ('ci.yml', 'deploy.yml', 'harvest-fund.yml', 'harvest-parliament.yml', 'r2-upload.yml')
HARVEST = 'harvest-parliament.yml'
FUND = 'harvest-fund.yml'     # the second Harvester: backend/test_workflow_fund.py holds it to what TheParliamentHarvestWritesPreProdOnly holds the first to
DEPLOY = './.github/workflows/deploy.yml'
GATE_READS = {'contents': 'read', 'deployments': 'read'}
A_SHA = 'a379796bf8a5fb7bcc877c2ee05ee8fc8bfa5a5e'
ANOTHER_SHA = '036f760c2f1d4e5b6a7988776655443322110fed'
TOOL = 'akshaydev17-portfolio-apps/my-skills-package/actions/'
ON_MERGE = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
RESOURCE = re.compile(r'(?<![\w/-])election-atlas(-docs)?(-preprod)?(?![\w/-])')
WRITING_SQL = re.compile(r'\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|VACUUM)\b', re.I)
SEPARATORS = ';&|()<>\n'
# The four steps of the deploy job that can write a database, by name, in the order they run.
SEED = 'Replace the pre-prod database with a copy of the live one (preprod)'
MIGRATE = "Apply pending migrations to this environment's database"
IMPORT = 'Import the documents this commit lists and the database lacks'
NATIONAL = 'Import the national records the pre-prod database lacks (preprod)'
REPORT = 'D1 rows read by this deploy'
ASKED_OF_D1 = 'Provenance gate, asked of D1 directly'
RECORD = "Record what the pre-prod database holds, for the next deploy's decision (preprod)"
# The two steps in front of them: whether a pre-prod deploy copies, and the guard on rows written.
DECIDE = 'Decide whether the pre-prod database needs a new copy of the live one (preprod)'
GUARD = "Stop a pre-prod copy that would take D1's rows written past the monthly threshold"
ALERT = 'rows-guard-alert'
PREPROD_ONLY = "env.ENVIRONMENT == 'preprod'"
# An input, which no step can change (a step can change env).
PREPROD_INPUT = "inputs.environment == 'preprod'"
WHEN_EVERY_RECORD_CAME = PREPROD_INPUT + " && steps.national.outputs.complete != 'no'"
WHEN_A_COPY_IS_NEEDED = PREPROD_INPUT + " && steps.copy.outputs.copy == 'yes'"
# The name the decision step gives the live database, which it alone reads from a pre-prod job.
LIVE_NAME = '$LIVE_D1_DATABASE'
LIVE_DATABASE, TWIN = 'election-atlas', 'election-atlas-preprod'


# ---- the parsed model ----

def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))


def triggers(name):
    """The events that start the workflow, each with its settings. YAML 1.1 reads a bare `on` as true."""
    doc = workflow(name)
    on = doc['on'] if 'on' in doc else doc[True]
    return on if isinstance(on, dict) else {event: None for event in ([on] if isinstance(on, str) else on)}


def jobs(name):
    return workflow(name)['jobs']


def steps(name):
    """Every step of the workflow's jobs, as (job name, job, step), in order."""
    return [(job_name, job, step) for job_name, job in jobs(name).items() for step in job.get('steps', [])]


def tool_action(step):
    """The portfolio-app action a step uses (`check-env`), or None."""
    uses = step.get('uses', '')
    return uses[len(TOOL):].split('@')[0] if uses.startswith(TOOL) else None


def commands(script):
    """A step's script as the commands it runs, each a list of words with the quoting removed.

    Words are split the way a shell splits them; `;`, `|`, `&&`, a redirect, a
    subshell's brackets and a new line each end a command.
    """
    script = re.sub(r'\\\n', ' ', script)
    script = '\n'.join(line for line in script.splitlines() if not line.lstrip().startswith('#'))
    lexer = shlex.shlex(script, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    lexer.commenters = ''
    found, words = [], []
    for token in lexer:
        if all(char in SEPARATORS for char in token):
            if words:
                found.append(words)
            words = []
        else:
            words.append(token)
    return found + ([words] if words else [])


def wrangler_of(step):
    """Every wrangler command of one step: the words after `wrangler`."""
    found = []
    for words in commands(step.get('run', '')):
        for i, word in enumerate(words):
            if word == '$WRANGLER' or word.startswith('wrangler@'):
                found.append(words[i + 1:])
                break
    return found


def d1_of(step):
    """One step's `wrangler d1` commands: (subcommand, the words after it)."""
    found = []
    for words in wrangler_of(step):
        if words[:1] == ['d1']:
            rest = words[1:]
            two = rest[0] in ('migrations', 'time-travel')
            found.append((' '.join(rest[:2 if two else 1]), rest[2 if two else 1:]))
    return found


def wrangler(name):
    """Every wrangler command of the workflow: (step, the words after `wrangler`)."""
    return [(step, words) for _, _, step in steps(name) for words in wrangler_of(step)]


def d1(name):
    """The workflow's `wrangler d1` commands: (step, subcommand, the words after it)."""
    return [(step, subcommand, args) for _, _, step in steps(name) for subcommand, args in d1_of(step)]


def reads_only(subcommand, args):
    """Whether a `wrangler d1` command can only read: `info`, `export`, `time-travel info`, and an
    `execute` of one SELECT given on the command line. Every other command is taken to write."""
    if subcommand in ('info', 'export', 'time-travel info'):
        return True
    if subcommand != 'execute' or '--file' in args or '--command' not in args:
        return False
    sql = args[args.index('--command') + 1]
    return bool(re.match(r'(?i)\s*SELECT\b', sql)) and not WRITING_SQL.search(sql)


def can_write(step):
    """Whether a step can write a D1 database: the tool's `seed` and `migrate` actions, and a
    step with a `wrangler d1` command that is not a read."""
    return tool_action(step) in ('seed', 'migrate') or any(not reads_only(subcommand, args) for subcommand, args in d1_of(step))


def writing_steps(name):
    """The names of the workflow's steps that can write a D1 database, in the order they run."""
    return [step['name'] for _, _, step in steps(name) if can_write(step)]


def runs_for(step, environment):
    """Whether a step of the deploy job runs for `environment`, from its `if` as written. A
    condition this does not know fails the test that asked: it is never guessed."""
    condition = step.get('if')
    if condition is None:
        return True
    known = {PREPROD_ONLY: 'preprod', PREPROD_INPUT: 'preprod', WHEN_A_COPY_IS_NEEDED: 'preprod', WHEN_EVERY_RECORD_CAME: 'preprod',
             "inputs.environment == 'production'": 'production'}
    assert condition in known, f"{step.get('name')}: a condition these tests cannot read: {condition}"
    return known[condition] == environment


def names_of(environment):
    """The names backend/worker_config.py prints for an environment."""
    done = subprocess.run([sys.executable, str(REPO / 'backend' / 'worker_config.py'), environment], capture_output=True, text=True, check=True)
    return dict(line.split('=', 1) for line in done.stdout.splitlines())


def database_of(environment):
    """The database the deploy job's steps are given for `environment`: what backend/worker_config.py prints."""
    return names_of(environment)['D1_DATABASE']


def values(node):
    """Every scalar under a parsed node, as text."""
    if isinstance(node, dict):
        return [v for child in node.values() for v in values(child)]
    if isinstance(node, list):
        return [v for child in node for v in values(child)]
    return [] if node is None else [str(node)]


def given(name):
    """Everything a workflow hands a step: every env and `with` value and every word of every script."""
    doc = workflow(name)
    found = values(doc.get('env'))
    for job in doc['jobs'].values():
        found += values(job.get('env')) + values(job.get('with'))
        for step in job.get('steps', []):
            found += values(step.get('env')) + values(step.get('with'))
            found += [word for words in commands(step.get('run', '')) for word in words]
    return found


def index(name, job_name, wanted):
    """Where in the job the one step that `wanted` accepts is."""
    found = [i for i, step in enumerate(jobs(name)[job_name]['steps']) if wanted(step)]
    assert len(found) == 1, f'{name} {job_name}: {len(found)} steps match'
    return found[0]


def named(name, step_name):
    found = [(job, step) for _, job, step in steps(name) if step.get('name') == step_name or step.get('id') == step_name]
    assert len(found) == 1, f'{name}: {len(found)} steps named {step_name!r}'
    return found[0]


def run_step(job, step, env, cwd):
    """Runs a step's script the way a runner does (`bash -e`), with `env` for its variables.

    It is given no input. Left with the test's own, bash reads `~/.bashrc` whenever that input is
    a socket (it takes itself for a remote shell), and a PATH set there goes in front of a test's stubs."""
    base = {'PATH': os.environ['PATH'], 'HOME': os.environ.get('HOME', '')}
    return subprocess.run(['bash', '-e', '-c', step['run']], env={**base, **env}, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True)


def workdir(job, step):
    """The directory a step's script runs in, in a checkout of this repository."""
    return REPO / (step.get('working-directory') or job.get('defaults', {}).get('run', {}).get('working-directory') or '.')


class DatabaseNames(unittest.TestCase):
    """No step can run against one environment's database under the other's name."""

    def test_every_wrangler_d1_command_takes_its_database_and_environment_from_the_config(self):
        seen, other = 0, []
        for name in ALL:
            for step, subcommand, args in d1(name):
                seen += 1
                if args[:1] == [LIVE_NAME]:
                    other.append((name, step['name'], subcommand))
                    continue
                with self.subTest(workflow=name, step=step.get('name'), command=subcommand):
                    self.assertEqual(args[:2], ['$D1_DATABASE', '$WRANGLER_ENV'])
        self.assertGreaterEqual(seen, 12, 'the D1 commands were not found: has the way they are written changed?')
        # One command, in one step, names the other environment's database: the pre-prod decision
        # reads what the live database holds, to know whether it has changed since the copy.
        self.assertEqual(other, [('deploy.yml', DECIDE, 'execute')])

    def test_the_one_command_against_the_live_database_from_a_pre_prod_job_can_only_read(self):
        _, step = named('deploy.yml', DECIDE)
        self.assertEqual(step['if'], PREPROD_INPUT)
        (args,) = [args for _, args in d1_of(step) if args[:1] == [LIVE_NAME]]
        self.assertEqual(args[:4] + args[5:], [LIVE_NAME, '--remote', '--json', '--command'],
                         'one SELECT on the command line, and no --env: the database of the config\'s top level')
        self.assertTrue(reads_only('execute', args))
        self.assertNotIn(';', args[4], 'one statement')
        # the name is read from the config's top level in this step
        self.assertIn(['python3', 'worker_config.py', 'production'], commands(step['run']))

    def test_no_step_is_handed_a_database_bucket_or_worker_name(self):
        for name in ALL:
            for value in given(name):
                with self.subTest(workflow=name, value=value[:80]):
                    self.assertIsNone(RESOURCE.search(value), 'a database, bucket or Worker name written in a step')

    def test_the_names_step_writes_each_environments_own_names_for_the_later_steps(self):
        want = {
            'preprod': ['D1_DATABASE=election-atlas-preprod', 'R2_BUCKET=election-atlas-docs-preprod', 'WRANGLER_ENV=--env preprod'],
            'production': ['D1_DATABASE=election-atlas', 'R2_BUCKET=election-atlas-docs', 'WRANGLER_ENV='],
        }
        for name in ('deploy.yml', 'r2-upload.yml'):
            job, step = named(name, "The names this environment's steps use, from the Worker config")
            self.assertEqual(job['env']['ENVIRONMENT'], '${{ inputs.environment }}', name)
            for environment in ('preprod', 'production', 'staging', ''):
                with self.subTest(workflow=name, environment=environment), tempfile.TemporaryDirectory() as tmp:
                    github_env = Path(tmp) / 'env'
                    github_env.touch()
                    done = run_step(job, step, {'ENVIRONMENT': environment, 'GITHUB_ENV': str(github_env)}, workdir(job, step))
                    if environment in want:
                        self.assertEqual(done.returncode, 0, done.stderr)
                        self.assertEqual(github_env.read_text().splitlines(), want[environment])
                    else:
                        self.assertNotEqual(done.returncode, 0, 'an unknown environment must stop the job')
                        self.assertEqual(github_env.read_text(), '')

    def test_the_names_are_read_before_any_step_but_the_gate_that_reaches_cloudflare(self):
        for name, job_name in (('deploy.yml', 'deploy'), ('r2-upload.yml', 'upload')):
            job_steps = jobs(name)[job_name]['steps']
            reads = index(name, job_name, lambda s: any(w[-1:] == ['$GITHUB_ENV'] and 'tee' in w for w in commands(s.get('run', ''))))
            uses = [i for i, step in enumerate(job_steps)
                    if tool_action(step) not in (None, 'release-gate') or any(word in ('$D1_DATABASE', '$R2_BUCKET', '$WRANGLER_ENV', '$WRANGLER')
                                                for words in commands(step.get('run', '')) for word in words)]
            with self.subTest(workflow=name):
                self.assertTrue(uses)
                self.assertLess(reads, min(uses))

    def test_the_upload_fills_the_bucket_the_config_names(self):
        uploads = [words for _, _, step in steps('r2-upload.yml') for words in commands(step.get('run', '')) if 'backend/r2_upload.py' in words]
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0][uploads[0].index('--bucket') + 1], '$R2_BUCKET')


class WhichJobWritesWhichDatabase(unittest.TestCase):
    """Five steps can write a database, all in the deploy job: the copy of the live database into
    the twin, the migrations, the import of the documents a commit lists and the database
    lacks, the import of the national records the twin lacks (pre-prod only), and the record of
    what the twin holds, which the next deploy's decision reads. A merge
    runs them for pre-prod, where they write the twin. Only a release, started by hand, runs the
    migrations and the import for production, where they write the live database, after the
    release gate. No other job of any workflow can write either."""

    def test_the_steps_that_can_write_a_database_are_the_copy_the_migrations_the_two_imports_and_the_record(self):
        self.assertEqual(writing_steps('deploy.yml'), [SEED, MIGRATE, IMPORT, NATIONAL, RECORD])
        for name in ALL:
            if name != 'deploy.yml':
                with self.subTest(workflow=name):
                    self.assertEqual(writing_steps(name), [])
                    self.assertEqual(d1(name), [], f'{name} runs a D1 command')
                    self.assertFalse({tool_action(step) for _, _, step in steps(name)} & {'migrate', 'seed'}, name)

    def test_the_three_wrangler_commands_that_write_are_the_imports_and_the_records_and_every_other_only_reads(self):
        found = d1('deploy.yml')
        self.assertEqual(sorted({subcommand for _, subcommand, _ in found}), ['execute', 'export', 'info', 'time-travel info'])
        writing = [(step['name'], subcommand, args) for step, subcommand, args in found if not reads_only(subcommand, args)]
        self.assertEqual([(name, subcommand) for name, subcommand, _ in writing], [(IMPORT, 'execute'), (NATIONAL, 'execute'), (RECORD, 'execute')])
        for (_, _, args), file in zip(writing, ('$work/import.sql', '$work/national.sql', '$work/record.sql')):
            self.assertEqual(args[:2], ['$D1_DATABASE', '$WRANGLER_ENV'])
            self.assertEqual(args[args.index('--file') + 1], file, 'the file a script of the commit wrote in this step')
            self.assertNotIn('--command', args)
        for step, subcommand, args in found:
            if subcommand == 'execute' and '--file' not in args:
                with self.subTest(step=step.get('name')):
                    sql = args[args.index('--command') + 1]
                    self.assertRegex(sql.strip(), r'(?i)^SELECT\b')
                    self.assertIsNone(WRITING_SQL.search(sql), 'a statement that writes, outside the import')

    def test_the_copy_is_pre_prod_only_and_the_action_can_write_only_the_twin(self):
        actions = [(tool_action(step), step) for _, _, step in steps('deploy.yml') if tool_action(step)]
        self.assertEqual([action for action, _ in actions], ['release-gate', 'check-env', 'check-access', 'seed', 'migrate', 'verify-deploy'])
        seed = dict(actions)['seed']
        self.assertEqual(seed['name'], SEED)
        self.assertEqual(seed['if'], WHEN_A_COPY_IS_NEEDED, 'pre-prod, and only when the decision step said a copy is needed')
        self.assertEqual(sorted(seed['with']), ['cloudflare-account-id', 'cloudflare-api-token'], 'the action takes no environment')
        self.assertFalse(runs_for(seed, 'production'))
        self.assertNotIn('continue-on-error', seed)

    def test_the_record_is_written_into_the_twin_only_last_and_by_a_file_the_commits_script_wrote(self):
        job, record = named('deploy.yml', RECORD)
        self.assertEqual(job['steps'][-1]['name'], RECORD, 'the last step: it runs only when every step before it passed')
        self.assertEqual(record['if'], WHEN_EVERY_RECORD_CAME, 'pre-prod by an input, which no step can change, and never for a twin '
                         'that lacks a national record the commit names')
        self.assertFalse(runs_for(record, 'production'))
        self.assertNotIn('continue-on-error', record)
        self.assertEqual(record['env'], {'COPY': '${{ steps.copy.outputs.copy }}'}, 'handed what the decision step said, and nothing else')
        (writes,) = [args for subcommand, args in d1_of(record) if not reads_only(subcommand, args)]
        self.assertEqual(writes, ['$D1_DATABASE', '$WRANGLER_ENV', '--remote', '--file', '$work/record.sql', '--yes'])
        (script,) = [words for words in commands(record['run']) if words[:3] == ['python3', 'd1/preprod_copy.py', 'record']]
        self.assertEqual(script[script.index('--out') + 1], '$work/record.sql')
        self.assertEqual(script[script.index('--copy') + 1], '$COPY')
        self.assertEqual(script[script.index('--commit') + 1], '$SHA')

    def test_the_migrations_and_the_import_are_one_step_each_for_both_environments(self):
        job = jobs('deploy.yml')['deploy']
        self.assertEqual(job['env']['ENVIRONMENT'], '${{ inputs.environment }}')
        migrate = named('deploy.yml', MIGRATE)[1]
        self.assertEqual(migrate['with']['env'], '${{ inputs.environment }}', 'the workflow\'s input, which no step can change')
        importing = named('deploy.yml', IMPORT)[1]
        self.assertNotIn('env', importing, 'handed nothing of its own: the database and environment are the names step\'s, as for every D1 command')
        self.assertEqual(importing['id'], 'import')
        report = named('deploy.yml', REPORT)[1]
        self.assertEqual(report['env'], {'COPY': '${{ steps.copy.outputs.copy }}', 'IMPORTED': "${{ (steps.import.outputs.imported == 'yes' || "
                         "steps.national.outputs.imported == 'yes') && 'yes' || steps.import.outputs.imported }}"},
                         'the report at the end is told what the decision and the import said')
        self.assertTrue('if' not in report and runs_for(report, 'production'))
        for step in (migrate, importing):
            with self.subTest(step=step['name']):
                self.assertNotIn('if', step, 'the same step runs for pre-prod and for a release')
                self.assertNotIn('continue-on-error', step)
                self.assertTrue(runs_for(step, 'preprod') and runs_for(step, 'production'))
        self.assertEqual(len([s for s in job['steps'] if tool_action(s) == 'migrate']), 1)
        importers = [s for s in job['steps'] if 'd1/ingest.py' in s.get('run', '') and can_write(s)]
        self.assertEqual([s['name'] for s in importers], [IMPORT], 'one import step, not one per environment')
        # the decision step asks ingest.py what the commit lists, and writes nothing with the answer
        asking = [s['name'] for s in job['steps'] if 'd1/ingest.py' in s.get('run', '') and not can_write(s)]
        self.assertEqual(asking, [DECIDE])

    def test_the_national_import_is_pre_prod_only_so_a_release_writes_no_national_record(self):
        national = named('deploy.yml', NATIONAL)[1]
        self.assertEqual(national['if'], PREPROD_INPUT, 'an input, which no step can change: never for a release')
        self.assertFalse(runs_for(national, 'production'))
        self.assertNotIn('continue-on-error', national)
        self.assertNotIn('env', national, 'handed nothing of its own: the database and bucket are the names step\'s')
        others = [step['name'] for _, _, step in steps('deploy.yml')
                  if step.get('name') != NATIONAL and any('national_store.py' in w or 'd1/ingest_national.py' in w
                                                          for words in commands(step.get('run', '')) for w in words)]
        self.assertEqual(others, [], 'the one step that puts a record in a bucket or a database')
        (store,) = [words for words in commands(national['run']) if 'national_store.py' in words]
        self.assertEqual(store[store.index('--bucket') + 1], '$R2_BUCKET')

    def test_which_job_can_write_which_database_on_which_trigger(self):
        """Every job of every workflow, by name: what starts it, and the steps by which it can write each database."""
        def writes(environment):
            return {database_of(environment): [step['name'] for step in jobs('deploy.yml')['deploy']['steps']
                                              if can_write(step) and runs_for(step, environment)]}
        found = {}
        for name in ALL:
            for job_name, job in jobs(name).items():
                if job.get('uses') == DEPLOY:
                    found[(name, job_name)] = (sorted(triggers(name)), job.get('if'), writes(job['with']['environment']))
                elif (name, job_name) == ('deploy.yml', ALERT):
                    self.assertEqual([step['name'] for step in job['steps'] if can_write(step)], [])
                    self.assertEqual([words for step in job['steps'] for words in wrangler_of(step)], [], 'it runs no wrangler command')
                    found[(name, job_name)] = (sorted(triggers(name)), job.get('if'), {})
                elif name == 'deploy.yml':
                    # started by hand it offers pre-prod alone; called, it is the caller's row above
                    offered = triggers(name)['workflow_dispatch']['inputs']['environment']['options']
                    merged = {}
                    for environment in offered:
                        merged.update(writes(environment))
                    found[(name, job_name)] = (sorted(triggers(name)), job.get('if'), merged)
                else:
                    self.assertEqual(writing_steps(name), [], name)
                    found[(name, job_name)] = (sorted(triggers(name)), job.get('if'), {})
        self.assertEqual(found, {
            ('ci.yml', 'test'): (['pull_request', 'push'], None, {}),
            # a merge: the twin, by the copy, the migrations, the import and the record, and nothing live
            ('ci.yml', 'deploy-preprod'): (['pull_request', 'push'], ON_MERGE, {TWIN: [SEED, MIGRATE, IMPORT, NATIONAL, RECORD]}),
            # a manual pre-prod deploy of main: the same
            ('deploy.yml', 'deploy'): (['workflow_call', 'workflow_dispatch'], None, {TWIN: [SEED, MIGRATE, IMPORT, NATIONAL, RECORD]}),
            # the alert of the guard on rows written: an issue in the repository, and no database
            ('deploy.yml', ALERT): (['workflow_call', 'workflow_dispatch'], "always() && needs.deploy.outputs.copy_refused == 'yes'", {}),
            # a release, started by hand: the live database, by the migrations and the import, with no copy and no record
            ('release.yml', 'production'): (['workflow_dispatch'], None, {LIVE_DATABASE: [MIGRATE, IMPORT]}),
            ('release.yml', 'tag'): (['workflow_dispatch'], None, {}),
            ('r2-upload.yml', 'upload'): (['workflow_dispatch'], None, {}),
            ('harvest-probe.yml', 'probe'): (['workflow_dispatch'], None, {}),
            # a schedule: one bucket and no database; each job's `if` is TheParliamentHarvestWritesPreProdOnly's to check
            **{(name, job_name): (['schedule', 'workflow_dispatch'], jobs(name)[job_name]['if'], {})
               for name in (HARVEST, FUND) for job_name in ('ready', 'harvest', 'publish', 'record')},
        })
        self.assertEqual([job for job, (_, _, written) in found.items() if LIVE_DATABASE in written], [('release.yml', 'production')],
                         'the live database is written by the release job and by no other')

    def test_ci_reaches_cloudflare_only_through_the_pre_prod_deploy(self):
        for value in given('ci.yml'):
            self.assertNotIn('secrets.', value)
        for step, words in wrangler('ci.yml'):
            self.assertEqual(words[:2], ['deploy', '--dry-run'], step.get('name'))
        self.assertEqual([tool_action(step) for _, _, step in steps('ci.yml') if tool_action(step)], ['check-env', 'flags-check'])
        self.assertEqual(d1('ci.yml'), [])
        calls = {job_name: job for job_name, job in jobs('ci.yml').items() if 'uses' in job}
        self.assertEqual(sorted(calls), ['deploy-preprod'])
        for job in calls.values():
            self.assertEqual(job['secrets'], 'inherit')


class PreProdIsItsOwnPlace(unittest.TestCase):
    def test_only_the_deploy_job_makes_a_deployment_record_in_the_github_environment_preprod(self):
        # The release gate reads GitHub's newest `preprod` deployment record. A job that names an environment makes one,
        # unless it says `deployment: false`: then it gets the environment's secrets and makes none.
        declared = {name: {job_name: job['environment'] for job_name, job in jobs(name).items() if 'environment' in job} for name in ALL}
        self.assertEqual(declared, {
            'ci.yml': {},
            'deploy.yml': {'deploy': '${{ inputs.environment }}'},
            # the secrets of pre-prod's own key, and no deployment record: TheParliamentHarvestWritesPreProdOnly
            'harvest-parliament.yml': {'ready': {'name': 'preprod', 'deployment': False}, 'publish': {'name': 'preprod', 'deployment': False}},
            'harvest-fund.yml': {'ready': {'name': 'preprod', 'deployment': False}, 'publish': {'name': 'preprod', 'deployment': False}},
            'harvest-probe.yml': {},
            'r2-upload.yml': {'upload': 'production'},
            'release.yml': {'tag': 'production'},
        })
        recording = [(name, job_name) for name, found in declared.items() for job_name, environment in found.items()
                     if not (isinstance(environment, dict) and environment.get('deployment') is False) and environment != 'production']
        self.assertEqual(recording, [('deploy.yml', 'deploy')], 'the only job whose run may be recorded as a pre-prod deployment')
        self.assertEqual(sorted(triggers('deploy.yml')), ['workflow_call', 'workflow_dispatch'])
        self.assertTrue(triggers('deploy.yml')['workflow_call']['inputs']['environment']['required'])

    def test_the_guard_lets_either_environment_run_from_main_only_and_refuses_any_other_environment(self):
        secrets = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
                   'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret'}
        # (environment, ref, does the Guard pass). The deploy job is the only job that can
        # write a database, so this is also the rule for every write: from main, for both.
        cases = [
            ('preprod', 'refs/heads/main', True),
            ('preprod', 'refs/heads/a-branch', False),
            ('preprod', 'refs/tags/v1', False),
            ('production', 'refs/heads/main', True),
            ('production', 'refs/heads/a-branch', False),
            ('production', 'refs/tags/v1', False),
            ('staging', 'refs/heads/main', False),
            ('', 'refs/heads/main', False),
        ]
        job = jobs('deploy.yml')['deploy']
        guard = job['steps'][0]
        self.assertEqual(guard['name'], 'Guard', 'the guard is the first step')
        self.assertNotIn('if', guard)
        self.assertNotIn('continue-on-error', guard)
        for environment, ref, passes in cases:
            with self.subTest(environment=environment, ref=ref), tempfile.TemporaryDirectory() as tmp:
                done = run_step(job, guard, {**secrets, 'ENVIRONMENT': environment, 'GITHUB_REF': ref, 'GITHUB_REPOSITORY': 'owner/repo',
                                             'SHA': A_SHA, 'GITHUB_SHA': A_SHA, 'VERSION': 'v1.0.0'}, tmp)
                self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)
                if not passes:
                    self.assertIn('::error title=', done.stdout)

    def test_the_deploys_guard_takes_a_full_sha_and_for_pre_prod_only_the_runs_own_commit(self):
        job = jobs('deploy.yml')['deploy']
        self.assertEqual(job['env']['SHA'], '${{ inputs.sha || github.sha }}', 'a manual run has no sha input: it deploys its own commit')
        cases = [
            ('preprod', A_SHA, True),
            ('preprod', ANOTHER_SHA, False),      # pre-prod always equals the commit of main the run is on
            ('production', A_SHA, True),
            ('production', ANOTHER_SHA, True),    # a release names its commit; the release gate decides
            ('production', A_SHA[:7], False),
            ('production', A_SHA.upper(), False),
            ('production', 'main', False),
            ('production', '', False),
            ('production', A_SHA + ' ' + ANOTHER_SHA, False),
            ('preprod', '', False),
        ]
        for environment, sha, passes in cases:
            with self.subTest(environment=environment, sha=sha), tempfile.TemporaryDirectory() as tmp:
                done = run_step(job, job['steps'][0], {
                    'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account', 'CF_ACCESS_CLIENT_ID': 'id',
                    'CF_ACCESS_CLIENT_SECRET': 'secret', 'ENVIRONMENT': environment, 'GITHUB_REF': 'refs/heads/main',
                    'GITHUB_REPOSITORY': 'owner/repo', 'SHA': sha, 'GITHUB_SHA': A_SHA, 'VERSION': 'v1.0.0'}, tmp)
                self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)
                if not passes:
                    self.assertIn('::error title=Not deployed::', done.stdout)

    def guard_without(self, environment, *missing):
        """Runs the deploy's Guard on main with every secret set but the `missing` ones, which GitHub gives as ''."""
        job = jobs('deploy.yml')['deploy']
        env = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
               'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret', 'ENVIRONMENT': environment,
               'GITHUB_REF': 'refs/heads/main', 'GITHUB_REPOSITORY': 'owner/repo', 'SHA': A_SHA, 'GITHUB_SHA': A_SHA, 'VERSION': 'v1.0.0',
               **dict.fromkeys(missing, '')}
        with tempfile.TemporaryDirectory() as tmp:
            return run_step(job, job['steps'][0], env, tmp)

    def test_the_deploys_guard_refuses_to_start_without_both_deploy_secrets(self):
        job = jobs('deploy.yml')['deploy']
        self.assertEqual(job['env']['CLOUDFLARE_API_TOKEN'], '${{ secrets.CLOUDFLARE_API_TOKEN }}')
        self.assertEqual(job['env']['CLOUDFLARE_ACCOUNT_ID'], '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}')
        for environment in ('preprod', 'production'):
            for missing in ('CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_ACCOUNT_ID'):
                with self.subTest(environment=environment, missing=missing):
                    self.assertNotEqual(self.guard_without(environment, missing).returncode, 0)

    def test_the_deploys_guard_refuses_pre_prod_without_the_service_token_and_asks_production_for_none(self):
        token = ('CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET')
        for missing in ((token[0],), (token[1],), token):
            with self.subTest(missing=missing):
                refused = self.guard_without('preprod', *missing)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('::error title=Not deployed::CF_ACCESS_CLIENT_ID', refused.stdout)
        self.assertEqual(self.guard_without('production', *token).returncode, 0)

    def test_each_environment_has_its_own_queue(self):
        # the job that writes a database: so one writer of the twin at a time, and one of the live database
        self.assertEqual(jobs('deploy.yml')['deploy']['concurrency'], {'group': 'deploy-${{ inputs.environment }}', 'cancel-in-progress': False})
        self.assertEqual(workflow('r2-upload.yml')['concurrency'], {'group': 'r2-upload-${{ inputs.environment }}', 'cancel-in-progress': False})

    def test_a_merge_deploys_its_own_commit_to_pre_prod_after_the_tests(self):
        ci = jobs('ci.yml')
        self.assertEqual(sorted(ci), ['deploy-preprod', 'test'])
        job = ci['deploy-preprod']
        self.assertEqual(job['needs'], 'test')
        self.assertEqual(job['if'], ON_MERGE)
        self.assertEqual(job['uses'], DEPLOY)
        self.assertEqual(job['with'], {'environment': 'preprod', 'sha': '${{ github.sha }}', 'pending_ok': False})

    def test_every_workflow_that_reaches_cloudflare_checks_the_config_first(self):
        for name in WITH_STEPS:
            checking = [step for _, _, step in steps(name) if tool_action(step) == 'check-env']
            with self.subTest(workflow=name):
                self.assertEqual(len(checking), 1)
                self.assertEqual(checking[0]['with']['path'].split(), ['/elections', '/work/election-atlas'])
                self.assertNotIn('wrangler', checking[0]['with'], 'left to find every tracked Worker config')
                self.assertNotIn('if', checking[0])

    def test_a_deploy_checks_copies_migrates_imports_exports_deploys_confirms_and_then_smoke_checks_in_that_order(self):
        def at(action):
            return index('deploy.yml', 'deploy', lambda step: tool_action(step) == action)

        def runs(*words):
            return index('deploy.yml', 'deploy', lambda step: any(w[:len(words)] == list(words) for w in commands(step.get('run', ''))))
        imports = index('deploy.yml', 'deploy', lambda step: step.get('name') == IMPORT)
        exports, compares = runs('$WRANGLER', 'd1', 'export'), runs('python3', 'backend/d1/export.py')
        assembles = runs('python3', 'backend/build_site.py')
        deploys = runs('$WRANGLER', 'deploy')
        smokes = index('deploy.yml', 'deploy', lambda step: any('backend/smoke.py' in w for w in commands(step.get('run', ''))))
        decides = index('deploy.yml', 'deploy', lambda step: step.get('name') == DECIDE)
        guards = index('deploy.yml', 'deploy', lambda step: step.get('name') == GUARD)
        records = index('deploy.yml', 'deploy', lambda step: step.get('name') == RECORD)
        order = [at('release-gate'), at('check-env'), at('check-access'), decides, guards, at('seed'), at('migrate'), imports, exports,
                 compares, assembles, deploys, at('verify-deploy'), smokes, records]
        self.assertEqual(order, sorted(order))
        self.assertEqual([decides, guards, at('seed'), at('migrate')], list(range(decides, decides + 4)),
                         'the decision, the guard on rows written, the copy and the migrations, with nothing between them')
        self.assertEqual(imports, at('migrate') + 1, 'the import follows the migrations directly: it writes rows for the commit\'s schema')
        d1_steps = [i for i, step in enumerate(jobs('deploy.yml')['deploy']['steps'])
                    if any(word == 'd1' for words in commands(step.get('run', '')) for word in words[1:2] if words[0] == '$WRANGLER')]
        self.assertEqual(d1_steps[:2], [decides, imports], 'a database is first asked by the decision step, which only reads and comes before '
                         'the copy; after the copy and the migrations it is first read by the import')
        compare = [w for w in commands(jobs('deploy.yml')['deploy']['steps'][compares]['run']) if 'backend/d1/export.py' in w][0]
        self.assertEqual(compare[compare.index('--compare') + 1], 'atlas-source/work/election-atlas/data', 'the comparison after the import is against the same data the import read')
        self.assertNotIn('if', jobs('deploy.yml')['deploy']['steps'][compares])
        access = jobs('deploy.yml')['deploy']['steps'][at('check-access')]
        self.assertEqual((access['if'], access['with']['env']), ("env.ENVIRONMENT == 'preprod'", 'preprod'))

    def test_the_tools_actions_are_taken_at_one_exact_version(self):
        self.assertEqual(sorted(path.name for path in WORKFLOWS.iterdir()), sorted(ALL), 'a workflow this test does not read')
        versions = []
        for name in ALL:
            for _, _, step in steps(name):
                uses = step.get('uses', '')
                if uses.startswith('akshaydev17-portfolio-apps/'):
                    versions.append(uses.rpartition('@')[2])
                    with self.subTest(workflow=name, uses=uses):
                        # Three numbers: a moving tag (`v1`), a branch and a bare sha are all refused.
                        self.assertRegex(uses, '^' + re.escape(TOOL) + r'(release-gate|check-env|check-access|seed|migrate|verify-deploy|release-tag|flags-check)@v\d+\.\d+\.\d+$')
        self.assertEqual(len(versions), 12)
        self.assertEqual(len(set(versions)), 1, 'every line names the same version')
        # A floor, and not the number: before v9.0.0 the tool read a store's document from its
        # key alone, which can answer with what the key held before the last write, and the
        # tool requires everything that works on a store to be on v9.0.0 or later. The release
        # gate and the tag step decide from the two release records (README, "Releases").
        self.assertGreaterEqual(int(versions[0][1:].split('.')[0]), 9, 'a version of the tool from before v9.0.0')

    def test_dependabot_watches_the_actions_the_workflows_use(self):
        config = yaml.safe_load((REPO / '.github' / 'dependabot.yml').read_text(encoding='utf-8'))
        self.assertEqual(config['version'], 2)
        # one block: a second for the same ecosystem and directory is not a configuration Dependabot takes
        (block,) = config['updates']
        self.assertEqual((block['package-ecosystem'], block['directory'], block['schedule']), ('github-actions', '/', {'interval': 'daily'}))
        self.assertNotIn('ignore', block)
        self.assertNotIn('allow', block)
        (group,) = block['groups'].values()
        self.assertEqual(sorted(group), ['exclude-patterns', 'patterns'], 'the group takes every kind of upgrade')

        def grouped(name):
            # Dependabot's rule: in the group when a pattern matches, unless an exclude-pattern does; `*` is any text
            matches = lambda patterns: any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)
            return matches(group['patterns']) and not matches(group['exclude-patterns'])
        used = {step['uses'].rpartition('@')[0] for name in ALL for _, _, step in steps(name) if 'uses' in step and not step['uses'].startswith('./')}
        tools = {uses for uses in used if uses.startswith(TOOL)}
        self.assertEqual(len(tools), 8)
        self.assertGreaterEqual(len(used - tools), 3)
        cooldown = block['cooldown']
        self.assertEqual(sorted(cooldown), ['default-days', 'exclude'])
        # written out: a cooldown block without it was seen to leave no action any wait at all
        self.assertEqual(cooldown['default-days'], 3)

        def waits(name):
            return not any(fnmatch.fnmatchcase(name, pattern) for pattern in cooldown['exclude'])
        for uses in sorted(used):
            owner, repo, *path = uses.split('/')
            with self.subTest(uses):
                self.assertEqual(waits(f'{owner}/{repo}'), uses not in tools, 'a new version of the tool, and of nothing else, is offered without the wait')
            # Dependabot names an action by its repository; the name with the directory is held to the same answer
            for name in (f'{owner}/{repo}', uses):
                with self.subTest(name):
                    self.assertEqual(grouped(name), uses not in tools, 'the tool alone stays out of the group, for a pull request of its own')

    def test_the_deploy_builds_tags_and_confirms_the_one_commit_it_was_given(self):
        job = jobs('deploy.yml')['deploy']
        checkouts = [step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@') and 'repository' not in step.get('with', {})]
        self.assertEqual([step['with'] for step in checkouts], [{'ref': '${{ env.SHA }}'}], 'the one checkout of this repository is of the commit')
        deploys = [words for _, words in wrangler('deploy.yml') if words[:1] == ['deploy']]
        self.assertEqual(deploys, [['deploy', '$WRANGLER_ENV', '--tag', '$SHA', '--message', '$SHA']])
        verify = [step for _, _, step in steps('deploy.yml') if tool_action(step) == 'verify-deploy'][0]
        self.assertEqual((verify['with']['env'], verify['with']['sha']), ('${{ env.ENVIRONMENT }}', '${{ env.SHA }}'))
        self.assertNotIn('GITHUB_SHA', ' '.join(word for step in job['steps'][1:] for words in commands(step.get('run', '')) for word in words),
                         'after the Guard no step may reach for the run\'s commit in place of the one it was given')


class TheLiveSiteMovesOnlyByARelease(unittest.TestCase):
    """A merge reaches pre-prod only. The live Worker is deployed by release.yml, for a
    commit the release gate accepts, and the gate sits in the job that deploys."""

    def production_callers(self):
        """(workflow, job name, job) of every job that calls deploy.yml for anything but `preprod`."""
        return [(name, job_name, job) for name in ALL for job_name, job in jobs(name).items()
                if job.get('uses') == DEPLOY and job.get('with', {}).get('environment') != 'preprod']

    def test_every_call_of_the_deploy_is_by_ci_for_pre_prod_or_by_the_release(self):
        calls = sorted((name, job_name, job['with']['environment']) for name in ALL for job_name, job in jobs(name).items() if 'uses' in job)
        self.assertEqual(calls, [('ci.yml', 'deploy-preprod', 'preprod'), ('release.yml', 'production', 'production')])
        for name in ALL:
            for job_name, job in jobs(name).items():
                with self.subTest(workflow=name, job=job_name):
                    self.assertIn(job.get('uses', DEPLOY), (DEPLOY,), 'a job that calls some other workflow')

    def test_nothing_a_push_or_a_pull_request_starts_deploys_the_live_site(self):
        self.assertEqual([(name, job_name) for name, job_name, _ in self.production_callers()], [('release.yml', 'production')])
        for name in ALL:
            started_by = sorted(triggers(name))
            with self.subTest(workflow=name):
                if name == 'ci.yml':
                    self.assertEqual(started_by, ['pull_request', 'push'])
                    self.assertNotIn('production', given(name), 'ci.yml hands a job the live environment')
                elif name == 'deploy.yml':
                    self.assertEqual(started_by, ['workflow_call', 'workflow_dispatch'])
                elif name in (HARVEST, FUND):
                    # the two schedules: neither deploys anything or calls a workflow (TheParliamentHarvestWritesPreProdOnly)
                    self.assertEqual(started_by, ['schedule', 'workflow_dispatch'])
                    self.assertEqual([job_name for job_name, job in jobs(name).items() if 'uses' in job], [])
                else:
                    self.assertEqual(started_by, ['workflow_dispatch'], 'started by hand only')

    def test_a_manual_run_of_the_deploy_offers_pre_prod_only(self):
        manual = triggers('deploy.yml')['workflow_dispatch']['inputs']
        self.assertEqual(sorted(manual), ['copy_live', 'environment', 'pending_ok'])
        self.assertEqual((manual['copy_live']['type'], manual['copy_live']['default']), ('boolean', False),
                         'a person may ask for the copy; by default the job decides')
        self.assertEqual((manual['environment']['type'], manual['environment']['options'], manual['environment']['default']),
                         ('choice', ['preprod'], 'preprod'))
        called = triggers('deploy.yml')['workflow_call']['inputs']
        self.assertEqual(sorted(called), ['environment', 'pending_ok', 'sha', 'version'])
        for name, job_name in (('ci.yml', 'deploy-preprod'), ('release.yml', 'production')):
            self.assertNotIn('copy_live', jobs(name)[job_name]['with'], 'no caller asks for the copy: a merge\'s deploy decides for itself')
        self.assertEqual((called['sha']['type'], called['sha']['required']), ('string', True))
        # a pre-prod deploy has no version; a production one is refused without it (the Guard)
        self.assertEqual((called['version']['type'], called['version']['default']), ('string', ''))

    def test_the_release_is_started_by_hand_with_a_commit_and_deploys_exactly_that_commit(self):
        self.assertEqual(sorted(triggers('release.yml')), ['workflow_dispatch'])
        inputs = triggers('release.yml')['workflow_dispatch']['inputs']
        self.assertEqual(sorted(inputs), ['sha', 'version'])
        for name in ('sha', 'version'):
            self.assertEqual((inputs[name]['type'], inputs[name]['required']), ('string', True), name)
            self.assertNotIn('default', inputs[name], f'{name}: a release names it, each time')
        self.assertEqual(sorted(jobs('release.yml')), ['production', 'tag'])
        job = jobs('release.yml')['production']
        self.assertEqual(job['uses'], DEPLOY)
        self.assertEqual(job['with'], {'environment': 'production', 'sha': '${{ inputs.sha }}', 'version': '${{ inputs.version }}', 'pending_ok': False})
        self.assertEqual(job['secrets'], 'inherit')
        for key in ('if', 'needs'):
            self.assertNotIn(key, job)
        self.assertNotIn('steps', job, 'the job that moves the live site has no step of its own: everything it does is the deploy job')

    def test_the_gate_sits_in_the_job_that_deploys_before_any_step_that_runs_a_file_of_the_commit(self):
        job_steps = jobs('deploy.yml')['deploy']['steps']
        gates = [i for i, step in enumerate(job_steps) if tool_action(step) == 'release-gate']
        self.assertEqual(len(gates), 1)
        gate = job_steps[gates[0]]
        self.assertEqual(gate['if'], "inputs.environment == 'production'", 'an input, which no step can change; a step can change env')
        self.assertNotIn('continue-on-error', gate)
        self.assertEqual(gate['with'], {'sha': '${{ env.SHA }}', 'version': '${{ inputs.version }}',
                                        'cloudflare-api-token': '${{ secrets.CLOUDFLARE_API_TOKEN }}',
                                        'cloudflare-account-id': '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}'},
                         'the commit it is asked about is the commit deployed, and the version is the release\'s own input, which no step can change; '
                         'the repository, the checkout and the Worker config are the action\'s defaults')
        before = job_steps[:gates[0]]
        self.assertEqual([step.get('name') or step['uses'].split('@')[0] for step in before], ['Guard', 'actions/checkout'],
                         'before the gate: the Guard, which runs with nothing checked out, and the checkout of the commit')
        for step in before:
            self.assertNotIn('continue-on-error', step)
        for step in job_steps:
            if step is not gate and step.get('if'):
                self.assertNotIn('production', step['if'], f"{step.get('name')}: a step conditional on production, other than the gate")

    def test_every_job_that_asks_the_gate_may_read_the_deployment_records(self):
        self.assertEqual(jobs('deploy.yml')['deploy']['permissions'], GATE_READS)
        # A called workflow gets no more than its caller grants, so each caller grants what the
        # jobs of deploy.yml ask for between them: the deploy job's two reads, and the alert job's
        # one write.
        asked = {}
        for job in jobs('deploy.yml').values():
            asked.update(job['permissions'])
        self.assertEqual(asked, {**GATE_READS, 'issues': 'write'})
        for name, job_name in (('ci.yml', 'deploy-preprod'), ('release.yml', 'production')):
            with self.subTest(workflow=name):
                self.assertEqual(jobs(name)[job_name]['permissions'], asked)
        for name in ALL:
            self.assertEqual(workflow(name)['permissions'], {'contents': 'read'}, f'{name}: no job gets more by default')

    def test_the_three_tokens_that_may_write_are_the_alert_jobs_the_tag_jobs_and_the_harvests_record_jobs(self):
        """Every job of every workflow reads only, but three: the job that opens the one issue of the guard
        on rows written, the job that tags a release (AReleaseIsTaggedWithItsVersion), and the harvest's job
        that writes a check record on a side branch and the alert issue. The two jobs that call deploy.yml
        are granted the first one's write for it and run no step of their own."""
        writers = {}
        for name in ALL:
            for job_name, job in jobs(name).items():
                wrote = {scope: level for scope, level in job.get('permissions', {}).items() if level != 'read'}
                if wrote:
                    writers[(name, job_name)] = (wrote, 'steps' in job)
        self.assertEqual(writers, {
            ('deploy.yml', ALERT): ({'issues': 'write'}, True),
            ('release.yml', 'tag'): ({'contents': 'write'}, True),
            (HARVEST, 'record'): ({'contents': 'write', 'issues': 'write'}, True),
            (FUND, 'record'): ({'contents': 'write', 'issues': 'write'}, True),
            ('ci.yml', 'deploy-preprod'): ({'issues': 'write'}, False),
            ('release.yml', 'production'): ({'issues': 'write'}, False),
        })
        self.assertEqual(jobs('deploy.yml')[ALERT]['permissions'], {'issues': 'write'}, 'not even the repository\'s contents')


class AReleaseIsTaggedWithItsVersion(unittest.TestCase):
    """A release names its version, vX.Y.Z. Before anything is deployed the release gate refuses a
    version pre-prod's release record does not hold the commit under, and after a deploy that
    succeeded the tool's release-tag step tags the released commit.

    Which versions the gate refuses is the tool's rule, tested there; what is held here is that
    the version a release is started with reaches the gate unchanged, that a release cannot be
    started with none, and that the gate is asked before every other step that reaches Cloudflare.
    Its token may write contents, as only the harvest's record job's may besides. What the step then does
    with it (one annotated tag, one ref pushed without force, never a move) is the tool's too;
    what GitHub lets that token do, only the first release shows
    (docs/adr/0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md)."""

    def test_a_release_started_with_no_version_is_refused_by_the_deploys_guard(self):
        # Asked with no version the gate passes for as long as live's record holds none, which is
        # the case at the first versioned release. So the Guard refuses a release that names none.
        job = jobs('deploy.yml')['deploy']
        guard = job['steps'][0]
        self.assertEqual(guard['env']['VERSION'], '${{ inputs.version }}', 'the input reaches the script as a variable, never as text of the script')
        self.assertNotIn('inputs.', guard['run'])
        env = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account', 'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret',
               'GITHUB_REF': 'refs/heads/main', 'GITHUB_REPOSITORY': 'owner/repo', 'SHA': A_SHA, 'GITHUB_SHA': A_SHA}
        for environment, version, passes in [
            ('production', '', False),
            ('production', 'v1.0.0', True),
            ('preprod', '', True),                  # a pre-prod deploy has no version
            # the Guard asks only that one is given: whether it is a version, and the right one, the gate says
            ('production', '1.0.0', True),
        ]:
            with self.subTest(environment=environment, version=version), tempfile.TemporaryDirectory() as tmp:
                done = run_step(job, guard, {**env, 'ENVIRONMENT': environment, 'VERSION': version}, tmp)
                self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)
                if not passes:
                    self.assertIn('::error title=Not deployed::A release names its version', done.stdout)

    def test_the_version_a_release_is_started_with_is_the_one_the_gate_and_the_tag_step_are_asked_about(self):
        release = jobs('release.yml')
        self.assertEqual(release['production']['with']['version'], '${{ inputs.version }}')
        job_steps = jobs('deploy.yml')['deploy']['steps']
        (gate,) = [step for step in job_steps if tool_action(step) == 'release-gate']
        self.assertEqual(gate['with']['version'], '${{ inputs.version }}')
        (tag,) = [step for step in release['tag']['steps'] if tool_action(step) == 'release-tag']
        self.assertEqual(tag['with']['version'], '${{ inputs.version }}')
        # One text from the run's input to both steps. No step works a version out, and no script
        # is handed one but the Guard, through its environment.
        for name in ('release.yml', 'deploy.yml'):
            for _, _, step in steps(name):
                with self.subTest(workflow=name, step=step.get('name')):
                    self.assertNotIn('inputs.version', step.get('run', ''))
                    if tool_action(step) not in ('release-gate', 'release-tag') and step.get('name') != 'Guard':
                        self.assertNotIn('inputs.version', json.dumps(step))

    def test_the_gate_is_asked_before_every_other_step_that_reaches_cloudflare_or_runs_the_commit(self):
        # So a version pre-prod's record does not hold stops the release with the live site untouched:
        # nothing is exported, built, copied or deployed before the gate has passed.
        job_steps = jobs('deploy.yml')['deploy']['steps']
        (at,) = [i for i, step in enumerate(job_steps) if tool_action(step) == 'release-gate']
        for i, step in enumerate(job_steps):
            if tool_action(step) not in (None, 'release-gate') or any(words[:1] == ['$WRANGLER'] for words in commands(step.get('run', ''))):
                self.assertLess(at, i, step.get('name'))
        self.assertEqual([step.get('name') or step['uses'].split('@')[0] for step in job_steps[:at]], ['Guard', 'actions/checkout'])
        # and the tag is made only by a run whose deploy job, the gate included, succeeded
        self.assertEqual(jobs('release.yml')['tag']['needs'], 'production')

    def test_the_tag_job_runs_only_after_a_deploy_that_succeeded_and_tags_the_commit_that_was_released(self):
        job = jobs('release.yml')['tag']
        self.assertEqual(job['needs'], 'production')
        # no condition of its own: GitHub then runs it only when the job it needs succeeded
        self.assertNotIn('if', job)
        self.assertEqual(job['environment'], 'production', 'where the deploy token is')
        self.assertEqual([step.get('uses', '').split('@')[0] for step in job['steps']],
                         ['actions/checkout', 'actions/setup-node', TOOL + 'release-tag'],
                         'the checkout, Node and the tool\'s step, which is last; no script of this repository\'s')
        for step in job['steps']:
            self.assertNotIn('run', step, 'the job that may write runs no file of the commit')
            self.assertNotIn('if', step)
            self.assertNotIn('continue-on-error', step)
        checkout, _, tag = job['steps']
        self.assertEqual(checkout['with'], {'ref': '${{ inputs.sha }}', 'fetch-depth': 0},
                         'the released commit, with main and every tag: the step asks whether the commit is on origin/main')
        self.assertEqual(tag['with'], {'sha': '${{ inputs.sha }}', 'version': '${{ inputs.version }}',
                                       'cloudflare-api-token': '${{ secrets.CLOUDFLARE_API_TOKEN }}',
                                       'cloudflare-account-id': '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}'},
                         'the commit and the version are the release\'s own inputs; the repository and the checkout are the action\'s defaults')
        # the commit tagged is the commit deployed
        self.assertEqual(tag['with']['sha'], jobs('release.yml')['production']['with']['sha'])

    def test_only_the_tag_job_and_the_harvests_record_job_may_write_contents_and_the_tag_job_nothing_else(self):
        writers = {(name, job_name): job['permissions'] for name in ALL for job_name, job in jobs(name).items()
                   if any(level != 'read' for level in job.get('permissions', {}).values())}
        self.assertEqual(writers, {
            ('release.yml', 'tag'): {'contents': 'write'},
            (HARVEST, 'record'): {'contents': 'write', 'issues': 'write'},
            (FUND, 'record'): {'contents': 'write', 'issues': 'write'},
            # the alert of the guard on rows written, and the two calls of deploy.yml that grant it that
            ('deploy.yml', ALERT): {'issues': 'write'},
            ('ci.yml', 'deploy-preprod'): {**GATE_READS, 'issues': 'write'},
            ('release.yml', 'production'): {**GATE_READS, 'issues': 'write'},
        })
        for name in ALL:
            self.assertNotIn('write', values(workflow(name)['permissions']), f'{name}: a default that writes')
            for _, _, step in steps(name):
                if tool_action(step) == 'release-tag':
                    self.assertEqual(name, 'release.yml')
        self.assertEqual([tool_action(step) for _, _, step in steps('release.yml') if tool_action(step)], ['release-tag'])

    def test_no_step_of_this_repository_makes_moves_or_pushes_a_tag(self):
        # The tool's step is the only thing that tags: no workflow script runs git to tag or push.
        for name in ALL:
            for _, _, step in steps(name):
                for words in commands(step.get('run', '')):
                    if words[:1] == ['git']:
                        with self.subTest(workflow=name, step=step.get('name')):
                            self.assertFalse({'tag', 'push', 'update-ref'} & set(words), ' '.join(words))


class TheLiveDatabaseIsWrittenOnlyBehindTheReleaseGate(unittest.TestCase):
    """A release writes the live database: the commit's pending migrations, then the documents
    it lists and the database lacks. Both come after the release gate, in the job the gate is
    in: the commit is on main, and pre-prod, which ran the same two steps on a copy of the live
    database when it deployed, is running it now."""

    def test_the_gate_comes_before_every_step_that_can_write(self):
        job_steps = jobs('deploy.yml')['deploy']['steps']
        gate = index('deploy.yml', 'deploy', lambda step: tool_action(step) == 'release-gate')
        self.assertEqual(job_steps[gate]['if'], "inputs.environment == 'production'")
        self.assertNotIn('continue-on-error', job_steps[gate])
        writes = [i for i, step in enumerate(job_steps) if can_write(step)]
        self.assertEqual([job_steps[i]['name'] for i in writes], [SEED, MIGRATE, IMPORT, NATIONAL, RECORD])
        self.assertLess(gate, min(writes))
        for step in job_steps[gate + 1:min(writes)]:
            self.assertNotIn('continue-on-error', step, step.get('name'))

    def test_the_config_is_checked_before_any_step_that_can_write(self):
        checks = index('deploy.yml', 'deploy', lambda step: tool_action(step) == 'check-env')
        first = index('deploy.yml', 'deploy', lambda step: step.get('name') == SEED)
        self.assertLess(checks, first)

    def test_a_release_is_the_only_call_for_production_and_is_started_only_by_hand(self):
        calls = [(name, job_name) for name in ALL for job_name, job in jobs(name).items()
                 if job.get('uses') == DEPLOY and job['with']['environment'] != 'preprod']
        self.assertEqual(calls, [('release.yml', 'production')])
        self.assertEqual(sorted(triggers('release.yml')), ['workflow_dispatch'])
        self.assertEqual(triggers('deploy.yml')['workflow_dispatch']['inputs']['environment']['options'], ['preprod'],
                         'a manual run of the deploy cannot ask for the live database')

    def test_the_import_is_of_the_released_commit_and_its_data_files(self):
        job = jobs('deploy.yml')['deploy']
        importing = index('deploy.yml', 'deploy', lambda step: step.get('name') == IMPORT)
        before = job['steps'][:importing]
        checkouts = [step for step in before if step.get('uses', '').startswith('actions/checkout@')]
        self.assertEqual([step['with'].get('ref') for step in checkouts], ['${{ env.SHA }}', '${{ steps.src.outputs.commit }}'],
                         'the commit being deployed, then the data commit that commit pins')
        self.assertEqual(checkouts[1]['with']['path'], 'atlas-source')
        self.assertEqual(checkouts[1]['with']['repository'], '${{ steps.src.outputs.repo }}')
        self.assertIn('src', [step.get('id') for step in job['steps'][:job['steps'].index(checkouts[1])]], 'the pin is read before its commit is checked out')
        (ingest,) = [words for words in commands(job['steps'][importing]['run']) if 'd1/ingest.py' in words]
        self.assertEqual(job['steps'][importing]['working-directory'], 'backend')
        self.assertEqual(ingest[ingest.index('--data') + 1], '../atlas-source/work/election-atlas/data')
        self.assertEqual(ingest[ingest.index('--day') + 1], 'all', 'every document the commit lists, not one import day')
        self.assertEqual(ingest[ingest.index('--skip-present') + 1], '$work/present.txt')
        self.assertNotIn('--inputs', ingest, 'countries/IN/inputs of the commit is laid over the pinned data, the script\'s default')
        self.assertNotIn('--years', ingest)

    def test_the_data_commit_is_the_one_the_checkout_pins(self):
        job = jobs('deploy.yml')['deploy']
        (pin,) = [step for step in job['steps'] if step.get('id') == 'src']
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            (checkout / 'backend').mkdir()
            output = checkout / 'output'
            for repository, commit in (('an-owner/a-repository', 'a' * 40), ('another-owner/another', 'b' * 40)):
                with self.subTest(repository=repository):
                    (checkout / 'backend' / 'atlas-source.json').write_text(json.dumps({'repository': repository, 'commit': commit}))
                    output.write_text('')
                    done = run_step(job, pin, {'GITHUB_OUTPUT': str(output)}, checkout / pin.get('working-directory', '.'))
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertEqual(output.read_text().splitlines(), [f'repo={repository}', f'commit={commit}'])


def wrangler_stand_in(path):
    """Writes a stand-in for `npx --yes wrangler@<version> d1 …` to `path`: each database is a local
    SQLite file under $STUB_D1, named for it, and every call is appended to $STUB_D1/calls.jsonl.

    What it models of wrangler 4.151.1 and D1 is only what the import step depends on: `execute
    --json --command` answers one statement as a list of one object with `results` and `success`;
    `execute --file` runs the whole file or none of it (wrangler's own note on a file import: "if the
    execution fails to complete, your DB will return to its original state") and prints D1's rows
    read and written; `time-travel info` prints a bookmark. STUB_ANSWER replaces the answer to a
    SELECT, STUB_EXIT its exit code (with STUB_ONLY, only for a command that has that text among
    its words); STUB_IMPORT_FAILS makes a file import fail with nothing written;
    STUB_BOOKMARK_FAILS makes the bookmark unreadable. A SELECT's rows are answered under their
    column names, and one SQLite refuses as wrangler answers it with --json: an `error` object
    and exit 1."""
    path.write_text(r"""#!/usr/bin/env python3
import json, os, sqlite3, sys
from pathlib import Path

args = sys.argv[1:]
assert args[0] == '--yes' and args[1].startswith('wrangler@'), args
words = args[2:]
state = Path(os.environ['STUB_D1'])
with (state / 'calls.jsonl').open('a') as calls:
    calls.write(json.dumps(words) + '\n')
if words[0] == 'r2':
    assert words[1] == 'object' and '--remote' in words, words
    stored = state / 'r2' / words[3]
    if words[2] == 'get':
        if not stored.exists():
            sys.exit(1)
        sys.stdout.buffer.write(stored.read_bytes())
    else:
        assert words[2] == 'put', words
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_bytes(Path(words[words.index('--file') + 1]).read_bytes())
    sys.exit(0)
assert words[0] == 'd1', words
if words[1] == 'time-travel':
    if os.environ.get('STUB_BOOKMARK_FAILS'):
        sys.exit(1)
    print("The current bookmark is 'a-stand-in-bookmark'")
    sys.exit(0)
assert words[1] == 'execute' and '--remote' in words, words
database = state / (words[2] + '.sqlite')
assert database.exists(), f'no database named {words[2]}'
if '--file' in words:
    if os.environ.get('STUB_IMPORT_FAILS'):
        print('Executed 3 queries (41 rows read, 97 rows written)')
        print('[ERROR] D1 reset before execute completed!')
        sys.exit(1)
    con = sqlite3.connect(database)
    con.execute('PRAGMA foreign_keys = ON')
    try:
        con.executescript('BEGIN;\n' + Path(words[words.index('--file') + 1]).read_text(encoding='utf-8') + '\nCOMMIT;')
    except sqlite3.Error as error:
        if con.in_transaction:
            con.rollback()
        print(f'[ERROR] {error}')
        sys.exit(1)
    print('Executed 9 queries in 1.00ms (4321 rows read, 8765 rows written)')
    sys.exit(0)
if 'STUB_ANSWER' in os.environ and os.environ.get('STUB_ONLY', '') in ' '.join(words):
    print(os.environ['STUB_ANSWER'])
    sys.exit(int(os.environ.get('STUB_EXIT', '0')))
try:
    cursor = sqlite3.connect(database).execute(words[words.index('--command') + 1])
    rows = [dict(zip([column[0] for column in cursor.description], row)) for row in cursor]
except sqlite3.Error as error:
    print(json.dumps({'error': {'text': str(error)}}))
    sys.exit(1)
print(json.dumps([{'results': rows, 'success': True, 'meta': {'rows_read': len(rows), 'rows_written': 0}}]))
""", encoding='utf-8')
    path.chmod(0o755)


class TheImport(unittest.TestCase):
    """The deploy's import step, run as the runner runs it (`bash -e`), in a copy of the files it
    uses, with the real backend/d1/ingest.py over a real excerpt of published data, and a stand-in
    for wrangler over local SQLite databases (wrangler_stand_in).

    Shown here: which documents it imports, that a second run imports nothing, that for
    these documents (an assembly pair and a Lok Sabha file) the database then holds what one built
    from nothing holds, that each refusal comes before the one command that writes, and what it
    prints. Not shown here: that equality for cabinets and by-elections, whose rows can depend on
    which documents arrive together (docs/adr/0006); and anything D1 or wrangler does (that a failed
    file import leaves the database as it was is wrangler's statement, which the stand-in only
    repeats)."""

    PAIR = ['results/ac/IN-CT/2023-detail.json', 'results/ac/IN-CT/2023.json']
    LOK_SABHA = 'results/ls/1980.json'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / 'checkout'
        # the files of a commit the step runs or reads, and no import input of its own (countries/IN/inputs)
        for rel in ('backend/d1/ingest.py', 'backend/migrations', 'harvest', 'countries/IN/sources.json'):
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
        wrangler_stand_in(self.root / 'bin' / 'npx')
        self.job, self.step = named('deploy.yml', IMPORT)
        self.settings = workflow('deploy.yml')['env']

    def lists(self, *, pair=True, lok_sabha=True, into=None):
        """Writes the data a commit lists: the Chhattisgarh 2023 pair, the Lok Sabha 1980 file, or both."""
        data = into or self.data
        if data.exists():
            shutil.rmtree(data)
        d1_fixture.fixture(data)
        regions = json.loads((data / 'regions.json').read_text(encoding='utf-8'))
        regions['regions'].append({'code': 'IN-JK', 'name': 'Jammu and Kashmir', 'type': 'ut'})
        d1_fixture.write(data, 'regions.json', regions)
        if lok_sabha:
            d1_fixture.write(data, self.LOK_SABHA, d1_fixture.ls_1980({'IN-JK': d1_fixture.LS_1980_JK}))
        if not pair:
            for rel in self.PAIR:
                (data / rel).unlink()
        return data

    def ingest(self, data, out, *extra):
        return subprocess.run([sys.executable, str(self.checkout / 'backend' / 'd1' / 'ingest.py'), '--data', str(data), '--day', 'all',
                               '--out', str(out), *extra], capture_output=True, text=True)

    def database(self, name, **holding):
        """A database at the commit's schema that holds the documents `holding` selects (none: only the schema)."""
        path = self.state / f'{name}.sqlite'
        con = sqlite3.connect(path)
        d1_migrations.apply_all(con)
        if holding:
            data = self.lists(into=self.root / f'held-by-{name}', **holding)
            done = self.ingest(data, self.root / f'{name}.sql')
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            d1_migrations.load(con, self.root / f'{name}.sql')
        con.close()
        return path

    def run_import(self, database=TWIN, flag='--env preprod', **more):
        (self.state / 'calls.jsonl').write_text('')
        runner_temp = self.root / 'runner-temp'
        runner_temp.mkdir(exist_ok=True)
        output = self.root / 'import-output'
        output.write_text('')
        env = {'PATH': f"{self.root / 'bin'}:{os.environ['PATH']}", 'WRANGLER': self.settings['WRANGLER'],
               'D1_DATABASE': database, 'WRANGLER_ENV': flag,
               'RUNNER_TEMP': str(runner_temp), 'STUB_D1': str(self.state), 'GITHUB_OUTPUT': str(output), **more}
        done = run_step(self.job, self.step, env, self.checkout / self.step['working-directory'])
        self.outputs = dict(line.split('=', 1) for line in output.read_text().splitlines())
        calls = [json.loads(line) for line in (self.state / 'calls.jsonl').read_text().splitlines()]
        return done, calls

    @staticmethod
    def rows(path):
        """Every row of every table of a database, for comparing two of them."""
        con = sqlite3.connect(path)
        tables = [name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        found = {table: sorted(map(repr, con.execute(f'SELECT * FROM "{table}"'))) for table in tables}
        con.close()
        return found

    def assertNothingWritten(self, calls):
        self.assertEqual([words for words in calls if '--file' in words], [], 'the command that writes was run')

    def assertNoFigure(self, done):
        """The step printed no number: nothing counted in the database (documents held, documents or
        rows to write, rows D1 read or wrote) reaches the log."""
        self.assertNotRegex(done.stdout + done.stderr, r'\d', 'a figure in what the step printed')

    def test_it_imports_the_documents_the_commit_lists_and_the_database_lacks_and_no_other(self):
        for holding, missing in (({'pair': False}, self.PAIR), ({'lok_sabha': False}, [self.LOK_SABHA])):
            with self.subTest(missing=missing):
                twin = self.database(TWIN, **holding)
                self.lists()
                before = self.rows(twin)
                done, calls = self.run_import()
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(done.stdout.splitlines()[-1], f'documents imported: yes (into {TWIN})')
                self.assertEqual(self.outputs, {'imported': 'yes'})
                written = [words for words in calls if '--file' in words]
                self.assertEqual(len(written), 1)
                sql = Path(written[0][written[0].index('--file') + 1]).read_text(encoding='utf-8')
                self.assertEqual(sorted(re.findall(r"^\('(results/[^']+)', '[a-z-]+', ", sql, re.M)), sorted(missing),
                                 'the document rows written are the missing documents\'')
                after = self.rows(twin)
                for table, rows in before.items():
                    self.assertLessEqual(set(rows), set(after[table]), f'{table}: a row the database held was changed or removed')
                # what the database holds now is what one built from nothing with every document holds
                whole = self.database('built-from-nothing', pair=True, lok_sabha=True)
                self.assertEqual(after, self.rows(whole))
                files = d1_export.export(twin)
                self.assertEqual(sorted(files), sorted(self.PAIR + [self.LOK_SABHA]))
                self.assertEqual(set(d1_export.compare(files, self.data).values()), {'bytes'}, 'the comparison the deploy runs next')
                twin.unlink()
                whole.unlink()

    def test_a_second_run_imports_nothing_and_changes_nothing(self):
        twin = self.database(TWIN, pair=False)
        self.lists()
        first, _ = self.run_import()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        held = self.rows(twin)
        for _ in range(2):
            done, calls = self.run_import()
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(done.stdout.splitlines(), [f'documents imported: none needed ({TWIN} holds every document this commit lists)'])
            self.assertEqual(done.stderr, '')
            self.assertEqual(self.outputs, {'imported': 'no'})
            self.assertNothingWritten(calls)
            self.assertEqual([words[:2] for words in calls], [['d1', 'execute']], 'one read: the list of documents held')
            self.assertEqual(self.rows(twin), held)

    def test_a_database_that_holds_nothing_gets_every_document(self):
        twin = self.database(TWIN)
        self.lists()
        done, _ = self.run_import()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.rows(twin), self.rows(self.database('built-from-nothing', pair=True, lok_sabha=True)))

    def test_it_is_the_same_step_for_the_live_database_and_runs_under_the_names_it_is_given(self):
        said = {}
        for database, flag in ((TWIN, '--env preprod'), (LIVE_DATABASE, '')):
            path = self.database(database, pair=False)
            self.lists()
            done, calls = self.run_import(database, flag)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            environment = ['--env', 'preprod'] if flag else []
            for words in calls:
                at = 3 if words[1] == 'time-travel' else 2
                self.assertEqual(words[at:at + 1 + len(environment)], [database, *environment], 'the database and the environment the step was given')
                self.assertEqual('--remote' in words, words[1] == 'execute')
            self.assertEqual([words[:2] for words in calls], [['d1', 'execute'], ['d1', 'time-travel'], ['d1', 'execute']])
            said[database] = (done.stdout.replace(database, '<database>'), [[w for w in words if w not in (database, '--env', 'preprod')] for words in calls],
                              self.rows(path))
        self.assertEqual(said[TWIN], said[LIVE_DATABASE], 'the two runs differ in the names they were given and in nothing else')

    def test_it_prints_the_restore_point_before_it_writes_and_no_figure_at_all(self):
        self.database(TWIN, pair=False)
        self.lists()
        done, calls = self.run_import()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["The current bookmark is 'a-stand-in-bookmark'", f'documents imported: yes (into {TWIN})'])
        self.assertEqual(done.stderr, '')
        self.assertNoFigure(done)
        self.assertEqual(calls[1][:3], ['d1', 'time-travel', 'info'])
        self.assertLess(1, [i for i, words in enumerate(calls) if '--file' in words][0], 'the bookmark is read before the write')
        # the plan and wrangler's own output hold counts: they are kept in the runner's temporary directory and not printed
        kept = self.root / 'runner-temp' / 'atlas-import'
        self.assertIn('estimated rows written', (kept / 'plan.txt').read_text())
        self.assertIn('left out, already in D1', (kept / 'plan.txt').read_text())
        self.assertIn('rows written', (kept / 'import.log').read_text())
        done, _ = self.run_import()
        self.assertNoFigure(done)

    def test_a_bookmark_that_cannot_be_read_is_a_warning_and_the_import_goes_on(self):
        self.database(TWIN, pair=False)
        self.lists()
        done, calls = self.run_import(STUB_BOOKMARK_FAILS='1')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([line.split('::')[1] for line in done.stdout.splitlines()[:-1]], ['warning'])
        self.assertIn('--timestamp', done.stdout)
        self.assertEqual(done.stdout.splitlines()[-1], f'documents imported: yes (into {TWIN})')

    def test_a_record_that_fails_validation_is_refused_before_anything_is_written_and_the_reason_is_printed(self):
        twin = self.database(TWIN, pair=False)
        self.lists()
        for rel in self.PAIR:
            doc = json.loads((self.data / rel).read_text(encoding='utf-8'))
            doc['provenance'] = 'synthetic'
            d1_fixture.write(self.data, rel, doc)
        held = self.rows(twin)
        done, calls = self.run_import()
        self.assertNotEqual(done.returncode, 0)
        self.assertNothingWritten(calls)
        self.assertEqual(self.rows(twin), held)
        self.assertIn('validate: refusing to import', done.stdout)
        self.assertIn(self.PAIR[0], done.stdout)
        self.assertIn("::error title=Nothing imported::backend/d1/ingest.py refused the commit's data", done.stdout)
        self.assertNotIn('documents imported', done.stdout)

    def test_a_list_of_documents_that_cannot_be_read_stops_the_run_and_is_never_read_as_an_empty_database(self):
        twin = self.database(TWIN, pair=False)
        self.lists()
        held = self.rows(twin)
        unreadable = {
            'nothing printed': ('', 0), 'an error': ('{"error": {"text": "no such table: document"}}', 1),
            'an error and exit 0': ('{"error": {"text": "no such table: document"}}', 0),
            'a failed statement': ('[{"results": [], "success": false}]', 0), 'no statement': ('[]', 0),
            'two statements': ('[{"results": [], "success": true}, {"results": [], "success": true}]', 0),
            'no results': ('[{"success": true}]', 0), 'not JSON': ('Unauthorized', 0),
            'a good answer and a failed command': ('[{"results": [], "success": true}]', 1),
        }
        for what, (answer, code) in unreadable.items():
            with self.subTest(what):
                done, calls = self.run_import(STUB_ANSWER=answer, STUB_EXIT=str(code))
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertEqual([words[:2] for words in calls], [['d1', 'execute']], 'nothing after the question')
                self.assertNothingWritten(calls)
                self.assertEqual(self.rows(twin), held)
                self.assertNotIn('documents imported', done.stdout)
                self.assertIn('::error title=Nothing imported::', done.stdout, 'a run that stops says why')
                self.assertIn('The database was not touched.', done.stdout)
                # wrangler's own error text is shown when its command failed, and only then
                self.assertEqual('no such table: document' in done.stdout, what == 'an error')
        # the same answer, well formed, of a database that does hold nothing, is taken as that
        empty = self.database(LIVE_DATABASE)
        done, calls = self.run_import(LIVE_DATABASE, '', STUB_ANSWER='[{"results": [], "success": true, "meta": {}}]')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(self.rows(empty)['document']), 3)

    def test_an_import_that_fails_leaves_the_job_red_and_a_second_run_finishes_it(self):
        twin = self.database(TWIN, pair=False)
        self.lists()
        held = self.rows(twin)
        done, calls = self.run_import(STUB_IMPORT_FAILS='1')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(len([words for words in calls if '--file' in words]), 1)
        self.assertNotIn('documents imported', done.stdout)
        self.assertEqual(self.outputs, {})
        self.assertIn('[ERROR] D1 reset before execute completed!', done.stdout, 'wrangler\'s reason is printed')
        self.assertNotIn('rows written', done.stdout, 'and its count of rows is not')
        self.assertTrue(done.stdout.splitlines()[-1].startswith('::error title=Import failed::'))
        self.assertEqual(self.rows(twin), held, 'the stand-in fails as wrangler says a file import fails: with nothing written')
        done, _ = self.run_import()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines()[-1], f'documents imported: yes (into {TWIN})')
        done, calls = self.run_import()
        self.assertEqual(done.stdout.splitlines(), [f'documents imported: none needed ({TWIN} holds every document this commit lists)'])
        self.assertNothingWritten(calls)

    def test_a_document_the_database_holds_and_the_commit_changed_is_not_imported_and_the_comparison_fails(self):
        """Unsupported, and held here so that it stays loud: a document is known by its path."""
        twin = self.database(TWIN)
        self.lists()
        first, _ = self.run_import()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        held = self.rows(twin)
        changed = json.loads((self.data / self.LOK_SABHA).read_text(encoding='utf-8'))
        changed['note'] = 'Published result, with a corrected note.'
        d1_fixture.write(self.data, self.LOK_SABHA, changed)
        done, calls = self.run_import()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), [f'documents imported: none needed ({TWIN} holds every document this commit lists)'])
        self.assertNothingWritten(calls)
        self.assertEqual(self.rows(twin), held)
        verdicts = d1_export.compare(d1_export.export(twin), self.data)
        self.assertEqual(verdicts[self.LOK_SABHA], 'DIFFERENT')
        self.assertEqual({verdicts[rel] for rel in self.PAIR}, {'bytes'})

    def test_a_document_the_database_holds_and_the_commit_does_not_list_fails_the_comparison(self):
        """The live database after a release imported, read by a commit from before the documents were
        added (a revert of them, or an older commit): nothing is removed, and the deploy's comparison
        refuses the commit."""
        twin = self.database(TWIN, pair=True, lok_sabha=True)
        self.lists(lok_sabha=False)
        held = self.rows(twin)
        done, calls = self.run_import()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNothingWritten(calls)
        self.assertEqual(self.rows(twin), held)
        self.assertEqual(d1_export.compare(d1_export.export(twin), self.data)[self.LOK_SABHA], 'DIFFERENT (no committed file)')


class TheNationalImport(unittest.TestCase):
    """The pre-prod deploy's national step, run as the runner runs it, in a copy of the files it
    uses, over local SQLite and the stand-in for wrangler, its R2 bucket a directory.

    The record is the committed excerpt of the United Kingdom's 2024 record with its `excerpt`
    mark taken off, since the step accepts no excerpt, and the manifest names those bytes. The
    harvester is stood in for by a script, so no official host is asked. Nothing here shows
    that D1, R2 or a publisher's host answers as the stand-ins do."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / 'checkout'
        for rel in ('backend/national_store.py', 'backend/d1/ingest.py', 'backend/d1/ingest_national.py', 'backend/migrations',
                    'harvest', 'countries/IN/sources.json', 'countries/GB/sources.json'):
            target = self.checkout / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if (REPO / rel).is_dir():
                shutil.copytree(REPO / rel, target, ignore=shutil.ignore_patterns('__pycache__'))
            else:
                shutil.copy(REPO / rel, target)
        fixtures = REPO / 'countries' / 'GB' / 'tests' / 'fixtures'
        manifest = json.loads((fixtures / 'manifest.json').read_text(encoding='utf-8'))
        (entry,) = manifest['records']
        record = json.loads((fixtures / 'bucket' / entry['key']).read_text(encoding='utf-8'))
        del record['excerpt']
        self.raw = (json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        digest = hashlib.sha256(self.raw).hexdigest()
        entry.update(sha256=digest, size=len(self.raw), key=f'national-records/{digest}.json')
        self.path, self.key = entry['path'], entry['key']
        inputs = self.checkout / 'countries' / 'GB' / 'inputs'
        inputs.mkdir(parents=True)
        (inputs / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')

        self.state = self.root / 'd1'
        self.state.mkdir()
        con = sqlite3.connect(self.state / f'{TWIN}.sqlite')
        d1_migrations.apply_all(con)
        con.close()
        (self.root / 'bin').mkdir()
        wrangler_stand_in(self.root / 'bin' / 'npx')
        self.job, self.step = named('deploy.yml', NATIONAL)
        self.bucket = names_of('preprod')['R2_BUCKET']

    def harvester(self, *, answers):
        script = self.checkout / 'countries' / 'GB' / 'harvest' / 'commons.py'
        script.parent.mkdir(parents=True, exist_ok=True)
        if not answers:
            script.write_text('raise SystemExit("fetch failed: HTTP 403")\n', encoding='utf-8')
            return
        (self.root / 'rebuilt.json').write_bytes(self.raw)
        script.write_text('import shutil, sys\nfrom pathlib import Path\n'
                          'out = Path(sys.argv[sys.argv.index("--out") + 1])\nout.mkdir(parents=True)\n'
                          f'shutil.copy({str(self.root / "rebuilt.json")!r}, out / {self.key.split("/")[-1]!r})\n', encoding='utf-8')

    def run_national(self, **more):
        (self.state / 'calls.jsonl').write_text('')
        runner_temp = self.root / 'runner-temp'
        (runner_temp / 'atlas-import').mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.state / f'{TWIN}.sqlite')
        # what the step before this one listed
        (runner_temp / 'atlas-import' / 'present.txt').write_text(''.join(p + '\n' for (p,) in con.execute('SELECT path FROM document')))
        con.close()
        shutil.rmtree(runner_temp / 'atlas-national', ignore_errors=True)
        output = self.root / 'output'
        output.write_text('')
        env = {'PATH': f"{self.root / 'bin'}:{os.environ['PATH']}", 'WRANGLER': workflow('deploy.yml')['env']['WRANGLER'],
               'D1_DATABASE': TWIN, 'WRANGLER_ENV': '--env preprod', 'R2_BUCKET': self.bucket,
               'RUNNER_TEMP': str(runner_temp), 'STUB_D1': str(self.state), 'GITHUB_OUTPUT': str(output), **more}
        done = run_step(self.job, self.step, env, self.checkout / self.step['working-directory'])
        self.outputs = dict(line.split('=', 1) for line in output.read_text().splitlines())
        return done, [json.loads(line) for line in (self.state / 'calls.jsonl').read_text().splitlines()]

    def documents(self):
        con = sqlite3.connect(self.state / f'{TWIN}.sqlite')
        found = [p for (p,) in con.execute('SELECT path FROM document')]
        con.close()
        return found

    def test_a_record_the_bucket_lacks_is_rebuilt_put_there_and_imported_and_a_second_run_does_nothing(self):
        self.harvester(answers=True)
        done, calls = self.run_national()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((self.state / 'r2' / self.bucket / self.key).read_bytes(), self.raw)
        self.assertEqual(self.documents(), [self.path])
        self.assertEqual(self.outputs, {'imported': 'yes'})
        done, calls = self.run_national()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, [], 'no bucket and no database is asked when the twin holds every record')
        self.assertEqual(self.outputs, {})

    def test_a_record_the_bucket_holds_is_imported_without_the_official_host(self):
        self.harvester(answers=False)
        stored = self.state / 'r2' / self.bucket / self.key
        stored.parent.mkdir(parents=True)
        stored.write_bytes(self.raw)
        done, calls = self.run_national()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.documents(), [self.path])
        self.assertEqual([words for words in calls if words[:3] == ['r2', 'object', 'put']], [])

    def test_a_record_that_cannot_be_brought_is_a_warning_nothing_is_imported_and_the_twin_is_not_recorded(self):
        self.harvester(answers=False)
        done, calls = self.run_national()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('::warning title=National records not imported::', done.stdout)
        self.assertEqual(self.outputs, {'complete': 'no'})
        self.assertEqual([words for words in calls if words[0] == 'd1'], [])
        self.assertEqual(self.documents(), [])

    def test_an_import_that_fails_leaves_the_job_red(self):
        self.harvester(answers=True)
        done, _calls = self.run_national(STUB_IMPORT_FAILS='1')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.documents(), [])
        self.assertNotRegex(done.stdout, r'rows (read|written)')


class TheProvenanceGateAskedOfD1(unittest.TestCase):
    """The step run as the runner runs it, with a stand-in for wrangler that gives an answer of D1's shape."""

    def test_it_prints_the_gates_result_and_nothing_else_of_the_answer_which_it_keeps_for_the_report(self):
        job, step = named('deploy.yml', ASKED_OF_D1)
        for found in (0, 3):
            with self.subTest(not_published=found), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for directory in ('bin', 'backend'):
                    (root / directory).mkdir()
                wrangler_stand_in(root / 'bin' / 'npx')
                sqlite3.connect(root / f'{TWIN}.sqlite').close()
                answer = [{'results': [{'not_published': found}], 'success': True,
                           'meta': {'served_by_colo': 'SIN', 'timings': {'sql_duration_ms': 2.6217}, 'duration': 2.6217, 'changes': 0,
                                    'size_after': 6332416, 'rows_read': 13819, 'rows_written': 0}}]
                done = run_step(job, step, {'PATH': f"{root / 'bin'}:{os.environ['PATH']}", 'WRANGLER': workflow('deploy.yml')['env']['WRANGLER'],
                                            'D1_DATABASE': TWIN, 'WRANGLER_ENV': '--env preprod', 'STUB_D1': str(root),
                                            'STUB_ANSWER': json.dumps(answer)}, root / step['working-directory'])
                self.assertEqual((done.stdout, done.stderr), (f'not published: {found}\n', ''))
                self.assertEqual(done.returncode, 0 if found == 0 else 1)
                self.assertEqual(json.loads((root / 'd1-gate.json').read_text()), answer, 'whole, for backend/d1/rows_read.py')


class TheSwitches(unittest.TestCase):
    """flags.json is checked against the code on every pull request, and no workflow writes a switch store.

    A store is written by the tool's commands alone, run by hand: a flip, with the owner's recorded
    word for a live switch, and the record of a release and its notes
    (docs/adr/0004-feature-switches-read-through-openfeature-and-a-public-release-notes-page.md).
    Two of the tool's steps read the stores' release records: the release gate, before the
    deploy, and the release's tag step after it (AReleaseIsTaggedWithItsVersion)."""

    @staticmethod
    def loads_the_worker(step):
        """Whether the step runs or bundles the Worker's code, and so needs its dependencies."""
        run = step.get('run', '')
        return any(word in run for word in ('backend/src/', 'test:landing', 'test:shell', 'test:flags', 'test:notes', 'test:rollout', 'test:smoke', 'test:config', 'deploy'))

    def test_every_pull_request_checks_the_declaration_against_the_code_with_no_token(self):
        test = jobs('ci.yml')['test']
        checking = [step for step in test['steps'] if tool_action(step) == 'flags-check']
        self.assertEqual(len(checking), 1)
        (step,) = checking
        # nothing handed to it: it reads the checkout it runs in, and the job holds no secret
        self.assertEqual(sorted(step), ['name', 'uses'])
        self.assertNotIn('if', test)
        self.assertNotIn('environment', test)
        self.assertLess(index('ci.yml', 'test', lambda s: s.get('uses', '').startswith('actions/setup-node@')),
                        index('ci.yml', 'test', lambda s: tool_action(s) == 'flags-check'), 'the action needs Node on the PATH')
        for name in ALL:
            if name != 'ci.yml':
                self.assertNotIn('flags-check', [tool_action(s) for _, _, s in steps(name)], name)

    def test_the_shipped_declaration_is_one_the_check_reads(self):
        declared = json.loads((REPO / 'flags.json').read_text(encoding='utf-8'))
        self.assertEqual(sorted(declared), ['flags', 'retired', 'version'])
        self.assertEqual(declared['version'], 1)

    def test_no_workflow_writes_a_switch_store_and_only_the_release_gate_and_the_tag_step_read_one(self):
        for name in ALL:
            for step, words in wrangler(name):
                with self.subTest(workflow=name, step=step.get('name')):
                    self.assertNotEqual(words[:1], ['kv'], 'a wrangler command on a key-value store')
            for value in given(name):
                with self.subTest(workflow=name):
                    self.assertNotRegex(value, r'^flags$|portfolio-app\b.*\bflags\b|\bkv\b', 'the tool\'s flags command, or a key-value store')
        # Of the tool's actions, two can write a store (`rollback`, when told a release is broken, and
        # `flags-record-check`) and no workflow here uses either. `release-gate` and `release-tag`
        # read the two release records and write neither: the gate in the deploy, for a
        # release, and the tag step after it.
        used = sorted({tool_action(step) for name in ALL for _, _, step in steps(name) if tool_action(step)})
        self.assertEqual(used, ['check-access', 'check-env', 'flags-check', 'migrate', 'release-gate', 'release-tag', 'seed', 'verify-deploy'])
        reading = [(name, job_name, tool_action(step)) for name in ALL for job_name, _, step in steps(name) if tool_action(step) in ('release-gate', 'release-tag')]
        self.assertEqual(reading, [('deploy.yml', 'deploy', 'release-gate'), ('release.yml', 'tag', 'release-tag')])

    def test_the_tests_and_the_bundle_of_a_pull_request_have_the_workers_dependencies(self):
        test = jobs('ci.yml')['test']['steps']
        installs = index('ci.yml', 'test', lambda step: step.get('working-directory') == 'backend' and 'npm ci' in step.get('run', ''))
        self.assertEqual(commands(test[installs]['run']), [['npm', 'ci', '--ignore-scripts']])
        loading = [i for i, step in enumerate(test) if self.loads_the_worker(step)]
        self.assertGreaterEqual(len(loading), 9)
        self.assertLess(installs, min(loading), test[min(loading)].get('name'))
        unit = named('ci.yml', 'Worker unit tests')[1]
        self.assertEqual(commands(unit['run']), [['node', '--experimental-strip-types', '--test', 'backend/src/test_index.mjs', 'backend/src/flags.test.mjs']])
        in_workerd = [step for step in test if 'test:flags' in step.get('run', '')]
        self.assertEqual([step['env'] for step in in_workerd], [{'SITE_THEMES_DIR': '${{ github.workspace }}/site-themes'}])
        # the page with a version's notes on it is read in a browser, on every pull request, after the site is assembled
        in_a_browser = [i for i, step in enumerate(test) if 'test:notes' in step.get('run', '')]
        self.assertEqual(len(in_a_browser), 1)
        self.assertEqual(test[in_a_browser[0]]['env'], {'SITE_THEMES_DIR': '${{ github.workspace }}/site-themes', 'CHROME_PATH': '/usr/bin/google-chrome'})
        # (two steps assemble a site: the atlas's own, and the one that holds a national record)
        self.assertLess(min(i for i, step in enumerate(test) if 'backend/build_site.py' in step.get('run', '')), in_a_browser[0])
        notes = json.loads((REPO / 'frontend' / 'package.json').read_text())['scripts']['test:notes']
        self.assertEqual(shlex.split(notes), ['node', '--test', 'shell-contract/notes-page.test.mjs'])

    def test_a_deploy_installs_the_workers_dependencies_before_it_tests_and_bundles_it(self):
        deploy = jobs('deploy.yml')['deploy']['steps']
        installs = index('deploy.yml', 'deploy', lambda step: step.get('working-directory') == 'backend' and 'npm ci' in step.get('run', ''))
        step = deploy[installs]
        self.assertNotIn('if', step)
        self.assertNotIn('env', step, 'it is handed no secret')
        loading = [i for i, other in enumerate(deploy) if 'test:landing' in other.get('run', '')
                   or any(words[:2] == ['$WRANGLER', 'deploy'] for words in commands(other.get('run', '')))]
        self.assertEqual(len(loading), 2)
        self.assertLess(installs, min(loading))
        # The workflow is main's and the files are the commit's: a commit from before the
        # Worker had dependencies has no lock file, and the step must not fail on it.
        with tempfile.TemporaryDirectory() as tmp:
            stubs, backend = Path(tmp) / 'bin', Path(tmp) / 'backend'
            stubs.mkdir()
            backend.mkdir()
            (stubs / 'npm').write_text('#!/bin/sh\necho "npm $*"\n')
            (stubs / 'npm').chmod(0o755)
            env = {'PATH': f"{stubs}:{os.environ['PATH']}"}
            before = run_step(None, step, env, backend)
            self.assertEqual((before.returncode, before.stdout), (0, "this commit's Worker has no dependencies to install\n"), before.stderr)
            (backend / 'package-lock.json').write_text('{}')
            after = run_step(None, step, env, backend)
            self.assertEqual((after.returncode, after.stdout), (0, 'npm ci --ignore-scripts\n'), after.stderr)
            (stubs / 'npm').write_text('#!/bin/sh\nexit 1\n')
            self.assertEqual(run_step(None, step, env, backend).returncode, 1, 'an install that fails stops the deploy')


class TheServiceToken(unittest.TestCase):
    def test_only_the_pre_prod_deploy_is_handed_it(self):
        for name in ALL:
            uses = [value for value in given(name) if 'CF_ACCESS_' in value and 'secrets.' in value]
            with self.subTest(workflow=name):
                if name != 'deploy.yml':
                    self.assertEqual(uses, [])
                    continue
                self.assertEqual(len(uses), 8, 'two values for the Guard step and for each of the three steps that ask the pre-prod host')
                for value in uses:
                    self.assertTrue(value.startswith("${{ inputs.environment == 'preprod' && secrets.CF_ACCESS_CLIENT_"), value)

    def target(self, environment, log=''):
        """Runs the deploy's `target` step; returns (the run, its outputs)."""
        job, step = named('deploy.yml', 'target')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'deploy.log').write_text(log)
            output = Path(tmp) / 'output'
            output.touch()
            done = run_step(job, step, {'ENVIRONMENT': environment, 'DOMAIN': job['env']['DOMAIN'], 'GITHUB_OUTPUT': str(output)}, tmp)
            return done, dict(line.split('=', 1) for line in output.read_text().splitlines())

    def test_production_is_checked_at_the_address_wrangler_printed(self):
        done, outputs = self.target('production', 'Deployed the-worker\n  https://the-worker.someone.workers.dev\n')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(outputs, {'base': 'https://the-worker.someone.workers.dev', 'site': 'https://akshayprabhakant.com', 'shell': 'live'})
        self.assertNotEqual(self.target('production', 'Deployed, with no address\n')[0].returncode, 0)

    def test_pre_prod_is_checked_on_the_pre_prod_host(self):
        done, outputs = self.target('preprod')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(outputs, {'base': 'https://preprod.akshayprabhakant.com', 'site': 'https://preprod.akshayprabhakant.com', 'shell': 'preprod'})

    def test_the_hosted_checks_run_in_every_deploy(self):
        hosted = [step for _, _, step in steps('deploy.yml')
                  if any('backend/smoke.py' in words or '--remote' in words for words in commands(step.get('run', '')))
                  and not any(words[:1] == ['$WRANGLER'] for words in commands(step.get('run', '')))]
        self.assertEqual(len(hosted), 2)
        for step in hosted:
            self.assertNotIn('if', step, step['name'])
            self.assertNotIn('continue-on-error', step, step['name'])
            self.assertEqual(step['env']['BASE'], '${{ steps.target.outputs.base }}')
        smoke = [words for step in hosted for words in commands(step['run']) if 'backend/smoke.py' in words][0]
        self.assertEqual(smoke[:6], ['python3', 'backend/smoke.py', '$BASE', '--site', '$SITE', '--shell'])
        # The check is told which commit was deployed, the one the deploy step tagged the version with:
        # without it the check takes the answers of whichever version a machine still has.
        self.assertEqual(smoke[smoke.index('--commit') + 1], '$SHA')
        tagged = [words for _, _, step in steps('deploy.yml') for words in commands(step.get('run', ''))
                  if words[:2] == ['$WRANGLER', 'deploy']][0]
        self.assertEqual(tagged[tagged.index('--tag') + 1], '$SHA', 'the tag the Worker names in x-atlas-commit')
        served = [words for step in hosted for words in commands(step['run']) if '--remote' in words]
        self.assertEqual(served, [['python3', 'tools/check_provenance.py', '$data', '--remote', '$BASE/elections/$country/']],
                         'one command for both environments, which itself waits for a file not served yet')


class APullRequestAsksTheGateWithNoToken(unittest.TestCase):
    """A pull request that changes the sweep or a workflow prints what a GitHub runner is
    answered with no token: whether the sweep's plain client reaches pre-prod's sign-in
    gate (frontend/sweep/gate-probe.mjs), and a few states of the live public site swept by the
    plain client and then by the browser itself. It is information: it fails no pull
    request and no step waits on it. It is handed no secret and its job runs in no GitHub
    environment, so a pull request never holds the service token and never makes a
    preprod deployment record."""

    def probe(self):
        found = [(name, job_name, job, step) for name in WITH_STEPS for job_name, job, step in steps(name)
                 if any('probe:gate' in words for words in commands(step.get('run', '')))]
        self.assertEqual([(name, job_name) for name, job_name, _, _ in found], [('ci.yml', 'test')], "one step, among the pull request's tests")
        return found[0][2], found[0][3]

    def test_it_is_asked_on_pull_requests_only_with_no_secret_and_in_no_environment(self):
        job, step = self.probe()
        self.assertEqual(step['if'], "github.event_name == 'pull_request'")
        self.assertNotIn('environment', job)
        self.assertEqual(sorted(step['env']), ['CHROME_PATH'], 'no token: the question is what the gate answers a client that has none')
        self.assertNotIn('secrets.', step['run'])

    def test_it_fails_no_pull_request_and_no_step_waits_on_it(self):
        job, step = self.probe()
        self.assertIs(step['continue-on-error'], True)
        self.assertEqual(step['timeout-minutes'], 15)
        self.assertIs(job['steps'][-1], step)

    def asked(self, changed):
        """What the step prints, the commands npm is given among it, when it runs on the merge of a pull request that changes the file `changed`."""
        job, step = self.probe()
        with tempfile.TemporaryDirectory() as tmp:
            repo, stubs = Path(tmp) / 'repo', Path(tmp) / 'bin'
            (repo / 'frontend').mkdir(parents=True)
            stubs.mkdir()
            (stubs / 'npm').write_text('#!/bin/sh\necho "npm $*"\n')
            (stubs / 'npm').chmod(0o755)

            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args],
                               cwd=repo, check=True, capture_output=True)
            git('init', '-b', 'main')
            (repo / 'frontend' / 'page.txt').write_text('page')
            git('add', '.')
            git('commit', '-m', 'base')
            git('checkout', '-b', 'pull')
            (repo / changed).parent.mkdir(parents=True, exist_ok=True)
            (repo / changed).write_text('changed')
            git('add', '.')
            git('commit', '-m', 'change')
            git('checkout', 'main')
            git('merge', '--no-ff', '-m', 'merge', 'pull')
            done = run_step(job, step, {'PATH': f"{stubs}:{os.environ['PATH']}", 'GITHUB_STEP_SUMMARY': '/summary.md'},
                            repo / step['working-directory'])
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.splitlines()

    def test_it_asks_when_the_pull_request_changes_the_sweep_or_a_workflow_and_not_otherwise(self):
        domain = jobs('deploy.yml')['deploy']['env']['DOMAIN']
        live = f'npm run sweep -- https://{domain} --states IN-GA,IN-UP,IN-TN,IN-DL'
        for changed in ('frontend/sweep/mp-pages.mjs', '.github/workflows/ci.yml'):
            with self.subTest(changed):
                printed = self.asked(changed)
                self.assertEqual([line for line in printed if line.startswith('npm ')], [
                    f'npm run probe:gate -- https://preprod.{domain} --more 1000 --summary /summary.md',
                    # the live site, which is public: as a deploy sweeps, and then with the browser asking the host itself
                    f'{live} --summary /summary.md',
                    f'{live} --direct --summary /summary.md',
                ])
                # between the probe and the two sweeps, the step says what it now reads, and how
                self.assertEqual([line.startswith('npm ') for line in printed], [True, False, True, True])
                for words in ('public pages of the live site', "four states' pages", f'https://{domain}', 'twice', 'the plain client asking', 'the browser asking'):
                    self.assertIn(words, printed[1])
        self.assertEqual([line for line in self.asked('frontend/lib/mp.ts') if line.startswith('npm ') or domain in line], [])

    def test_a_command_that_fails_does_not_stop_the_ones_after_it(self):
        job, step = self.probe()
        with tempfile.TemporaryDirectory() as tmp:
            repo, stubs = Path(tmp) / 'repo', Path(tmp) / 'bin'
            (repo / 'frontend').mkdir(parents=True)
            stubs.mkdir()
            (stubs / 'npm').write_text('#!/bin/sh\necho "npm $2"\nexit 2\n')
            (stubs / 'npm').chmod(0o755)
            # every pull request "changes the sweep" here
            (stubs / 'git').write_text('#!/bin/sh\nexit 1\n')
            (stubs / 'git').chmod(0o755)
            done = run_step(job, step, {'PATH': f"{stubs}:{os.environ['PATH']}", 'GITHUB_STEP_SUMMARY': '/summary.md'},
                            repo / step['working-directory'])
        self.assertEqual((done.returncode, [line for line in done.stdout.splitlines() if line.startswith('npm ')]), (0, ['npm probe:gate', 'npm sweep', 'npm sweep']), done.stderr)


class TheSweepDecidesWhetherAPreProdDeploySucceeded(unittest.TestCase):
    """The MP page sweep runs in the job that deploys pre-prod, after the pages are
    up, and nothing softens its failure. That job is the one in the GitHub
    environment `preprod`, so its end is the end of GitHub's preprod deployment
    record for the commit, which is what the release gate reads. What GitHub
    writes in that record, and what the gate does with it, only GitHub and the
    tool show: see the README's "The MP page sweep"."""

    def sweep(self):
        job = jobs('deploy.yml')['deploy']
        at = index('deploy.yml', 'deploy', lambda step: any(words[:3] == ['npm', 'run', 'sweep'] for words in commands(step.get('run', ''))))
        return job, at, job['steps'][at]

    def test_it_runs_in_the_pre_prod_deploy_only_against_the_address_just_deployed(self):
        job, _, step = self.sweep()
        self.assertEqual(job['environment'], '${{ inputs.environment }}', 'the job whose end GitHub records as the deployment')
        self.assertEqual(step['if'], "env.ENVIRONMENT == 'preprod'")
        self.assertEqual(step['working-directory'], 'frontend')
        self.assertEqual(step['env']['BASE'], '${{ steps.target.outputs.base }}')
        for name in ('CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET'):
            self.assertEqual(step['env'][name], "${{ inputs.environment == 'preprod' && secrets.%s || '' }}" % name)
        # the one other place a sweep is run is the pull request's information step, of the live public site with no token
        self.assertEqual([name for name in ALL if any(words[:3] == ['npm', 'run', 'sweep'] for _, _, s in steps(name) for words in commands(s.get('run', '')))],
                         ['ci.yml', 'deploy.yml'])
        elsewhere = [(s, words) for _, _, s in steps('ci.yml') for words in commands(s.get('run', '')) if words[:3] == ['npm', 'run', 'sweep']]
        for other, words in elsewhere:
            self.assertEqual(words[4], 'https://' + job['env']['DOMAIN'], 'the live site, which is public')
            self.assertIs(other.get('continue-on-error'), True)
            self.assertEqual(sorted(other.get('env', {})), ['CHROME_PATH'], 'no token, and so no gated host')

    def test_it_asks_for_every_state_page_every_seat_link_and_every_seats_page_and_writes_the_job_summary(self):
        _, _, step = self.sweep()
        self.assertEqual(commands(step['run']), [['npm', 'run', 'sweep', '--', '$BASE', '--expect', 'states=36,links=543,opened=543',
                                                  '--summary', '$GITHUB_STEP_SUMMARY']])

    def test_the_plain_client_asks_the_host_for_the_browser_and_python_is_there_to_run_it(self):
        _, at, step = self.sweep()
        self.assertNotIn('--direct', [word for words in commands(step['run']) for word in words],
                         'with --direct the browser asks the host itself, which Cloudflare challenged from a runner')
        python = index('deploy.yml', 'deploy', lambda s: s.get('uses', '').startswith('actions/setup-python@'))
        self.assertLess(python, at, 'frontend/sweep/plain-client.py is run by python3')

    def test_it_does_not_ask_for_sections_that_are_empty_until_their_data_is_collected(self):
        _, _, step = self.sweep()
        asked = dict(pair.split('=') for words in commands(step['run']) for i, word in enumerate(words) if word == '--expect'
                     for pair in words[i + 1].split(','))
        self.assertEqual(sorted(asked), ['links', 'opened', 'states'])

    def test_it_comes_after_the_deploy_is_confirmed_and_the_served_files_are_checked(self):
        _, at, _ = self.sweep()
        deploys = index('deploy.yml', 'deploy', lambda step: any(w[:1] == ['$WRANGLER'] and w[1:2] == ['deploy'] for w in commands(step.get('run', ''))))
        confirmed = index('deploy.yml', 'deploy', lambda step: tool_action(step) == 'verify-deploy')
        served = index('deploy.yml', 'deploy', lambda step: any('--remote' in w and 'tools/check_provenance.py' in w for w in commands(step.get('run', ''))))
        installs = index('deploy.yml', 'deploy', lambda step: ['npm', 'ci'] in commands(step.get('run', '')))
        self.assertEqual([deploys, confirmed, served, at], sorted([deploys, confirmed, served, at]))
        self.assertLess(installs, at, 'the sweep runs the browser library the frontend build installed')

    def test_a_failed_sweep_fails_the_job_that_makes_the_deployment_record(self):
        job, at, step = self.sweep()
        self.assertNotIn('continue-on-error', step)
        self.assertNotIn('continue-on-error', job)
        after = job['steps'][at + 1:]
        self.assertEqual([other['name'] for other in after], [RECORD], 'one step follows it: the record of what the pre-prod database holds')
        for other in after:
            # with no status function in its condition a step runs only when every step before it passed
            self.assertNotRegex(other.get('if', ''), r'always\(|failure\(|cancelled\(|success\(', 'nothing runs on its failure and ends the job another way')
            self.assertNotIn('continue-on-error', other)
        self.assertIn('timeout-minutes', step, 'a sweep that hangs ends as a failure, not as a deploy queue held for six hours')
        self.assertEqual(len(commands(step['run'])), 1, 'one command, so its exit code is the step\'s: piped or chained, a failure could be lost')


class TheHarvestProbeIsStartedByHandAndWritesNothing(unittest.TestCase):
    """harvest-probe.yml sends twelve requests to two government hosts from a runner. They are
    sent when a person starts it and at no other time, by a job that holds no secret, runs in
    no GitHub environment and leaves nothing behind but its log."""

    NAME = 'harvest-probe.yml'
    PROBE = ['python3', 'harvest/probe.py']

    def test_every_workflow_file_is_one_these_tests_read(self):
        self.assertEqual(sorted(p.name for p in WORKFLOWS.iterdir()), sorted(ALL))

    def test_only_a_person_starts_it_and_with_nothing_to_fill_in(self):
        self.assertEqual(triggers(self.NAME), {'workflow_dispatch': None})

    def test_no_other_workflow_runs_the_probe_or_calls_this_one(self):
        for name in ALL:
            if name == self.NAME:
                continue
            with self.subTest(workflow=name):
                called = [job.get('uses', '') for job in jobs(name).values()] + [step.get('uses', '') for _, _, step in steps(name)]
                for word in given(name) + called:
                    for probe in ('harvest/probe.py', 'harvest.probe', self.NAME):
                        self.assertNotIn(probe, word)

    def test_it_holds_no_secret_and_runs_in_no_environment(self):
        for job in jobs(self.NAME).values():
            self.assertNotIn('environment', job)
            self.assertNotIn('uses', job, 'it calls no other workflow')
        self.assertEqual([word for word in given(self.NAME) if '${{' in word], [])

    def test_its_token_can_read_the_repository_and_nothing_else(self):
        self.assertEqual(workflow(self.NAME)['permissions'], {'contents': 'read'})
        for job in jobs(self.NAME).values():
            self.assertNotIn('permissions', job)
        checkout = [step for _, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/checkout@')]
        self.assertEqual([step['with'] for step in checkout], [{'persist-credentials': False}], 'the token is not left in the checkout')

    def test_it_does_nothing_but_check_out_set_up_python_and_run_the_probe(self):
        found = steps(self.NAME)
        self.assertEqual(sorted(jobs(self.NAME)), ['probe'])
        self.assertEqual([step.get('uses', '').split('@')[0] for _, _, step in found], ['actions/checkout', 'actions/setup-python', ''])
        self.assertEqual(commands(found[-1][2]['run']), [self.PROBE], 'one command: its exit code is the job\'s, and nothing is piped, uploaded or committed')
        for _, job, step in found:
            self.assertNotIn('continue-on-error', step)
            self.assertNotIn('env', step)
            self.assertNotIn('if', step)
        self.assertNotIn('env', workflow(self.NAME))
        self.assertEqual(REPO / probe.WORKFLOW, WORKFLOWS / self.NAME, 'the one workflow the probe may ask the hosts from')

    def test_one_run_at_a_time_and_the_probe_ends_itself_before_the_job_is_cancelled(self):
        self.assertEqual(workflow(self.NAME)['concurrency'], {'group': 'harvest-probe', 'cancel-in-progress': False})
        minutes = jobs(self.NAME)['probe']['timeout-minutes']
        self.assertLessEqual(minutes, 60)
        self.assertGreaterEqual(minutes * 60 - probe.RUN_LIMIT, 5 * 60, 'time left for the setup steps and for printing the table')


class TheParliamentHarvestWritesPreProdOnly(unittest.TestCase):
    """harvest-parliament.yml is the one workflow a schedule starts. It asks sansad.in for the day's
    check and the passes that calls for, and writes one bucket: pre-prod's. No live instance exists, and nothing in the file
    (no input, no variable, no expression) can point it at the live bucket. It publishes with a key
    of its own, kept in the `preprod` environment, and names no other credential and no other environment."""

    KEY = {'MP_HARVEST_R2_ACCESS_KEY_ID': '${{ secrets.MP_HARVEST_R2_ACCESS_KEY_ID }}',
           'MP_HARVEST_R2_SECRET_ACCESS_KEY': '${{ secrets.MP_HARVEST_R2_SECRET_ACCESS_KEY }}',
           'CLOUDFLARE_ACCOUNT_ID': '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}'}
    CHECKS = 'The key is there and reads the pre-prod bucket, before anything is asked of sansad.in'
    PUBLISHES = 'Publish what changed to the pre-prod bucket, the manifest last'

    NAME = HARVEST

    def test_a_daily_schedule_and_a_person_start_it_and_the_only_things_to_fill_in_are_a_rollback_and_a_full_pass(self):
        started_by = triggers(self.NAME)
        self.assertEqual(sorted(started_by), ['schedule', 'workflow_dispatch'])
        self.assertEqual(started_by['schedule'], [{'cron': '17 21 * * *'}], 'once a day, and not at the start of an hour')
        self.assertEqual(started_by['workflow_dispatch'], {'inputs': {
            'rollback_to': {'description': started_by['workflow_dispatch']['inputs']['rollback_to']['description'], 'required': False, 'type': 'string', 'default': ''},
            'rollback_of': {'description': started_by['workflow_dispatch']['inputs']['rollback_of']['description'], 'required': False, 'type': 'choice',
                            'options': ['roster', 'record'], 'default': 'roster'},
            'full': {'description': started_by['workflow_dispatch']['inputs']['full']['description'], 'required': False, 'type': 'boolean', 'default': False}}})

    def test_the_two_harvests_are_the_only_workflows_a_schedule_starts(self):
        self.assertEqual([name for name in ALL if 'schedule' in triggers(name)], [FUND, HARVEST])

    def test_every_job_refuses_any_branch_but_main(self):
        self.assertEqual(sorted(jobs(self.NAME)), ['harvest', 'publish', 'ready', 'record'])
        for job_name, job in jobs(self.NAME).items():
            with self.subTest(job=job_name):
                self.assertIn("github.ref == 'refs/heads/main'", job['if'])
                self.assertNotIn('||', job['if'].split("github.ref == 'refs/heads/main'")[0], 'main is required, not one of two ways in')
        self.assertEqual(jobs(self.NAME)['ready']['if'], "${{ github.ref == 'refs/heads/main' }}")

    def test_the_bucket_is_the_one_the_worker_config_names_for_the_literal_word_preprod(self):
        for job_name in ('ready', 'publish'):
            job = jobs(self.NAME)[job_name]
            (step,) = [step for step in job['steps'] if step.get('name') == "The pre-prod bucket's name, from the Worker config"]
            self.assertEqual(commands(step['run'])[0], ['python3', 'backend/worker_config.py', 'preprod'])
            self.assertNotIn('ENVIRONMENT', job.get('env', {}))
            # whatever the runner's environment says, the names written are pre-prod's
            for environment in ('production', 'preprod', ''):
                with self.subTest(job=job_name, environment=environment), tempfile.TemporaryDirectory() as tmp:
                    github_env = Path(tmp) / 'env'
                    github_env.touch()
                    done = run_step(job, step, {'ENVIRONMENT': environment, 'R2_BUCKET': 'election-atlas-docs', 'GITHUB_ENV': str(github_env)}, workdir(job, step))
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(github_env.read_text().splitlines(),
                                     ['D1_DATABASE=election-atlas-preprod', 'R2_BUCKET=election-atlas-docs-preprod', 'WRANGLER_ENV=--env preprod'])

    def test_nothing_in_the_file_names_the_live_environment_or_anything_of_it(self):
        doc = workflow(self.NAME)
        self.assertEqual([value for value in values(doc) if 'production' in value], [])
        self.assertEqual({job_name: job['environment'] for job_name, job in doc['jobs'].items() if 'environment' in job},
                         {'ready': {'name': 'preprod', 'deployment': False}, 'publish': {'name': 'preprod', 'deployment': False}})
        self.assertEqual([value for value in values(doc) if 'inputs.' in value and 'inputs.rollback_to' not in value],
                         ['${{ inputs.full }}', '${{ inputs.rollback_of }}'],
                         'the other inputs say how much is asked of sansad.in, which reaches no step that writes, and what a rollback puts back')
        self.assertEqual([value for value in values(doc) if 'vars.' in value], [], 'no repository or environment variable decides anything')
        self.assertNotIn('env', doc)

    def test_the_publish_is_given_that_bucket_and_that_instance_and_no_step_runs_wrangler(self):
        job, step = named(self.NAME, self.PUBLISHES)
        publishes = [words for words in commands(step['run']) if 'harvest/publish.py' in words]
        self.assertEqual(len(publishes), 2, 'a normal run and a rollback')
        _, check = named(self.NAME, self.CHECKS)
        (checks_key,) = [words for words in commands(check['run']) if 'harvest/publish.py' in words]
        self.assertIn('--check', checks_key)
        for words in publishes + [checks_key]:
            self.assertEqual(words[words.index('--bucket') + 1], '$R2_BUCKET')
            self.assertEqual(words[words.index('--instance') + 1], 'preprod')
            self.assertEqual((words.count('--bucket'), words.count('--instance')), (1, 1))
        self.assertEqual(wrangler(self.NAME), [])
        self.assertEqual([words for _, _, s in steps(self.NAME) for words in commands(s.get('run', '')) if 'harvest/publish.py' in words],
                         [checks_key] + publishes)
        names = index(self.NAME, 'publish', lambda s: s.get('name') == "The pre-prod bucket's name, from the Worker config")
        checks = index(self.NAME, 'publish', lambda s: tool_action(s) == 'check-env')
        writes = index(self.NAME, 'publish', lambda s: s.get('name') == step['name'])
        self.assertLess(names, checks)
        self.assertLess(checks, writes, 'the config is checked before anything is written')

    def test_the_key_is_the_jobs_own_and_only_the_two_steps_that_use_it_hold_it(self):
        secrets = [(job_name, step.get('name'), value) for job_name, job in jobs(self.NAME).items() for step in job['steps']
                   for value in values(step.get('env')) + values(step.get('with')) if 'secrets.' in value]
        self.assertEqual(secrets, [(job_name, step_name, value) for job_name, step_name in (('ready', self.CHECKS), ('publish', self.PUBLISHES))
                                   for value in self.KEY.values()])
        self.assertEqual([value for value in values(workflow(self.NAME)) if 'secrets.' in value], [value for _, _, value in secrets], 'and none is set on a job')
        for step_name in (self.CHECKS, self.PUBLISHES):
            self.assertEqual(named(self.NAME, step_name)[1]['env'], self.KEY, 'each variable is filled from the secret of its own name')
        # not the deploy token, which both environments hold, and not the token that passes pre-prod's sign-in gate
        text = ' '.join(values(workflow(self.NAME)))
        for other in ('CLOUDFLARE_API_TOKEN', 'CF_ACCESS', 'secrets.GITHUB_TOKEN'):
            self.assertNotIn(other, text)
        self.assertEqual([job_name for job_name, job in jobs(self.NAME).items() if 'environment' in job], ['ready', 'publish'])

    def test_the_variables_the_steps_fill_are_the_ones_the_script_reads(self):
        from harvest import publish
        self.assertEqual(sorted(self.KEY), sorted([publish.KEY_ID, publish.SECRET, publish.ACCOUNT]))

    def test_with_no_key_the_first_job_fails_naming_the_secret_and_nothing_downstream_can_run(self):
        job, step = named(self.NAME, self.CHECKS)
        with tempfile.TemporaryDirectory() as tmp:
            env = {'RUNNER_TEMP': tmp, 'R2_BUCKET': 'election-atlas-docs-preprod', 'MP_HARVEST_R2_ACCESS_KEY_ID': '', 'MP_HARVEST_R2_SECRET_ACCESS_KEY': '',
                   'CLOUDFLARE_ACCOUNT_ID': '0123456789abcdef0123456789abcdef', 'CLOUDFLARE_API_TOKEN': 'a-deploy-token-that-must-not-be-used'}
            done = run_step(job, step, env, workdir(job, step))
            self.assertNotEqual(done.returncode, 0)
            self.assertIn('MP_HARVEST_R2_ACCESS_KEY_ID and MP_HARVEST_R2_SECRET_ACCESS_KEY are not set', done.stdout)
            self.assertIn('GitHub environment preprod', done.stdout)
            report = json.loads((Path(tmp) / 'mp' / 'ready-report.json').read_text())
            self.assertEqual((report['ok'], report['changed']), (False, False))
            # and the live bucket's name is refused by the same step, key or no key
            done = run_step(job, step, {**env, 'R2_BUCKET': 'election-atlas-docs'}, workdir(job, step))
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("refused: the bucket given is 'election-atlas-docs'", done.stdout)
        all_jobs = jobs(self.NAME)
        self.assertEqual(all_jobs['harvest']['needs'], 'ready')
        self.assertNotIn('always()', all_jobs['harvest']['if'], 'a harvest is skipped when the key check did not succeed: sansad.in is not asked')
        self.assertIn("needs.ready.result == 'success' &&", all_jobs['publish']['if'])
        self.assertEqual(index(self.NAME, 'ready', lambda s: s.get('name') == self.CHECKS), 3)

    def test_the_job_that_asks_sansad_holds_no_secret_and_can_only_read_the_repository(self):
        job = jobs(self.NAME)['harvest']
        self.assertNotIn('permissions', job)
        self.assertNotIn('environment', job)
        self.assertNotIn('env', job)
        self.assertEqual(workflow(self.NAME)['permissions'], {'contents': 'read'})
        # the one value a step is given is whether a person asked for a full pass
        self.assertEqual([step['env'] for step in job['steps'] if 'env' in step], [{'FULL': '${{ inputs.full }}'}])
        asks = [words for step in job['steps'] for words in commands(step.get('run', '')) if words[:1] == ['python3']]
        every_day = ['python3', 'harvest/parliament.py', '--out', '$RUNNER_TEMP/mp/documents', '--published', '$RUNNER_TEMP/mp/published/manifest.json',
                     '--report', '$RUNNER_TEMP/mp/harvest-report.json']
        self.assertEqual(asks, [every_day + ['--full'], every_day])
        self.assertEqual(REPO / parliament.WORKFLOW, WORKFLOWS / self.NAME, 'the one workflow sansad.in may be asked from')
        for name in ALL:
            for job_name, job, step in steps(name):
                if (name, job_name) != (self.NAME, 'harvest'):
                    self.assertNotIn('harvest/parliament.py', step.get('run', ''), f'{name} {job_name}: a second place the requests are sent from')

    def test_the_harvest_step_asks_for_a_full_pass_only_when_a_person_ticked_it(self):
        job = jobs(self.NAME)['harvest']
        (step,) = [step for step in job['steps'] if 'harvest/parliament.py' in step.get('run', '')]
        for full, want in (('true', True), ('false', False), ('', False)):       # a schedule gives no input: the empty word
            with self.subTest(full=full), tempfile.TemporaryDirectory() as tmp:
                stub = Path(tmp) / 'bin'
                stub.mkdir()
                (stub / 'python3').write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$RUNNER_TEMP/argv"\n')
                (stub / 'python3').chmod(0o755)
                done = run_step(job, step, {'PATH': f'{stub}:{os.environ["PATH"]}', 'RUNNER_TEMP': tmp, 'FULL': full}, tmp)
                self.assertEqual(done.returncode, 0, done.stderr)
                argv = (Path(tmp) / 'argv').read_text().split()
                self.assertEqual(argv[:7], ['harvest/parliament.py', '--out', f'{tmp}/mp/documents', '--published', f'{tmp}/mp/published/manifest.json',
                                            '--report', f'{tmp}/mp/harvest-report.json'])
                self.assertEqual(argv[7:], ['--full'] if want else [])

    def test_the_published_manifest_reaches_the_harvest_as_the_file_the_key_check_wrote(self):
        _, check = named(self.NAME, self.CHECKS)
        (checks_key,) = [words for words in commands(check['run']) if 'harvest/publish.py' in words]
        wrote = checks_key[checks_key.index('--published') + 1].replace('$RUNNER_TEMP', '${{ runner.temp }}')
        (upload,) = [step for step in jobs(self.NAME)['ready']['steps'] if step.get('with', {}).get('name') == 'mp-published']
        self.assertEqual(upload['with'], {'name': 'mp-published', 'path': wrote, 'if-no-files-found': 'error', 'retention-days': 7})
        self.assertNotIn('if', upload, 'a key check that failed hands on nothing')
        (download,) = [step for step in jobs(self.NAME)['harvest']['steps'] if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertEqual(download['with'], {'name': 'mp-published', 'path': wrote.rsplit('/', 1)[0]})
        asks = index(self.NAME, 'harvest', lambda s: 'harvest/parliament.py' in s.get('run', ''))
        self.assertLess(jobs(self.NAME)['harvest']['steps'].index(download), asks)

    def test_only_the_built_documents_the_published_manifest_and_the_reports_leave_the_jobs(self):
        uploads = [(job_name, step) for job_name, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/upload-artifact@')]
        (documents,) = [(job_name, step) for job_name, step in uploads if step['with']['name'] == 'mp-documents']
        self.assertEqual(documents[0], 'harvest')
        self.assertEqual(documents[1]['with'], {'name': 'mp-documents', 'path': '${{ runner.temp }}/mp/documents', 'if-no-files-found': 'error', 'retention-days': 7})
        self.assertNotIn('if', documents[1], 'no document is handed on from a harvest that failed')
        self.assertEqual([(job_name, step['with']['name']) for job_name, step in uploads],
                         [('ready', 'ready-report'), ('ready', 'mp-published'), ('harvest', 'harvest-report'), ('harvest', 'mp-documents'),
                          ('publish', 'publish-report')])
        downloads = [(job_name, step['with']) for job_name, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertEqual(downloads, [('harvest', {'name': 'mp-published', 'path': '${{ runner.temp }}/mp/published'}),
                                     ('publish', {'name': 'mp-documents', 'path': '${{ runner.temp }}/mp/documents'}),
                                     ('record', {'pattern': '*-report', 'path': '${{ runner.temp }}/mp', 'merge-multiple': True})])

    def test_each_report_is_handed_on_as_a_file_also_when_its_job_failed_and_never_through_an_output_or_a_variable(self):
        for job_name in ('ready', 'harvest', 'publish'):
            with self.subTest(job=job_name):
                job = jobs(self.NAME)[job_name]
                written = {words[words.index('--report') + 1] for step in job['steps'] for words in commands(step.get('run', '')) if '--report' in words}
                (upload,) = [step for step in job['steps'] if step.get('with', {}).get('name') == f'{job_name}-report']
                self.assertEqual({path.replace('$RUNNER_TEMP', '${{ runner.temp }}') for path in written}, {upload['with']['path']})
                self.assertEqual(upload['if'], '${{ always() }}')
                self.assertEqual(upload['with']['if-no-files-found'], 'ignore', 'a job that wrote no report hands on nothing, and that is no second failure')
        self.assertNotIn('env', workflow(self.NAME))
        for job_name, job in jobs(self.NAME).items():
            self.assertNotIn('outputs', job, job_name)
        # GitHub prints a step's environment in its log: no value there comes out of a step or another job but the word it ended with
        given_to = [value for job in jobs(self.NAME).values() for where in (job, *job['steps']) for value in values(where.get('env')) if '${{' in value]
        self.assertEqual([value for value in given_to if '.outputs' in value or 'steps.' in value or 'toJSON' in value], [])
        self.assertEqual([value for value in given_to if 'needs.' in value],
                         ['${{ needs.ready.result }}', '${{ needs.harvest.result }}', '${{ needs.publish.result }}'])

    def test_no_script_has_an_expression_written_into_it(self):
        for job_name, _, step in steps(self.NAME):
            with self.subTest(job=job_name, step=step.get('name')):
                self.assertNotIn('${{', step.get('run', ''), 'an input or an output reaches a script through its environment, never as its text')
        self.assertEqual(jobs(self.NAME)['publish']['env'], {'ROLLBACK_TO': '${{ inputs.rollback_to }}', 'ROLLBACK_OF': '${{ inputs.rollback_of }}'})

    def test_no_checkout_leaves_the_token_behind(self):
        checkouts = [step for _, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/checkout@')]
        self.assertEqual([step.get('with') for step in checkouts], [{'persist-credentials': False}] * 4)

    def test_the_record_job_runs_whatever_happened_and_can_write_contents_and_issues_only(self):
        job = jobs(self.NAME)['record']
        self.assertEqual(job['needs'], ['ready', 'harvest', 'publish'])
        self.assertTrue(job['if'].startswith('${{ always() &&'))
        self.assertEqual(job['permissions'], {'contents': 'write', 'issues': 'write'})
        self.assertNotIn('environment', job)
        (step,) = [step for step in job['steps'] if 'run' in step]
        self.assertEqual(step['env'], {'GITHUB_TOKEN': '${{ github.token }}', 'READY_RESULT': '${{ needs.ready.result }}',
                                       'HARVEST_RESULT': '${{ needs.harvest.result }}', 'PUBLISH_RESULT': '${{ needs.publish.result }}',
                                       'ROLLBACK_TO': '${{ inputs.rollback_to }}'})
        (records,) = [words for words in commands(step['run']) if 'harvest/record.py' in words]
        self.assertEqual(records[records.index('--instance') + 1], 'preprod')
        self.assertEqual(records[records.index('--harvester') + 1], 'parliament')
        for other in ('ready', 'harvest', 'publish'):
            self.assertNotIn('permissions', jobs(self.NAME)[other], f'{other}: its token reads the repository and nothing else')

    def test_the_record_step_reads_the_reports_from_the_files_it_downloaded_and_prints_none_of_them(self):
        job = jobs(self.NAME)['record']
        (step,) = [step for step in job['steps'] if 'run' in step]
        (download,) = [step for step in job['steps'] if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertLess(job['steps'].index(download), job['steps'].index(step))
        self.assertEqual(step.get('if'), '${{ always() }}', 'a download that failed does not keep the alert from being handled')
        for rollback in ('', '20261230T212000Z'):
            with self.subTest(rollback=rollback):
                self.record_step_run(job, step, download, rollback)

    def record_step_run(self, job, step, download, rollback):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / 'bin'
            stub.mkdir()
            (stub / 'python3').write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$RUNNER_TEMP/argv"\n')
            (stub / 'python3').chmod(0o755)
            where = Path(download['with']['path'].replace('${{ runner.temp }}', tmp))
            where.mkdir()
            reports = {name: where / f'{name}-report.json' for name in ('ready', 'harvest', 'publish')}
            reports['harvest'].write_text('{"ok":false,"failure":{"what":"seats","reason":"lists 79 seats"}}')     # the only one that was written
            done = run_step(job, step, {'PATH': f'{stub}:{os.environ["PATH"]}', 'RUNNER_TEMP': tmp, 'READY_RESULT': 'success', 'HARVEST_RESULT': 'failure',
                                        'PUBLISH_RESULT': 'skipped', 'ROLLBACK_TO': rollback}, tmp)
            self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)
            argv = (Path(tmp) / 'argv').read_text().split()
            self.assertIn(f'--rollback-to={rollback}', argv)
            for name, result in (('ready', 'success'), ('harvest', 'failure'), ('publish', 'skipped')):
                self.assertEqual(argv[argv.index(f'--{name}-result') + 1], result)
                self.assertEqual(argv[argv.index(f'--{name}-report') + 1], str(reports[name]))
            self.assertEqual([path.name for path in where.iterdir()], ['harvest-report.json'], 'a report that is not there is not made up')

    def test_the_publish_waits_for_a_harvest_that_succeeded_or_a_rollback_and_a_rollback_fetches_nothing(self):
        all_jobs = jobs(self.NAME)
        self.assertEqual(all_jobs['publish']['needs'], ['ready', 'harvest'])
        self.assertEqual(all_jobs['publish']['if'], "${{ always() && github.ref == 'refs/heads/main' && needs.ready.result == 'success' "
                                                    "&& (needs.harvest.result == 'success' || inputs.rollback_to) }}")
        self.assertEqual(all_jobs['harvest']['if'], "${{ github.ref == 'refs/heads/main' && !inputs.rollback_to }}")
        (download,) = [step for step in all_jobs['publish']['steps'] if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertEqual(download['if'], '${{ !inputs.rollback_to }}')

    def test_both_ways_of_running_the_publish_step_reach_the_script(self):
        job, step = named(self.NAME, self.PUBLISHES)
        back = ['--rollback-to', '20261230T212000Z']
        only = lambda *names: [word for name in names for word in ('--only', name)]     # noqa: E731
        roster = back + only('seats', 'sessions', 'roster')
        for rollback, of, want in (('', 'roster', ['--documents', '{tmp}/mp/documents']), ('20261230T212000Z', 'roster', roster), ('20261230T212000Z', '', roster),
                                   ('20261230T212000Z', 'record', back + only('bills', 'question-total', 'attendance', 'questions'))):
            with self.subTest(rollback=rollback, of=of), tempfile.TemporaryDirectory() as tmp:
                stub = Path(tmp) / 'bin'
                stub.mkdir()
                (stub / 'python3').write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$RUNNER_TEMP/argv"\n')
                (stub / 'python3').chmod(0o755)
                done = run_step(job, step, {'PATH': f'{stub}:{os.environ["PATH"]}', 'RUNNER_TEMP': tmp, 'ROLLBACK_TO': rollback, 'ROLLBACK_OF': of, 'R2_BUCKET': 'the-bucket'}, tmp)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual((Path(tmp) / 'argv').read_text().split(),
                                 ['harvest/publish.py', '--instance', 'preprod', '--bucket', 'the-bucket', *[word.format(tmp=tmp) for word in want],
                                  '--report', f'{tmp}/mp/publish-report.json'])

    def test_one_run_at_a_time_and_the_harvest_ends_itself_before_the_job_is_cancelled(self):
        self.assertEqual(workflow(self.NAME)['concurrency'], {'group': 'harvest-parliament-preprod', 'cancel-in-progress': False})
        minutes = jobs(self.NAME)['harvest']['timeout-minutes']
        self.assertGreaterEqual(minutes * 60 - parliament.RUN_LIMIT, 5 * 60, 'time left for the setup steps and for handing the documents on')
        self.assertLessEqual(minutes, 180, 'half of what GitHub lets a job run')
        for job_name, job in jobs(self.NAME).items():
            self.assertLessEqual(job['timeout-minutes'], {'harvest': 180, 'publish': 60}.get(job_name, 10), job_name)
            for step in job['steps']:
                self.assertNotIn('continue-on-error', step)

    def test_the_one_instance_the_scripts_know_is_pre_prods_and_its_bucket_is_the_one_the_worker_binds_there(self):
        from harvest import instances, record
        import worker_config
        self.assertEqual(sorted(record.INSTANCES), ['preprod'])
        self.assertEqual(sorted(instances.INSTANCES), ['preprod'])
        config = json.loads(worker_config.strip_jsonc(worker_config.CONFIG.read_text(encoding='utf-8')))
        self.assertEqual(instances.INSTANCES['preprod']['bucket'], worker_config.names(config, 'preprod')['R2_BUCKET'])
        self.assertNotEqual(instances.INSTANCES['preprod']['bucket'], worker_config.names(config, 'production')['R2_BUCKET'])
        self.assertEqual(instances.INSTANCES['preprod']['environment'], 'preprod', 'the GitHub environment whose secrets the two jobs are given')


if __name__ == '__main__':
    unittest.main()
