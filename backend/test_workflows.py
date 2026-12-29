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
from writing it or deploying the live site, and a release or a migration from
reaching the live site or database around the release gate. They show what the
files say and what those few steps do; what a real run does on GitHub and
Cloudflare, only a real run shows: see
docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md and
docs/adr/0002-a-merge-deploys-to-pre-prod-only-a-release-promotes-the-commit.md.
"""
import fnmatch
import json
import os
import re
import shlex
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
from harvest.probe import RUN_LIMIT  # noqa: E402

WORKFLOWS = REPO / '.github' / 'workflows'
ALL = ('ci.yml', 'd1-import.yml', 'deploy.yml', 'harvest-probe.yml', 'r2-upload.yml', 'release.yml')
# Every job of release.yml and the deploy job of ci.yml call deploy.yml: its steps are theirs.
WITH_STEPS = ('ci.yml', 'd1-import.yml', 'deploy.yml', 'r2-upload.yml')
DEPLOY = './.github/workflows/deploy.yml'
GATE_READS = {'contents': 'read', 'deployments': 'read'}
A_SHA = 'a379796bf8a5fb7bcc877c2ee05ee8fc8bfa5a5e'
ANOTHER_SHA = '036f760c2f1d4e5b6a7988776655443322110fed'
TOOL = 'akshaydev17-portfolio-apps/my-skills-package/actions/'
ON_MERGE = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
RESOURCE = re.compile(r'(?<![\w/-])election-atlas(-docs)?(-preprod)?(?![\w/-])')
WRITING_SQL = re.compile(r'\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|VACUUM)\b', re.I)
SEPARATORS = ';&|()<>\n'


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


def wrangler(name):
    """Every wrangler command of the workflow: (step, the words after `wrangler`)."""
    found = []
    for _, _, step in steps(name):
        for words in commands(step.get('run', '')):
            for i, word in enumerate(words):
                if word == '$WRANGLER' or word.startswith('wrangler@'):
                    found.append((step, words[i + 1:]))
                    break
    return found


def d1(name):
    """The workflow's `wrangler d1` commands: (step, subcommand, the words after it)."""
    found = []
    for step, words in wrangler(name):
        if words[:1] == ['d1']:
            rest = words[1:]
            two = rest[0] in ('migrations', 'time-travel')
            found.append((step, ' '.join(rest[:2 if two else 1]), rest[2 if two else 1:]))
    return found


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
        seen = 0
        for name in ALL:
            for step, subcommand, args in d1(name):
                seen += 1
                with self.subTest(workflow=name, step=step.get('name'), command=subcommand):
                    self.assertEqual(args[:2], ['$D1_DATABASE', '$WRANGLER_ENV'])
        self.assertGreaterEqual(seen, 10, 'the D1 commands were not found: has the way they are written changed?')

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
        for name in ('deploy.yml', 'd1-import.yml', 'r2-upload.yml'):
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
        for name, job_name in (('deploy.yml', 'deploy'), ('d1-import.yml', 'import'), ('r2-upload.yml', 'upload')):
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


