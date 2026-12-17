"""Tests for the real SQLite subprocess crash laboratory."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from retrywitness.lab.runner import get_lab_experiment, run_lab_experiment

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "retrywitness", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


class TestSQLiteCrashLab(unittest.TestCase):
    def test_s1_lost_ack_duplicates_in_sqlite(self) -> None:
        res = run_lab_experiment(get_lab_experiment("s1-lost-ack"))
        self.assertEqual(res["execution_kind"], "sqlite_lab")
        self.assertEqual(res["final_state"]["effects"], 2)
        self.assertEqual(res["invariants"]["at_most_once_side_effect"], "violated")
        self.assertTrue(res["crash_evidence"][0]["terminated"])

    def test_s2_worker_crash_before_and_after_receipt(self) -> None:
        r_before = run_lab_experiment(get_lab_experiment("s2-crash-before-receipt"))
        self.assertEqual(r_before["mid_state"]["worker_receipts"], 0)
        self.assertEqual(r_before["final_state"]["effects"], 2)

        r_after = run_lab_experiment(get_lab_experiment("s2-crash-after-receipt"))
        self.assertEqual(r_after["mid_state"]["worker_receipts"], 1)
        self.assertEqual(r_after["final_state"]["effects"], 1)

    def test_s3_crash_before_and_after_dedup(self) -> None:
        r_gap = run_lab_experiment(get_lab_experiment("s3-crash-before-dedup"))
        self.assertEqual(r_gap["mid_state"], {"effects": 1, "dedup_records": 0, "worker_receipts": 0})
        self.assertEqual(r_gap["final_state"]["effects"], 2)
        self.assertEqual(r_gap["final_state"]["dedup_records"], 1)

        r_safe = run_lab_experiment(get_lab_experiment("s3-crash-after-dedup"))
        self.assertEqual(r_safe["final_state"]["effects"], 1)
        self.assertEqual(r_safe["final_state"]["dedup_records"], 1)

    def test_s4_crash_before_commit_rollback_and_after_commit_recovery(self) -> None:
        r_pre = run_lab_experiment(get_lab_experiment("s4-crash-before-commit"))
        self.assertEqual(r_pre["mid_state"]["effects"], 0)
        self.assertEqual(r_pre["final_state"]["effects"], 1)
        self.assertEqual(r_pre["final_state"]["dedup_records"], 1)

        r_post = run_lab_experiment(get_lab_experiment("s4-crash-after-commit"))
        self.assertEqual(r_post["mid_state"]["effects"], 1)
        self.assertEqual(r_post["final_state"]["effects"], 1)
        self.assertEqual(r_post["final_state"]["dedup_records"], 1)

    def test_concurrent_s3_race_vs_s4_dedup(self) -> None:
        r_s3 = run_lab_experiment(get_lab_experiment("s3-concurrent-race"))
        self.assertEqual(r_s3["final_state"]["effects"], 2)

        r_s4 = run_lab_experiment(get_lab_experiment("s4-concurrent-dedup"))
        self.assertEqual(r_s4["final_state"]["effects"], 1)
        self.assertEqual(r_s4["final_state"]["dedup_records"], 1)

    def test_lab_cli_list_run_compare_and_invalid(self) -> None:
        self.assertEqual(_run_cli("lab", "list").returncode, 0)
        r_cmp = _run_cli("lab", "compare", "s3-vs-s4", "--format", "json")
        self.assertEqual(r_cmp.returncode, 0)
        data = json.loads(r_cmp.stdout)
        self.assertEqual(data["results"][0]["final_state"]["effects"], 2)
        self.assertEqual(data["results"][1]["final_state"]["effects"], 1)
        self.assertEqual(_run_cli("lab", "run", "nonexistent-exp").returncode, 2)

    def test_s3_and_s4_concurrent_10x_no_lock_errors(self) -> None:
        for _ in range(10):
            r_s3 = run_lab_experiment(get_lab_experiment("s3-concurrent-race"))
            self.assertEqual(r_s3["final_state"]["effects"], 2)
            r_s4 = run_lab_experiment(get_lab_experiment("s4-concurrent-dedup"))
            self.assertEqual(r_s4["final_state"]["effects"], 1)
            self.assertEqual(r_s4["final_state"]["dedup_records"], 1)

    def test_lab_verify_cli_and_expectation_validation(self) -> None:
        from retrywitness.lab.runner import LabExpectation, verify_lab_expectation

        with self.assertRaises(ValueError):
            LabExpectation("normal-success")
        with self.assertRaises(ValueError):
            LabExpectation("normal-success", expected_effects=True)  # type: ignore[arg-type]

        res = _run_cli("lab", "verify", "--format", "json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["matched"])
        self.assertEqual(len(data["results"]), 10)

        # Mismatch detection
        r_ok = run_lab_experiment(get_lab_experiment("normal-success"))
        chk = verify_lab_expectation(r_ok, LabExpectation("normal-success", expected_effects=2))
        self.assertFalse(chk["matched"])
