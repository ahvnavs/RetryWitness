# RetryWitness Engineering Contracts

> **Status:** Binding design contracts for upcoming implementation milestones. Unless noted as *Implemented*, these contracts are **proposed/planned** and not yet active in code.

## 1. Operation Identity & Request Binding
- **Deduplication Identity:** `(namespace, operation_id)`.
- **Immutable Bound Attributes:** `actor`, `action`, `target`, `payload_digest`.
- `payload_digest` is **excluded** from the deduplication key. Reusing `(namespace, operation_id)` with different bound attributes must produce an explicit `IDENTITY_CONFLICT` under identity-aware strategies (`S3`/`S4`).
- Unsafe strategies (`S1`/`S2`) must not silently use a global identity registry.

## 2. Reliability Strategies (`S1`–`S4`)
- **S1:** Blind retry.
- **S2:** Worker-local durable completion receipt persisted after acknowledgement.
- **S3:** Non-atomic receiver-side deduplication (observable failure window between effect commitment and deduplication persistence).
- **S4:** Atomic receiver-side deduplication (effect and deduplication record commit within one transactional boundary).

## 3. Canonical JSON Subset
- **Allowed:** `null`, `boolean`, valid Unicode strings (preserved without automatic normalization), integers in JS safe-integer range `[-(2^53 - 1), 2^53 - 1]`, arrays, objects with unique string keys.
- **Rejected:** floats, `NaN`, `Infinity`, `-0.0`, duplicate object keys, invalid Unicode surrogates, integers outside safe-integer range.
- **Serialization:** UTF-8, Unicode code-point key ordering, no insignificant whitespace (`separators=(",", ":")`), deterministic escaping, SHA-256 digest formatted as `sha256:<hex>`.

## 4. State Separation
- Independent dimensions: `ReceiverCommitment`, `WorkerObservedOutcome`, `AttemptLifecycle`, `LogicalOperationLifecycle`, `ApprovalLifecycle`.
- Timeouts transition attempts to `unknown`, never automatically to `failed` or `succeeded`.
- Workers cannot read simulator ground truth. Historical observations are append-only.

## 5. Authorization & Approval Boundaries
- Strategy and security policy are independent dimensions.
- Single-operation approvals bind `(namespace, operation_id, actor, action, target, payload_digest)` plus validity/expiry.
- Distinguish `execute_new`, `read_existing`, and `retry_unknown` authorization.
- Expiry or revocation never undoes an already-committed effect.

## 6. Determinism & Witnesses
- Deterministic explicit event schedules and logical time (no real-time sleeps in simulation core).
- Witnesses must embed the complete normalized scenario, `scenario_digest`, strategy/policy config, failure schedule, `engine_semantics_version`, `package_version`, `schema_version`, violated invariant, expected/observed behavior, trace events, reproduction config, and limitations.

## 7. CLI Exit Codes
- `0`: Successful command execution or matched verification expectations *(Implemented for bootstrap CLI)*.
- `1`: Verification expectation failed *(Planned)*.
- `2`: Invalid input or usage *(Implemented for bootstrap CLI)*.
- `3`: Unsupported contract or inconclusive verification *(Planned)*.
- `4`: Internal execution error *(Planned)*.
