"""Tests for `retrywitness doctor`, conformance fixtures, and negative mismatch detection."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from retrywitness.domain import Strategy
from retrywitness.engine import run_simulation
from retrywitness.scenarios import validate_scenario_dict

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestDoctorAndConformance(unittest.TestCase):
    def test_doctor_text_and_json(self) -> None:
        r_txt = subprocess.run(
            [sys.executable, "-m", "retrywitness", "doctor"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(r_txt.returncode, 0)
        self.assertIn("RetryWitness:", r_txt.stdout)

        r_json = subprocess.run(
            [sys.executable, "-m", "retrywitness", "doctor", "--format", "json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(r_json.returncode, 0)
        data = json.loads(r_json.stdout)
        self.assertTrue(data["python_compatible"])
        self.assertIn("sqlite_version", data)
        self.assertNotIn("HOME", r_json.stdout)

    def test_simulation_conformance_fixtures(self) -> None:
        fpath = REPO_ROOT / "tests" / "fixtures" / "simulation_conformance_fixtures.json"
        data = json.loads(fpath.read_text(encoding="utf-8"))
        self.assertEqual(data["fixture_schema_version"], "1.0")
        self.assertEqual(len(data["cases"]), 19)

        seen_ids: set[str] = set()
        for case in data["cases"]:
            fid = case["fixture_id"]
            self.assertNotIn(fid, seen_ids)
            seen_ids.add(fid)

            sc = validate_scenario_dict(case["scenario"])
            dispatches = [("w1", 1, sc.request), ("w2", 1, sc.request)] if case["concurrent_workers"] else None
            res = run_simulation(
                sc,
                Strategy(case["strategy"]),
                worker_dispatches=dispatches,
                timeout_ticks=case["timeout_ticks"],
            )
            self.assertEqual(res.scenario_digest, case["expected_scenario_digest"], fid)
            self.assertEqual(len(res.committed_effects), case["expected_effects"], fid)
            self.assertEqual(len(res.attempts), case["expected_attempts"], fid)
            self.assertEqual(res.final_worker_outcome.value, case["expected_outcome"], fid)
            inv_map = {i.invariant_id: i.status.value for i in res.invariants}
            self.assertEqual(inv_map, case["expected_invariants"], fid)
            self.assertEqual([w.witness_id for w in res.witnesses], case["expected_witness_ids"], fid)

    def test_conformance_generator_check_mode(self) -> None:
        res = subprocess.run(
            [sys.executable, "scripts/generate_conformance_fixtures.py", "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0)
        self.assertIn("19 cases", res.stdout)
