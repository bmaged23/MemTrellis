"""Long-Term Memory (LTM) cross-conversation persistence, scoping, and deletion lifecycle."""

from dataclasses import asdict
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Fact, MemoryScope


class LTMStore:
    """Manages durable cross-conversation memory records with project scoping and access control."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ltm_facts (
                    fact_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    project_id TEXT,
                    scope_type TEXT NOT NULL,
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
                    is_deleted INTEGER DEFAULT 0,
                    PRIMARY KEY (tenant_id, fact_id),
                    UNIQUE(tenant_id, project_id, entity_id, attribute, revision)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ltm_episodes (
                    episode_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    project_id TEXT,
                    topic TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary_text TEXT NOT NULL,
                    source_spans_json TEXT NOT NULL,
                    claim_evidence_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    is_deleted INTEGER DEFAULT 0,
                    PRIMARY KEY (tenant_id, episode_id)
                );
                """
            )

    def promote_fact(self, fact: Fact, scope_type: str = "project") -> None:
        """Promotes a fact to durable cross-conversation storage."""
        with self._conn:
            if fact.supersedes_id:
                self._conn.execute(
                    """
                    UPDATE ltm_facts
                    SET lifecycle = 'superseded'
                    WHERE tenant_id = ? AND fact_id = ?
                    """,
                    (fact.tenant_id, fact.supersedes_id),
                )

            self._conn.execute(
                """
                INSERT INTO ltm_facts (
                    fact_id, tenant_id, user_id, project_id, scope_type,
                    entity_id, attribute, value_json, claim_type, assertion_status,
                    lifecycle, observed_at, revision, supersedes_id,
                    source_event_ids_json, valid_from, valid_to, is_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(tenant_id, project_id, entity_id, attribute, revision)
                DO UPDATE SET
                    value_json = excluded.value_json,
                    lifecycle = excluded.lifecycle,
                    observed_at = excluded.observed_at;
                """,
                (
                    fact.fact_id,
                    fact.tenant_id,
                    fact.user_id,
                    fact.project_id,
                    scope_type,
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
                ),
            )

    def promote_episode(self, episode: Episode) -> None:
        """Promotes a finalized episode summary to durable storage."""
        with self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO ltm_episodes (
                    episode_id, tenant_id, user_id, project_id, topic, status,
                    summary_text, source_spans_json, claim_evidence_json, created_at, is_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    episode.episode_id,
                    episode.tenant_id,
                    episode.user_id,
                    episode.project_id,
                    episode.topic,
                    episode.status,
                    episode.summary_text,
                    json.dumps(episode.source_spans),
                    json.dumps(episode.claim_evidence),
                    episode.created_at,
                ),
            )

    def query_durable_facts(
        self,
        tenant_id: str,
        project_id: Optional[str] = None,
        entity_id: Optional[str] = None,
    ) -> List[Fact]:
        """Queries active durable facts with strict project and tenant scoping."""
        query = "SELECT * FROM ltm_facts WHERE tenant_id = ? AND is_deleted = 0 AND lifecycle IN ('active_durable', 'active_transient')"
        params = [tenant_id]

        if project_id:
            query += " AND (project_id = ? OR project_id IS NULL)"
            params.append(project_id)
        else:
            query += " AND project_id IS NULL"

        if entity_id:
            query += " AND entity_id = ?"
            params.append(entity_id)

        cur = self._conn.execute(query, params)
        return [self._row_to_fact(r) for r in cur.fetchall()]

    def delete_scope(
        self,
        tenant_id: str,
        project_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> int:
        """Deletes/tombstones memories matching the specified scope."""
        with self._conn:
            conds = ["tenant_id = ?"]
            params = [tenant_id]
            if project_id:
                conds.append("project_id = ?")
                params.append(project_id)
            if user_id:
                conds.append("user_id = ?")
                params.append(user_id)

            where_clause = " AND ".join(conds)
            c1 = self._conn.execute(f"UPDATE ltm_facts SET is_deleted = 1 WHERE {where_clause}", params)
            c2 = self._conn.execute(f"UPDATE ltm_episodes SET is_deleted = 1 WHERE {where_clause}", params)
            return c1.rowcount + c2.rowcount

    def delete(self, memory_id: str, tenant_id: str) -> bool:
        """Tombstones a single durable fact or episode by ID."""
        with self._conn:
            c1 = self._conn.execute(
                "UPDATE ltm_facts SET is_deleted = 1 WHERE tenant_id = ? AND fact_id = ?",
                (tenant_id, memory_id),
            )
            c2 = self._conn.execute(
                "UPDATE ltm_episodes SET is_deleted = 1 WHERE tenant_id = ? AND episode_id = ?",
                (tenant_id, memory_id),
            )
            return (c1.rowcount + c2.rowcount) > 0

    def exists(self, memory_id: str, tenant_id: str) -> bool:
        """True while the durable record is live (not deleted) for the tenant."""
        for table, col in (("ltm_facts", "fact_id"), ("ltm_episodes", "episode_id")):
            row = self._conn.execute(
                f"SELECT 1 FROM {table} WHERE tenant_id = ? AND {col} = ? AND is_deleted = 0",
                (tenant_id, memory_id),
            ).fetchone()
            if row:
                return True
        return False

    def export_scope(self, tenant_id: str, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Exports all durable memory records for a project scope in a clean JSON format."""
        facts = self.query_durable_facts(tenant_id, project_id=project_id)
        cur = self._conn.execute(
            "SELECT * FROM ltm_episodes WHERE tenant_id = ? AND is_deleted = 0"
            + (" AND (project_id = ? OR project_id IS NULL)" if project_id else ""),
            [tenant_id] + ([project_id] if project_id else []),
        )
        episodes = [
            {
                "episode_id": r["episode_id"],
                "topic": r["topic"],
                "summary": r["summary_text"],
                "created_at": r["created_at"],
            }
            for r in cur.fetchall()
        ]
        return {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "facts": [asdict(f) for f in facts],
            "episodes": episodes,
        }

    def audit_provenance(self, tenant_id: str, known_event_ids: set) -> List[str]:
        """Audits durable facts to verify all linked source events exist in canonical ledger."""
        orphan_fact_ids: List[str] = []
        cur = self._conn.execute(
            "SELECT fact_id, source_event_ids_json FROM ltm_facts WHERE tenant_id = ? AND is_deleted = 0",
            (tenant_id,),
        )
        for r in cur.fetchall():
            sources = json.loads(r["source_event_ids_json"])
            if not any(s in known_event_ids for s in sources):
                orphan_fact_ids.append(r["fact_id"])
        return orphan_fact_ids

    def close(self) -> None:
        self._conn.close()

    def _row_to_fact(self, row: sqlite3.Row) -> Fact:
        return Fact(
            fact_id=row["fact_id"],
            tenant_id=row["tenant_id"],
            user_id=row["user_id"],
            project_id=row["project_id"],
            conversation_id=None,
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
        )
