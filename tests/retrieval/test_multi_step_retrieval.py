"""Multi-step retrieval follows links the question alone does not reach."""

import asyncio

import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.models import Event
from agent_memory.core.protocols import EmbeddingBatch, EmbeddingMetadata
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.testing.fakes import FakeLLMProvider

WORDS = ["book", "orwell", "orwellwife", "spain", "weather", "music", "garden"]


class _Words:
    """Bag-of-words embedder over a tiny vocabulary: similarity means shared words."""

    def __init__(self):
        self.calls = []

    async def metadata(self):
        return EmbeddingMetadata("words", len(WORDS), 64)

    async def embed(self, texts, *, purpose=""):
        self.calls += [t for t in texts if purpose == "search_query"]
        return EmbeddingBatch([[float(w in t.split()) for w in WORDS] for t in texts], "words", len(WORDS))


# the chain comes first (oldest), so ties between irrelevant facts never favour it
FACTS = ["book orwell", "orwell orwellwife", "orwellwife spain", "weather", "music", "garden", "weather music",
         "music garden", "garden weather"]


def _events():
    return [Event(f"e{i}", "t", "u", "c", i, "user", "now", content=text) for i, text in enumerate(FACTS)]


def _found(steps, k=6):
    index = DualEpisodeIndex(_Words())
    return [e.content for e in asyncio.run(index.rank_events("t", "book", _events(), k, steps=steps))]


def test_single_search_misses_the_chain_and_steps_follow_it():
    assert "orwellwife spain" not in _found(0)
    one, two = _found(1), _found(2)
    assert "orwell orwellwife" in one
    assert "orwellwife spain" in two


def test_result_size_is_exact_and_without_duplicates():
    for steps in (0, 1, 2):
        got = _found(steps, k=5)
        assert len(got) == 5 == len(set(got))
    assert len(_found(2, k=50)) == len(FACTS)


def test_follow_up_queries_are_shortened_and_cached():
    long_event = Event("x", "t", "u", "c", 0, "user", "now", content="y" * 5000)
    assert len(DualEpisodeIndex.follow_up_queries("q", [long_event])[0]) <= 502
    embedder = _Words()
    index = DualEpisodeIndex(embedder)
    asyncio.run(index.rank_events("t", "book", _events(), 4, steps=2))
    assert len(embedder.calls) == len(set(embedder.calls))


def test_works_without_an_embedder():
    got = asyncio.run(DualEpisodeIndex().rank_events("t", "book", _events(), 6, steps=2))
    assert "orwellwife spain" in [e.content for e in got]


def test_engine_reaches_linked_episodes_only_with_multi_step():
    def run(steps):
        eng = MemoryEngine(embedding_provider=_Words(), multi_step=steps, exact_episodes=2, exact_k=4,
                           episode_token_threshold=1, user_message_bonus=0.0, query_planner="rules")
        for i, text in enumerate(["book orwell", "weather", "music", "garden", "orwell orwellwife"]):
            eng.ingest("t", "u", f"c{i}", "user", text)
        asyncio.run(eng.close_episodes("t"))
        result = asyncio.run(eng.retrieve("t", "what exactly did i say : book"))
        return [e.content for e in result["fallback_events"]]

    assert "orwell orwellwife" not in run(0)
    assert "orwell orwellwife" in run(1)
    assert MemoryEngine().multi_step == 0


def test_auto_follows_links_only_when_the_planner_says_so():
    prompts = []

    class Planner(FakeLLMProvider):
        async def generate(self, request):
            prompts.append(request.messages[0]["content"])
            linked = "chain" in request.messages[0]["content"].split("Query: ")[-1]
            return await FakeLLMProvider('{"facts": false, "summaries": true, "exact": false, "linked": %s}'
                                         % str(linked).lower()).generate(request)

    eng = MemoryEngine(embedding_provider=_Words(), llm_provider=Planner(), multi_step="auto", auto_facts=False,
                       auto_episodes=False)
    for i, text in enumerate(FACTS):
        eng.ingest("t", "u", "c", "user", text)
    linked = asyncio.run(eng.retrieve("t", "book chain"))
    assert linked["linked"] and linked["depth"] == "D3" and linked["episodes"] == []
    plain = asyncio.run(eng.retrieve("t", "book"))
    assert not plain["linked"] and plain["depth"] == "D2"
    assert all('"linked"' in p for p in prompts)


def test_default_planner_prompt_does_not_mention_links():
    seen = []

    class Spy(FakeLLMProvider):
        async def generate(self, request):
            seen.append(request.messages[0]["content"])
            return await FakeLLMProvider('{"exact": false, "linked": true}').generate(request)

    eng = MemoryEngine(llm_provider=Spy(), auto_facts=False)
    result = asyncio.run(eng.retrieve("t", "book"))
    assert not result["linked"] and "linked" not in seen[0] and "{extra}" not in seen[0]


def test_auto_needs_a_model_that_may_be_asked():
    for kwargs in ({"multi_step": "auto"}, {"multi_step": "always"},
                   {"multi_step": "auto", "llm_provider": FakeLLMProvider(), "query_planner": "rules"}):
        with pytest.raises(ValueError):
            MemoryEngine(**kwargs)
