"""Explicit generator and non-mutating checker for browser-neutral simulation conformance fixtures."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from retrywitness.domain import FailureRule, OperationRequest, Strategy
from retrywitness.engine import run_simulation
from retrywitness.policy import Approval, PolicyConfig, PolicyFaultMode, PolicyMode
from retrywitness.scenarios import get_builtin_scenario

FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "simulation_conformance_fixtures.json"


def _make_approval(sc: Any, *, single_use: bool = False, payload_digest: str | None = None) -> Approval:
    req = sc.request
    return Approval(
        approval_id="apr-conf-1",
        issuer="issuer-ops",
        actor=req.actor,
        namespace=req.identity.namespace,
        operation_id=req.identity.operation_id,
        action=req.action,
        target=req.target,
        payload_digest=payload_digest or req.payload_digest,
        valid_from_tick=0,
        expires_at_tick=100,
        single_use=single_use,
    )


def build_conformance_corpus() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    sc_lost = get_builtin_scenario("lost-ack")
    sc_ok = get_builtin_scenario("normal-success")

    def add_case(
        fixture_id: str,
        description: str,
        sc: Any,
        strategy: Strategy,
        *,
        policy_config: PolicyConfig | None = None,
        approvals: list[Approval] | None = None,
        revocations: list[tuple[str, int]] | None = None,
        failure_rules: list[FailureRule] | None = None,
        timeout_ticks: int = 4,
        concurrent_workers: bool = False,
    ) -> None:
        dispatches: list[tuple[str, int, OperationRequest]] | None = None
        if concurrent_workers:
            dispatches = [("w1", 1, sc.request), ("w2", 1, sc.request)]
        r = run_simulation(
            sc,
            strategy,
            worker_dispatches=dispatches,
            failure_rules=failure_rules,
            timeout_ticks=timeout_ticks,
            policy_config=policy_config,
            approvals=approvals,
            revocations=revocations,
        )
        cases.append(
            {
                "fixture_id": fixture_id,
                "description": description,
                "scenario_id": sc.scenario_id,
                "strategy": strategy.value,
                "concurrent_workers": concurrent_workers,
                "timeout_ticks": timeout_ticks,
                "scenario": {
                    **sc.to_dict(),
                    "policy": (
                        {
                            **policy_config.to_dict(),
                            **({"approvals": [a.to_dict() for a in approvals]} if approvals else {}),
                            **({"revocations": [{"approval_id": aid, "tick": tk} for aid, tk in revocations]} if revocations else {}),
                        }
                        if policy_config is not None
                        else sc.policy
                    ),
                    "failure": {
                        **sc.failure.to_dict(),
                        **({"failure_rules": [fr.to_dict() for fr in failure_rules]} if failure_rules else {}),
                    },
                },
                "expected_scenario_digest": r.scenario_digest,
                "expected_effects": len(r.committed_effects),
                "expected_attempts": len(r.attempts),
                "expected_outcome": r.final_worker_outcome.value,
                "expected_invariants": {i.invariant_id: i.status.value for i in r.invariants},
                "expected_witness_ids": [w.witness_id for w in r.witnesses],
            }
        )

    # 1-12: Full 4x3 Strategy x Policy matrix on lost-ack
    for pm in (PolicyMode.P0, PolicyMode.P1, PolicyMode.P2):
        aprs = [] if pm == PolicyMode.P0 else [_make_approval(sc_lost, single_use=(pm == PolicyMode.P2))]
        cfg = PolicyConfig(mode=pm, result_access_actors=(sc_lost.request.actor,) if pm != PolicyMode.P0 else None)
        for st in (Strategy.S1, Strategy.S2, Strategy.S3, Strategy.S4):
            add_case(
                f"matrix-{st.value}-{pm.name}",
                f"lost-ack under {st.value} and {pm.value}",
                sc_lost,
                st,
                policy_config=cfg,
                approvals=aprs,
            )

    # 13: S3 crash-before-dedup
    add_case(
        "s3-crash-before-dedup",
        "S3 receiver crash after effect before dedup persistence",
        sc_lost,
        Strategy.S3,
        failure_rules=[FailureRule("receiver_crash_after_effect_before_dedup", attempt_number=1, restart_after_ticks=2)],
    )
    # 14-15: Concurrent S3 race vs S4 atomic dedup
    add_case("concurrent-s3-race", "Concurrent w1/w2 race under S3", sc_ok, Strategy.S3, concurrent_workers=True)
    add_case("concurrent-s4-dedup", "Concurrent w1/w2 atomic dedup under S4", sc_ok, Strategy.S4, concurrent_workers=True)
    # 16-17: Delayed ack before timeout vs after retry dispatch
    add_case(
        "delayed-ack-before-timeout",
        "Delayed ack arriving before timeout",
        sc_ok,
        Strategy.S1,
        failure_rules=[FailureRule("ack_delayed", attempt_number=1, delay_ticks=1)],
        timeout_ticks=5,
    )
    add_case(
        "delayed-ack-after-retry",
        "Delayed ack arriving after timeout/retry",
        sc_ok,
        Strategy.S4,
        failure_rules=[FailureRule("ack_delayed", attempt_number=1, delay_ticks=5)],
        timeout_ticks=4,
    )
    # 18-19: Intentional governance faults (validation_only & missing_binding_validation)
    add_case(
        "gov-fault-validation-only",
        "Validation-only fault commits unauthorized effect after revocation",
        sc_ok,
        Strategy.S4,
        policy_config=PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.VALIDATION_ONLY),
        approvals=[_make_approval(sc_ok)],
        revocations=[("apr-conf-1", 2)],
    )
    add_case(
        "gov-fault-missing-binding",
        "Missing-binding-validation fault commits effect with mismatched payload digest",
        sc_ok,
        Strategy.S4,
        policy_config=PolicyConfig(mode=PolicyMode.P1, fault_mode=PolicyFaultMode.MISSING_BINDING_VALIDATION),
        approvals=[_make_approval(sc_ok, payload_digest="sha256:" + "0" * 64)],
    )

    return {
        "fixture_schema_version": "1.0",
        "engine_semantics_version": "0.3.0",
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or check simulation conformance fixtures.")
    parser.add_argument("--check", action="store_true", help="Verify fixtures match without modifying disk.")
    args = parser.parse_args(argv)

    corpus = build_conformance_corpus()
    serialized = json.dumps(corpus, indent=2, ensure_ascii=False) + "\n"

    if args.check:
        if not FIXTURE_PATH.exists():
            print(f"Missing fixture file: {FIXTURE_PATH}", file=sys.stderr)
            return 1
        current = FIXTURE_PATH.read_text(encoding="utf-8")
        if current != serialized:
            print("Conformance fixtures are out of date.", file=sys.stderr)
            return 1
        print(f"Conformance fixtures OK ({len(corpus['cases'])} cases).")
        return 0

    FIXTURE_PATH.write_text(serialized, encoding="utf-8")
    print(f"Wrote {len(corpus['cases'])} conformance cases to {FIXTURE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
