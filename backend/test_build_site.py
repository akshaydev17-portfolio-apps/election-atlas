#!/usr/bin/env python3
"""Tests for backend/build_site.py: which of the repository's files the site publishes.

    python3 -m unittest discover -s backend -p 'test_*.py'
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site  # noqa: E402


class PublishedFiles(unittest.TestCase):
    def test_docs_stay_in_the_repository_and_tools_are_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ('docs/adr/0001-a-decision.md', 'tools/check.py'):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text('x', encoding='utf-8')
            subprocess.run(['git', 'init', '-q', tmp], check=True)
            subprocess.run(['git', '-C', tmp, 'add', '-A'], check=True)
            self.assertEqual([p.as_posix() for p in build_site.tracked_files(root)], ['docs/adr/0001-a-decision.md', 'tools/check.py'])
            self.assertEqual([p.as_posix() for p in build_site.published_files(root)], ['tools/check.py'])

    def test_the_switch_declaration_stays_in_the_repository(self):
        """flags.json names every switch and what it will show, the ones that are off too: the site never serves it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ('flags.json', 'tools/check.py'):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text('{}', encoding='utf-8')
            subprocess.run(['git', 'init', '-q', tmp], check=True)
            subprocess.run(['git', '-C', tmp, 'add', '-A'], check=True)
            self.assertEqual([p.as_posix() for p in build_site.published_files(root)], ['tools/check.py'])
        self.assertTrue((build_site.REPO / 'flags.json').is_file(), 'the declaration is at the root of the repository')
        self.assertNotIn('flags.json', [p.as_posix() for p in build_site.published_files(build_site.REPO)])

    def test_the_contact_column_declaration_stays_in_the_repository(self):
        """preprod/ names the tables and columns that hold contact details: the site never serves it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ('preprod/contact-columns.json', 'tools/check.py'):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text('{}', encoding='utf-8')
            subprocess.run(['git', 'init', '-q', tmp], check=True)
            subprocess.run(['git', '-C', tmp, 'add', '-A'], check=True)
            self.assertEqual([p.as_posix() for p in build_site.published_files(root)], ['tools/check.py'])
        self.assertTrue((build_site.REPO / 'preprod' / 'contact-columns.json').is_file(), 'the declaration is where the tool reads it')
        self.assertNotIn('preprod/contact-columns.json', [p.as_posix() for p in build_site.published_files(build_site.REPO)])


if __name__ == '__main__':
    unittest.main()
