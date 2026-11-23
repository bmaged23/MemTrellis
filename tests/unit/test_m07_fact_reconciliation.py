import pytest

from agent_memory.consolidation.facts import (
    FactReconciliationOp,
    FactReconciler,
)
from agent_memory.consolidation.relationships import RelationshipManager
from agent_memory.core.models import Fact, Relation
from agent_memory.storage.fact_store import SQLiteFactStore
from agent_memory.stm.fact_extractor import FactCandidate


def test_fact_reconciliation_operations():
    reconciler = FactReconciler()

    # 1. ADD novel candidate
    cand1 = FactCandidate(
        entity_id="retrieval_db",
        attribute="engine",
        value_json="postgres",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        source_event_ids=["evt_1"],
    )
    res_add = reconciler.reconcile_candidate(
        candidate=cand1,
        existing_facts=[],
        tenant_id="t1",
        user_id="u1",
        observed_at="2026-11-23T10:00:00Z",
    )
    assert res_add.operation == FactReconciliationOp.ADD
    assert res_add.fact.revision == 1
    assert res_add.fact.lifecycle == "active_durable"

    # 2. SKIP duplicate candidate
    res_skip = reconciler.reconcile_candidate(
        candidate=cand1,
        existing_facts=[res_add.fact],
        tenant_id="t1",
        user_id="u1",
        observed_at="2026-11-23T10:05:00Z",
    )
    assert res_skip.operation == FactReconciliationOp.SKIP

    # 3. Tentative proposal vs confirmed fact -> REVIEW (No silent overwrite!)
    cand_tentative = FactCandidate(
        entity_id="retrieval_db",
        attribute="engine",
        value_json="qdrant",
        claim_type="tentative_plan",
        assertion_status="tentative",
        source_event_ids=["evt_2"],
    )
    res_review = reconciler.reconcile_candidate(
        candidate=cand_tentative,
        existing_facts=[res_add.fact],
        tenant_id="t1",
        user_id="u1",
        observed_at="2026-11-23T10:10:00Z",
    )
    assert res_review.operation == FactReconciliationOp.REVIEW
    assert res_review.fact.lifecycle == "needs_review"

    # 4. Explicit confirmed update -> SUPERSEDE
    cand_update = FactCandidate(
        entity_id="retrieval_db",
        attribute="engine",
        value_json="qdrant",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        source_event_ids=["evt_3"],
    )
    res_super = reconciler.reconcile_candidate(
        candidate=cand_update,
        existing_facts=[res_add.fact],
        tenant_id="t1",
        user_id="u1",
        observed_at="2026-11-23T10:15:00Z",
        dependent_fact_ids=["fact_index_config_v1"],
    )
    assert res_super.operation == FactReconciliationOp.SUPERSEDE
    assert res_super.fact.revision == 2
    assert res_super.fact.supersedes_id == res_add.fact.fact_id
    assert "fact_index_config_v1" in res_super.affected_dependent_ids


def test_relationship_manager_and_dependency_traversal():
    rel_mgr = RelationshipManager()

    # fact_vector_index depends_on fact_database
    rel = Relation(
        relation_id="rel_01",
        tenant_id="t1",
        from_id="fact_vector_index",
        to_id="fact_database",
        relation_type="depends_on",
        source_event_ids=["evt_01"],
        created_at="2026-11-23T10:00:00Z",
    )
    rel_mgr.add_relation(rel)

    # fact_search_pipeline depends_on fact_vector_index (transitive)
    rel_transitive = Relation(
        relation_id="rel_02",
        tenant_id="t1",
        from_id="fact_search_pipeline",
        to_id="fact_vector_index",
        relation_type="depends_on",
        source_event_ids=["evt_02"],
        created_at="2026-11-23T10:00:01Z",
    )
    rel_mgr.add_relation(rel_transitive)

    # When fact_database is modified, both fact_vector_index and fact_search_pipeline are affected
    dependents = rel_mgr.get_dependents("fact_database")
    assert "fact_vector_index" in dependents
    assert "fact_search_pipeline" in dependents


def test_sqlite_fact_store_versioning_and_point_in_time():
    store = SQLiteFactStore(":memory:")

    # Version 1 at 10:00
    fact_v1 = Fact(
        fact_id="fact_db_v1",
        tenant_id="tenant_a",
        user_id="u1",
        entity_id="backend_db",
        attribute="engine",
        value_json="SQLite",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["e1"],
    )
    store.commit_fact(fact_v1)

    # Version 2 at 12:00
    fact_v2 = Fact(
        fact_id="fact_db_v2",
        tenant_id="tenant_a",
        user_id="u1",
        entity_id="backend_db",
        attribute="engine",
        value_json="PostgreSQL",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T12:00:00Z",
        revision=2,
        supersedes_id="fact_db_v1",
        source_event_ids=["e2"],
    )
    store.commit_fact(fact_v2)

    # Point-in-time query as of 11:00: must return SQLite (v1)
    as_of_11 = store.get_fact_as_of("tenant_a", "backend_db", "engine", "2026-11-23T11:00:00Z")
    assert as_of_11 is not None
    assert as_of_11.revision == 1
    assert as_of_11.value_json == "SQLite"

    # Point-in-time query as of 13:00: must return PostgreSQL (v2)
    as_of_13 = store.get_fact_as_of("tenant_a", "backend_db", "engine", "2026-11-23T13:00:00Z")
    assert as_of_13 is not None
    assert as_of_13.revision == 2
    assert as_of_13.value_json == "PostgreSQL"

    # Active facts list: only v2 should be returned (v1 is superseded)
    active_facts = store.get_active_facts("tenant_a")
    assert len(active_facts) == 1
    assert active_facts[0].fact_id == "fact_db_v2"

    # Cross-tenant check: tenant_b cannot read tenant_a's facts
    assert len(store.get_active_facts("tenant_b")) == 0
