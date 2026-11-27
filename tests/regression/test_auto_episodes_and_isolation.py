"""Automatic episode indexing, and tenant isolation of IDs and index deletion."""

import asyncio

from agent_memory.api.engine import MemoryEngine
from agent_memory.ltm.persistence import LTMStore
from agent_memory.security.deletion_propagator import DeletionPropagator
from agent_memory.stm.fact_extractor import FactCandidate
from agent_memory.testing.fakes import FakeLLMProvider


def _say(eng, text, tenant="t", conv="c", **kw):
    return eng.ingest(tenant, "u", conv, "user", text, **kw)


def _search(eng, query, tenant="t"):
    return asyncio.run(eng.retrieve(tenant, query))["episodes"]


def test_full_episodes_are_indexed_automatically_on_search():
    eng = MemoryEngine(episode_token_threshold=10)
    _say(eng, "We chose PostgreSQL as the billing database after a long review of the options")
    hits = _search(eng, "why did we choose the billing database")
    assert len(hits) == 1 and "PostgreSQL" in hits[0].summary_text


def test_partial_episode_waits_until_closed_and_is_not_duplicated():
    eng = MemoryEngine(episode_token_threshold=10_000)
    _say(eng, "the release freeze starts in December")
    assert _search(eng, "recap the release freeze") == []
    assert len(asyncio.run(eng.close_episodes("t"))) == 1
    assert asyncio.run(eng.close_episodes("t")) == []
    assert len(_search(eng, "recap the release freeze")) == 1


def test_every_event_lands_in_exactly_one_episode():
    eng = MemoryEngine(episode_token_threshold=12)
    ids = [_say(eng, f"turn number {i} about the deployment plan").event_id for i in range(23)]
    asyncio.run(eng.auto_episodes.flush("t"))
    asyncio.run(eng.close_episodes("t"))
    cited = [c["event_id"] for e in eng.dual_index._episodes.values() for c in e.claim_evidence]
    assert cited == ids


def test_level_1_and_opt_out_create_no_episodes():
    assert MemoryEngine(level=1).auto_episodes is None
    assert MemoryEngine(auto_episodes=False).auto_episodes is None


def test_llm_summary_used_and_failure_keeps_source_text():
    good = MemoryEngine(llm_provider=FakeLLMProvider('```json\n{"summary_text": "LLM SUMMARY"}\n```'))
    _say(good, "details")
    assert asyncio.run(good.close_episodes("t"))[0].summary_text == "LLM SUMMARY"
    bad = MemoryEngine(llm_provider=FakeLLMProvider("not json"))
    _say(bad, "zebra migration details")
    assert "zebra migration details" in asyncio.run(bad.close_episodes("t"))[0].summary_text


def test_deleting_an_event_removes_summaries_that_quote_it():
    eng = MemoryEngine()
    secret = _say(eng, "the secret codename is bluebird")
    asyncio.run(eng.close_episodes("t"))
    DeletionPropagator(event_store=eng.event_store, dual_index=eng.dual_index).delete(secret.event_id, "t")
    assert _search(eng, "recap the secret codename") == []


def test_deleted_events_are_never_summarized():
    eng = MemoryEngine()
    gone = _say(eng, "forget bluebird")
    _say(eng, "keep this line")
    eng.event_store.tombstone_event("t", gone.event_id)
    assert "bluebird" not in asyncio.run(eng.close_episodes("t"))[0].summary_text


def test_another_tenant_cannot_remove_index_entries():
    eng = MemoryEngine()
    a = _say(eng, "tenant A private note", tenant="A")
    asyncio.run(eng.close_episodes("A"))
    DeletionPropagator(dual_index=eng.dual_index).delete(a.event_id, "B")
    assert a.event_id in eng.dual_index._original_events
    assert len(eng.dual_index._episodes) == 1


def test_two_tenants_can_use_identical_keys():
    eng = MemoryEngine()
    cand = FactCandidate("db", "engine", "x", "state", "confirmed", ["e"])
    fa, fb = (eng.commit_fact_candidate(t, "u", cand) for t in ("A", "B"))
    assert fa.fact_id == fb.fact_id
    ea, eb = (_say(eng, "hi", tenant=t, idempotency_key="k") for t in ("A", "B"))
    assert ea.tenant_id == "A" and eb.tenant_id == "B"
    ltm = LTMStore()
    ltm.promote_fact(fa)
    ltm.promote_fact(fb)
    assert len(ltm.query_durable_facts("A")) == len(ltm.query_durable_facts("B")) == 1
