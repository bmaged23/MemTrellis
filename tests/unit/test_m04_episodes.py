import pytest

from agent_memory.core.models import Event
from agent_memory.stm.episodes import (
    ChunkProcessor,
    EpisodeBoundaryDetector,
    EpisodeIndexingState,
    EpisodeStatus,
    EpisodeTracker,
)
from agent_memory.testing.fakes import FakeTokenCounter


def test_episode_lifecycle_and_spans():
    tracker = EpisodeTracker(
        episode_id="ep_001",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Architecture",
        status=EpisodeStatus.OPEN,
    )
    assert tracker.status == EpisodeStatus.OPEN
    assert tracker.indexing_state == EpisodeIndexingState.PENDING

    # Add initial span (ordinals 0 to 5)
    tracker.add_span(start_seq=0, end_seq=5)
    assert len(tracker.spans) == 1

    # Pause for brief digression
    tracker.status = EpisodeStatus.PAUSED
    assert tracker.status == EpisodeStatus.PAUSED

    # Resume topic
    tracker.status = EpisodeStatus.REVISITED
    tracker.add_span(start_seq=8, end_seq=12)
    assert len(tracker.spans) == 2
    assert tracker.spans[1].start_seq == 8

    # Finalize
    tracker.status = EpisodeStatus.CLOSED
    tracker.indexing_state = EpisodeIndexingState.INDEXED
    assert tracker.status == EpisodeStatus.CLOSED
    assert tracker.indexing_state == EpisodeIndexingState.INDEXED


def test_boundary_detector_decisions():
    counter = FakeTokenCounter()
    detector = EpisodeBoundaryDetector(token_counter=counter, token_threshold=50)

    tracker = EpisodeTracker(
        episode_id="ep_10",
        tenant_id="t1",
        user_id="u1",
        conversation_id="c1",
        topic="Database Selection",
        status=EpisodeStatus.OPEN,
    )

    # 1. Normal turn continues
    short_events = [
        Event(
            event_id="e1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=1,
            role="user",
            content="Hello",
            created_at="2026-11-23T10:00:00Z",
        )
    ]
    action, rationale = detector.evaluate_turn(tracker, short_events)
    assert action == "CONTINUE"

    # 2. Brief digression triggers PAUSE
    action_dig, _ = detector.evaluate_turn(tracker, short_events, is_digression=True)
    assert action_dig == "PAUSE"

    # 3. Explicit topic switch triggers CLOSE
    action_switch, _ = detector.evaluate_turn(
        tracker, short_events, explicit_topic="Frontend Frameworks"
    )
    assert action_switch == "CLOSE"

    # 4. Milestone triggers CLOSE
    action_ms, _ = detector.evaluate_turn(tracker, short_events, is_milestone=True)
    assert action_ms == "CLOSE"

    # 5. Token threshold overflow triggers CLOSE
    long_events = [
        Event(
            event_id=f"long_e_{i}",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=i,
            role="user",
            content="This is a substantially longer turn repeating words to exceed token budget threshold limits.",
            created_at="2026-11-23T10:00:00Z",
        )
        for i in range(10)
    ]
    action_tok, _ = detector.evaluate_turn(tracker, long_events)
    assert action_tok == "CLOSE"


def test_chunk_processor_coverage_and_tool_pairs():
    counter = FakeTokenCounter()
    processor = ChunkProcessor(
        token_counter=counter,
        min_tokens_per_chunk=30,
        max_tokens_per_chunk=80,
        overlap_events=1,
    )

    events = [
        Event(
            event_id="e0",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Please query the database for user stats",
            created_at="2026-11-23T10:00:00Z",
        ),
        Event(
            event_id="e1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=1,
            role="assistant",
            content="Executing query_db(users)",
            created_at="2026-11-23T10:00:01Z",
        ),
        Event(
            event_id="e2",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=2,
            role="tool",
            content="Result: count=4500 active=3200",
            created_at="2026-11-23T10:00:02Z",
        ),
        Event(
            event_id="e3",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=3,
            role="assistant",
            content="There are 4500 users with 3200 currently active.",
            created_at="2026-11-23T10:00:03Z",
        ),
        Event(
            event_id="e4",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=4,
            role="user",
            content="Great! Now please check system latency metrics.",
            created_at="2026-11-23T10:00:04Z",
        ),
    ]

    chunks = processor.chunk_events(episode_id="ep_test", events=events)
    assert len(chunks) >= 1

    # Exact coverage: every event ordinal from 0 to 4 is present
    assert processor.verify_coverage(events, chunks) is True

    # Tool-call pair integrity: e1 and e2 must never be separated across a split
    for chk in chunks:
        event_ids = [e.event_id for e in chk.events]
        if "e1" in event_ids:
            assert "e2" in event_ids
        if "e2" in event_ids:
            assert "e1" in event_ids
