import asyncio

from agent_memory.consolidation.episodes import ConsolidationOp, EpisodeConsolidator
from agent_memory.core.models import Episode, Event
from agent_memory.evaluation.baselines_b2_b3 import (
    BaselineB2RollingSummary,
    BaselineB3SummaryChunkHybrid,
)
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.stm.summarizer import EpisodeSummarizer
from agent_memory.testing.fakes import FakeEmbeddingProvider, FakeLLMProvider


def test_structured_summary_generation():
    async def _run():
        llm = FakeLLMProvider(
            canned_response=(
                '{"decisions": ["Adopt PostgreSQL for L4"], '
                '"rationale": ["ACID compliance and pgvector"], '
                '"unresolved_work": ["Benchmark latency under 10k items"], '
                '"summary_text": "Agreed to use PostgreSQL for L4 storage."}'
            )
        )
        summarizer = EpisodeSummarizer(llm_provider=llm)

        events = [
            Event(
                event_id="e1",
                tenant_id="t1",
                user_id="u1",
                conversation_id="c1",
                ordinal=0,
                role="user",
                content="Which database should we pick for L4?",
                created_at="2026-11-23T10:00:00Z",
            ),
            Event(
                event_id="e2",
                tenant_id="t1",
                user_id="u1",
                conversation_id="c1",
                ordinal=1,
                role="assistant",
                content="Let's pick PostgreSQL for ACID compliance and pgvector support.",
                created_at="2026-11-23T10:00:05Z",
            ),
        ]

        summary = await summarizer.summarize_events(topic="Database Selection", events=events)
        assert summary.topic == "Database Selection"
        assert "Adopt PostgreSQL for L4" in summary.decisions
        assert "Benchmark latency under 10k items" in summary.unresolved_work
        assert summary.anchored_event_ids == ["e1", "e2"]

    asyncio.run(_run())


def test_episode_consolidation_operations():
    consolidator = EpisodeConsolidator()

    ep_base = Episode(
        episode_id="ep_001",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Choice",
        status="closed",
        source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 5}],
        summary_text="Initial decision: SQLite for L1.",
        created_at="2026-11-23T10:00:00Z",
    )

    # 1. ADD
    res_add = consolidator.consolidate(ep_base, [])
    assert res_add.operation == ConsolidationOp.ADD

    # 2. SKIP (duplicate source spans)
    ep_dup = Episode(
        episode_id="ep_new",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Choice",
        status="closed",
        source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 5}],
        summary_text="Different text, but same exact spans",
        created_at="2026-11-23T10:05:00Z",
    )
    res_skip = consolidator.consolidate(ep_dup, [ep_base])
    assert res_skip.operation == ConsolidationOp.SKIP

    # 3. REVISE (explicit ID correction)
    ep_rev = Episode(
        episode_id="ep_001",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Choice",
        status="closed",
        source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 5}],
        summary_text="Corrected: SQLite for L1-L3, PostgreSQL for L4.",
        created_at="2026-11-23T10:10:00Z",
    )
    res_rev = consolidator.consolidate(ep_rev, [ep_base])
    assert res_rev.operation == ConsolidationOp.REVISE
    assert res_rev.episode.summary_revision == 2

    # 4. MERGE (contiguous span in same conversation)
    ep_merge_candidate = Episode(
        episode_id="ep_002",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Choice",
        status="closed",
        source_spans=[{"conversation_id": "c1", "start_seq": 6, "end_seq": 10}],
        summary_text="Evaluated pgvector indexing parameters.",
        created_at="2026-11-23T10:15:00Z",
    )
    res_merge = consolidator.consolidate(ep_merge_candidate, [ep_base])
    assert res_merge.operation == ConsolidationOp.MERGE
    assert len(res_merge.episode.source_spans) == 2

    # 5. LINK (reopened topic across different conversation / ID)
    ep_link_candidate = Episode(
        episode_id="ep_003",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c2_later_session",
        topic="Database Choice",
        status="closed",
        source_spans=[{"conversation_id": "c2_later_session", "start_seq": 0, "end_seq": 4}],
        summary_text="Re-checking database compatibility.",
        created_at="2026-11-24T10:00:00Z",
    )
    res_link = consolidator.consolidate(ep_link_candidate, [ep_base])
    assert res_link.operation == ConsolidationOp.LINK
    assert "ep_001" in res_link.episode.links


def test_dual_indexing_and_depth_d3_fallback():
    async def _run():
        embedder = FakeEmbeddingProvider(dimension=16)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)

        # Raw event containing an exact rare identifier
        raw_event = Event(
            event_id="evt_rare_001",
            tenant_id="t_tenant",
            user_id="u1",
            conversation_id="c1",
            ordinal=3,
            role="assistant",
            content="Deployed build SHA commit_hash_99f2x to staging cluster.",
            created_at="2026-11-23T10:00:00Z",
        )
        dual_index.index_raw_event(raw_event)

        # Episode summary that omitted the exact hash
        episode = Episode(
            episode_id="ep_deploy_1",
            tenant_id="t_tenant",
            user_id="u1",
            conversation_id="c1",
            topic="Deployment to Staging",
            status="closed",
            source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 5}],
            summary_text="Deployment to staging was executed successfully.",
            created_at="2026-11-23T10:05:00Z",
        )
        await dual_index.index_episode(episode)

        # 1. Semantic search for deployment
        search_res = await dual_index.search_episodes(
            tenant_id="t_tenant",
            query="staging deployment status",
            k=1,
        )
        assert len(search_res) == 1
        assert search_res[0][0].episode_id == "ep_deploy_1"

        # 2. Depth D3 exact fallback recovers omitted identifier from original event
        fallback_res = dual_index.fallback_search_original_events(
            tenant_id="t_tenant",
            exact_token="commit_hash_99f2x",
        )
        assert len(fallback_res) == 1
        assert fallback_res[0].event_id == "evt_rare_001"
        assert "commit_hash_99f2x" in fallback_res[0].content

        # 3. Cross-tenant check: tenant B cannot find tenant A's event
        cross_res = dual_index.fallback_search_original_events(
            tenant_id="other_tenant",
            exact_token="commit_hash_99f2x",
        )
        assert len(cross_res) == 0

    asyncio.run(_run())


def test_baseline_b2_and_b3_runners():
    async def _run():
        llm = FakeLLMProvider(
            canned_response='{"decisions": [], "rationale": [], "unresolved_work": [], '
                            '"summary_text": "Rolling session recap."}'
        )
        summarizer = EpisodeSummarizer(llm_provider=llm)
        b2 = BaselineB2RollingSummary(summarizer=summarizer)

        events = [
            Event(
                event_id="e1",
                tenant_id="t1",
                user_id="u1",
                conversation_id="c1",
                ordinal=0,
                role="user",
                content="Turn 1",
                created_at="2026-11-23T10:00:00Z",
            )
        ]
        text = await b2.update(events)
        assert "Rolling session recap." in text

        # B3 hybrid search
        embedder = FakeEmbeddingProvider(dimension=8)
        dual_index = DualEpisodeIndex(embedding_provider=embedder)
        b3 = BaselineB3SummaryChunkHybrid(dual_index=dual_index)

        eps, evts = await b3.query(tenant_id="t1", query="test query")
        assert isinstance(eps, list)
        assert isinstance(evts, list)

    asyncio.run(_run())
