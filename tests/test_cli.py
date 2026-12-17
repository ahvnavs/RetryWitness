"""Tests for the RetryWitness CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from retrywitness import __version__
from retrywitness.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCLI(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "retrywitness", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_default_invocation_prints_help_and_exits_zero(self) -> None:
        result = self._run_cli()
        self.assertEqual(result.returncode, 0)
        self.assertIn("RetryWitness", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_help_flag_exits_zero(self) -> None:
        result = self._run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("usage: retrywitness", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_version_flag_exits_zero(self) -> None:
        result = self._run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), f"retrywitness {__version__}")
        self.assertEqual(result.stderr, "")

    def test_invalid_argument_exits_two(self) -> None:
        result = self._run_cli("--unknown-flag")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unrecognized arguments", result.stderr)

    def test_callable_main_returns_zero(self) -> None:
        self.assertEqual(main([]), 0)

    def test_list_command(self) -> None:
        result = self._run_cli("list", "--format", "json")
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        ids = [item["scenario_id"] for item in data]
        self.assertIn("lost-ack", ids)

    def test_run_s1_and_s4_json(self) -> None:
        r1 = self._run_cli("run", "lost-ack", "--strategy", "S1", "--format", "json")
        self.assertEqual(r1.returncode, 0)
        d1 = json.loads(r1.stdout)
        self.assertEqual(d1["committed_effect_count"], 2)
        self.assertEqual(len(d1["witnesses"]), 1)

        r4 = self._run_cli("run", "lost-ack", "--strategy", "S4", "--format", "json")
        self.assertEqual(r4.returncode, 0)
        d4 = json.loads(r4.stdout)
        self.assertEqual(d4["committed_effect_count"], 1)
        self.assertEqual(len(d4["witnesses"]), 0)

    def test_compare_command_json(self) -> None:
        result = self._run_cli("compare", "lost-ack", "--format", "json")
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        self.assertEqual(len(data["results"]), 4)
        self.assertEqual([r["strategy"] for r in data["results"]], ["S1", "S2", "S3", "S4"])

    def test_out_file_and_no_silent_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "report.json"
            r1 = self._run_cli("run", "lost-ack", "--strategy", "S1", "--out", str(out_path))
            self.assertEqual(r1.returncode, 0)
            self.assertTrue(out_path.is_file())
            r2 = self._run_cli("run", "lost-ack", "--strategy", "S1", "--out", str(out_path))
            self.assertEqual(r2.returncode, 2)
            self.assertIn("already exists", r2.stderr)

    def test_invalid_strategy_and_unknown_scenario(self) -> None:
        self.assertEqual(self._run_cli("run", "lost-ack", "--strategy", "S9").returncode, 2)
        self.assertEqual(self._run_cli("run", "does-not-exist", "--strategy", "S1").returncode, 2)

    def test_out_directory_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = self._run_cli("run", "lost-ack", "--strategy", "S1", "--out", tmp)
            self.assertEqual(res.returncode, 2)
            self.assertIn("directory", res.stderr)

    def test_compare_gov_single_use_lost_ack_json(self) -> None:
        from retrywitness.scenarios import get_builtin_scenario

        sc = get_builtin_scenario("gov-single-use-lost-ack")
        self.assertEqual(
            sc.policy["approvals"][0]["payload_digest"],
            sc.request.payload_digest,
        )

        res = self._run_cli("compare", "gov-single-use-lost-ack", "--format", "json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        by_strat = {r["strategy"]: r for r in data["results"]}
        self.assertEqual(set(by_strat.keys()), {"S1", "S2", "S3", "S4"})
        for strat in ("S1", "S2", "S3", "S4"):
            self.assertEqual(by_strat[strat]["committed_effect_count"], 1)
            gov = {i["invariant_id"]: i["status"] for i in by_strat[strat]["invariants"]}
            self.assertEqual(gov["result_access_authorization"], "satisfied")
        self.assertEqual(by_strat["S1"]["final_worker_outcome"], "acked_rejected")
        self.assertEqual(by_strat["S2"]["final_worker_outcome"], "acked_rejected")
        self.assertEqual(by_strat["S3"]["final_worker_outcome"], "acked_success")
        self.assertEqual(by_strat["S4"]["final_worker_outcome"], "acked_success")
        self.assertTrue(any(e["event_type"] == "existing_result_returned" for e in by_strat["S3"]["trace"]))
        self.assertTrue(any(e["event_type"] == "existing_result_returned" for e in by_strat["S4"]["trace"]))
