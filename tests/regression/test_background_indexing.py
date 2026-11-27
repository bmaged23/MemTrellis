"""The model is asked only when rules are unsure, and indexing can run in the background."""

import asyncio

import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.security.deletion_propagator import DeletionPropagator
from agent_memory.testing.fakes import FakeLLMProvider

PLAN = '{"facts": false, "summaries": false, "exact": true}'


class _CountingLLM(FakeLLMProvider):
    calls = 0

    async def generate(self, request):
        self.calls += 1
        return await super().generate(request)


@pytest.mark.parametrize("query", ["recap the work", "why did we choose it", "which database is it", "hello"])
def test_auto_mode_does_not_call_model_when_rules_match(query):
    llm = _CountingLLM(PLAN)
    eng = MemoryEngine(auto_episodes=False)
    eng.planner.llm_provider = llm
    assert asyncio.run(eng.retrieve("t", query))["decided_by"] == "rules"
    assert llm.calls == 0


def test_auto_mode_asks_model_when_rules_are_unsure():
    llm = _CountingLLM(PLAN)
    eng = MemoryEngine(auto_episodes=False)
    eng.planner.llm_provider = llm
    result = asyncio.run(eng.retrieve("t", "the command for restoring"))
    assert result["decided_by"] == "llm" and result["depth"] == "D3" and llm.calls == 1


class _SlowSummaries(FakeLLMProvider):
    """Summaries block until the test releases them."""

    def __init__(self):
        super().__init__('{"summary_text": "SLOW SUMMARY"}')
        self.release = None
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        await self.release.wait()
        return await super().generate(request)


def test_search_does_not_wait_for_background_indexing():
    async def run():
        llm = _SlowSummaries()
        llm.release = asyncio.Event()
        eng = MemoryEngine(llm_provider=llm, query_planner="rules", episode_token_threshold=5, auto_facts=False)
        eng.start_background_indexing()
        eng.ingest("t", "u", "c", "user", "we picked the blue deployment strategy for releases")
        await asyncio.sleep(0.01)  # worker is now inside the summary call
        early = await asyncio.wait_for(eng.retrieve("t", "recap deployment"), timeout=1)
        assert early["episodes"] == []
        llm.release.set()
        await asyncio.wait_for(eng.wait_until_indexed(), timeout=1)
        late = await eng.retrieve("t", "recap deployment")
        assert [e.summary_text for e in late["episodes"]] == ["SLOW SUMMARY"]
        eng.ingest("t", "u", "c", "user", "a second message long enough to form another episode")
        await asyncio.wait_for(eng.wait_until_indexed(), timeout=1)
        assert llm.calls == 2 and len(eng.dual_index._episodes) == 2  # nothing summarized twice
        await eng.stop_background_indexing()
        assert not eng.auto_episodes.running
        eng.close()

    asyncio.run(run())


def test_message_deleted_during_summarizing_is_never_stored():
    async def run():
        llm = _SlowSummaries()
        llm.release = asyncio.Event()
        eng = MemoryEngine(llm_provider=llm, episode_token_threshold=5, auto_facts=False)
        eng.start_background_indexing()
        secret = eng.ingest("t", "u", "c", "user", "the secret codename is bluebird and nobody may know")
        await asyncio.sleep(0.01)
        DeletionPropagator(event_store=eng.event_store, dual_index=eng.dual_index).delete(secret.event_id, "t")
        llm.release.set()
        await asyncio.wait_for(eng.wait_until_indexed(), timeout=1)
        assert eng.dual_index._episodes == {} and eng.episode_store.load_episodes() == []
        await eng.stop_background_indexing()

    asyncio.run(run())


def test_background_needs_episodes():
    with pytest.raises(RuntimeError):
        MemoryEngine(level=1).start_background_indexing()
