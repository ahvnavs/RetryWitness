# RetryWitness

**Trust the action. Test the failure.**

RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and approval violations through deterministic failure injection, reproducible local experiments, and machine-readable **reliability witnesses**.

## The Problem

In distributed workflows and AI agent tool calls, a worker can commit an external side effect and then crash, time out, or lose the acknowledgement before recording completion. Retrying blindly can duplicate the side effect. Approval expiration, revocation, concurrency, and payload changes introduce additional failure modes.

## Current Status

**Release `0.1.0` — Simulation Engine, Governance Policies, SQLite Crash Lab, and Live Browser Playground.**
- **Live Playground:** [https://ahvnavs.github.io/RetryWitness/](https://ahvnavs.github.io/RetryWitness/)
- **License:** [MIT License](LICENSE)
The repository provides:
- Deterministic discrete-event simulation engine (`S1`–`S4` reliability strategies × `P0`–`P2` authorization policies, `11` independent invariants, synthetic policy faults `validation_only` and `missing_binding_validation`, and self-contained `ReliabilityWitness` artifacts).
- Real local SQLite subprocess crash laboratory (`retrywitness lab list|run|compare|verify`).
- Dependency-free browser-native JavaScript simulation runtime (`web/runtime/`), Web Worker (`web/workers/simulation.worker.js`), and static product website + live playground (`web/index.html`, GitHub Pages deployment pending).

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
