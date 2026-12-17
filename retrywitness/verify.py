"""Independent invariant evaluation and self-contained ReliabilityWitness generation."""

from __future__ import annotations

from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.domain import (
    CommittedEffect,
    DeduplicationRecord,
    ExecutionAttempt,
    InvariantResult,
    InvariantStatus,
    OperationIdentity,
    ReliabilityWitness,
    Scenario,
    Strategy,
    TraceEvent,
    WorkerObservedOutcome,
)

ENGINE_SEMANTICS_VERSION = "0.2.0"
WITNESS_SCHEMA_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"


def evaluate_at_most_once(
    identity: OperationIdentity,
    committed_effects: tuple[CommittedEffect, ...],
    *,
    incomplete_reason: str | None = None,
) -> InvariantResult:
    """Evaluate at_most_once_side_effect from actual committed-effect evidence."""
    matching = [e for e in committed_effects if e.identity == identity]
    count = len(matching)
    effect_ids = tuple(e.effect_id for e in matching)

    if count > 1:
        return InvariantResult(
            invariant_id="at_most_once_side_effect",
            status=InvariantStatus.VIOLATED,
            expected="Committed effect count for operation identity <= 1",
            observed_effect_count=count,
            identity=identity,
            evidence_effect_ids=effect_ids,
            explanation=(
                f"Observed {count} committed effects ({', '.join(effect_ids)}) for "
                f"{identity.namespace}:{identity.operation_id}, exceeding the at-most-once bound."
            ),
        )

    if incomplete_reason is not None:
        return InvariantResult(
            invariant_id="at_most_once_side_effect",
            status=InvariantStatus.INCONCLUSIVE,
            expected="Committed effect count for operation identity <= 1",
            observed_effect_count=count,
            identity=identity,
            evidence_effect_ids=effect_ids,
            explanation=f"Execution incomplete ({incomplete_reason}); cannot certify at-most-once.",
        )

    return InvariantResult(
        invariant_id="at_most_once_side_effect",
        status=InvariantStatus.SATISFIED,
        expected="Committed effect count for operation identity <= 1",
        observed_effect_count=count,
        identity=identity,
        evidence_effect_ids=effect_ids,
        explanation=(
            f"Observed {count} committed effect(s) for "
            f"{identity.namespace}:{identity.operation_id} in this finite simulation."
        ),
    )


def evaluate_immutable_identity_binding(
    identity: OperationIdentity,
    strategy: Strategy,
    committed_effects: tuple[CommittedEffect, ...],
    dedup_records: tuple[DeduplicationRecord, ...],
) -> InvariantResult:
    """Verify protected records and effects preserve immutable request binding."""
    if strategy == Strategy.S1:
        return InvariantResult(
            invariant_id="immutable_identity_binding",
            status=InvariantStatus.NOT_APPLICABLE,
            expected="Protected operation records preserve immutable request binding",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
            explanation="S1 has no durable identity protection.",
        )

    bindings = {
        (e.actor, e.action, e.target, e.payload_digest)
        for e in committed_effects
        if e.identity == identity
    }
    if len(bindings) > 1:
        return InvariantResult(
            invariant_id="immutable_identity_binding",
            status=InvariantStatus.VIOLATED,
            expected="All committed effects for one identity share identical bound attributes",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
            explanation="Conflicting bound attributes committed under the same operation identity.",
        )

    for rec in dedup_records:
        if rec.identity == identity and bindings:
            if (rec.actor, rec.action, rec.target, rec.payload_digest) not in bindings:
                return InvariantResult(
                    invariant_id="immutable_identity_binding",
                    status=InvariantStatus.VIOLATED,
                    expected="Deduplication record binding matches committed effect binding",
                    observed_effect_count=len(committed_effects),
                    identity=identity,
                    evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
                    explanation="Deduplication record binding diverges from committed effect.",
                )

    return InvariantResult(
        invariant_id="immutable_identity_binding",
        status=InvariantStatus.SATISFIED,
        expected="Protected operation records preserve immutable request binding",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="All committed effects and protected records share consistent bindings.",
    )


