"""Witness loading, structural/digest validation, inspection, and replay."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from retrywitness.canonical import MAX_JSON_BYTES, CanonicalJsonError, canonical_digest, parse_canonical_json
from retrywitness.domain import Strategy
from retrywitness.engine import run_simulation
from retrywitness.scenarios import ScenarioValidationError, UnsupportedContractError, validate_scenario_dict
from retrywitness.verify import ENGINE_SEMANTICS_VERSION, KNOWN_INVARIANT_IDS, WITNESS_SCHEMA_VERSION

_REQUIRED_WITNESS_KEYS = {
    "schema_version",
    "engine_semantics_version",
    "package_version",
    "witness_id",
    "mode",
    "scenario",
    "scenario_digest",
    "strategy",
    "policy",
    "failure",
    "violated_invariant",
    "expected_behavior",
    "observed_behavior",
    "committed_effects",
    "trace",
    "reproduction",
    "assumptions_and_limitations",
}


class WitnessIntegrityError(ValueError):
    """Raised when a witness file is malformed or fails digest integrity (exit code 2)."""


class UnsupportedWitnessError(ValueError):
    """Raised when a witness declares an unsupported schema or engine semantics version (exit code 3)."""


def validate_witness_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Validate witness structure, versions, scenario_digest, and witness_id."""
    if not isinstance(data, dict):
        raise WitnessIntegrityError("Witness root must be a JSON object")
    missing = _REQUIRED_WITNESS_KEYS - set(data.keys())
    if missing:
        raise WitnessIntegrityError(f"Witness missing required fields: {sorted(missing)}")

    if data["schema_version"] != WITNESS_SCHEMA_VERSION:
        raise UnsupportedWitnessError(
            f"Unsupported witness schema_version: {data['schema_version']!r} (expected {WITNESS_SCHEMA_VERSION!r})"
        )
    if data["engine_semantics_version"] != ENGINE_SEMANTICS_VERSION:
        raise UnsupportedWitnessError(
            f"Unsupported engine_semantics_version: {data['engine_semantics_version']!r} (expected {ENGINE_SEMANTICS_VERSION!r})"
        )

    try:
        Strategy(data["strategy"])
    except ValueError as exc:
        raise WitnessIntegrityError(f"Invalid witness strategy: {data['strategy']!r}") from exc

    viol_inv = data["violated_invariant"]
    if not isinstance(viol_inv, dict):
        raise WitnessIntegrityError("violated_invariant must be an object")
    inv_id = viol_inv.get("invariant_id")
    if not isinstance(inv_id, str) or inv_id not in KNOWN_INVARIANT_IDS:
        raise WitnessIntegrityError(f"Unknown or invalid violated_invariant.invariant_id: {inv_id!r}")
    if viol_inv.get("status") != "violated":
        raise WitnessIntegrityError(
            f"Violation witness must have violated_invariant.status == 'violated', got {viol_inv.get('status')!r}"
        )

    try:
        sc = validate_scenario_dict(data["scenario"])
    except (ScenarioValidationError, UnsupportedContractError) as exc:
        raise WitnessIntegrityError(f"Invalid embedded scenario: {exc}") from exc

    expected_sc_digest = canonical_digest(sc.to_dict())
    if data["scenario_digest"] != expected_sc_digest:
        raise WitnessIntegrityError(
            f"scenario_digest mismatch: expected {expected_sc_digest}, got {data['scenario_digest']}"
        )

    body_without_id = {k: v for k, v in data.items() if k != "witness_id"}
    expected_wid = canonical_digest(body_without_id)
    if data["witness_id"] != expected_wid:
        raise WitnessIntegrityError(
            f"witness_id digest mismatch: expected {expected_wid}, got {data['witness_id']}"
        )
    return data


def load_witness_file(path: Path) -> dict[str, Any]:
    """Load and validate a witness JSON file using a bounded read."""
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(MAX_JSON_BYTES + 1)
        if len(raw_bytes) > MAX_JSON_BYTES:
            raise WitnessIntegrityError(f"Witness file {path} exceeds {MAX_JSON_BYTES} bytes")
        parsed = parse_canonical_json(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, CanonicalJsonError) as exc:
        raise WitnessIntegrityError(f"Cannot load witness file {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise WitnessIntegrityError("Witness root must be a JSON object")
    return validate_witness_dict(parsed)


@dataclass(frozen=True)
class ReplayResult:
    reproduced: bool
    original_witness_id: str
    reproduced_witness_id: str | None
    original_effect_count: int
    reproduced_effect_count: int
    mismatches: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "reproduced": self.reproduced,
            "original_witness_id": self.original_witness_id,
            "reproduced_witness_id": self.reproduced_witness_id,
            "original_effect_count": self.original_effect_count,
            "reproduced_effect_count": self.reproduced_effect_count,
            "mismatches": list(self.mismatches),
        }


def replay_witness(data: dict[str, Any]) -> ReplayResult:
    """Replay a validated witness solely from its embedded scenario and strategy."""
    sc = validate_scenario_dict(data["scenario"])
    strat = Strategy(data["strategy"])
    res = run_simulation(sc, strat)

    orig_wid = data["witness_id"]
    orig_eff = len(data["committed_effects"])
    repro_eff = len(res.committed_effects)
    target_inv_id = data["violated_invariant"]["invariant_id"]

    matching_w = next(
        (w for w in res.witnesses if w.violated_invariant["invariant_id"] == target_inv_id),
        None,
    )
    mismatches: list[str] = []
    if repro_eff != orig_eff:
        mismatches.append(f"effect_count: expected={orig_eff}, reproduced={repro_eff}")
    if matching_w is None:
        mismatches.append(f"violated_invariant {target_inv_id!r} was not reproduced")
    elif matching_w.witness_id != orig_wid:
        mismatches.append(f"witness_id: expected={orig_wid}, reproduced={matching_w.witness_id}")

    return ReplayResult(
        reproduced=len(mismatches) == 0,
        original_witness_id=orig_wid,
        reproduced_witness_id=matching_w.witness_id if matching_w else None,
        original_effect_count=orig_eff,
        reproduced_effect_count=repro_eff,
        mismatches=tuple(mismatches),
    )
