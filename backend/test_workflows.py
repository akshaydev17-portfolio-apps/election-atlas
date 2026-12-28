#!/usr/bin/env python3
"""What the workflows may and may not do to each environment's database and bucket.

    python3 -m unittest discover -s backend -p 'test_*.py'

These read the workflow files as text; nothing is run. They hold the rules that keep
a pre-prod step off the live database and a merge from writing it:

  * a step never names a database or a bucket itself: it uses the names
    backend/worker_config.py read from the Worker config for the job's environment,
    and every wrangler D1 command selects that environment;
  * the deploy writes no database but pre-prod's, and only through the tool's
    migrate step; the live database is written by "Import into D1" alone, by hand;
  * only deploy.yml's job runs in the GitHub environment `preprod`;
  * a merge deploys to pre-prod first and to the live site only after it;
  * the sign-in gate's service token is read only by the pre-prod deploy.

They prove what the files say, not what a run does: see docs/adr/0001.
"""
import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / '.github' / 'workflows'
TOOL = 'akshaydev17-portfolio-apps/my-skills-package/actions/'
D1_COMMAND = re.compile(r'\$WRANGLER d1 ([a-z-]+(?: (?:apply|info|restore|list))?)')
WRITING_SQL = re.compile(r'\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|VACUUM)\b')
PREPROD_FROM_MAIN = '[ "$ENVIRONMENT" = preprod ] && [ "$GITHUB_REF" != refs/heads/main ]'


def code(name):
    """The workflow's lines that are not comments, with shell line continuations joined."""
    lines = [line for line in (WORKFLOWS / name).read_text(encoding='utf-8').splitlines() if not line.lstrip().startswith('#')]
    return re.sub(r'\\\n\s*', '', '\n'.join(lines))


def steps(name):
    """The workflow's steps, each as its text: a step starts at `- ` under `steps:`."""
    return [chunk for chunk in re.split(r'\n(?= {6}- )', code(name)) if chunk.startswith('      - ')]


def d1_lines(name):
    return [line.strip() for line in code(name).splitlines() if '$WRANGLER d1 ' in line]


class DatabaseNames(unittest.TestCase):
    """No step can run against one environment's database under the other's name."""

    def test_every_wrangler_d1_command_takes_its_database_and_environment_from_the_config(self):
        seen = 0
        for name in ('deploy.yml', 'd1-import.yml'):
            for line in d1_lines(name):
                seen += 1
                with self.subTest(workflow=name, line=line):
                    self.assertRegex(line, r'\$WRANGLER d1 [a-z-]+(?: [a-z-]+)? "\$D1_DATABASE" \$WRANGLER_ENV( |$)')
        self.assertGreaterEqual(seen, 10, 'the D1 commands were not found: has the way they are written changed?')

    def test_no_step_names_a_database_or_a_bucket(self):
        for path in sorted(WORKFLOWS.glob('*.yml')):
            for line in code(path.name).splitlines():
                if line.lstrip().startswith('description:'):
                    continue
                with self.subTest(workflow=path.name, line=line.strip()):
                    self.assertNotRegex(line, r'election-atlas(-docs)?(-preprod)?(?![\w/-])(?<!work/election-atlas)',
                                        'a database, bucket or Worker name written in a step')

    def test_the_names_come_from_the_worker_config_before_any_cloudflare_step(self):
        for name in ('deploy.yml', 'd1-import.yml', 'r2-upload.yml'):
            text = code(name)
            with self.subTest(workflow=name):
                reads = text.index('worker_config.py "$ENVIRONMENT" | tee -a "$GITHUB_ENV"')
                first_use = min(text.index(marker) for marker in ('$D1_DATABASE', '$R2_BUCKET', TOOL) if marker in text)
                self.assertLess(reads, first_use)
                self.assertIn('ENVIRONMENT: ${{ inputs.environment }}', text)

    def test_the_upload_fills_the_bucket_the_config_names(self):
        self.assertIn('r2_upload.py --atlas atlas-source/work/election-atlas --bucket "$R2_BUCKET"', code('r2-upload.yml'))


