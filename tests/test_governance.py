"""Tests for operation-bound authorization, P0-P2 policy modes, G1-G5 invariants, and Exp A-E."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from retrywitness.domain import (
    ExecutionAttempt,
    InvariantStatus,
    OperationIdentity,
    Strategy,
    WorkerObservedOutcome,
)
from retrywitness.engine import run_simulation
from retrywitness.policy import (
    Approval,
    PolicyConfig,
    PolicyFaultMode,
    PolicyMode,
)
from retrywitness.scenarios import get_builtin_scenario, validate_scenario_dict
from retrywitness.verify import evaluate_bounded_retry


def _make_approval(sc, *, single_use: bool = False, valid_from: int = 0, expires_at: int = 100, actor: str | None = None, payload_digest: str | None = None) -> Approval:
    req = sc.request
    return Approval(
        approval_id="apr-001",
        issuer="issuer-ops",
        actor=actor or req.actor,
        namespace=req.identity.namespace,
        operation_id=req.identity.operation_id,
        action=req.action,
        target=req.target,
        payload_digest=payload_digest or req.payload_digest,
        valid_from_tick=valid_from,
        expires_at_tick=expires_at,
        single_use=single_use,
    )


class TestGovernanceAndApprovals(unittest.TestCase):
    def test_exp_a_valid_scoped_approval_does_not_prevent_s1_duplicates(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        apr = _make_approval(sc)
        cfg = PolicyConfig(mode=PolicyMode.P1)
        r_s1 = run_simulation(sc, Strategy.S1, policy_config=cfg, approvals=[apr])
        r_s4 = run_simulation(sc, Strategy.S4, policy_config=cfg, approvals=[apr])

        self.assertEqual(len(r_s1.committed_effects), 2)
        self.assertEqual(r_s1.invariants[0].status, InvariantStatus.VIOLATED)  # at_most_once
        gov_s1 = {i.invariant_id: i.status for i in r_s1.invariants}
        self.assertEqual(gov_s1["authorized_effect_commitment"], InvariantStatus.SATISFIED)

        self.assertEqual(len(r_s4.committed_effects), 1)
        self.assertEqual(r_s4.invariants[0].status, InvariantStatus.SATISFIED)

    def test_exp_b_single_use_approval_limits_s1_new_effects(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        apr = _make_approval(sc, single_use=True)
        cfg = PolicyConfig(mode=PolicyMode.P2)
        r_s1 = run_simulation(sc, Strategy.S1, policy_config=cfg, approvals=[apr])
        self.assertEqual(len(r_s1.committed_effects), 1)
        self.assertEqual(r_s1.invariants[0].status, InvariantStatus.SATISFIED)
        gov = {i.invariant_id: i.status for i in r_s1.invariants}
        self.assertEqual(gov["single_use_approval_integrity"], InvariantStatus.SATISFIED)

    def test_exp_c_revoked_before_commit_and_validation_only_fault(self) -> None:
        sc = get_builtin_scenario("normal-success")
        apr = _make_approval(sc)
        # Revoke at tick 2 (after prelim dispatch at tick 1, before commit at tick 2)
        cfg_ok = PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.NONE)
        r_ok = run_simulation(sc, Strategy.S4, policy_config=cfg_ok, approvals=[apr], revocations=[("apr-001", 2)])
        self.assertEqual(len(r_ok.committed_effects), 0)

        # Validation-only fault commits unauthorized effect & G1/G3 detect it
        cfg_fault = PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.VALIDATION_ONLY)
        r_fault = run_simulation(sc, Strategy.S4, policy_config=cfg_fault, approvals=[apr], revocations=[("apr-001", 2)])
        self.assertEqual(len(r_fault.committed_effects), 1)
        gov = {i.invariant_id: i.status for i in r_fault.invariants}
        self.assertEqual(gov["authorized_effect_commitment"], InvariantStatus.VIOLATED)
        self.assertEqual(gov["approval_lifecycle_integrity"], InvariantStatus.VIOLATED)
        self.assertGreaterEqual(len(r_fault.witnesses), 1)

        # Fresh-process witness reproduction
        w_dict = r_fault.witnesses[0].to_dict()
        with tempfile.TemporaryDirectory() as tmp:
            wp = Path(tmp) / "gov_witness.json"
            wp.write_text(json.dumps(w_dict, indent=2), encoding="utf-8")
            code = """
