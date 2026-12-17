"""Declarative expectation contract and deterministic suite verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from retrywitness.canonical import MAX_JSON_BYTES, CanonicalJsonError, parse_canonical_json
from retrywitness.domain import RunResult, Strategy
from retrywitness.engine import run_simulation
from retrywitness.scenarios import get_builtin_scenario

EXPECTATION_SCHEMA_VERSION = "1.0"

_ALLOWED_EXP_KEYS = {
    "schema_version",
    "scenario_id",
    "strategy",
    "expected_effects",
    "expected_attempts",
    "expected_outcome",
    "expected_invariants",
    "expected_witness_count",
}


class ExpectationValidationError(ValueError):
    """Raised when an expectation JSON is malformed or invalid (exit code 2)."""


@dataclass(frozen=True)
class Expectation:
    schema_version: str
    scenario_id: str
    strategy: Strategy
    expected_effects: int | None = None
    expected_attempts: int | None = None
    expected_outcome: str | None = None
    expected_invariants: dict[str, str] | None = None
    expected_witness_count: int | None = None

    def __post_init__(self) -> None:
        if self.expected_invariants is not None and len(self.expected_invariants) == 0:
            raise ExpectationValidationError("expected_invariants must not be empty when provided")
        has_assertion = any(
            x is not None
            for x in (
                self.expected_effects,
                self.expected_attempts,
                self.expected_outcome,
                self.expected_invariants,
                self.expected_witness_count,
            )
        )
        if not has_assertion:
            raise ExpectationValidationError("Expectation must specify at least one assertion")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Expectation:
        if not isinstance(data, dict):
            raise ExpectationValidationError("Expectation must be a JSON object")
        unknown = set(data.keys()) - _ALLOWED_EXP_KEYS
        if unknown:
            raise ExpectationValidationError(f"Unknown fields in expectation: {sorted(unknown)}")
        if data.get("schema_version") != EXPECTATION_SCHEMA_VERSION:
            raise ExpectationValidationError(
                f"Unsupported expectation schema_version: {data.get('schema_version')!r}"
            )
        sid = data.get("scenario_id")
        if not isinstance(sid, str) or not sid:
            raise ExpectationValidationError("expectation.scenario_id must be a non-empty string")
        try:
            strat = Strategy(data.get("strategy"))
        except ValueError as exc:
            raise ExpectationValidationError(f"Invalid strategy in expectation: {data.get('strategy')!r}") from exc

        for int_field in ("expected_effects", "expected_attempts", "expected_witness_count"):
            val = data.get(int_field)
            if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val < 0):
                raise ExpectationValidationError(f"{int_field} must be a non-negative integer")

        exp_inv = data.get("expected_invariants")
        if exp_inv is not None:
            if not isinstance(exp_inv, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in exp_inv.items()
            ):
                raise ExpectationValidationError("expected_invariants must be a dict[str, str]")

        return cls(
            schema_version=EXPECTATION_SCHEMA_VERSION,
            scenario_id=sid,
            strategy=strat,
            expected_effects=data.get("expected_effects"),
            expected_attempts=data.get("expected_attempts"),
            expected_outcome=data.get("expected_outcome"),
            expected_invariants=dict(exp_inv) if exp_inv is not None else None,
            expected_witness_count=data.get("expected_witness_count"),
        )


def load_expectation_file(path: Any) -> Expectation:
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(MAX_JSON_BYTES + 1)
        if len(raw_bytes) > MAX_JSON_BYTES:
            raise ExpectationValidationError(f"Expectation file exceeds {MAX_JSON_BYTES} bytes")
        parsed = parse_canonical_json(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, CanonicalJsonError) as exc:
        raise ExpectationValidationError(f"Cannot load expectation file {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ExpectationValidationError("Expectation root must be a JSON object")
    return Expectation.from_dict(parsed)


@dataclass(frozen=True)
class VerificationResult:
    scenario_id: str
    strategy: str
    matched: bool
    mismatches: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "strategy": self.strategy,
            "matched": self.matched,
            "mismatches": list(self.mismatches),
        }


def verify_expectation(result: RunResult, exp: Expectation) -> VerificationResult:
    """Independently verify a RunResult against a declarative Expectation."""
    mismatches: list[str] = []
    if exp.expected_effects is not None and len(result.committed_effects) != exp.expected_effects:
        mismatches.append(
            f"expected_effects={exp.expected_effects}, observed={len(result.committed_effects)}"
        )
    if exp.expected_attempts is not None and len(result.attempts) != exp.expected_attempts:
        mismatches.append(
            f"expected_attempts={exp.expected_attempts}, observed={len(result.attempts)}"
        )
    if exp.expected_outcome is not None and result.final_worker_outcome.value != exp.expected_outcome:
        mismatches.append(
            f"expected_outcome={exp.expected_outcome!r}, observed={result.final_worker_outcome.value!r}"
        )
    if exp.expected_witness_count is not None and len(result.witnesses) != exp.expected_witness_count:
        mismatches.append(
            f"expected_witness_count={exp.expected_witness_count}, observed={len(result.witnesses)}"
        )
    if exp.expected_invariants is not None:
        inv_map = {i.invariant_id: i.status.value for i in result.invariants}
        for inv_id, exp_status in exp.expected_invariants.items():
            obs_status = inv_map.get(inv_id)
            if obs_status != exp_status:
                mismatches.append(
                    f"invariant {inv_id}: expected={exp_status!r}, observed={obs_status!r}"
                )

    return VerificationResult(
        scenario_id=result.scenario_id,
        strategy=result.strategy.value,
        matched=len(mismatches) == 0,
        mismatches=tuple(mismatches),
    )


BUILTIN_EXPECTATIONS: tuple[dict[str, Any], ...] = (
    {
        "schema_version": "1.0",
        "scenario_id": "lost-ack",
        "strategy": "S1",
        "expected_effects": 2,
        "expected_invariants": {"at_most_once_side_effect": "violated"},
        "expected_witness_count": 1,
    },
    {
        "schema_version": "1.0",
        "scenario_id": "lost-ack",
        "strategy": "S4",
        "expected_effects": 1,
        "expected_invariants": {"at_most_once_side_effect": "satisfied"},
        "expected_witness_count": 0,
    },
    {
        "schema_version": "1.0",
        "scenario_id": "gov-single-use-lost-ack",
        "strategy": "S1",
        "expected_effects": 1,
        "expected_outcome": "acked_rejected",
        "expected_invariants": {"result_access_authorization": "satisfied"},
    },
    {
        "schema_version": "1.0",
        "scenario_id": "gov-single-use-lost-ack",
        "strategy": "S4",
        "expected_effects": 1,
        "expected_outcome": "acked_success",
        "expected_invariants": {"result_access_authorization": "satisfied"},
    },
)


def run_builtin_expectation_suite(scenario_id: str | None = None) -> list[VerificationResult]:
    """Run all built-in expectations (optionally filtered by scenario_id)."""
    results: list[VerificationResult] = []
    for raw in BUILTIN_EXPECTATIONS:
        exp = Expectation.from_dict(raw)
        if scenario_id is not None and exp.scenario_id != scenario_id:
            continue
        sc = get_builtin_scenario(exp.scenario_id)
        run_res = run_simulation(sc, exp.strategy)
        results.append(verify_expectation(run_res, exp))
    return results
