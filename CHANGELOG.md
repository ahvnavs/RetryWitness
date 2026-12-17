# Changelog

All notable changes to RetryWitness will be documented in this file.

## [Unreleased]

### Added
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
