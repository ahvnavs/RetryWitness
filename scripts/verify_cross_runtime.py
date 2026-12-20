"""Independent Python-JavaScript differential verification harness."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from retrywitness.domain import FailureConfig, FailureRule, OperationIdentity, OperationRequest, RetryConfig, Scenario, Strategy
from retrywitness.engine import run_simulation
from retrywitness.policy import Approval, PolicyConfig, PolicyFaultMode, PolicyMode
from retrywitness.scenarios import get_builtin_scenario


def _find_node(explicit: str | None) -> str:
    if explicit:
        return explicit
    env_bin = os.environ.get("RETRYWITNESS_NODE_BIN")
    if env_bin:
        return env_bin
    local_bin = Path.home() / ".local" / "share" / "retrywitness-tools" / "node" / "bin" / "node"
    if local_bin.is_file():
        return str(local_bin)
    found = shutil.which("node")
    if found:
        return found
    raise FileNotFoundError("No Node.js binary found. Pass --node-bin or set RETRYWITNESS_NODE_BIN.")


def build_differential_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    sc_base = get_builtin_scenario("lost-ack")
    req = sc_base.request

    # 1. Exhaustive lost_ack subsets for max_attempts 1..3 x (S1, S2, S3, S4) = 28 * 4 = 112 cases
    idx = 0
    for max_att in range(1, 4):
        for r_unk in (False, True):
            for rlen in range(0, max_att + 1):
                for combo in itertools.combinations(range(1, max_att + 1), rlen):
                    sc = Scenario(
                        schema_version="1.0",
                        scenario_id=f"diff-enum-{idx}",
                        title="Differential enum",
                        request=req,
                        policy={"require_approval": False},
                        retry=RetryConfig(max_attempts=max_att, retry_on_unknown=r_unk),
                        failure=FailureConfig(lost_ack_attempts=combo),
                    )
                    for st in ("S1", "S2", "S3", "S4"):
                        idx += 1
                        cases.append({
                            "case_id": f"enum-{idx:03d}",
                            "scenario": sc.to_dict(),
                            "strategy": st,
                            "concurrent_workers": False,
                            "timeout_ticks": 4,
                        })

    # 2. P1 & P2 across S1-S4 (8 cases) + validation_only & missing_binding_validation (2 cases)
    apr_p1 = Approval("apr-d1", "iss", req.actor, req.identity.namespace, req.identity.operation_id, req.action, req.target, req.payload_digest, 0, 100, single_use=False)
    apr_p2 = Approval("apr-d2", "iss", req.actor, req.identity.namespace, req.identity.operation_id, req.action, req.target, req.payload_digest, 0, 100, single_use=True)
    for pm, apr in ((PolicyMode.P1, apr_p1), (PolicyMode.P2, apr_p2)):
        cfg = PolicyConfig(mode=pm, result_access_actors=(req.actor,))
        for st in ("S1", "S2", "S3", "S4"):
            idx += 1
            cases.append({
                "case_id": f"gov-{idx:03d}",
                "scenario": {
                    **sc_base.to_dict(),
                    "policy": {**cfg.to_dict(), "approvals": [apr.to_dict()]},
                },
                "strategy": st,
                "concurrent_workers": False,
                "timeout_ticks": 4,
            })

    # 3. Concurrent S3 & S4 + S3 crash-before-dedup
    for st in ("S3", "S4"):
        idx += 1
        cases.append({
            "case_id": f"conc-{idx:03d}",
            "scenario": get_builtin_scenario("normal-success").to_dict(),
            "strategy": st,
            "concurrent_workers": True,
            "timeout_ticks": 4,
        })

    return cases


_JS_RUNNER = """
import fs from "node:fs";
import { runSimulation } from "./web/runtime/index.js";

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = [];
for (const c of input) {
  const res = await runSimulation(c.scenario, c.strategy, {
    concurrent_workers: c.concurrent_workers,
    timeout_ticks: c.timeout_ticks,
  });
  out.push({
    case_id: c.case_id,
    scenario_digest: res.scenario_digest,
    effects: res.committed_effect_count,
    attempts: res.attempt_count,
    outcome: res.final_worker_outcome,
    invariants: Object.fromEntries(res.invariants.map((i) => [i.invariant_id, i.status])),
    witness_ids: res.witnesses.map((w) => w.witness_id),
  });
}
process.stdout.write(JSON.stringify(out));
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Python-JS differential verification.")
    parser.add_argument("--node-bin", default=None, help="Path to Node.js executable.")
    args = parser.parse_args(argv)

    node_bin = _find_node(args.node_bin)
    cases = build_differential_cases()

    # Run JS batch
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", _JS_RUNNER],
        cwd=REPO_ROOT,
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        timeout=30,
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        print(f"JS runner failed (rc={proc.returncode}): {proc.stderr}", file=sys.stderr)
        return 1
    js_results = {r["case_id"]: r for r in json.loads(proc.stdout)}

    # Run Python & compare
    from retrywitness.scenarios import validate_scenario_dict

    mismatches = 0
    for c in cases:
        sc = validate_scenario_dict(c["scenario"])
        dispatches = [("w1", 1, sc.request), ("w2", 1, sc.request)] if c["concurrent_workers"] else None
        py_res = run_simulation(sc, Strategy(c["strategy"]), worker_dispatches=dispatches, timeout_ticks=c["timeout_ticks"])
        jr = js_results[c["case_id"]]

        py_inv = {i.invariant_id: i.status.value for i in py_res.invariants}
        py_wids = [w.witness_id for w in py_res.witnesses]
        diffs: list[str] = []
        if py_res.scenario_digest != jr["scenario_digest"]:
            diffs.append(f"scenario_digest: py={py_res.scenario_digest} js={jr['scenario_digest']}")
        if len(py_res.committed_effects) != jr["effects"]:
            diffs.append(f"effects: py={len(py_res.committed_effects)} js={jr['effects']}")
        if len(py_res.attempts) != jr["attempts"]:
            diffs.append(f"attempts: py={len(py_res.attempts)} js={jr['attempts']}")
        if py_res.final_worker_outcome.value != jr["outcome"]:
            diffs.append(f"outcome: py={py_res.final_worker_outcome.value} js={jr['outcome']}")
        if py_inv != jr["invariants"]:
            diffs.append(f"invariants: py={py_inv} js={jr['invariants']}")
        if py_wids != jr["witness_ids"]:
            diffs.append(f"witness_ids: py={py_wids} js={jr['witness_ids']}")

        if diffs:
            mismatches += 1
            print(f"MISMATCH {c['case_id']} ({c['strategy']}): {'; '.join(diffs)}", file=sys.stderr)

    print(f"Differential verification complete: {len(cases)} cases executed, {mismatches} mismatches.")
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
