import asyncio
import pytest
from datetime import datetime, timezone

from agent_memory.core.models import Event, Fact, MemoryScope
from agent_memory.core.protocols import (
    LLMProvider,
    EmbeddingProvider,
    TokenCounter,
    Clock,
    GenerationRequest,
)
from agent_memory.testing.fakes import (
    FakeClock,
    FakeTokenCounter,
    FakeEmbeddingProvider,
    FakeLLMProvider,
)


def test_fake_clock():
    start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = FakeClock(fixed_time=start)
    assert isinstance(clock, Clock)
    assert clock.now_utc() == start

    clock.advance_seconds(60)
    assert (clock.now_utc() - start).total_seconds() == 60


def test_fake_token_counter():
    counter = FakeTokenCounter()
    assert isinstance(counter, TokenCounter)
    count = counter.count_text("alpha beta gamma")
    assert count > 0
    msg_count = counter.count_messages([{"role": "user", "content": "hello world"}])
    assert msg_count > count


def test_fake_embedding_provider():
    async def _run():
        embedder = FakeEmbeddingProvider(dimension=8)
        assert isinstance(embedder, EmbeddingProvider)

        meta = await embedder.metadata()
        assert meta.dimension == 8

        res = await embedder.embed(["test text 1", "test text 2"])
        assert len(res.vectors) == 2
        assert len(res.vectors[0]) == 8
        assert embedder.call_count == 2

    asyncio.run(_run())


def test_fake_llm_provider():
    async def _run():
        llm = FakeLLMProvider(canned_response='{"result": "success"}')
        assert isinstance(llm, LLMProvider)

        caps = await llm.capabilities()
        assert caps.context_window == 32768

        req = GenerationRequest(messages=[{"role": "user", "content": "ping"}])
        res = await llm.generate(req)
        assert res.content == '{"result": "success"}'
        assert llm.call_count == 1

    asyncio.run(_run())


def test_canonical_event_checksum():
    evt = Event(
        event_id="e1",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        ordinal=1,
        role="user",
        created_at="2026-01-01T00:00:00Z",
        content="test content",
    )
    chk = evt.calculate_checksum()
    assert chk.startswith("sha256:")
