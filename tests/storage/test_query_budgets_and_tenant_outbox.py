"""Query budgets are enforced, and the index outbox keeps tenants apart."""

import asyncio
import sqlite3

from agent_memory.core.models import Episode, Event
from agent_memory.indexing.outbox import TransactionalOutbox
from agent_memory.indexing.outbox_worker import OutboxWorker
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.ltm.persistence import LTMStore
from agent_memory.retrieval.adaptive_router import AdaptiveRetriever, QueryBudget, RetrievalStage
from agent_memory.security.deletion_propagator import DeletionPropagator
from agent_memory.testing.fakes import FakeEmbeddingProvider


class _Slow(FakeEmbeddingProvider):
    async def embed(self, texts, *, purpose="test"):
        if purpose == "search_query":
            await asyncio.sleep(5)
        return await super().embed(texts, purpose=purpose)


def _retriever(embedder=None, texts=("billing database decision",), **kw):
    index = DualEpisodeIndex(embedder)
    for i, text in enumerate(texts):
        asyncio.run(index.index_episode(Episode(f"e{i}", "t", "u", "c", "x", "closed", [], text, "now")))
    return AdaptiveRetriever(LTMStore(), index, abstention_threshold=0.0, **kw)


def _run(retriever, query="billing database", budget=None):
    return asyncio.run(retriever.retrieve_adaptive("t", query, budget=budget))


def test_no_budget_means_no_limits():
    out = _run(_retriever(texts=["word " * 6000]))
    assert out.limits_hit == [] and len(out.episodes) == 1 and out.used_tokens > 4000


def test_token_limit_drops_whole_items_and_reports_them():
    out = _run(_retriever(texts=["billing " * 40, "billing database " * 20, "billing note"]),
               budget=QueryBudget(max_tokens=60))
    assert out.used_tokens <= 60 and out.limits_hit == ["tokens"] and out.omitted_ids and out.episodes


def test_slow_embedding_falls_back_to_keywords_within_the_time_limit():
    out = _run(_retriever(_Slow()), budget=QueryBudget(max_latency_ms=50))
    assert out.limits_hit == ["latency"] and out.episodes and out.execution_time_ms < 1000


def test_spent_time_skips_escalation():
    retriever = _retriever(_Slow())
    retriever.dual_index.index_raw_event(Event("v", "t", "u", "c", 0, "user", "now", content="billing exact"))
    out = _run(retriever, "exact billing", QueryBudget(max_latency_ms=20))
    assert out.stage_reached == RetrievalStage.HYBRID_RRF and out.fallback_events == []


def test_cost_limit_skips_the_embedding_call():
    embedder = FakeEmbeddingProvider()
    retriever = _retriever(embedder, usd_per_1k_embedding_tokens=100.0)
    before = embedder.call_count
    out = _run(retriever, budget=QueryBudget(max_cost_usd=0.001))
    assert out.limits_hit == ["cost"] and embedder.call_count == before and out.episodes


def test_evidence_messages_are_not_duplicated():
    retriever = _retriever()
    retriever.dual_index.index_raw_event(Event("v", "t", "u", "c", 0, "user", "now", content="exact billing hash"))
    out = _run(retriever, "exact billing hash")
    assert [e.event_id for e in out.fallback_events] == ["v"]


def _job(outbox, tenant, job="j", memory="m"):
    outbox.enqueue(job, memory, "fact", "vector_v1", 1, tenant_id=tenant)


def test_tenants_can_share_ids_and_work_is_scoped():
    outbox = TransactionalOutbox()
    _job(outbox, "A")
    _job(outbox, "B")
    worker = OutboxWorker(outbox, FakeEmbeddingProvider())
    assert asyncio.run(worker.process_batch(tenant_id="A")) == 1
    assert outbox.get_job("j", "A").state == "completed" and outbox.get_job("j", "B").state == "pending"
    asyncio.run(worker.process_batch())
    assert set(worker.processed_records) == {("A", "m"), ("B", "m")}


def test_deletion_cancels_only_that_tenants_jobs():
    outbox = TransactionalOutbox()
    _job(outbox, "A")
    _job(outbox, "B")
    DeletionPropagator(outbox=outbox).delete("m", "B")
    assert outbox.get_job("j", "A").state == "pending" and outbox.get_job("j", "B").state == "dead_letter"


def test_deletion_during_processing_wins():
    outbox = TransactionalOutbox()
    _job(outbox, "A")

    class Deleting(FakeEmbeddingProvider):
        async def embed(self, texts, *, purpose="test"):
            outbox.cancel_by_memory_id("m", tenant_id="A")
            return await super().embed(texts, purpose=purpose)

    worker = OutboxWorker(outbox, Deleting())
    assert asyncio.run(worker.process_batch()) == 0
    assert worker.processed_records == {} and outbox.get_job("j", "A").state == "dead_letter"


def test_old_outbox_table_is_upgraded(tmp_path):
    db = str(tmp_path / "old.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE index_outbox (job_id TEXT PRIMARY KEY, memory_id TEXT NOT NULL, memory_type TEXT NOT "
                "NULL, projection_name TEXT NOT NULL, target_version INTEGER NOT NULL, state TEXT NOT NULL, attempts "
                "INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3, last_error TEXT, created_at "
                "TEXT NOT NULL)")
    con.execute("INSERT INTO index_outbox VALUES ('old','m','fact','p',1,'pending',0,3,NULL,'now')")
    con.commit()
    con.close()
    outbox = TransactionalOutbox(db)
    _job(outbox, "A", job="new")
    assert outbox.get_job("old").tenant_id == "" and len(outbox.claim_pending()) == 2
    outbox.close()
