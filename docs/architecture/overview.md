# RetryWitness Architecture Overview

> **Status:** Foundation Milestone (`0.1.0.dev0`). Only the bootstrap CLI and test harness are currently implemented; the simulation engine, SQLite crash lab, and browser playground are planned.

## Product Definition
RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and approval violations through deterministic failure injection, reproducible local experiments, and machine-readable **reliability witnesses**.

## Target Users
- AI agent and tool-calling workflow developers.
- Backend and distributed-systems engineers designing idempotency and retry policies.
- Reliability, security, and platform engineers verifying failure behavior in CI.

## Logical Architecture (Modular Monolith)

```text
CLI / Lab / Playground (Adapters)
        │
        ▼
Engine / Verify / Scenarios (Application Core)
        │
        ▼
Domain Model (Pure Types, State Machines, Invariants)
```

- **Domain Model:** Pure Python types, state machines, canonical JSON hashing, and invariant definitions. No I/O.
- **Scenarios:** Versioned JSON scenario loader, schema validator, and resource-limit enforcement.
- **Engine:** Deterministic discrete-event simulator and failure scheduler.
- **Verify:** Invariant evaluator and self-contained `ReliabilityWitness` generator.
- **Lab:** Real local `sqlite3` + subprocess crash-experiment runner.
- **CLI:** `argparse` entrypoint (`python -m retrywitness`).
- **Playground:** Planned static browser UI for interactive exploration.

## Simulation vs. Real Laboratory
- **Simulation (`Engine`):** Deterministic logical-clock model for exploring schedules, concurrency, and invariants.
- **Real Laboratory (`Lab`):** Real OS subprocess termination (`Popen.kill()`) and durable `sqlite3` transactions. Demonstrates local single-node ACID behavior—not OS power loss, hardware faults, or distributed network partitions.

## Non-Goals & Known Limitations
- Never claims universal "exactly-once execution."
- Not a production workflow orchestrator, queue, or cryptographic auth system.
- Zero mandatory paid APIs, cloud services, external databases, or LLM services.
