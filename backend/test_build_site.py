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


if __name__ == '__main__':
    unittest.main()
