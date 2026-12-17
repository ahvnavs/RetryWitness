"""Invariant evaluation and self-contained ReliabilityWitness generation."""

from __future__ import annotations

from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.domain import (
    CommittedEffect,
    InvariantResult,
    InvariantStatus,
    OperationIdentity,
    ReliabilityWitness,
    Scenario,
    Strategy,
    TraceEvent,
)

ENGINE_SEMANTICS_VERSION = "0.1.0"
WITNESS_SCHEMA_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"


def evaluate_at_most_once(
    identity: OperationIdentity,
    committed_effects: tuple[CommittedEffect, ...],
) -> InvariantResult:
    """Evaluate at_most_once_side_effect from actual committed-effect evidence."""
    matching = [e for e in committed_effects if e.identity == identity]
    count = len(matching)
    effect_ids = tuple(e.effect_id for e in matching)

    if count <= 1:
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
