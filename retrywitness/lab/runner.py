"""Parent orchestrator and durable-state verifier for the SQLite crash laboratory."""

from __future__ import annotations

import json
import platform
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from retrywitness import __version__
from retrywitness.canonical import canonical_digest
from retrywitness.lab.db import init_receiver_db, init_worker_db, open_db

LAB_SCHEMA_VERSION = "1.0"
LAB_SEMANTICS_VERSION = "0.1.0"
DEFAULT_TIMEOUT_SEC = 5.0


class LabExecutionError(RuntimeError):
    """Raised when a laboratory subprocess fails unexpectedly or times out."""


@dataclass(frozen=True)
class LabExperiment:
    experiment_id: str
    title: str
    strategy: str
    crash_target: str  # "none" | "receiver" | "worker"
    barrier: str       # "none" | "after_commit_before_ack" | "s3_after_effect_before_dedup" | "s4_before_commit" | "worker_before_receipt" | "worker_after_receipt" | "s3_after_lookup"
    retry_after_crash: bool
    concurrent_writers: bool = False


BUILTIN_LAB_EXPERIMENTS: dict[str, LabExperiment] = {
    "normal-success": LabExperiment(
        "normal-success", "Normal execution without crash (S4)", "S4", "none", "none", False
    ),
    "s1-lost-ack": LabExperiment(
        "s1-lost-ack", "S1 blind retry after lost response", "S1", "receiver", "after_commit_before_ack", True
    ),
    "s2-crash-before-receipt": LabExperiment(
        "s2-crash-before-receipt", "S2 worker crash before receipt commit", "S2", "worker", "worker_before_receipt", True
    ),
    "s2-crash-after-receipt": LabExperiment(
        "s2-crash-after-receipt", "S2 worker crash after durable receipt commit", "S2", "worker", "worker_after_receipt", True
    ),
    "s3-crash-before-dedup": LabExperiment(
        "s3-crash-before-dedup", "S3 receiver crash after effect before dedup", "S3", "receiver", "s3_after_effect_before_dedup", True
    ),
    "s3-crash-after-dedup": LabExperiment(
        "s3-crash-after-dedup", "S3 receiver crash after both commits", "S3", "receiver", "after_commit_before_ack", True
    ),
    "s4-crash-before-commit": LabExperiment(
        "s4-crash-before-commit", "S4 receiver crash before atomic commit (rollback)", "S4", "receiver", "s4_before_commit", True
    ),
    "s4-crash-after-commit": LabExperiment(
        "s4-crash-after-commit", "S4 receiver crash after atomic commit before ack", "S4", "receiver", "after_commit_before_ack", True
    ),
    "s3-concurrent-race": LabExperiment(
        "s3-concurrent-race", "S3 controlled concurrent duplicate-check race", "S3", "none", "s3_after_lookup", False, concurrent_writers=True
    ),
    "s4-concurrent-dedup": LabExperiment(
        "s4-concurrent-dedup", "S4 concurrent writers serialized by SQLite", "S4", "none", "none", False, concurrent_writers=True
    ),
}


def list_lab_experiments() -> list[LabExperiment]:
    return [BUILTIN_LAB_EXPERIMENTS[k] for k in sorted(BUILTIN_LAB_EXPERIMENTS)]


def get_lab_experiment(exp_id: str) -> LabExperiment:
    if exp_id not in BUILTIN_LAB_EXPERIMENTS:
        raise ValueError(f"Unknown lab experiment: {exp_id!r}")
    return BUILTIN_LAB_EXPERIMENTS[exp_id]


