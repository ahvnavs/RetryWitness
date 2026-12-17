# Contributing to RetryWitness

Thank you for your interest in contributing to RetryWitness.

## Local Setup

RetryWitness targets Python 3.11+ with a standard-library-only runtime core. From a fresh clone:

```bash
python3 -m retrywitness --help
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q retrywitness tests
git diff --check
```

## Making Changes

1. Read [AGENTS.md](AGENTS.md), [docs/architecture/contracts.md](docs/architecture/contracts.md), and [docs/architecture/decisions.md](docs/architecture/decisions.md).
2. Keep changes focused on the current milestone; avoid unrelated refactoring.
3. Add `unittest` regression tests for any bug fixes or new behavior.
4. Update documentation and [CHANGELOG.md](CHANGELOG.md) when behavior changes.
5. Do not add external runtime dependencies without prior discussion.

## Pull Requests

- Ensure all tests and `compileall` pass locally.
- Clearly describe the problem, the change, and how it was verified.
