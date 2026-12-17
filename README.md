# RetryWitness

**Trust the action. Test the failure.**

RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and approval violations through deterministic failure injection, reproducible local experiments, and machine-readable **reliability witnesses**.

## The Problem

In distributed workflows and AI agent tool calls, a worker can commit an external side effect and then crash, time out, or lose the acknowledgement before recording completion. Retrying blindly can duplicate the side effect. Approval expiration, revocation, concurrency, and payload changes introduce additional failure modes.

## Current Status

**Pre-alpha (`0.1.0.dev0`) — Four-Strategy Engine & Operation-Bound Authorization.**
The repository provides the deterministic discrete-event simulation engine comparing all four reliability strategies (`S1`–`S4`), three orthogonal authorization policy modes (`P0` `no_approval_required`, `P1` `scoped_approval`, `P2` `single_use_approval`), synthetic policy fault injection (`validation_only`, `missing_binding_validation`), 11 independent invariant evaluators (`6` reliability + `5` governance `G1`–`G5`), self-contained `ReliabilityWitness` generation, and CLI commands (`list`, `run`, `compare`). The real SQLite crash laboratory and browser playground are planned for upcoming milestones (see [docs/development/roadmap.md](docs/development/roadmap.md)).

## Quickstart

Requires Python 3.11+ (standard library only; no installation required from a fresh clone):

```bash
python3 -m retrywitness list
python3 -m retrywitness run lost-ack --strategy S1
python3 -m retrywitness run lost-ack --strategy S4
python3 -m retrywitness compare lost-ack
python3 -m retrywitness compare gov-single-use-lost-ack
python3 -m retrywitness doctor
python3 -m retrywitness verify
python3 -m retrywitness lab list
python3 -m retrywitness lab verify
python3 -m retrywitness lab compare s3-vs-s4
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
