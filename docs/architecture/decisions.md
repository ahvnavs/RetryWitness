# Architecture Decision Records (ADRs)

## ADR-01: Python 3.11+ Stdlib-Only Core
- **Context:** Core must run offline with zero mandatory paid or external dependencies.
- **Decision:** Target Python 3.11+ using only the Python standard library for runtime core (`argparse`, `sqlite3`, `unittest`, `json`, `hashlib`).
- **Alternatives:** Third-party CLI/validation libraries (`click`, `pydantic`).
- **Rationale:** Zero-install execution from a fresh clone; verified on Python 3.14.4.
- **Trade-offs:** More boilerplate for validation; no external runtime deps to maintain.
- **Status:** Binding working decision.
- **Revisit if:** Optional extras are justified post-`v0.1.0`.

## ADR-02: Flat Package Layout (`retrywitness/`)
- **Context:** `python -m retrywitness` must work from a fresh clone without `PYTHONPATH` or `pip install`.
- **Decision:** Use flat `retrywitness/` at repository root; do not create a root `retrywitness.py` wrapper.
- **Alternatives:** `src/retrywitness/` layout.
- **Rationale:** `src/` requires installation or `PYTHONPATH=src` for `python -m retrywitness`.
- **Trade-offs:** Root directory contains `retrywitness/` alongside config files.
- **Status:** Binding working decision.

## ADR-03: Operation Identity & Canonical JSON
- **Context:** Cross-runtime hashing and identity conflict detection require unambiguous rules.
- **Decision:** Deduplication key is `(namespace, operation_id)`; bound attributes are `(actor, action, target, payload_digest)`. Canonical JSON rejects floats, `-0.0`, `NaN`/`Infinity`, unsafe JS ints, and duplicate keys.
- **Status:** Binding working decision.

## ADR-04: Independent Strategies & Security Policies
- **Context:** Reliability and authorization must not be conflated.
- **Decision:** `S1`–`S4` and approval/authz policies are orthogonal dimensions.
- **Status:** Binding working decision.

## ADR-05: Browser Playground Runtime
- **Context:** `v0.1.0` requires a live interactive browser playground on GitHub Pages.
- **Decision:** Deferred pending a dedicated browser runtime technical experiment (Milestone 8).
- **Status:** Deferred / Open.
