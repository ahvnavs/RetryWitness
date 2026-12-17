"""Command-line interface for RetryWitness."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from retrywitness import __version__
from retrywitness.domain import Scenario, Strategy
from retrywitness.engine import run_simulation
from retrywitness.scenarios import (
    ScenarioValidationError,
    UnsupportedContractError,
    get_builtin_scenario,
    list_builtin_scenarios,
    load_scenario_file,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="retrywitness",
        description=(
            "RetryWitness: Trust the action. Test the failure. "
            "Offline-first reliability verification toolkit."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")

    # list
    p_list = subparsers.add_parser("list", help="List built-in scenarios.")
    p_list.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # run
    p_run = subparsers.add_parser("run", help="Run a scenario with a reliability strategy.")
    p_run.add_argument("scenario", help="Built-in scenario ID or path to a scenario JSON file.")
    p_run.add_argument(
        "--strategy",
        required=True,
        choices=("S1", "S4"),
        help="Reliability strategy to simulate (S1=Blind retry, S4=Atomic dedup).",
    )
    p_run.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    p_run.add_argument("--out", type=Path, default=None, help="Write JSON report to FILE.")
    p_run.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing --out file.",
    )

    # compare
    p_cmp = subparsers.add_parser("compare", help="Compare S1 and S4 on a scenario.")
    p_cmp.add_argument("scenario", help="Built-in scenario ID or path to a scenario JSON file.")
    p_cmp.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    return parser


def _resolve_scenario(target: str) -> Scenario:
    path = Path(target)
    if target.endswith(".json") or path.is_file():
        return load_scenario_file(path)
    return get_builtin_scenario(target)


def _cmd_list(fmt: str) -> int:
    scenarios = list_builtin_scenarios()
    if fmt == "json":
        payload = [
            {
                "scenario_id": s.scenario_id,
                "title": s.title,
                "max_attempts": s.retry.max_attempts,
                "retry_on_unknown": s.retry.retry_on_unknown,
                "lost_ack_attempts": list(s.failure.lost_ack_attempts),
            }
            for s in scenarios
        ]
        print(json.dumps(payload, indent=2))
    else:
        for s in scenarios:
            print(f"{s.scenario_id:22s} {s.title}")
    return 0


def _cmd_run(target: str, strategy_str: str, fmt: str, out: Path | None, overwrite: bool) -> int:
    scenario = _resolve_scenario(target)
    strategy = Strategy(strategy_str)
    result = run_simulation(scenario, strategy)
    report_dict = result.to_dict()

    if out is not None:
        if out.exists() and not overwrite:
            print(f"Error: output file already exists: {out} (use --overwrite)", file=sys.stderr)
            return 2
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report_dict, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write output file {out}: {exc}", file=sys.stderr)
            return 4

    if fmt == "json":
        print(json.dumps(report_dict, indent=2))
    else:
        inv = result.invariants[0]
        print(f"Scenario:   {result.scenario_id} ({result.scenario_digest[:19]}...)")
        print(f"Strategy:   {result.strategy.value}")
        print(f"Attempts:   {len(result.attempts)}")
        print(f"Effects:    {len(result.committed_effects)}")
        print(f"Outcome:    {result.final_worker_outcome.value}")
        print(f"Invariant:  {inv.invariant_id} -> {inv.status.value.upper()}")
        if result.witnesses:
            print(f"Witness ID: {result.witnesses[0].witness_id}")
    return 0


def _cmd_compare(target: str, fmt: str) -> int:
    scenario = _resolve_scenario(target)
    r_s1 = run_simulation(scenario, Strategy.S1)
    r_s4 = run_simulation(scenario, Strategy.S4)

    if fmt == "json":
        payload = {
            "scenario_id": scenario.scenario_id,
            "results": [r_s1.to_dict(), r_s4.to_dict()],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"Scenario: {scenario.scenario_id} — {scenario.title}")
        print(f"{'Strategy':<10} {'Attempts':<10} {'Effects':<10} {'Invariant':<12} {'Witness'}")
        for r in (r_s1, r_s4):
            inv = r.invariants[0].status.value
            wit = r.witnesses[0].witness_id[:19] + "..." if r.witnesses else "-"
            print(f"{r.strategy.value:<10} {len(r.attempts):<10} {len(r.committed_effects):<10} {inv:<12} {wit}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the RetryWitness CLI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    try:
        if args.command == "list":
            return _cmd_list(args.format)
        if args.command == "run":
            return _cmd_run(args.scenario, args.strategy, args.format, args.out, args.overwrite)
        if args.command == "compare":
            return _cmd_compare(args.scenario, args.format)
    except UnsupportedContractError as exc:
        print(f"Unsupported contract: {exc}", file=sys.stderr)
        return 3
    except ScenarioValidationError as exc:
        print(f"Invalid scenario: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - defensive fallback
        print(f"Internal error: {exc}", file=sys.stderr)
        return 4

    return 2
