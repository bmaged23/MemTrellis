"""Durable storage for episode summaries and embeddings. Exact text stays in the event ledger."""

import array
import dataclasses
import json
import sqlite3
from typing import List, Optional, Tuple

from agent_memory.core.models import Episode


class SQLiteEpisodeStore:
    """Persists episodes, plus vectors keyed by (tenant, record id, embedding model)."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS episodes (tenant_id TEXT NOT NULL, episode_id TEXT NOT NULL, "
                "data_json TEXT NOT NULL, PRIMARY KEY (tenant_id, episode_id))"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS vectors (tenant_id TEXT NOT NULL, record_id TEXT NOT NULL, "
                "model TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY (tenant_id, record_id, model))"
            )

    def save_episode(self, episode: Episode) -> None:
        with self._conn:
            # a revised summary invalidates the old vector
            self._conn.execute("DELETE FROM vectors WHERE tenant_id = ? AND record_id = ?",
                               (episode.tenant_id, episode.episode_id))
            self._conn.execute(
                "INSERT OR REPLACE INTO episodes VALUES (?, ?, ?)",
                (episode.tenant_id, episode.episode_id, json.dumps(dataclasses.asdict(episode))),
            )

    def load_episodes(self) -> List[Episode]:
        rows = self._conn.execute("SELECT data_json FROM episodes").fetchall()
        return [Episode(**json.loads(r[0])) for r in rows]

    def save_vector(self, tenant_id: str, record_id: str, model: str, vector: List[float]) -> None:
        with self._conn:
            self._conn.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?)",
                               (tenant_id, record_id, model, array.array("d", vector).tobytes()))

    def save_vectors(self, tenant_id: str, model: str, items: List[Tuple[str, List[float]]]) -> None:
        """Saves many (record_id, vector) pairs in one transaction."""
        with self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?)",
                [(tenant_id, record_id, model, array.array("d", v).tobytes()) for record_id, v in items],
            )

    def load_vector(self, tenant_id: str, record_id: str, model: str) -> Optional[List[float]]:
        row = self._conn.execute(
            "SELECT vector FROM vectors WHERE tenant_id = ? AND record_id = ? AND model = ?",
            (tenant_id, record_id, model),
        ).fetchone()
        return list(array.array("d", row[0])) if row else None

    def delete(self, tenant_id: str, record_id: str) -> None:
        with self._conn:
            for table, column in (("episodes", "episode_id"), ("vectors", "record_id")):
                self._conn.execute(f"DELETE FROM {table} WHERE tenant_id = ? AND {column} = ?",
                                   (tenant_id, record_id))

    def close(self) -> None:
        self._conn.close()
