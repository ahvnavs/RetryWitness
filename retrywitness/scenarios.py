"""Scenario loading, validation, and built-in fixtures."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from retrywitness.canonical import CanonicalJsonError, canonical_digest, parse_canonical_json
from retrywitness.domain import (
    DomainValidationError,
    FailureConfig,
    OperationIdentity,
    OperationRequest,
    RetryConfig,
    Scenario,
    validate_identifier,
)

SCENARIO_SCHEMA_VERSION = "1.0"

_ALLOWED_TOP_KEYS = {
    "schema_version",
    "scenario_id",
    "title",
    "identity",
    "actor",
    "action",
    "target",
    "payload",
    "policy",
    "retry",
    "failure",
}
_ALLOWED_POLICY_KEYS = {"require_approval"}
_ALLOWED_RETRY_KEYS = {"max_attempts", "retry_on_unknown"}
_ALLOWED_FAILURE_KEYS = {"lost_ack_attempts", "failure_rules"}


class ScenarioValidationError(ValueError):
    """Raised when a scenario fails schema or value validation (exit code 2)."""


class UnsupportedContractError(ValueError):
    """Raised when a scenario uses an unsupported schema version or policy (exit code 3)."""


def _check_keys(obj: dict[str, Any], allowed: set[str], required: set[str], context: str) -> None:
    if not isinstance(obj, dict):
        raise ScenarioValidationError(f"{context} must be an object")
    unknown = set(obj.keys()) - allowed
    if unknown:
        raise ScenarioValidationError(f"Unknown fields in {context}: {sorted(unknown)}")
    missing = required - set(obj.keys())
    if missing:
        raise ScenarioValidationError(f"Missing required fields in {context}: {sorted(missing)}")


def validate_scenario_dict(data: dict[str, Any]) -> Scenario:
    """Validate a parsed JSON dict and return a normalized Scenario."""
    _check_keys(data, _ALLOWED_TOP_KEYS, _ALLOWED_TOP_KEYS, "scenario")

    schema_version = data["schema_version"]
    if schema_version != SCENARIO_SCHEMA_VERSION:
        raise UnsupportedContractError(
            f"Unsupported scenario schema_version: {schema_version!r} (expected {SCENARIO_SCHEMA_VERSION!r})"
        )

    try:
        scenario_id = validate_identifier(data["scenario_id"], "scenario_id")
        title = data["title"]
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise ScenarioValidationError("title must be a non-empty string (<= 200 chars)")

        ident_raw = data["identity"]
        _check_keys(ident_raw, {"namespace", "operation_id"}, {"namespace", "operation_id"}, "identity")
        identity = OperationIdentity(
            namespace=ident_raw["namespace"],
            operation_id=ident_raw["operation_id"],
        )

        request = OperationRequest.create(
            identity=identity,
            actor=data["actor"],
            action=data["action"],
            target=data["target"],
            payload=data["payload"],
        )

        policy = data["policy"]
        if not isinstance(policy, dict):
            raise ScenarioValidationError("policy must be an object")
        if "mode" in policy:
            # Extended P0/P1/P2 policy format
            from retrywitness.policy import PolicyFaultMode, PolicyMode
            mode_val = policy["mode"]
            if mode_val not in {m.value for m in PolicyMode}:
                raise UnsupportedContractError(f"Unsupported policy.mode: {mode_val!r}")
            if "fault_mode" in policy and policy["fault_mode"] not in {f.value for f in PolicyFaultMode}:
                raise UnsupportedContractError(f"Unsupported policy.fault_mode: {policy['fault_mode']!r}")
            normalized_policy: dict[str, Any] = dict(policy)
        else:
            _check_keys(policy, _ALLOWED_POLICY_KEYS, _ALLOWED_POLICY_KEYS, "policy")
            if policy["require_approval"] is not False:
                raise UnsupportedContractError(
                    "Only policy.require_approval=false is supported in legacy policy format"
                )
            normalized_policy = {"require_approval": False}

        retry_raw = data["retry"]
        _check_keys(retry_raw, _ALLOWED_RETRY_KEYS, _ALLOWED_RETRY_KEYS, "retry")
        retry = RetryConfig(
            max_attempts=retry_raw["max_attempts"],
            retry_on_unknown=retry_raw["retry_on_unknown"],
        )

        failure_raw = data["failure"]
        _check_keys(failure_raw, _ALLOWED_FAILURE_KEYS, {"lost_ack_attempts"}, "failure")
        lost_acks = failure_raw["lost_ack_attempts"]
        if not isinstance(lost_acks, list):
            raise ScenarioValidationError("failure.lost_ack_attempts must be a list")
        raw_rules = failure_raw.get("failure_rules", [])
        if not isinstance(raw_rules, list):
            raise ScenarioValidationError("failure.failure_rules must be a list")
        from retrywitness.domain import FailureRule
        parsed_rules = tuple(FailureRule.from_dict(r) for r in raw_rules)
        failure = FailureConfig(lost_ack_attempts=tuple(lost_acks), failure_rules=parsed_rules)

        return Scenario(
            schema_version=schema_version,
            scenario_id=scenario_id,
            title=title.strip(),
            request=request,
            policy=normalized_policy,
            retry=retry,
            failure=failure,
        )
    except (DomainValidationError, CanonicalJsonError) as exc:
        raise ScenarioValidationError(str(exc)) from exc


def load_scenario_file(path: Path) -> Scenario:
    """Load and validate a scenario from a JSON file."""
    from retrywitness.canonical import MAX_JSON_BYTES

    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(MAX_JSON_BYTES + 1)
        if len(raw_bytes) > MAX_JSON_BYTES:
            raise ScenarioValidationError(
                f"Scenario file {path} exceeds maximum size of {MAX_JSON_BYTES} bytes"
            )
        raw = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ScenarioValidationError(f"Scenario file {path} is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise ScenarioValidationError(f"Cannot read scenario file {path}: {exc}") from exc
    try:
        parsed = parse_canonical_json(raw)
    except CanonicalJsonError as exc:
        raise ScenarioValidationError(str(exc)) from exc
    if not isinstance(parsed, dict):
        raise ScenarioValidationError("Scenario root must be a JSON object")
    return validate_scenario_dict(parsed)


_BUILTIN_SCENARIOS: dict[str, dict[str, Any]] = {
    "lost-ack": {
        "schema_version": "1.0",
        "scenario_id": "lost-ack",
        "title": "Lost acknowledgement on replacement order",
        "identity": {"namespace": "orders", "operation_id": "op-replace-101"},
        "actor": "agent-fulfillment",
        "action": "create_replacement_order",
        "target": "warehouse-east",
        "payload": {"order_id": "ord-9001", "sku": "WIDGET-42", "quantity": 1},
        "policy": {"require_approval": False},
        "retry": {"max_attempts": 2, "retry_on_unknown": True},
        "failure": {"lost_ack_attempts": [1]},
    },
    "normal-success": {
        "schema_version": "1.0",
        "scenario_id": "normal-success",
        "title": "Normal replacement order with delivered acknowledgement",
        "identity": {"namespace": "orders", "operation_id": "op-replace-102"},
        "actor": "agent-fulfillment",
        "action": "create_replacement_order",
        "target": "warehouse-east",
        "payload": {"order_id": "ord-9002", "sku": "WIDGET-42", "quantity": 1},
        "policy": {"require_approval": False},
        "retry": {"max_attempts": 2, "retry_on_unknown": True},
        "failure": {"lost_ack_attempts": []},
    },
    "all-acks-lost": {
        "schema_version": "1.0",
        "scenario_id": "all-acks-lost",
        "title": "All acknowledgements lost up to retry budget",
        "identity": {"namespace": "orders", "operation_id": "op-replace-103"},
        "actor": "agent-fulfillment",
        "action": "create_replacement_order",
        "target": "warehouse-east",
        "payload": {"order_id": "ord-9003", "sku": "WIDGET-42", "quantity": 1},
        "policy": {"require_approval": False},
        "retry": {"max_attempts": 3, "retry_on_unknown": True},
        "failure": {"lost_ack_attempts": [1, 2, 3]},
    },
    "no-retry-on-unknown": {
        "schema_version": "1.0",
        "scenario_id": "no-retry-on-unknown",
        "title": "Lost acknowledgement with retry_on_unknown disabled",
        "identity": {"namespace": "orders", "operation_id": "op-replace-104"},
        "actor": "agent-fulfillment",
        "action": "create_replacement_order",
        "target": "warehouse-east",
        "payload": {"order_id": "ord-9004", "sku": "WIDGET-42", "quantity": 1},
        "policy": {"require_approval": False},
        "retry": {"max_attempts": 3, "retry_on_unknown": False},
        "failure": {"lost_ack_attempts": [1]},
    },
    "gov-single-use-lost-ack": {
        "schema_version": "1.0",
        "scenario_id": "gov-single-use-lost-ack",
        "title": "Single-use approval (P2) with lost acknowledgement",
        "identity": {"namespace": "orders", "operation_id": "op-gov-201"},
        "actor": "agent-fulfillment",
        "action": "create_replacement_order",
        "target": "warehouse-east",
        "payload": {"order_id": "ord-9010", "sku": "WIDGET-42", "quantity": 1},
        "policy": {
            "mode": "single_use_approval",
            "fault_mode": "none",
            "approvals": [
                {
                    "approval_id": "apr-201",
                    "issuer": "issuer-ops",
                    "actor": "agent-fulfillment",
                    "namespace": "orders",
                    "operation_id": "op-gov-201",
                    "action": "create_replacement_order",
                    "target": "warehouse-east",
                    "payload_digest": canonical_digest(
                        {"order_id": "ord-9010", "sku": "WIDGET-42", "quantity": 1}
                    ),
                    "valid_from_tick": 0,
                    "expires_at_tick": 100,
                    "single_use": True,
                }
            ],
        },
        "retry": {"max_attempts": 2, "retry_on_unknown": True},
        "failure": {"lost_ack_attempts": [1]},
    },
}


def list_builtin_scenarios() -> list[Scenario]:
    """Return all built-in validated scenarios."""
    return [validate_scenario_dict(_BUILTIN_SCENARIOS[k]) for k in sorted(_BUILTIN_SCENARIOS)]


def get_builtin_scenario(scenario_id: str) -> Scenario:
    """Return a built-in scenario by ID."""
    if scenario_id not in _BUILTIN_SCENARIOS:
        raise ScenarioValidationError(f"Unknown built-in scenario: {scenario_id!r}")
    return validate_scenario_dict(_BUILTIN_SCENARIOS[scenario_id])
