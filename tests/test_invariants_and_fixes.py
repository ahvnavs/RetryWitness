"""Regression tests for F-01 (scheduler validation), F-02 (6 invariants), and F-03 (FailureRule serialization)."""

import unittest

from retrywitness.domain import (
    CommittedEffect,
    DeduplicationRecord,
    ExecutionAttempt,
    FailureRule,
    InvariantStatus,
    OperationIdentity,
    Strategy,
    TraceEvent,
    WorkerObservedOutcome,
)
from retrywitness.engine import run_simulation
from retrywitness.scenarios import UnsupportedContractError, get_builtin_scenario, validate_scenario_dict
from retrywitness.scheduler import EventScheduler, SchedulerError
from retrywitness.verify import (
    evaluate_at_most_once,
    evaluate_atomic_state_consistency,
    evaluate_bounded_retry,
    evaluate_immutable_identity_binding,
    evaluate_namespace_isolation,
    evaluate_observation_consistency,
)


class TestInvariantsAndFixes(unittest.TestCase):
    def test_f01_scheduler_rejects_bool_negative_float_and_bad_target(self) -> None:
        sched = EventScheduler()
        ident = OperationIdentity("ns", "op")
        for bad_tick in (True, False, -1, 1.5, "1"):
            with self.assertRaises(SchedulerError):
                sched.schedule(bad_tick, "DISPATCH_REQUEST", "w1", ident)  # type: ignore[arg-type]
        with self.assertRaises(SchedulerError):
            sched.schedule(0, "DISPATCH_REQUEST", "", ident)
        with self.assertRaises(SchedulerError):
            sched.schedule(0, "DISPATCH_REQUEST", "w1", ident, target_generation=True)  # type: ignore[arg-type]
        # Valid tick=0 must still work
        ev = sched.schedule(0, "DISPATCH_REQUEST", "w1", ident)
        self.assertEqual(ev.tick, 0)

    def test_f02_all_six_invariants_positive_and_negative(self) -> None:
        ident = OperationIdentity("ns", "op-1")
        other_ns = OperationIdentity("ns-other", "op-1")
        e1 = CommittedEffect("eff-1", ident, "a", "do", "t", "sha256:1", 1)
        e2_conflict = CommittedEffect("eff-2", ident, "a", "do", "t", "sha256:2", 2)
        rec_ok = DeduplicationRecord(ident, "a", "do", "t", "sha256:1", "eff-1")
        rec_cross_ns = DeduplicationRecord(other_ns, "a", "do", "t", "sha256:1", "eff-1")

        # 1. at_most_once: inconclusive on incomplete_reason
        self.assertEqual(
            evaluate_at_most_once(ident, (e1,), incomplete_reason="max_ticks").status,
            InvariantStatus.INCONCLUSIVE,
        )
        # 2. immutable_identity_binding: not_applicable for S1, violated on conflicting effects
        self.assertEqual(
            evaluate_immutable_identity_binding(ident, Strategy.S1, (e1,), ()).status,
            InvariantStatus.NOT_APPLICABLE,
        )
        self.assertEqual(
            evaluate_immutable_identity_binding(ident, Strategy.S4, (e1, e2_conflict), (rec_ok,)).status,
            InvariantStatus.VIOLATED,
        )
        # 3. namespace_isolation: violated on cross-namespace record->effect reference
        self.assertEqual(
            evaluate_namespace_isolation(ident, (e1,), (rec_cross_ns,)).status,
            InvariantStatus.VIOLATED,
        )
        # 4. bounded_retry: violated when attempts exceed max_attempts
        att1 = ExecutionAttempt("att-1", 1, WorkerObservedOutcome.ACKED_SUCCESS, "eff-1")
        att2 = ExecutionAttempt("att-2", 2, WorkerObservedOutcome.ACKED_SUCCESS, "eff-1")
        self.assertEqual(
            evaluate_bounded_retry(ident, (att1, att2), max_attempts=1).status,
            InvariantStatus.VIOLATED,
        )
        # 5. observation_consistency: violated when acked_success has no delivery trace
        self.assertEqual(
            evaluate_observation_consistency(ident, (att1,), ()).status,
            InvariantStatus.VIOLATED,
        )
        ev_ack = TraceEvent(1, 2, "acknowledgement_delivered", "network", ident, "att-1")
        self.assertEqual(
            evaluate_observation_consistency(ident, (att1,), (ev_ack,)).status,
            InvariantStatus.SATISFIED,
        )
        # 6. atomic_state_consistency: not_applicable for S3, violated for S4 mismatch
        self.assertEqual(
            evaluate_atomic_state_consistency(ident, Strategy.S3, (e1,), ()).status,
            InvariantStatus.NOT_APPLICABLE,
        )
        self.assertEqual(
            evaluate_atomic_state_consistency(ident, Strategy.S4, (e1,), ()).status,
            InvariantStatus.VIOLATED,
        )

    def test_f03_s3_witness_reproduces_from_embedded_scenario_only(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        res = run_simulation(
            sc,
            Strategy.S3,
            failure_rules=[FailureRule("receiver_crash_after_effect_before_dedup", attempt_number=1, restart_after_ticks=2)],
        )
        self.assertEqual(len(res.committed_effects), 2)
        self.assertEqual(len(res.witnesses), 1)
        w = res.witnesses[0]
        # Reproduce using ONLY w.scenario (no manual failure_rules kwarg)
        reconstructed = validate_scenario_dict(w.scenario)
        repro = run_simulation(reconstructed, Strategy(w.strategy))
        self.assertEqual(len(repro.committed_effects), 2)
        self.assertEqual(repro.witnesses[0].witness_id, w.witness_id)

    def test_s4_rejects_impossible_s3_crash_rule(self) -> None:
        sc = get_builtin_scenario("lost-ack")
        with self.assertRaises(UnsupportedContractError):
            run_simulation(
                sc,
                Strategy.S4,
                failure_rules=[FailureRule("receiver_crash_after_effect_before_dedup", attempt_number=1)],
            )
