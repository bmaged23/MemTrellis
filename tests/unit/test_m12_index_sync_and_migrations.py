import asyncio
import pytest

from agent_memory.core.models import Fact
from agent_memory.indexing.outbox import TransactionalOutbox
from agent_memory.indexing.outbox_worker import (
    EmbeddingMigrationEngine,
    OutboxWorker,
)
from agent_memory.testing.fakes import FakeEmbeddingProvider


def test_outbox_lifecycle_and_dead_letter():
    outbox = TransactionalOutbox(":memory:")

    # 1. Enqueue
    job = outbox.enqueue(
        job_id="job_01",
        memory_id="fact_100",
        memory_type="fact",
        projection_name="vector_v1",
        target_version=1,
        max_attempts=2,
    )
    assert job.state == "pending"

    # 2. Claim pending
    claimed = outbox.claim_pending(limit=5)
    assert len(claimed) == 1
    assert claimed[0].job_id == "job_01"
    assert claimed[0].state == "processing"

    # 3. Simulate failure 1 -> should revert to pending with attempts=1
    s1 = outbox.mark_failed("job_01", "Transient timeout")
    assert s1 == "pending"
    j1 = outbox.get_job("job_01")
    assert j1.attempts == 1

    # 4. Re-claim and simulate failure 2 -> should transition to dead_letter (max_attempts=2)
    claimed2 = outbox.claim_pending(limit=5)
    assert len(claimed2) == 1
    s2 = outbox.mark_failed("job_01", "Persistent error")
    assert s2 == "dead_letter"
    j2 = outbox.get_job("job_01")
    assert j2.state == "dead_letter"
    assert j2.attempts == 2


def test_outbox_worker_and_stale_protection():
    async def _run():
        outbox = TransactionalOutbox(":memory:")
        embedder = FakeEmbeddingProvider(dimension=16)

        # Mock canonical fact whose current revision is 2
        canonical_state = {
            "fact_db": Fact(
                fact_id="fact_db",
                tenant_id="t1",
                user_id="u1",
                entity_id="db",
                attribute="type",
                value_json="postgres",
                claim_type="explicit_decision",
                assertion_status="confirmed",
                lifecycle="active_durable",
                observed_at="2026-11-23T10:00:00Z",
                revision=2,  # Current canonical revision is 2
                source_event_ids=["e2"],
            )
        }

        worker = OutboxWorker(
            outbox=outbox,
            embedding_provider=embedder,
            fetch_fact_fn=lambda mid: canonical_state.get(mid),
        )

        # Enqueue stale job targeting version 1
        outbox.enqueue(
            job_id="stale_job",
            memory_id="fact_db",
            memory_type="fact",
            projection_name="vector_v1",
            target_version=1,  # Stale target
        )

        # Worker processes batch
        processed = await worker.process_batch(limit=5)
        # Stale job should be safely completed without updating projection
        assert "fact_db" not in worker.processed_records
        j = outbox.get_job("stale_job")
        assert j.state == "completed"

        # Now enqueue valid current job targeting version 2
        outbox.enqueue(
            job_id="valid_job",
            memory_id="fact_db",
            memory_type="fact",
            projection_name="vector_v1",
            target_version=2,  # Matching current revision
        )

        processed_valid = await worker.process_batch(limit=5)
        assert processed_valid == 1
        assert "fact_db" in worker.processed_records
        assert worker.processed_records["fact_db"][0] == 2  # target_version 2

    asyncio.run(_run())


def test_embedding_migration_and_cutover():
    async def _run():
        outbox = TransactionalOutbox(":memory:")
        migration_engine = EmbeddingMigrationEngine(outbox=outbox)
        new_embedder = FakeEmbeddingProvider(dimension=32, model_name="mock-v2")

        facts = [
            Fact(
                fact_id=f"f_{i}",
                tenant_id="t1",
                user_id="u1",
                entity_id="entity",
                attribute=f"attr_{i}",
                value_json=f"val_{i}",
                claim_type="explicit_decision",
                assertion_status="confirmed",
                lifecycle="active_durable",
                observed_at="2026-11-23T10:00:00Z",
                revision=1,
                source_event_ids=["e1"],
            )
            for i in range(5)
        ]

        # Initial active projection
        assert migration_engine.active_projection == "vector_v1"

        # Backfill parallel index
        backfilled = await migration_engine.backfill_parallel_index(
            new_projection_name="vector_v2",
            facts=facts,
            new_embedder=new_embedder,
        )
        assert backfilled == 5

        # Verify parity and cutover
        cutover_success = migration_engine.verify_and_cutover("vector_v2", expected_count=5)
        assert cutover_success is True
        assert migration_engine.active_projection == "vector_v2"
        assert len(migration_engine.projections["vector_v2"]) == 5

    asyncio.run(_run())