def evaluate_namespace_isolation(
    identity: OperationIdentity,
    committed_effects: tuple[CommittedEffect, ...],
    dedup_records: tuple[DeduplicationRecord, ...],
) -> InvariantResult:
    """Verify records and effects in distinct namespaces do not collide."""
    effect_map = {e.effect_id: e for e in committed_effects}
    for rec in dedup_records:
        eff = effect_map.get(rec.effect_id)
        if eff is not None and eff.identity.namespace != rec.identity.namespace:
            return InvariantResult(
                invariant_id="namespace_isolation",
                status=InvariantStatus.VIOLATED,
                expected="Deduplication records only reference effects in the same namespace",
                observed_effect_count=len(committed_effects),
                identity=identity,
                evidence_effect_ids=(rec.effect_id,),
                explanation=(
                    f"Cross-namespace reference: record in {rec.identity.namespace!r} "
                    f"points to effect in {eff.identity.namespace!r}."
                ),
            )

    return InvariantResult(
        invariant_id="namespace_isolation",
        status=InvariantStatus.SATISFIED,
        expected="Operations in distinct namespaces remain isolated",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="No cross-namespace record or effect collisions observed.",
    )


def evaluate_bounded_retry(
    identity: OperationIdentity,
    attempts: tuple[ExecutionAttempt, ...],
    max_attempts: int,
    *,
    worker_count: int = 1,
) -> InvariantResult:
    """Safety property: actual transmitted attempts do not exceed max_attempts * worker_count."""
    limit = max_attempts * max(1, worker_count)
    if len(attempts) > limit:
        return InvariantResult(
            invariant_id="bounded_retry",
            status=InvariantStatus.VIOLATED,
            expected=f"Total transmitted attempts <= {limit}",
            observed_effect_count=len(attempts),
            identity=identity,
            evidence_effect_ids=(),
            explanation=f"Observed {len(attempts)} attempts, exceeding budget {limit}.",
        )

    return InvariantResult(
        invariant_id="bounded_retry",
        status=InvariantStatus.SATISFIED,
        expected=f"Total transmitted attempts <= {limit}",
        observed_effect_count=len(attempts),
        identity=identity,
        evidence_effect_ids=(),
        explanation=f"Observed {len(attempts)} attempt(s) within budget {limit}.",
    )


def evaluate_observation_consistency(
    identity: OperationIdentity,
    attempts: tuple[ExecutionAttempt, ...],
    trace: tuple[TraceEvent, ...],
) -> InvariantResult:
    """Verify worker-observed success is backed by acknowledgement or receipt evidence."""
    acked_attempts = {
        ev.attempt_id for ev in trace if ev.event_type == "acknowledgement_delivered" and ev.attempt_id
    }
    for att in attempts:
        if att.observed_outcome == WorkerObservedOutcome.ACKED_SUCCESS:
            if att.attempt_id not in acked_attempts:
                return InvariantResult(
                    invariant_id="observation_consistency",
                    status=InvariantStatus.VIOLATED,
                    expected="Every acked_success attempt has an acknowledgement_delivered trace event",
                    observed_effect_count=len(attempts),
                    identity=identity,
                    evidence_effect_ids=(),
                    explanation=f"Attempt {att.attempt_id} observed acked_success without delivery evidence.",
                )

    return InvariantResult(
        invariant_id="observation_consistency",
        status=InvariantStatus.SATISFIED,
        expected="Worker-observed outcomes are backed by delivery/receipt evidence",
        observed_effect_count=len(attempts),
        identity=identity,
        evidence_effect_ids=(),
        explanation="All worker-observed outcomes are consistent with trace evidence.",
    )


