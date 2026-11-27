"""Outbox worker and migration engine for rebuilds and embedding model cutovers."""

from typing import Any, Callable, Dict, List, Optional, Tuple

from agent_memory.core.models import Fact
from agent_memory.core.protocols import EmbeddingProvider
from agent_memory.indexing.outbox import TransactionalOutbox


class OutboxWorker:
    """Processes indexing jobs from the transactional outbox with stale-write protection."""

    def __init__(
        self,
        outbox: TransactionalOutbox,
        embedding_provider: EmbeddingProvider,
        fetch_fact_fn: Optional[Callable[..., Optional[Fact]]] = None,
    ) -> None:
        """
        fetch_fact_fn is called as (memory_id) for jobs without a tenant, and as (memory_id, tenant_id) otherwise.
        processed_records is keyed by memory_id, or by (tenant_id, memory_id) for jobs with a tenant.
        """
        self.outbox = outbox
        self.embedding_provider = embedding_provider
        self.fetch_fact_fn = fetch_fact_fn
        self.processed_records: Dict[Any, Tuple[int, List[float]]] = {}

    async def process_batch(self, limit: int = 10, tenant_id: Optional[str] = None) -> int:
        """Claims and processes pending outbox tasks."""
        jobs = self.outbox.claim_pending(limit=limit, tenant_id=tenant_id)
        success_count = 0

        for job in jobs:
            try:
                # Stale worker protection: check canonical version if fetch function provided
                if self.fetch_fact_fn:
                    scope = (job.memory_id, job.tenant_id) if job.tenant_id else (job.memory_id,)
                    current_fact = self.fetch_fact_fn(*scope)
                    if current_fact and current_fact.revision > job.target_version:
                        # Skip stale indexing job so older revisions cannot overwrite newer ones
                        self.outbox.mark_completed(job.job_id, job.tenant_id)
                        continue

                # Generate embedding
                text_to_embed = f"Projection indexing for {job.memory_id}"
                batch = await self.embedding_provider.embed([text_to_embed], purpose="outbox_index")
                if not batch.vectors:
                    raise RuntimeError("Embedding provider returned empty vector")

                # Store projection
                current = self.outbox.get_job(job.job_id, job.tenant_id)
                if current and current.state == "dead_letter":
                    continue  # deleted while embedding: never store the projection
                key = (job.tenant_id, job.memory_id) if job.tenant_id else job.memory_id
                self.processed_records[key] = (job.target_version, batch.vectors[0])
                self.outbox.mark_completed(job.job_id, job.tenant_id)
                success_count += 1
            except Exception as e:
                self.outbox.mark_failed(job.job_id, str(e), job.tenant_id)

        return success_count


class EmbeddingMigrationEngine:
    """Orchestrates zero-downtime embedding model migrations with dual indexing and cutover."""

    def __init__(self, outbox: TransactionalOutbox) -> None:
        self.outbox = outbox
        self.active_projection = "vector_v1"
        self.projections: Dict[str, Dict[str, List[float]]] = {
            "vector_v1": {},
            "vector_v2": {},
        }

    async def backfill_parallel_index(
        self,
        new_projection_name: str,
        facts: List[Fact],
        new_embedder: EmbeddingProvider,
    ) -> int:
        """Backfills canonical facts into parallel projection index."""
        self.projections.setdefault(new_projection_name, {})
        texts = [f"{f.entity_id} {f.attribute}: {f.value_json}" for f in facts]
        batch = await new_embedder.embed(texts, purpose="migration_backfill")

        for f, vec in zip(facts, batch.vectors):
            self.projections[new_projection_name][f.fact_id] = vec

        return len(batch.vectors)

    def verify_and_cutover(
        self,
        target_projection: str,
        expected_count: int,
    ) -> bool:
        """Verifies record count parity before switching the active read projection."""
        indexed_count = len(self.projections.get(target_projection, {}))
        if indexed_count >= expected_count:
            self.active_projection = target_projection
            return True
        return False
