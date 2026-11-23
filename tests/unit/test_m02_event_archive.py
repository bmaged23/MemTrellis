import os
import tempfile
import pytest

from agent_memory.core.models import Event
from agent_memory.storage.sqlite_store import SQLiteEventStore


def test_append_and_replay_sequential_events():
    store = SQLiteEventStore(":memory:")
    
    evt0 = store.append_event(
        Event(
            event_id="e0",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Hello world",
            created_at="2026-11-23T10:00:00Z",
        )
    )
    assert evt0.ordinal == 0
    assert evt0.previous_checksum == "sha256:0"
    assert evt0.checksum is not None

    evt1 = store.append_event(
        Event(
            event_id="e1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=1,
            role="assistant",
            content="Hi there, how can I help?",
            created_at="2026-11-23T10:00:05Z",
        )
    )
    assert evt1.ordinal == 1
    assert evt1.previous_checksum == evt0.checksum

    # Replay
    events = store.replay_events("t1", "c1")
    assert len(events) == 2
    assert events[0].event_id == "e0"
    assert events[1].event_id == "e1"

    # Integrity verification
    assert store.verify_integrity("t1", "c1") is True


def test_idempotency_and_duplicate_handling():
    store = SQLiteEventStore(":memory:")
    
    evt_a = store.append_event(
        Event(
            event_id="e_idemp_1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Initial submit",
            idempotency_key="key_123",
            created_at="2026-11-23T10:00:00Z",
        )
    )

    # Submitting identical event_id
    evt_dup_id = store.append_event(
        Event(
            event_id="e_idemp_1",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="Ignored changed content",
            created_at="2026-11-23T10:00:00Z",
        )
    )
    assert evt_dup_id.checksum == evt_a.checksum

    # Submitting new event_id but duplicate idempotency key
    evt_dup_key = store.append_event(
        Event(
            event_id="different_id",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=1,
            role="user",
            content="Another attempt with same key",
            idempotency_key="key_123",
            created_at="2026-11-23T10:00:01Z",
        )
    )
    assert evt_dup_key.event_id == "e_idemp_1"
    assert evt_dup_key.checksum == evt_a.checksum


def test_tenant_isolation_boundary():
    store = SQLiteEventStore(":memory:")
    
    store.append_event(
        Event(
            event_id="e_t1",
            tenant_id="tenant_alpha",
            user_id="u1",
            conversation_id="shared_conv_id",
            ordinal=0,
            role="user",
            content="Secret from alpha",
            created_at="2026-11-23T10:00:00Z",
        )
    )
    store.append_event(
        Event(
            event_id="e_t2",
            tenant_id="tenant_beta",
            user_id="u2",
            conversation_id="shared_conv_id",
            ordinal=0,
            role="user",
            content="Secret from beta",
            created_at="2026-11-23T10:00:00Z",
        )
    )

    # Replay for tenant_alpha must not contain tenant_beta
    alpha_events = store.replay_events("tenant_alpha", "shared_conv_id")
    assert len(alpha_events) == 1
    assert alpha_events[0].content == "Secret from alpha"

    # Single fetch cross-tenant must return None
    cross_fetch = store.get_event("tenant_beta", "e_t1")
    assert cross_fetch is None


def test_tombstoning_and_erasure():
    store = SQLiteEventStore(":memory:")
    
    store.append_event(
        Event(
            event_id="e_del",
            tenant_id="t1",
            user_id="u1",
            conversation_id="c1",
            ordinal=0,
            role="user",
            content="To be erased",
            created_at="2026-11-23T10:00:00Z",
        )
    )
    assert store.get_event("t1", "e_del") is not None

    tombstoned = store.tombstone_event("t1", "e_del")
    assert tombstoned is True

    # Standard fetch and replay hide tombstoned events
    assert store.get_event("t1", "e_del") is None
    assert len(store.replay_events("t1", "c1")) == 0

    # Chain integrity remains verifiable even after tombstoning
    assert store.verify_integrity("t1", "c1") is True


def test_persistence_across_process_restart():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_file = f.name

    try:
        store1 = SQLiteEventStore(db_file)
        store1.append_event(
            Event(
                event_id="persist_0",
                tenant_id="t1",
                user_id="u1",
                conversation_id="c_persist",
                ordinal=0,
                role="user",
                content="Persistent message",
                created_at="2026-11-23T10:00:00Z",
            )
        )
        store1.close()

        # Re-open in fresh instance
        store2 = SQLiteEventStore(db_file)
        events = store2.replay_events("t1", "c_persist")
        assert len(events) == 1
        assert events[0].event_id == "persist_0"
        assert events[0].content == "Persistent message"
        assert store2.verify_integrity("t1", "c_persist") is True
        store2.close()
    finally:
        if os.path.exists(db_file):
            os.remove(db_file)
