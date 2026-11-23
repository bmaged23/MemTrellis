import asyncio
import pytest

from agent_memory.core.models import Event
from agent_memory.stm.fact_extractor import (
    FactCandidate,
    StructuredFactExtractor,
    evaluate_extraction_metrics,
)
from agent_memory.stm.fact_router import FactIndexingAction, FactIndexingRouter
from agent_memory.testing.fakes import FakeLLMProvider


def test_fact_indexing_router_decisions():
    router = FactIndexingRouter(token_threshold=1000)

    # 1. Chitchat -> NO_OP
    e_greet = Event(
        event_id="e1",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        ordinal=0,
        role="user",
        content="hello there",
        created_at="2026-11-23T10:00:00Z",
    )
    act_greet, _ = router.route_turn(e_greet)
    assert act_greet == FactIndexingAction.NO_OP

    # 2. Explicit decision -> EXTRACT_AND_RECONCILE
    e_decision = Event(
        event_id="e2",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        ordinal=1,
        role="user",
        content="Let's decide to use PostgreSQL for LTM storage.",
        created_at="2026-11-23T10:00:01Z",
    )
    act_dec, _ = router.route_turn(e_decision)
    assert act_dec == FactIndexingAction.EXTRACT_AND_RECONCILE

    # 3. Task completion -> FLUSH_CANDIDATES
    act_flush, _ = router.route_turn(e_greet, is_task_complete=True)
    assert act_flush == FactIndexingAction.FLUSH_CANDIDATES

    # 4. Token threshold reached -> PRE_COMPACTION_REVIEW
    act_compact, _ = router.route_turn(e_greet, conversation_tokens=1200)
    assert act_compact == FactIndexingAction.PRE_COMPACTION_REVIEW


def test_fact_extractor_and_normalization():
    async def _run():
        canned_llm_json = """
        {
            "facts": [
                {
                    "entity": "Vector Database",
                    "attribute": "Engine Provider",
                    "value": "Qdrant",
                    "claim_type": "explicit_decision",
                    "is_confirmed": true
                },
                {
                    "entity": "Embedding Model",
                    "attribute": "Dimension Size",
                    "value": 1536,
                    "claim_type": "state",
                    "is_confirmed": false
                }
            ]
        }
        """
        llm = FakeLLMProvider(canned_response=canned_llm_json)
        extractor = StructuredFactExtractor(llm_provider=llm)

        events = [
            Event(
                event_id="evt_01",
                tenant_id="t1",
                user_id="u1",
                conversation_id="c1",
                ordinal=0,
                role="user",
                content="We selected Qdrant as the vector database with 1536 dim embeddings maybe.",
                created_at="2026-11-23T10:00:00Z",
            )
        ]

        candidates = await extractor.extract_candidates(
            tenant_id="t1",
            user_id="u1",
            events=events,
        )

        assert len(candidates) == 2

        # Verify normalization: snake_case lowercase
        f1 = candidates[0]
        assert f1.entity_id == "vector_database"
        assert f1.attribute == "engine_provider"
        assert f1.value_json == "Qdrant"
        assert f1.assertion_status == "confirmed"
        assert f1.source_event_ids == ["evt_01"]

        # Verify tentative assertion status
        f2 = candidates[1]
        assert f2.entity_id == "embedding_model"
        assert f2.attribute == "dimension_size"
        assert f2.value_json == 1536
        assert f2.assertion_status == "tentative"
        assert f2.confidence < 1.0

    asyncio.run(_run())


def test_extraction_precision_recall_metrics():
    gold = [
        FactCandidate(
            entity_id="database",
            attribute="backend",
            value_json="postgres",
            claim_type="explicit_decision",
            assertion_status="confirmed",
            source_event_ids=["e1"],
        ),
        FactCandidate(
            entity_id="cache",
            attribute="ttl",
            value_json=3600,
            claim_type="constraint",
            assertion_status="confirmed",
            source_event_ids=["e2"],
        ),
    ]

    predicted = [
        FactCandidate(
            entity_id="database",
            attribute="backend",
            value_json="postgres",
            claim_type="explicit_decision",
            assertion_status="confirmed",
            source_event_ids=["e1"],
        ),
        FactCandidate(
            entity_id="cache",
            attribute="ttl",
            value_json=3600,
            claim_type="constraint",
            assertion_status="confirmed",
            source_event_ids=["e2"],
        ),
    ]

    metrics = evaluate_extraction_metrics(predicted, gold)
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["f1"] == 1.0


def test_rule_based_extraction_fallback():
    extractor = StructuredFactExtractor(llm_provider=FakeLLMProvider())
    events = [
        Event(
            event_id="e_rule_1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Please use Redis for session caching.",
            created_at="2026-11-23T10:00:00Z",
        )
    ]

    candidates = extractor._extract_rule_fallback(events)
    assert len(candidates) == 1
    assert candidates[0].entity_id == "session_caching"
    assert candidates[0].value_json == "Redis"
    assert candidates[0].source_event_ids == ["e_rule_1"]
