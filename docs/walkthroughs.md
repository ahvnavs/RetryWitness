# RetryWitness Educational Walkthroughs

Every walkthrough below uses verified RetryWitness CLI commands and can be reproduced offline from a fresh clone.

## Walkthrough A — The Lost Acknowledgement (`S1` vs `S4`)

A worker commits an external side effect, but the acknowledgement is lost before the worker records success.

```bash
python3 -m retrywitness compare lost-ack
```

- **S1 (Blind retry):** Retries on unknown outcome and commits `2` effects (`at_most_once_side_effect` violated).
- **S4 (Atomic receiver dedup):** Commits `1` effect and returns the cached result on retry (`at_most_once_side_effect` satisfied).

## Walkthrough B — The Deduplication Crash Window (`S3` vs `S4` in SQLite Lab)

Non-atomic receiver deduplication (`S3`) separates the side-effect commit from the deduplication record. A crash between those two steps leaves the effect durable without a deduplication key.

```bash
python3 -m retrywitness lab compare s3-vs-s4
```

- **S3:** `2` durable effects, `1` deduplication record (`at_most_once_side_effect` violated).
- **S4:** `1` durable effect, `1` deduplication record (`at_most_once_side_effect` satisfied).

## Walkthrough C — Authorization Is Not Idempotency (`P0`–`P2`)

Scoped approval (`P1`) and single-use approval (`P2`) govern *authorization*, whereas `S1`–`S4` govern *deduplication*. Even with `P2`, `S1` cannot safely retry without receiver deduplication.

```bash
python3 -m retrywitness compare gov-single-use-lost-ack
```

## Walkthrough D — Revocation During Execution & `validation_only` Fault

Commit-time authorization checks approval state immediately before committing the side effect. Injecting `validation_only` simulates a buggy enforcer that checks approval without consuming it.

```bash
python3 -m retrywitness run gov-single-use-lost-ack --strategy S1 --fault-mode validation_only
```

## Walkthrough E — Reproduce the Evidence

Export a witness from the CLI or browser playground, then inspect and replay it in a fresh process:

```bash
python3 -m retrywitness run lost-ack --strategy S1 --format json --out /tmp/witness.json
python3 -m retrywitness inspect /tmp/witness.json
python3 -m retrywitness replay /tmp/witness.json
```
