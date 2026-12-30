"""harvest-fund.yml, the second Harvester's workflow, is held to everything harvest-parliament.yml is.

    python3 -m unittest discover -s backend -p 'test_*.py'

The class here is TheParliamentHarvestWritesPreProdOnly (backend/test_workflows.py) read against the
other file: every test of it runs again on harvest-fund.yml, and the few that name what differs (the
schedule, the script that asks, the Harvester's name, the rollback, the time a pass may take) are
written again below. The first Harvester has since gained what the fund's has no use for (a full
pass on request, a rollback of one of two sets, the published manifest handed to the harvest job),
and the tests of those are written again, or left out, here. So the fund's workflow can write pre-prod's bucket and nothing else for the same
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

    # the fund's pass is always whole and reads nothing that is published: it has no `full` input and no published manifest
    test_the_harvest_step_asks_for_a_full_pass_only_when_a_person_ticked_it = None
    test_the_published_manifest_reaches_the_harvest_as_the_file_the_key_check_wrote = None

    def test_a_daily_schedule_and_a_person_start_it_and_the_only_things_to_fill_in_are_a_rollback_and_a_full_pass(self):
        """Weekly here: Saturday 20:43 UTC, away from the start of an hour and from the daily check at 21:17."""
        started_by = triggers(self.NAME)
        self.assertEqual(sorted(started_by), ['schedule', 'workflow_dispatch'])
        self.assertEqual(started_by['schedule'], [{'cron': '43 20 * * 6'}])
        self.assertEqual(started_by['workflow_dispatch'], {'inputs': {'rollback_to': {
            'description': started_by['workflow_dispatch']['inputs']['rollback_to']['description'], 'required': False, 'type': 'string', 'default': ''}}})

    def test_no_script_has_an_expression_written_into_it(self):
        for job_name, _, step in steps(self.NAME):
            with self.subTest(job=job_name, step=step.get('name')):
                self.assertNotIn('${{', step.get('run', ''), 'an input or an output reaches a script through its environment, never as its text')
        self.assertEqual(jobs(self.NAME)['publish']['env'], {'ROLLBACK_TO': '${{ inputs.rollback_to }}'})

    def test_nothing_in_the_file_names_the_live_environment_or_anything_of_it(self):
        doc = workflow(self.NAME)
        self.assertEqual([value for value in base.values(doc) if 'production' in value], [])
        self.assertEqual({job_name: job['environment'] for job_name, job in doc['jobs'].items() if 'environment' in job},
                         {'ready': {'name': 'preprod', 'deployment': False}, 'publish': {'name': 'preprod', 'deployment': False}})
        self.assertEqual([value for value in base.values(doc) if 'inputs.' in value and 'inputs.rollback_to' not in value], [])
        self.assertEqual([value for value in base.values(doc) if 'vars.' in value], [], 'no repository or environment variable decides anything')
        self.assertNotIn('env', doc)

    def test_only_the_built_documents_the_published_manifest_and_the_reports_leave_the_jobs(self):
        """The built documents and the reports: this Harvester hands on no published manifest."""
        uploads = [(job_name, step) for job_name, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/upload-artifact@')]
        (documents,) = [(job_name, step) for job_name, step in uploads if step['with']['name'] == 'mp-documents']
        self.assertEqual(documents[0], 'harvest')
        self.assertEqual(documents[1]['with'], {'name': 'mp-documents', 'path': '${{ runner.temp }}/mp/documents', 'if-no-files-found': 'error', 'retention-days': 7})
        self.assertNotIn('if', documents[1], 'no document is handed on from a harvest that failed')
        self.assertEqual([(job_name, step['with']['name']) for job_name, step in uploads],
                         [('ready', 'ready-report'), ('harvest', 'harvest-report'), ('harvest', 'mp-documents'), ('publish', 'publish-report')])
        downloads = [(job_name, step['with']) for job_name, _, step in steps(self.NAME) if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertEqual(downloads, [('publish', {'name': 'mp-documents', 'path': '${{ runner.temp }}/mp/documents'}),
                                     ('record', {'pattern': '*-report', 'path': '${{ runner.temp }}/mp', 'merge-multiple': True})])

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
        """Job for job and step for step the two files are one, once what only the first Harvester has is set aside: the
        hand-over of the published manifest, `full` and `rollback_of`. The scripts that ask and publish have tests of
        their own above; every other script is the same but for the Harvester's name. A rule added to one and not the
        other shows here."""
        def shape(name):
            found = {}
            for job_name, job in jobs(name).items():
                found[job_name] = {key: value for key, value in job.items() if key not in ('steps', 'timeout-minutes', 'env')}
                found[job_name]['env'] = {key: value for key, value in job.get('env', {}).items() if key != 'ROLLBACK_OF'}
                found[job_name]['steps'] = [{key: value for key, value in step.items() if key not in ('name', 'run') and not (key == 'env' and set(value) == {'FULL'})}
                                            for step in job['steps'] if step.get('with', {}).get('name') != 'mp-published']
            return found
        self.assertEqual(shape(self.NAME), shape(base.HARVEST))

        def ran(name):
            found = []
            for job_name, _, step in steps(name):
                if 'run' not in step or job_name == 'harvest' or step.get('name') == self.PUBLISHES:
                    continue
                found.append([])
                for words in commands(step['run']):
                    words = iter(words)
                    found[-1].append(['parliament' if word == 'fund' else word for word in words if word != '--published' or not next(words)])
            return found
        self.assertEqual(ran(self.NAME), ran(base.HARVEST))


if __name__ == '__main__':
    unittest.main()
