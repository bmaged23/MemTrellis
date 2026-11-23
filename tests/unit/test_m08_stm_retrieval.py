import asyncio
import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.budget import TokenBudgetConfig
from agent_memory.core.models import Episode, Event, Fact
from agent_memory.retrieval.context_builder import UnifiedSTMContextBuilder
from agent_memory.stm.fact_extractor import FactCandidate
from agent_memory.stm.retrieval_router import STMRetrievalBranch, STMRetrievalRouter
from agent_memory.testing.fakes import FakeTokenCounter


def test_stm_retrieval_router_decisions():
    router = STMRetrievalRouter()

    # 1. Chitchat -> NEITHER
    b1, d1, _ = router.route_query("hello friend")
    assert b1 == STMRetrievalBranch.NEITHER
    assert d1 == "D1"

    # 2. Current setting -> FACTS_ONLY
    b2, d2, _ = router.route_query("what is the current database setting?")
    assert b2 == STMRetrievalBranch.FACTS_ONLY
    assert d2 == "D1"

    # 3. Decision rationale -> BOTH
    b3, d3, _ = router.route_query("why did we choose PostgreSQL?")
    assert b3 == STMRetrievalBranch.BOTH
    assert d3 == "D2"

    # 4. Recap -> SUMMARIES_ONLY
    b4, d4, _ = router.route_query("please summarize what happened earlier")
    assert b4 == STMRetrievalBranch.SUMMARIES_ONLY
    assert d4 == "D2"

    # 5. Exact quote / code -> Depth D3 fallback
    b5, d5, _ = router.route_query("what exactly did I say about the port?")
    assert b5 == STMRetrievalBranch.FACTS_ONLY
    assert d5 == "D3"


def test_unified_context_builder_budget_and_protection():
    counter = FakeTokenCounter()
    budget = TokenBudgetConfig(
        max_context_tokens=150,
        reserved_system_tokens=20,
        reserved_output_tokens=30,
        reserved_state_tokens=20,
    )
    builder = UnifiedSTMContextBuilder(token_counter=counter, budget_config=budget)

    active_facts = [
        Fact(
            fact_id="fact_db",
            tenant_id="t1",
            user_id="u1",
            entity_id="database",
            attribute="engine",
            value_json="PostgreSQL",
            claim_type="explicit_decision",
            assertion_status="confirmed",
            lifecycle="active_durable",
            observed_at="2026-11-23T10:00:00Z",
            revision=1,
            source_event_ids=["e1"],
        )
    ]

    episodes = [
        Episode(
            episode_id="ep_01",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            topic="DB Selection",
            status="closed",
            source_spans=[{"conversation_id": "c1", "start_seq": 0, "end_seq": 2}],
            summary_text="Discussed and selected PostgreSQL.",
            created_at="2026-11-23T10:05:00Z",
        )
    ]

    events = [
        Event(
            event_id="e_rec",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=3,
            role="user",
            content="Can we proceed with the migration script?",
            created_at="2026-11-23T10:10:00Z",
        )
    ]

    messages, manifest = builder.build_prompt_context(
        recent_events=events,
        active_facts=active_facts,
        episodes=episodes,
        fallback_events=[],
        system_instruction="You are a senior backend engineer.",
        mandatory_constraints=["Python 3.10+ only", "Strict tenant isolation"],
    )

    # Budget assertion
    assert manifest.used_tokens + budget.reserved_output_tokens <= budget.max_context_tokens
    # System instruction present
    assert any("senior backend engineer" in m["content"] for m in messages)
    # Mandatory constraints present
    assert any("Strict tenant isolation" in m["content"] for m in messages)
    # Active facts present
    assert any("database.engine" in m["content"] for m in messages)


def test_memory_engine_end_to_end_retrieval_and_context():
    async def _run():
        engine = MemoryEngine()
        try:
            # 1. Ingest events
            evt1 = engine.ingest(
                tenant_id="tenant_x",
                user_id="u1",
                conversation_id="c_arch",
                role="user",
                content="Our port config is port_code_8088.",
            )
            evt2 = engine.ingest(
                tenant_id="tenant_x",
                user_id="u1",
                conversation_id="c_arch",
                role="assistant",
                content="Port config 8088 noted.",
            )

            # 2. Commit a structured fact
            cand = FactCandidate(
                entity_id="server_config",
                attribute="port",
                value_json=8088,
                claim_type="constraint",
                assertion_status="confirmed",
                source_event_ids=[evt1.event_id],
            )
            engine.commit_fact_candidate(
                tenant_id="tenant_x",
                user_id="u1",
                candidate=cand,
                conversation_id="c_arch",
            )

            # 3. Retrieve for current setting query
            ret_facts = await engine.retrieve(
                tenant_id="tenant_x",
                query="what is the current server configuration?",
            )
            assert ret_facts["branch"] == STMRetrievalBranch.FACTS_ONLY
            assert len(ret_facts["facts"]) == 1
            assert ret_facts["facts"][0].entity_id == "server_config"
            assert ret_facts["facts"][0].value_json == 8088

            # 4. Retrieve for exact quote query (D3 fallback)
            ret_exact = await engine.retrieve(
                tenant_id="tenant_x",
                query="what exactly did I say about port_code_8088?",
            )
            assert ret_exact["depth"] == "D3"
            assert len(ret_exact["fallback_events"]) >= 1
            assert "port_code_8088" in ret_exact["fallback_events"][0].content

            # 5. Build prompt context end-to-end
            messages, manifest = await engine.build_context(
                tenant_id="tenant_x",
                conversation_id="c_arch",
                query="what is the current server configuration?",
                system_instruction="System prompt",
                mandatory_constraints=["Zero downtime deployment"],
            )
            assert len(messages) >= 3
            assert any("<active_facts>" in m["content"] for m in messages)
            assert any("<mandatory_constraints>" in m["content"] for m in messages)
        finally:
            engine.close()

    asyncio.run(_run())
