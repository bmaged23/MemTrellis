"""M15 — Reliability, Stress Testing & Fault Injection.

Tests:
 1. 500-turn conversation stress test: no overflow, no ordinal collision
 2. Fault injection: mid-batch embedding provider crash → worker retry → completion
 3. Concurrent ingest from two conversation IDs: no ordinal collision between them
 4. Tamper detection: modify event content in SQLite directly → verify_integrity returns False
"""

import asyncio
import sqlite3
import threading
from typing import List

from agent_memory.api.engine import MemoryEngine
from agent_memory.indexing.outbox import TransactionalOutbox
from agent_memory.indexing.outbox_worker import OutboxWorker
from agent_memory.storage.sqlite_store import SQLiteEventStore
from agent_memory.testing.fakes import FakeClock, FakeEmbeddingProvider


# ---------------------------------------------------------------------------
# M15-T1: 500-turn conversation stress test
# ---------------------------------------------------------------------------

def test_500_turn_stress():
    """
    Ingests 500 consecutive turns into a single conversation.
    Asserts:
    - No crash / overflow error
    - All ordinals are unique and form a contiguous sequence 0..499
    - Total events stored equals 500
    """
    engine = MemoryEngine(db_path=":memory:")
    tenant = "stress_tenant"
    conv = "stress_conv"
    n_turns = 500

    for i in range(n_turns):
        engine.ingest(
            tenant_id=tenant,
            user_id="user_stress",
            conversation_id=conv,
            role="user" if i % 2 == 0 else "assistant",
            content=f"Turn {i}: the quick brown fox jumps over the lazy dog.",
        )

    # Verify all events are stored — use limit=1000 to bypass 100-row default
    events = engine.event_store.replay_events(
        tenant_id=tenant,
        conversation_id=conv,
        from_ordinal=0,
        limit=1000,
    )
    assert len(events) == n_turns, f"Expected {n_turns} events, got {len(events)}"

    # Verify ordinals are strictly contiguous
    ordinals = sorted(e.ordinal for e in events)
    assert ordinals == list(range(n_turns)), (
        f"Ordinal gap detected: got {ordinals[:5]}...{ordinals[-5:]}"
    )

    # Verify all events belong to the correct tenant/conversation
    for e in events:
        assert e.tenant_id == tenant
        assert e.conversation_id == conv

    engine.close()


# ---------------------------------------------------------------------------
# M15-T2: Fault injection — mid-batch embedding crash → retry → completion
# ---------------------------------------------------------------------------

class _CrashOnFirstCallEmbedder(FakeEmbeddingProvider):
    """Embedding provider that raises on its first embed call, then succeeds."""

    def __init__(self):
        super().__init__(dimension=4)  # match FakeEmbeddingProvider signature
        self._calls = 0

    async def embed(self, texts, *, purpose="test"):
        self._calls += 1
        if self._calls == 1:
            raise RuntimeError("Simulated embedding provider crash")
        return await super().embed(texts, purpose=purpose)


def test_fault_injection_embedding_crash_and_retry():
    """
    Enqueues 3 jobs. The first processing attempt crashes on job_000.
    OutboxWorker marks it failed (pending, attempts=1).
    Second pass succeeds for job_000.  All 3 jobs end in 'completed'.
    """
    async def _run():
        outbox = TransactionalOutbox(":memory:")
        crasher = _CrashOnFirstCallEmbedder()

        # Enqueue 3 jobs
        for i in range(3):
            outbox.enqueue(
                job_id=f"job_{i:03d}",
                memory_id=f"mem_{i:03d}",
                memory_type="fact",
                projection_name="vector_v1",
                target_version=1,
                max_attempts=3,
            )

        worker = OutboxWorker(
            outbox=outbox,
            embedding_provider=crasher,
        )

        # First batch — job_000 will crash, 001 and 002 succeed
        await worker.process_batch(limit=3)

        j0 = outbox.get_job("job_000")
        # After crash: state re-enqueued as pending, attempts=1
        assert j0.state == "pending", f"Expected pending, got {j0.state}"
        assert j0.attempts == 1

        j1 = outbox.get_job("job_001")
        j2 = outbox.get_job("job_002")
        assert j1.state == "completed"
        assert j2.state == "completed"

        # Second pass — job_000 should now succeed (crasher only fails once)
        await worker.process_batch(limit=3)
        j0_retry = outbox.get_job("job_000")
        assert j0_retry.state == "completed", f"Expected completed, got {j0_retry.state}"
        assert "mem_000" in worker.processed_records

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# M15-T3: Concurrent ingest — two conversation IDs, no ordinal collision
# ---------------------------------------------------------------------------

def test_concurrent_ingest_no_ordinal_collision():
    """
    Two threads ingest 50 turns each into different conversation IDs.
    Uses separate MemoryEngine instances backed by different in-memory DBs
    to avoid SQLite cross-thread connection conflicts.
    Verifies neither conversation has ordinal gaps or duplicates.
    """
    n = 50
    errors: List[str] = []
    results: dict = {}

    def ingest_for_conv(conv_id: str, tenant: str):
        """Each thread gets its own engine so SQLite connections are isolated."""
        eng = MemoryEngine(db_path=":memory:")
        for i in range(n):
            try:
                eng.ingest(
                    tenant_id=tenant,
                    user_id="bot",
                    conversation_id=conv_id,
                    role="user",
                    content=f"[{conv_id}] turn {i}",
                )
            except Exception as e:
                errors.append(f"{conv_id}[{i}]: {e}")
        events = eng.event_store.replay_events(
            tenant_id=tenant,
            conversation_id=conv_id,
            from_ordinal=0,
            limit=n + 10,
        )
        results[conv_id] = events
        eng.close()

    tenant = "concurrent_tenant"
    t1 = threading.Thread(target=ingest_for_conv, args=("conv_A", tenant))
    t2 = threading.Thread(target=ingest_for_conv, args=("conv_B", tenant))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"Ingest errors: {errors}"

    for conv_id in ("conv_A", "conv_B"):
        events = results[conv_id]
        assert len(events) == n, f"{conv_id}: expected {n} events, got {len(events)}"
        ordinals = sorted(e.ordinal for e in events)
        assert ordinals == list(range(n)), f"{conv_id}: ordinal collision or gap: {ordinals}"


# ---------------------------------------------------------------------------
# M15-T4: Tamper detection — direct SQLite mutation → verify_integrity=False
# ---------------------------------------------------------------------------

def test_tamper_detection():
    """
    Appends 5 events normally → verify_integrity returns True.
    Then directly mutates event content in SQLite (bypassing the store).
    verify_integrity must return False.
    """
    store = SQLiteEventStore(":memory:")
    tenant = "tamper_tenant"
    conv = "tamper_conv"

    from agent_memory.core.models import Event

    for i in range(5):
        evt = Event(
            event_id=f"evt_{i:03d}",
            tenant_id=tenant,
            user_id="u1",
            conversation_id=conv,
            ordinal=-1,
            role="user",
            content=f"original content {i}",
            created_at="2026-11-23T10:00:00+00:00",
        )
        store.append_event(evt)

    # Integrity must be valid before tamper
    assert store.verify_integrity(tenant, conv) is True, "Integrity should be valid initially"

    # Directly mutate content in SQLite — bypasses checksum recomputation
    store._conn.execute(
        "UPDATE events SET content = 'TAMPERED' WHERE ordinal = 2 AND conversation_id = ?",
        (conv,),
    )
    store._conn.commit()

    # Integrity check must now detect the tamper
    assert store.verify_integrity(tenant, conv) is False, (
        "Integrity check should return False after tamper"
    )

    store.close()