class TheDeployNeverWritesTheLiveDatabase(unittest.TestCase):
    def test_its_own_d1_commands_only_read(self):
        commands = sorted({D1_COMMAND.search(line).group(1) for line in d1_lines('deploy.yml')})
        self.assertEqual(commands, ['execute', 'export', 'info'])
        for line in d1_lines('deploy.yml'):
            self.assertNotIn('--file', line)
        self.assertIsNone(WRITING_SQL.search(code('deploy.yml')), 'a statement that writes, in the deploy')

    def test_the_one_step_that_writes_is_the_tools_migrate_and_it_is_pre_prod_only(self):
        migrating = [s for s in steps('deploy.yml') if f'{TOOL}migrate@' in s]
        self.assertEqual(len(migrating), 1)
        self.assertIn("\n        if: env.ENVIRONMENT == 'preprod'\n", migrating[0])
        self.assertIn('\n          env: preprod\n', migrating[0], 'the environment is written out, not taken from the input')
        for step in steps('deploy.yml'):
            if f'{TOOL}seed@' in step or 'migrations apply' in step or 'time-travel restore' in step:
                self.fail(f'another step that writes a database:\n{step}')

    def test_ci_runs_no_cloudflare_step_but_the_two_deploys(self):
        text = code('ci.yml')
        self.assertEqual(re.findall(r'secrets[.:]\s*\S+', text), ['secrets: inherit', 'secrets: inherit'])
        self.assertNotIn('$WRANGLER', text)
        self.assertEqual(re.findall(re.escape(TOOL) + r'([a-z-]+)@', text), ['check-env'])

    def test_only_the_import_writes_the_live_database_and_only_by_hand(self):
        text = code('d1-import.yml')
        self.assertRegex(text, r'\non:\n  workflow_dispatch:\n    inputs:\n      environment:')
        self.assertNotRegex(text, r'\n  (push|pull_request|schedule|workflow_call|workflow_run):')
        self.assertIn('options: [preprod, production]\n        default: preprod', text)
        self.assertEqual(len([s for s in steps('d1-import.yml') if f'{TOOL}migrate@' in s and 'env: ${{ inputs.environment }}' in s]), 1)
        for name in ('r2-upload.yml', 'ci.yml'):
            self.assertEqual(d1_lines(name), [], f'{name} runs a D1 command')
            self.assertNotIn(f'{TOOL}migrate@', code(name))
            self.assertNotIn(f'{TOOL}seed@', code(name))


