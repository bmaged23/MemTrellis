"""Synthetic load tiers: single-conversation depth, concurrent tenants, large tool outputs."""

import asyncio
import threading
import tracemalloc
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from agent_memory.api.engine import MemoryEngine
from agent_memory.reliability.profiling import LatencyRecorder


@dataclass
class TierResult:
    """Measured outcome of one load tier. All numbers come from the run, none are targets."""
    name: str
    turns: int
    tenants: int
    payload_bytes: int
    write: Dict[str, float] = field(default_factory=dict)
    read_replay: Dict[str, float] = field(default_factory=dict)
    read_retrieve: Dict[str, float] = field(default_factory=dict)
    peak_memory_mb: float = 0.0
    errors: List[str] = field(default_factory=list)
    ordinals_contiguous: bool = False
    integrity_ok: bool = False
    context_tokens_max: int = 0
    context_budget: int = 0

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def _payload(i: int, size: int) -> str:
    base = f"Turn {i}: the deployment uses PostgreSQL on port {5000 + i % 100}. "
    if size <= len(base):
        return base
    return base + ("x" * (size - len(base)))


def run_load_tier(
    name: str,
    turns: int,
    tenants: int = 1,
    payload_bytes: int = 0,
    read_samples: int = 20,
    db_path: str = ":memory:",
) -> TierResult:
    """
    Ingests `turns` turns per tenant (tenants run in concurrent threads sharing one engine
    when db_path is a file; each thread gets its own in-memory engine otherwise), then
    samples replay and retrieval latency and checks ordinal/hash-chain integrity.
    """
    result = TierResult(name=name, turns=turns, tenants=tenants, payload_bytes=payload_bytes)
    write_rec, replay_rec, retrieve_rec = LatencyRecorder(), LatencyRecorder(), LatencyRecorder()
    lock = threading.Lock()
    checks: List[bool] = []
    integrity: List[bool] = []
    ctx_max = [0]
    ctx_budget = [0]

    def worker(idx: int) -> None:
        tenant = f"tenant_{idx}"
        conv = f"conv_{idx}"
        path = db_path if db_path != ":memory:" else ":memory:"
        eng = MemoryEngine(db_path=path)
        try:
            local = LatencyRecorder()
            for i in range(turns):
                with local.time():
                    eng.ingest(tenant, f"user_{idx}", conv, "user" if i % 2 == 0 else "assistant",
                               _payload(i, payload_bytes))
            events = eng.event_store.replay_events(tenant, conv, 0, limit=turns + 1)
            ok = [e.ordinal for e in events] == list(range(turns))
            chain_ok = eng.event_store.verify_integrity(tenant, conv)

            r_replay, r_ret = LatencyRecorder(), LatencyRecorder()
            for _ in range(read_samples):
                with r_replay.time():
                    eng.event_store.replay_events(tenant, conv, max(0, turns - 50), limit=50)
            for _ in range(read_samples):
                with r_ret.time():
                    asyncio.run(eng.retrieve(tenant, "what exactly did I say about the port?"))
            _, manifest = asyncio.run(eng.build_context(tenant, conv, query="what is the port?"))
            with lock:
                write_rec._samples.extend(local._samples)
                replay_rec._samples.extend(r_replay._samples)
                retrieve_rec._samples.extend(r_ret._samples)
                checks.append(ok)
                integrity.append(chain_ok)
                ctx_max[0] = max(ctx_max[0], manifest.used_tokens)
                ctx_budget[0] = manifest.total_budget
        except Exception as exc:  # recorded, never swallowed silently
            with lock:
                result.errors.append(f"tenant_{idx}: {type(exc).__name__}: {exc}")
        finally:
            eng.close()

    tracemalloc.start()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(tenants)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    result.write = write_rec.summary()
    result.read_replay = replay_rec.summary()
    result.read_retrieve = retrieve_rec.summary()
    result.peak_memory_mb = round(peak / (1024 * 1024), 2)
    result.ordinals_contiguous = bool(checks) and all(checks) and len(checks) == tenants
    result.integrity_ok = bool(integrity) and all(integrity) and len(integrity) == tenants
    result.context_tokens_max = ctx_max[0]
    result.context_budget = ctx_budget[0]
    return result