import json, sys
from retrywitness.domain import Strategy
from retrywitness.engine import run_simulation
from retrywitness.scenarios import validate_scenario_dict
w = json.loads(open(sys.argv[1], encoding="utf-8").read())
repro = run_simulation(validate_scenario_dict(w["scenario"]), Strategy(w["strategy"]))
assert len(repro.committed_effects) == 1
assert repro.witnesses[0].witness_id == w["witness_id"]
print("OK")
"""
            p = subprocess.run([sys.executable, "-c", code, str(wp)], capture_output=True, text=True, check=True)
            self.assertEqual(p.stdout.strip(), "OK")

    def test_exp_d_modified_binding_and_missing_binding_fault(self) -> None:
        sc = get_builtin_scenario("normal-success")
        apr_wrong_payload = _make_approval(sc, payload_digest="sha256:" + "0" * 64)
        cfg_ok = PolicyConfig(mode=PolicyMode.P1)
        r_ok = run_simulation(sc, Strategy.S4, policy_config=cfg_ok, approvals=[apr_wrong_payload])
        self.assertEqual(len(r_ok.committed_effects), 0)

        cfg_fault = PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.MISSING_BINDING_VALIDATION)
        r_fault = run_simulation(sc, Strategy.S4, policy_config=cfg_fault, approvals=[apr_wrong_payload])
        self.assertEqual(len(r_fault.committed_effects), 1)
        gov = {i.invariant_id: i.status for i in r_fault.invariants}
        self.assertEqual(gov["approval_binding_integrity"], InvariantStatus.VIOLATED)

    def test_exp_e_existing_result_after_revocation(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        apr = _make_approval(sc)
        cfg = PolicyConfig(mode=PolicyMode.P1)
        # Attempt 1 commits at tick 2 (ack lost), approval revoked at tick 4, retry at tick 5 retrieves existing result
        r_s4 = run_simulation(sc, Strategy.S4, policy_config=cfg, approvals=[apr], revocations=[("apr-001", 4)])
        self.assertEqual(len(r_s4.committed_effects), 1)
        self.assertEqual(r_s4.final_worker_outcome, WorkerObservedOutcome.ACKED_SUCCESS)

    def test_per_worker_bounded_retry_violation(self) -> None:
        ident = OperationIdentity("ns", "op-1")
        att1 = ExecutionAttempt("att-1", 1, WorkerObservedOutcome.TIMEOUT_UNKNOWN)
        att2 = ExecutionAttempt("att-2", 2, WorkerObservedOutcome.TIMEOUT_UNKNOWN)
        # 2 workers, max_attempts=1 -> aggregate limit 2, but att2 has attempt_number=2 > 1
        res = evaluate_bounded_retry(ident, (att1, att2), max_attempts=1, worker_count=2)
        self.assertEqual(res.status, InvariantStatus.VIOLATED)

    def test_g5_result_access_positive_and_negative_evidence(self) -> None:
        from retrywitness.domain import CommittedEffect, TraceEvent
        from retrywitness.verify import _evaluate_g5_result_access

        ident = OperationIdentity("ns", "op-1")
        other_op = OperationIdentity("ns", "op-2")
        eff = CommittedEffect("eff-1", ident, "actor-a", "do", "tgt", "sha256:1", 1)
        cfg = PolicyConfig(mode=PolicyMode.P1, result_access_actors=("actor-a",))

        # 1. Authorized actor
        ev_ok = TraceEvent(1, 2, "existing_result_returned", "receiver", ident, "att-1", {"effect_id": "eff-1", "actor": "actor-a"})
        self.assertEqual(_evaluate_g5_result_access(identity=ident, policy_config=cfg, committed_effects=(eff,), approvals={}, trace=(ev_ok,)).status, InvariantStatus.SATISFIED)

        # 2. Unauthorized actor
        ev_bad_actor = TraceEvent(1, 2, "existing_result_returned", "receiver", ident, "att-1", {"effect_id": "eff-1", "actor": "actor-evil"})
        self.assertEqual(_evaluate_g5_result_access(identity=ident, policy_config=cfg, committed_effects=(eff,), approvals={}, trace=(ev_bad_actor,)).status, InvariantStatus.VIOLATED)

        # 3. Missing actor evidence -> inconclusive
        ev_missing = TraceEvent(1, 2, "existing_result_returned", "receiver", ident, "att-1", {"effect_id": "eff-1"})
        self.assertEqual(_evaluate_g5_result_access(identity=ident, policy_config=cfg, committed_effects=(eff,), approvals={}, trace=(ev_missing,)).status, InvariantStatus.INCONCLUSIVE)

        # 4. Cross-operation effect reference -> violated
        ev_cross = TraceEvent(1, 2, "existing_result_returned", "receiver", other_op, "att-1", {"effect_id": "eff-1", "actor": "actor-a"})
        self.assertEqual(_evaluate_g5_result_access(identity=other_op, policy_config=cfg, committed_effects=(eff,), approvals={}, trace=(ev_cross,)).status, InvariantStatus.VIOLATED)

        # 5. P0 with explicit result_access_actors
        cfg_p0_res = PolicyConfig(mode=PolicyMode.P0, result_access_actors=("actor-a",))
        self.assertEqual(_evaluate_g5_result_access(identity=ident, policy_config=cfg_p0_res, committed_effects=(eff,), approvals={}, trace=(ev_bad_actor,)).status, InvariantStatus.VIOLATED)

    def test_p2_consumed_approval_allows_s4_authorized_retrieval_and_denies_unauthorized(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        apr = _make_approval(sc, single_use=True)

        # Authorized retrieval under P2 + S4
        cfg_ok = PolicyConfig(mode=PolicyMode.P2, result_access_actors=(sc.request.actor,))
        r_ok = run_simulation(sc, Strategy.S4, policy_config=cfg_ok, approvals=[apr])
        self.assertEqual(len(r_ok.committed_effects), 1)
        self.assertEqual(r_ok.final_worker_outcome, WorkerObservedOutcome.ACKED_SUCCESS)

        # Denied retrieval under P2 + S4
        cfg_deny = PolicyConfig(mode=PolicyMode.P2, result_access_actors=("other-actor",))
        r_deny = run_simulation(sc, Strategy.S4, policy_config=cfg_deny, approvals=[apr])
        self.assertEqual(len(r_deny.committed_effects), 1)
        self.assertEqual(r_deny.final_worker_outcome, WorkerObservedOutcome.ACKED_REJECTED)
