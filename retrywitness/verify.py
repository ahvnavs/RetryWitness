"""Independent invariant evaluation and self-contained ReliabilityWitness generation."""

from __future__ import annotations

from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.policy import ApprovalRuntimeState, PolicyConfig, PolicyMode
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

ENGINE_SEMANTICS_VERSION = "0.3.0"
WITNESS_SCHEMA_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"

KNOWN_INVARIANT_IDS: frozenset[str] = frozenset(
    {
        "at_most_once_side_effect",
        "immutable_identity_binding",
        "namespace_isolation",
        "bounded_retry",
        "observation_consistency",
        "atomic_state_consistency",
        "authorized_effect_commitment",
        "approval_binding_integrity",
        "approval_lifecycle_integrity",
        "single_use_approval_integrity",
        "result_access_authorization",
    }
)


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
    """Safety property: each worker's attempts do not exceed max_attempts."""
    limit = max_attempts * max(1, worker_count)
    # Check per-attempt number (individual worker budget) as well as aggregate
    over_individual = [a for a in attempts if a.attempt_number > max_attempts]
    if over_individual or len(attempts) > limit:
        return InvariantResult(
            invariant_id="bounded_retry",
            status=InvariantStatus.VIOLATED,
            expected=f"Each worker's attempts <= {max_attempts} (aggregate <= {limit})",
            observed_effect_count=len(attempts),
            identity=identity,
            evidence_effect_ids=(),
            explanation=f"Observed {len(attempts)} attempts (individual max exceeded: {bool(over_individual)}).",
        )

    return InvariantResult(
        invariant_id="bounded_retry",
        status=InvariantStatus.SATISFIED,
        expected=f"Each worker's attempts <= {max_attempts} (aggregate <= {limit})",
        observed_effect_count=len(attempts),
        identity=identity,
        evidence_effect_ids=(),
        explanation=f"Observed {len(attempts)} attempt(s) within per-worker budget {max_attempts}.",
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


def evaluate_governance_invariants(
    *,
    identity: OperationIdentity,
    policy_config: PolicyConfig,
    committed_effects: tuple[CommittedEffect, ...],
    approvals: dict[str, ApprovalRuntimeState],
    trace: tuple[TraceEvent, ...],
    incomplete_reason: str | None = None,
) -> tuple[InvariantResult, ...]:
    """Evaluate G1-G5 governance invariants independently from committed-effect & trace evidence."""
    g5 = _evaluate_g5_result_access(
        identity=identity,
        policy_config=policy_config,
        committed_effects=committed_effects,
        approvals=approvals,
        trace=trace,
        incomplete_reason=incomplete_reason,
    )

    if policy_config.mode == PolicyMode.P0:
        na = lambda inv_id, exp: InvariantResult(
            invariant_id=inv_id,
            status=InvariantStatus.NOT_APPLICABLE,
            expected=exp,
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=(),
            explanation="Policy mode is no_approval_required (P0).",
        )
        return (
            na("authorized_effect_commitment", "Committed effects have valid commit-time approval"),
            na("approval_binding_integrity", "Approvals only authorize matching bindings"),
            na("approval_lifecycle_integrity", "Approvals are active at commit tick"),
            na("single_use_approval_integrity", "Single-use approvals authorize at most one effect"),
            g5,
        )

    # Map effect_id -> approval_id from receiver_effect_committed trace events
    eff_to_app: dict[str, str | None] = {}
    for ev in trace:
        if ev.event_type == "receiver_effect_committed" and "effect_id" in ev.details:
            eff_to_app[ev.details["effect_id"]] = ev.details.get("approval_id")

    g1_viol = False
    g2_viol = False
    g3_viol = False
    app_use_counts: dict[str, int] = {}

    for eff in committed_effects:
        aid = eff_to_app.get(eff.effect_id)
        if aid is None or aid not in approvals:
            g1_viol = True
            continue
        app_use_counts[aid] = app_use_counts.get(aid, 0) + 1
        st = approvals[aid]
        a = st.approval
        if (
            a.namespace != eff.identity.namespace
            or a.operation_id != eff.identity.operation_id
            or a.actor != eff.actor
            or a.action != eff.action
            or a.target != eff.target
            or a.payload_digest != eff.payload_digest
        ):
            g2_viol = True
        if (
            eff.committed_at_tick < a.valid_from_tick
            or eff.committed_at_tick >= a.expires_at_tick
            or (st.revoked_at_tick is not None and eff.committed_at_tick >= st.revoked_at_tick)
        ):
            g3_viol = True

    g1 = InvariantResult(
        invariant_id="authorized_effect_commitment",
        status=InvariantStatus.VIOLATED if (g1_viol or g2_viol or g3_viol) else InvariantStatus.SATISFIED,
        expected="Every committed effect has valid commit-time approval",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="Unauthorized effect commitment detected." if (g1_viol or g2_viol or g3_viol) else "All committed effects had valid commit-time authorization.",
    )
    g2 = InvariantResult(
        invariant_id="approval_binding_integrity",
        status=InvariantStatus.VIOLATED if g2_viol else InvariantStatus.SATISFIED,
        expected="Approvals only authorize matching (namespace, operation_id, actor, action, target, payload_digest)",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="Approval binding mismatch on committed effect." if g2_viol else "All approval bindings match committed effects.",
    )
    g3 = InvariantResult(
        invariant_id="approval_lifecycle_integrity",
        status=InvariantStatus.VIOLATED if g3_viol else InvariantStatus.SATISFIED,
        expected="Approvals are active (not expired/revoked/not-yet-valid) at commit tick",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation="Effect committed under invalid/revoked/expired approval lifecycle state." if g3_viol else "All approvals were active at commit tick.",
    )

    if policy_config.mode != PolicyMode.P2:
        g4 = InvariantResult(
            invariant_id="single_use_approval_integrity",
            status=InvariantStatus.NOT_APPLICABLE,
            expected="Single-use approvals authorize at most one committed effect",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=(),
            explanation="Policy mode is not single_use_approval (P2).",
        )
    else:
        g4_viol = any(cnt > 1 for cnt in app_use_counts.values())
        g4 = InvariantResult(
            invariant_id="single_use_approval_integrity",
            status=InvariantStatus.VIOLATED if g4_viol else InvariantStatus.SATISFIED,
            expected="Single-use approvals authorize at most one committed effect",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
            explanation="Single-use approval authorized multiple effects." if g4_viol else "Single-use approval authorized at most one effect.",
        )

    return (g1, g2, g3, g4, g5)


def _evaluate_g5_result_access(
    *,
    identity: OperationIdentity,
    policy_config: PolicyConfig,
    committed_effects: tuple[CommittedEffect, ...],
    approvals: dict[str, ApprovalRuntimeState],
    trace: tuple[TraceEvent, ...],
    incomplete_reason: str | None = None,
) -> InvariantResult:
    """G5: Independently verify every protected result disclosure was authorized."""
    if policy_config.mode == PolicyMode.P0 and policy_config.result_access_actors is None:
        return InvariantResult(
            invariant_id="result_access_authorization",
            status=InvariantStatus.NOT_APPLICABLE,
            expected="Protected result retrieval is authorized",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=(),
            explanation="Policy mode is P0 with unrestricted result access.",
        )

    eff_map = {e.effect_id: e for e in committed_effects}
    disclosures = [
        ev for ev in trace if ev.event_type in ("existing_result_returned", "worker_receipt_hit")
    ]
    allowed_actors = (
        set(policy_config.result_access_actors)
        if policy_config.result_access_actors is not None
        else {st.approval.actor for st in approvals.values()}
    )

    for ev in disclosures:
        actor = ev.details.get("actor")
        eff_id = ev.details.get("effect_id")
        if not actor or not eff_id:
            return InvariantResult(
                invariant_id="result_access_authorization",
                status=InvariantStatus.INCONCLUSIVE,
                expected="Protected result retrieval has complete actor and effect_id evidence",
                observed_effect_count=len(committed_effects),
                identity=identity,
                evidence_effect_ids=(),
                explanation="Result disclosure trace event is missing actor or effect_id evidence.",
            )
        eff = eff_map.get(eff_id)
        if eff is None or eff.identity != ev.identity:
            return InvariantResult(
                invariant_id="result_access_authorization",
                status=InvariantStatus.VIOLATED,
                expected="Disclosed effect_id must match operation identity and namespace",
                observed_effect_count=len(committed_effects),
                identity=identity,
                evidence_effect_ids=(eff_id,),
                explanation=f"Disclosed effect {eff_id!r} does not match {ev.identity.namespace}:{ev.identity.operation_id}.",
            )
        if actor not in allowed_actors:
            return InvariantResult(
                invariant_id="result_access_authorization",
                status=InvariantStatus.VIOLATED,
                expected="Protected result retrieval is authorized for requesting actor",
                observed_effect_count=len(committed_effects),
                identity=identity,
                evidence_effect_ids=(eff_id,),
                explanation=f"Unauthorized actor {actor!r} received existing result {eff_id!r}.",
            )

    if incomplete_reason is not None:
        return InvariantResult(
            invariant_id="result_access_authorization",
            status=InvariantStatus.INCONCLUSIVE,
            expected="Protected result retrieval is authorized",
            observed_effect_count=len(committed_effects),
            identity=identity,
            evidence_effect_ids=(),
            explanation=f"Execution incomplete ({incomplete_reason}); cannot certify result access.",
        )

    return InvariantResult(
        invariant_id="result_access_authorization",
        status=InvariantStatus.SATISFIED,
        expected="Protected result retrieval is authorized",
        observed_effect_count=len(committed_effects),
        identity=identity,
        evidence_effect_ids=tuple(e.effect_id for e in committed_effects),
        explanation=f"Verified {len(disclosures)} protected result retrieval(s) complied with policy.",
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
