#!/usr/bin/env python3
"""Tests for backend/worker_config.py: the names each environment's workflow steps use.

    python3 -m unittest discover -s backend -p 'test_*.py'
"""
import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'd1'))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import migrations  # noqa: E402
import worker_config  # noqa: E402
from harvest import national_record as national  # noqa: E402

SCRIPT = Path(worker_config.__file__)
CONFIG = json.loads(worker_config.strip_jsonc(worker_config.CONFIG.read_text(encoding='utf-8')))


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


class Names(unittest.TestCase):
    def test_production_is_the_top_level_and_selects_no_wrangler_environment(self):
        self.assertEqual(worker_config.names(CONFIG, 'production'), {
            'D1_DATABASE': 'election-atlas', 'R2_BUCKET': 'election-atlas-docs', 'WRANGLER_ENV': ''})

    def test_preprod_is_env_preprod_and_shares_no_name_with_production(self):
        preprod = worker_config.names(CONFIG, 'preprod')
        self.assertEqual(preprod, {
            'D1_DATABASE': 'election-atlas-preprod', 'R2_BUCKET': 'election-atlas-docs-preprod', 'WRANGLER_ENV': '--env preprod'})
        live = worker_config.names(CONFIG, 'production')
        for key in preprod:
            self.assertNotEqual(preprod[key], live[key], key)

    def test_the_lines_are_what_github_env_takes(self):
        r = run('preprod')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            'D1_DATABASE=election-atlas-preprod', 'R2_BUCKET=election-atlas-docs-preprod', 'WRANGLER_ENV=--env preprod'])
        self.assertEqual(run('production').stdout.splitlines()[-1], 'WRANGLER_ENV=')

    def test_any_other_environment_is_refused_and_prints_no_name(self):
        for args in (['staging'], ['Production'], [''], [], ['preprod', 'production']):
            r = run(*args)
            with self.subTest(args=args):
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(r.stdout, '')

    def test_an_environment_the_config_does_not_have_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'no env.preprod'):
            worker_config.names({k: v for k, v in CONFIG.items() if k != 'env'}, 'preprod')

    def test_a_binding_that_is_missing_or_doubled_is_refused(self):
        pre = CONFIG['env']['preprod']
        for broken in ({**pre, 'd1_databases': []}, {**pre, 'r2_buckets': pre['r2_buckets'] * 2},
                       {**pre, 'd1_databases': [{'binding': 'OTHER', 'database_name': 'x'}]}):
            with self.subTest(broken=sorted(broken)), self.assertRaises(ValueError):
                worker_config.names({**CONFIG, 'env': {'preprod': broken}}, 'preprod')

    def test_comments_and_trailing_commas_are_read_past(self):
        text = '{ // a comment with "quotes" and a, comma\n "a": "x // not a comment", /* block */ "b": [1, 2,], }'
        self.assertEqual(json.loads(worker_config.strip_jsonc(text)), {'a': 'x // not a comment', 'b': [1, 2]})


class CountryPages(unittest.TestCase):
    def test_every_country_with_a_national_record_has_its_page_routed_to_the_worker(self):
        con = sqlite3.connect(':memory:')
        self.addCleanup(con.close)
        migrations.apply_all(con)
        slugs = dict(con.execute('SELECT code, slug FROM country'))
        for code, _entry in national.manifests():
            self.assertIn(f'/elections/{slugs[code]}/', CONFIG['assets']['run_worker_first'])


if __name__ == '__main__':
    unittest.main()
