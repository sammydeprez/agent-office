"""Tests of the page. Its JavaScript is tried with node, and these are skipped without it."""

import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NodeTest(unittest.TestCase):
    def node(self, *files):
        done = subprocess.run(["node", "--test", "--test-concurrency=2", *files], cwd=HERE, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_followups(self):
        self.node("tests/followups.test.mjs")


if __name__ == "__main__":
    unittest.main()
