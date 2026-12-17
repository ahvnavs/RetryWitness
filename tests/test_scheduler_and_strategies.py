"""Tests for EventScheduler, S2, S3, S4 concurrency, crashes, and exhaustive enumeration."""

import itertools
import unittest

from retrywitness.domain import (
    FailureConfig,
    InvariantStatus,
    OperationIdentity,
    OperationRequest,
    RetryConfig,
    Scenario,
    Strategy,
    WorkerObservedOutcome,
)
from retrywitness.engine import FailureRule, run_simulation
from retrywitness.scenarios import get_builtin_scenario
from retrywitness.scheduler import EventScheduler, SchedulerError


class TestSchedulerAndStrategies(unittest.TestCase):
    def test_scheduler_ordering_and_past_rejection(self) -> None:
        sched = EventScheduler()
        ident = OperationIdentity("ns", "op")
        sched.schedule(2, "ATTEMPT_TIMEOUT", "w1", ident)
        sched.schedule(2, "WORKER_RESTART", "w1", ident)
        sched.schedule(2, "DISPATCH_REQUEST", "w1", ident)

        e1 = sched.pop_next()
        e2 = sched.pop_next()
        e3 = sched.pop_next()
        assert e1 and e2 and e3
        self.assertEqual(e1.event_type, "WORKER_RESTART")
        self.assertEqual(e2.event_type, "DISPATCH_REQUEST")
        self.assertEqual(e3.event_type, "ATTEMPT_TIMEOUT")

        with self.assertRaises(SchedulerError):
            sched.schedule(1, "DISPATCH_REQUEST", "w1", ident)

    def test_s2_receipt_protects_after_ack_but_fails_on_lost_ack(self) -> None:
        sc_ok = get_builtin_scenario("normal-success")
        req = sc_ok.request
        # Same worker w1 dispatches twice after ack; S2 receipt suppresses 2nd effect
        res = run_simulation(
            sc_ok,
            Strategy.S2,
            worker_dispatches=[("w1", 1, req), ("w1", 10, req)],
        )
        self.assertEqual(len(res.committed_effects), 1)
        self.assertEqual(res.invariants[0].status, InvariantStatus.SATISFIED)

        # Lost ack -> no receipt -> S2 duplicates
        sc_lost = get_builtin_scenario("lost-ack")
        res_lost = run_simulation(sc_lost, Strategy.S2)
        self.assertEqual(len(res_lost.committed_effects), 2)
        self.assertEqual(res_lost.invariants[0].status, InvariantStatus.VIOLATED)

    def test_s3_protects_on_lost_ack_but_fails_on_crash_between_effect_and_dedup(self) -> None:
        sc_lost = get_builtin_scenario("lost-ack")
        res_ok = run_simulation(sc_lost, Strategy.S3)
        self.assertEqual(len(res_ok.committed_effects), 1)
        self.assertEqual(res_ok.invariants[0].status, InvariantStatus.SATISFIED)

        # Crash between effect commit and S3 dedup persistence -> duplicate on retry
        res_crash = run_simulation(
            sc_lost,
            Strategy.S3,
            failure_rules=[FailureRule(fault_type="receiver_crash_after_effect_before_dedup", attempt_number=1, restart_after_ticks=2)],
        )
        self.assertEqual(len(res_crash.committed_effects), 2)
        self.assertEqual(res_crash.invariants[0].status, InvariantStatus.VIOLATED)
        self.assertEqual(len(res_crash.witnesses), 1)

    def test_concurrent_workers_s3_races_while_s4_deduplicates(self) -> None:
        sc = get_builtin_scenario("normal-success")
        dispatches = [("w1", 1, sc.request), ("w2", 1, sc.request)]
        r_s3 = run_simulation(sc, Strategy.S3, worker_dispatches=dispatches)
        r_s4 = run_simulation(sc, Strategy.S4, worker_dispatches=dispatches)
        self.assertEqual(len(r_s3.committed_effects), 2)
        self.assertEqual(len(r_s4.committed_effects), 1)

    def test_delayed_ack_arriving_before_timeout(self) -> None:
        sc = get_builtin_scenario("normal-success")
        res = run_simulation(
            sc,
            Strategy.S1,
            failure_rules=[FailureRule(fault_type="ack_delayed", attempt_number=1, delay_ticks=1)],
            timeout_ticks=5,
        )
        self.assertEqual(len(res.attempts), 1)
        self.assertEqual(res.final_worker_outcome, WorkerObservedOutcome.ACKED_SUCCESS)

    def test_exhaustive_lost_ack_enumeration_60_configs(self) -> None:
        count = 0
        for max_att in range(1, 5):
            for r_unk in (False, True):
                for rlen in range(0, max_att + 1):
                    for combo in itertools.combinations(range(1, max_att + 1), rlen):
                        sc = Scenario(
                            schema_version="1.0",
                            scenario_id="enum-test",
                            title="Enum",
                            request=OperationRequest.create(
                                OperationIdentity("ns", "op"), "act", "do", "tgt", {"k": 1}
                            ),
                            policy={"require_approval": False},
                            retry=RetryConfig(max_attempts=max_att, retry_on_unknown=r_unk),
                            failure=FailureConfig(lost_ack_attempts=combo),
                        )
                        r1 = run_simulation(sc, Strategy.S1)
                        r4 = run_simulation(sc, Strategy.S4)
                        self.assertEqual(len(r1.committed_effects), len(r1.attempts))
                        self.assertEqual(len(r4.committed_effects), 1)
                        count += 1
        self.assertEqual(count, 60)
