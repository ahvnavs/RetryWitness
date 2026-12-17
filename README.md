# RetryWitness

**Trust the action. Test the failure.**

RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and approval violations through deterministic failure injection, reproducible local experiments, and machine-readable **reliability witnesses**.

## The Problem

In distributed workflows and AI agent tool calls, a worker can commit an external side effect and then crash, time out, or lose the acknowledgement before recording completion. Retrying blindly can duplicate the side effect. Approval expiration, revocation, concurrency, and payload changes introduce additional failure modes.

## Current Status

**Pre-alpha (`0.1.0.dev0`) — Four-Strategy Simulation Engine.**
The repository provides the deterministic discrete-event simulation engine comparing all four reliability strategies (`S1` Blind Retry, `S2` Worker-Local Receipt, `S3` Non-Atomic Receiver Dedup, `S4` Atomic Receiver-Side Dedup), strict canonical JSON hashing, `at_most_once_side_effect` invariant evaluation, self-contained `ReliabilityWitness` generation, and CLI commands (`list`, `run`, `compare`). Approval policies, the real SQLite crash laboratory, and the browser playground are planned for upcoming milestones (see [docs/development/roadmap.md](docs/development/roadmap.md)).

## Quickstart

Requires Python 3.11+ (standard library only; no installation required from a fresh clone):

```bash
python3 -m retrywitness list
python3 -m retrywitness run lost-ack --strategy S1
python3 -m retrywitness run lost-ack --strategy S4
python3 -m retrywitness compare lost-ack
python3 -m retrywitness run lost-ack --strategy S1 --format json --out report.json
```

Note: Running `python3 -m retrywitness` directly works from the repository root. Installing the package into an environment (`pip install -e .`) is optional for future packaging.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q retrywitness tests
```

## Architecture

- `retrywitness/` — Core Python package (stdlib-only).
- `tests/` — `unittest` suite.
- `docs/architecture/` — System overview, engineering contracts, and architecture decision records (ADRs).
- `docs/development/` — Implementation roadmap and testing strategy.

## Known Limitations

- The reliability simulation engine, SQLite crash laboratory, and browser playground are not yet implemented in this foundation milestone.
- RetryWitness is a verification and demonstration toolkit, not a production workflow orchestrator or cryptographic authentication system.

## Contributing & Licensing

- See [CONTRIBUTING.md](CONTRIBUTING.md) for local development and pull-request guidelines.
- See [SECURITY.md](SECURITY.md) for security scope and reporting guidance.
- **License:** MIT License is proposed, pending final owner confirmation and copyright-holder attribution.
