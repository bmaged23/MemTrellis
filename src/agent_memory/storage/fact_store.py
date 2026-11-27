"""SQLite storage backend for canonical structured facts, revisions, and point-in-time queries."""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from agent_memory.core.models import Fact, Relation


class SQLiteFactStore:
    """Manages persistent fact revisions, active states, and historical as-of queries."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS extraction_progress (tenant_id TEXT NOT NULL, "
                "conversation_id TEXT NOT NULL, next_ordinal INTEGER NOT NULL, "
                "PRIMARY KEY (tenant_id, conversation_id))"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    fact_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    project_id TEXT,
                    conversation_id TEXT,
                    entity_id TEXT NOT NULL,
                    attribute TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    claim_type TEXT NOT NULL,
                    assertion_status TEXT NOT NULL,
                    lifecycle TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    supersedes_id TEXT,
                    source_event_ids_json TEXT NOT NULL,
                    valid_from TEXT,
                    valid_to TEXT,
                    embedding_model TEXT,
                    index_state TEXT NOT NULL,
                    pii_class TEXT,
                    PRIMARY KEY (tenant_id, fact_id),
                    UNIQUE(tenant_id, entity_id, attribute, revision)
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_facts_scope
                ON facts(tenant_id, entity_id, attribute, lifecycle);
                """
            )

    def get_extraction_cursor(self, tenant_id: str, conversation_id: str) -> int:
        """First ledger ordinal of the conversation not yet processed by fact extraction."""
        row = self._conn.execute(
            "SELECT next_ordinal FROM extraction_progress WHERE tenant_id = ? AND conversation_id = ?",
            (tenant_id, conversation_id),
        ).fetchone()
        return row[0] if row else 0

    def set_extraction_cursor(self, tenant_id: str, conversation_id: str, next_ordinal: int) -> None:
        with self._conn:
            self._conn.execute("INSERT OR REPLACE INTO extraction_progress VALUES (?, ?, ?)",
                               (tenant_id, conversation_id, next_ordinal))

    def commit_fact(self, fact: Fact) -> None:
        """Persists a fact revision. If superseding, updates the superseded fact lifecycle."""
        with self._conn:
            if fact.supersedes_id:
                self._conn.execute(
                    """
                    UPDATE facts
                    SET lifecycle = 'superseded'
                    WHERE tenant_id = ? AND fact_id = ?
                    """,
                    (fact.tenant_id, fact.supersedes_id),
                )

            self._conn.execute(
                """
                INSERT INTO facts (
                    fact_id, tenant_id, user_id, project_id, conversation_id,
                    entity_id, attribute, value_json, claim_type, assertion_status,
                    lifecycle, observed_at, revision, supersedes_id,
                    source_event_ids_json, valid_from, valid_to, embedding_model,
                    index_state, pii_class
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact.fact_id,
                    fact.tenant_id,
                    fact.user_id,
                    fact.project_id,
                    fact.conversation_id,
                    fact.entity_id,
                    fact.attribute,
                    json.dumps(fact.value_json),
                    fact.claim_type,
                    fact.assertion_status,
                    fact.lifecycle,
                    fact.observed_at,
                    fact.revision,
                    fact.supersedes_id,
                    json.dumps(fact.source_event_ids),
                    fact.valid_from,
                    fact.valid_to,
                    fact.embedding_model,
                    fact.index_state,
                    fact.pii_class,
                ),
            )

    def mark_needs_review(self, tenant_id: str, fact_ids: List[str]) -> None:
        """Flags dependent facts as needs_review without deleting them."""
        if not fact_ids:
            return
        placeholders = ",".join("?" for _ in fact_ids)
        with self._conn:
            self._conn.execute(
                f"""
                UPDATE facts
                SET lifecycle = 'needs_review'
                WHERE tenant_id = ? AND fact_id IN ({placeholders})
                """,
                [tenant_id] + fact_ids,
            )

    def get_active_facts(self, tenant_id: str, project_id: Optional[str] = None) -> List[Fact]:
        """Retrieves currently active durable and transient facts."""
        query = "SELECT * FROM facts WHERE tenant_id = ? AND lifecycle IN ('active_durable', 'active_transient')"
        params = [tenant_id]
        if project_id:
            query += " AND (project_id = ? OR project_id IS NULL)"
            params.append(project_id)
        cur = self._conn.execute(query, params)
        return [self._row_to_fact(r) for r in cur.fetchall()]

    def get_fact_as_of(
        self,
        tenant_id: str,
        entity_id: str,
        attribute: str,
        as_of_time: str,
    ) -> Optional[Fact]:
        """Historical point-in-time query: returns the valid fact state as of a given timestamp."""
        cur = self._conn.execute(
            """
            SELECT * FROM facts
            WHERE tenant_id = ? AND entity_id = ? AND attribute = ?
              AND observed_at <= ? AND lifecycle != 'tombstoned'
            ORDER BY revision DESC LIMIT 1
            """,
            (tenant_id, entity_id, attribute, as_of_time),
        )
        row = cur.fetchone()
        return self._row_to_fact(row) if row else None

    def get_latest_revision(self, tenant_id: str, entity_id: str, attribute: str) -> Optional[Fact]:
        """Highest-revision row for a key in ANY lifecycle (candidates and review rows included)."""
        row = self._conn.execute(
            "SELECT * FROM facts WHERE tenant_id = ? AND entity_id = ? AND attribute = ? "
            "ORDER BY revision DESC LIMIT 1",
            (tenant_id, entity_id, attribute),
        ).fetchone()
        return self._row_to_fact(row) if row else None

    def facts_citing(self, tenant_id: str, event_id: str) -> List[str]:
        """IDs of live facts whose evidence includes the event."""
        rows = self._conn.execute(
            "SELECT fact_id, source_event_ids_json FROM facts WHERE tenant_id = ? AND lifecycle != 'tombstoned'",
            (tenant_id,),
        ).fetchall()
        return [r[0] for r in rows if event_id in json.loads(r[1])]

    def get_superseding_chain(self, fact_id: str) -> List[str]:
        """Returns fact_id plus every revision linked to it through supersedes_id (both directions)."""
        chain: List[str] = [fact_id]
        seen = {fact_id}
        frontier = [fact_id]
        while frontier:
            fid = frontier.pop()
            rows = self._conn.execute(
                "SELECT fact_id FROM facts WHERE supersedes_id = ? "
                "UNION SELECT supersedes_id FROM facts WHERE fact_id = ? AND supersedes_id IS NOT NULL",
                (fid, fid),
            ).fetchall()
            for r in rows:
                if r[0] not in seen:
                    seen.add(r[0])
                    chain.append(r[0])
                    frontier.append(r[0])
        return chain

    def tombstone(self, fact_id: str, tenant_id: str) -> bool:
        """Marks a fact deleted. Rows are kept (revision chain stays intact) but never served."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE facts SET lifecycle = 'tombstoned' WHERE tenant_id = ? AND fact_id = ?",
                (tenant_id, fact_id),
            )
            return cur.rowcount > 0

    def exists(self, fact_id: str, tenant_id: str) -> bool:
        """True while the fact is readable (not tombstoned) for the tenant."""
        row = self._conn.execute(
            "SELECT 1 FROM facts WHERE tenant_id = ? AND fact_id = ? AND lifecycle != 'tombstoned'",
            (tenant_id, fact_id),
        ).fetchone()
        return row is not None

    def close(self) -> None:
        self._conn.close()

    def _row_to_fact(self, row: sqlite3.Row) -> Fact:
        return Fact(
            fact_id=row["fact_id"],
            tenant_id=row["tenant_id"],
            user_id=row["user_id"],
            project_id=row["project_id"],
            conversation_id=row["conversation_id"],
            entity_id=row["entity_id"],
            attribute=row["attribute"],
            value_json=json.loads(row["value_json"]),
            claim_type=row["claim_type"],
            assertion_status=row["assertion_status"],
            lifecycle=row["lifecycle"],
            observed_at=row["observed_at"],
            revision=row["revision"],
            supersedes_id=row["supersedes_id"],
            source_event_ids=json.loads(row["source_event_ids_json"]),
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            embedding_model=row["embedding_model"],
            index_state=row["index_state"],
            pii_class=row["pii_class"],
        )