class PreProdIsItsOwnPlace(unittest.TestCase):
    def test_only_the_deploy_job_runs_in_the_github_environment_preprod(self):
        declared = {path.name: re.findall(r'\n    environment: (.+)', code(path.name)) for path in sorted(WORKFLOWS.glob('*.yml'))}
        self.assertEqual(declared, {
            'ci.yml': [],
            'd1-import.yml': ['production'],
            'deploy.yml': ['${{ inputs.environment }}'],
            'r2-upload.yml': ['production'],
        })

    def test_pre_prod_is_deployed_and_imported_from_main_only(self):
        for name in ('deploy.yml', 'd1-import.yml'):
            with self.subTest(workflow=name):
                guard = steps(name)[0]
                self.assertIn('- name: Guard', guard)
                self.assertIn(PREPROD_FROM_MAIN, guard)
                self.assertRegex(guard, r'preprod \| production\) ;;\n\s+\*\) echo "::error[^\n]*; exit 1 ;;')

    def test_each_environment_has_its_own_queue(self):
        self.assertIn('group: deploy-${{ inputs.environment }}\n      cancel-in-progress: false', code('deploy.yml'))
        self.assertIn("group: ${{ inputs.environment == 'preprod' && 'deploy-preprod' || 'd1-write' }}\n  cancel-in-progress: false", code('d1-import.yml'))
        self.assertIn('group: r2-upload-${{ inputs.environment }}\n  cancel-in-progress: false', code('r2-upload.yml'))

    def test_a_merge_deploys_to_pre_prod_first_and_to_the_live_site_only_after_it(self):
        text = code('ci.yml')
        on_merge = "    if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n    uses: ./.github/workflows/deploy.yml\n    with:\n      environment: "
        self.assertIn(f'  deploy-preprod:\n    needs: test\n{on_merge}preprod\n', text)
        self.assertIn(f'  deploy-production:\n    needs: deploy-preprod\n{on_merge}production\n', text)
        self.assertEqual(text.count('uses: ./.github/workflows/deploy.yml'), 2)

    def test_every_workflow_that_reaches_cloudflare_checks_the_config_first(self):
        for name in ('ci.yml', 'deploy.yml', 'd1-import.yml', 'r2-upload.yml'):
            checking = [s for s in steps(name) if f'{TOOL}check-env@v1' in s]
            with self.subTest(workflow=name):
                self.assertEqual(len(checking), 1)
                self.assertRegex(checking[0], r'path: \|\n\s+/elections\n\s+/work/election-atlas(\n|$)')
                self.assertNotIn('wrangler:', checking[0], 'left to find every tracked Worker config')
        text = code('deploy.yml')
        self.assertLess(text.index(f'{TOOL}check-env@v1'), text.index(f'{TOOL}check-access@v1'))
        self.assertLess(text.index(f'{TOOL}check-access@v1'), text.index(f'{TOOL}migrate@v1'))
        self.assertLess(text.index(f'{TOOL}migrate@v1'), text.index('$WRANGLER deploy '))
        self.assertLess(text.index('$WRANGLER deploy '), text.index(f'{TOOL}verify-deploy@v1'))
        self.assertLess(text.index(f'{TOOL}verify-deploy@v1'), text.index('backend/smoke.py'))

    def test_the_tools_actions_are_taken_at_v1(self):
        for path in sorted(WORKFLOWS.glob('*.yml')):
            for ref in re.findall(r'uses: (akshaydev17-portfolio-apps/\S+)', code(path.name)):
                with self.subTest(workflow=path.name, uses=ref):
                    self.assertRegex(ref, '^' + re.escape(TOOL) + r'(check-env|check-access|migrate|verify-deploy)@v1$')

    def test_the_deploy_carries_the_commit_and_the_environment(self):
        self.assertIn('$WRANGLER deploy $WRANGLER_ENV --tag "$GITHUB_SHA" --message "$GITHUB_SHA"', code('deploy.yml'))


class TheServiceToken(unittest.TestCase):
    def test_only_the_pre_prod_deploy_reads_it(self):
        for path in sorted(WORKFLOWS.glob('*.yml')):
            uses = [line.strip() for line in code(path.name).splitlines() if 'secrets.CF_ACCESS_' in line]
            with self.subTest(workflow=path.name):
                if path.name != 'deploy.yml':
                    self.assertEqual(uses, [])
                    continue
                self.assertEqual(len(uses), 5)
                for line in uses:
                    self.assertIn("${{ inputs.environment == 'preprod' && secrets.CF_ACCESS_CLIENT_", line)

    def test_without_it_the_hosted_checks_are_skipped_and_said_to_be(self):
        text = code('deploy.yml')
        self.assertIn('::warning title=Pre-prod pages NOT checked::', text)
        self.assertIn('were SKIPPED, not passed', text)
        self.assertIn('**Pre-prod pages were NOT checked by this run.**', text)
        gated = [s for s in steps('deploy.yml') if 'backend/smoke.py "$BASE"' in s or '--remote "$BASE/elections/india/"' in s]
        self.assertEqual(len(gated), 2)
        for step in gated:
            self.assertIn("\n        if: steps.target.outputs.check == 'true'\n", step)


if __name__ == '__main__':
    unittest.main()