class TheDeployNeverWritesTheLiveDatabase(unittest.TestCase):
    def test_its_own_d1_commands_only_read(self):
        found = d1('deploy.yml')
        self.assertEqual(sorted({subcommand for _, subcommand, _ in found}), ['execute', 'export', 'info'])
        for step, subcommand, args in found:
            with self.subTest(step=step.get('name')):
                self.assertNotIn('--file', args)
                if subcommand == 'execute':
                    sql = args[args.index('--command') + 1]
                    self.assertRegex(sql.strip(), r'(?i)^SELECT\b')
                    self.assertIsNone(WRITING_SQL.search(sql), 'a statement that writes, in the deploy')

    def test_the_steps_that_write_are_the_tools_seed_and_migrate_and_they_are_pre_prod_only(self):
        actions = [(tool_action(step), step) for _, _, step in steps('deploy.yml') if tool_action(step)]
        self.assertEqual([action for action, _ in actions], ['release-gate', 'check-env', 'check-access', 'seed', 'migrate', 'verify-deploy'])
        seed, migrate = dict(actions)['seed'], dict(actions)['migrate']
        self.assertEqual(seed['if'], "env.ENVIRONMENT == 'preprod'")
        self.assertEqual(sorted(seed['with']), ['cloudflare-account-id', 'cloudflare-api-token'], 'the action takes no environment')
        self.assertEqual(migrate['if'], "env.ENVIRONMENT == 'preprod'")
        self.assertEqual(migrate['with']['env'], 'preprod', 'the environment is written out, not taken from the input')
        self.assertEqual(jobs('deploy.yml')['deploy']['env']['ENVIRONMENT'], '${{ inputs.environment }}')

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

    def test_only_the_import_writes_the_live_database_and_only_by_hand(self):
        self.assertEqual(sorted(triggers('d1-import.yml')), ['workflow_dispatch'])
        environment = triggers('d1-import.yml')['workflow_dispatch']['inputs']['environment']
        self.assertEqual((environment['type'], environment['options'], environment['default']), ('choice', ['preprod', 'production'], 'preprod'))
        migrating = [step for _, _, step in steps('d1-import.yml') if tool_action(step) == 'migrate']
        self.assertEqual(len(migrating), 1)
        self.assertEqual(migrating[0]['with']['env'], '${{ inputs.environment }}')
        for name in ('r2-upload.yml', 'ci.yml'):
            self.assertEqual(d1(name), [], f'{name} runs a D1 command')
            self.assertFalse({tool_action(step) for _, _, step in steps(name)} & {'migrate', 'seed'}, name)
        self.assertNotIn('seed', [tool_action(step) for _, _, step in steps('d1-import.yml')], 'only the deploy copies the live database on every run')


