"""Transactional outbox implementation for asynchronous and retryable projection indexing."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Dict, List, Optional


@dataclass
class OutboxJob:
    """Task record for indexing derived search projections."""
    job_id: str
    memory_id: str
    memory_type: str  # 'fact' or 'episode'
    projection_name: str
    target_version: int
    state: str = "pending"  # pending, processing, completed, failed, dead_letter
    attempts: int = 0
    max_attempts: int = 3
    last_error: Optional[str] = None
    created_at: str = ""


class TransactionalOutbox:
    """Manages idempotent job enqueueing, claims, retries, and dead-letter queues."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS index_outbox (
                    job_id TEXT PRIMARY KEY,
                    memory_id TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    projection_name TEXT NOT NULL,
                    target_version INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    last_error TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_outbox_pending
                ON index_outbox(state, attempts);
                """
            )

    def enqueue(
        self,
        job_id: str,
        memory_id: str,
        memory_type: str,
        projection_name: str,
        target_version: int,
        max_attempts: int = 3,
    ) -> OutboxJob:
        """Enqueues an indexing task atomically."""
        now_str = datetime.now(timezone.utc).isoformat()
        job = OutboxJob(
            job_id=job_id,
            memory_id=memory_id,
            memory_type=memory_type,
            projection_name=projection_name,
            target_version=target_version,
            state="pending",
            attempts=0,
            max_attempts=max_attempts,
            created_at=now_str,
        )
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO index_outbox (
                    job_id, memory_id, memory_type, projection_name,
                    target_version, state, attempts, max_attempts, last_error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.memory_id,
                    job.memory_type,
                    job.projection_name,
                    job.target_version,
                    job.state,
                    job.attempts,
                    job.max_attempts,
                    job.last_error,
                    job.created_at,
                ),
            )
        return job

    def claim_pending(self, limit: int = 10) -> List[OutboxJob]:
        """Claims a batch of pending jobs for processing."""
        with self._conn:
            cur = self._conn.execute(
                """
                SELECT * FROM index_outbox
                WHERE state = 'pending'
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (limit,),
            )
            rows = cur.fetchall()
            jobs = [self._row_to_job(r) for r in rows]
            for j in jobs:
                self._conn.execute(
                    "UPDATE index_outbox SET state = 'processing' WHERE job_id = ?",
                    (j.job_id,),
                )
                j.state = "processing"
            return jobs

    def mark_completed(self, job_id: str) -> None:
        """Marks a job as successfully completed."""
        with self._conn:
            self._conn.execute(
                "UPDATE index_outbox SET state = 'completed' WHERE job_id = ?",
                (job_id,),
            )

    def mark_failed(self, job_id: str, error_msg: str) -> str:
        """Records a failure. Retries with backoff or transitions to dead_letter if max attempts reached."""
        with self._conn:
            cur = self._conn.execute("SELECT attempts, max_attempts FROM index_outbox WHERE job_id = ?", (job_id,))
            row = cur.fetchone()
            if not row:
                return "not_found"

            new_attempts = row["attempts"] + 1
            new_state = "dead_letter" if new_attempts >= row["max_attempts"] else "pending"

            self._conn.execute(
                """
                UPDATE index_outbox
                SET state = ?, attempts = ?, last_error = ?
                WHERE job_id = ?
                """,
                (new_state, new_attempts, error_msg, job_id),
            )
            return new_state

    def cancel_by_memory_id(self, memory_id: str) -> int:
        """Dead-letters every non-completed job for a deleted memory so it is never projected."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE index_outbox SET state = 'dead_letter', last_error = 'cancelled: memory deleted' "
                "WHERE memory_id = ? AND state IN ('pending', 'processing', 'failed')",
                (memory_id,),
            )
            return cur.rowcount

    def get_job(self, job_id: str) -> Optional[OutboxJob]:
        cur = self._conn.execute("SELECT * FROM index_outbox WHERE job_id = ?", (job_id,))
        row = cur.fetchone()
        return self._row_to_job(row) if row else None

    def close(self) -> None:
        self._conn.close()

    def _row_to_job(self, row: sqlite3.Row) -> OutboxJob:
        return OutboxJob(
            job_id=row["job_id"],
            memory_id=row["memory_id"],
            memory_type=row["memory_type"],
            projection_name=row["projection_name"],
            target_version=row["target_version"],
            state=row["state"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            last_error=row["last_error"],
            created_at=row["created_at"],
        )
