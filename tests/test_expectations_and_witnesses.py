"""Tests for declarative expectations, suite verification, witness validation, inspection, and replay (Demos A-J)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from retrywitness.canonical import canonical_digest
from retrywitness.domain import FailureRule, Strategy
from retrywitness.engine import run_simulation
from retrywitness.policy import Approval, PolicyConfig, PolicyFaultMode, PolicyMode
from retrywitness.scenarios import get_builtin_scenario

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "retrywitness", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


class TestExpectationsAndWitnesses(unittest.TestCase):
    def test_demos_a_b_e_builtin_verify_suite(self) -> None:
        res = _run_cli("verify", "--format", "json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["matched"])
        self.assertEqual(len(data["results"]), 4)

    def test_demo_c_and_d_witness_inspect_and_replay_cli(self) -> None:
        # Demo C: S3 crash-window witness
        sc_s3 = get_builtin_scenario("lost-ack")
        r_s3 = run_simulation(
            sc_s3,
            Strategy.S3,
            failure_rules=[FailureRule("receiver_crash_after_effect_before_dedup", attempt_number=1, restart_after_ticks=2)],
        )
        # Demo D: validation_only revocation witness
        sc_gov = get_builtin_scenario("normal-success")
        req = sc_gov.request
        apr = Approval("apr-1", "iss", req.actor, req.identity.namespace, req.identity.operation_id, req.action, req.target, req.payload_digest, 0, 100)
        r_gov = run_simulation(
            sc_gov,
            Strategy.S4,
            policy_config=PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.VALIDATION_ONLY),
            approvals=[apr],
            revocations=[("apr-1", 2)],
        )

        with tempfile.TemporaryDirectory() as tmp:
            for name, wit in (("s3.json", r_s3.witnesses[0]), ("gov.json", r_gov.witnesses[0])):
                wp = Path(tmp) / name
                wp.write_text(json.dumps(wit.to_dict(), indent=2), encoding="utf-8")
                ins = _run_cli("inspect", str(wp), "--format", "json")
                self.assertEqual(ins.returncode, 0)
                rep = _run_cli("replay", str(wp), "--format", "json")
                self.assertEqual(rep.returncode, 0)
                self.assertTrue(json.loads(rep.stdout)["reproduced"])

    def test_demo_f_expectation_mismatch_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp) / "bad_exp.json"
            ep.write_text(
                json.dumps({
                    "schema_version": "1.0",
                    "scenario_id": "lost-ack",
                    "strategy": "S1",
                    "expected_effects": 1,
                }),
                encoding="utf-8",
            )
            res = _run_cli("verify", str(ep), "--format", "json")
            self.assertEqual(res.returncode, 1)
            data = json.loads(res.stdout)
            self.assertFalse(data["matched"])
            self.assertIn("expected_effects=1, observed=2", data["results"][0]["mismatches"])

    def test_demo_g_corrupted_witness_rejected_exit_two(self) -> None:
        w = run_simulation(get_builtin_scenario("lost-ack"), Strategy.S1).witnesses[0].to_dict()
        w["committed_effects"] = []  # corrupt without updating digest
        with tempfile.TemporaryDirectory() as tmp:
            wp = Path(tmp) / "corrupt.json"
            wp.write_text(json.dumps(w), encoding="utf-8")
            self.assertEqual(_run_cli("inspect", str(wp)).returncode, 2)
            self.assertEqual(_run_cli("replay", str(wp)).returncode, 2)

    def test_demo_h_digest_valid_but_false_witness_detected_by_replay(self) -> None:
        w = run_simulation(get_builtin_scenario("lost-ack"), Strategy.S1).witnesses[0].to_dict()
        w["committed_effects"] = w["committed_effects"][:1]  # alter evidence
        body = {k: v for k, v in w.items() if k != "witness_id"}
        w["witness_id"] = canonical_digest(body)  # recompute digest
        with tempfile.TemporaryDirectory() as tmp:
            wp = Path(tmp) / "false_but_valid_digest.json"
            wp.write_text(json.dumps(w), encoding="utf-8")
            self.assertEqual(_run_cli("inspect", str(wp)).returncode, 0)
            rep = _run_cli("replay", str(wp), "--format", "json")
            self.assertEqual(rep.returncode, 1)
            self.assertFalse(json.loads(rep.stdout)["reproduced"])

    def test_demo_i_unsupported_semantics_exits_three(self) -> None:
        w = run_simulation(get_builtin_scenario("lost-ack"), Strategy.S1).witnesses[0].to_dict()
        w["engine_semantics_version"] = "0.1.0"
        with tempfile.TemporaryDirectory() as tmp:
            wp = Path(tmp) / "old_sem.json"
            wp.write_text(json.dumps(w), encoding="utf-8")
            self.assertEqual(_run_cli("inspect", str(wp)).returncode, 3)
            self.assertEqual(_run_cli("replay", str(wp)).returncode, 3)

    def test_demo_j_portable_custom_scenario_outside_repo(self) -> None:
        custom = {
            "schema_version": "1.0",
            "scenario_id": "custom-temp-op",
            "title": "Custom temp scenario",
            "identity": {"namespace": "custom", "operation_id": "op-99"},
            "actor": "agent-x",
            "action": "charge",
            "target": "billing",
            "payload": {"cents": 500},
            "policy": {"require_approval": False},
            "retry": {"max_attempts": 2, "retry_on_unknown": True},
            "failure": {"lost_ack_attempts": [1]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "custom.json"
            sp.write_text(json.dumps(custom), encoding="utf-8")
            res = _run_cli("run", str(sp), "--strategy", "S1", "--format", "json")
            self.assertEqual(res.returncode, 0)
            d = json.loads(res.stdout)
            self.assertEqual(d["committed_effect_count"], 2)
            wp = Path(tmp) / "custom_w.json"
            wp.write_text(json.dumps(d["witnesses"][0]), encoding="utf-8")
            sp.unlink()  # delete original scenario file
            rep = _run_cli("replay", str(wp), "--format", "json")
            self.assertEqual(rep.returncode, 0)
            self.assertTrue(json.loads(rep.stdout)["reproduced"])

    def test_f01_witness_rejects_unknown_id_and_non_violated_status(self) -> None:
        base = run_simulation(get_builtin_scenario("lost-ack"), Strategy.S1).witnesses[0].to_dict()

        for mut in (
            lambda w: w["violated_invariant"].update({"invariant_id": "bogus_inv"}),
            lambda w: w["violated_invariant"].update({"invariant_id": ""}),
            lambda w: w["violated_invariant"].update({"status": "satisfied"}),
            lambda w: w["violated_invariant"].update({"status": "inconclusive"}),
            lambda w: w["violated_invariant"].update({"status": "not_applicable"}),
        ):
            w = json.loads(json.dumps(base))
            mut(w)
            body = {k: v for k, v in w.items() if k != "witness_id"}
            w["witness_id"] = canonical_digest(body)
            with tempfile.TemporaryDirectory() as tmp:
                wp = Path(tmp) / "bad_w.json"
                wp.write_text(json.dumps(w), encoding="utf-8")
                self.assertEqual(_run_cli("inspect", str(wp)).returncode, 2)
                self.assertEqual(_run_cli("replay", str(wp)).returncode, 2)

    def test_f02_empty_expectation_rejected_and_zero_assertions_allowed(self) -> None:
        from retrywitness.expectations import Expectation, ExpectationValidationError

        # Direct construction without assertions must fail
        with self.assertRaises(ExpectationValidationError):
            Expectation(schema_version="1.0", scenario_id="lost-ack", strategy=Strategy.S1)
        with self.assertRaises(ExpectationValidationError):
            Expectation.from_dict({
                "schema_version": "1.0",
                "scenario_id": "lost-ack",
                "strategy": "S1",
                "expected_invariants": {},
            })

        # Zero-valued assertions are valid
        exp_zero = Expectation(
            schema_version="1.0",
            scenario_id="lost-ack",
            strategy=Strategy.S4,
            expected_witness_count=0,
        )
        self.assertEqual(exp_zero.expected_witness_count, 0)

        # CLI rejects empty expectation with exit code 2
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp) / "empty.json"
            ep.write_text(json.dumps({"schema_version": "1.0", "scenario_id": "lost-ack", "strategy": "S1"}), encoding="utf-8")
            self.assertEqual(_run_cli("verify", str(ep)).returncode, 2)