class PreProdIsItsOwnPlace(unittest.TestCase):
    def test_only_the_deploy_job_runs_in_the_github_environment_preprod(self):
        declared = {name: {job_name: job['environment'] for job_name, job in jobs(name).items() if 'environment' in job} for name in ALL}
        self.assertEqual(declared, {
            'ci.yml': {},
            'd1-import.yml': {'import': 'production'},
            'deploy.yml': {'deploy': '${{ inputs.environment }}'},
            'harvest-probe.yml': {},
            'r2-upload.yml': {'upload': 'production'},
            'release.yml': {},
        })
        self.assertEqual(sorted(triggers('deploy.yml')), ['workflow_call', 'workflow_dispatch'])
        self.assertTrue(triggers('deploy.yml')['workflow_call']['inputs']['environment']['required'])

    def test_the_guards_let_pre_prod_run_from_main_only_and_refuse_any_other_environment(self):
        secrets = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
                   'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret'}
        # (environment, ref, does the deploy's Guard pass, does the import's).
        # A release runs from main like every deploy. A `production` import may
        # still start on a branch (a data bump's, before its merge): what it may
        # do there is the release gate's to decide, further down the job.
        cases = [
            ('preprod', 'refs/heads/main', True, True),
            ('preprod', 'refs/heads/a-branch', False, False),
            ('preprod', 'refs/tags/v1', False, False),
            ('production', 'refs/heads/main', True, True),
            ('production', 'refs/heads/a-branch', False, True),
            ('production', 'refs/tags/v1', False, True),
            ('staging', 'refs/heads/main', False, False),
            ('', 'refs/heads/main', False, False),
        ]
        for column, (name, job_name) in enumerate((('deploy.yml', 'deploy'), ('d1-import.yml', 'import'))):
            job = jobs(name)[job_name]
            guard = job['steps'][0]
            self.assertEqual(guard['name'], 'Guard', f'{name}: the guard is the first step')
            for environment, ref, *passing in cases:
                passes = passing[column]
                with self.subTest(workflow=name, environment=environment, ref=ref), tempfile.TemporaryDirectory() as tmp:
                    done = run_step(job, guard, {**secrets, 'ENVIRONMENT': environment, 'GITHUB_REF': ref, 'GITHUB_REPOSITORY': 'owner/repo',
                                                 'SHA': A_SHA, 'GITHUB_SHA': A_SHA}, tmp)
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
                    'GITHUB_REPOSITORY': 'owner/repo', 'SHA': sha, 'GITHUB_SHA': A_SHA}, tmp)
                self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)
                if not passes:
                    self.assertIn('::error title=Not deployed::', done.stdout)

    def guard_without(self, environment, *missing):
        """Runs the deploy's Guard on main with every secret set but the `missing` ones, which GitHub gives as ''."""
        job = jobs('deploy.yml')['deploy']
        env = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
               'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret', 'ENVIRONMENT': environment,
               'GITHUB_REF': 'refs/heads/main', 'GITHUB_REPOSITORY': 'owner/repo', 'SHA': A_SHA, 'GITHUB_SHA': A_SHA,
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
        self.assertEqual(jobs('deploy.yml')['deploy']['concurrency'], {'group': 'deploy-${{ inputs.environment }}', 'cancel-in-progress': False})
        self.assertEqual(workflow('d1-import.yml')['concurrency'],
                         {'group': "${{ inputs.environment == 'preprod' && 'deploy-preprod' || 'd1-write' }}", 'cancel-in-progress': False})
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

    def test_a_deploy_checks_copies_migrates_deploys_confirms_and_then_smoke_checks_in_that_order(self):
        def at(action):
            return index('deploy.yml', 'deploy', lambda step: tool_action(step) == action)
        deploys = index('deploy.yml', 'deploy', lambda step: any(w[:1] == ['$WRANGLER'] and w[1:2] == ['deploy'] for w in commands(step.get('run', ''))))
        smokes = index('deploy.yml', 'deploy', lambda step: any('backend/smoke.py' in w for w in commands(step.get('run', ''))))
        order = [at('release-gate'), at('check-env'), at('check-access'), at('seed'), at('migrate'), deploys, at('verify-deploy'), smokes]
        self.assertEqual(order, sorted(order))
        first_d1 = min(i for i, step in enumerate(jobs('deploy.yml')['deploy']['steps'])
                       if any(word == 'd1' for words in commands(step.get('run', '')) for word in words[1:2] if words[0] == '$WRANGLER'))
        self.assertLess(at('migrate'), first_d1, 'the twin is copied and migrated before it is first read')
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
                        self.assertRegex(uses, '^' + re.escape(TOOL) + r'(release-gate|check-env|check-access|seed|migrate|verify-deploy|flags-check)@v\d+\.\d+\.\d+$')
        self.assertEqual(len(versions), 12)
        self.assertEqual(len(set(versions)), 1, 'every line names the same version')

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
        self.assertEqual(len(tools), 7)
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
                else:
                    self.assertEqual(started_by, ['workflow_dispatch'], 'started by hand only')

    def test_a_manual_run_of_the_deploy_offers_pre_prod_only(self):
        manual = triggers('deploy.yml')['workflow_dispatch']['inputs']
        self.assertEqual(sorted(manual), ['environment', 'pending_ok'])
        self.assertEqual((manual['environment']['type'], manual['environment']['options'], manual['environment']['default']),
                         ('choice', ['preprod'], 'preprod'))
        called = triggers('deploy.yml')['workflow_call']['inputs']
        self.assertEqual(sorted(called), ['environment', 'pending_ok', 'sha'])
        self.assertEqual((called['sha']['type'], called['sha']['required']), ('string', True))

    def test_the_release_is_started_by_hand_with_a_commit_and_deploys_exactly_that_commit(self):
        self.assertEqual(sorted(triggers('release.yml')), ['workflow_dispatch'])
        inputs = triggers('release.yml')['workflow_dispatch']['inputs']
        self.assertEqual(sorted(inputs), ['sha'])
        self.assertEqual((inputs['sha']['type'], inputs['sha']['required']), ('string', True))
        self.assertNotIn('default', inputs['sha'])
        self.assertEqual(sorted(jobs('release.yml')), ['production'])
        job = jobs('release.yml')['production']
        self.assertEqual(job['uses'], DEPLOY)
        self.assertEqual(job['with'], {'environment': 'production', 'sha': '${{ inputs.sha }}', 'pending_ok': False})
        self.assertEqual(job['secrets'], 'inherit')
        self.assertNotIn('if', job)
        self.assertNotIn('steps', job, 'the release has no step of its own: everything it does is the deploy job')

    def test_the_gate_sits_in_the_job_that_deploys_before_any_step_that_runs_a_file_of_the_commit(self):
        job_steps = jobs('deploy.yml')['deploy']['steps']
        gates = [i for i, step in enumerate(job_steps) if tool_action(step) == 'release-gate']
        self.assertEqual(len(gates), 1)
        gate = job_steps[gates[0]]
        self.assertEqual(gate['if'], "inputs.environment == 'production'", 'an input, which no step can change; a step can change env')
        self.assertNotIn('continue-on-error', gate)
        self.assertEqual(gate['with'], {'sha': '${{ env.SHA }}', 'cloudflare-api-token': '${{ secrets.CLOUDFLARE_API_TOKEN }}',
                                        'cloudflare-account-id': '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}'},
                         'the commit it is asked about is the commit deployed; the repository, the checkout and the Worker config are the action\'s defaults')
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
        self.assertEqual(jobs('d1-import.yml')['import']['permissions'], GATE_READS)
        # A called workflow gets no more than its caller grants, so each caller grants the same.
        for name, job_name in (('ci.yml', 'deploy-preprod'), ('release.yml', 'production')):
            with self.subTest(workflow=name):
                self.assertEqual(jobs(name)[job_name]['permissions'], GATE_READS)
        for name in ALL:
            self.assertEqual(workflow(name)['permissions'], {'contents': 'read'}, f'{name}: no job gets more by default')
            for job_name, job in jobs(name).items():
                for scope, level in job.get('permissions', {}).items():
                    self.assertEqual(level, 'read', f'{name} {job_name}: {scope} is not read-only')


