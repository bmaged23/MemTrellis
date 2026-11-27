"""The prompt must contain the NEWEST turns of a conversation."""

import asyncio

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.budget import TokenBudgetConfig
from agent_memory.integrations.service import ChatMessageHistory


def _engine(**kw):
    return MemoryEngine(auto_episodes=False, **kw)


def _fill(eng, n, role="user"):
    return [eng.ingest("t", "u", "c", role, f"turn {i}") for i in range(n)]


def test_latest_turns_survive_a_long_conversation_in_order():
    eng = _engine()
    _fill(eng, 650)
    msgs, manifest = asyncio.run(eng.build_context("t", "c"))
    nums = [int(m["content"].split()[1]) for m in msgs]
    assert nums[-1] == 649 and nums == list(range(nums[0], 650))
    assert manifest.used_tokens <= manifest.total_budget


def test_over_budget_drops_the_oldest_turns_first():
    budget = TokenBudgetConfig(max_context_tokens=60, reserved_system_tokens=0, reserved_tool_tokens=0,
                               reserved_output_tokens=10, reserved_state_tokens=0)
    eng = _engine(budget_config=budget)
    events = _fill(eng, 40)
    msgs, manifest = asyncio.run(eng.build_context("t", "c"))
    assert 0 < len(msgs) < 40 and msgs[-1]["content"] == "turn 39"
    assert events[0].event_id in manifest.omitted_event_ids


def test_tool_outputs_are_never_orphaned_at_the_window_edge():
    eng = _engine()
    eng.ingest("t", "u", "c", "assistant", "calling tool")
    eng.ingest("t", "u", "c", "tool", "output")
    eng.ingest("t", "u", "c", "user", "thanks")
    assert [e.role for e in eng.event_store.recent_events("t", "c", limit=2)] == ["user"]
    assert [e.role for e in eng.event_store.recent_events("t", "c", limit=3)] == ["assistant", "tool", "user"]


def test_clear_removes_histories_longer_than_one_page():
    eng = _engine()
    history = ChatMessageHistory(eng, "t", "u", "c")
    _fill(eng, 1_200)
    history.clear()
    assert history.messages == []


def test_messages_get_real_or_supplied_timestamps():
    from datetime import datetime, timezone

    eng = _engine()
    now = eng.ingest("t", "u", "c", "user", "now")
    age = datetime.now(timezone.utc) - datetime.fromisoformat(now.created_at)
    assert 0 <= age.total_seconds() < 60
    old = eng.ingest("t", "u", "c", "user", "imported", created_at="2020-01-02T03:04:05+00:00")
    assert old.created_at == "2020-01-02T03:04:05+00:00"


def test_exact_evidence_shows_date_and_speaker():
    eng = _engine()
    eng.ingest("t", "u", "c", "user", "the audit starts on Monday", created_at="2025-03-04T10:00:00+00:00")
    msgs, _ = asyncio.run(eng.build_context("t", "other", query="what exactly did i say about the audit"))
    evidence = "\n".join(m["content"] for m in msgs)
    assert "date=2025-03-04T10:00:00+00:00 role=user" in evidence and "audit starts on Monday" in evidence
