import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.budget import TokenBudgetConfig
from agent_memory.core.models import Event
from agent_memory.evaluation.baselines import BaselineB0RecentTurns, BaselineB1SlidingWindow
from agent_memory.stm.context import STMContextBuilder
from agent_memory.testing.fakes import FakeTokenCounter


def test_token_budget_partitioning_and_overflow_prevention():
    counter = FakeTokenCounter()
    budget = TokenBudgetConfig(
        max_context_tokens=100,
        reserved_system_tokens=20,
        reserved_output_tokens=20,
        reserved_tool_tokens=10,
        reserved_state_tokens=10,
    )
    builder = STMContextBuilder(token_counter=counter, budget_config=budget)

    # Create 10 events of ~10 tokens each
    events = [
        Event(
            event_id=f"e_{i}",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=i,
            role="user" if i % 2 == 0 else "assistant",
            content=f"Message turn number {i} with some extra padding words here",
            created_at=f"2026-11-23T10:0{i}:00Z",
        )
        for i in range(10)
    ]

    messages, manifest = builder.build_context(
        events=events,
        system_instruction="You are a helpful assistant.",
        active_state_text="Project Alpha active",
    )

    # Ensure total used tokens + reserved output <= max_context_tokens
    assert manifest.used_tokens + budget.reserved_output_tokens <= budget.max_context_tokens
    assert len(manifest.included_event_ids) > 0
    assert len(manifest.omitted_event_ids) > 0
    assert len(manifest.included_event_ids) + len(manifest.omitted_event_ids) == len(events)
    # Check that reasons are recorded
    assert all(r == "token_budget_overflow" for r in manifest.omission_reasons.values())


def test_atomic_tool_call_pairs_never_split():
    counter = FakeTokenCounter()
    # Tight budget so only the last atomic block fits
    budget = TokenBudgetConfig(
        max_context_tokens=55,
        reserved_system_tokens=5,
        reserved_output_tokens=10,
        reserved_tool_tokens=0,
        reserved_state_tokens=0,
    )
    builder = STMContextBuilder(token_counter=counter, budget_config=budget)

    events = [
        Event(
            event_id="e_u1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Check the current weather",
            created_at="2026-11-23T10:00:00Z",
        ),
        Event(
            event_id="e_a1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=1,
            role="assistant",
            content="Invoking get_weather tool",
            created_at="2026-11-23T10:00:01Z",
        ),
        Event(
            event_id="e_t1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=2,
            role="tool",
            content="Temperature: 22C, Sunny",
            created_at="2026-11-23T10:00:02Z",
        ),
    ]

    messages, manifest = builder.build_context(events=events)

    # Either both assistant tool_call and tool response are included, or neither
    included = set(manifest.included_event_ids)
    if "e_a1" in included:
        assert "e_t1" in included
    if "e_t1" in included:
        assert "e_a1" in included


def test_no_history_and_checkpoint_filtering():
    counter = FakeTokenCounter()
    builder = STMContextBuilder(token_counter=counter)

    events = [
        Event(
            event_id=f"e_{i}",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=i,
            role="user",
            content=f"Turn {i}",
            created_at=f"2026-11-23T10:0{i}:00Z",
        )
        for i in range(5)
    ]

    # No history mode
    msgs_no_hist, manifest_no_hist = builder.build_context(
        events=events,
        system_instruction="System prompt",
        no_history=True,
    )
    assert len(msgs_no_hist) == 1
    assert msgs_no_hist[0]["role"] == "system"

    # Checkpoint ordinal filtering: from ordinal 3 onward
    msgs_cp, manifest_cp = builder.build_context(
        events=events,
        checkpoint_ordinal=3,
    )
    assert len(manifest_cp.included_event_ids) == 2
    assert "e_3" in manifest_cp.included_event_ids
    assert "e_4" in manifest_cp.included_event_ids


def test_baseline_runners():
    counter = FakeTokenCounter()
    events = [
        Event(
            event_id=f"e_{i}",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=i,
            role="user",
            content=f"Question {i}",
            created_at=f"2026-11-23T10:0{i}:00Z",
        )
        for i in range(8)
    ]

    b0 = BaselineB0RecentTurns(max_turns=3)
    b0_msgs = b0.run(events)
    assert len(b0_msgs) == 3
    assert b0_msgs[-1]["content"] == "Question 7"

    b1 = BaselineB1SlidingWindow(token_counter=counter, max_tokens=100)
    b1_msgs, used_tokens = b1.run(events)
    assert len(b1_msgs) > 0
    assert used_tokens <= 100


def test_l1_smoke_demo_end_to_end():
    import asyncio
    async def _run():
        engine = MemoryEngine()
        try:
            # Ingest user and assistant turns
            evt1 = engine.ingest(
                tenant_id="t_demo",
                user_id="u_demo",
                conversation_id="c_demo",
                role="user",
                content="What database should we use?",
            )
            assert evt1.ordinal == 0

            evt2 = engine.ingest(
                tenant_id="t_demo",
                user_id="u_demo",
                conversation_id="c_demo",
                role="assistant",
                content="We should use SQLite for local L1 and PostgreSQL for L4.",
            )
            assert evt2.ordinal == 1

            # Build context
            messages, manifest = await engine.build_context(
                tenant_id="t_demo",
                conversation_id="c_demo",
                system_instruction="You are a software architect.",
            )
            assert len(messages) == 3
            assert messages[0]["role"] == "system"
            assert messages[1]["content"] == "What database should we use?"
            assert messages[2]["role"] == "assistant"
            assert len(manifest.included_event_ids) == 2
        finally:
            engine.close()

    asyncio.run(_run())
