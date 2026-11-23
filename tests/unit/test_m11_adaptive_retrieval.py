import asyncio
import pytest

from agent_memory.core.models import Episode, Event, Fact
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.ltm.persistence import LTMStore
from agent_memory.retrieval.adaptive_router import (
    AdaptiveRetriever,
    RetrievalStage,
)
from agent_memory.testing.fakes import FakeEmbeddingProvider


def test_adaptive_fast_path_early_exit():
    async def _run():
        store = LTMStore(":memory:")
        embedder = FakeEmbeddingProvider(dimension=8)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)
        retriever = AdaptiveRetriever(ltm_store=store, dual_index=dual_index)

        # Ingest durable fact
        fact = Fact(
            fact_id="fact_db_1",
            tenant_id="t1",
            user_id="u1",
            project_id="p1",
            entity_id="database",
            attribute="engine",
            value_json="postgres",
            claim_type="explicit_decision",
            assertion_status="confirmed",
            lifecycle="active_durable",
            observed_at="2026-11-23T10:00:00Z",
            revision=1,
            source_event_ids=["e1"],
        )
        store.promote_fact(fact)

        # Query matching exact entity and attribute
        res = await retriever.retrieve_adaptive(
            tenant_id="t1",
            query="what is our database engine?",
            project_id="p1",
        )

        # Must exit at FAST_PATH_EXACT without calling embedding search
        assert res.stage_reached == RetrievalStage.FAST_PATH_EXACT
        assert len(res.facts) == 1
        assert res.facts[0].value_json == "postgres"
        assert res.abstain is False
        assert len(res.counterfactual_traces) >= 2
        assert res.counterfactual_traces[0].selected is True
        assert res.counterfactual_traces[1].selected is False

    asyncio.run(_run())


def test_adaptive_evidence_escalation():
    async def _run():
        store = LTMStore(":memory:")
        embedder = FakeEmbeddingProvider(dimension=8)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)
        retriever = AdaptiveRetriever(ltm_store=store, dual_index=dual_index)

        # Index an event with a specific commit hash
        evt = Event(
            event_id="e_hash_1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="assistant",
            content="Release deployed under commit hash release_hash_4492a",
            created_at="2026-11-23T10:00:00Z",
        )
        dual_index.index_raw_event(evt)

        # Index episode summary
        ep = Episode(
            episode_id="ep_rel_1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            topic="Production Release",
            status="closed",
            source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 1}],
            summary_text="Completed production release deployment.",
            created_at="2026-11-23T10:05:00Z",
        )
        await dual_index.index_episode(ep)

        # Query requesting exact commit hash
        res = await retriever.retrieve_adaptive(
            tenant_id="t1",
            query="what was the exact commit hash for release?",
            project_id="p1",
        )

        assert res.stage_reached == RetrievalStage.EVIDENCE_ESCALATION
        assert len(res.fallback_events) >= 1
        assert "release_hash_4492a" in res.fallback_events[0].content

    asyncio.run(_run())


def test_adaptive_abstention_on_inadequate_evidence():
    async def _run():
        store = LTMStore(":memory:")
        embedder = FakeEmbeddingProvider(dimension=8)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)
        # Higher threshold to ensure abstention trigger
        retriever = AdaptiveRetriever(ltm_store=store, dual_index=dual_index, abstention_threshold=0.99)

        # Empty index query
        res = await retriever.retrieve_adaptive(
            tenant_id="t1",
            query="unrelated alien space travel coordinates",
            project_id="p1",
        )

        assert res.stage_reached == RetrievalStage.ABSTAIN
        assert res.abstain is True
        assert "No memory record met minimum relevance" in res.abstain_reason

    asyncio.run(_run())


def test_ablation_bypass_routing():
    async def _run():
        store = LTMStore(":memory:")
        embedder = FakeEmbeddingProvider(dimension=8)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)
        retriever = AdaptiveRetriever(ltm_store=store, dual_index=dual_index)

        fact = Fact(
            fact_id="fact_db_1",
            tenant_id="t1",
            user_id="u1",
            project_id="p1",
            entity_id="database",
            attribute="engine",
            value_json="postgres",
            claim_type="explicit_decision",
            assertion_status="confirmed",
            lifecycle="active_durable",
            observed_at="2026-11-23T10:00:00Z",
            revision=1,
            source_event_ids=["e1"],
        )
        store.promote_fact(fact)

        # Index an episode
        ep = Episode(
            episode_id="ep_01",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            topic="Database Architecture",
            status="closed",
            source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 1}],
            summary_text="PostgreSQL database selection.",
            created_at="2026-11-23T10:00:00Z",
        )
        await dual_index.index_episode(ep)

        # With bypass_routing=True, fast-path is bypassed to execute full hybrid search
        res = await retriever.retrieve_adaptive(
            tenant_id="t1",
            query="database engine",
            project_id="p1",
            bypass_routing=True,
        )

        assert res.stage_reached == RetrievalStage.HYBRID_RRF
        assert len(res.episodes) >= 1

    asyncio.run(_run())
