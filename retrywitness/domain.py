"""Core domain model for RetryWitness."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from retrywitness.canonical import canonical_digest, canonicalize_value, parse_canonical_json

_ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,128}$")


class DomainValidationError(ValueError):
    """Raised when a domain object or identifier fails validation."""


def validate_identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise DomainValidationError(
            f"Invalid {field_name}: {value!r} (must match ^[a-zA-Z0-9._:-]{{1,128}}$)"
        )
    return value


class Strategy(str, Enum):
    S1 = "S1"  # Blind retry
    S2 = "S2"  # Worker-local durable completion receipt
    S3 = "S3"  # Non-atomic receiver-side deduplication
    S4 = "S4"  # Atomic receiver-side deduplication


class WorkerObservedOutcome(str, Enum):
    NONE = "none"
    ACKED_SUCCESS = "acked_success"
    ACKED_REJECTED = "acked_rejected"
    TIMEOUT_UNKNOWN = "timeout_unknown"


class InvariantStatus(str, Enum):
    SATISFIED = "satisfied"
    VIOLATED = "violated"
    INCONCLUSIVE = "inconclusive"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class OperationIdentity:
    namespace: str
    operation_id: str

    def __post_init__(self) -> None:
        validate_identifier(self.namespace, "namespace")
        validate_identifier(self.operation_id, "operation_id")

    def to_dict(self) -> dict[str, str]:
        return {"namespace": self.namespace, "operation_id": self.operation_id}


@dataclass(frozen=True)
class OperationRequest:
    identity: OperationIdentity
    actor: str
    action: str
    target: str
    payload_canonical: str
    payload_digest: str

    @classmethod
    def create(
        cls,
        identity: OperationIdentity,
        actor: str,
        action: str,
        target: str,
        payload: Any,
    ) -> OperationRequest:
        validate_identifier(actor, "actor")
        validate_identifier(action, "action")
        validate_identifier(target, "target")
        payload_canonical = canonicalize_value(payload)
        payload_digest = canonical_digest(payload)
        return cls(
            identity=identity,
            actor=actor,
            action=action,
            target=target,
            payload_canonical=payload_canonical,
            payload_digest=payload_digest,
        )

    @property
    def payload(self) -> Any:
        """Return a fresh copy of the payload so external mutation cannot affect this request."""
        return parse_canonical_json(self.payload_canonical)

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity.to_dict(),
            "actor": self.actor,
            "action": self.action,
            "target": self.target,
            "payload": self.payload,
            "payload_digest": self.payload_digest,
        }


@dataclass(frozen=True)
class RetryConfig:
    max_attempts: int
    retry_on_unknown: bool

    def __post_init__(self) -> None:
        if not isinstance(self.max_attempts, int) or isinstance(self.max_attempts, bool):
            raise DomainValidationError("max_attempts must be an integer")
        if self.max_attempts < 1 or self.max_attempts > 16:
            raise DomainValidationError("max_attempts must be between 1 and 16")
        if not isinstance(self.retry_on_unknown, bool):
            raise DomainValidationError("retry_on_unknown must be a boolean")

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_attempts": self.max_attempts,
            "retry_on_unknown": self.retry_on_unknown,
        }


_SUPPORTED_FAULT_TYPES = {
    "request_lost",
    "ack_lost",
    "ack_delayed",
    "worker_crash_before_receipt",
    "receiver_crash_before_commit",
    "receiver_crash_after_effect_before_dedup",
}


@dataclass(frozen=True)
class FailureRule:
    """Explicit failure injection rule."""

    fault_type: str
    attempt_number: int = 1
    worker_id: str | None = None
    delay_ticks: int = 0
    restart_after_ticks: int = 2

    def __post_init__(self) -> None:
        if self.fault_type not in _SUPPORTED_FAULT_TYPES:
            raise DomainValidationError(f"Unsupported fault_type: {self.fault_type!r}")
        if isinstance(self.attempt_number, bool) or not isinstance(self.attempt_number, int) or self.attempt_number < 1:
            raise DomainValidationError(f"attempt_number must be a positive integer, got {self.attempt_number!r}")
        if self.worker_id is not None:
            validate_identifier(self.worker_id, "worker_id")
        if isinstance(self.delay_ticks, bool) or not isinstance(self.delay_ticks, int) or self.delay_ticks < 0:
            raise DomainValidationError(f"delay_ticks must be a non-negative integer, got {self.delay_ticks!r}")
        if isinstance(self.restart_after_ticks, bool) or not isinstance(self.restart_after_ticks, int) or self.restart_after_ticks < 1:
            raise DomainValidationError(f"restart_after_ticks must be a positive integer, got {self.restart_after_ticks!r}")

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "fault_type": self.fault_type,
            "attempt_number": self.attempt_number,
        }
        if self.worker_id is not None:
            d["worker_id"] = self.worker_id
        if self.delay_ticks != 0:
            d["delay_ticks"] = self.delay_ticks
        if self.restart_after_ticks != 2:
            d["restart_after_ticks"] = self.restart_after_ticks
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FailureRule:
        if not isinstance(data, dict):
            raise DomainValidationError("FailureRule must be an object")
        allowed = {"fault_type", "attempt_number", "worker_id", "delay_ticks", "restart_after_ticks"}
        unknown = set(data.keys()) - allowed
        if unknown:
            raise DomainValidationError(f"Unknown fields in FailureRule: {sorted(unknown)}")
        if "fault_type" not in data:
            raise DomainValidationError("FailureRule missing required field 'fault_type'")
        return cls(
            fault_type=data["fault_type"],
            attempt_number=data.get("attempt_number", 1),
            worker_id=data.get("worker_id"),
            delay_ticks=data.get("delay_ticks", 0),
            restart_after_ticks=data.get("restart_after_ticks", 2),
        )


@dataclass(frozen=True)
class FailureConfig:
    lost_ack_attempts: tuple[int, ...] = ()
    failure_rules: tuple[FailureRule, ...] = ()

    def __post_init__(self) -> None:
        for attempt_num in self.lost_ack_attempts:
            if not isinstance(attempt_num, int) or isinstance(attempt_num, bool) or attempt_num < 1:
                raise DomainValidationError(f"Invalid attempt number in lost_ack_attempts: {attempt_num!r}")

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"lost_ack_attempts": list(self.lost_ack_attempts)}
        if self.failure_rules:
            d["failure_rules"] = [r.to_dict() for r in self.failure_rules]
        return d


@dataclass(frozen=True)
class Scenario:
    schema_version: str
    scenario_id: str
    title: str
    request: OperationRequest
    policy: dict[str, Any]
    retry: RetryConfig
    failure: FailureConfig

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scenario_id": self.scenario_id,
            "title": self.title,
            "identity": self.request.identity.to_dict(),
            "actor": self.request.actor,
            "action": self.request.action,
            "target": self.request.target,
            "payload": self.request.payload,
            "policy": dict(self.policy),
            "retry": self.retry.to_dict(),
            "failure": self.failure.to_dict(),
        }


@dataclass(frozen=True)
class ExecutionAttempt:
    attempt_id: str
    attempt_number: int
    observed_outcome: WorkerObservedOutcome
    result_effect_id: str | None = None
    rejection_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "attempt_number": self.attempt_number,
            "observed_outcome": self.observed_outcome.value,
            "result_effect_id": self.result_effect_id,
            "rejection_code": self.rejection_code,
        }


@dataclass(frozen=True)
class CommittedEffect:
    effect_id: str
    identity: OperationIdentity
    actor: str
    action: str
    target: str
    payload_digest: str
    committed_at_tick: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect_id": self.effect_id,
            "identity": self.identity.to_dict(),
            "actor": self.actor,
            "action": self.action,
            "target": self.target,
            "payload_digest": self.payload_digest,
            "committed_at_tick": self.committed_at_tick,
        }


@dataclass(frozen=True)
class DeduplicationRecord:
    identity: OperationIdentity
    actor: str
    action: str
    target: str
    payload_digest: str
    effect_id: str


@dataclass(frozen=True)
class TraceEvent:
    seq: int
    tick: int
    event_type: str
    component: str
    identity: OperationIdentity
    attempt_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "tick": self.tick,
            "event_type": self.event_type,
            "component": self.component,
            "identity": self.identity.to_dict(),
            "attempt_id": self.attempt_id,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class InvariantResult:
    invariant_id: str
    status: InvariantStatus
    expected: str
    observed_effect_count: int
    identity: OperationIdentity
    evidence_effect_ids: tuple[str, ...]
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "invariant_id": self.invariant_id,
            "status": self.status.value,
            "expected": self.expected,
            "observed_effect_count": self.observed_effect_count,
            "identity": self.identity.to_dict(),
            "evidence_effect_ids": list(self.evidence_effect_ids),
            "explanation": self.explanation,
        }


@dataclass(frozen=True)
class ReliabilityWitness:
    schema_version: str
    engine_semantics_version: str
    package_version: str
    witness_id: str
    mode: str
    scenario: dict[str, Any]
    scenario_digest: str
    strategy: str
    policy: dict[str, Any]
    failure: dict[str, Any]
    violated_invariant: dict[str, Any]
    expected_behavior: str
    observed_behavior: str
    committed_effects: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    reproduction: dict[str, Any]
    assumptions_and_limitations: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "engine_semantics_version": self.engine_semantics_version,
            "package_version": self.package_version,
            "witness_id": self.witness_id,
            "mode": self.mode,
            "scenario": self.scenario,
            "scenario_digest": self.scenario_digest,
            "strategy": self.strategy,
            "policy": self.policy,
            "failure": self.failure,
            "violated_invariant": self.violated_invariant,
            "expected_behavior": self.expected_behavior,
            "observed_behavior": self.observed_behavior,
            "committed_effects": self.committed_effects,
            "trace": self.trace,
            "reproduction": self.reproduction,
            "assumptions_and_limitations": self.assumptions_and_limitations,
        }


@dataclass(frozen=True)
class RunResult:
    report_schema_version: str
    engine_semantics_version: str
    package_version: str
    scenario_id: str
    scenario_digest: str
    mode: str
    strategy: Strategy
    attempts: tuple[ExecutionAttempt, ...]
    committed_effects: tuple[CommittedEffect, ...]
    final_worker_outcome: WorkerObservedOutcome
    trace: tuple[TraceEvent, ...]
    invariants: tuple[InvariantResult, ...]
    witnesses: tuple[ReliabilityWitness, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_schema_version": self.report_schema_version,
            "engine_semantics_version": self.engine_semantics_version,
            "package_version": self.package_version,
            "scenario_id": self.scenario_id,
            "scenario_digest": self.scenario_digest,
            "mode": self.mode,
            "strategy": self.strategy.value,
            "attempt_count": len(self.attempts),
            "committed_effect_count": len(self.committed_effects),
            "final_worker_outcome": self.final_worker_outcome.value,
            "attempts": [a.to_dict() for a in self.attempts],
            "committed_effects": [e.to_dict() for e in self.committed_effects],
            "trace": [t.to_dict() for t in self.trace],
            "invariants": [i.to_dict() for i in self.invariants],
            "witnesses": [w.to_dict() for w in self.witnesses],
            "limitations": list(self.limitations),
        }
