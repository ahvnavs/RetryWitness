"""Tests for domain model, S1/S4 simulation, invariants, and witnesses."""

import unittest

from retrywitness.domain import (
    DomainValidationError,
    InvariantStatus,
    OperationIdentity,
    OperationRequest,
    Strategy,
    WorkerObservedOutcome,
)
from retrywitness.engine import Receiver, run_simulation
from retrywitness.scenarios import get_builtin_scenario, validate_scenario_dict


class TestDomainAndSimulation(unittest.TestCase):
    def test_request_payload_mutation_does_not_affect_digest(self) -> None:
        payload = {"order_id": "ord-1", "qty": 1}
        ident = OperationIdentity("orders", "op-1")
        req = OperationRequest.create(ident, "actor-a", "create", "target-a", payload)
        original_digest = req.payload_digest
        payload["qty"] = 999
        self.assertEqual(req.payload_digest, original_digest)
        self.assertEqual(req.payload["qty"], 1)

    def test_invalid_identifier_rejected(self) -> None:
        with self.assertRaises(DomainValidationError):
            OperationIdentity("bad space", "op-1")

    def test_s1_lost_ack_produces_two_effects_and_witness(self) -> None:
        scenario = get_builtin_scenario("lost-ack")
        res = run_simulation(scenario, Strategy.S1)
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(len(res.committed_effects), 2)
        self.assertEqual(res.final_worker_outcome, WorkerObservedOutcome.ACKED_SUCCESS)
        self.assertEqual(res.invariants[0].status, InvariantStatus.VIOLATED)
        self.assertEqual(len(res.witnesses), 1)
        # Historical unknown observation remains visible in trace
        event_types = [e.event_type for e in res.trace]
        self.assertIn("unknown_outcome_observed", event_types)
        self.assertIn("acknowledgement_delivered", event_types)

    def test_s4_lost_ack_produces_one_effect_and_no_witness(self) -> None:
        scenario = get_builtin_scenario("lost-ack")
        res = run_simulation(scenario, Strategy.S4)
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(len(res.committed_effects), 1)
        self.assertEqual(res.final_worker_outcome, WorkerObservedOutcome.ACKED_SUCCESS)
        self.assertEqual(res.invariants[0].status, InvariantStatus.SATISFIED)
        self.assertEqual(len(res.witnesses), 0)

    def test_s1_and_s4_normal_success(self) -> None:
        scenario = get_builtin_scenario("normal-success")
        for strat in (Strategy.S1, Strategy.S4):
            res = run_simulation(scenario, strat)
            self.assertEqual(len(res.attempts), 1)
            self.assertEqual(len(res.committed_effects), 1)
            self.assertEqual(res.invariants[0].status, InvariantStatus.SATISFIED)

    def test_all_acks_lost_respects_budget(self) -> None:
        scenario = get_builtin_scenario("all-acks-lost")
        r_s1 = run_simulation(scenario, Strategy.S1)
        r_s4 = run_simulation(scenario, Strategy.S4)
        self.assertEqual(len(r_s1.attempts), 3)
        self.assertEqual(len(r_s1.committed_effects), 3)
        self.assertEqual(r_s1.final_worker_outcome, WorkerObservedOutcome.TIMEOUT_UNKNOWN)
        self.assertEqual(len(r_s4.attempts), 3)
        self.assertEqual(len(r_s4.committed_effects), 1)
        self.assertEqual(r_s4.final_worker_outcome, WorkerObservedOutcome.TIMEOUT_UNKNOWN)

    def test_no_retry_on_unknown(self) -> None:
        scenario = get_builtin_scenario("no-retry-on-unknown")
        res = run_simulation(scenario, Strategy.S1)
        self.assertEqual(len(res.attempts), 1)
        self.assertEqual(res.final_worker_outcome, WorkerObservedOutcome.TIMEOUT_UNKNOWN)

    def test_s4_rejects_identity_conflict_and_isolates_namespaces(self) -> None:
        recv = Receiver(Strategy.S4)
        id_a = OperationIdentity("ns-a", "op-1")
        id_b = OperationIdentity("ns-b", "op-1")
        req1 = OperationRequest.create(id_a, "actor-1", "pay", "acct-1", {"amount": 10})
        req_same = OperationRequest.create(id_a, "actor-1", "pay", "acct-1", {"amount": 10})
        req_mutated = OperationRequest.create(id_a, "actor-1", "pay", "acct-1", {"amount": 99})
        req_diff_actor = OperationRequest.create(id_a, "actor-2", "pay", "acct-1", {"amount": 10})
        req_ns_b = OperationRequest.create(id_b, "actor-1", "pay", "acct-1", {"amount": 10})

        self.assertTrue(recv.process(req1, 1).accepted)
        self.assertTrue(recv.process(req_same, 2).deduplicated)
        self.assertFalse(recv.process(req_mutated, 3).accepted)
        self.assertEqual(recv.process(req_mutated, 3).rejection_code, "IDENTITY_CONFLICT")
        self.assertFalse(recv.process(req_diff_actor, 4).accepted)
        self.assertTrue(recv.process(req_ns_b, 5).accepted)
        self.assertEqual(len(recv.committed_effects), 2)

    def test_determinism_and_witness_reproduction(self) -> None:
        scenario = get_builtin_scenario("lost-ack")
        r1 = run_simulation(scenario, Strategy.S1)
        r2 = run_simulation(scenario, Strategy.S1)
        self.assertEqual(r1.to_dict(), r2.to_dict())
        self.assertEqual(r1.witnesses[0].witness_id, r2.witnesses[0].witness_id)

        # Reproduce from embedded scenario
        embedded = validate_scenario_dict(r1.witnesses[0].scenario)
        reproduced = run_simulation(embedded, Strategy(r1.witnesses[0].strategy))
        self.assertEqual(reproduced.witnesses[0].witness_id, r1.witnesses[0].witness_id)
