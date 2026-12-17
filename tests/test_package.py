"""Tests for package import behavior and metadata."""

import subprocess
import sys
import unittest
from pathlib import Path

import retrywitness

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestPackage(unittest.TestCase):
    def test_version_is_defined(self) -> None:
        self.assertIsInstance(retrywitness.__version__, str)
        self.assertEqual(retrywitness.__version__, "0.1.0.dev0")

    def test_import_has_no_unsolicited_output(self) -> None:
        result = subprocess.run(
            [sys.executable, "-c", "import retrywitness"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")
