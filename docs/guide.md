# RetryWitness User & Developer Guide

## Getting Started

RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It requires Python 3.11+ (standard library only) and runs directly from a fresh clone:

```bash
python3 -m retrywitness --help
python3 -m retrywitness doctor
python3 -m retrywitness verify
```

## Reliability & Governance Model

- **Strategies (`S1`–`S4`):** `S1` (blind retry), `S2` (worker-local receipt), `S3` (non-atomic receiver dedup), `S4` (atomic receiver dedup). No strategy claims universal exactly-once execution.
- **Policies (`P0`–`P2`):** `P0` (`no_approval_required`), `P1` (`scoped_approval`), `P2` (`single_use_approval`).
- **Invariants (`11` total):** `6` reliability invariants + `5` governance invariants (`G1`–`G5`).

## Real SQLite Crash Laboratory

The `lab` subcommand runs real `subprocess.Popen` worker and receiver processes against isolated SQLite WAL/FULL databases:

```bash
python3 -m retrywitness lab list
python3 -m retrywitness lab verify
python3 -m retrywitness lab compare s3-vs-s4
```

## Browser Playground & Cross-Runtime Conformance

The `web/` directory contains a dependency-free JavaScript simulation runtime (`web/runtime/`), Web Worker (`web/workers/simulation.worker.js`), and static website (`web/index.html`) compatible with GitHub Pages `/RetryWitness/` subpaths.

```bash
python3 scripts/verify_cross_runtime.py
```
