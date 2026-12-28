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

They hold the rules that keep a pre-prod step off the live database and a merge
from writing it. They show what the files say and what those few steps do; what
a real run does on GitHub and Cloudflare, only a real run shows: see
docs/adr/0001-pre-prod-twin-on-the-shared-pre-prod-host.md.
"""
import os
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError as error:  # pragma: no cover
    raise ImportError('backend/test_workflows.py parses the workflow files with PyYAML: pip install -r requirements.txt') from error

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / '.github' / 'workflows'
ALL = ('ci.yml', 'd1-import.yml', 'deploy.yml', 'r2-upload.yml')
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
    """Runs a step's script the way a runner does (`bash -e`), with `env` for its variables."""
    base = {'PATH': os.environ['PATH'], 'HOME': os.environ.get('HOME', '')}
    return subprocess.run(['bash', '-e', '-c', step['run']], env={**base, **env}, cwd=cwd, capture_output=True, text=True)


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
            'preprod': ['WORKER=election-atlas-preprod', 'D1_DATABASE=election-atlas-preprod',
                        'R2_BUCKET=election-atlas-docs-preprod', 'WRANGLER_ENV=--env preprod'],
            'production': ['WORKER=election-atlas', 'D1_DATABASE=election-atlas', 'R2_BUCKET=election-atlas-docs', 'WRANGLER_ENV='],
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

    def test_the_names_are_read_before_any_step_that_reaches_cloudflare(self):
        for name, job_name in (('deploy.yml', 'deploy'), ('d1-import.yml', 'import'), ('r2-upload.yml', 'upload')):
            job_steps = jobs(name)[job_name]['steps']
            reads = index(name, job_name, lambda s: any(w[-1:] == ['$GITHUB_ENV'] and 'tee' in w for w in commands(s.get('run', ''))))
            uses = [i for i, step in enumerate(job_steps)
                    if tool_action(step) or any(word in ('$D1_DATABASE', '$R2_BUCKET', '$WRANGLER_ENV', '$WRANGLER')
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
        self.assertEqual([action for action, _ in actions], ['check-env', 'check-access', 'seed', 'migrate', 'verify-deploy'])
        seed, migrate = dict(actions)['seed'], dict(actions)['migrate']
        self.assertEqual(seed['if'], "env.ENVIRONMENT == 'preprod'")
        self.assertEqual(sorted(seed['with']), ['cloudflare-account-id', 'cloudflare-api-token'], 'the action takes no environment')
        self.assertEqual(migrate['if'], "env.ENVIRONMENT == 'preprod'")
        self.assertEqual(migrate['with']['env'], 'preprod', 'the environment is written out, not taken from the input')
        self.assertEqual(jobs('deploy.yml')['deploy']['env']['ENVIRONMENT'], '${{ inputs.environment }}')

    def test_ci_reaches_cloudflare_only_through_the_two_deploys(self):
        for value in given('ci.yml'):
            self.assertNotIn('secrets.', value)
        for step, words in wrangler('ci.yml'):
            self.assertEqual(words[:2], ['deploy', '--dry-run'], step.get('name'))
        self.assertEqual([tool_action(step) for _, _, step in steps('ci.yml') if tool_action(step)], ['check-env'])
        self.assertEqual(d1('ci.yml'), [])
        calls = {job_name: job for job_name, job in jobs('ci.yml').items() if 'uses' in job}
        self.assertEqual(sorted(calls), ['deploy-preprod', 'deploy-production'])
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
            'r2-upload.yml': {'upload': 'production'},
        })
        self.assertEqual(sorted(triggers('deploy.yml')), ['workflow_call', 'workflow_dispatch'])
        manual = triggers('deploy.yml')['workflow_dispatch']['inputs']['environment']
        self.assertEqual((manual['options'], manual['default']), (['preprod', 'production'], 'preprod'))
        self.assertTrue(triggers('deploy.yml')['workflow_call']['inputs']['environment']['required'])

    def test_the_guards_let_pre_prod_run_from_main_only_and_refuse_any_other_environment(self):
        secrets = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
                   'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret'}
        cases = [
            ('preprod', 'refs/heads/main', secrets, True),
            ('preprod', 'refs/heads/a-branch', secrets, False),
            ('preprod', 'refs/tags/v1', secrets, False),
            ('production', 'refs/heads/main', secrets, True),
            ('production', 'refs/heads/a-branch', secrets, True),
            ('staging', 'refs/heads/main', secrets, False),
            ('', 'refs/heads/main', secrets, False),
        ]
        for name, job_name in (('deploy.yml', 'deploy'), ('d1-import.yml', 'import')):
            job = jobs(name)[job_name]
            guard = job['steps'][0]
            self.assertEqual(guard['name'], 'Guard', f'{name}: the guard is the first step')
            for environment, ref, env, passes in cases:
                with self.subTest(workflow=name, environment=environment, ref=ref), tempfile.TemporaryDirectory() as tmp:
                    done = run_step(job, guard, {**env, 'ENVIRONMENT': environment, 'GITHUB_REF': ref, 'GITHUB_REPOSITORY': 'owner/repo'}, tmp)
                    self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)
                    if not passes:
                        self.assertIn('::error title=', done.stdout)

    def guard_without(self, environment, *missing):
        """Runs the deploy's Guard on main with every secret set but the `missing` ones, which GitHub gives as ''."""
        job = jobs('deploy.yml')['deploy']
        env = {'CLOUDFLARE_API_TOKEN': 'token', 'CLOUDFLARE_ACCOUNT_ID': 'account',
               'CF_ACCESS_CLIENT_ID': 'id', 'CF_ACCESS_CLIENT_SECRET': 'secret', 'ENVIRONMENT': environment,
               'GITHUB_REF': 'refs/heads/main', 'GITHUB_REPOSITORY': 'owner/repo', **dict.fromkeys(missing, '')}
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

    def test_a_merge_deploys_to_pre_prod_first_and_to_the_live_site_only_after_it(self):
        ci = jobs('ci.yml')
        for job_name, needs, environment in (('deploy-preprod', 'test', 'preprod'), ('deploy-production', 'deploy-preprod', 'production')):
            job = ci[job_name]
            with self.subTest(job=job_name):
                self.assertEqual(job['needs'], needs)
                self.assertEqual(job['if'], ON_MERGE)
                self.assertEqual(job['uses'], './.github/workflows/deploy.yml')
                self.assertEqual(job['with'], {'environment': environment, 'pending_ok': False})
        self.assertEqual(sorted(ci), ['deploy-preprod', 'deploy-production', 'test'])

    def test_every_workflow_that_reaches_cloudflare_checks_the_config_first(self):
        for name in ALL:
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
        order = [at('check-env'), at('check-access'), at('seed'), at('migrate'), deploys, at('verify-deploy'), smokes]
        self.assertEqual(order, sorted(order))
        first_d1 = min(i for i, step in enumerate(jobs('deploy.yml')['deploy']['steps'])
                       if any(word == 'd1' for words in commands(step.get('run', '')) for word in words[1:2] if words[0] == '$WRANGLER'))
        self.assertLess(at('migrate'), first_d1, 'the twin is copied and migrated before it is first read')
        access = jobs('deploy.yml')['deploy']['steps'][at('check-access')]
        self.assertEqual((access['if'], access['with']['env']), ("env.ENVIRONMENT == 'preprod'", 'preprod'))

    def test_the_tools_actions_are_taken_at_v1(self):
        for name in ALL:
            for _, _, step in steps(name):
                uses = step.get('uses', '')
                if uses.startswith('akshaydev17-portfolio-apps/'):
                    with self.subTest(workflow=name, uses=uses):
                        self.assertRegex(uses, '^' + re.escape(TOOL) + r'(check-env|check-access|seed|migrate|verify-deploy)@v1$')

    def test_the_deploy_carries_the_commit_and_the_environment(self):
        deploys = [words for _, words in wrangler('deploy.yml') if words[:1] == ['deploy']]
        self.assertEqual(deploys, [['deploy', '$WRANGLER_ENV', '--tag', '$GITHUB_SHA', '--message', '$GITHUB_SHA']])
        verify = [step for _, _, step in steps('deploy.yml') if tool_action(step) == 'verify-deploy'][0]
        self.assertEqual((verify['with']['env'], verify['with']['sha']), ('${{ env.ENVIRONMENT }}', '${{ github.sha }}'))


class TheServiceToken(unittest.TestCase):
    def test_only_the_pre_prod_deploy_is_handed_it(self):
        for name in ALL:
            uses = [value for value in given(name) if 'CF_ACCESS_' in value and 'secrets.' in value]
            with self.subTest(workflow=name):
                if name != 'deploy.yml':
                    self.assertEqual(uses, [])
                    continue
                self.assertEqual(len(uses), 6, 'two values for the Guard step and the two steps that ask the pre-prod host')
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


if __name__ == '__main__':
    unittest.main()
