# RetryWitness Engineering Constitution

## Mission
RetryWitness is an offline-first reliability verification toolkit for AI agents, tool calls, and distributed workflows. It exposes duplicate side effects, ambiguous execution outcomes, and approval violations through deterministic failure injection, reproducible local experiments, and machine-readable witnesses.

## Architecture & Dependency Boundaries
- **Modular monolith:** Flat `retrywitness/` package layout runnable via `python -m retrywitness` from a fresh clone without installation or `PYTHONPATH` overrides.
- **Runtime:** Python 3.11+ target, standard-library-only runtime core. Never add runtime dependencies without explicit justification and owner approval.
- **No external services:** No mandatory paid APIs, cloud accounts, external databases, Docker, or LLM services.
- **Separation of concerns:** Keep domain logic pure and independent of storage, CLI, and presentation.

## Reliability & Security Rules
- **No universal exactly-once claims:** Never claim universal exactly-once execution.
- **Orthogonal dimensions:** Reliability strategies (`S1`–`S4`) and security/approval policies are independent dimensions.
- **State separation:** Keep receiver ground truth, worker-observed outcomes, attempt lifecycle, logical operation lifecycle, and approval lifecycle distinct. Workers must never read simulator ground truth.
- **Simulation vs. Reality:** Always distinguish deterministic simulations from real local SQLite/subprocess crash experiments.
- **No arbitrary code execution:** Never execute user-supplied Python, JavaScript, shell commands, or SQL.
- **No secrets:** Never commit credentials, tokens, or sensitive production data.

## Agent Rules
1. Read `docs/architecture/contracts.md` and `docs/architecture/decisions.md` before implementing changes.
2. Preserve existing behavior unless a change is explicitly authorized.
3. Avoid unrelated refactoring or silently changing public contracts.
4. Add meaningful regression tests (`unittest`) for defects and run relevant tests before reporting completion.
5. Report only tests actually executed and their exact results; never fabricate benchmarks or test evidence.
6. Never push, publish, or finalize licensing without explicit owner authorization.
7. Identify assumptions, unresolved risks, and keep unfinished functionality clearly marked.

## Definition of Done
- Code adheres to architecture contracts and passes `python -m unittest discover -s tests -v`.
- `python -m compileall -q retrywitness tests` and `git diff --check` pass cleanly.
- Documentation and `CHANGELOG.md` reflect any user-visible changes.
