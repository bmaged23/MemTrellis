"""Embeddings are optional: no provider, or a failing provider, must not break indexing or search."""

import asyncio

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.models import Episode
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.testing.fakes import FakeEmbeddingProvider


def _ep(eid, text, tenant="t"):
    return Episode(episode_id=eid, tenant_id=tenant, user_id="u", conversation_id="c", topic="x",
                   status="closed", source_spans=[], summary_text=text, created_at="2026-11-27T00:00:00+00:00")


class _Broken(FakeEmbeddingProvider):
    async def embed(self, texts, *, purpose="test"):
        raise RuntimeError("provider down")


def test_engine_defaults_to_no_embedder_and_still_searches():
    eng = MemoryEngine()
    assert eng.embedding_provider is None
    asyncio.run(eng.dual_index.index_episode(_ep("e1", "We chose PostgreSQL for the billing database")))
    asyncio.run(eng.dual_index.index_episode(_ep("e2", "Planned the quarterly offsite agenda")))
    hits = asyncio.run(eng.dual_index.search_episodes("t", "which database for billing", k=2))
    assert hits[0][0].episode_id == "e1" and hits[0][1] > hits[1][1]


def test_lexical_search_is_tenant_scoped():
    idx = DualEpisodeIndex()
    asyncio.run(idx.index_episode(_ep("e1", "secret roadmap", tenant="A")))
    assert asyncio.run(idx.search_episodes("B", "secret roadmap")) == []


def test_failing_embedder_degrades_to_lexical_instead_of_raising():
    idx = DualEpisodeIndex(_Broken())
    asyncio.run(idx.index_episode(_ep("e1", "billing database decision")))
    hits = asyncio.run(idx.search_episodes("t", "billing database"))
    assert [h[0].episode_id for h in hits] == ["e1"]


def test_dense_search_still_used_when_embedder_present():
    emb = FakeEmbeddingProvider()
    idx = DualEpisodeIndex(emb)
    asyncio.run(idx.index_episode(_ep("e1", "exact text")))
    asyncio.run(idx.search_episodes("t", "exact text"))
    assert emb.call_count == 2  # one for the summary, one for the query
