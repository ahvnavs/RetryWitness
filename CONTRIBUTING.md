# Contributing to RetryWitness

Thank you for your interest in RetryWitness.

## Engineering Principles

- Keep the Python runtime core standard-library-only (Python 3.11+).
- Keep the browser runtime (`web/`) dependency-free.
- Never claim universal exactly-once execution guarantees.
- Distinguish deterministic simulations from real SQLite subprocess crash experiments.

## Verification Before Opening a Pull Request

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q retrywitness tests
python3 scripts/verify_cross_runtime.py
git diff --check
```
