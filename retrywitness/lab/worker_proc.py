"""Worker subprocess for the RetryWitness SQLite crash laboratory."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from retrywitness.lab.db import init_worker_db, open_db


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
    mode = args[1]  # "check" or "persist"
    barrier = args[2]

    raw_req = sys.stdin.readline()
    if not raw_req:
        return 2
    req = json.loads(raw_req)
    ns = req["namespace"]
    op_id = req["operation_id"]

    conn = open_db(db_path)
    try:
        init_worker_db(conn)
        if mode == "check":
            row = conn.execute(
                "SELECT effect_id FROM receipts WHERE namespace = ? AND operation_id = ?;",
                (ns, op_id),
            ).fetchone()
            sys.stdout.write(json.dumps({"receipt_hit": row is not None, "effect_id": row[0] if row else None}) + "\n")
            sys.stdout.flush()
            return 0

        if mode == "persist":
            _signal_barrier("worker_before_receipt", barrier)
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "INSERT OR IGNORE INTO receipts (namespace, operation_id, actor, action, target, payload_digest, effect_id) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (ns, op_id, req["actor"], req["action"], req["target"], req["payload_digest"], req["effect_id"]),
            )
            conn.execute("COMMIT;")
            _signal_barrier("worker_after_receipt", barrier)
            sys.stdout.write(json.dumps({"persisted": True}) + "\n")
            sys.stdout.flush()
            return 0

        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