def _spawn_proc(module: str, db_path: Path, arg2: str, barrier: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", module, str(db_path), arg2, barrier],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _reap(proc: subprocess.Popen[str]) -> int | None:
    rc: int | None = None
    try:
        if proc.poll() is None:
            proc.kill()
        rc = proc.wait(timeout=DEFAULT_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        rc = None
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
    return rc


def _read_line_bounded(proc: subprocess.Popen[str], timeout: float = DEFAULT_TIMEOUT_SEC) -> str:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    if not line:
        rc = proc.wait(timeout=timeout)
        err = proc.stderr.read() if proc.stderr else ""
        raise LabExecutionError(f"Subprocess exited unexpectedly (rc={rc}): {err.strip()}")
    return line.strip()


def _inspect_dbs(recv_db: Path, work_db: Path) -> dict[str, int]:
    eff_cnt = 0
    dedup_cnt = 0
    rec_cnt = 0
    if recv_db.exists():
        c = open_db(recv_db)
        try:
            eff_cnt = c.execute("SELECT COUNT(*) FROM effects;").fetchone()[0]
            dedup_cnt = c.execute("SELECT COUNT(*) FROM dedup_records;").fetchone()[0]
        except sqlite3.OperationalError:
            pass
        finally:
            c.close()
    if work_db.exists():
        c = open_db(work_db)
        try:
            rec_cnt = c.execute("SELECT COUNT(*) FROM receipts;").fetchone()[0]
        except sqlite3.OperationalError:
            pass
        finally:
            c.close()
    return {"effects": eff_cnt, "dedup_records": dedup_cnt, "worker_receipts": rec_cnt}


def run_lab_experiment(
    exp: LabExperiment,
    *,
    payload: dict[str, Any] | None = None,
    namespace: str = "orders",
    operation_id: str = "op-lab-101",
    actor: str = "agent-fulfillment",
    action: str = "create_replacement_order",
    target: str = "warehouse-east",
) -> dict[str, Any]:
    """Execute a real SQLite subprocess crash experiment in an isolated temp workspace."""
    op_payload = payload or {"order_id": "ord-lab-1", "sku": "WIDGET-42", "quantity": 1}
    req = {
        "namespace": namespace,
        "operation_id": operation_id,
        "actor": actor,
        "action": action,
        "target": target,
        "payload_digest": canonical_digest(op_payload),
    }

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        recv_db = tmp_path / "receiver.db"
        work_db = tmp_path / "worker.db"
        # Initialize schemas and WAL mode in parent before spawning concurrent subprocesses
        c_recv = open_db(recv_db, init_wal=True)
        try:
            init_receiver_db(c_recv)
        finally:
            c_recv.close()
        c_work = open_db(work_db, init_wal=True)
        try:
            init_worker_db(c_work)
        finally:
            c_work.close()

        crash_evidence: list[dict[str, Any]] = []
        mid_state: dict[str, int] | None = None

        if exp.concurrent_writers:
            p1 = _spawn_proc("retrywitness.lab.receiver_proc", recv_db, exp.strategy, exp.barrier)
            p2 = _spawn_proc("retrywitness.lab.receiver_proc", recv_db, exp.strategy, exp.barrier)
            try:
                assert p1.stdin and p2.stdin
                p1.stdin.write(json.dumps(req) + "\n")
                p1.stdin.flush()
                p2.stdin.write(json.dumps(req) + "\n")
                p2.stdin.flush()
                if exp.barrier == "s3_after_lookup":
                    l1 = _read_line_bounded(p1)
                    l2 = _read_line_bounded(p2)
                    assert l1 == f"BARRIER:{exp.barrier}" and l2 == f"BARRIER:{exp.barrier}"
                    p1.stdin.write("GO\n")
                    p1.stdin.flush()
                    p2.stdin.write("GO\n")
                    p2.stdin.flush()
                _read_line_bounded(p1)
                _read_line_bounded(p2)
            finally:
                _reap(p1)
                _reap(p2)
        else:
            # Attempt 1
            p_recv = _spawn_proc(
                "retrywitness.lab.receiver_proc",
                recv_db,
                exp.strategy,
                exp.barrier if exp.crash_target == "receiver" else "none",
            )
            resp1: dict[str, Any] | None = None
            try:
                assert p_recv.stdin
                p_recv.stdin.write(json.dumps(req) + "\n")
                p_recv.stdin.flush()
                line = _read_line_bounded(p_recv)
                if line.startswith("BARRIER:"):
                    p_recv.kill()
                    rc = p_recv.wait(timeout=DEFAULT_TIMEOUT_SEC)
                    crash_evidence.append(
                        {"role": "receiver", "barrier": exp.barrier, "exit_code": rc, "terminated": True}
                    )
                else:
                    resp1 = json.loads(line)
            finally:
                _reap(p_recv)

            # If worker crash experiment, run worker persist
            if exp.crash_target == "worker" and resp1 is not None:
                p_work = _spawn_proc("retrywitness.lab.worker_proc", work_db, "persist", exp.barrier)
                try:
                    assert p_work.stdin
                    p_work.stdin.write(json.dumps({**req, "effect_id": resp1["effect_id"]}) + "\n")
                    p_work.stdin.flush()
                    wline = _read_line_bounded(p_work)
                    if wline.startswith("BARRIER:"):
                        p_work.kill()
                        rc = p_work.wait(timeout=DEFAULT_TIMEOUT_SEC)
                        crash_evidence.append(
                            {"role": "worker", "barrier": exp.barrier, "exit_code": rc, "terminated": True}
                        )
                finally:
                    _reap(p_work)

            mid_state = _inspect_dbs(recv_db, work_db)

            # Restart & Retry
            if exp.retry_after_crash:
                skip_recv = False
                if exp.strategy == "S2":
                    p_chk = _spawn_proc("retrywitness.lab.worker_proc", work_db, "check", "none")
                    try:
                        assert p_chk.stdin
                        p_chk.stdin.write(json.dumps(req) + "\n")
                        p_chk.stdin.flush()
                        chk = json.loads(_read_line_bounded(p_chk))
                        skip_recv = bool(chk["receipt_hit"])
                    finally:
                        _reap(p_chk)

                if not skip_recv:
                    p_recv2 = _spawn_proc("retrywitness.lab.receiver_proc", recv_db, exp.strategy, "none")
                    try:
                        assert p_recv2.stdin
                        p_recv2.stdin.write(json.dumps(req) + "\n")
                        p_recv2.stdin.flush()
                        _read_line_bounded(p_recv2)
                    finally:
                        _reap(p_recv2)

        final_state = _inspect_dbs(recv_db, work_db)

    at_most_once_status = "satisfied" if final_state["effects"] <= 1 else "violated"
    return {
        "lab_schema_version": LAB_SCHEMA_VERSION,
        "lab_semantics_version": LAB_SEMANTICS_VERSION,
        "package_version": __version__,
        "execution_kind": "sqlite_lab",
        "experiment_id": exp.experiment_id,
        "strategy": exp.strategy,
        "crash_evidence": crash_evidence,
        "mid_state": mid_state,
        "final_state": final_state,
        "invariants": {"at_most_once_side_effect": at_most_once_status},
        "environment": {
            "python_version": platform.python_version(),
            "sqlite_version": sqlite3.sqlite_version,
            "os": platform.system(),
        },
        "limitations": [
            "Local single-node SQLite process termination; not a power-loss or distributed network-partition test.",
            "Transactional deduplication does not automatically extend to external third-party APIs.",
        ],
    }


@dataclass(frozen=True)
class LabExpectation:
    experiment_id: str
    expected_effects: int | None = None
    expected_dedup_records: int | None = None
    expected_worker_receipts: int | None = None
    expected_at_most_once: str | None = None

    def __post_init__(self) -> None:
        for name, val in (
            ("expected_effects", self.expected_effects),
            ("expected_dedup_records", self.expected_dedup_records),
            ("expected_worker_receipts", self.expected_worker_receipts),
        ):
            if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val < 0):
                raise ValueError(f"{name} must be a non-negative integer, got {val!r}")
        if self.expected_at_most_once is not None and self.expected_at_most_once not in ("satisfied", "violated"):
            raise ValueError(f"expected_at_most_once must be 'satisfied' or 'violated', got {self.expected_at_most_once!r}")
        if all(
            x is None
            for x in (
                self.expected_effects,
                self.expected_dedup_records,
                self.expected_worker_receipts,
                self.expected_at_most_once,
            )
        ):
            raise ValueError("LabExpectation must specify at least one assertion")


BUILTIN_LAB_EXPECTATIONS: tuple[LabExpectation, ...] = (
    LabExpectation("normal-success", expected_effects=1, expected_dedup_records=1, expected_at_most_once="satisfied"),
    LabExpectation("s1-lost-ack", expected_effects=2, expected_dedup_records=0, expected_at_most_once="violated"),
    LabExpectation("s2-crash-before-receipt", expected_effects=2, expected_worker_receipts=0, expected_at_most_once="violated"),
    LabExpectation("s2-crash-after-receipt", expected_effects=1, expected_worker_receipts=1, expected_at_most_once="satisfied"),
    LabExpectation("s3-crash-before-dedup", expected_effects=2, expected_dedup_records=1, expected_at_most_once="violated"),
    LabExpectation("s3-crash-after-dedup", expected_effects=1, expected_dedup_records=1, expected_at_most_once="satisfied"),
    LabExpectation("s4-crash-before-commit", expected_effects=1, expected_dedup_records=1, expected_at_most_once="satisfied"),
    LabExpectation("s4-crash-after-commit", expected_effects=1, expected_dedup_records=1, expected_at_most_once="satisfied"),
    LabExpectation("s3-concurrent-race", expected_effects=2, expected_dedup_records=1, expected_at_most_once="violated"),
    LabExpectation("s4-concurrent-dedup", expected_effects=1, expected_dedup_records=1, expected_at_most_once="satisfied"),
)


def verify_lab_expectation(result: dict[str, Any], exp: LabExpectation) -> dict[str, Any]:
    fs = result["final_state"]
    inv = result["invariants"]["at_most_once_side_effect"]
    mismatches: list[str] = []
    if exp.expected_effects is not None and fs["effects"] != exp.expected_effects:
        mismatches.append(f"effects: expected={exp.expected_effects}, observed={fs['effects']}")
    if exp.expected_dedup_records is not None and fs["dedup_records"] != exp.expected_dedup_records:
        mismatches.append(f"dedup_records: expected={exp.expected_dedup_records}, observed={fs['dedup_records']}")
    if exp.expected_worker_receipts is not None and fs["worker_receipts"] != exp.expected_worker_receipts:
        mismatches.append(f"worker_receipts: expected={exp.expected_worker_receipts}, observed={fs['worker_receipts']}")
    if exp.expected_at_most_once is not None and inv != exp.expected_at_most_once:
        mismatches.append(f"at_most_once_side_effect: expected={exp.expected_at_most_once!r}, observed={inv!r}")
    return {
        "experiment_id": exp.experiment_id,
        "strategy": result["strategy"],
        "matched": len(mismatches) == 0,
        "mismatches": mismatches,
    }


def run_lab_expectation_suite(experiment_id: str | None = None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for exp in BUILTIN_LAB_EXPECTATIONS:
        if experiment_id is not None and exp.experiment_id != experiment_id:
            continue
        res = run_lab_experiment(get_lab_experiment(exp.experiment_id))
        results.append(verify_lab_expectation(res, exp))
    return results
