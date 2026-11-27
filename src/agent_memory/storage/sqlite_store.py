"""SQLite canonical store implementation for append-only event ledger and tamper detection."""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from agent_memory.core.models import Event, MemoryScope


class SQLiteEventStore:
    """Append-only canonical event store backed by SQLite with transactional guarantees."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # SQLite lower() only handles ASCII; casefold() matches case-insensitively in any script
        self._conn.create_function("casefold", 1, lambda s: (s or "").casefold(), deterministic=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    project_id TEXT,
                    task_id TEXT,
                    ordinal INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT,
                    content_ref TEXT,
                    source_type TEXT NOT NULL,
                    idempotency_key TEXT,
                    previous_checksum TEXT,
                    checksum TEXT NOT NULL,
                    visibility TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    is_tombstoned INTEGER DEFAULT 0,
                    PRIMARY KEY (tenant_id, event_id),
                    UNIQUE(tenant_id, conversation_id, ordinal),
                    UNIQUE(tenant_id, idempotency_key)
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_events_lookup
                ON events(tenant_id, conversation_id, ordinal);
                """
            )

    def append_event(self, event: Event) -> Event:
        """Appends an event to the ledger atomically with idempotency and hash verification."""
        with self._conn:
            # Check idempotency first if key is provided
            if event.idempotency_key:
                cur = self._conn.execute(
                    "SELECT * FROM events WHERE tenant_id = ? AND idempotency_key = ?",
                    (event.tenant_id, event.idempotency_key),
                )
                row = cur.fetchone()
                if row:
                    return self._row_to_event(row)

            # Check existing event_id
            cur = self._conn.execute(
                "SELECT * FROM events WHERE tenant_id = ? AND event_id = ?",
                (event.tenant_id, event.event_id),
            )
            row = cur.fetchone()
            if row:
                return self._row_to_event(row)

            # Determine next ordinal and last checksum if not set
            cur = self._conn.execute(
                """
                SELECT ordinal, checksum FROM events
                WHERE tenant_id = ? AND conversation_id = ?
                ORDER BY ordinal DESC LIMIT 1
                """,
                (event.tenant_id, event.conversation_id),
            )
            last_row = cur.fetchone()
            expected_ordinal = (last_row["ordinal"] + 1) if last_row else 0
            last_checksum = last_row["checksum"] if last_row else "sha256:0"

            ordinal = event.ordinal if event.ordinal >= 0 else expected_ordinal
            prev_checksum = event.previous_checksum or last_checksum

            # Construct verified event
            computed_event = Event(
                event_id=event.event_id,
                tenant_id=event.tenant_id,
                user_id=event.user_id,
                conversation_id=event.conversation_id,
                project_id=event.project_id,
                task_id=event.task_id,
                ordinal=ordinal,
                role=event.role,
                content=event.content,
                content_ref=event.content_ref,
                source_type=event.source_type,
                idempotency_key=event.idempotency_key,
                previous_checksum=prev_checksum,
                checksum=None,
                visibility=event.visibility,
                schema_version=event.schema_version,
                metadata=event.metadata,
                created_at=event.created_at,
            )
            final_checksum = computed_event.calculate_checksum()
            final_event = Event(
                event_id=computed_event.event_id,
                tenant_id=computed_event.tenant_id,
                user_id=computed_event.user_id,
                conversation_id=computed_event.conversation_id,
                project_id=computed_event.project_id,
                task_id=computed_event.task_id,
                ordinal=computed_event.ordinal,
                role=computed_event.role,
                content=computed_event.content,
                content_ref=computed_event.content_ref,
                source_type=computed_event.source_type,
                idempotency_key=computed_event.idempotency_key,
                previous_checksum=computed_event.previous_checksum,
                checksum=final_checksum,
                visibility=computed_event.visibility,
                schema_version=computed_event.schema_version,
                metadata=computed_event.metadata,
                created_at=computed_event.created_at,
            )

            self._conn.execute(
                """
                INSERT INTO events (
                    event_id, tenant_id, user_id, conversation_id, project_id, task_id,
                    ordinal, role, content, content_ref, source_type, idempotency_key,
                    previous_checksum, checksum, visibility, schema_version, metadata_json,
                    created_at, is_tombstoned
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    final_event.event_id,
                    final_event.tenant_id,
                    final_event.user_id,
                    final_event.conversation_id,
                    final_event.project_id,
                    final_event.task_id,
                    final_event.ordinal,
                    final_event.role,
                    final_event.content,
                    final_event.content_ref,
                    final_event.source_type,
                    final_event.idempotency_key,
                    final_event.previous_checksum,
                    final_event.checksum,
                    final_event.visibility,
                    final_event.schema_version,
                    json.dumps(final_event.metadata),
                    final_event.created_at,
                ),
            )
            return final_event

    def get_event(self, tenant_id: str, event_id: str) -> Optional[Event]:
        """Fetch a single event with strict tenant isolation."""
        cur = self._conn.execute(
            "SELECT * FROM events WHERE tenant_id = ? AND event_id = ? AND is_tombstoned = 0",
            (tenant_id, event_id),
        )
        row = cur.fetchone()
        return self._row_to_event(row) if row else None

    def replay_events(
        self,
        tenant_id: str,
        conversation_id: str,
        from_ordinal: int = 0,
        limit: int = 100,
        include_tombstoned: bool = False,
    ) -> List[Event]:
        """Replay conversation events in strict ordinal sequence with tenant boundary."""
        cond = "AND is_tombstoned = 0" if not include_tombstoned else ""
        cur = self._conn.execute(
            f"""
            SELECT * FROM events
            WHERE tenant_id = ? AND conversation_id = ? AND ordinal >= ? {cond}
            ORDER BY ordinal ASC
            LIMIT ?
            """,
            (tenant_id, conversation_id, from_ordinal, limit),
        )
        return [self._row_to_event(r) for r in cur.fetchall()]

    def recent_events(self, tenant_id: str, conversation_id: str, limit: int = 500) -> List[Event]:
        """The newest `limit` live events of a conversation, returned oldest first."""
        cur = self._conn.execute(
            """
            SELECT * FROM events
            WHERE tenant_id = ? AND conversation_id = ? AND is_tombstoned = 0
            ORDER BY ordinal DESC
            LIMIT ?
            """,
            (tenant_id, conversation_id, limit),
        )
        events = [self._row_to_event(r) for r in reversed(cur.fetchall())]
        if len(events) == limit:  # truncated window: drop tool outputs whose call fell outside it
            while events and events[0].role == "tool":
                events.pop(0)
        return events

    def search_text(self, tenant_id: str, tokens: List[str], limit: int = 50) -> List[Event]:
        """Newest live events of a tenant containing any of the tokens."""
        if not tokens:
            return []
        clause = " OR ".join("instr(casefold(content), ?) > 0" for _ in tokens)
        cur = self._conn.execute(
            f"SELECT * FROM events WHERE tenant_id = ? AND is_tombstoned = 0 AND ({clause}) "
            "ORDER BY created_at DESC, ordinal DESC LIMIT ?",
            [tenant_id] + [t.casefold() for t in tokens] + [limit],
        )
        return [self._row_to_event(r) for r in cur.fetchall()]

    def has_other_project(self, tenant_id: str, conversation_id: str, project_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM events WHERE tenant_id = ? AND conversation_id = ? AND COALESCE(project_id, '') != ? LIMIT 1",
            (tenant_id, conversation_id, project_id),
        ).fetchone()
        return row is not None

    def verify_integrity(self, tenant_id: str, conversation_id: str, page_size: int = 1000) -> bool:
        """Verifies hash chain integrity and ordinal contiguity across the whole conversation."""
        expected_prev = "sha256:0"
        expected_ordinal = 0
        cursor = 0
        while True:
            page = self.replay_events(
                tenant_id, conversation_id, from_ordinal=cursor, limit=page_size, include_tombstoned=True
            )
            if not page:
                return True
            for evt in page:
                if evt.ordinal != expected_ordinal:
                    return False
                if evt.previous_checksum != expected_prev:
                    return False
                if evt.checksum != evt.calculate_checksum():
                    return False
                expected_prev = evt.checksum
                expected_ordinal += 1
            cursor = page[-1].ordinal + 1

    def tombstone_event(self, tenant_id: str, event_id: str) -> bool:
        """Tombstones an event for deletion without breaking hash continuity."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE events SET is_tombstoned = 1 WHERE tenant_id = ? AND event_id = ?",
                (tenant_id, event_id),
            )
            return cur.rowcount > 0

    def tombstone(self, memory_id: str, tenant_id: str) -> bool:
        """DeletionPropagator-compatible alias for :meth:`tombstone_event`."""
        return self.tombstone_event(tenant_id, memory_id)

    def exists(self, memory_id: str, tenant_id: str) -> bool:
        """True while a live (non-tombstoned) event with this ID is readable for the tenant."""
        return self.get_event(tenant_id, memory_id) is not None

    def close(self) -> None:
        self._conn.close()

    def _row_to_event(self, row: sqlite3.Row) -> Event:
        return Event(
            event_id=row["event_id"],
            tenant_id=row["tenant_id"],
            user_id=row["user_id"],
            conversation_id=row["conversation_id"],
            project_id=row["project_id"],
            task_id=row["task_id"],
            ordinal=row["ordinal"],
            role=row["role"],
            content=row["content"],
            content_ref=row["content_ref"],
            source_type=row["source_type"],
            idempotency_key=row["idempotency_key"],
            previous_checksum=row["previous_checksum"],
            checksum=row["checksum"],
            visibility=row["visibility"],
            schema_version=row["schema_version"],
            metadata=json.loads(row["metadata_json"]),
            created_at=row["created_at"],
        )
