"""SQLite persistence helpers and schema for the RetryWitness crash laboratory."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


def open_db(path: Path, *, init_wal: bool = False) -> sqlite3.Connection:
    """Open a SQLite connection with busy_timeout first, explicit transactions, and FULL sync."""
    conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000;")
    if init_wal:
        mode = "DELETE" if sys.platform == "win32" else "WAL"
        conn.execute(f"PRAGMA journal_mode={mode};")
    conn.execute("PRAGMA synchronous=FULL;")
    return conn


def init_receiver_db(conn: sqlite3.Connection) -> None:
    """Initialize receiver effects and deduplication tables."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS effects (
            effect_id TEXT PRIMARY KEY,
            namespace TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            payload_digest TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dedup_records (
            namespace TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            payload_digest TEXT NOT NULL,
            effect_id TEXT NOT NULL,
            PRIMARY KEY (namespace, operation_id)
        );
        """
    )


def init_worker_db(conn: sqlite3.Connection) -> None:
    """Initialize worker-local durable completion receipts table."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS receipts (
            namespace TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            payload_digest TEXT NOT NULL,
            effect_id TEXT NOT NULL,
            PRIMARY KEY (namespace, operation_id)
        );
        """
    )
