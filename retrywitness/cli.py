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
from retrywitness.expectations import (
    ExpectationValidationError,
    load_expectation_file,
    run_builtin_expectation_suite,
    verify_expectation,
)
from retrywitness.lab.runner import (
    LabExecutionError,
    get_lab_experiment,
    list_lab_experiments,
    run_lab_expectation_suite,
    run_lab_experiment,
)
from retrywitness.scenarios import (
    ScenarioValidationError,
    UnsupportedContractError,
    get_builtin_scenario,
    list_builtin_scenarios,
    load_scenario_file,
)
from retrywitness.witness_io import (
    UnsupportedWitnessError,
    WitnessIntegrityError,
    load_witness_file,
    replay_witness,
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
        choices=("S1", "S2", "S3", "S4"),
        help="Reliability strategy to simulate (S1=Blind, S2=Worker receipt, S3=Non-atomic dedup, S4=Atomic dedup).",
    )
    p_run.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    p_run.add_argument("--out", type=Path, default=None, help="Write JSON report to FILE.")
    p_run.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing --out file.",
    )

    # compare
    p_cmp = subparsers.add_parser("compare", help="Compare reliability strategies on a scenario.")
    p_cmp.add_argument("scenario", help="Built-in scenario ID or path to a scenario JSON file.")
    p_cmp.add_argument(
        "--strategies",
        default="S1,S2,S3,S4",
        help="Comma-separated strategies to compare (default: S1,S2,S3,S4).",
    )
    p_cmp.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # verify
    p_ver = subparsers.add_parser("verify", help="Verify built-in expectation suite or an expectation JSON file.")
    p_ver.add_argument("target", nargs="?", default=None, help="Optional expectation JSON file (omit for built-in suite).")
    p_ver.add_argument("--scenario", default=None, help="Filter built-in suite by scenario ID.")
    p_ver.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # inspect
    p_ins = subparsers.add_parser("inspect", help="Validate and inspect a witness JSON file.")
    p_ins.add_argument("witness", type=Path, help="Path to witness JSON file.")
    p_ins.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # replay
    p_rep = subparsers.add_parser("replay", help="Replay a witness JSON file from its embedded scenario.")
    p_rep.add_argument("witness", type=Path, help="Path to witness JSON file.")
    p_rep.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # lab
    p_lab = subparsers.add_parser("lab", help="Run real local SQLite subprocess crash experiments.")
    lab_sub = p_lab.add_subparsers(dest="lab_command")

    p_lab_list = lab_sub.add_parser("list", help="List built-in SQLite crash experiments.")
    p_lab_list.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    p_lab_run = lab_sub.add_parser("run", help="Run a built-in SQLite crash experiment.")
    p_lab_run.add_argument("experiment", help="Built-in lab experiment ID.")
    p_lab_run.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    p_lab_run.add_argument("--out", type=Path, default=None, help="Write JSON lab report to FILE.")
    p_lab_run.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing --out file.")

    p_lab_cmp = lab_sub.add_parser("compare", help="Compare S3 vs S4 under a real receiver crash.")
    p_lab_cmp.add_argument("family", choices=("s3-vs-s4",), help="Comparison family.")
    p_lab_cmp.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    p_lab_ver = lab_sub.add_parser("verify", help="Verify built-in SQLite crash-lab expectation suite.")
    p_lab_ver.add_argument("--experiment", default=None, help="Filter by lab experiment ID.")
    p_lab_ver.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

    # doctor
    p_doc = subparsers.add_parser("doctor", help="Report local runtime and capability diagnostics.")
    p_doc.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")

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
        if out.exists() and out.is_dir():
            print(f"Error: output path is a directory: {out}", file=sys.stderr)
            return 2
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


