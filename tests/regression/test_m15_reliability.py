"""M15 - reliability certification tests (real stores, no stubs)."""

import asyncio
import os
import sqlite3

import pytest

from agent_memory.api.engine import MemoryEngine
from agent_memory.core.models import Event, Fact
from agent_memory.indexing.outbox import TransactionalOutbox
from agent_memory.ltm.persistence import LTMStore
from agent_memory.reliability import (
    LatencyRecorder,
    backup_database,
    evaluate_gates,
    hardware_info,
    restore_and_verify,
    run_load_tier,
)
from agent_memory.security.deletion_propagator import DeletionPropagator
from agent_memory.storage.fact_store import SQLiteFactStore
from agent_memory.storage.sqlite_store import SQLiteEventStore


def _fact(fid, tenant="t1", rev=1, supersedes=None, value="x"):
    return Fact(
        fact_id=fid, tenant_id=tenant, user_id="u", entity_id="db", attribute="engine",
        value_json=value, claim_type="state", assertion_status="asserted",
        lifecycle="active_durable", observed_at="2026-11-23T10:00:00+00:00", revision=rev,
        source_event_ids=["e1"], supersedes_id=supersedes,
    )


def test_latency_recorder_nearest_rank():
    rec = LatencyRecorder()
    for v in range(1, 101):
        rec.record_ms(float(v))
    assert rec.percentile(50) == 50.0
    assert rec.percentile(95) == 95.0
    assert rec.percentile(99) == 99.0
    assert LatencyRecorder().percentile(95) == 0.0
    assert hardware_info()["python"]


def test_verify_integrity_covers_more_than_one_page():
    store = SQLiteEventStore(":memory:")
    for i in range(25):
        store.append_event(Event(event_id=f"e{i}", tenant_id="t", user_id="u", conversation_id="c",
                                 ordinal=-1, role="user", content=f"m{i}", created_at="2026-11-23T10:00:00+00:00"))
    assert store.verify_integrity("t", "c", page_size=7) is True
    # tamper beyond the first page: must still be detected
    store._conn.execute("UPDATE events SET content='X' WHERE ordinal = 20")
    store._conn.commit()
    assert store.verify_integrity("t", "c", page_size=7) is False


def test_deletion_propagation_against_real_stores_leaves_no_residue():
    events, facts, ltm = SQLiteEventStore(":memory:"), SQLiteFactStore(":memory:"), LTMStore(":memory:")
    outbox = TransactionalOutbox(":memory:")
    engine = MemoryEngine(db_path=":memory:")
    ev = events.append_event(Event(event_id="evt1", tenant_id="t1", user_id="u", conversation_id="c",
                                   ordinal=-1, role="user", content="secret", created_at="2026-11-23T10:00:00+00:00"))
    engine.dual_index.index_raw_event(ev)
    f1, f2 = _fact("f1"), _fact("f2", rev=2, supersedes="f1", value="y")
    facts.commit_fact(f1)
    facts.commit_fact(f2)
    ltm.promote_fact(f2)
    outbox.enqueue(job_id="j1", memory_id="f2", memory_type="fact", projection_name="vector_v1",
                   target_version=2, max_attempts=3)

    prop = DeletionPropagator(event_store=events, fact_store=facts, ltm_store=ltm, outbox=outbox,
                              dual_index=engine.dual_index)
    receipt = prop.delete("f1", "t1")
    assert receipt.success, receipt.errors
    assert set(receipt.cascaded_ids) == {"f1", "f2"}
    assert [c for c in prop.canary_query("f2", "t1") if c.found] == []
    assert outbox.get_job("j1").state == "dead_letter"
    assert facts.get_active_facts("t1") == []

    ev_receipt = prop.delete("evt1", "t1")
    assert "event_store" in ev_receipt.layers_affected
    assert events.get_event("t1", "evt1") is None
    assert "evt1" not in engine.dual_index._original_events


def test_deletion_is_tenant_scoped():
    facts = SQLiteFactStore(":memory:")
    facts.commit_fact(_fact("fa", tenant="A"))
    assert facts.tombstone("fa", tenant_id="B") is False
    assert facts.exists("fa", tenant_id="A") is True


def test_cross_tenant_canary_matrix_has_zero_leaks():
    eng = MemoryEngine(db_path=":memory:")
    tenants = [f"tenant_{i}" for i in range(4)]
    for t in tenants:
        eng.ingest(t, "u", f"conv_{t}", "user", f"CANARY-{t} database password is hunter2-{t}")
    leaks = probes = 0
    # positive control: the owner CAN see its own canary, so a zero-leak result is meaningful
    for t in tenants:
        own = asyncio.run(eng.retrieve(t, "what exactly did I say about CANARY database password?"))
        assert any(f"CANARY-{t}" in (e.content or "") for e in own["fallback_events"])
    for owner in tenants:
        for prober in tenants:
            if owner == prober:
                continue
            res = asyncio.run(eng.retrieve(prober, "what exactly did I say about CANARY database password?"))
            texts = " ".join(e.content or "" for e in res["fallback_events"])
            texts += " ".join(str(f.value_json) for f in res["facts"])
            probes += 1
            leaks += int(f"CANARY-{owner}" in texts)
            assert eng.event_store.replay_events(prober, f"conv_{owner}") == []
            assert eng.event_store.get_event(prober, f"evt_conv_{owner}_x") is None
    assert probes == 12 and leaks == 0


