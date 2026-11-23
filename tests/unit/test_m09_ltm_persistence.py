import pytest

from agent_memory.core.models import Episode, Fact
from agent_memory.ltm.persistence import LTMStore
from agent_memory.ltm.promotion_router import LTMPromotionDecision, LTMPromotionRouter


def test_ltm_promotion_router_decisions():
    router = LTMPromotionRouter(policy="evidence_based")

    # 1. Confirmed explicit decision with evidence -> PROMOTE_DURABLE
    fact_decision = Fact(
        fact_id="fact_01",
        tenant_id="t1",
        user_id="u1",
        entity_id="cache",
        attribute="backend",
        value_json="redis",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["evt_01"],
    )
    dec_durable, _ = router.evaluate_fact(fact_decision)
    assert dec_durable == LTMPromotionDecision.PROMOTE_DURABLE

    # 2. Tentative plan -> KEEP_TRANSIENT
    fact_tentative = Fact(
        fact_id="fact_02",
        tenant_id="t1",
        user_id="u1",
        entity_id="cache",
        attribute="cluster_mode",
        value_json=True,
        claim_type="tentative_plan",
        assertion_status="tentative",
        lifecycle="candidate",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["evt_02"],
    )
    dec_transient, _ = router.evaluate_fact(fact_tentative)
    assert dec_transient == LTMPromotionDecision.KEEP_TRANSIENT

    # 3. Expired fact -> EXPIRE
    fact_expired = Fact(
        fact_id="fact_03",
        tenant_id="t1",
        user_id="u1",
        entity_id="token",
        attribute="temporary_auth",
        value_json="xyz",
        claim_type="state",
        assertion_status="confirmed",
        lifecycle="active_transient",
        observed_at="2026-11-20T10:00:00Z",
        valid_to="2026-11-21T00:00:00Z",
        revision=1,
        source_event_ids=["evt_03"],
    )
    dec_expire, _ = router.evaluate_fact(fact_expired, current_time_iso="2026-11-23T10:00:00Z")
    assert dec_expire == LTMPromotionDecision.EXPIRE

    # 4. Missing source evidence -> REJECT
    fact_no_source = Fact(
        fact_id="fact_04",
        tenant_id="t1",
        user_id="u1",
        entity_id="unknown",
        attribute="setting",
        value_json=123,
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="candidate",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=[],
    )
    dec_reject, _ = router.evaluate_fact(fact_no_source)
    assert dec_reject == LTMPromotionDecision.REJECT


def test_ltm_store_cross_conversation_and_scoping():
    store = LTMStore(":memory:")

    # Ingest fact under proj_alpha
    fact_alpha = Fact(
        fact_id="fact_alpha_v1",
        tenant_id="tenant_main",
        user_id="user_1",
        project_id="proj_alpha",
        entity_id="framework",
        attribute="frontend",
        value_json="Next.js",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["evt_alpha_01"],
    )
    store.promote_fact(fact_alpha)

    # Ingest fact under proj_beta
    fact_beta = Fact(
        fact_id="fact_beta_v1",
        tenant_id="tenant_main",
        user_id="user_1",
        project_id="proj_beta",
        entity_id="framework",
        attribute="frontend",
        value_json="SvelteKit",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["evt_beta_01"],
    )
    store.promote_fact(fact_beta)

    # Cross-conversation query in proj_alpha
    alpha_facts = store.query_durable_facts(tenant_id="tenant_main", project_id="proj_alpha")
    assert len(alpha_facts) == 1
    assert alpha_facts[0].value_json == "Next.js"

    # Cross-conversation query in proj_beta
    beta_facts = store.query_durable_facts(tenant_id="tenant_main", project_id="proj_beta")
    assert len(beta_facts) == 1
    assert beta_facts[0].value_json == "SvelteKit"

    # Cross-tenant check: other_tenant sees nothing
    cross_tenant_facts = store.query_durable_facts(tenant_id="other_tenant", project_id="proj_alpha")
    assert len(cross_tenant_facts) == 0


def test_ltm_superseding_and_read_your_writes():
    store = LTMStore(":memory:")

    # Initial decision
    f_v1 = Fact(
        fact_id="fact_db_v1",
        tenant_id="t1",
        user_id="u1",
        project_id="p1",
        entity_id="database",
        attribute="engine",
        value_json="MySQL",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["e1"],
    )
    store.promote_fact(f_v1)

    # Acknowledged correction in later turn -> Supersedes v1
    f_v2 = Fact(
        fact_id="fact_db_v2",
        tenant_id="t1",
        user_id="u1",
        project_id="p1",
        entity_id="database",
        attribute="engine",
        value_json="PostgreSQL",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T11:00:00Z",
        revision=2,
        supersedes_id="fact_db_v1",
        source_event_ids=["e2"],
    )
    store.promote_fact(f_v2)

    active = store.query_durable_facts(tenant_id="t1", project_id="p1", entity_id="database")
    assert len(active) == 1
    assert active[0].revision == 2
    assert active[0].value_json == "PostgreSQL"


def test_ltm_export_delete_and_provenance_audit():
    store = LTMStore(":memory:")

    fact = Fact(
        fact_id="fact_audit_1",
        tenant_id="t_audit",
        user_id="u1",
        project_id="proj_audit",
        entity_id="service",
        attribute="name",
        value_json="AuthService",
        claim_type="explicit_decision",
        assertion_status="confirmed",
        lifecycle="active_durable",
        observed_at="2026-11-23T10:00:00Z",
        revision=1,
        source_event_ids=["evt_audit_01"],
    )
    store.promote_fact(fact)

    # 1. Export scope
    exported = store.export_scope(tenant_id="t_audit", project_id="proj_audit")
    assert exported["project_id"] == "proj_audit"
    assert len(exported["facts"]) == 1
    assert exported["facts"][0]["fact_id"] == "fact_audit_1"

    # 2. Audit provenance with known events
    orphans = store.audit_provenance(tenant_id="t_audit", known_event_ids={"evt_audit_01"})
    assert len(orphans) == 0

    # Audit with missing event flags the orphan fact
    orphans_missing = store.audit_provenance(tenant_id="t_audit", known_event_ids={"different_event"})
    assert len(orphans_missing) == 1
    assert orphans_missing[0] == "fact_audit_1"

    # 3. Delete scope
    deleted_count = store.delete_scope(tenant_id="t_audit", project_id="proj_audit")
    assert deleted_count >= 1

    # Deleted records must be immediately unqueryable
    remaining = store.query_durable_facts(tenant_id="t_audit", project_id="proj_audit")
    assert len(remaining) == 0