def _cmd_compare(target: str, strategies_str: str, fmt: str) -> int:
    scenario = _resolve_scenario(target)
    selected: list[Strategy] = []
    for item in strategies_str.split(","):
        token = item.strip()
        if not token:
            continue
        try:
            selected.append(Strategy(token))
        except ValueError as exc:
            raise ScenarioValidationError(f"Unsupported strategy in --strategies: {token!r}") from exc
    if not selected:
        raise ScenarioValidationError("At least one strategy must be specified")

    results = [run_simulation(scenario, s) for s in selected]

    if fmt == "json":
        payload = {
            "scenario_id": scenario.scenario_id,
            "results": [r.to_dict() for r in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"Scenario: {scenario.scenario_id} — {scenario.title}")
        print(f"{'Strategy':<10} {'Attempts':<10} {'Effects':<10} {'Invariant':<12} {'Witness'}")
        for r in results:
            inv = r.invariants[0].status.value
            wit = r.witnesses[0].witness_id[:19] + "..." if r.witnesses else "-"
            print(f"{r.strategy.value:<10} {len(r.attempts):<10} {len(r.committed_effects):<10} {inv:<12} {wit}")
    return 0


def _cmd_verify(target: str | None, scenario_filter: str | None, fmt: str) -> int:
    if target is not None:
        exp = load_expectation_file(Path(target))
        sc = _resolve_scenario(exp.scenario_id)
        res = run_simulation(sc, exp.strategy)
        results = [verify_expectation(res, exp)]
    else:
        results = run_builtin_expectation_suite(scenario_filter)

    all_matched = all(r.matched for r in results)
    if fmt == "json":
        print(json.dumps({"matched": all_matched, "results": [r.to_dict() for r in results]}, indent=2))
    else:
        for r in results:
            status = "MATCH" if r.matched else "MISMATCH"
            print(f"[{status}] {r.scenario_id} ({r.strategy})")
            for m in r.mismatches:
                print(f"  - {m}")
    return 0 if all_matched else 1


def _cmd_inspect(witness_path: Path, fmt: str) -> int:
    data = load_witness_file(witness_path)
    if fmt == "json":
        print(json.dumps(data, indent=2))
    else:
        sc = data["scenario"]
        inv = data["violated_invariant"]
        print(f"Witness ID:  {data['witness_id']}")
        print(f"Scenario:    {sc['scenario_id']} ({data['scenario_digest'][:19]}...)")
        print(f"Strategy:    {data['strategy']}")
        print(f"Invariant:   {inv['invariant_id']} -> {inv['status'].upper()}")
        print(f"Effects:     {len(data['committed_effects'])}")
        print(f"Reproduce:   {data['reproduction']['command']}")
    return 0


def _cmd_replay(witness_path: Path, fmt: str) -> int:
    data = load_witness_file(witness_path)
    rep = replay_witness(data)
    if fmt == "json":
        print(json.dumps(rep.to_dict(), indent=2))
    else:
        status = "REPRODUCED" if rep.reproduced else "MISMATCH"
        print(f"Replay:      {status}")
        print(f"Original:    {rep.original_witness_id}")
        print(f"Reproduced:  {rep.reproduced_witness_id}")
        for m in rep.mismatches:
            print(f"  - {m}")
    return 0 if rep.reproduced else 1


def _cmd_lab(args: argparse.Namespace) -> int:
    if args.lab_command == "list":
        exps = list_lab_experiments()
        if args.format == "json":
            print(json.dumps([{"experiment_id": e.experiment_id, "strategy": e.strategy, "title": e.title} for e in exps], indent=2))
        else:
            for e in exps:
                print(f"{e.experiment_id:26s} [{e.strategy}] {e.title}")
        return 0
    if args.lab_command == "run":
        try:
            exp = get_lab_experiment(args.experiment)
        except ValueError as exc:
            raise ScenarioValidationError(str(exc)) from exc
        res = run_lab_experiment(exp)
        if args.out is not None:
            if args.out.exists() and args.out.is_dir():
                print(f"Error: output path is a directory: {args.out}", file=sys.stderr)
                return 2
            if args.out.exists() and not args.overwrite:
                print(f"Error: output file already exists: {args.out} (use --overwrite)", file=sys.stderr)
                return 2
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        if args.format == "json":
            print(json.dumps(res, indent=2))
        else:
            fs = res["final_state"]
            print(f"Lab Experiment: {res['experiment_id']} ({res['strategy']})")
            print(f"Durable State:  effects={fs['effects']}, dedup_records={fs['dedup_records']}, worker_receipts={fs['worker_receipts']}")
            print(f"Invariant:      at_most_once_side_effect -> {res['invariants']['at_most_once_side_effect'].upper()}")
        return 0
    if args.lab_command == "compare":
        r_s3 = run_lab_experiment(get_lab_experiment("s3-crash-before-dedup"))
        r_s4 = run_lab_experiment(get_lab_experiment("s4-crash-after-commit"))
        if args.format == "json":
            print(json.dumps({"family": "s3-vs-s4", "results": [r_s3, r_s4]}, indent=2))
        else:
            print("SQLite Crash Lab Comparison: S3 vs S4 (Receiver Crash After Effect)")
            print(f"{'Strategy':<10} {'Effects':<10} {'Dedup':<10} {'Invariant'}")
            for r in (r_s3, r_s4):
                fs = r["final_state"]
                print(f"{r['strategy']:<10} {fs['effects']:<10} {fs['dedup_records']:<10} {r['invariants']['at_most_once_side_effect']}")
        return 0
    if args.lab_command == "verify":
        if args.experiment is not None:
            try:
                get_lab_experiment(args.experiment)
            except ValueError as exc:
                raise ScenarioValidationError(str(exc)) from exc
        results = run_lab_expectation_suite(args.experiment)
        all_matched = all(r["matched"] for r in results)
        if args.format == "json":
            print(json.dumps({"matched": all_matched, "results": results}, indent=2))
        else:
            for r in results:
                status = "MATCH" if r["matched"] else "MISMATCH"
                print(f"[{status}] {r['experiment_id']} ({r['strategy']})")
                for m in r["mismatches"]:
                    print(f"  - {m}")
        return 0 if all_matched else 1
    print("Usage: retrywitness lab {list,run,compare,verify}", file=sys.stderr)
    return 2


def _cmd_doctor(fmt: str) -> int:
    import importlib.util
    import platform
    import sqlite3

    from retrywitness.lab.runner import LAB_SCHEMA_VERSION, LAB_SEMANTICS_VERSION
    from retrywitness.verify import ENGINE_SEMANTICS_VERSION, REPORT_SCHEMA_VERSION, WITNESS_SCHEMA_VERSION

    info = {
        "package_version": __version__,
        "python_version": platform.python_version(),
        "python_compatible": sys.version_info >= (3, 11),
        "sqlite_version": sqlite3.sqlite_version,
        "os": platform.system(),
        "architecture": platform.machine(),
        "simulation_semantics_version": ENGINE_SEMANTICS_VERSION,
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "witness_schema_version": WITNESS_SCHEMA_VERSION,
        "lab_schema_version": LAB_SCHEMA_VERSION,
        "lab_semantics_version": LAB_SEMANTICS_VERSION,
        "optional_tooling": {
            "pip": importlib.util.find_spec("pip") is not None,
            "setuptools": importlib.util.find_spec("setuptools") is not None,
        },
    }
    if fmt == "json":
        print(json.dumps(info, indent=2))
    else:
        print(f"RetryWitness: {info['package_version']}")
        print(f"Python:       {info['python_version']} (compatible={info['python_compatible']})")
        print(f"SQLite:       {info['sqlite_version']}")
        print(f"Platform:     {info['os']} ({info['architecture']})")
        print(f"Simulation:   semantics={info['simulation_semantics_version']}, witness={info['witness_schema_version']}")
        print(f"SQLite Lab:   semantics={info['lab_semantics_version']}, schema={info['lab_schema_version']}")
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
            return _cmd_compare(args.scenario, args.strategies, args.format)
        if args.command == "verify":
            return _cmd_verify(args.target, args.scenario, args.format)
        if args.command == "inspect":
            return _cmd_inspect(args.witness, args.format)
        if args.command == "replay":
            return _cmd_replay(args.witness, args.format)
        if args.command == "lab":
            return _cmd_lab(args)
        if args.command == "doctor":
            return _cmd_doctor(args.format)
    except (UnsupportedContractError, UnsupportedWitnessError) as exc:
        print(f"Unsupported contract: {exc}", file=sys.stderr)
        return 3
    except (ScenarioValidationError, ExpectationValidationError, WitnessIntegrityError) as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2
    except LabExecutionError as exc:
        print(f"Lab execution error: {exc}", file=sys.stderr)
        return 4
    except Exception as exc:  # pragma: no cover - defensive fallback
        print(f"Internal error: {exc}", file=sys.stderr)
        return 4

    return 2
