"""Deterministic discrete-event simulation engine for S1, S2, S3, and S4."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.domain import (
    CommittedEffect,
    DeduplicationRecord,
    ExecutionAttempt,
    FailureConfig,
    FailureRule,
    InvariantStatus,
    OperationIdentity,
    OperationRequest,
    RunResult,
    Scenario,
    Strategy,
    TraceEvent,
    WorkerObservedOutcome,
)
from retrywitness.policy import (
    Approval,
    PolicyConfig,
    PolicyEvaluator,
    PolicyFaultMode,
    PolicyMode,
)
from retrywitness.scenarios import UnsupportedContractError
from retrywitness.scheduler import EventScheduler
from retrywitness.verify import (
    ENGINE_SEMANTICS_VERSION,
    REPORT_SCHEMA_VERSION,
    build_witness,
    evaluate_all_invariants,
    evaluate_governance_invariants,
)


@dataclass(frozen=True)
class DurableReceipt:
    identity: OperationIdentity
    actor: str
    action: str
    target: str
    payload_digest: str
    effect_id: str


@dataclass
class WorkerState:
    worker_id: str
    alive: bool = True
    generation: int = 1
    volatile_in_flight: dict[str, OperationIdentity] = field(default_factory=dict)
    durable_receipts: dict[tuple[str, str], DurableReceipt] = field(default_factory=dict)


@dataclass(frozen=True)
class ReceiverResponse:
    accepted: bool
    effect_id: str | None = None
    deduplicated: bool = False
    rejection_code: str | None = None
    pending_s3_dedup: bool = False


class Receiver:
    """Simulated receiver maintaining ground-truth effects and dedup records."""

    def __init__(self, strategy: Strategy) -> None:
        self.strategy = strategy
        self.alive = True
        self.generation = 1
        self.committed_effects: list[CommittedEffect] = []
        self._dedup_records: dict[tuple[str, str], DeduplicationRecord] = {}
        self._effect_seq = 0

    def _check_dedup(self, request: OperationRequest) -> ReceiverResponse | None:
        key = (request.identity.namespace, request.identity.operation_id)
        existing = self._dedup_records.get(key)
        if existing is None:
            return None
        if (
            existing.actor != request.actor
            or existing.action != request.action
            or existing.target != request.target
            or existing.payload_digest != request.payload_digest
        ):
            return ReceiverResponse(accepted=False, rejection_code="IDENTITY_CONFLICT")
        return ReceiverResponse(accepted=True, effect_id=existing.effect_id, deduplicated=True)

    def process(self, request: OperationRequest, tick: int) -> ReceiverResponse:
        if self.strategy in (Strategy.S1, Strategy.S2):
            return self._commit_new_effect(request, tick, record_dedup=False)

        if self.strategy == Strategy.S3:
            found = self._check_dedup(request)
            if found is not None:
                return found
            # S3 commits effect first; dedup record is persisted separately
            return self._commit_new_effect(request, tick, record_dedup=False, pending_s3=True)

        if self.strategy == Strategy.S4:
            found = self._check_dedup(request)
            if found is not None:
                return found
            return self._commit_new_effect(request, tick, record_dedup=True)

        raise ValueError(f"Unsupported strategy: {self.strategy}")

    def persist_s3_dedup(self, request: OperationRequest, effect_id: str) -> bool:
        """Persist S3 deduplication record separately. Returns False on record conflict."""
        key = (request.identity.namespace, request.identity.operation_id)
        if key in self._dedup_records:
            return False
        self._dedup_records[key] = DeduplicationRecord(
            identity=request.identity,
            actor=request.actor,
            action=request.action,
            target=request.target,
            payload_digest=request.payload_digest,
            effect_id=effect_id,
        )
        return True

    def _commit_new_effect(
        self,
        request: OperationRequest,
        tick: int,
        *,
        record_dedup: bool,
        pending_s3: bool = False,
    ) -> ReceiverResponse:
        self._effect_seq += 1
        effect_id = f"eff-{self._effect_seq:04d}"
        effect = CommittedEffect(
            effect_id=effect_id,
            identity=request.identity,
            actor=request.actor,
            action=request.action,
            target=request.target,
            payload_digest=request.payload_digest,
            committed_at_tick=tick,
        )
        self.committed_effects.append(effect)
        if record_dedup:
            key = (request.identity.namespace, request.identity.operation_id)
            self._dedup_records[key] = DeduplicationRecord(
                identity=request.identity,
                actor=request.actor,
                action=request.action,
                target=request.target,
                payload_digest=request.payload_digest,
                effect_id=effect_id,
            )
        return ReceiverResponse(
            accepted=True,
            effect_id=effect_id,
            deduplicated=False,
            pending_s3_dedup=pending_s3,
        )


def _should_retry(
    observed: WorkerObservedOutcome,
    attempt_number: int,
    max_attempts: int,
    retry_on_unknown: bool,
) -> bool:
    """Worker retry decision using ONLY worker-observable outcome and retry config."""
    if attempt_number >= max_attempts:
        return False
    if observed == WorkerObservedOutcome.TIMEOUT_UNKNOWN:
        return retry_on_unknown
    return False


def _match_rules(
    rules: list[FailureRule],
    fault_type: str,
    attempt_number: int,
    worker_id: str,
) -> FailureRule | None:
    for r in rules:
        if r.fault_type == fault_type and r.attempt_number == attempt_number:
            if r.worker_id is None or r.worker_id == worker_id:
                return r
    return None


def run_simulation(
    scenario: Scenario,
    strategy: Strategy,
    *,
    worker_dispatches: list[tuple[str, int, OperationRequest]] | None = None,
    failure_rules: list[FailureRule] | None = None,
    timeout_ticks: int = 4,
    policy_config: PolicyConfig | None = None,
    approvals: list[Approval] | None = None,
    revocations: list[tuple[str, int]] | None = None,
) -> RunResult:
    """Execute a deterministic discrete-event simulation for S1, S2, S3, or S4."""
    scheduler = EventScheduler()
    receiver = Receiver(strategy)
    workers: dict[str, WorkerState] = {}
    trace: list[TraceEvent] = []
    attempts: dict[str, ExecutionAttempt] = {}
    attempt_order: list[str] = []
    seq = 0
    attempt_seq = 0

    rules: list[FailureRule] = list(scenario.failure.failure_rules) + list(failure_rules or [])
    for r in rules:
        if r.fault_type == "receiver_crash_after_effect_before_dedup" and strategy == Strategy.S4:
            raise UnsupportedContractError(
                "FailureRule 'receiver_crash_after_effect_before_dedup' is impossible under atomic S4"
            )

    effective_failure = FailureConfig(
        lost_ack_attempts=scenario.failure.lost_ack_attempts,
        failure_rules=tuple(rules),
    )
    effective_policy = dict(scenario.policy)
    if policy_config is not None:
        effective_policy = policy_config.to_dict()
        if approvals:
            effective_policy["approvals"] = [a.to_dict() for a in approvals]
        if revocations:
            effective_policy["revocations"] = [{"approval_id": aid, "tick": tk} for aid, tk in revocations]

    effective_scenario = Scenario(
        schema_version=scenario.schema_version,
        scenario_id=scenario.scenario_id,
        title=scenario.title,
        request=scenario.request,
        policy=effective_policy,
        retry=scenario.retry,
        failure=effective_failure,
    )

    p_cfg = policy_config or PolicyConfig(
        mode=PolicyMode(effective_policy.get("mode", PolicyMode.P0.value)),
        fault_mode=PolicyFaultMode(effective_policy.get("fault_mode", PolicyFaultMode.NONE.value)),
        result_access_actors=tuple(effective_policy["result_access_actors"]) if "result_access_actors" in effective_policy else None,
    )
    p_approvals = list(approvals or [])
    if not p_approvals and "approvals" in effective_policy:
        p_approvals = [Approval(**a) for a in effective_policy["approvals"]]
    p_revocations = list(revocations or [])
    if not p_revocations and "revocations" in effective_policy:
        p_revocations = [(r["approval_id"], r["tick"]) for r in effective_policy["revocations"]]

    policy_eval = PolicyEvaluator(p_cfg, p_approvals)
    for aid, r_tick in p_revocations:
        scheduler.schedule(r_tick, "APPROVAL_REVOKE", "policy", effective_scenario.request.identity, payload={"approval_id": aid})

    for att_num in scenario.failure.lost_ack_attempts:
        rules.append(FailureRule(fault_type="ack_lost", attempt_number=att_num))

    dispatches = worker_dispatches or [("w1", 1, scenario.request)]
    for wid, tick, req in dispatches:
        if wid not in workers:
            workers[wid] = WorkerState(worker_id=wid)
        scheduler.schedule(
            tick,
            "DISPATCH_REQUEST",
            wid,
            req.identity,
            target_generation=workers[wid].generation,
            payload={"request": req, "attempt_number": 1},
        )

    def emit(
        event_type: str,
        component: str,
        identity: OperationIdentity,
        attempt_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        nonlocal seq
        seq += 1
        trace.append(
            TraceEvent(
                seq=seq,
                tick=scheduler.current_tick,
                event_type=event_type,
                component=component,
                identity=identity,
                attempt_id=attempt_id,
                details=details or {},
            )
        )

    final_outcome = WorkerObservedOutcome.NONE

    while (ev := scheduler.pop_next()) is not None:
        t = ev.tick
        if ev.event_type == "APPROVAL_REVOKE":
            aid = ev.payload["approval_id"]
            if policy_eval.revoke(aid, t):
                emit("approval_revoked", "policy", ev.identity, details={"approval_id": aid})
            continue

        if ev.event_type == "WORKER_RESTART":
            w = workers[ev.target]
            w.alive = True
            w.generation += 1
            emit("worker_restarted", ev.target, ev.identity, details={"generation": w.generation})
            continue

        if ev.event_type == "RECEIVER_RESTART":
            receiver.alive = True
            receiver.generation += 1
            emit("receiver_restarted", "receiver", ev.identity, details={"generation": receiver.generation})
            continue

        if ev.event_type == "DISPATCH_REQUEST":
            w = workers[ev.target]
            if not w.alive or (ev.target_generation is not None and ev.target_generation != w.generation):
                emit("stale_event_ignored", ev.target, ev.identity, ev.attempt_id)
                continue
            req: OperationRequest = ev.payload["request"]
            att_num: int = ev.payload["attempt_number"]

            # S2: check worker-local durable receipt before dispatching
            if strategy == Strategy.S2:
                key = (req.identity.namespace, req.identity.operation_id)
                rec = w.durable_receipts.get(key)
                if rec is not None:
                    if (
                        rec.actor != req.actor
                        or rec.action != req.action
                        or rec.target != req.target
                        or rec.payload_digest != req.payload_digest
                    ):
                        emit("receipt_conflict_rejected", w.worker_id, req.identity, details={"rejection_code": "IDENTITY_CONFLICT"})
                        final_outcome = WorkerObservedOutcome.ACKED_REJECTED
                        continue
                    read_dec = policy_eval.evaluate_read_existing(req, t)
                    if not read_dec.allowed:
                        emit("result_access_denied", w.worker_id, req.identity, details={"reason_code": read_dec.reason_code, "actor": req.actor})
                        final_outcome = WorkerObservedOutcome.ACKED_REJECTED
                        continue
                    emit("worker_receipt_hit", w.worker_id, req.identity, details={"effect_id": rec.effect_id, "actor": req.actor})
                    final_outcome = WorkerObservedOutcome.ACKED_SUCCESS
                    continue

            # Preliminary authorization check before dispatch (skip for S3/S4 retries so receiver can check dedup/read_existing)
            if not (att_num > 1 and strategy in (Strategy.S3, Strategy.S4)):
                prelim_dec = policy_eval.evaluate_execute_new(req, t, is_commit_boundary=False)
                if not prelim_dec.allowed:
                    emit("preliminary_authz_denied", w.worker_id, req.identity, details={"reason_code": prelim_dec.reason_code})
                    final_outcome = WorkerObservedOutcome.ACKED_REJECTED
                    continue

            attempt_seq += 1
            att_id = f"att-{attempt_seq:04d}"
            attempt_order.append(att_id)
            attempts[att_id] = ExecutionAttempt(
                attempt_id=att_id,
                attempt_number=att_num,
                observed_outcome=WorkerObservedOutcome.NONE,
            )
            w.volatile_in_flight[att_id] = req.identity
            emit("attempt_started", w.worker_id, req.identity, att_id, {"attempt_number": att_num})
            emit("request_dispatched", w.worker_id, req.identity, att_id)

            if _match_rules(rules, "request_lost", att_num, w.worker_id):
                emit("request_lost", "network", req.identity, att_id)
                scheduler.schedule(
                    t + timeout_ticks,
                    "ATTEMPT_TIMEOUT",
                    w.worker_id,
                    req.identity,
                    attempt_id=att_id,
                    target_generation=w.generation,
                    payload={"request": req, "attempt_number": att_num},
                )
                continue

            scheduler.schedule(
                t + 1,
                "DELIVER_REQUEST",
                "receiver",
                req.identity,
                attempt_id=att_id,
                target_generation=receiver.generation,
                payload={"request": req, "attempt_number": att_num, "worker_id": w.worker_id, "worker_gen": w.generation},
            )
            scheduler.schedule(
                t + timeout_ticks,
                "ATTEMPT_TIMEOUT",
                w.worker_id,
                req.identity,
                attempt_id=att_id,
                target_generation=w.generation,
                payload={"request": req, "attempt_number": att_num},
            )
            continue

        if ev.event_type == "DELIVER_REQUEST":
            req = ev.payload["request"]
            att_num = ev.payload["attempt_number"]
            wid = ev.payload["worker_id"]
            w_gen = ev.payload["worker_gen"]
            if not receiver.alive:
                emit("receiver_unavailable", "receiver", req.identity, ev.attempt_id)
                continue
            if _match_rules(rules, "receiver_crash_before_commit", att_num, wid) is not None:
                r_rule = _match_rules(rules, "receiver_crash_before_commit", att_num, wid)
                receiver.alive = False
                emit("receiver_crashed", "receiver", req.identity, ev.attempt_id, {"phase": "before_commit"})
                assert r_rule is not None
                scheduler.schedule(t + r_rule.restart_after_ticks, "RECEIVER_RESTART", "receiver", req.identity)
                continue

            resp = receiver.process(req, t)
            if resp.accepted and resp.deduplicated:
                read_dec = policy_eval.evaluate_read_existing(req, t)
                if not read_dec.allowed:
                    emit("result_access_denied", "receiver", req.identity, ev.attempt_id, {"reason_code": read_dec.reason_code})
                    resp = ReceiverResponse(accepted=False, rejection_code=read_dec.reason_code)
                else:
                    emit("existing_result_returned", "receiver", req.identity, ev.attempt_id, {"effect_id": resp.effect_id, "actor": req.actor})
            elif not resp.accepted:
                emit("identity_conflict_rejected", "receiver", req.identity, ev.attempt_id, {"rejection_code": resp.rejection_code})
            else:
                # New effect commitment boundary: enforce commit-time authorization
                commit_dec = policy_eval.evaluate_execute_new(req, t, is_commit_boundary=True)
                if not commit_dec.allowed:
                    # Roll back the uncommitted new effect in S1-S4
                    receiver.committed_effects.pop()
                    if strategy == Strategy.S4:
                        receiver._dedup_records.pop((req.identity.namespace, req.identity.operation_id), None)
                    emit("commit_authz_denied", "receiver", req.identity, ev.attempt_id, {"reason_code": commit_dec.reason_code})
                    resp = ReceiverResponse(accepted=False, rejection_code=commit_dec.reason_code)
                else:
                    assert resp.effect_id is not None
                    policy_eval.consume_if_single_use(commit_dec.approval_id, t, resp.effect_id)
                    emit("receiver_effect_committed", "receiver", req.identity, ev.attempt_id, {"effect_id": resp.effect_id, "approval_id": commit_dec.approval_id})

            if resp.pending_s3_dedup:
                if _match_rules(rules, "receiver_crash_after_effect_before_dedup", att_num, wid) is not None:
                    r_rule = _match_rules(rules, "receiver_crash_after_effect_before_dedup", att_num, wid)
                    receiver.alive = False
                    emit("receiver_crashed", "receiver", req.identity, ev.attempt_id, {"phase": "after_effect_before_dedup"})
                    assert r_rule is not None
                    scheduler.schedule(t + r_rule.restart_after_ticks, "RECEIVER_RESTART", "receiver", req.identity)
                    continue
                scheduler.schedule(
                    t + 1,
                    "S3_PERSIST_DEDUP",
                    "receiver",
                    req.identity,
                    attempt_id=ev.attempt_id,
                    target_generation=receiver.generation,
                    payload={"request": req, "effect_id": resp.effect_id, "attempt_number": att_num, "worker_id": wid, "worker_gen": w_gen, "resp": resp},
                )
                continue

            _schedule_ack(scheduler, emit, rules, t, ev.attempt_id, req, att_num, wid, w_gen, resp)
            continue

        if ev.event_type == "S3_PERSIST_DEDUP":
            if not receiver.alive or (ev.target_generation is not None and ev.target_generation != receiver.generation):
                emit("stale_event_ignored", "receiver", ev.identity, ev.attempt_id)
                continue
            req = ev.payload["request"]
            eff_id = ev.payload["effect_id"]
            att_num = ev.payload["attempt_number"]
            wid = ev.payload["worker_id"]
            w_gen = ev.payload["worker_gen"]
            resp = ev.payload["resp"]
            persisted = receiver.persist_s3_dedup(req, eff_id)
            if persisted:
                emit("s3_dedup_persisted", "receiver", req.identity, ev.attempt_id, {"effect_id": eff_id})
            else:
                emit("s3_dedup_record_conflict", "receiver", req.identity, ev.attempt_id, {"effect_id": eff_id})
            _schedule_ack(scheduler, emit, rules, t, ev.attempt_id, req, att_num, wid, w_gen, resp)
            continue

        if ev.event_type == "DELIVER_ACK":
            w = workers[ev.target]
            if not w.alive or (ev.target_generation is not None and ev.target_generation != w.generation):
                emit("stale_ack_ignored", w.worker_id, ev.identity, ev.attempt_id)
                continue
            req = ev.payload["request"]
            resp = ev.payload["resp"]
            att_num = ev.payload["attempt_number"]
            emit("acknowledgement_delivered", "network", req.identity, ev.attempt_id)
            observed = WorkerObservedOutcome.ACKED_SUCCESS if resp.accepted else WorkerObservedOutcome.ACKED_REJECTED
            attempts[ev.attempt_id] = ExecutionAttempt(
                attempt_id=ev.attempt_id,
                attempt_number=att_num,
                observed_outcome=observed,
                result_effect_id=resp.effect_id,
                rejection_code=resp.rejection_code,
            )
            w.volatile_in_flight.pop(ev.attempt_id, None)
            final_outcome = observed

            if strategy == Strategy.S2 and resp.accepted and resp.effect_id is not None:
                c_rule = _match_rules(rules, "worker_crash_before_receipt", att_num, w.worker_id)
                if c_rule is not None:
                    w.alive = False
                    w.volatile_in_flight.clear()
                    emit("worker_crashed", w.worker_id, req.identity, ev.attempt_id, {"phase": "before_receipt"})
                    scheduler.schedule(t + c_rule.restart_after_ticks, "WORKER_RESTART", w.worker_id, req.identity)
                    continue
                key = (req.identity.namespace, req.identity.operation_id)
                w.durable_receipts[key] = DurableReceipt(
                    identity=req.identity,
                    actor=req.actor,
                    action=req.action,
                    target=req.target,
                    payload_digest=req.payload_digest,
                    effect_id=resp.effect_id,
                )
                emit("worker_receipt_persisted", w.worker_id, req.identity, ev.attempt_id, {"effect_id": resp.effect_id})
            continue

        if ev.event_type == "ATTEMPT_TIMEOUT":
            w = workers[ev.target]
            if not w.alive or (ev.target_generation is not None and ev.target_generation != w.generation):
                continue
            if ev.attempt_id not in w.volatile_in_flight:
                # Already acknowledged; timeout does not overwrite acked outcome
                continue
            w.volatile_in_flight.pop(ev.attempt_id, None)
            req = ev.payload["request"]
            att_num = ev.payload["attempt_number"]
            observed = WorkerObservedOutcome.TIMEOUT_UNKNOWN
            emit("unknown_outcome_observed", w.worker_id, req.identity, ev.attempt_id)
            attempts[ev.attempt_id] = ExecutionAttempt(
                attempt_id=ev.attempt_id,
                attempt_number=att_num,
                observed_outcome=observed,
            )
            final_outcome = observed
            if _should_retry(observed, att_num, scenario.retry.max_attempts, scenario.retry.retry_on_unknown):
                emit("retry_scheduled", w.worker_id, req.identity, ev.attempt_id)
                scheduler.schedule(
                    t + 1,
                    "DISPATCH_REQUEST",
                    w.worker_id,
                    req.identity,
                    target_generation=w.generation,
                    payload={"request": req, "attempt_number": att_num + 1},
                )
            elif att_num >= scenario.retry.max_attempts:
                emit("retry_budget_exhausted", w.worker_id, req.identity, ev.attempt_id)
            continue

    emit("run_completed", "engine", scenario.request.identity)

    committed = tuple(receiver.committed_effects)
    dedup_recs = tuple(receiver._dedup_records.values())
    rel_invariants = evaluate_all_invariants(
        identity=effective_scenario.request.identity,
        strategy=strategy,
        attempts=tuple(attempts[aid] for aid in attempt_order),
        committed_effects=committed,
        dedup_records=dedup_recs,
        trace=tuple(trace),
        max_attempts=effective_scenario.retry.max_attempts,
        worker_count=len(workers),
        incomplete_reason=scheduler.limit_reached,
    )
    gov_invariants = evaluate_governance_invariants(
        identity=effective_scenario.request.identity,
        policy_config=p_cfg,
        committed_effects=committed,
        approvals=policy_eval.approvals,
        trace=tuple(trace),
        incomplete_reason=scheduler.limit_reached,
    )
    invariants = rel_invariants + gov_invariants
    scenario_digest = canonical_digest(effective_scenario.to_dict())

    witnesses = tuple(
        build_witness(
            scenario=effective_scenario,
            scenario_digest=scenario_digest,
            strategy=strategy,
            invariant=inv,
            committed_effects=committed,
            trace=tuple(trace),
        )
        for inv in invariants
        if inv.status == InvariantStatus.VIOLATED
    )

    return RunResult(
        report_schema_version=REPORT_SCHEMA_VERSION,
        engine_semantics_version=ENGINE_SEMANTICS_VERSION,
        package_version=__version__,
        scenario_id=effective_scenario.scenario_id,
        scenario_digest=scenario_digest,
        mode="simulation",
        strategy=strategy,
        attempts=tuple(attempts[aid] for aid in attempt_order),
        committed_effects=committed,
        final_worker_outcome=final_outcome,
        trace=tuple(trace),
        invariants=invariants,
        witnesses=witnesses,
        limitations=(
            "Discrete-event simulation; does not prove real SQLite or external API durability.",
            "Witness integrity digest is not a cryptographic authenticity signature.",
        ),
    )


def _schedule_ack(
    scheduler: EventScheduler,
    emit: Any,
    rules: list[FailureRule],
    t: int,
    att_id: str | None,
    req: OperationRequest,
    att_num: int,
    wid: str,
    w_gen: int,
    resp: ReceiverResponse,
) -> None:
    if _match_rules(rules, "ack_lost", att_num, wid) is not None:
        emit("acknowledgement_lost", "network", req.identity, att_id)
        return
    delay = 1
    d_rule = _match_rules(rules, "ack_delayed", att_num, wid)
    if d_rule is not None:
        delay = 1 + d_rule.delay_ticks
    scheduler.schedule(
        t + delay,
        "DELIVER_ACK",
        wid,
        req.identity,
        attempt_id=att_id,
        target_generation=w_gen,
        payload={"request": req, "resp": resp, "attempt_number": att_num},
    )