def evaluate_atomic_state_consistency(
    identity: OperationIdentity,
    strategy: Strategy,
    committed_effects: tuple[CommittedEffect, ...],
    dedup_records: tuple[DeduplicationRecord, ...],
) -> InvariantResult:
    """Verify S4 committed effects and dedup records are 1-to-1 consistent."""
    if strategy != Strategy.S4:
        return InvariantResult(
            invariant_id="atomic_state_consistency",
            status=InvariantStatus.NOT_APPLICABLE,
            expected="1-to-1 consistency between S4 effects and dedup records",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
            explanation=f"Strategy {strategy.value} does not claim atomic effect+dedup commitment.",
        )

    eff_ids = {e.effect_id for e in committed_effects}
    rec_eff_ids = {r.effect_id for r in dedup_records}
    if eff_ids != rec_eff_ids:
        return InvariantResult(
            invariant_id="atomic_state_consistency",
            status=InvariantStatus.VIOLATED,
            expected="Every S4 effect has a matching dedup record and vice versa",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
            explanation=(
                f"S4 state mismatch: effects={sorted(eff_ids)}, dedup_records={sorted(rec_eff_ids)}."
            ),
        )

    return InvariantResult(
        invariant_id="atomic_state_consistency",
        status=InvariantStatus.SATISFIED,
        expected="Every S4 effect has a matching dedup record and vice versa",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="All S4 committed effects and deduplication records are 1-to-1 consistent.",
    )


def evaluate_all_invariants(
    *,
    identity: OperationIdentity,
    strategy: Strategy,
    attempts: tuple[ExecutionAttempt, ...],
    committed_effects: tuple[CommittedEffect, ...],
    dedup_records: tuple[DeduplicationRecord, ...],
    trace: tuple[TraceEvent, ...],
    max_attempts: int,
    worker_count: int = 1,
    incomplete_reason: str | None = None,
) -> tuple[InvariantResult, ...]:
    """Evaluate all six invariants from actual execution evidence."""
    return (
        evaluate_at_most_once(identity, committed_effects, incomplete_reason=incomplete_reason),
        evaluate_immutable_identity_binding(identity, strategy, committed_effects, dedup_records),
        evaluate_namespace_isolation(identity, committed_effects, dedup_records),
        evaluate_bounded_retry(identity, attempts, max_attempts, worker_count=worker_count),
        evaluate_observation_consistency(identity, attempts, trace),
        evaluate_atomic_state_consistency(identity, strategy, committed_effects, dedup_records),
    )


def build_witness(
    scenario: Scenario,
    scenario_digest: str,
    strategy: Strategy,
    invariant: InvariantResult,
    committed_effects: tuple[CommittedEffect, ...],
    trace: tuple[TraceEvent, ...],
) -> ReliabilityWitness:
    """Build a deterministic, self-contained ReliabilityWitness for a violated invariant."""
    scenario_dict = scenario.to_dict()
    effects_list = [e.to_dict() for e in committed_effects]
    trace_list = [t.to_dict() for t in trace]
    inv_dict = invariant.to_dict()

    reproduction = {
        "command": f"python -m retrywitness run {scenario.scenario_id} --strategy {strategy.value}",
        "strategy": strategy.value,
    }
    limitations = [
        "Modeled discrete simulation; does not prove production distributed-system behavior.",
        "Witness integrity digest is not a cryptographic authenticity signature.",
        "Automatic witness minimization is not enabled in this version.",
    ]

    witness_body: dict[str, Any] = {
        "schema_version": WITNESS_SCHEMA_VERSION,
        "engine_semantics_version": ENGINE_SEMANTICS_VERSION,
        "package_version": __version__,
        "mode": "simulation",
        "scenario": scenario_dict,
        "scenario_digest": scenario_digest,
        "strategy": strategy.value,
        "policy": dict(scenario.policy),
        "failure": scenario.failure.to_dict(),
        "violated_invariant": inv_dict,
        "expected_behavior": invariant.expected,
        "observed_behavior": invariant.explanation,
        "committed_effects": effects_list,
        "trace": trace_list,
        "reproduction": reproduction,
        "assumptions_and_limitations": limitations,
    }
    witness_id = canonical_digest(witness_body)

    return ReliabilityWitness(
        schema_version=WITNESS_SCHEMA_VERSION,
        engine_semantics_version=ENGINE_SEMANTICS_VERSION,
        package_version=__version__,
        witness_id=witness_id,
        mode="simulation",
        scenario=scenario_dict,
        scenario_digest=scenario_digest,
        strategy=strategy.value,
        policy=dict(scenario.policy),
        failure=scenario.failure.to_dict(),
        violated_invariant=inv_dict,
        expected_behavior=invariant.expected,
        observed_behavior=invariant.explanation,
        committed_effects=effects_list,
        trace=trace_list,
        reproduction=reproduction,
        assumptions_and_limitations=limitations,
    )
