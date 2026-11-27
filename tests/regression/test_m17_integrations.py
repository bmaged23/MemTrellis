"""M17: optional adapters - offline, injectable transport, hard budget enforcement."""

import asyncio

import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.protocols import EmbeddingProvider, GenerationRequest, LLMProvider
from agent_memory.integrations.openai_compat import (
    BudgetExceeded,
    BudgetTriplet,
    CloudDisabled,
    OpenAICompatibleEmbeddings,
    OpenAICompatibleLLM,
)
from agent_memory.integrations.service import ChatMessageHistory, MemoryService


def _llm(budget, enabled=True, calls=None):
    def transport(url, headers, body):
        if calls is not None:
            calls.append((url, body))
        return {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}}
    return OpenAICompatibleLLM("https://x.test/v1/", "m", "k", budget, enabled=enabled, transport=transport)


REQ = GenerationRequest(messages=[{"role": "user", "content": "hello"}], max_tokens=10)


def test_protocol_conformance_and_disabled_by_default(monkeypatch):
    monkeypatch.delenv("MEMTRELLIS_CLOUD_ENABLED", raising=False)
    llm = _llm(BudgetTriplet(10, 1000, 1.0), enabled=None)
    assert isinstance(llm, LLMProvider)
    assert isinstance(OpenAICompatibleEmbeddings("https://x", "m", "k", BudgetTriplet(1, 1, 1)), EmbeddingProvider)
    with pytest.raises(CloudDisabled):
        asyncio.run(llm.generate(REQ))


def test_env_opt_in(monkeypatch):
    monkeypatch.setenv("MEMTRELLIS_CLOUD_ENABLED", "true")
    assert asyncio.run(_llm(BudgetTriplet(10, 1000, 1.0), enabled=None).generate(REQ)).content == "hi"


@pytest.mark.parametrize("budget,limit", [
    (BudgetTriplet(max_requests=2, max_tokens=10_000, max_estimated_spend_usd=9), "max_requests"),
    (BudgetTriplet(max_requests=99, max_tokens=40, max_estimated_spend_usd=9), "max_tokens"),
    (BudgetTriplet(max_requests=99, max_tokens=10_000, max_estimated_spend_usd=0.0001, usd_per_1k_tokens=0.01),
     "max_estimated_spend_usd"),
])
def test_each_budget_limit_halts_before_sending(budget, limit):
    calls = []
    llm = _llm(budget, calls=calls)
    with pytest.raises(BudgetExceeded, match=limit):
        for _ in range(10):
            asyncio.run(llm.generate(REQ))
    sent = len(calls)
    with pytest.raises(BudgetExceeded):
        asyncio.run(llm.generate(REQ))
    assert len(calls) == sent  # halted: nothing further was sent


def test_embeddings_order_and_count_validation():
    def transport(url, headers, body):
        return {"data": [{"index": 1, "embedding": [0.2]}, {"index": 0, "embedding": [0.1]}]}
    emb = OpenAICompatibleEmbeddings("https://x", "m", "k", BudgetTriplet(5, 1000, 1), enabled=True,
                                     transport=transport)
    assert asyncio.run(emb.embed(["a", "b"])).vectors == [[0.1], [0.2]]
    with pytest.raises(RuntimeError):
        asyncio.run(emb.embed(["a", "b", "c"]))


def test_service_isolation_and_deletion():
    svc = MemoryService(MemoryEngine())
    a = svc.ingest("A", "u", "c", "user", "alpha secret")
    svc.ingest("B", "u", "c", "user", "beta")
    assert [m["content"] for m in svc.context("A", "c")["messages"]] == ["alpha secret"]
    assert svc.delete_event("B", a["event_id"])["deleted"] is False  # wrong tenant: must not delete A's event
    assert len(svc.context("A", "c")["messages"]) == 1
    assert svc.delete_event("A", a["event_id"])["deleted"] is True
    assert svc.context("A", "c")["messages"] == []


def test_chat_history_roundtrip_and_clear_keeps_chain_valid():
    eng = MemoryEngine()
    h = ChatMessageHistory(eng, "t", "u", "c")
    h.add_message("user", "one")
    h.add_message("assistant", "two")
    assert [m["content"] for m in h.messages] == ["one", "two"]
    h.clear()
    assert h.messages == [] and eng.event_store.verify_integrity("t", "c")


def test_engine_uses_any_injected_llm_provider():
    """Provider neutrality: a custom (non-OpenAI) provider is what the extractor actually calls."""
    from agent_memory.core.protocols import GenerationResult, ModelCapabilities

    class MyModel:
        async def capabilities(self):
            return ModelCapabilities(None, None, "none", "none", False, "local")

        async def generate(self, request):
            return GenerationResult("{}", "stop", 0, 0)

    mine = MyModel()
    assert isinstance(mine, LLMProvider)
    assert MemoryEngine(llm_provider=mine).fact_extractor.llm_provider is mine


def test_requests_identify_the_client():
    seen = {}

    def transport(url, headers, body):
        seen.update(headers)
        return {"choices": [{"message": {"content": "ok"}}]}

    llm = OpenAICompatibleLLM("https://x.test/v1", "m", "k", BudgetTriplet(1, 1000, 1), enabled=True,
                              transport=transport)
    asyncio.run(llm.generate(REQ))
    assert seen["User-Agent"].startswith("memtrellis/")
