"""harvest-fund.yml, the second Harvester's workflow, is held to everything harvest-parliament.yml is.

    python3 -m unittest discover -s backend -p 'test_*.py'

The class here is TheParliamentHarvestWritesPreProdOnly (backend/test_workflows.py) read against the
other file: every test of it runs again on harvest-fund.yml, and the few that name what differs (the
schedule, the script that asks, the Harvester's name, the rollback, the time a pass may take) are
written again below. So the fund's workflow can write pre-prod's bucket and nothing else for the same
reasons the first one can: the bucket's name comes from the Worker config for the literal word
`preprod`, the key is the Harvester's own and only two steps hold it, the job that asks the source
holds no secret, nothing in the file names the live environment, and no job leaves a pre-prod
deployment record.

What it cannot show: what GitHub does with the file. That `deployment: false` leaves no deployment
record, and that a job of four hours is let to run, are GitHub's to show on the first run.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_workflows as base  # noqa: E402
from test_workflows import commands, jobs, named, run_step, steps, triggers, workflow  # noqa: E402

sys.path.insert(0, str(HERE.parent))
from harvest import fund  # noqa: E402


class TheFundHarvestWritesPreProdOnly(base.TheParliamentHarvestWritesPreProdOnly):
    """harvest-fund.yml sends some thousands of requests a week to mplads.mospi.gov.in and writes one
    bucket: pre-prod's. It publishes with the first Harvester's key, and with its guard."""

    NAME = base.FUND
    CHECKS = 'The key is there and reads the pre-prod bucket, before anything is asked of the portal'

    def test_a_daily_schedule_and_a_person_start_it_and_the_only_thing_to_fill_in_is_a_rollback(self):
        """Weekly here: Saturday 20:43 UTC, away from the start of an hour and from the daily check at 21:17."""
        started_by = triggers(self.NAME)
        self.assertEqual(sorted(started_by), ['schedule', 'workflow_dispatch'])
        self.assertEqual(started_by['schedule'], [{'cron': '43 20 * * 6'}])
        self.assertEqual(started_by['workflow_dispatch'], {'inputs': {'rollback_to': {
            'description': started_by['workflow_dispatch']['inputs']['rollback_to']['description'], 'required': False, 'type': 'string', 'default': ''}}})

    def test_the_job_that_asks_sansad_holds_no_secret_and_can_only_read_the_repository(self):
        """The job that asks the portal: harvest/fund.py, in this job and in no other job of any workflow."""
        job = jobs(self.NAME)['harvest']
        for held in ('permissions', 'environment', 'env'):
            self.assertNotIn(held, job)
        self.assertEqual(workflow(self.NAME)['permissions'], {'contents': 'read'})
        for step in job['steps']:
            self.assertNotIn('env', step)
        asks = [words for step in job['steps'] for words in commands(step.get('run', '')) if words[:1] == ['python3']]
        self.assertEqual(asks, [['python3', 'harvest/fund.py', '--out', '$RUNNER_TEMP/mp/documents', '--report', '$RUNNER_TEMP/mp/harvest-report.json']])
        for name in base.ALL:
            for job_name, job, step in steps(name):
                ran = [word for words in commands(step.get('run', '')) for word in words]
                if (name, job_name) != (self.NAME, 'harvest'):
                    self.assertNotIn('harvest/fund.py', ran, f'{name} {job_name}: a second place the requests are sent from')
                if name == self.NAME:
                    self.assertNotIn('harvest/parliament.py', ran, 'the fund\'s run asks sansad.in nothing')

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
        self.assertEqual(records[records.index('--harvester') + 1], 'fund', 'its own alert issue and its own folder of check records')
        for other in ('ready', 'harvest', 'publish'):
            self.assertNotIn('permissions', jobs(self.NAME)[other], f'{other}: its token reads the repository and nothing else')

    def test_both_ways_of_running_the_publish_step_reach_the_script(self):
        """A rollback here puts back the fund alone: the roster is the other workflow's to roll back."""
        job, step = named(self.NAME, self.PUBLISHES)
        for rollback, want in (('', ['--documents', '{tmp}/mp/documents']), ('20270102T224300Z', ['--rollback-to', '20270102T224300Z', '--only', 'fund'])):
            with self.subTest(rollback=rollback), tempfile.TemporaryDirectory() as tmp:
                stub = Path(tmp) / 'bin'
                stub.mkdir()
                (stub / 'python3').write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$RUNNER_TEMP/argv"\n')
                (stub / 'python3').chmod(0o755)
                done = run_step(job, step, {'PATH': f'{stub}:{os.environ["PATH"]}', 'RUNNER_TEMP': tmp, 'ROLLBACK_TO': rollback, 'R2_BUCKET': 'the-bucket'}, tmp)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual((Path(tmp) / 'argv').read_text().split(),
                                 ['harvest/publish.py', '--instance', 'preprod', '--bucket', 'the-bucket', *[word.format(tmp=tmp) for word in want],
                                  '--report', f'{tmp}/mp/publish-report.json'])

    def test_one_run_at_a_time_and_the_harvest_ends_itself_before_the_job_is_cancelled(self):
        self.assertEqual(workflow(self.NAME)['concurrency'], {'group': 'harvest-fund-preprod', 'cancel-in-progress': False})
        self.assertNotEqual(workflow(self.NAME)['concurrency']['group'], workflow(base.HARVEST)['concurrency']['group'],
                            'a weekly pass of hours does not keep the daily check waiting')
        minutes = jobs(self.NAME)['harvest']['timeout-minutes']
        self.assertGreaterEqual(minutes * 60 - fund.RUN_LIMIT, 10 * 60, 'time left for the setup steps and for handing some hundreds of documents on')
        self.assertLessEqual(minutes, 360, 'GitHub ends a job at six hours whatever the file says')
        for job_name, job in jobs(self.NAME).items():
            if job_name != 'harvest':
                self.assertLessEqual(job['timeout-minutes'], 30)
            for step in job['steps']:
                self.assertNotIn('continue-on-error', step)

    def test_it_differs_from_the_first_harvesters_file_only_in_what_is_its_own(self):
        """Step for step the two files are one, but for the script that asks, the name of the Harvester, the kinds each
        rollback names, two step names and two time limits. A rule added to one and not the other shows here."""
        def shape(name):
            found = {}
            for job_name, job in jobs(name).items():
                found[job_name] = {key: value for key, value in job.items() if key not in ('steps', 'timeout-minutes')}
                found[job_name]['steps'] = [{key: value for key, value in step.items() if key not in ('name', 'run')} for step in job['steps']]
            return found
        self.assertEqual(shape(self.NAME), shape(base.HARVEST))
        own = {'harvest/fund.py': 'harvest/parliament.py', 'fund': 'parliament'}

        def ran(name, renamed):
            found = []
            for _, _, step in steps(name):
                if 'run' not in step:
                    continue
                found.append([])
                for words in commands(step['run']):
                    words = iter(words)
                    found[-1].append([renamed.get(word, word) for word in words if word != '--only' or not next(words)])
            return found
        self.assertEqual(ran(self.NAME, own), ran(base.HARVEST, {}))


if __name__ == '__main__':
    unittest.main()