class AMigrationReachesTheLiveDatabaseOnlyThroughTheGate(unittest.TestCase):
    """A `production` import that would apply a migration must pass the release gate first:
    the commit is on main and pre-prod, which applied the migration to a copy of the
    live database when it deployed, is running it now."""

    LISTS = 'List the migrations the live database has (production)'
    DECIDES = 'pending'
    PRODUCTION = "env.ENVIRONMENT == 'production'"

    def at(self, wanted):
        return index('d1-import.yml', 'import', wanted)

    def decide(self, applied):
        """Runs the step that decides, over what the live database is said to list; returns (the run, its outputs)."""
        job, step = named('d1-import.yml', self.DECIDES)
        with tempfile.TemporaryDirectory() as tmp:
            listed, output = Path(tmp) / 'applied.json', Path(tmp) / 'output'
            if applied is not None:
                listed.write_text(applied if isinstance(applied, str) else
                                  json.dumps([{'results': [{'name': name} for name in applied], 'success': True, 'meta': {}}]))
            output.touch()
            done = run_step(job, step, {'APPLIED': str(listed), 'GITHUB_OUTPUT': str(output)}, workdir(job, step))
            return done, output.read_text().splitlines()

    def test_the_question_is_asked_of_the_live_database_and_only_read(self):
        job, step = named('d1-import.yml', self.LISTS)
        self.assertEqual(step['if'], self.PRODUCTION)
        asked = [(subcommand, args) for found, subcommand, args in d1('d1-import.yml') if found.get('name') == self.LISTS]
        self.assertEqual(len(asked), 1)
        subcommand, args = asked[0]
        self.assertEqual((subcommand, args[:2]), ('execute', ['$D1_DATABASE', '$WRANGLER_ENV']))
        self.assertIn('--remote', args)
        self.assertNotIn('--file', args)
        self.assertEqual(args[args.index('--command') + 1], 'SELECT name FROM d1_migrations')
        _, decides = named('d1-import.yml', self.DECIDES)
        self.assertEqual(step['env']['APPLIED'], decides['env']['APPLIED'], 'the step that decides reads what this one wrote')
        self.assertNotIn('continue-on-error', step)

    def test_the_table_and_the_directory_it_names_are_the_worker_configs(self):
        sys_path = str(REPO / 'backend')
        code = ('import json, sys; sys.path.insert(0, sys.argv[1]); import worker_config as w; '
                'c = json.loads(w.strip_jsonc(w.CONFIG.read_text(encoding="utf-8"))); '
                'print(json.dumps([c["d1_databases"], c["env"]["preprod"]["d1_databases"]]))')
        live, twin = json.loads(subprocess.run(['python3', '-c', code, sys_path], capture_output=True, text=True, check=True).stdout)
        for databases in (live, twin):
            self.assertEqual([(db['binding'], db.get('migrations_dir'), db.get('migrations_table', 'd1_migrations')) for db in databases],
                             [('DB', 'migrations', 'd1_migrations')], 'wrangler records applied migrations in d1_migrations unless the config says otherwise')
        _, decides = named('d1-import.yml', self.DECIDES)
        helper = [words for words in commands(decides['run']) if 'd1/pending_migrations.py' in ' '.join(words)]
        self.assertEqual(len(helper), 1)
        self.assertEqual(helper[0][helper[0].index('--dir') + 1], 'migrations')
        self.assertEqual(sorted(p.name for p in (workdir(*named('d1-import.yml', self.DECIDES)) / 'migrations').glob('*.sql'))[:1], ['0001_init.sql'])

    def test_it_says_none_is_pending_only_when_the_live_database_lists_every_migration_file(self):
        files = sorted(p.name for p in (REPO / 'backend' / 'migrations').glob('*.sql'))
        self.assertGreaterEqual(len(files), 3)
        done, outputs = self.decide(files)
        self.assertEqual((done.returncode, outputs), (0, ['pending=false']), done.stdout + done.stderr)
        for applied in (files[:-1], files[1:], []):
            with self.subTest(applied=applied):
                done, outputs = self.decide(applied)
                self.assertEqual((done.returncode, outputs), (0, ['pending=true']), done.stdout + done.stderr)
                for name in sorted(set(files) - set(applied)):
                    self.assertIn(name, done.stdout)

    def test_when_the_list_cannot_be_read_the_run_stops_and_nothing_is_decided(self):
        for what, applied in (('no file', None), ('empty', ''), ('an error', '{"error": {"text": "no such table: d1_migrations"}}'),
                              ('a failed statement', '[{"results": [], "success": false}]'), ('no statement', '[]')):
            with self.subTest(what):
                done, outputs = self.decide(applied)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(outputs, [], 'an output was written although the question went unanswered')

    def test_the_gate_is_asked_unless_none_is_known_to_be_pending(self):
        gates = [step for _, _, step in steps('d1-import.yml') if tool_action(step) == 'release-gate']
        self.assertEqual(len(gates), 1)
        gate = gates[0]
        self.assertEqual(gate['if'], f"{self.PRODUCTION} && steps.pending.outputs.pending != 'false'",
                         'asked for production whenever the step above did not say pending=false: a skipped or changed step asks it too')
        self.assertNotIn('continue-on-error', gate)
        self.assertEqual(gate['with'], {'sha': '${{ github.sha }}', 'clone': '${{ github.workspace }}',
                                        'cloudflare-api-token': '${{ secrets.CLOUDFLARE_API_TOKEN }}',
                                        'cloudflare-account-id': '${{ secrets.CLOUDFLARE_ACCOUNT_ID }}'})
        _, decides = named('d1-import.yml', self.DECIDES)
        self.assertEqual((decides['id'], decides['if']), ('pending', self.PRODUCTION))
        self.assertNotIn('continue-on-error', decides)
        checkouts = [step for _, _, step in steps('d1-import.yml') if step.get('uses', '').startswith('actions/checkout@') and 'repository' not in step.get('with', {})]
        self.assertEqual([step.get('with') for step in checkouts], [None], 'the run\'s own commit is checked out, the one the gate is asked about')

    def test_the_gate_comes_before_every_step_that_writes_the_database(self):
        gate = self.at(lambda step: tool_action(step) == 'release-gate')
        lists = self.at(lambda step: step.get('name') == self.LISTS)
        decides = self.at(lambda step: step.get('id') == self.DECIDES)
        migrates = self.at(lambda step: tool_action(step) == 'migrate')
        self.assertEqual([lists, decides, gate], [gate - 2, gate - 1, gate], 'listed, decided, gated, with nothing between')
        self.assertLess(gate, migrates)
        writing = {found['name'] for found, subcommand, args in d1('d1-import.yml')
                   if subcommand == 'migrations apply' or '--file' in args
                   or ('--command' in args and WRITING_SQL.search(args[args.index('--command') + 1]))}
        self.assertEqual(writing, {'Import'}, 'the one wrangler command that writes: has the way the workflow writes changed?')
        writes = [i for i, step in enumerate(jobs('d1-import.yml')['import']['steps'])
                  if tool_action(step) in ('migrate', 'seed') or step.get('name') in writing]
        self.assertEqual(len(writes), 2, 'the migrate step and the import')
        self.assertLess(gate, min(writes))


