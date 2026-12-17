# RetryWitness Development Roadmap

1. **Repository foundation** *(Completed)* — Flat package, bootstrap CLI, `AGENTS.md`, architecture docs, `unittest` harness, CI.
   - *Acceptance:* `python3 -m retrywitness --help/--version`, `unittest`, and `compileall` pass.
2. **First working lost-acknowledgement vertical slice** *(Current)* — Domain model, `Engine`, `S1` vs `S4`, `at_most_once_side_effect`, basic `ReliabilityWitness`, `list`/`run`/`compare` CLI.
   - *Acceptance:* Deterministic `S1` violation (2 effects) and `S4` satisfaction (1 effect) demonstrated with tests.
3. **Complete reliability strategies and deterministic scheduling** — `S2`, `S3`, full state separation, priority/tie-breaking, late acks.
   - *Acceptance:* All 4 strategies pass conformance tests.
4. **Authorization and approval policies** — Scoped approvals, expiry, revocation, TOCTOU race modeling.
   - *Acceptance:* Policy invariants verified independently across `S1`–`S4`.
5. **Scenario validation and witness contracts** — Strict JSON schema, resource limits, self-contained witness export/replay.
   - *Acceptance:* Malformed/oversized inputs rejected with exit code `2`; witnesses replay deterministically.
6. **Real SQLite crash laboratory** — Subprocess + `sqlite3` crash-before/after-commit and two-store `S3` gap.
   - *Acceptance:* Real process crashes reproduce `S1`/`S2`/`S3` duplicates and `S4` deduplication.
7. **Developer CLI and verification** — `list`, `inspect`, `run`, `compare`, `lab`, `verify`, `witness`, `replay`, `compat`.
   - *Acceptance:* Exit codes `0`–`4` and `--expect-violation` verified.
8. **Browser runtime technical experiment** — Evaluate browser execution / runtime options for live playground.
   - *Acceptance:* Documented decision in `decisions.md`.
9. **Live interactive playground** — Interactive browser playground on GitHub Pages.
   - *Acceptance:* Live scenario execution, failure injection, and witness inspection offline.
10. **Product website and documentation** — Polished GitHub Pages site and user guides.
11. **Security, accessibility and performance verification** — Threat-model audit, WCAG checks, resource-limit tests.
12. **Packaging, CI/CD and GitHub Pages deployment** — Release automation and Pages workflow.
13. **v0.1.0 public release** — Tag, `LICENSE`, `CHANGELOG.md`, and public announcement.
