# Changelog

All notable changes to RetryWitness will be documented in this file.

## [Unreleased]

### Added
- Live interactive browser playground (`web/index.html`, `web/styles.css`, `web/app.js`) executing the dependency-free JS simulation runtime in a Web Worker, with Playwright browser tests (`web/tests/playground.spec.mjs`) and CI `browser` job.
- Browser-native dependency-free ES module simulation runtime (`web/runtime/`) and Web Worker adapter (`web/workers/simulation.worker.js`), with Node.js `node:test` conformance suite (`web/tests/runtime.test.mjs`) and CI `js` job (`.github/workflows/ci.yml`).
- Environment diagnostic command (`retrywitness doctor [--format json]`) reporting runtime, SQLite, and schema versions without exposing secrets or paths.
- Browser-neutral simulation conformance fixtures (`tests/fixtures/simulation_conformance_fixtures.json`) and enhanced CI workflow (`.github/workflows/ci.yml`).
- Real local SQLite subprocess crash laboratory (`retrywitness/lab/`, `retrywitness lab list|run|compare`) with explicit IPC barriers, `S1`–`S4` crash/restart experiments, and concurrent writer tests.
- Declarative expectation contract and deterministic suite verification (`retrywitness/expectations.py`, `retrywitness verify`).
- Witness structural/digest validation, human-readable inspection, and self-contained replay (`retrywitness/witness_io.py`, `retrywitness inspect`, `retrywitness replay`).
- Operation-bound authorization and approval engine (`retrywitness/policy.py`) with `P0`–`P2` policy modes, approval lifecycle (`not_yet_valid`, `active`, `expired`, `revoked`, `consumed`), `APPROVAL_REVOKE` scheduler events, and synthetic policy fault modes (`validation_only`, `missing_binding_validation`).
- Five independent governance invariant evaluators (`G1`–`G5` in `retrywitness/verify.py`) and per-worker `bounded_retry` enforcement.
- Deterministic discrete-event scheduler (`retrywitness/scheduler.py`) with `(tick, priority, seq)` ordering and resource bounds.
- `S2` (worker-local durable completion receipt) and `S3` (non-atomic receiver-side deduplication) strategies, crash/restart generations, and delayed/lost acknowledgements.
- Four-strategy `compare` CLI support (`S1,S2,S3,S4`) and `--out` directory validation.
- Restricted portable canonical JSON parser, serializer, and SHA-256 digest (`retrywitness/canonical.py`).
- Core domain model (`retrywitness/domain.py`) with `(namespace, operation_id)` identity and immutable request binding.
- Scenario loader/validator and built-in fixtures (`lost-ack`, `normal-success`, `all-acks-lost`, `no-retry-on-unknown`).
- Deterministic sequential simulation engine (`retrywitness/engine.py`) implementing `S1` (Blind Retry) and `S4` (Atomic Receiver-Side Deduplication).
- `at_most_once_side_effect` invariant evaluator and self-contained `ReliabilityWitness` generator (`retrywitness/verify.py`).
- CLI subcommands `list`, `run`, and `compare` with `--format json` and `--out` support.
- Repository foundation, engineering constitution (`AGENTS.md`), architecture documentation, and development roadmap.
- Minimal bootstrap Python package (`retrywitness`) with `argparse` CLI (`--help`, `--version`) and `0.1.0.dev0` version.
- Automated `unittest` bootstrap tests for package import and CLI behavior.
- Cross-platform GitHub Actions CI workflow.