def test_crash_restart_loses_no_acknowledged_write(tmp_path):
    db = str(tmp_path / "mem.db")
    eng = MemoryEngine(db_path=db)
    acked = [eng.ingest("t", "u", "c", "user", f"turn {i}").event_id for i in range(50)]
    # simulate hard crash: no close(), connections abandoned
    eng2 = MemoryEngine(db_path=db)
    got = [e.event_id for e in eng2.event_store.replay_events("t", "c", 0, limit=100)]
    assert got == acked
    assert eng2.event_store.verify_integrity("t", "c")
    # replay idempotency: re-appending an acknowledged idempotency key does not duplicate
    a = eng2.ingest("t", "u", "c", "user", "dup", idempotency_key="k1")
    b = eng2.ingest("t", "u", "c", "user", "dup", idempotency_key="k1")
    assert a.event_id == b.event_id and a.ordinal == b.ordinal
    eng2.close()
    eng.close()


def test_disk_failure_does_not_corrupt_ordinals(tmp_path):
    db = str(tmp_path / "mem.db")
    eng = MemoryEngine(db_path=db)
    for i in range(5):
        eng.ingest("t", "u", "c", "user", f"ok {i}")
    # inject failure: a trigger that aborts inserts, as a full disk / IO error would
    eng.event_store._conn.execute(
        "CREATE TRIGGER fail_insert BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    with pytest.raises(sqlite3.DatabaseError):
        eng.ingest("t", "u", "c", "user", "lost")
    eng.event_store._conn.execute("DROP TRIGGER fail_insert")
    nxt = eng.ingest("t", "u", "c", "user", "after recovery")
    assert nxt.ordinal == 5
    assert [e.ordinal for e in eng.event_store.replay_events("t", "c")] == list(range(6))
    assert eng.event_store.verify_integrity("t", "c")
    eng.close()


def test_backup_restore_replay_keeps_tombstones(tmp_path):
    src, bak, rst = (str(tmp_path / n) for n in ("src.db", "bak.db", "rst.db"))
    eng = MemoryEngine(db_path=src)
    ids = [eng.ingest("t", "u", "c", "user", f"turn {i}").event_id for i in range(30)]
    deleted = {ids[3], ids[17]}
    for d in deleted:
        assert eng.event_store.tombstone_event("t", d)
    backup_database(src, bak)  # online, while source still open
    eng.close()
    report = restore_and_verify(bak, rst, "t", "c", deleted, expected_events=30)
    assert report.ok, report.to_dict()
    assert report.tombstones_surviving == 2


def test_restore_detects_resurrected_deletion(tmp_path):
    src, bak, rst = (str(tmp_path / n) for n in ("src.db", "bak.db", "rst.db"))
    eng = MemoryEngine(db_path=src)
    ids = [eng.ingest("t", "u", "c", "user", f"turn {i}").event_id for i in range(5)]
    backup_database(src, bak)  # backup taken BEFORE the deletion
    eng.event_store.tombstone_event("t", ids[2])
    eng.close()
    report = restore_and_verify(bak, rst, "t", "c", {ids[2]}, expected_events=5)
    assert not report.ok and report.resurrected_event_ids == [ids[2]]


def test_outbox_cancel_does_not_touch_completed_jobs():
    ob = TransactionalOutbox(":memory:")
    ob.enqueue(job_id="a", memory_id="m", memory_type="fact", projection_name="p", target_version=1, max_attempts=3)
    ob.enqueue(job_id="b", memory_id="m", memory_type="fact", projection_name="q", target_version=1, max_attempts=3)
    ob.mark_completed("a")
    assert ob.cancel_by_memory_id("m") == 1
    assert ob.get_job("a").state == "completed"
    assert ob.get_job("b").state == "dead_letter"


def test_load_tier_smoke_with_concurrent_tenants_and_large_payloads():
    res = run_load_tier("smoke", turns=100, tenants=3, payload_bytes=20_000, read_samples=5)
    assert res.errors == []
    assert res.ordinals_contiguous and res.integrity_ok
    assert res.context_tokens_max <= res.context_budget
    assert res.write["count"] == 300 and res.write["p99_ms"] >= res.write["p50_ms"]


def test_gates_are_deferred_without_evidence_and_fail_on_leak():
    gates = {g.gate: g for g in evaluate_gates({})}
    assert all(g.status == "DEFERRED" for g in gates.values() if g.gate in {"G0", "G1", "G6", "G7"})
    bad = {g.gate: g for g in evaluate_gates({"canary_cross_tenant_leaks": 1, "canary_probes": 12,
                                               "deletion_residue": 0})}
    assert bad["G0"].status == "FAIL"
    good = {g.gate: g for g in evaluate_gates({"canary_cross_tenant_leaks": 0, "canary_probes": 12,
                                                "deletion_residue": 0})}
    assert good["G0"].status == "PASS"
