"""Receiver subprocess for the RetryWitness SQLite crash laboratory."""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from pathlib import Path

from retrywitness.lab.db import init_receiver_db, open_db


def _signal_barrier(name: str, active_barrier: str) -> None:
    if active_barrier == name:
        sys.stdout.write(f"BARRIER:{name}\n")
        sys.stdout.flush()
        line = sys.stdin.readline()
        if not line:
            raise SystemExit(1)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 3:
        return 2
    db_path = Path(args[0])
    strategy = args[1]
    barrier = args[2]

    raw_req = sys.stdin.readline()
    if not raw_req:
        return 2
    req = json.loads(raw_req)
    ns = req["namespace"]
    op_id = req["operation_id"]
    actor = req["actor"]
    action = req["action"]
    target = req["target"]
    digest = req["payload_digest"]

    conn = open_db(db_path)
    try:
        init_receiver_db(conn)

        if strategy in ("S1", "S2"):
            eff_id = f"eff-{uuid.uuid4().hex[:12]}"
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "INSERT INTO effects (effect_id, namespace, operation_id, actor, action, target, payload_digest) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (eff_id, ns, op_id, actor, action, target, digest),
            )
            conn.execute("COMMIT;")
            _signal_barrier("after_commit_before_ack", barrier)
            sys.stdout.write(json.dumps({"accepted": True, "effect_id": eff_id, "deduplicated": False}) + "\n")
            sys.stdout.flush()
            return 0

        if strategy == "S3":
            row = conn.execute(
                "SELECT actor, action, target, payload_digest, effect_id FROM dedup_records WHERE namespace = ? AND operation_id = ?;",
                (ns, op_id),
            ).fetchone()
            if row is not None:
                if (row[0], row[1], row[2], row[3]) != (actor, action, target, digest):
                    sys.stdout.write(json.dumps({"accepted": False, "rejection_code": "IDENTITY_CONFLICT"}) + "\n")
                    sys.stdout.flush()
                    return 0
                sys.stdout.write(json.dumps({"accepted": True, "effect_id": row[4], "deduplicated": True}) + "\n")
                sys.stdout.flush()
                return 0

            _signal_barrier("s3_after_lookup", barrier)

            eff_id = f"eff-{uuid.uuid4().hex[:12]}"
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "INSERT INTO effects (effect_id, namespace, operation_id, actor, action, target, payload_digest) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (eff_id, ns, op_id, actor, action, target, digest),
            )
            conn.execute("COMMIT;")

            _signal_barrier("s3_after_effect_before_dedup", barrier)

            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "INSERT INTO dedup_records (namespace, operation_id, actor, action, target, payload_digest, effect_id) VALUES (?, ?, ?, ?, ?, ?, ?);",
                    (ns, op_id, actor, action, target, digest, eff_id),
                )
                conn.execute("COMMIT;")
            except sqlite3.IntegrityError:
                conn.execute("ROLLBACK;")

            _signal_barrier("after_commit_before_ack", barrier)
            sys.stdout.write(json.dumps({"accepted": True, "effect_id": eff_id, "deduplicated": False}) + "\n")
            sys.stdout.flush()
            return 0

        if strategy == "S4":
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT actor, action, target, payload_digest, effect_id FROM dedup_records WHERE namespace = ? AND operation_id = ?;",
                (ns, op_id),
            ).fetchone()
            if row is not None:
                conn.execute("COMMIT;")
                if (row[0], row[1], row[2], row[3]) != (actor, action, target, digest):
                    sys.stdout.write(json.dumps({"accepted": False, "rejection_code": "IDENTITY_CONFLICT"}) + "\n")
                    sys.stdout.flush()
                    return 0
                sys.stdout.write(json.dumps({"accepted": True, "effect_id": row[4], "deduplicated": True}) + "\n")
                sys.stdout.flush()
                return 0

            eff_id = f"eff-{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO effects (effect_id, namespace, operation_id, actor, action, target, payload_digest) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (eff_id, ns, op_id, actor, action, target, digest),
            )
            conn.execute(
                "INSERT INTO dedup_records (namespace, operation_id, actor, action, target, payload_digest, effect_id) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (ns, op_id, actor, action, target, digest, eff_id),
            )
            _signal_barrier("s4_before_commit", barrier)
            conn.execute("COMMIT;")
            _signal_barrier("after_commit_before_ack", barrier)
            sys.stdout.write(json.dumps({"accepted": True, "effect_id": eff_id, "deduplicated": False}) + "\n")
            sys.stdout.flush()
            return 0

        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
