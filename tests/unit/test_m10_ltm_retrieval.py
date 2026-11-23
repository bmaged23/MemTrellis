import pytest

from agent_memory.consolidation.relationships import RelationshipManager
from agent_memory.core.models import Episode, Fact, Relation
from agent_memory.evaluation.case_bench import MEMORY_CASE_BENCH_FIXTURES
from agent_memory.ltm.persistence import LTMStore
from agent_memory.ltm.retrieval import LTMRetriever


def test_ltm_retriever_aliases_and_graph_expansion():
    store = LTMStore(":memory:")
    rel_mgr = RelationshipManager()
    retriever = LTMRetriever(ltm_store=store, relationship_manager=rel_mgr)

    # 1. Fact 1: Postgres database
    fact_pg = Fact(
        fact_id="fact_pg_db",
        tenant_id="t1",
        user_id="u1",
        project_id="proj_x",
        entity_id="postgresql",
        attribute="version",
        value_json="16.2",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["e1"],
    )
    store.promote_fact(fact_pg)

    # 2. Fact 2: Connection pool depends on postgres
    fact_pool = Fact(
        fact_id="fact_pool_size",
        tenant_id="t1",
        user_id="u1",
        project_id="proj_x",
        entity_id="connection_pool",
        attribute="max_conns",
        value_json=50,
        claim_type="constraint",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["e2"],
    )
    store.promote_fact(fact_pool)

    # Link: connection_pool depends_on postgresql
    rel = Relation(
        relation_id="rel_pool_pg",
        tenant_id="t1",
        from_id="fact_pool_size",
        to_id="fact_pg_db",
        relation_type="depends_on",
        source_event_ids=["e2"],
        created_at="2026-11-23T10:00:00Z",
    )
    rel_mgr.add_relation(rel)

    # Query using alias "postgres"
    res = retriever.retrieve_with_expansion(
        tenant_id="t1",
        query="what is our postgres setup?",
        project_id="proj_x",
        expand_graph=True,
    )

    fact_ids = [f.fact_id for f in res.facts]
    assert "fact_pg_db" in fact_ids
    assert "fact_pool_size" in fact_ids  # Graph expansion pulled dependent fact

    # Verify explanations
    assert len(res.explanations) == 2
    pg_exp = [e for e in res.explanations if e.record_id == "fact_pg_db"][0]
    assert pg_exp.match_strategy == "exact_token_match"
    assert pg_exp.relation_hops == 0

    dep_exp = [e for e in res.explanations if e.record_id == "fact_pool_size"][0]
    assert dep_exp.match_strategy == "graph_expansion_depends_on"
    assert dep_exp.relation_hops == 1


def test_ambiguous_query_rewriting():
    retriever = LTMRetriever(ltm_store=LTMStore(":memory:"))
    rewritten, reason = retriever.rewrite_query(
        query="What is its port configuration?",
        active_project_id="proj_demo",
        recent_subject="payment_service",
    )
    assert rewritten == "What is payment_service port configuration?"
    assert "payment_service" in reason


def test_memory_case_bench_fixtures():
    # Verify synthetic benchmark fixtures
    assert len(MEMORY_CASE_BENCH_FIXTURES) >= 3

    # Test TIME-01 fixture
    time_fixture = [f for f in MEMORY_CASE_BENCH_FIXTURES if f.case_id == "TIME-01"][0]
    assert time_fixture.category == "temporal"
    assert time_fixture.expected_value == "sqlite"

    # Test REL-01 fixture
    rel_fixture = [f for f in MEMORY_CASE_BENCH_FIXTURES if f.case_id == "REL-01"][0]
    assert rel_fixture.category == "relational"
    assert "fact_auth_svc" in rel_fixture.expected_fact_ids
    assert "fact_jwt_ttl" in rel_fixture.expected_fact_ids

    # Test MS-01 fixture
    ms_fixture = [f for f in MEMORY_CASE_BENCH_FIXTURES if f.case_id == "MS-01"][0]
    assert ms_fixture.category == "multi_session"
    assert ms_fixture.expected_value == 9000