class TheSwitches(unittest.TestCase):
    """flags.json is checked against the code on every pull request, and no workflow touches a switch store.

    A store is written by the tool's flip command alone, run by hand with the owner's recorded
    word for a live switch (docs/adr/0004-feature-switches-read-through-openfeature-and-a-public-release-notes-page.md)."""

    @staticmethod
    def loads_the_worker(step):
        """Whether the step runs or bundles the Worker's code, and so needs its dependencies."""
        run = step.get('run', '')
        return any(word in run for word in ('backend/src/', 'test:landing', 'test:shell', 'test:flags', 'test:rollout', 'test:smoke', 'test:config', 'deploy'))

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

    def test_no_workflow_reads_or_writes_a_switch_store(self):
        for name in ALL:
            for step, words in wrangler(name):
                with self.subTest(workflow=name, step=step.get('name')):
                    self.assertNotEqual(words[:1], ['kv'], 'a wrangler command on a key-value store')
            for value in given(name):
                with self.subTest(workflow=name):
                    self.assertNotRegex(value, r'^flags$|portfolio-app\b.*\bflags\b|\bkv\b', 'the tool\'s flags command, or a key-value store')

    def test_the_tests_and_the_bundle_of_a_pull_request_have_the_workers_dependencies(self):
        test = jobs('ci.yml')['test']['steps']
        installs = index('ci.yml', 'test', lambda step: step.get('working-directory') == 'backend' and 'npm ci' in step.get('run', ''))
        self.assertEqual(commands(test[installs]['run']), [['npm', 'ci', '--ignore-scripts']])
        loading = [i for i, step in enumerate(test) if self.loads_the_worker(step)]
        self.assertGreaterEqual(len(loading), 8)
        self.assertLess(installs, min(loading), test[min(loading)].get('name'))
        unit = named('ci.yml', 'Worker unit tests')[1]
        self.assertEqual(commands(unit['run']), [['node', '--experimental-strip-types', '--test', 'backend/src/test_index.mjs', 'backend/src/flags.test.mjs']])
        in_workerd = [step for step in test if 'test:flags' in step.get('run', '')]
        self.assertEqual([step['env'] for step in in_workerd], [{'SITE_THEMES_DIR': '${{ github.workspace }}/site-themes'}])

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
        self.assertEqual(served, [['python3', 'tools/check_provenance.py', 'dist/elections/india/data', '--remote', '$BASE/elections/india/']],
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
        self.assertEqual(at, len(job['steps']) - 1, 'the last step: nothing after it could run on its failure and end the job another way')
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

    def test_one_run_at_a_time_and_the_probe_ends_itself_before_the_job_is_cancelled(self):
        self.assertEqual(workflow(self.NAME)['concurrency'], {'group': 'harvest-probe', 'cancel-in-progress': False})
        minutes = jobs(self.NAME)['probe']['timeout-minutes']
        self.assertLessEqual(minutes, 60)
        self.assertGreaterEqual(minutes * 60 - RUN_LIMIT, 5 * 60, 'time left for the setup steps and for printing the table')


if __name__ == '__main__':
    unittest.main()
