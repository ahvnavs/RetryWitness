# RetryWitness v0.1.0 Launch Kit

- **Repository:** https://github.com/ahvnavs/RetryWitness
- **Live Playground:** https://ahvnavs.github.io/RetryWitness/

## Short Description
RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and authorization violations through deterministic failure injection, real local SQLite subprocess crash experiments, and reproducible reliability witnesses.

## LinkedIn Launch Post
Introducing **RetryWitness v0.1.0** — an open-source, offline-first reliability verification toolkit for AI agents and distributed workflows.

When a worker commits an external side effect and crashes or loses the acknowledgement, retrying blindly can duplicate the action. RetryWitness lets you test `S1–S4` deduplication strategies, `P0–P2` authorization policies, and real SQLite subprocess crash windows—and export portable canonical JSON witnesses that reproduce deterministically in Python or directly in your browser via Web Workers.

Try the live playground (no installation required): https://ahvnavs.github.io/RetryWitness/
Source & CLI: https://github.com/ahvnavs/RetryWitness

## 60-Second Demo Script
1. Open https://ahvnavs.github.io/RetryWitness/
2. Run `lost-ack` with `S1` (Blind retry) → observe `2` committed effects and `at_most_once_side_effect` violated.
3. Click **Compare S1–S4** → observe `S4` (Atomic receiver dedup) committing `1` effect.
4. Download the witness JSON and run `python3 -m retrywitness replay witness.json` locally.

## Resume-Ready Bullet
Built **RetryWitness** (`v0.1.0`), a zero-dependency Python 3.11+ and browser-native Web Worker reliability verification toolkit with 122-case cross-runtime differential conformance, 11 reliability/governance invariant evaluators, and a real SQLite WAL subprocess crash laboratory.
