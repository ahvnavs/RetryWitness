"""Deterministic discrete-step simulation engine for S1 and S4."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.domain import (
    CommittedEffect,
    DeduplicationRecord,
    ExecutionAttempt,
    InvariantStatus,
    OperationIdentity,
    OperationRequest,
    RunResult,
    Scenario,
    Strategy,
    TraceEvent,
    WorkerObservedOutcome,
)
from retrywitness.verify import (
    ENGINE_SEMANTICS_VERSION,
    REPORT_SCHEMA_VERSION,
    build_witness,
    evaluate_at_most_once,
)


@dataclass(frozen=True)
class ReceiverResponse:
    accepted: bool
    effect_id: str | None = None
    deduplicated: bool = False
    rejection_code: str | None = None


class Receiver:
    """Simulated receiver maintaining ground-truth effects and (for S4) dedup records."""

    def __init__(self, strategy: Strategy) -> None:
        self.strategy = strategy
        self.committed_effects: list[CommittedEffect] = []
        self._dedup_records: dict[tuple[str, str], DeduplicationRecord] = {}
        self._effect_seq = 0

    def process(self, request: OperationRequest, tick: int) -> ReceiverResponse:
        if self.strategy == Strategy.S1:
            return self._commit_new_effect(request, tick, record_dedup=False)

        if self.strategy == Strategy.S4:
            key = (request.identity.namespace, request.identity.operation_id)
            existing = self._dedup_records.get(key)
            if existing is not None:
                if (
                    existing.actor != request.actor
                    or existing.action != request.action
                    or existing.target != request.target
                    or existing.payload_digest != request.payload_digest
                ):
                    return ReceiverResponse(
                        accepted=False,
                        rejection_code="IDENTITY_CONFLICT",
                    )
                return ReceiverResponse(
                    accepted=True,
                    effect_id=existing.effect_id,
                    deduplicated=True,
                )
            return self._commit_new_effect(request, tick, record_dedup=True)

        raise ValueError(f"Unsupported strategy: {self.strategy}")

    def _commit_new_effect(
        self, request: OperationRequest, tick: int, *, record_dedup: bool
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
        return ReceiverResponse(accepted=True, effect_id=effect_id, deduplicated=False)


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


def run_simulation(scenario: Scenario, strategy: Strategy) -> RunResult:
    """Execute a deterministic simulation for the given scenario and strategy."""
    receiver = Receiver(strategy)
    trace: list[TraceEvent] = []
    attempts: list[ExecutionAttempt] = []
    seq = 0
    tick = 0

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
                tick=tick,
                event_type=event_type,
                component=component,
                identity=identity,
                attempt_id=attempt_id,
                details=details or {},
            )
        )

    lost_acks = set(scenario.failure.lost_ack_attempts)
    final_outcome = WorkerObservedOutcome.NONE
    attempt_number = 0

    while attempt_number < scenario.retry.max_attempts:
        attempt_number += 1
        attempt_id = f"att-{attempt_number:04d}"
        tick += 1
        emit("attempt_started", "worker", scenario.request.identity, attempt_id, {"attempt_number": attempt_number})

        tick += 1
        emit("request_dispatched", "worker", scenario.request.identity, attempt_id)

        tick += 1
        response = receiver.process(scenario.request, tick)
        if not response.accepted:
            emit(
                "identity_conflict_rejected",
                "receiver",
                scenario.request.identity,
                attempt_id,
                {"rejection_code": response.rejection_code},
            )
        elif response.deduplicated:
            emit(
                "existing_result_returned",
                "receiver",
                scenario.request.identity,
                attempt_id,
                {"effect_id": response.effect_id},
            )
        else:
            emit(
                "receiver_effect_committed",
                "receiver",
                scenario.request.identity,
                attempt_id,
                {"effect_id": response.effect_id},
            )

        tick += 1
        if attempt_number in lost_acks:
            emit("acknowledgement_lost", "network", scenario.request.identity, attempt_id)
            observed = WorkerObservedOutcome.TIMEOUT_UNKNOWN
            emit("unknown_outcome_observed", "worker", scenario.request.identity, attempt_id)
            attempts.append(
                ExecutionAttempt(
                    attempt_id=attempt_id,
                    attempt_number=attempt_number,
                    observed_outcome=observed,
                )
            )
        else:
            emit("acknowledgement_delivered", "network", scenario.request.identity, attempt_id)
            observed = (
                WorkerObservedOutcome.ACKED_SUCCESS
                if response.accepted
                else WorkerObservedOutcome.ACKED_REJECTED
            )
            attempts.append(
                ExecutionAttempt(
                    attempt_id=attempt_id,
                    attempt_number=attempt_number,
                    observed_outcome=observed,
                    result_effect_id=response.effect_id,
                    rejection_code=response.rejection_code,
                )
            )

        final_outcome = observed
        if _should_retry(
            observed,
            attempt_number,
            scenario.retry.max_attempts,
            scenario.retry.retry_on_unknown,
        ):
            emit("retry_scheduled", "worker", scenario.request.identity, attempt_id)
        else:
            if observed == WorkerObservedOutcome.TIMEOUT_UNKNOWN and attempt_number >= scenario.retry.max_attempts:
                emit("retry_budget_exhausted", "worker", scenario.request.identity, attempt_id)
            break

    tick += 1
    emit("run_completed", "engine", scenario.request.identity)

    committed = tuple(receiver.committed_effects)
    invariant = evaluate_at_most_once(scenario.request.identity, committed)
    scenario_digest = canonical_digest(scenario.to_dict())

    witnesses = ()
    if invariant.status == InvariantStatus.VIOLATED:
        witness = build_witness(
            scenario=scenario,
            scenario_digest=scenario_digest,
            strategy=strategy,
            invariant=invariant,
            committed_effects=committed,
            trace=tuple(trace),
        )
        witnesses = (witness,)

    return RunResult(
        report_schema_version=REPORT_SCHEMA_VERSION,
        engine_semantics_version=ENGINE_SEMANTICS_VERSION,
        package_version=__version__,
        scenario_id=scenario.scenario_id,
        scenario_digest=scenario_digest,
        mode="simulation",
        strategy=strategy,
        attempts=tuple(attempts),
        committed_effects=committed,
        final_worker_outcome=final_outcome,
        trace=tuple(trace),
        invariants=(invariant,),
        witnesses=witnesses,
        limitations=(
            "Sequential deterministic simulation; does not model concurrent interleavings.",
            "S4 atomicity is modeled; does not establish real SQLite or external API durability.",
        ),
    )
