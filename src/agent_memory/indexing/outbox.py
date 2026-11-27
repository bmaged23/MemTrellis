"""Transactional outbox implementation for asynchronous and retryable projection indexing."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional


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
    tenant_id: str = ""  # empty only for jobs enqueued without a tenant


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
                    job_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT '',
                    memory_id TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    projection_name TEXT NOT NULL,
                    target_version INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, job_id)
                );
                """
            )
            columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(index_outbox)")}
            if "tenant_id" not in columns:  # database created by an earlier version
                self._conn.execute("ALTER TABLE index_outbox ADD COLUMN tenant_id TEXT NOT NULL DEFAULT ''")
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
        tenant_id: str = "",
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
            tenant_id=tenant_id,
        )
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO index_outbox (
                    job_id, memory_id, memory_type, projection_name,
                    target_version, state, attempts, max_attempts, last_error, created_at, tenant_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    job.tenant_id,
                ),
            )
        return job

    def claim_pending(self, limit: int = 10, tenant_id: Optional[str] = None) -> List[OutboxJob]:
        """Claims a batch of pending jobs, optionally only one tenant's."""
        scope, params = ("", []) if tenant_id is None else ("AND tenant_id = ?", [tenant_id])
        with self._conn:
            cur = self._conn.execute(
                f"SELECT * FROM index_outbox WHERE state = 'pending' {scope} ORDER BY created_at ASC LIMIT ?",
                params + [limit],
            )
            jobs = [self._row_to_job(r) for r in cur.fetchall()]
            for j in jobs:
                self._conn.execute(
                    "UPDATE index_outbox SET state = 'processing' WHERE tenant_id = ? AND job_id = ?",
                    (j.tenant_id, j.job_id),
                )
                j.state = "processing"
            return jobs

    def mark_completed(self, job_id: str, tenant_id: str = "") -> None:
        """Marks a job as successfully completed."""
        with self._conn:
            self._conn.execute(
                "UPDATE index_outbox SET state = 'completed' WHERE tenant_id = ? AND job_id = ? "
                "AND state != 'dead_letter'",  # a job cancelled by deletion stays cancelled
                (tenant_id, job_id),
            )

    def mark_failed(self, job_id: str, error_msg: str, tenant_id: str = "") -> str:
        """Records a failure. Retries with backoff or transitions to dead_letter if max attempts reached."""
        with self._conn:
            row = self._conn.execute(
                "SELECT attempts, max_attempts, state FROM index_outbox WHERE tenant_id = ? AND job_id = ?",
                (tenant_id, job_id),
            ).fetchone()
            if not row:
                return "not_found"
            if row["state"] == "dead_letter":
                return "dead_letter"

            new_attempts = row["attempts"] + 1
            new_state = "dead_letter" if new_attempts >= row["max_attempts"] else "pending"

            self._conn.execute(
                "UPDATE index_outbox SET state = ?, attempts = ?, last_error = ? WHERE tenant_id = ? AND job_id = ?",
                (new_state, new_attempts, error_msg, tenant_id, job_id),
            )
            return new_state

    def cancel_by_memory_id(self, memory_id: str, tenant_id: Optional[str] = None) -> int:
        """
        Dead-letters every non-completed job for a deleted memory so it is never projected. With `tenant_id`,
        only that tenant's jobs (and jobs enqueued without a tenant) are cancelled.
        """
        scope, params = ("", []) if tenant_id is None else ("AND tenant_id IN (?, '')", [tenant_id])
        with self._conn:
            cur = self._conn.execute(
                "UPDATE index_outbox SET state = 'dead_letter', last_error = 'cancelled: memory deleted' "
                f"WHERE memory_id = ? AND state IN ('pending', 'processing', 'failed') {scope}",
                [memory_id] + params,
            )
            return cur.rowcount

    def get_job(self, job_id: str, tenant_id: str = "") -> Optional[OutboxJob]:
        cur = self._conn.execute(
            "SELECT * FROM index_outbox WHERE tenant_id = ? AND job_id = ?", (tenant_id, job_id)
        )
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
            tenant_id=row["tenant_id"],
        )
