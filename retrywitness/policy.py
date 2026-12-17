"""Authorization, approval lifecycle, and policy evaluation for RetryWitness."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from retrywitness.domain import (
    DomainValidationError,
    OperationIdentity,
    OperationRequest,
    validate_identifier,
)


class PolicyMode(str, Enum):
    P0 = "no_approval_required"
    P1 = "scoped_approval"
    P2 = "single_use_approval"


class PolicyFaultMode(str, Enum):
    NONE = "none"
    VALIDATION_ONLY = "validation_only"
    MISSING_BINDING_VALIDATION = "missing_binding_validation"


class ApprovalLifecycleState(str, Enum):
    NOT_YET_VALID = "not_yet_valid"
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    CONSUMED = "consumed"


class AuthorizationIntent(str, Enum):
    EXECUTE_NEW = "execute_new"
    READ_EXISTING = "read_existing"
    RETRY_UNKNOWN = "retry_unknown"


@dataclass(frozen=True)
class Approval:
    approval_id: str
    issuer: str
    actor: str
    namespace: str
    operation_id: str
    action: str
    target: str
    payload_digest: str
    valid_from_tick: int
    expires_at_tick: int
    single_use: bool = False

    def __post_init__(self) -> None:
        validate_identifier(self.approval_id, "approval_id")
        validate_identifier(self.issuer, "issuer")
        validate_identifier(self.actor, "actor")
        validate_identifier(self.namespace, "namespace")
        validate_identifier(self.operation_id, "operation_id")
        validate_identifier(self.action, "action")
        validate_identifier(self.target, "target")
        if not isinstance(self.payload_digest, str) or not self.payload_digest.startswith("sha256:"):
            raise DomainValidationError(f"Invalid payload_digest: {self.payload_digest!r}")
        for name, val in (("valid_from_tick", self.valid_from_tick), ("expires_at_tick", self.expires_at_tick)):
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise DomainValidationError(f"{name} must be a non-negative integer, got {val!r}")
        if self.expires_at_tick <= self.valid_from_tick:
            raise DomainValidationError("expires_at_tick must be > valid_from_tick")
        if not isinstance(self.single_use, bool):
            raise DomainValidationError("single_use must be a boolean")

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "issuer": self.issuer,
            "actor": self.actor,
            "namespace": self.namespace,
            "operation_id": self.operation_id,
            "action": self.action,
            "target": self.target,
            "payload_digest": self.payload_digest,
            "valid_from_tick": self.valid_from_tick,
            "expires_at_tick": self.expires_at_tick,
            "single_use": self.single_use,
        }


@dataclass
class ApprovalRuntimeState:
    approval: Approval
    revoked_at_tick: int | None = None
    consumed_at_tick: int | None = None
    consumed_effect_id: str | None = None

    def lifecycle_at(self, tick: int) -> ApprovalLifecycleState:
        if self.consumed_at_tick is not None:
            return ApprovalLifecycleState.CONSUMED
        if self.revoked_at_tick is not None and tick >= self.revoked_at_tick:
            return ApprovalLifecycleState.REVOKED
        if tick < self.approval.valid_from_tick:
            return ApprovalLifecycleState.NOT_YET_VALID
        if tick >= self.approval.expires_at_tick:
            return ApprovalLifecycleState.EXPIRED
        return ApprovalLifecycleState.ACTIVE


@dataclass(frozen=True)
class AuthorizationDecision:
    decision_id: str
    intent: AuthorizationIntent
    allowed: bool
    identity: OperationIdentity
    actor: str
    approval_id: str | None
    tick: int
    policy_mode: PolicyMode
    reason_code: str
    approval_state: ApprovalLifecycleState | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "intent": self.intent.value,
            "allowed": self.allowed,
            "identity": self.identity.to_dict(),
            "actor": self.actor,
            "approval_id": self.approval_id,
            "tick": self.tick,
            "policy_mode": self.policy_mode.value,
            "reason_code": self.reason_code,
            "approval_state": self.approval_state.value if self.approval_state else None,
        }


@dataclass(frozen=True)
class PolicyConfig:
    mode: PolicyMode = PolicyMode.P0
    fault_mode: PolicyFaultMode = PolicyFaultMode.NONE
    result_access_actors: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "mode": self.mode.value,
            "fault_mode": self.fault_mode.value,
        }
        if self.result_access_actors is not None:
            d["result_access_actors"] = list(self.result_access_actors)
        return d


class PolicyEvaluator:
    """Evaluates execute_new and read_existing against ApprovalRuntimeState."""

    def __init__(self, config: PolicyConfig, approvals: list[Approval] | None = None) -> None:
        self.config = config
        self.approvals: dict[str, ApprovalRuntimeState] = {
            a.approval_id: ApprovalRuntimeState(approval=a) for a in (approvals or [])
        }
        self.decisions: list[AuthorizationDecision] = []
        self._dec_seq = 0

    def revoke(self, approval_id: str, tick: int) -> bool:
        st = self.approvals.get(approval_id)
        if st is None:
            return False
        if st.revoked_at_tick is None:
            st.revoked_at_tick = tick
        return True

    def _record(
        self,
        intent: AuthorizationIntent,
        allowed: bool,
        identity: OperationIdentity,
        actor: str,
        approval_id: str | None,
        tick: int,
        reason_code: str,
        approval_state: ApprovalLifecycleState | None = None,
    ) -> AuthorizationDecision:
        self._dec_seq += 1
        dec = AuthorizationDecision(
            decision_id=f"dec-{self._dec_seq:04d}",
            intent=intent,
            allowed=allowed,
            identity=identity,
            actor=actor,
            approval_id=approval_id,
            tick=tick,
            policy_mode=self.config.mode,
            reason_code=reason_code,
            approval_state=approval_state,
        )
        self.decisions.append(dec)
        return dec

    def _find_matching_approval(self, req: OperationRequest) -> ApprovalRuntimeState | None:
        # Prefer exact binding match, else any approval for this operation_id
        for st in self.approvals.values():
            a = st.approval
            if a.namespace == req.identity.namespace and a.operation_id == req.identity.operation_id:
                return st
        return next(iter(self.approvals.values()), None)

    def evaluate_execute_new(
        self,
        req: OperationRequest,
        tick: int,
        *,
        is_commit_boundary: bool,
    ) -> AuthorizationDecision:
        if self.config.mode == PolicyMode.P0:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW,
                True,
                req.identity,
                req.actor,
                None,
                tick,
                "approval_not_required",
            )

        # Validation-only fault: skips commit-time recheck
        if is_commit_boundary and self.config.fault_mode == PolicyFaultMode.VALIDATION_ONLY:
            st = self._find_matching_approval(req)
            aid = st.approval.approval_id if st else None
            return self._record(
                AuthorizationIntent.EXECUTE_NEW,
                True,
                req.identity,
                req.actor,
                aid,
                tick,
                "authorized_faulty_validation_only",
                st.lifecycle_at(tick) if st else None,
            )

        st = self._find_matching_approval(req)
        if st is None:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW,
                False,
                req.identity,
                req.actor,
                None,
                tick,
                "approval_missing",
            )

        a = st.approval
        state = st.lifecycle_at(tick)

        if self.config.fault_mode != PolicyFaultMode.MISSING_BINDING_VALIDATION:
            if (
                a.namespace != req.identity.namespace
                or a.operation_id != req.identity.operation_id
                or a.actor != req.actor
                or a.action != req.action
                or a.target != req.target
                or a.payload_digest != req.payload_digest
            ):
                return self._record(
                    AuthorizationIntent.EXECUTE_NEW,
                    False,
                    req.identity,
                    req.actor,
                    a.approval_id,
                    tick,
                    "approval_binding_mismatch",
                    state,
                )

        if state == ApprovalLifecycleState.NOT_YET_VALID:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW, False, req.identity, req.actor, a.approval_id, tick, "approval_not_yet_valid", state
            )
        if state == ApprovalLifecycleState.EXPIRED:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW, False, req.identity, req.actor, a.approval_id, tick, "approval_expired", state
            )
        if state == ApprovalLifecycleState.REVOKED:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW, False, req.identity, req.actor, a.approval_id, tick, "approval_revoked", state
            )
        if state == ApprovalLifecycleState.CONSUMED:
            return self._record(
                AuthorizationIntent.EXECUTE_NEW, False, req.identity, req.actor, a.approval_id, tick, "approval_consumed", state
            )

        return self._record(
            AuthorizationIntent.EXECUTE_NEW, True, req.identity, req.actor, a.approval_id, tick, "authorized", state
        )

    def consume_if_single_use(self, approval_id: str | None, tick: int, effect_id: str) -> None:
        if self.config.mode != PolicyMode.P2 or approval_id is None:
            return
        st = self.approvals.get(approval_id)
        if st is not None and st.consumed_at_tick is None:
            st.consumed_at_tick = tick
            st.consumed_effect_id = effect_id

    def evaluate_read_existing(self, req: OperationRequest, tick: int) -> AuthorizationDecision:
        allowed_actors = self.config.result_access_actors
        if allowed_actors is None:
            if self.config.mode == PolicyMode.P0:
                return self._record(
                    AuthorizationIntent.READ_EXISTING, True, req.identity, req.actor, None, tick, "approval_not_required"
                )
            # Under P1/P2, default to authorized if actor matches approval actor
            st = self._find_matching_approval(req)
            if st is not None and st.approval.actor == req.actor:
                return self._record(
                    AuthorizationIntent.READ_EXISTING, True, req.identity, req.actor, st.approval.approval_id, tick, "authorized"
                )
            return self._record(
                AuthorizationIntent.READ_EXISTING, False, req.identity, req.actor, None, tick, "result_access_denied"
            )

        if req.actor in allowed_actors:
            return self._record(
                AuthorizationIntent.READ_EXISTING, True, req.identity, req.actor, None, tick, "authorized"
            )
        return self._record(
            AuthorizationIntent.READ_EXISTING, False, req.identity, req.actor, None, tick, "result_access_denied"
        )
