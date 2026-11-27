"""Disaster recovery: consistent backup, restore, canonical replay and tombstone survival."""

import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Set

from agent_memory.api.engine import MemoryEngine
from agent_memory.storage.sqlite_store import SQLiteEventStore


@dataclass
class RecoveryReport:
    """Evidence from one backup -> restore -> replay cycle."""
    events_before: int = 0
    events_restored: int = 0
    integrity_ok: bool = False
    tombstones_expected: int = 0
    tombstones_surviving: int = 0
    resurrected_event_ids: List[str] = field(default_factory=list)
    backup_seconds: float = 0.0
    restore_seconds: float = 0.0
    replay_seconds: float = 0.0
    notes: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            self.events_before == self.events_restored
            and self.integrity_ok
            and self.tombstones_expected == self.tombstones_surviving
            and not self.resurrected_event_ids
        )

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["ok"] = self.ok
        return d


def backup_database(src_path: str, dest_path: str) -> float:
    """Online-consistent SQLite backup (safe while the source is open). Returns seconds taken."""
    import time

    start = time.perf_counter()
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dest_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return time.perf_counter() - start


def restore_and_verify(
    backup_path: str,
    restored_path: str,
    tenant_id: str,
    conversation_id: str,
    deleted_event_ids: Set[str],
    expected_events: int,
) -> RecoveryReport:
    """
    Restores a backup into a fresh database, replays the canonical ledger and proves that
    (a) every event came back, (b) the hash chain verifies, and (c) deleted events stay
    invisible through every read path - including a full re-index of the dual index.
    """
    import time

    report = RecoveryReport(events_before=expected_events, tombstones_expected=len(deleted_event_ids))

    start = time.perf_counter()
    src = sqlite3.connect(backup_path)
    dst = sqlite3.connect(restored_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    report.restore_seconds = time.perf_counter() - start

    start = time.perf_counter()
    store = SQLiteEventStore(restored_path)
    try:
        everything = store.replay_events(
            tenant_id, conversation_id, 0, limit=expected_events + 1, include_tombstoned=True
        )
        report.events_restored = len(everything)
        report.integrity_ok = store.verify_integrity(tenant_id, conversation_id)

        live_ids = {e.event_id for e in store.replay_events(tenant_id, conversation_id, 0, limit=expected_events + 1)}
        report.resurrected_event_ids = sorted(deleted_event_ids & live_ids)
        report.tombstones_surviving = len(deleted_event_ids - live_ids)
    finally:
        store.close()

    # Rebuild the projection from the restored canonical ledger and make sure deleted
    # events do not reappear in the search index.
    engine = MemoryEngine(db_path=restored_path)
    try:
        for evt in engine.event_store.replay_events(tenant_id, conversation_id, 0, limit=expected_events + 1):
            engine.dual_index.index_raw_event(evt)
        reindexed = set(engine.dual_index._original_events)
        leaked = sorted(deleted_event_ids & reindexed)
        if leaked:
            report.resurrected_event_ids = sorted(set(report.resurrected_event_ids) | set(leaked))
            report.notes.append("deleted events reappeared after reindex")
    finally:
        engine.close()
    report.replay_seconds = time.perf_counter() - start
    return report
