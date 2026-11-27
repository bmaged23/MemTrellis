"""The planner picks facts / summaries / exact text, and episodes plus embeddings survive restarts."""

import asyncio

import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.security.deletion_propagator import DeletionPropagator
from agent_memory.testing.fakes import FakeEmbeddingProvider, FakeLLMProvider

COMMAND = "Run the migration with: pg_restore --jobs 8 --dbname billing dump.bin"


def _engine(plan=None, **kw):
    if plan is not None:
        kw["llm_provider"] = FakeLLMProvider(plan)
    return MemoryEngine(**kw)


def _seed(eng):
    for text in ("We discussed moving the billing data to a new server.", COMMAND, "Alice will review it."):
        eng.ingest("t", "u", "c", "user", text)
    asyncio.run(eng.close_episodes("t"))


def _get(eng, query, tenant="t"):
    return asyncio.run(eng.retrieve(tenant, query))


class _CountingLLM(FakeLLMProvider):
    calls = 0

    async def generate(self, request):
        self.calls += 1
        return await super().generate(request)


def test_exact_plan_returns_original_text_instead_of_summaries():
    eng = _engine(auto_episodes=True)
    _seed(eng)
    eng.planner.llm_provider = FakeLLMProvider('{"facts": false, "summaries": true, "exact": true}')
    result = _get(eng, "which restore command did we plan for the billing migration")
    assert result["decided_by"] == "llm" and result["depth"] == "D3"
    assert result["episodes"] == [] and result["source_episode_ids"]
    assert COMMAND in [e.content for e in result["fallback_events"]]
    messages, _ = asyncio.run(eng.build_context("t", "other", query="which restore command for the billing migration"))
    prompt = "\n".join(m["content"] for m in messages)
    assert COMMAND in prompt and "<historical_episodes>" not in prompt


def test_summary_plan_returns_summaries_without_raw_evidence():
    eng = _engine()
    _seed(eng)
    eng.planner.llm_provider = FakeLLMProvider('{"facts": false, "summaries": true, "exact": false}')
    result = _get(eng, "give me an overview of the billing migration")
    assert result["episodes"] and result["fallback_events"] == [] and result["facts"] == []


def test_rules_settle_greetings_and_verbatim_requests_without_a_model_call():
    llm = _CountingLLM('{"facts": true, "summaries": true, "exact": false}')
    eng = MemoryEngine()
    eng.planner.llm_provider = llm
    assert _get(eng, "hello")["decided_by"] == "rules"
    assert _get(eng, "what exactly did i say about restore")["depth"] == "D3"
    assert llm.calls == 0
    _get(eng, "billing status")
    assert llm.calls == 1


def test_bad_planner_reply_falls_back_to_rules_and_rules_mode_never_calls_model():
    assert _get(_engine("nonsense"), "billing status")["decided_by"] == "rules"
    eng = _engine('{"facts": false, "summaries": false, "exact": true}', query_planner="rules")
    assert _get(eng, "billing status")["decided_by"] == "rules"
    asked = _engine('{"facts": true, "summaries": false, "exact": false}', query_planner="llm")
    assert _get(asked, "recap the billing work")["decided_by"] == "llm"
    with pytest.raises(ValueError):
        MemoryEngine(query_planner="magic")


def test_episodes_vectors_and_exact_text_survive_restart(tmp_path):
    db = str(tmp_path / "m.db")
    embedder = FakeEmbeddingProvider()
    first = MemoryEngine(db_path=db, embedding_provider=embedder)
    _seed(first)
    _get(first, "what exactly did i say about restore")  # stores event vectors
    first.close()
    again = FakeEmbeddingProvider()
    second = MemoryEngine(db_path=db, embedding_provider=again)
    result = _get(second, "what exactly did i say about restore")
    assert COMMAND in [e.content for e in result["fallback_events"]]
    assert again.call_count == 1  # only the query: summary and message vectors came from disk
    assert asyncio.run(second.close_episodes("t", "c")) == []  # nothing is summarized twice
    second.close()


def test_deletion_is_permanent_across_restart(tmp_path):
    db = str(tmp_path / "m.db")
    eng = MemoryEngine(db_path=db, embedding_provider=FakeEmbeddingProvider())
    _seed(eng)
    result = _get(eng, "what exactly did i say about restore")
    victim = next(e for e in result["fallback_events"] if e.content == COMMAND)
    DeletionPropagator(event_store=eng.event_store, dual_index=eng.dual_index).delete(victim.event_id, "t")
    eng.close()
    eng2 = MemoryEngine(db_path=db, embedding_provider=FakeEmbeddingProvider())
    assert eng2.dual_index._episodes == {}
    assert eng2.episode_store.load_vector("t", victim.event_id, "mock-embed-v1") is None
    assert COMMAND not in [e.content for e in _get(eng2, "what exactly did i say about restore")["fallback_events"]]
    eng2.close()


def test_exact_text_is_tenant_scoped():
    eng = _engine()
    _seed(eng)
    assert _get(eng, "what exactly did i say about restore", tenant="other")["fallback_events"] == []


def test_exact_retrieval_defaults_and_user_message_preference():
    eng = MemoryEngine()
    assert (eng.exact_k, eng.exact_episodes, eng.user_message_bonus, eng.top_k) == (10, 5, 0.05, 3)

    class _Same(FakeEmbeddingProvider):
        async def embed(self, texts, *, purpose="test"):
            batch = await super().embed(["same"] * len(texts), purpose=purpose)
            return batch

    eng = MemoryEngine(embedding_provider=_Same(), exact_k=1)
    said = eng.ingest("t", "u", "c", "user", "port number 8443")
    eng.ingest("t", "u", "c", "assistant", "port number 8443 noted")
    pool = eng.event_store.replay_events("t", "c")
    top = asyncio.run(eng.dual_index.rank_events("t", "port", pool, 1, user_bonus=0.05))
    assert [e.event_id for e in top] == [said.event_id]
    newest = asyncio.run(eng.dual_index.rank_events("t", "port", pool, 1))  # no bonus: tie goes to newest
    assert newest[0].role == "assistant"
